"""Check the actual export against the input and statement currencies."""

import csv
from collections import Counter

from history import currency

COLUMNS = ("symbol", "asOfDate", "revenue", "sector", "industry")


def validate(path, symbols, currencies, expected_currency=None):
    counts = Counter()
    missing = Counter()
    codes = Counter()
    invalid = 0
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(COLUMNS):
            raise ValueError("Unexpected stock CSV header")
        for row in reader:
            symbol = (row["symbol"] or "").strip().upper()
            counts[symbol] += 1
            for key in COLUMNS:
                if not (row[key] or "").strip():
                    missing[key] += 1
            code = currencies.get(symbol) or ""
            if currency(code):
                codes[code] += 1
            else:
                invalid += 1

    expected = set(symbols)
    duplicates = sum(n - 1 for n in counts.values())
    absent = len(expected.difference(counts))
    extra = len(counts.keys() - expected)
    print(
        f"Rows {sum(counts.values())}/{len(expected)}, duplicates {duplicates}, "
        f"missing symbols {absent}, unexpected symbols {extra}"
    )
    print(f"Missing values {dict(missing)}")
    print(f"Statement currencies {dict(codes)}, missing or invalid {invalid}")
    mismatch = len(codes) > 1
    if expected_currency:
        print(f"Expected currency {expected_currency}")
        mismatch = set(codes) != {expected_currency}
    return not (duplicates or absent or extra or missing or invalid or mismatch)
