"""Yahoo transport and conversion of a single ticker's responses."""

import math
import time

import pandas as pd
from curl_cffi.requests import Session
from yahooquery import Ticker
from yahooquery.session_management import setup_session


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


def parse(symbol, income, profiles):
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
    for key in ("TotalRevenue", "totalRevenue", "OperatingRevenue"):
        revenue = pd.to_numeric(latest.get(key), errors="coerce")
        if pd.notna(revenue) and math.isfinite(revenue):
            break
    else:
        raise MissingData("missing revenue")

    profile = profiles.get(symbol) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict):
        raise MissingData("profile unavailable")
    sector = clean(profile.get("sector"))
    industry = clean(profile.get("industry"))
    if not sector or not industry:
        raise MissingData("missing sector or industry")
    return (
        symbol,
        latest.asOfDate.date().isoformat(),
        float(revenue),
        sector,
        industry,
        clean(latest.get("currencyCode")),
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
            return parse(
                symbol,
                self.ticker.income_statement(frequency="a"),
                self.ticker.asset_profile,
            )
        except Exception:
            # Renew Yahoo's session crumb on the next attempt.
            self.ticker = None
            raise
