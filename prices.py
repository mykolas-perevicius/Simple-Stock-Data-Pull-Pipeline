"""Keep one vendor-adjusted close per completed local exchange session."""

import json
import math
from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import exchange_calendars as calendars
import pandas as pd

from history import currency

EXCHANGES = {
    **dict.fromkeys(("NMS", "NYQ", "NGM", "NCM", "PCX", "ASE", "BTS"), "XNYS"),
    "LSE": "XLON",
    "TOR": "XTSE",
    "JPX": "XTKS",
    "HKG": "XHKG",
    "ASX": "XASX",
    "GER": "XETR",
    "PAR": "XPAR",
    "AMS": "XAMS",
    "SWX": "XSWX",
}


def market_date(quote):
    value = quote.get("regularMarketTime")
    if isinstance(value, dict):
        value = value.get("raw")
    try:
        if isinstance(value, str):
            return date.fromisoformat(value[:10]).isoformat()
        zone = quote.get("exchangeTimezoneName")
        if not zone:
            zone = calendars.get_calendar(EXCHANGES[quote["exchange"]]).tz
        return datetime.fromtimestamp(value, ZoneInfo(str(zone))).date().isoformat()
    except (
        ValueError,
        TypeError,
        KeyError,
        ZoneInfoNotFoundError,
        OverflowError,
        OSError,
    ):
        return ""


@lru_cache(maxsize=128)
def sessions(name, as_of):
    calendar = calendars.get_calendar(name)
    cutoff = pd.Timestamp(as_of)
    closes = calendar.schedule["close"]
    if cutoff.tzinfo is None or cutoff > closes.iloc[-1]:
        return ()
    return tuple(closes[closes <= cutoff].tail(63).index.strftime("%Y-%m-%d"))


def major_currency(code):
    # Yahoo reports London prices in pence but market capitalization in pounds.
    return "GBP" if code == "GBp" else code


def daily(symbol, payload, as_of, quote_currency):
    result = payload["chart"]["result"][0]
    meta = result["meta"]
    unit = meta.get("currency")
    code = major_currency(unit)
    if (
        meta.get("symbol") != symbol
        or not currency(code)
        or code != major_currency(quote_currency)
    ):
        return "{}"
    name = EXCHANGES.get(meta.get("exchangeName"))
    if not name:
        return "{}"
    zone = calendars.get_calendar(name).tz
    points = dict.fromkeys(sessions(name, as_of))
    # Never substitute raw closes or apply corporate actions to adjusted prices again.
    adjusted = result["indicators"]["adjclose"][0]["adjclose"]
    seen = set()
    for stamp, value in zip(result["timestamp"], adjusted, strict=False):
        try:
            day = datetime.fromtimestamp(stamp, zone).date().isoformat()
        except (ValueError, OverflowError, TypeError, OSError):
            continue
        if day not in points:
            continue
        if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
            value = None
        elif unit == "GBp":
            value /= 100
        if day in seen and points[day] != value:
            value = None
        points[day] = value
        seen.add(day)
    return json.dumps(
        {"currency": code, "calendar": name, "points": points}, separators=(",", ":")
    )
