import io
import os
import sqlite3
import tempfile
import unittest
from contextlib import chdir, closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import history
import pipeline
from report import render
from sample import DATE, ROOT, recorded, sample, stock


@unittest.skipIf(os.getenv("SYNTHETIC_ONLY"), "Local Yahoo recordings")
class RecordedDataTests(unittest.TestCase):
    def test_financials(self):
        data = sample()
        self.assertEqual(list(data), pipeline.EXAMPLES)
        a = data["AAPL"]
        self.assertEqual(a.net_income, 132175000000)
        self.assertAlmostEqual(a.net_margin, 132175 / 478834)
        self.assertAlmostEqual(a.operating_margin, 158063 / 478834)
        self.assertEqual(a.market_cap, 4988898115584)
        self.assertEqual((a.quote_currency, a.quote_date), ("USD", DATE))
        self.assertAlmostEqual(a.growth, 478834 / 416161 - 1)
        self.assertEqual(data["MSFT"].growth_end, "2026-06-30")
        self.assertEqual(data["MSFT"].statement_date, "2026-09-30")

    def test_missing_and_changed_currency(self):
        data = recorded()["AAPL"]
        data["price"] = {}
        for row in data["income"]:
            row.pop("NetIncome")
            row["OperatingRevenue"] = 0
            if row["asOfDate"] == "2025-09-30":
                row["currencyCode"] = "EUR"
                row["OperatingRevenue"] = 1
        a = stock("AAPL", data)
        self.assertEqual(a.revenue, 0)
        for field in (
            a.net_income,
            a.net_margin,
            a.operating_margin,
            a.market_cap,
            a.growth,
        ):
            self.assertIsNone(field)
        self.assertIn('data-label="Market value">—', render(DATE, 0, {"AAPL": a}))

    def test_sample_reproducible(self):
        page = render(DATE, 0, sample())
        self.assertEqual(
            page, (ROOT / "docs" / f"sample-{DATE}.html").read_text(encoding="utf-8")
        )
        for text in (
            "Yahoo Finance",
            DATE,
            "Not financial advice",
            "825.28B",
            "2025-09-30",
            "15.06%",
            "<svg",
            'type="search"',
        ):
            self.assertIn(text, page)
        self.assertNotIn("https:", page)

    def test_separate_totals_and_escaping(self):
        rows = sample()
        rows["AAPL"] = rows["AAPL"]._replace(
            currency="EUR", sector="<script>bad()</script>"
        )
        rows["MSFT"] = rows["MSFT"]._replace(currency="")
        page = render(DATE, 0, rows)
        self.assertIn("EUR total", page)
        self.assertIn("USD total", page)
        self.assertIn("478.83B", page)
        self.assertIn("1.51T", page)
        self.assertNotIn("2.33T", page)
        self.assertIn("excluded from totals · 1", page)
        self.assertNotIn("<script>bad()", page)
        self.assertIn("&lt;script&gt;", page)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(folder))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.rows = (
            {
                s: history.Stock(
                    s, "2025-01-01", 500, "Tech", "Tools", "USD", market_cap=1000
                )
                for s in pipeline.EXAMPLES
            }
            if os.getenv("SYNTHETIC_ONLY")
            else sample()
        )
        self.fetch = self.enterContext(patch("pipeline.Yahoo")).return_value
        self.fetch.side_effect = self.rows.__getitem__
        self.db = self.enterContext(closing(sqlite3.connect("stocks.csv.sqlite3")))

    def test_resume_and_changes(self):
        self.assertEqual(pipeline.main([]), 0)
        self.assertEqual(pipeline.main(["--resume"]), 0)
        self.assertEqual(self.fetch.call_count, 5)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM history").fetchone(), (5,)
        )
        self.assertEqual(pipeline.main(["changes"]), 0)
        self.assertIn("Two completed", self.output.getvalue())
        a = self.rows["AAPL"]
        self.rows["AAPL"] = a._replace(revenue=a.revenue + 100, market_cap=None)
        self.assertEqual(pipeline.main([]), 0)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM history").fetchone(), (10,)
        )
        self.assertEqual(history.latest(self.db)[1][2]["AAPL"], a)
        self.fetch.reset_mock()
        self.assertEqual(pipeline.main(["changes"]), 0)
        self.assertIn("(+100.00)", self.output.getvalue())
        self.assertIn("market_cap", self.output.getvalue())
        self.assertEqual(pipeline.main(["report", "--html", "offline.html"]), 0)
        self.assertIn('data-label="Market value">—', Path("offline.html").read_text())
        self.fetch.assert_not_called()

    def test_changes_with_missing_and_cross_currency(self):
        a = self.rows["AAPL"]
        b = a._replace(currency="EUR", revenue=a.revenue + 100)
        history.changes(
            [
                (DATE, 1, {"AAPL": b, "META": self.rows["META"]}),
                (DATE, 0, {"AAPL": a, "MSFT": self.rows["MSFT"]}),
            ]
        )
        out = self.output.getvalue()
        self.assertIn("USD →", out)
        self.assertIn("EUR", out)
        self.assertNotIn("+100.00", out)
        self.assertIn("META newly available", out)
        self.assertIn("MSFT absent or failed", out)

    def test_interrupted_run_is_invisible_and_recovers(self):
        pipeline.main([])
        self.fetch.side_effect = [self.rows["AAPL"], KeyboardInterrupt]
        self.assertEqual(pipeline.main([]), 130)
        self.assertEqual(len(history.latest(self.db)), 1)
        self.fetch.side_effect = self.rows.__getitem__
        pipeline.main([])
        self.assertEqual(len(history.latest(self.db)), 2)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM history").fetchone(), (10,)
        )
