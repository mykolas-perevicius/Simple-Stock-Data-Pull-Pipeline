"""Yahoo transport and conversion of a single ticker's responses."""

import logging
import math
import time

import pandas as pd
from curl_cffi.requests import Session
from yahooquery import Ticker
from yahooquery.session_management import setup_session

from history import Stock, currency


class PacedSession(Session):
    def __init__(self, delay):
        super().__init__(impersonate="chrome", timeout=20)
        self.delay = delay
        self.next_request = 0

    def request(self, *args, **kwargs):
        remaining = self.next_request - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        self.next_request = time.monotonic() + self.delay
        return super().request(*args, **kwargs)


class MissingData(Exception):
    """Only use fixed, safe explanations in failure reports."""


def clean(value):
    return "" if pd.isna(value) else str(value).strip()


def number(value):
    if isinstance(value, dict):
        value = value.get("raw")
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def sales(row):
    for key in ("TotalRevenue", "totalRevenue", "OperatingRevenue"):
        value = number(row.get(key))
        if value is not None:
            return value
    return None


def annual_growth(frame, code):
    if "periodType" not in frame or not currency(code):
        return None, "", ""
    annual = frame[frame.periodType == "12M"].sort_values("asOfDate")
    if len(annual) < 2:
        return None, "", ""
    a, b = annual.iloc[-2], annual.iloc[-1]
    old, new = sales(a), sales(b)
    if (
        not old
        or old < 0
        or new is None
        or not 350 <= (b.asOfDate - a.asOfDate).days <= 380
        or any(clean(r.get("currencyCode")) != code for r in (a, b))
    ):
        return None, "", ""
    return new / old - 1, a.asOfDate.date().isoformat(), b.asOfDate.date().isoformat()


def parse(symbol, income, profiles, price=None):
    if not isinstance(income, pd.DataFrame) or "asOfDate" not in income:
        raise MissingData("income statement unavailable")
    frame = income if "symbol" in income else income.reset_index()
    if "symbol" not in frame:
        raise MissingData("statement symbol unavailable")
    frame = frame[frame.symbol == symbol].copy()
    frame["asOfDate"] = pd.to_datetime(frame.asOfDate, errors="coerce")
    frame = frame.dropna(subset=["asOfDate"])
    if frame.empty:
        raise MissingData("no dated statement for symbol")
    latest = frame.sort_values("asOfDate").iloc[-1]
    revenue = sales(latest)
    if revenue is None:
        raise MissingData("missing revenue")
    profile = profiles.get(symbol) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict):
        raise MissingData("profile unavailable")
    sector = clean(profile.get("sector"))
    industry = clean(profile.get("industry"))
    if not sector or not industry:
        raise MissingData("missing sector or industry")
    code = clean(latest.get("currencyCode"))
    net = number(latest.get("NetIncome"))
    operating = number(latest.get("OperatingIncome"))
    quote = price.get(symbol) if isinstance(price, dict) else None
    if not isinstance(quote, dict):
        quote = {}
    quote_date = clean(quote.get("regularMarketTime"))[:10]
    if pd.isna(pd.to_datetime(quote_date, errors="coerce")):
        quote_date = ""
    return Stock(
        symbol,
        latest.asOfDate.date().isoformat(),
        float(revenue),
        sector,
        industry,
        code,
        net,
        net / revenue if revenue and net is not None else None,
        operating / revenue if revenue and operating is not None else None,
        number(quote.get("marketCap")),
        clean(quote.get("currency")),
        quote_date,
        *annual_growth(frame, code),
        clean(latest.get("periodType")),
    )


class Yahoo:
    def __init__(self, session):
        self.session = session
        self.ticker = None

    def __call__(self, symbol):
        if self.ticker is None:
            setup_session(self.session)
            self.ticker = Ticker([symbol], session=self.session, username=None)
        else:
            self.ticker.symbols = [symbol]
        try:
            income = self.ticker.income_statement(frequency="a")
            profiles = self.ticker.asset_profile
            try:
                price = self.ticker.price
            except Exception as exc:  # noqa: BLE001 - optional quote must not discard statements
                logging.getLogger(__name__).warning(
                    "Price unavailable for %s (%s)", symbol, type(exc).__name__
                )
                price = None
            return parse(symbol, income, profiles, price)
        except Exception:
            # Renew Yahoo's session crumb on the next attempt.
            self.ticker = None
            raise
