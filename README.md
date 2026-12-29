# Stock financial data pipeline

Fetch the latest dated revenue, sector and industry for each ticker from Yahoo Finance with `yahooquery`. The pipeline saves progress after each ticker, so you can restart a long run.

## Install and run

Use Python 3.12 with the pinned dependencies. On macOS or Linux, run

```bash
git clone https://github.com/mykolas-perevicius/Simple-Stock-Data-Pull-Pipeline.git
cd Simple-Stock-Data-Pull-Pipeline
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python pipeline.py
```

The default command fetches AAPL, MSFT, GOOG, AMZN and META and replaces the sample `stocks.csv` on completion. The header stays the same.

```csv
symbol,asOfDate,revenue,sector,industry
```

Revenue comes from the latest date in Yahoo's annual income statement response, which can include trailing twelve months. If total revenue is unavailable, the pipeline tries operating revenue. Values stay in the reported currency.

## History, reports and changes

Every fresh download creates a dated snapshot in `stocks.csv.sqlite3`. SQLite is built into Python, and keeping history with the checkpoint lets the pipeline commit the snapshot and mark the run complete in one transaction. Keep this file when you want to compare runs.

```bash
python pipeline.py report
python pipeline.py changes
```

Open `report.html` in a browser. All data, styles, charts and search code are embedded. Search by ticker, sector or industry to filter the table. Search leaves the charts unchanged. The report works offline and switches to stacked rows on narrow screens.

The changes command compares the last two completed downloads, including newly available and absent symbols. A missing symbol could have failed or been removed from the input. Monetary differences are shown only when the currency matches. With just one run, download again when you want a comparison.

For a custom output such as `portfolio.csv`, use its matching database.

```bash
python pipeline.py report --database portfolio.csv.sqlite3 --html portfolio.html
python pipeline.py changes --database portfolio.csv.sqlite3
```

Each run has a distinct ID and UTC start time, including runs on the same day. The `history` table holds one row per run and symbol. Join `history.run_id` to `snapshots.id` for timestamps and failure counts. An interruption leaves the previous completed snapshot visible. A completed run with failures includes only successful symbols. Resuming fills in recovered symbols under the same ID. Use a fresh download to populate new fields for results saved by earlier versions.

### Comparing snapshots and prices

The opening paragraph compares the last two completed runs. It counts revenue changes only for matching statement currencies and period types. It also shows up to two of the largest market value changes by absolute percentage when the quote date advanced and the quote currency stayed the same. A first run has no comparison.

Choose two to five distinct symbols. The chart uses the last 63 completed exchange sessions as of the run's UTC start. It rebases Yahoo Finance adjusted closes to 100 on the first shared date and stops at the last shared date. The closing index is in each symbol's local currency, with no FX adjustment. The chart needs two shared observations. Yahoo supplies the split and dividend adjustments. Raw closes are never substituted.

- Maximum drawdown is the largest percentage drop from a previous peak within the displayed window.
- Volatility uses the sample standard deviation of daily fractional returns, displayed as a percentage without annualization. It requires three closes.
- Identical duplicates collapse. Conflicting or missing closes leave gaps and suppress both risk measures within the affected window. A missing final session is marked late.
- Exchange calendars handle time zones, holidays and early closes. See `prices.EXCHANGES` for the supported Yahoo venue codes. US equities use the NYSE session schedule. Unsupported venues and mismatched or unknown price currencies have no comparison series.
- A statement over 450 days old is marked late. Quotes before the last expected session are late, with a five-calendar-day threshold when no calendar is available. These are checks relative to snapshot time. The offline file does not update itself.

### Independent check

Run the following against a database populated by this version. Substitute the symbols selected in the page, or omit them for the default pair.

```bash
python audit.py stocks.csv.sqlite3 AAPL MSFT
```

The separate script reads SQLite directly and prints unrounded JSON. It recomputes margins, fiscal growth, totals, summary changes, indexed closes, drawdown and volatility. Ratios are fractions. The report rounds them for display. Operating income, both fiscal revenue inputs and dated adjusted closes are saved with each observation. Older checkpoints lack those inputs. A fresh run collects them.

### Reading the figures

- Yahoo Finance supplies statement dates, revenue, net income, operating income and statement currency. Net and operating margins divide the corresponding income by revenue. A zero denominator leaves the margin blank.
- The market value uses Yahoo's `price.marketCap`, quote currency and regular market date. Quote and statement currencies can differ. Missing optional values appear as — and do not disqualify a stock.
- The growth chart ranks up to five companies by revenue change between their latest two consecutive full fiscal years. It uses matching statement currencies and a positive base. The latest revenue column may instead cover the trailing twelve months (TTM).
- Sector totals use each company's latest statement. Dates may differ. Each currency has its own totals. No exchange rates are applied. Unknown or malformed currency codes are excluded from totals.

These figures are for research and are not financial advice.

### Sample report · 2026-12-29

[Download the standalone HTML](docs/sample-2026-12-29.html) or [see the 402 × 874 mobile view](docs/mobile.png). On GitHub, use **Download raw file** for the HTML. Run `python sample.py` to rebuild it offline from the five default tickers. The fixture contains selected Yahoo Finance statement, profile and price fields recorded through yahooquery on 2026-12-29.

![Financial snapshot for the five default tickers on 2026-12-29](docs/desktop.png)

## Run a larger list

Create a UTF-8 file named `tickers.csv` with a `symbol` column.

```csv
symbol
AAPL
MSFT
GOOG
```

```bash
python pipeline.py --input tickers.csv --output portfolio.csv
```

Spaces around symbols are trimmed. Symbols are uppercased and duplicates are fetched once, in first-seen order. Blank symbols are rejected. Use an existing output directory and one process per output file.

- **After an interruption**, rerun the same command. The pipeline reuses successful rows from `portfolio.csv.sqlite3` and skips exhausted failures until you explicitly use `--resume`. If a stop happened just after the last database commit, use `--resume` to avoid starting a fresh run. Keep the same input order and output path. A different list requires a different output path or `--fresh`.
- **After completion**, check `portfolio.failures.csv` for symbols and reasons. To retry only failures, run `python pipeline.py --input tickers.csv --output portfolio.csv --resume`. Recovered symbols disappear from the report.
- **To refresh all fundamentals**, run the original command again after completion. Use `--fresh` to discard an unfinished checkpoint and start over. Reused rows may be older than newly fetched rows.

Both CSVs are replaced individually at the end. During a run, any previous exports remain on disk. A ticker without a dated statement, revenue, sector or industry goes into the failure report. Even if every ticker fails, the stock CSV has its header.

## Options and checks

Run `python pipeline.py --help` for all options.

| Option | Default | Effect |
| --- | --- | --- |
| `--failures PATH` | `stocks.failures.csv` for the default output | Change the failure report path |
| `--delay SECONDS` | 1 | Minimum interval between successive HTTP request starts |
| `--retries N` | 2 | Extra attempts per symbol, from 0 to 10 |
| `--backoff SECONDS` | 2 | First retry wait, doubling up to 60 seconds |
| `--currency CODE` | No specific currency | Require one three-letter code such as USD |

Both waits must be positive and at most 60 seconds. Requests run serially. At the default rate, 5,000 symbols with four requests each take at least about 5 hours 33 minutes. Yahoo may throttle requests or return incomplete data.

The pipeline rereads the finished CSV and reports row count against unique input symbols, missing or unexpected symbols, duplicates and blank fields. It checks statement currency codes stored in the checkpoint and reports counts by code. Missing, malformed or mixed codes fail validation. Codes must match the pinned ISO 4217 list, excluding XXX and XTS. No conversion is performed. Currency issues leave the rows in place. Use `--fresh` to fetch those rows again.

Exit status 0 means all checks passed. Status 1 means incomplete coverage or a failed data check, 2 means a usage or file error, and 130 means a keyboard interrupt.

## Offline tests

```bash
python -m unittest discover -s tests -v
```

The local suite includes recorded responses. GitHub Actions sets `SYNTHETIC_ONLY=1` to use invented data only. Tests include a 5,000-symbol restart and abrupt writer termination during database and CSV operations. Two separate CSV replacements are not a single transaction. If interrupted, rerun to regenerate both exports before reading them.

To exercise the local HTML in Playwright's Chromium, WebKit and Firefox at 402 × 874 and desktop width, run

```bash
python -m pip install playwright==1.56.0
python -m playwright install --with-deps chromium firefox webkit
python browser_test.py
```

The browser test creates two snapshots with invented data, blocks HTTP requests and checks the displayed numbers against the independent script.
