import io
import sqlite3
import tempfile
import unittest
from contextlib import chdir, closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import history
import pipeline
from report import render
from yahoo import MissingData, parse


def fixture(symbol="AAA", price=None):
    income = pd.DataFrame(
        [
            {
                "symbol": symbol,
                "asOfDate": f"{year}-12-31",
                "periodType": "12M",
                "currencyCode": "USD",
                "TotalRevenue": sales,
                "NetIncome": 20,
                "OperatingIncome": 30,
            }
            for year, sales in [(2023, 80), (2024, 100)]
        ]
    )
    return parse(
        symbol,
        income,
        {symbol: {"sector": "Tech", "industry": "Tools"}},
        {symbol: price or {}},
    )


class Review(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.fetch = self.enterContext(patch("pipeline.Yahoo")).return_value
        self.fetch.side_effect = fixture

    def test_restart_during_publication_does_not_repeat_exhausted_tickers(self):
        self.fetch.side_effect = [MissingData("missing revenue")] + [
            fixture(s) for s in pipeline.EXAMPLES[1:]
        ]
        with patch("pipeline.validate", side_effect=KeyboardInterrupt):
            self.assertEqual(pipeline.main(["--retries", "0"]), 130)
        self.fetch.reset_mock()
        self.fetch.side_effect = fixture
        result = pipeline.main(["--retries", "0"])
        self.fetch.assert_not_called()
        self.assertEqual(result, 1)
        self.assertEqual(pipeline.main(["--resume"]), 0)
        self.fetch.assert_called_once_with("AAPL")

    def test_recompute_ratios_from_raw_inputs(self):
        pipeline.main([])
        with closing(sqlite3.connect("stocks.csv.sqlite3")) as db:
            row = history.latest(db)[0][2]["AAPL"]
            self.assertEqual(row.operating_income / row.revenue, row.operating_margin)
            self.assertEqual(row.annual_new / row.annual_old - 1, row.growth)

    def test_wrong_quote(self):
        row = fixture(price={"symbol": "BBB", "marketCap": 1000, "currency": "EUR"})
        self.assertIsNone(row.market_cap)

    def test_half_quote(self):
        self.assertEqual(
            fixture(price={"currency": ["USD"], "marketCap": True}).revenue, 100
        )
        self.assertIsNone(fixture(price={"marketCap": True}).market_cap)

    def test_ambiguous_statement(self):
        rows = pd.DataFrame(
            [
                {
                    "symbol": "AAA",
                    "asOfDate": "2025-01-01",
                    "TotalRevenue": 10,
                    "currencyCode": c,
                }
                for c in ["USD", "EUR"]
            ]
        )
        with self.assertRaises(MissingData):
            parse("AAA", rows, {"AAA": {"sector": "A", "industry": "B"}})

    def test_bad_code(self):
        self.assertFalse(history.currency("ZZZ"))

    def test_late_and_missing(self):
        page = render("2026-12-29", 0, {"AAA": fixture()})
        self.assertIn("Late statement", page)
        self.assertIn("Missing prices", page)

    def test_report_does_not_truncate_previous_on_error(self):
        pipeline.main([])
        path = Path("report.html")
        path.write_text("old")
        original = Path.write_text

        def crash(file, *args, **kw):
            original(file, "partial")
            raise OSError("full disk")

        with patch.object(Path, "write_text", crash), redirect_stderr(io.StringIO()):
            try:
                pipeline.main(["report"])
            except SystemExit:
                pass
        self.assertNotEqual(path.read_text(), "partial")

    def test_upgrade_and_resume_legacy_checkpoint(self):
        with closing(sqlite3.connect("stocks.csv.sqlite3")) as db:
            import json

            db.execute("CREATE TABLE run(symbols TEXT,finished INTEGER)")
            db.execute(
                "CREATE TABLE results(symbol TEXT PRIMARY KEY,data TEXT,error TEXT)"
            )
            db.execute("INSERT INTO run VALUES (?,0)", (json.dumps(pipeline.EXAMPLES),))
            db.execute(
                "INSERT INTO results VALUES ('AAPL',?,NULL)",
                (json.dumps(fixture("AAPL")[:6]),),
            )
            db.commit()
        self.assertEqual(pipeline.main([]), 0)
        self.assertEqual(self.fetch.call_count, 4)
        self.assertEqual(pipeline.main(["report"]), 0)
        self.assertIn("Missing prices", Path("report.html").read_text())

    def test_cross_currency_summary_and_totals(self):
        a = fixture("A")
        b = fixture("B")._replace(currency="EUR", revenue=700)
        prev = {"A": a._replace(currency="GBP"), "B": b}
        page = render(
            "2025-01-02", 0, {"A": a, "B": b}, previous=("2025-01-01", 0, prev)
        )
        self.assertIn("1 were not comparable", page)
        self.assertIn("EUR total", page)
        self.assertIn("USD total", page)
        self.assertNotIn("800.00", page)
