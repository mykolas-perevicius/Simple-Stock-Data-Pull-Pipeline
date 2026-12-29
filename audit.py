"""Recompute report numbers directly from SQLite, without importing the pipeline."""

import argparse
import itertools
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from statistics import stdev

from iso4217 import Currency


def valid(code):
    return code in Currency.__members__ and code not in ("XXX", "XTS")


def comparison(points):
    shared = sorted(
        set.intersection(
            *({day for day, v in series.items() if v} for series in points.values())
        )
    )
    if len(shared) < 2:
        return {}
    start, end = shared[0], shared[-1]
    result = {}
    for symbol, series in points.items():
        indexed = {
            day: 100 * series[day] / series[start] if series[day] else None
            for day in sorted(series)
            if start <= day <= end
        }
        values = list(indexed.values())
        item = {"indexed": indexed, "drawdown": None, "volatility": None}
        if None not in values:
            item["drawdown"] = min(
                v / max(values[: i + 1]) - 1 for i, v in enumerate(values)
            )
            if len(values) > 2:
                item["volatility"] = stdev(
                    b / a - 1 for a, b in itertools.pairwise(values)
                )
        result[symbol] = item
    return result


def audit(db, symbols=()):
    db.row_factory = sqlite3.Row
    runs = list(
        db.execute(
            "SELECT * FROM snapshots WHERE completed IS NOT NULL ORDER BY id DESC LIMIT 2"
        )
    )
    if not runs:
        raise ValueError("No completed run")

    def records(run):
        return {
            row["symbol"]: dict(row)
            for row in db.execute(
                "SELECT * FROM history WHERE run_id=? ORDER BY symbol", (run["id"],)
            )
        }

    rows = records(runs[0])
    sectors = {}
    totals = Counter()
    missing = 0
    available = {}
    for symbol, r in rows.items():
        code = r["currency"]
        if valid(code):
            totals[code] += r["revenue"]
            sectors.setdefault(code, Counter())[r["sector"]] += r["revenue"]
        else:
            missing += 1
        for margin, field in [
            ("net_margin", "net_income"),
            ("operating_margin", "operating_income"),
        ]:
            r[margin] = (
                r[field] / r["revenue"]
                if r["revenue"] and r.get(field) is not None
                else None
            )
        r["growth"] = (
            r["annual_new"] / r["annual_old"] - 1 if r.get("annual_old") else None
        )
        points = json.loads(r.pop("prices", "{}")).get("points", {})
        r["missing_sessions"] = sum(p is None for p in points.values())
        if sum(map(bool, points.values())) >= 2:
            available[symbol] = points
    counts = Counter()
    market_moves = {}
    if len(runs) > 1:
        before = records(runs[1])
        for s in before.keys() | rows.keys():
            a, b = before.get(s), rows.get(s)
            if (
                a
                and b
                and a["market_cap"]
                and a["market_cap"] > 0
                and b["market_cap"] is not None
                and a["quote_date"]
                and b["quote_date"] > a["quote_date"]
                and valid(a["quote_currency"])
                and a["quote_currency"] == b["quote_currency"]
            ):
                market_moves[s] = b["market_cap"] / a["market_cap"] - 1
            if not a or not b:
                counts["added" if b else "absent"] += 1
            elif (
                not valid(a["currency"])
                or a["currency"] != b["currency"]
                or a["period"] not in ("12M", "TTM")
                or a["period"] != b["period"]
            ):
                counts["incomparable"] += 1
            else:
                diff = b["revenue"] - a["revenue"]
                counts["up" if diff > 0 else "down" if diff < 0 else "same"] += 1
    selected = list(symbols or list(available)[:2])
    chart = (
        comparison({s: available[s] for s in selected}) if len(selected) >= 2 else {}
    )
    return {
        "date": runs[0]["started"],
        "companies": len(rows),
        "failed": runs[0]["failures"],
        "excluded": missing,
        "totals": totals,
        "sectors": sectors,
        "rows": rows,
        "summary": counts,
        "market_moves": market_moves,
        "comparison": chart,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("symbols", nargs="*")
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        try:
            print(json.dumps(audit(db, args.symbols), indent=2, allow_nan=False))
        except (KeyError, ValueError, sqlite3.Error) as exc:
            parser.error(str(exc))
