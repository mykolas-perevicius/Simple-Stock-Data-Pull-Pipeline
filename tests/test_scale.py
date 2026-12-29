import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import chdir, closing, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import audit
import pipeline
from history import Stock
from yahoo import Polite, StopCapture


class ScaleTests(unittest.TestCase):
    def test_refusal_stops_requests(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            chdir(directory),
            patch(
                "yahoo.Session.request", return_value=Mock(status_code=429)
            ) as requests,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(pipeline.main(["--stop-on-refusal"]), 1)
            self.assertEqual(requests.call_count, 1)
            self.assertFalse(Path("stocks.csv").exists())

    def test_refusal_inside_successful_http_response(self):
        response = Mock(status_code=200, text='{"finance":{"error":"forbidden"}}')
        response.json.return_value = json.loads(response.text)
        with (
            patch("yahoo.Session.request", return_value=response),
            Polite(3) as session,
            self.assertRaises(StopCapture),
        ):
            session.get("https://example.invalid")

    def test_percentile_requires_prior_complete_windows(self):
        points = {f"{i:02}": 100 for i in range(26)}
        points["25"] = 110
        self.assertIsNone(audit.unusual(points, "19"))
        self.assertIsNone(audit.unusual(points, "25"))
        move, limit = audit.unusual(points, "24")
        self.assertEqual(limit, 0)
        self.assertAlmostEqual(move, 0.1)
        points["24"] = None
        self.assertIsNone(audit.unusual(points, "23"))

    def test_tampered_offscreen_row(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            chdir(folder),
            patch("pipeline.Yahoo") as yahoo,
            redirect_stdout(io.StringIO()),
        ):
            Path("input.csv").write_text(
                "symbol\n" + "\n".join(f"TEST{i:03}" for i in range(120))
            )
            yahoo.return_value.side_effect = lambda s: Stock(
                s, "2025-01-01", 100, "Tech", "Tools", "USD"
            )
            self.assertEqual(pipeline.main(["--input", "input.csv"]), 0)
            pipeline.main(["report"])
            text = Path("report.html").read_text()
            with closing(sqlite3.connect("stocks.csv.sqlite3")) as db:
                result = audit.verify(db, Path("."))
                audit.verify_html(db, text, result)
                with self.assertRaises(AssertionError):
                    audit.verify_html(db, text.replace("TEST119", "OTHER"), result)
                with self.assertRaises(AssertionError):
                    audit.verify_html(
                        db, text.replace("100.00 USD", "200.00 USD"), result
                    )
