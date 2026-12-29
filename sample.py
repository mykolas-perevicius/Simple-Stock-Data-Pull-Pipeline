"""Rebuild the dated sample using only the checked-in Yahoo responses."""

import json
from pathlib import Path

import pandas as pd

from report import render
from yahoo import parse

DATE = "2026-12-29"
ROOT = Path(__file__).parent


def recorded():
    path = ROOT / "tests" / "fixtures" / f"yahoo-{DATE}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def stock(symbol, data):
    return parse(
        symbol,
        pd.DataFrame(data["income"]),
        {symbol: data["profile"]},
        {symbol: data["price"]},
    )


def sample():
    path = ROOT / "tests" / "fixtures" / f"adjusted-{DATE}.json"
    prices = json.loads(path.read_text(encoding="utf-8"))
    return {
        s: stock(s, data)._replace(prices=json.dumps(prices[s]))
        for s, data in recorded().items()
    }


if __name__ == "__main__":
    (ROOT / "docs" / f"sample-{DATE}.html").write_text(
        render(DATE, 0, sample()), encoding="utf-8"
    )
