import csv
import io
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

import pipeline
from validation import COLUMNS, validate
from yahoo import MissingData, PacedSession, Yahoo, parse


def good(symbol):
    return symbol, "2025-12-31", 100, "Tech", "Hardware", "USD"


def read(name):
    with open(name, newline="") as stream:
        return list(csv.reader(stream))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(folder))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.fetch = self.enterContext(patch("pipeline.Yahoo")).return_value
        self.fetch.side_effect = good

    def test_default(self):
        self.assertEqual(pipeline.main([]), 0)
        header, *rows = read("stocks.csv")
        self.assertEqual(header, list(COLUMNS))
        self.assertEqual([r[0] for r in rows], pipeline.EXAMPLES)
        self.assertEqual(len(read("stocks.failures.csv")), 1)

    def test_restart_5000(self):
        symbols = [f"S{i}" for i in range(5000)]
        Path("in.csv").write_text("symbol\n" + "\n".join(symbols) + "\n s0 \n")
        args = ["--input", "in.csv", "--output", "out.csv"]

        def interrupt(symbol):
            if symbol == "S2500":
                raise KeyboardInterrupt
            return good(symbol)

        self.fetch.side_effect = interrupt
        self.assertEqual(pipeline.main(args), 130)
        self.assertFalse(Path("out.csv").exists())
        with self.assertRaises(SystemExit):
            pipeline.main(["--output", "out.csv"])
        self.fetch.reset_mock()
        self.fetch.side_effect = good
        self.assertEqual(pipeline.main(args), 0)
        self.assertEqual([c.args[0] for c in self.fetch.call_args_list], symbols[2500:])
        self.assertEqual([r[0] for r in read("out.csv")[1:]], symbols)

    @patch("pipeline.time.sleep")
    def test_retry_and_recover(self, sleep):
        def fail(symbol):
            if symbol == "MSFT":
                raise TimeoutError("sensitive details")
            return good(symbol)

        self.fetch.side_effect = fail
        self.assertEqual(pipeline.main([]), 1)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 4])
        report = read("stocks.failures.csv")
        self.assertEqual(report[1][0], "MSFT")
        self.assertIn("TimeoutError", report[1][1])
        self.assertNotIn("sensitive", str(report))
        self.assertEqual(len(read("stocks.csv")), 5)
        self.fetch.reset_mock()
        self.fetch.side_effect = good
        self.assertEqual(pipeline.main(["--resume"]), 0)
        self.fetch.assert_called_once_with("MSFT")
        self.assertEqual(len(read("stocks.failures.csv")), 1)

    def test_all_failed(self):
        self.fetch.side_effect = MissingData("missing revenue")
        self.assertEqual(pipeline.main(["--retries", "0"]), 1)
        self.assertEqual(read("stocks.csv"), [list(COLUMNS)])
        self.assertEqual(len(read("stocks.failures.csv")), 6)

    def test_bad_options(self):
        for args in (
            ["--delay", "nan"],
            ["--retries", "-1"],
            ["--resume"],
            ["--input", "stocks.csv"],
            ["--currency", "US"],
        ):
            with self.assertRaises(SystemExit):
                pipeline.main(args)
        self.fetch.assert_not_called()

    def test_validation(self):
        path = Path("test.csv")
        pipeline.write_csv(path, COLUMNS, [good("A")[:5], good("B")[:5]])
        for codes in ({"A": "USD"}, {"A": "USD", "B": "EUR"}, {"A": "US", "B": "US"}):
            self.assertFalse(validate(path, ["A", "B"], codes))
        self.assertFalse(validate(path, ["A", "B"], {"A": "USD", "B": "USD"}, "EUR"))
        pipeline.write_csv(path, COLUMNS, [good("A")[:5], ("A", "", "", "Tech", "")])
        self.assertFalse(validate(path, ["A", "B"], {"A": "USD"}))
        self.assertIn("duplicates 1, missing symbols 1", self.out.getvalue())
        self.assertIn("'industry': 1", self.out.getvalue())


class YahooTests(unittest.TestCase):
    def test_statement(self):
        frame = pd.DataFrame(
            {
                "symbol": ["A", "A"],
                "asOfDate": ["2025-12-31", "2024-12-31"],
                "TotalRevenue": [None, 5],
                "OperatingRevenue": [100, 1],
                "currencyCode": ["USD", "EUR"],
            }
        ).set_index("symbol")
        profile = {"A": {"sector": "Tech", "industry": "Hardware"}}
        self.assertEqual(parse("A", frame, profile)[:6], good("A"))
        for income, profiles in [
            (frame, {"A": "error"}),
            ("error", profile),
            (frame.drop(columns="OperatingRevenue"), profile),
        ]:
            with self.assertRaises(MissingData):
                parse("A", income, profiles)

    @patch("yahoo.time.sleep")
    @patch("yahoo.time.monotonic", return_value=10)
    @patch("yahoo.Session.request")
    def test_pacing(self, request, clock, sleep):
        with PacedSession(1) as session:
            session.get("https://example.invalid")
            session.get("https://example.invalid")
        sleep.assert_called_once_with(1)
        self.assertEqual(request.call_count, 2)

    @patch("yahoo.Session.request")
    def test_yahooquery_with_invented_http_responses(self, request):
        def response(symbol, field, result):
            item = Mock(url=f"https://example.invalid/{symbol}?symbol={symbol}")
            item.json.return_value = {field: {"result": [result], "error": None}}
            return item

        replies = [Mock(url="https://example.invalid"), Mock(text="fixture")]
        for symbol in ("A", "B"):
            replies.append(
                response(
                    symbol,
                    "timeseries",
                    {
                        "meta": {"type": ["annualTotalRevenue"], "symbol": [symbol]},
                        "annualTotalRevenue": [
                            {
                                "asOfDate": "2025-12-31",
                                "periodType": "12M",
                                "reportedValue": {"raw": 100},
                                "currencyCode": "USD",
                            }
                        ],
                    },
                )
            )
            replies.append(
                response(
                    symbol,
                    "quoteSummary",
                    {"assetProfile": {"sector": "Tech", "industry": "Hardware"}},
                )
            )
            replies.append(response(symbol, "quoteSummary", {"price": {}}))
            replies.append(response(symbol, "chart", {}))
        request.side_effect = replies
        with PacedSession(0) as session:
            fetch = Yahoo(session)
            self.assertEqual(fetch("A")[:6], good("A"))
            self.assertEqual(fetch("B")[:6], good("B"))
