"""Exercise a real, local HTML file with invented inputs and networking disabled."""

import json
import re
import sqlite3
from contextlib import chdir, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

import pipeline
from audit import audit
from history import Stock
from report import render

FORBIDDEN = r"\b(buy|sell|hold|predict\w*|forecast\w*|recommend\w*|target price|will|should|expect\w*)\b"


def generate():
    symbols = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"]
    Path("list.csv").write_text("symbol\n" + "\n".join(symbols))

    def fake(symbol):
        i = symbols.index(symbol)
        values = [
            [100, 120, 90, 99, 105],
            [None, 200, 210, 190, 180],
            [50, 60, None, 55, 58],
            [10, 11, 12, 13, 26],
            [12, 11, 12, 11, None],
            [15, 14, 15, 17, 18],
        ][i]
        prices = json.dumps(
            {
                "points": dict(
                    zip(
                        (
                            "2025-01-06",
                            "2025-01-07",
                            "2025-01-08",
                            "2025-01-09",
                            "2025-01-10",
                        ),
                        values,
                        strict=True,
                    )
                )
            }
        )
        revenue = 100 + i + increment
        return Stock(
            symbol,
            "2024-12-31",
            revenue,
            "Tech",
            "Tools",
            "USD",
            20,
            20 / revenue,
            30 / revenue,
            None if symbol == "FFF" else 300 + increment * 30,
            "USD",
            "2025-01-08" if symbol == "EEE" else f"2025-01-{9 + increment:02d}",
            0.25,
            "2023-12-31",
            "2024-12-31",
            "12M",
            30,
            80,
            100,
            prices,
            growth_field="TotalRevenue",
        )

    with patch("pipeline.Yahoo") as yahoo:
        yahoo.return_value.side_effect = fake
        for increment in (0, 1):
            with patch(
                "history.now",
                return_value=f"2025-01-{9 + increment:02d}T22:00:00+00:00",
            ):
                assert pipeline.main(["--input", "list.csv"]) == 0
    assert pipeline.main(["report"]) == 0
    with closing(sqlite3.connect("stocks.csv.sqlite3")) as db:
        return audit(db)


def check_visits(page):
    # Use a stable local path and independent equal-length windows.
    path = Path("personal.html").resolve()

    def write(latest):
        rows = {}
        for s in ["AAA", "BBB", "CCC"]:
            points = {f"2025-01-{i:02}": 100 + i % 2 for i in range(1, 26)}
            if latest:
                points["2025-01-26"] = {"AAA": 120, "BBB": 100, "CCC": None}[s]
            rows[s] = Stock(
                s,
                "2024-12-31",
                100,
                "Tech",
                "Tools",
                "USD",
                quote_currency="USD",
                prices=json.dumps({"points": points}),
            )
        path.write_text(render("2025-01-26" if latest else "2025-01-25", 0, rows))

    write(False)
    page.context.set_offline(False)
    page.goto(path.as_uri())
    assert "First visit" in page.locator("#status").inner_text()
    page.locator("#watch").fill("aaa, bbb, aaa")
    page.locator("#save").click()
    assert page.locator("tbody tr").count() == 2
    write(True)
    page.reload()
    assert page.locator("#watch").input_value() == "AAA, BBB"
    assert page.locator("#moves p").count() == 1
    assert "AAA" in page.locator("#moves").inner_text()
    assert "BBB" not in page.locator("#moves").inner_text()
    page.locator("#scope").uncheck()
    assert "1 without a comparable window" in page.locator("#status").inner_text()
    page.locator("#forget").click()
    page.reload()
    assert page.locator("#watch").input_value() == ""
    assert "First visit" in page.locator("#status").inner_text()
    assert not re.search(FORBIDDEN, page.locator("body").inner_text(), re.IGNORECASE)


def check(engine, figures):
    browser = engine.launch()
    try:
        page = browser.new_page(viewport={"width": 402, "height": 874})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "request",
            lambda request: (
                errors.append(request.url)
                if not request.url.startswith("file:")
                else None
            ),
        )
        page.route(re.compile(r"^https?:"), lambda route: route.abort())
        page.goto(Path("report.html").resolve().as_uri())
        page.context.set_offline(True)
        body = page.locator("body").inner_text()
        assert not re.search(FORBIDDEN, body, re.IGNORECASE)
        page.locator("#quality summary").click()
        assert page.locator("#quality").is_visible()
        for key, total in [
            ("missing_prices", 3),
            ("stale_quotes", 1),
            ("split_like", 1),
            ("blanks", 1),
        ]:
            assert len(figures["quality"][key]) == total
            assert page.locator(f'[data-quality="{key}"]').inner_text() == str(total)
        assert "Possible split" in page.locator("#issues").inner_text()
        assert (
            "Market value missing or nonpositive"
            in page.locator("#issues").inner_text()
        )
        assert "share classes" in body
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert (
            "AAA market value changed +10.00%" in body
            and round(figures["market_moves"]["AAA"], 2) == 0.1
        )
        assert "rose for 6" in body and figures["summary"]["up"] == 6
        assert "2025-01-07 → 2025-01-10" in body
        assert "621.00" in body and figures["totals"]["USD"] == 621
        for i, (symbol, metrics) in enumerate(figures["comparison"].items()):
            card = page.locator(".stats div").nth(i).inner_text()
            assert symbol in card
            assert f"{metrics['indexed']['2025-01-10']:.2f}" in card
            for stat in ("drawdown", "volatility"):
                assert f"{metrics[stat]:.2%}" in card, card
        for i in (2, 3, 4):
            page.locator("select").nth(i).select_option(str(i))
            assert page.locator(".stats div").count() == i + 1
        assert "Late prices" in page.locator(".stats").inner_text()
        assert "Drawdown —" in page.locator(".stats div").nth(2).inner_text()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.locator("select").nth(4).select_option("0")
        assert "distinct" in page.locator("#plot").inner_text()
        page.locator("select").nth(4).select_option("5")
        assert "FFF" in page.locator(".stats").inner_text()
        page.locator("#search").fill("ddd")
        assert page.locator("tbody tr:visible").count() == 1
        page.set_viewport_size({"width": 1440, "height": 1000})
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        check_visits(page)
        assert not errors, errors
        print(engine.name, "passed", flush=True)
    finally:
        browser.close()


if __name__ == "__main__":
    with TemporaryDirectory() as temp, chdir(temp), sync_playwright() as pw:
        numbers = generate()
        for browser_type in (pw.chromium, pw.webkit, pw.firefox):
            check(browser_type, numbers)
