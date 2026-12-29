"""Optional, small live capture for the offline stress test. No credentials or headers saved."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from pipeline import EXAMPLES
from yahoo import Polite, StopCapture, Yahoo


def capture(path):
    with Polite(3) as session:
        source = Yahoo(session)
        data = {"stamp": datetime.now(UTC).isoformat(), "stocks": []}
        try:
            for symbol in EXAMPLES[:5]:
                row = source(symbol)
                data["stocks"].append(row._asdict())
                path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                print(symbol, len(json.loads(row.prices).get("points", {})), flush=True)
        except StopCapture as exc:
            print("Stopped on", exc)
        except Exception as exc:  # noqa: BLE001 - stop without printing request details
            print("Stopped on", type(exc).__name__)
        print(len(data["stocks"]), "observations,", session.calls, "requests")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    capture(parser.parse_args().path)
