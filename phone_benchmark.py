"""Measure an offline replay on Chromium with a 6x CPU slowdown."""

import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

import audit
import history
from report import render


def benchmark(browser, file, earlier, current, expected):
    page = browser.new_page(
        viewport={"width": 402, "height": 874},
        is_mobile=True,
        has_touch=True,
        device_scale_factor=2,
        offline=True,
    )
    client = page.context.new_cdp_session(page)
    client.send("Emulation.setCPUThrottlingRate", {"rate": 6})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    timings = {}

    def measure(name, action):
        start = time.perf_counter()
        action()
        page.evaluate(
            "new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))"
        )
        timings[name] = round(1000 * (time.perf_counter() - start))

    file.write_text(earlier)
    measure("first", lambda: page.goto(file.as_uri()))
    file.write_text(current)
    measure("return", lambda: page.reload())
    assert (
        page.locator("#status").inner_text().startswith(str(len(expected)) + " outside")
    )
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    heap = client.send("Runtime.getHeapUsage")
    nodes = client.send("Memory.getDOMCounters")["nodes"]
    measure("search", lambda: page.locator("#search").fill("SIM4999"))
    assert page.locator("tbody tr").count() == 1
    measure("clear", lambda: page.locator("#search").fill(""))
    measure("next", lambda: page.locator("#pages button").last.click())
    measure("compare", lambda: page.locator("#pickers input").nth(2).fill("SIM4999"))
    assert page.locator(".stats div").count() == 3
    page.locator("#watch").fill("SIM4999, SIM0000")
    measure("list", lambda: page.locator("#save").click())
    assert page.locator("tbody tr").count() == 2
    actual = page.evaluate("moves.map(m=>[m.symbol,m.move,m.limit])")
    assert {s: (v, l) for s, v, l in actual} == expected
    assert not errors, errors
    page.context.close()
    print(
        json.dumps(
            {
                "ms": timings,
                "heap": heap["usedSize"],
                "embedder": heap["embedderHeapUsedSize"],
                "nodes": nodes,
            }
        ),
        flush=True,
    )
    return max(timings.values())


def check_charts(browser, file, current, rows):
    """Run the chart arithmetic for all replay symbols in groups of five."""
    file.write_text(current)
    page = browser.new_page(offline=True)
    page.goto(file.as_uri())
    actual = page.evaluate("""() => {
      const stats = {};
      for(let i=0;i<usable.length;i+=5) {
        const group=usable.slice(i,i+5).map(unpack);
        const dates=Object.keys(group[0][1]).filter(d=>group.every(([,p])=>p[d])).sort();
        for(const [s,p] of group) {
          const levels=dates.map(d=>100*p[d]/p[dates[0]]);
          stats[s]=[levels,...risk(levels)];
        }
      }
      return stats;
    }""")
    assert len(actual) == len(rows)
    for i in range(0, len(rows), 5):
        group = {s: json.loads(row.prices)["points"] for s, row in rows[i : i + 5]}
        for symbol, item in audit.comparison(group).items():
            observed, drop, vol = actual[symbol]
            assert observed == list(item["indexed"].values())
            assert (
                abs(drop - item["drawdown"]) < 1e-12
                and abs(vol - item["volatility"]) < 1e-12
            )
    page.context.close()


def main(folder, repeats):
    with closing(sqlite3.connect(folder / "stocks.csv.sqlite3")) as db:
        latest, prior = history.latest(db)
        earlier = render(*prior)
        start = time.perf_counter()
        current = render(*latest, previous=prior)
        print(
            "render seconds",
            time.perf_counter() - start,
            "bytes",
            len(current.encode()),
            flush=True,
        )
        figures = audit.verify(db, folder)
        audit.verify_html(db, current, figures)
    expected = {}
    for s, row in latest[2].items():
        points = json.loads(row.prices)["points"]
        prior_date = max(json.loads(prior[2][s].prices)["points"])
        change = audit.unusual(points, prior_date)
        if change:
            expected[s] = change
    print("outside range", len(expected), flush=True)
    with sync_playwright() as pw, TemporaryDirectory() as temp:
        browser = pw.chromium.launch()
        file = Path(temp) / "report.html"
        times = [
            benchmark(browser, file, earlier, current, expected) for _ in range(repeats)
        ]
        check_charts(browser, file, current, list(latest[2].items()))
        browser.close()
        print("verified chart series", len(latest[2]))
        if max(times) > 2000:
            raise SystemExit("A phone interaction exceeded two seconds")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    main(args.folder, args.repeats)
