import json
import unittest
from datetime import datetime

from prices import daily, market_date


def chart(symbol="AAA", values=(100, 101, 102), days=(3, 5, 8)):
    return {
        "chart": {
            "result": [
                {
                    "meta": {
                        "symbol": symbol,
                        "exchangeName": "NMS",
                        "currency": "USD",
                        "exchangeTimezoneName": "America/New_York",
                    },
                    "timestamp": [
                        int(
                            datetime.fromisoformat(
                                f"2024-07-{d:02d}T13:30:00+00:00"
                            ).timestamp()
                        )
                        for d in days
                    ],
                    "indicators": {
                        "adjclose": [{"adjclose": values}],
                        "quote": [{"close": [200, 100, 99]}],
                    },
                    "events": {
                        "splits": {"x": {"splitRatio": "2:1"}},
                        "dividends": {"y": {"amount": 1}},
                    },
                }
            ]
        }
    }


def series(data, now="2024-07-08T21:00:00+00:00"):
    return json.loads(daily("AAA", data, now, "USD"))


class Prices(unittest.TestCase):
    def test_adjusted_only_and_holiday(self):
        d = series(chart())["points"]
        self.assertEqual(list(d.values())[-3:], [100, 101, 102])
        self.assertNotIn("2024-07-04", d)
        self.assertNotIn("2024-07-07", d)
        self.assertNotIn(
            "2024-07-08", series(chart(), "2024-07-08T15:00:00+00:00")["points"]
        )
        self.assertIn(
            "2024-07-03", series(chart(), "2024-07-03T18:00:00+00:00")["points"]
        )

    def test_duplicate_and_partial(self):
        d = series(chart(values=[100, 101, 110], days=[3, 5, 5]))["points"]
        self.assertIsNone(d["2024-07-05"])
        self.assertIsNone(d["2024-07-08"])
        self.assertEqual(
            series(chart(values=[100, 100, 102], days=[3, 3, 8]))["points"][
                "2024-07-03"
            ],
            100,
        )
        self.assertIsNone(series(chart(values=[100]))["points"]["2024-07-08"])
        for code in ("EUR", ""):
            self.assertFalse(
                json.loads(
                    daily("AAA", chart(), "2024-07-08T21:00:00+00:00", code)
                ).get("points")
            )

    def test_timezone(self):
        self.assertEqual(
            market_date(
                {
                    "regularMarketTime": 1704069000,
                    "exchangeTimezoneName": "America/New_York",
                }
            ),
            "2023-12-31",
        )
        self.assertEqual(
            market_date(
                {"regularMarketTime": 1704069000, "exchangeTimezoneName": "Asia/Tokyo"}
            ),
            "2024-01-01",
        )
