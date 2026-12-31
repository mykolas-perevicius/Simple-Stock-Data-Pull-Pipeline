"""Terminate a real writer without unwinding SQLite or file context managers."""

import csv
import io
import os
import sqlite3
import tempfile
import unittest
from contextlib import chdir, closing, redirect_stdout
from multiprocessing import get_context
from pathlib import Path
from unittest.mock import patch

import pipeline
from history import Stock


def fetch(symbol):
    return Stock(symbol, "2025-01-01", 100, "Sector", "Industry", "USD")


def terminate(stage):
    original = pipeline.write_csv

    def publish(path, *args):
        original(path, *args)
        if path.name == stage:
            os._exit(71)

    pipeline.write_csv = publish
    connect = sqlite3.connect

    def open_db(*args):
        db = connect(*args)

        def trace(sql):
            if sql.startswith(stage):
                os._exit(71)

        db.set_trace_callback(trace)
        return db

    sqlite3.connect = open_db
    with patch("pipeline.Yahoo") as client:
        client.return_value.side_effect = fetch
        pipeline.main([])
    os._exit(72)


class Crash(unittest.TestCase):
    def test_resume_at_write_boundaries(self):
        for stage in (
            "INSERT INTO run",
            "INSERT OR REPLACE INTO results",
            "stocks.failures.csv",
            "stocks.csv",
            "INSERT OR REPLACE INTO history",
            "UPDATE snapshots SET completed",
            "UPDATE run SET finished = 1",
        ):
            with (
                self.subTest(stage=stage),
                tempfile.TemporaryDirectory() as temp,
                chdir(temp),
                redirect_stdout(io.StringIO()),
            ):
                writer = get_context("spawn").Process(target=terminate, args=(stage,))
                writer.start()
                writer.join(30)
                if writer.is_alive():
                    writer.kill()
                    writer.join()
                self.assertEqual(writer.exitcode, 71)
                with patch("pipeline.Yahoo") as client:
                    client.return_value.side_effect = fetch
                    self.assertEqual(pipeline.main([]), 0)
                    if stage.startswith(
                        ("stocks", "UPDATE", "INSERT OR REPLACE INTO history")
                    ):
                        client.return_value.assert_not_called()
                with closing(sqlite3.connect("stocks.csv.sqlite3")) as db:
                    self.assertEqual(
                        db.execute("SELECT count(*) FROM snapshots").fetchone(), (1,)
                    )
                    self.assertEqual(
                        db.execute("SELECT count(*) FROM history").fetchone(), (5,)
                    )
                    self.assertEqual(
                        db.execute("PRAGMA integrity_check").fetchone(), ("ok",)
                    )
                with Path("stocks.csv").open() as stream:
                    self.assertEqual(
                        [row["symbol"] for row in csv.DictReader(stream)],
                        pipeline.EXAMPLES,
                    )
