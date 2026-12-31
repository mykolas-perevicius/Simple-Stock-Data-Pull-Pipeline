"""Invented examples for the external accuracy review. No network or recorded data."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import chdir, closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from bs4 import BeautifulSoup

import audit
import history
import pipeline
import prices
import report
from yahoo import parse

START = "2025-01-10T12:00:00+00:00"
LATER = "2025-01-11T12:00:01+00:00"


def year(day, **values):
    return {"asOfDate": day, "periodType": "12M", "currencyCode": "USD", **values}


def stock(*years, symbol="AAA", code="USD"):
    rows = years or (
        year("2023-12-31", TotalRevenue=50),
        year("2024-12-31", TotalRevenue=100),
    )
    return parse(
        symbol,
        pd.DataFrame(rows).assign(symbol=symbol),
        {symbol: {"sector": "Tech", "industry": "Tools"}},
        {
            symbol: {
                "currency": code,
                "regularMarketTime": "2025-01-09",
                "marketCap": 5000000,
            }
        },
    )


def figures(current, old=None):
    with closing(sqlite3.connect(":memory:")) as db:
        for r in [old, current] if old else [current]:
            pipeline.prepare(db, [r.symbol], False, True)
            with db:
                history.finish(db, [r], 0)
        return audit.audit(db)


class Resume(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.err = self.enterContext(redirect_stderr(io.StringIO()))
        self.fetch = self.enterContext(patch("pipeline.Yahoo")).return_value
        self.clock = self.enterContext(patch("history.now", return_value=START))
        self.fetch.side_effect = [stock(symbol="AAPL"), KeyboardInterrupt]
        self.assertEqual(pipeline.main([]), 130)
        self.fetch.reset_mock()
        self.fetch.side_effect = lambda s: stock(symbol=s)
        self.clock.return_value = LATER

    def test_old_run_refused_before_fetch(self):
        with self.assertRaises(SystemExit):
            pipeline.main([])
        self.fetch.assert_not_called()
        self.assertIn(START, self.err.getvalue())
        self.assertIn("--resume", self.err.getvalue())
        self.assertIn("--fresh", self.err.getvalue())
        self.assertFalse(Path("stocks.csv").exists())
        self.assertEqual(pipeline.main(["--fresh"]), 0)
        self.assertEqual(self.fetch.call_count, 5)

    def test_explicit_resume_prints_original_start(self):
        self.assertEqual(pipeline.main(["--resume"]), 0)
        self.assertIn(START, self.out.getvalue())
        self.assertEqual(self.fetch.call_count, 4)
        with closing(sqlite3.connect("stocks.csv.sqlite3")) as db:
            self.assertEqual(audit.audit(db)["date"], START)

    def test_exactly_one_day_auto_resume_prints_start(self):
        self.clock.return_value = "2025-01-11T13:00:00+01:00"
        self.assertEqual(pipeline.main([]), 0)
        self.assertEqual(self.fetch.call_count, 4)
        self.assertIn(START, self.out.getvalue())

    def test_output_controls_report_and_changes(self):
        pipeline.main(["--fresh"])
        Path("input.csv").write_text("symbol\nMYPORTFOLIO\n")
        pipeline.main(["--input", "input.csv", "--output", "portfolio.csv"])
        pipeline.main(["--output", "portfolio.csv", "report"])
        self.assertIn("MYPORTFOLIO", Path("report.html").read_text())
        pipeline.main(["--output", "portfolio.csv", "changes"])
        self.assertEqual(self.out.getvalue().count("Reading portfolio.csv.sqlite3"), 2)


class Accuracy(unittest.TestCase):
    def test_gbp_cap_is_pounds(self):
        r = stock(code="GBp")
        self.assertEqual((r.market_cap, r.quote_currency), (5000000, "GBP"))
        self.assertIn("5.00M GBP", report.line(r, START))

    def test_legacy_london_quote_label(self):
        r = stock()._replace(quote_currency="GBp")
        self.assertEqual(figures(r)["rows"]["AAA"]["quote_currency"], "GBP")
        self.assertIn("5.00M GBP", report.render(START, 0, {"AAA": r}))

    def test_london_pence_closes(self):
        chart = {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "symbol": "AAA",
                            "currency": "GBp",
                            "exchangeName": "LSE",
                        },
                        "timestamp": [1736330400, 1736416800],
                        "indicators": {"adjclose": [{"adjclose": [150, 175]}]},
                    }
                ]
            }
        }
        for code in ("GBP", "GBp"):
            result = json.loads(prices.daily("AAA", chart, START, code))
            self.assertEqual(result.get("currency"), "GBP")
            self.assertEqual(result["points"]["2025-01-09"], 1.75)
        self.assertEqual(prices.daily("AAA", chart, START, "USD"), "{}")

    def test_shared_growth_field(self):
        r = stock(
            year("2023-12-31", TotalRevenue=200, OperatingRevenue=100),
            year("2024-12-31", OperatingRevenue=120),
        )
        self.assertAlmostEqual(r.growth, 0.2)
        self.assertEqual(r.growth_field, "OperatingRevenue")
        self.assertEqual(figures(r)["rows"]["AAA"]["growth_field"], "OperatingRevenue")

    def test_disjoint_growth_fields(self):
        r = stock(
            year("2023-12-31", TotalRevenue=100),
            year("2024-12-31", OperatingRevenue=200),
        )
        self.assertIsNone(r.growth)
        self.assertIsNone(figures(r)["rows"]["AAA"]["growth"])

    def test_share_classes_notice(self):
        tag = BeautifulSoup(
            report.sectors("USD", [stock(symbol=s) for s in ("X.A", "X.B")]),
            "html.parser",
        )
        self.assertIn("share classes", tag.section.get_text().lower())
        self.assertIn("share classes", figures(stock())["totals_note"].lower())

    def test_no_zero_headline(self):
        old = stock()
        new = old._replace(market_cap=0, quote_date="2025-01-10")
        self.assertNotIn(
            "market value changed",
            report.summary(LATER, {"AAA": new}, (START, 0, {"AAA": old})),
        )

    def test_audit_no_zero_headline(self):
        old = stock()
        self.assertEqual(
            figures(old._replace(market_cap=0, quote_date="2025-01-10"), old)[
                "market_moves"
            ],
            {},
        )

    def test_negative_revenue(self):
        r = stock(
            year("2024-12-31", TotalRevenue=-50, NetIncome=-20, OperatingIncome=-15)
        )
        self.assertEqual((r.net_margin, r.operating_margin), (None, None))

    def test_audit_negative_revenue(self):
        r = stock()._replace(revenue=-50, net_income=-20, operating_income=-15)
        checked = figures(r)["rows"]["AAA"]
        self.assertEqual(
            (checked["net_margin"], checked["operating_margin"]), (None, None)
        )

    def test_quality(self):
        r = stock()._replace(
            prices=json.dumps(
                {"points": {"2025-01-08": 100, "2025-01-09": 50, "2025-01-10": None}}
            )
        )
        page = BeautifulSoup(report.render(START, 0, {"AAA": r}), "html.parser")
        section = page.find(id="quality")
        self.assertIsNotNone(section)
        for text in (
            "Data quality",
            "Missing prices",
            "Stale quotes",
            "Possible split",
            "Fields left blank",
        ):
            self.assertIn(text, section.text)
        self.assertIn("2025-01-09", report.quality(r, START))
        self.assertEqual(figures(r)["quality"]["split_like"], ["AAA"])

    def test_no_split_across_gap(self):
        r = stock()._replace(
            prices=json.dumps(
                {"points": {"2025-01-08": 100, "2025-01-09": None, "2025-01-10": 50}}
            )
        )
        self.assertNotIn("Possible split", report.quality(r, START))

    def test_old_growth_without_field(self):
        raw = history.Stock(*stock()[:20])
        self.assertNotIn("100.00%", report.render(START, 0, {"AAA": raw}))
        self.assertIsNone(figures(raw)["rows"]["AAA"]["growth"])


class Guards(unittest.TestCase):
    def test_movement_guards(self):
        old = stock()
        for day, code, allowed in [
            ("2025-01-10", "USD", True),
            ("2025-01-09", "USD", False),
            ("2025-01-08", "USD", False),
            ("", "USD", False),
            ("2025-01-10", "EUR", False),
        ]:
            with self.subTest(day=day, code=code):
                new = old._replace(
                    quote_date=day, quote_currency=code, market_cap=6000000
                )
                text = report.summary(LATER, {"AAA": new}, (START, 0, {"AAA": old}))
                self.assertEqual("market value changed" in text, allowed)
                self.assertEqual(bool(figures(new, old)["market_moves"]), allowed)

    def test_missing_prior_date_and_unknown_currency(self):
        for old in (stock()._replace(quote_date=""), stock(code="ZZZ")):
            new = old._replace(quote_date="2025-01-10", market_cap=6000000)
            text = report.summary(LATER, {"AAA": new}, (START, 0, {"AAA": old}))
            self.assertNotIn("market value changed", text)
            self.assertFalse(figures(new, old)["market_moves"])

    def test_unordered_years(self):
        r = stock(
            year("2024-12-31", TotalRevenue=120),
            year("2022-12-31", TotalRevenue=10),
            year("2023-12-31", TotalRevenue=100),
        )
        self.assertEqual(r.revenue, 120)
        self.assertAlmostEqual(r.growth, 0.2)

    def test_year_length_and_currency(self):
        for days in (349, 350, 380, 381):
            end = (
                (pd.Timestamp("2023-01-01") + pd.Timedelta(days, "D"))
                .date()
                .isoformat()
            )
            r = stock(year("2023-01-01", TotalRevenue=80), year(end, TotalRevenue=100))
            self.assertEqual(r.growth is not None, days in (350, 380))
        self.assertIsNone(
            stock(
                year("2023-12-31", TotalRevenue=10, currencyCode="EUR"),
                year("2024-12-31", TotalRevenue=100),
            ).growth
        )

    def test_session_window(self):
        dates = prices.sessions("XNYS", START)
        self.assertEqual(len(dates), 63)
        self.assertEqual(dates[-1], "2025-01-08")

    def test_symbol_and_json_escaping(self):
        symbol = "A<&</script>"
        r = stock(symbol=symbol)
        page = report.render(START, 0, {symbol: r})
        self.assertNotIn(symbol, page)
        self.assertIn(r"\u003c", report.compact([r], START))
        self.assertIn("A&lt;&amp;&lt;/script&gt;", report.line(r, START))
        self.assertIn("A&lt;&amp;&lt;/script&gt;", report.growth([r]))
        text = report.summary(
            LATER,
            {symbol: r._replace(quote_date="2025-01-10", market_cap=6000000)},
            (START, 0, {symbol: r}),
        )
        self.assertIn("A&lt;&amp;&lt;/script&gt;", text)


class ReviewRegressions(unittest.TestCase):
    def test_legacy_audit_checks_safe_output(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            chdir(folder),
            patch("pipeline.Yahoo") as src,
            redirect_stdout(io.StringIO()),
        ):
            # Shape of the last pre-upgrade checkpoint, with no field provenance.
            src.return_value.side_effect = lambda s: stock(symbol=s)[:20]
            pipeline.main([])
            pipeline.main(["report"])
            with closing(sqlite3.connect("stocks.csv.sqlite3")) as db:
                result = audit.verify(db, Path("."))
                self.assertIsNone(result["rows"]["AAPL"]["growth"])
                audit.verify_html(db, Path("report.html").read_text(), result)

    def test_ratio_boundary_consistent(self):
        r = stock()._replace(
            prices=json.dumps({"points": {"2025-01-08": 100, "2025-01-09": 206}})
        )
        self.assertIn("Possible split", report.quality(r, START))
        self.assertEqual(figures(r)["quality"]["split_like"], ["AAA"])

    def test_extra_headline_rejected(self):
        with closing(sqlite3.connect(":memory:")) as db:
            row = stock()
            pipeline.prepare(db, ["AAA"], False, True)
            with db:
                history.finish(db, [row], 0)
            page = report.render(*history.latest(db)[0])
            tampered = page.replace(
                "First snapshot.", "AAA market value changed -100.00%. First snapshot."
            )
            with self.assertRaises(AssertionError):
                audit.verify_html(db, tampered, audit.audit(db))
