"""Completed observations live in the same database as their checkpoint."""

from datetime import UTC, datetime
from typing import NamedTuple

from iso4217 import Currency


class Stock(NamedTuple):
    symbol: str
    statement_date: str
    revenue: float
    sector: str
    industry: str
    currency: str
    net_income: float | None = None
    net_margin: float | None = None
    operating_margin: float | None = None
    market_cap: float | None = None
    quote_currency: str = ""
    quote_date: str = ""
    growth: float | None = None
    growth_start: str = ""
    growth_end: str = ""
    period: str = ""
    operating_income: float | None = None
    annual_old: float | None = None
    annual_new: float | None = None
    prices: str = "{}"
    growth_field: str = ""
    growth_reason: str = ""


def currency(code):
    return code in Currency.__members__ and code not in {"XXX", "XTS"}


def start(db, reuse):
    db.execute(
        "CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY, started TEXT, completed TEXT, failures INTEGER)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS history (run_id INTEGER, symbol TEXT, statement_date TEXT, revenue REAL, sector TEXT, industry TEXT, currency TEXT, net_income REAL, net_margin REAL, operating_margin REAL, market_cap REAL, quote_currency TEXT, quote_date TEXT, growth REAL, growth_start TEXT, growth_end TEXT, period TEXT, PRIMARY KEY(run_id, symbol))"
    )
    fields = {r[1] for r in db.execute("PRAGMA table_info(history)")}
    for name in ("operating_income", "annual_old", "annual_new", "prices"):
        if name not in fields:
            kind = "TEXT DEFAULT '{}'" if name == "prices" else "REAL"
            db.execute(f"ALTER TABLE history ADD COLUMN {name} {kind}")
    for name in ("growth_field", "growth_reason"):
        if name not in fields:
            db.execute(f"ALTER TABLE history ADD COLUMN {name} TEXT DEFAULT ''")
    db.execute(
        "CREATE TABLE IF NOT EXISTS missing (run_id INTEGER,symbol TEXT,reason TEXT,PRIMARY KEY(run_id,symbol))"
    )
    db.execute("CREATE TABLE IF NOT EXISTS active (run_id INTEGER PRIMARY KEY)")
    if reuse and db.execute("SELECT 1 FROM active").fetchone():
        return
    db.execute("DELETE FROM active")
    db.execute("DELETE FROM snapshots WHERE completed IS NULL")
    run_id = db.execute("INSERT INTO snapshots(started) VALUES (?)", (now(),)).lastrowid
    db.execute("INSERT INTO active VALUES (?)", (run_id,))


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def finish(db, rows, failures):
    (run_id,) = db.execute("SELECT run_id FROM active").fetchone()
    db.execute("DELETE FROM missing WHERE run_id=?", (run_id,))
    db.execute(
        "INSERT INTO missing SELECT ?,symbol,error FROM results WHERE error IS NOT NULL",
        (run_id,),
    )
    placeholders = ",".join("?" for _ in Stock._fields)
    db.executemany(
        f"INSERT OR REPLACE INTO history VALUES (?,{placeholders})",
        ((run_id, *Stock(*row)) for row in rows),
    )
    db.execute(
        "UPDATE snapshots SET completed=?, failures=? WHERE id=?",
        (now(), failures, run_id),
    )


def for_display(row):
    """Apply the same safeguards to pre-upgrade snapshots without rewriting them."""
    changes = {}
    if row.quote_currency == "GBp":
        changes["quote_currency"] = "GBP"
    if row.market_cap is not None and row.market_cap <= 0:
        changes["market_cap"] = None
    if row.revenue <= 0:
        changes.update(net_margin=None, operating_margin=None)
    if row.growth is not None and row.growth_field not in (
        "TotalRevenue",
        "OperatingRevenue",
    ):
        changes.update(
            growth=None,
            growth_start="",
            growth_end="",
            growth_reason="revenue field not recorded",
        )
    return row._replace(**changes) if changes else row


def latest(db, limit=2):
    runs = []
    for key, stamp, failed in db.execute(
        "SELECT id, started, failures FROM snapshots WHERE completed IS NOT NULL ORDER BY id DESC LIMIT ?",
        (limit,),
    ):
        records = db.execute(
            "SELECT * FROM history WHERE run_id=? ORDER BY symbol", (key,)
        )
        runs.append(
            (stamp, failed, {row[1]: for_display(Stock(*row[1:])) for row in records})
        )
    if not runs:
        raise ValueError("No completed snapshots. Run the pipeline first.")
    return runs


def changes(runs):
    print("Yahoo Finance · Not financial advice. Currencies kept separate.")
    if len(runs) < 2:
        print("Two completed runs are needed for comparison.")
        return
    (end, failed, after), (start_date, prior_failed, before) = runs
    print(f"{start_date} ({prior_failed} failed) → {end} ({failed} failed)")
    moved = False
    for symbol in sorted(before.keys() | after.keys()):
        a, b = before.get(symbol), after.get(symbol)
        if a and b and a[:16] == b[:16]:
            continue
        moved = True
        if not a or not b:
            print(symbol, "newly available" if b else "absent or failed")
            continue
        print(
            f"{symbol} · Yahoo Finance · statements {a.statement_date} → {b.statement_date}, quotes {a.quote_date or '—'} → {b.quote_date or '—'}"
        )
        for field in Stock._fields[1:16]:
            old, new = getattr(a, field), getattr(b, field)
            if old == new:
                continue
            if field in ("revenue", "net_income", "market_cap"):
                code = "quote_currency" if field == "market_cap" else "currency"
                left, right = getattr(a, code), getattr(b, code)
                delta = (
                    f" ({new - old:+,.2f})"
                    if old is not None
                    and new is not None
                    and left == right
                    and currency(left)
                    else ""
                )
                print(
                    f"  {field}: {display(old)} {left or '—'} → {display(new)} {right or '—'}{delta}"
                )
            else:
                fmt = (
                    percent
                    if field in ("net_margin", "operating_margin", "growth")
                    else display
                )
                if field == "growth":
                    print(
                        f"  growth: {fmt(old)} ({a.growth_start} to {a.growth_end}) → {fmt(new)} ({b.growth_start} to {b.growth_end})"
                    )
                else:
                    print(f"  {field}: {fmt(old)} → {fmt(new)}")
    if not moved:
        print("No changes in available data.")


def display(value):
    return "—" if value is None or value == "" else str(value)


def percent(value):
    return "—" if value is None else f"{value:.2%}"
