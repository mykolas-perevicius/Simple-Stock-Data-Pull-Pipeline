"""Yahoo transport and conversion of a single ticker's responses."""

import logging
import math
import time
from datetime import UTC, datetime
from urllib.parse import quote as encode

import pandas as pd
from curl_cffi.requests import Session
from yahooquery import Ticker
from yahooquery.session_management import setup_session

from history import Stock, currency
from prices import daily, market_date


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


class StopCapture(BaseException):
    """Propagate even through yahooquery's optional-field fallback handlers."""


class Polite(PacedSession):
    calls = 0

    def request(self, *args, **kwargs):
        kwargs["allow_redirects"] = False
        self.calls += 1
        response = super().request(*args, **kwargs)
        if not 200 <= response.status_code < 300:
            raise StopCapture(f"HTTP {response.status_code}")
        if response.text.lstrip().startswith("{"):
            body = response.json()
            for key in ("finance", "chart", "quoteSummary", "timeseries"):
                if body.get(key, {}).get("error"):
                    raise StopCapture("provider error")
        elif len(response.text) < 1024 and any(
            t in response.text.lower()
            for t in ("denied", "forbidden", "too many", "unauthorized", "refused")
        ):
            raise StopCapture("provider refusal")
        return response


class MissingData(Exception):
    """Only use fixed, safe explanations in failure reports."""


def clean(value):
    return value.strip() if isinstance(value, str) else ""


def number(value):
    if isinstance(value, dict):
        value = value.get("raw")
    if isinstance(value, bool):
        return None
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
        return None, "", "", None, None
    annual = frame[frame.periodType == "12M"].sort_values("asOfDate")
    if len(annual) < 2:
        return None, "", "", None, None
    a, b = annual.iloc[-2], annual.iloc[-1]
    old, new = sales(a), sales(b)
    if (
        not old
        or old < 0
        or new is None
        or not 350 <= (b.asOfDate - a.asOfDate).days <= 380
        or any(clean(r.get("currencyCode")) != code for r in (a, b))
    ):
        return None, "", "", None, None
    return (
        new / old - 1,
        a.asOfDate.date().isoformat(),
        b.asOfDate.date().isoformat(),
        old,
        new,
    )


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
    choices = frame[frame.asOfDate == frame.asOfDate.max()]
    if "currencyCode" in choices and choices.currencyCode.nunique(dropna=False) > 1:
        raise MissingData("ambiguous statement currency")
    if "periodType" in choices and (choices.periodType == "TTM").any():
        choices = choices[choices.periodType == "TTM"]
    if len(choices.drop_duplicates()) > 1:
        raise MissingData("conflicting statements")
    latest = choices.iloc[-1]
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
    if not isinstance(quote, dict) or quote.get("symbol", symbol) != symbol:
        quote = {}
    quote_date = market_date(quote)
    growth, start, end, old, new = annual_growth(frame, code)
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
        growth,
        start,
        end,
        clean(latest.get("periodType")),
        operating,
        old,
        new,
    )


class Yahoo:
    def __init__(self, session):
        self.as_of = datetime.now(UTC).isoformat()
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
                self.ticker.formatted = True
                price = self.ticker.price
            except Exception as exc:  # noqa: BLE001 - optional quote must not discard statements
                logging.getLogger(__name__).warning(
                    "Price unavailable for %s (%s)", symbol, type(exc).__name__
                )
                price = None
            finally:
                self.ticker.formatted = False
            stock = parse(symbol, income, profiles, price)
            try:
                response = self.session.get(
                    "https://query1.finance.yahoo.com/v8/finance/chart/"
                    + encode(symbol, safe=""),
                    params={
                        "range": "6mo",
                        "interval": "1d",
                        "includeAdjustedClose": "true",
                    },
                )
                prices = daily(
                    symbol, response.json(), self.as_of, stock.quote_currency
                )
            except Exception as exc:  # noqa: BLE001 - isolate optional provider response
                logging.getLogger(__name__).warning(
                    "Missing prices for %s (%s)", symbol, type(exc).__name__
                )
                return stock
            return stock._replace(prices=prices)
        except Exception:
            # Renew Yahoo's session crumb on the next attempt.
            self.ticker = None
            raise
