"""Fetch stock data with a durable, per-symbol checkpoint."""

import argparse
import csv
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

import history
from validation import COLUMNS, validate
from yahoo import MissingData, PacedSession, Polite, StopCapture, Yahoo

EXAMPLES = ["AAPL", "MSFT", "GOOG", "AMZN", "META"]


def load_tickers(path):
    if path is None:
        return EXAMPLES
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if "symbol" not in (reader.fieldnames or []):
            raise ValueError("Input CSV needs a symbol column")
        symbols = [(row["symbol"] or "").strip().upper() for row in reader]
    if not symbols or not all(symbols):
        raise ValueError("Input is empty or contains a blank symbol")
    return list(dict.fromkeys(symbols))


def prepare(db, symbols, resume, fresh):
    db.execute("CREATE TABLE IF NOT EXISTS run (symbols TEXT, finished INTEGER)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS results "
        "(symbol TEXT PRIMARY KEY, data TEXT, error TEXT)"
    )
    previous = db.execute("SELECT symbols, finished FROM run").fetchone()
    if resume and not previous:
        raise ValueError("No checkpoint to resume")
    with db:
        reuse = previous and (resume or (not fresh and not previous[1]))
        history.start(db, reuse)
        if reuse:
            if json.loads(previous[0]) != symbols:
                raise ValueError(
                    "Checkpoint input differs. Use another output or --fresh"
                )
            started = db.execute(
                "SELECT started FROM snapshots JOIN active ON id=run_id"
            ).fetchone()[0]
            age = datetime.fromisoformat(history.now()) - datetime.fromisoformat(
                started
            )
            if not resume and age > timedelta(days=1):
                raise ValueError(
                    f"Unfinished snapshot started {started}, over 24 hours ago. Choose --resume to reuse it or --fresh to restart."
                )
            if resume:
                db.execute("DELETE FROM results WHERE error IS NOT NULL")
            db.execute("UPDATE run SET finished = 0")
        else:
            db.execute("DELETE FROM results")
            db.execute("DELETE FROM run")
            db.execute("INSERT INTO run VALUES (?, 0)", (json.dumps(symbols),))


def attempt(fetch, symbol, retries, backoff):
    for number in range(retries + 1):
        if number:
            time.sleep(min(60, backoff * 2 ** (number - 1)))
        try:
            return fetch(symbol), None
        except MissingData as exc:
            reason = str(exc)
        except Exception as exc:  # noqa: BLE001 - isolate third-party failures per symbol
            # Request messages can include URLs, cookies or tokens.
            reason = f"Yahoo request or response error ({type(exc).__name__})"
    return None, reason


def write_csv(path, header, rows):
    with NamedTemporaryFile(
        mode="w", dir=path.parent, encoding="utf-8", newline="", delete=False
    ) as stream:
        temp = Path(stream.name)
        try:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def run(db, symbols, args, fetch):
    # One durable commit per ticker with fewer syncs than a rollback journal.
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    prepare(db, symbols, args.resume, args.fresh)
    fetch.as_of = db.execute(
        "SELECT started FROM snapshots JOIN active ON id=run_id"
    ).fetchone()[0]
    rows, failures = {}, {}
    for symbol, data, error in db.execute("SELECT * FROM results"):
        if error:
            failures[symbol] = error
        else:
            rows[symbol] = json.loads(data)

    if rows or failures:
        print(f"Reusing checkpoint from snapshot started {fetch.as_of}", flush=True)
    print(f"Processing {len(symbols)} symbols, reusing {len(rows)} successes")
    for index, symbol in enumerate(symbols, 1):
        if symbol in rows or symbol in failures:
            continue
        row, error = attempt(fetch, symbol, args.retries, args.backoff)
        with db:
            db.execute(
                "INSERT OR REPLACE INTO results VALUES (?, ?, ?)",
                (symbol, json.dumps(row), error),
            )
        if error:
            failures[symbol] = error
        else:
            rows[symbol] = row
            failures.pop(symbol, None)
        if index % 100 == 0:
            print(f"Processed {index}/{len(symbols)}", flush=True)

    write_csv(args.failures, ("symbol", "reason"), failures.items())
    write_csv(args.output, COLUMNS, (rows[s][:5] for s in symbols if s in rows))
    currencies = {s: row[5] for s, row in rows.items()}
    print(f"Saved {args.output}, {len(failures)} failures in {args.failures}")
    valid = validate(args.output, symbols, currencies, args.currency)
    with db:
        history.finish(db, rows.values(), len(failures))
        db.execute("UPDATE run SET finished = 1")
    return 0 if valid else 1


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument(
        "--input", type=Path, help="CSV with symbol column (omit for examples)"
    )
    parser.add_argument(
        "--output", type=Path, default=Path("stocks.csv"), help="stock CSV"
    )
    parser.add_argument(
        "--failures", type=Path, help="failure CSV (default OUTPUT_STEM.failures.csv)"
    )
    parser.add_argument(
        "--currency", type=str.upper, help="expected three-letter statement currency"
    )
    parser.add_argument(
        "--delay", type=float, default=1, help="minimum seconds between request starts"
    )
    parser.add_argument(
        "--retries", type=int, default=2, help="extra attempts per ticker (0-10)"
    )
    parser.add_argument(
        "--backoff",
        type=float,
        default=2,
        help="first retry wait in seconds, doubles to 60",
    )
    parser.add_argument(
        "--stop-on-refusal",
        action="store_true",
        help="Stop on the first HTTP or provider refusal, including redirects",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--resume",
        action="store_true",
        help="reuse successes even after a completed run",
    )
    mode.add_argument(
        "--fresh", action="store_true", help="discard even an unfinished checkpoint"
    )
    commands = parser.add_subparsers(dest="command")
    for name in ("report", "changes"):
        cmd = commands.add_parser(name, help="Read completed snapshots offline")
        cmd.add_argument(
            "--database",
            type=Path,
            help="SQLite file (default: --output path plus .sqlite3)",
        )
        if name == "report":
            cmd.add_argument(
                "--html",
                type=Path,
                default=Path("report.html"),
                help="HTML destination",
            )
    args = parser.parse_args(argv)
    if args.command:
        args.database = args.database or Path(str(args.output) + ".sqlite3")
        print(f"Reading {args.database}")
        try:
            with closing(
                sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
            ) as db:
                db.execute("BEGIN")
                runs = history.latest(db)
                missing = []
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='missing'"
                ).fetchone():
                    missing = db.execute(
                        "SELECT symbol,reason FROM missing WHERE run_id=(SELECT max(id) FROM snapshots WHERE completed IS NOT NULL) ORDER BY symbol"
                    ).fetchall()
            if args.command == "changes":
                history.changes(runs)
            else:
                from report import render

                if args.html.suffix.lower() != ".html" or (
                    args.html.exists() and args.html.samefile(args.database)
                ):
                    parser.error("Choose a separate .html destination")
                page = render(
                    *runs[0],
                    previous=runs[1] if len(runs) > 1 else None,
                    missing=missing,
                )
                with NamedTemporaryFile(dir=args.html.parent, delete=False) as stream:
                    temp = Path(stream.name)
                try:
                    temp.write_text(page, encoding="utf-8")
                    temp.replace(args.html)
                finally:
                    temp.unlink(missing_ok=True)
                print(f"Saved {args.html}")
            return 0
        except (sqlite3.Error, OSError, ValueError) as exc:
            parser.error(str(exc))
    if (
        not 0 <= args.retries <= 10
        or not 0 < args.backoff <= 60
        or not 0 < args.delay <= 60
    ):
        parser.error("Use 0-10 retries and waits greater than 0 and at most 60 seconds")
    if args.currency is not None and not history.currency(args.currency):
        parser.error("Expected a three-letter currency code")
    args.failures = args.failures or args.output.with_suffix(".failures.csv")
    checkpoint = Path(str(args.output) + ".sqlite3")
    paths = [args.output, args.failures, checkpoint]
    if args.input:
        paths.append(args.input)
    if len({path.resolve() for path in paths}) != len(paths):
        parser.error("Input, output, failures and checkpoint must be different files")
    try:
        symbols = load_tickers(args.input)
        with (
            closing(sqlite3.connect(checkpoint)) as db,
            (Polite if args.stop_on_refusal else PacedSession)(args.delay) as session,
        ):
            return run(db, symbols, args, Yahoo(session))
    except (OSError, ValueError, sqlite3.Error, csv.Error) as exc:
        parser.error(str(exc))
    except StopCapture as exc:
        print(f"Stopped on {exc}. No more requests sent.")
        return 1
    except KeyboardInterrupt:
        print("Interrupted. Run again with --resume to continue.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
