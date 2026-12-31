"""Recompute report numbers directly from SQLite, without importing the pipeline."""

import argparse
import csv
import itertools
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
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


def check_quality(r, points, stamp):
    reasons = {}
    if not points or None in points.values():
        reasons["missing_prices"] = "one or more unavailable adjusted closes"
    quote = r["quote_date"]
    if quote:
        late = (
            quote < max(points)
            if points
            else (date.fromisoformat(stamp[:10]) - date.fromisoformat(quote)).days > 5
        )
        if late:
            reasons["stale_quotes"] = quote
    jumps = []
    for (left, a), (right, b) in itertools.pairwise(sorted(points.items())):
        if (
            a
            and b
            and any(
                0.97 * f <= max(a, b) / min(a, b) <= 1.03 * f for f in [2, 3, 4, 5, 10]
            )
        ):
            jumps.append([left, right])
    if jumps:
        reasons["split_like"] = jumps
    absent = [
        name
        for name in (
            "market_cap",
            "net_income",
            "net_margin",
            "operating_margin",
            "growth",
        )
        if r[name] is None
    ]
    if not quote:
        absent.append("quote_date")
    if not valid(r["quote_currency"]):
        absent.append("quote_currency")
    if absent:
        reasons["blanks"] = absent
    return reasons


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
        rows = {
            row["symbol"]: dict(row)
            for row in db.execute(
                "SELECT * FROM history WHERE run_id=? ORDER BY symbol", (run["id"],)
            )
        }

        for row in rows.values():
            if row["quote_currency"] == "GBp":
                row["quote_currency"] = "GBP"
        return rows

    rows = records(runs[0])
    issues = {k: [] for k in ("missing_prices", "stale_quotes", "split_like", "blanks")}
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
                if r["revenue"] > 0 and r.get(field) is not None
                else None
            )
        r["growth"] = (
            r["annual_new"] / r["annual_old"] - 1
            if r.get("growth_field") in ("TotalRevenue", "OperatingRevenue")
            and valid(code)
            and (r.get("annual_old") or 0) > 0
            and r.get("annual_new") is not None
            and r["growth_start"]
            and r["growth_end"]
            and 350
            <= (
                date.fromisoformat(r["growth_end"])
                - date.fromisoformat(r["growth_start"])
            ).days
            <= 380
            else None
        )
        if r["growth"] is None:
            r["growth_start"] = r["growth_end"] = ""
        if r["market_cap"] is not None and r["market_cap"] <= 0:
            r["market_cap"] = None
        points = json.loads(r.pop("prices", "{}")).get("points", {})
        r["quality"] = check_quality(r, points, runs[0]["started"])
        for issue in r["quality"]:
            issues[issue].append(symbol)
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
                and b["market_cap"] > 0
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
        "totals_note": "Symbol totals can count a company multiple times through share classes.",
        "quality": issues,
        "sectors": sectors,
        "rows": rows,
        "summary": counts,
        "market_moves": market_moves,
        "comparison": chart,
    }


def verify(db, folder, output="stocks.csv"):
    """Cross-check the entire exported run against the checkpoint and raw operands."""
    if not __debug__:
        raise ValueError(
            "Run the audit without Python optimization to enable verification"
        )
    if db.execute("SELECT finished FROM run").fetchone()[0] != 1:
        raise ValueError("Finish the interrupted run before verifying the CSV pair")
    figures = audit(db)
    raw = figures["rows"]
    with (folder / output).open(newline="") as file:
        rows = list(csv.reader(file))[1:]
    with (folder / Path(output).with_suffix(".failures.csv")).open(newline="") as file:
        failed = list(csv.reader(file))[1:]
    assert len(rows) == len(raw) and len(failed) == figures["failed"]
    requested = json.loads(db.execute("SELECT symbols FROM run").fetchone()[0])
    assert [r[0] for r in rows] == [s for s in requested if s in raw]
    assert set(requested) - set(raw) == {s for s, _ in failed}
    assert dict(failed) == dict(
        db.execute(
            "SELECT symbol,reason FROM missing WHERE run_id=(SELECT max(id) FROM snapshots)"
        )
    )
    for symbol, day, amount, sector, industry in rows:
        r = raw[symbol]
        assert (day, float(amount), sector, industry) == (
            r["statement_date"],
            r["revenue"],
            r["sector"],
            r["industry"],
        )
    count = 0
    for row in db.execute(
        "SELECT h.*,r.data FROM history h JOIN results r USING(symbol) WHERE h.run_id=(SELECT max(id) FROM snapshots)"
    ):
        saved = json.loads(row["data"])
        columns = row.keys()[1:-1]
        # Older checkpoint tuples lack newer optional fields added by migration.
        defaults = {
            "prices": "{}",
            "growth_field": "",
            "growth_reason": "",
            "quote_currency": "",
            "quote_date": "",
            "growth_start": "",
            "growth_end": "",
            "period": "",
        }
        saved.extend(defaults.get(name) for name in columns[len(saved) :])
        assert list(row)[1:-1] == saved
        for key in ("net_margin", "operating_margin", "growth"):
            # The old stored value remains intact. Verify that unsafe values
            # are blank in the export instead of accepting them as facts.
            if (
                key == "growth"
                and not raw[row["symbol"]].get("growth_field")
                or key != "growth"
                and row["revenue"] <= 0
            ):
                assert raw[row["symbol"]][key] is None
            else:
                assert row[key] == raw[row["symbol"]][key], (row["symbol"], key)
        count += 1
    assert count == len(raw)
    return figures


def display_amount(value):
    if value is None:
        return "—"
    for power, unit in [(12, "T"), (9, "B"), (6, "M"), (3, "K"), (0, "")]:
        if abs(value) >= 10**power or not power:
            return f"{value / 10**power:,.2f}{unit}"


def verify_html(db, html, figures):
    """Check the complete offline data, including rows outside the visible page."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    data = json.loads(soup.find(id="series").string)
    rows = figures["rows"]
    assert [r[0] for r in data["items"]] == list(rows)
    assert int(soup.find(id="count").text) == len(rows)
    assert f"{figures['failed']} failed" in soup.get_text()
    assert f"excluded from totals · {figures['excluded']}" in soup.get_text()

    def pct(n):
        return "—" if n is None else f"{n:.2%}"

    def money(n, c):
        return "—" if n is None else f"{display_amount(n)} {c or '—'}"

    prices = dict(
        db.execute(
            "SELECT symbol,prices FROM history WHERE run_id=(SELECT max(id) FROM snapshots WHERE completed IS NOT NULL)"
        )
    )
    for symbol, ref in data["items"]:
        item = [symbol, *data["details"][ref]]
        row = rows[symbol]
        code = row["currency"]
        assert item[3:5] == [row["sector"], row["industry"]]
        assert item[5] == [
            money(row["revenue"], code),
            money(row["net_income"], code),
            pct(row["net_margin"]),
            pct(row["operating_margin"]),
            money(row["market_cap"], row["quote_currency"]),
            pct(row["growth"]),
        ], symbol
        assert item[6:11] == [
            row[k]
            for k in (
                "statement_date",
                "period",
                "quote_date",
                "growth_start",
                "growth_end",
            )
        ]
        raw = json.loads(prices[symbol])
        assert dict(
            zip(data["dates"][item[1]], data["closes"][item[11]], strict=True)
        ) == raw.get("points", {})
        assert item[12:14] == [
            raw.get("currency", row["quote_currency"]),
            raw.get("calendar", ""),
        ]
        assert item[14] == row.get("growth_field", "")
        for key, needle in (
            ("stale_quotes", "Stale quote"),
            ("split_like", "Possible split"),
        ):
            assert (needle in item[2]) == (key in row["quality"])
        if row["missing_sessions"] and any(raw.get("points", {}).values()):
            assert f"{row['missing_sessions']} missing sessions" in item[2]
    for key, symbols in figures["quality"].items():
        assert int(soup.select_one(f'#quality [data-quality="{key}"]').text) == len(
            symbols
        )
    rings = soup.select(".ring")
    assert len(rings) == len(figures["totals"])
    for ring in rings:
        assert "share classes" in ring.find_parent("section").text
        code = ring.small.text.split()[0]
        assert ring.strong.text == display_amount(figures["totals"][code])
        keys = ring.find_parent("section").select(".key")
        assert {k.div.contents[0]: k.b.text for k in keys} == {
            name: display_amount(v) for name, v in figures["sectors"][code].items()
        }
    ranked = sorted(
        (s for s, r in rows.items() if r["growth"] is not None),
        key=lambda s: -rows[s]["growth"],
    )[:5]
    assert [(bar.b.text, bar.find_all("b")[1].text) for bar in soup.select(".bar")] == [
        (s, f"{rows[s]['growth']:+.1%}") for s in ranked
    ]
    brief = soup.select_one(".brief").text
    expected_moves = sum(bool(move) for move in figures["market_moves"].values())
    assert brief.count(" market value changed ") == min(2, expected_moves)
    counts = Counter(figures["summary"])
    if counts:
        for name, phrase in [
            ("up", "rose for {} companies"),
            ("down", "fell for {} "),
            ("same", "same for {}."),
            ("added", "{} newly available"),
            ("absent", "{} no longer present"),
            ("incomparable", "{} were not comparable"),
        ]:
            assert phrase.format(counts[name]) in brief
        moves = figures["market_moves"]
        for symbol in sorted(
            sorted(s for s in moves if moves[s]), key=lambda s: -abs(moves[s])
        )[:2]:
            assert f"{symbol} market value changed {moves[symbol]:+.2%}" in brief


def unusual(points, prior):
    """Independent nearest-rank comparison using only pre-visit windows."""
    days = sorted(points)
    if prior not in days or prior == days[-1]:
        return None
    values = [points[d] for d in days]
    end = days.index(prior)
    span = len(days) - 1 - end
    if not all(values[end:]):
        return None
    past = sorted(
        abs(values[i + span] / values[i] - 1)
        for i in range(end - span + 1)
        if all(values[i : i + span + 1])
    )
    if len(past) < 20:
        return None
    limit = past[(9 * len(past) - 1) // 10]
    move = values[-1] / values[end] - 1
    return (move, limit) if abs(move) > limit else None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("symbols", nargs="*")
    parser.add_argument(
        "--verify-html", type=Path, help="Cross-check a report and the current CSV pair"
    )
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        try:
            if args.verify_html:
                figures = verify(
                    db,
                    args.database.parent,
                    args.database.name.removesuffix(".sqlite3"),
                )
                verify_html(db, args.verify_html.read_text(encoding="utf-8"), figures)
                print(f"Verified {len(figures['rows'])} rows and report data.")
            else:
                print(json.dumps(audit(db, args.symbols), indent=2, allow_nan=False))
        except (KeyError, ValueError, sqlite3.Error) as exc:
            parser.error(str(exc))
