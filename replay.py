"""Offline scale test. Uses normalized records, simulated transport and real disk writes."""

import argparse
import json
import os
import random
import resource
import signal
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import audit
import history
import pipeline
from history import Stock
from report import render
from yahoo import MissingData

SIZE = 5000
SYMBOLS = [f"SIM{i:04}" for i in range(SIZE)]


class Replay:
    def __init__(self, data, mode):
        self.rows = [Stock(**r) for r in data["stocks"]]
        self.mode = mode
        self.attempts = {}
        self.rng = random.Random(4321)
        self.faults = self.rng.sample(SYMBOLS, 300)

    def __call__(self, symbol):
        i = int(symbol[3:])
        attempt = self.attempts.get(symbol, 0)
        self.attempts[symbol] = attempt + 1
        row = self.rows[i % len(self.rows)]._replace(symbol=symbol)
        if self.mode == "fault" and symbol in self.faults:
            group = self.faults.index(symbol) // 50
            if group == 0 and attempt == 0:
                raise TimeoutError
            if group == 1 and attempt < 2:
                raise ConnectionRefusedError
            if group == 2:
                return row._replace(market_cap=None, quote_date="", prices="{}")
            if group == 3:
                raise MissingData("delisted")
            if group == 4:
                raise MissingData("renamed symbol; mapping unverified")
            if group == 5:
                raise MissingData("missing revenue")
        # Vary the final observation without altering the recorded comparison window.
        payload = json.loads(row.prices)
        points = payload["points"]
        if self.mode == "earlier":
            points = {k: points[k] for k in sorted(points)[:-5]}
            payload["points"] = points
            row = row._replace(quote_date=max(points), market_cap=row.market_cap * 0.98)
        elif i % 37 == 0:
            points[max(points)] *= 1.25
        return row._replace(prices=json.dumps(payload, separators=(",", ":")))


def worker(source, mode, stop):
    data = json.loads(source.read_text())
    replay = Replay(data, mode)
    Path("input.csv").write_text("symbol\n" + "\n".join(SYMBOLS))
    dbfile = Path("stocks.csv.sqlite3")
    with closing(sqlite3.connect(dbfile)) as db:
        checkpoint = (
            {s for (s,) in db.execute("SELECT symbol FROM results")}
            if mode == "fault"
            and db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='results'"
            ).fetchone()
            else set()
        )
        if stop:

            def trace(statement):
                if (
                    statement.startswith("INSERT OR REPLACE INTO results")
                    and SYMBOLS[stop] in statement
                ):
                    os.kill(os.getpid(), signal.SIGKILL)

            db.set_trace_callback(trace)
        stamp = data["stamp"]
        if mode == "earlier":
            stamp = sorted(json.loads(replay.rows[0].prices)["points"])[-6] + stamp[10:]
        start = time.perf_counter()
        with (
            patch("pipeline.Yahoo", return_value=replay),
            patch("pipeline.sqlite3.connect", return_value=db),
            patch("history.now", return_value=stamp),
            patch("pipeline.time.sleep", lambda _: None),
        ):
            result = pipeline.main(["--input", "input.csv"])
        elapsed = time.perf_counter() - start
    assert result == (1 if mode == "fault" else 0)
    assert set(replay.attempts) == set(SYMBOLS) - checkpoint
    print(
        json.dumps(
            {
                "seconds": elapsed,
                "peak_MiB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                "reused": len(checkpoint),
            }
        )
    )


def run(path, source, mode, stop=0):
    path.mkdir(exist_ok=True)
    start = time.perf_counter()
    p = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            str(source),
            "--worker",
            mode,
            "--stop",
            str(stop),
        ],
        cwd=path,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if stop:
        assert p.returncode == -signal.SIGKILL, p.stderr
        return
    assert p.returncode == 0, p.stderr
    result = json.loads(p.stdout.splitlines()[-1])
    result["wall"] = time.perf_counter() - start
    return result


def trial(root, source, task):
    idx, stop = task
    path = root / f"trial-{idx}"
    start = time.perf_counter()
    run(path, source, "fault", stop)
    result = run(path, source, "fault")
    assert result["reused"] == stop
    result["total"] = time.perf_counter() - start
    dbpath = path / "stocks.csv.sqlite3"
    with closing(sqlite3.connect(dbpath)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT count(*) FROM snapshots").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM history").fetchone() == (4850,)
        failed = db.execute(
            "SELECT symbol,reason FROM missing ORDER BY symbol"
        ).fetchall()
        report = render(*history.latest(db)[0], missing=failed)
        audit.verify_html(db, report, audit.verify(db, path))
    result["database"] = dbpath.stat().st_size
    print(idx, result, flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", choices=("fault", "earlier", "complete"))
    parser.add_argument("--stop", type=int, default=0)
    parser.add_argument("--trials", type=int, default=20)
    args = parser.parse_args()
    if args.worker:
        worker(args.source, args.worker, args.stop)
    else:
        root = args.output.resolve()
        root.mkdir()
        source = args.source.resolve()
        for mode in ("earlier", "complete"):
            print(mode, run(root, source, mode), flush=True)
        stops = random.Random(7391).sample(range(2100, 2901), args.trials)
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda t: trial(root, source, t), enumerate(stops)))
        (root / "results.json").write_text(json.dumps(results, indent=2))
