# Offline replay · 2026-12-29

The live collection covered five default symbols. It made 22 requests spaced at least three seconds apart. No refusal occurred. The capture uses no retries and stops on a refusal. Only normalized financial fields and dated adjusted closes are saved. The replay begins at the fetch boundary, so these results do not measure network performance or parsing 5,000 independent Yahoo messages.

## Recovery

Twenty independent 5,000-symbol runs used four concurrent workers. A seeded random choice terminated each writer with SIGKILL just before a checkpoint insert, after 2,104 to 2,845 committed symbols. Each restarted in a new process using the original command. Real disk writes used SQLite WAL and full synchronization. Only network calls and retry sleeps were simulated.

Every run accounted for all 5,000 symbols with no repeated committed fetch, missing checkpoint, duplicate or extra snapshot. Each trial included 50 timeouts and 50 refusals that recovered on retry, 50 incomplete quotes kept with missing values, and 50 each of delisted names, unverified renames and missing revenue that remained in the failure file. Each trial produced 4,850 stock rows, 150 failures and a 39,690,240-byte database.

The median end-to-end time per trial was 14.45 seconds including process startup and restart, before the audit. The median restart took 7.52 seconds. Peak reported worker RSS reached 235.3 MiB. The separate full-coverage replay took 5.41 seconds inside the pipeline for its second snapshot, with 139.2 MiB peak RSS. Its stock CSV was 386,041 bytes and the two-snapshot database 51,683,328 bytes. Disk writes retain a durable commit per symbol. The two-second target applies to report interactions.

## Phone profile

Playwright Chromium ran offline at 402 × 874 CSS pixels with touch, device scale factor 2 and sixfold CPU throttling. Each timing includes the action and two animation frames. The old page built 25,000 options and all 5,000 table rows. One baseline run took 57.08 seconds to open, 8.30 seconds to search and 59.15 seconds to clear. It used a 13,201,222-byte file.

The new page creates ten rows at a time, uses typed chart inputs for large lists and shares identical fields, calendars and price sequences. The full-coverage replay produced a 112,339-byte file. Five repeating source records make this unusually compressible. Real portfolios with distinct price histories can be substantially larger and slower.

| Action | Median (ms) | Slowest (ms) |
| --- | ---: | ---: |
| First visit | 1106 | 1400 |
| Return visit | 1222 | 1489 |
| Search | 266 | 372 |
| Clear search | 243 | 367 |
| Next page | 556 | 578 |
| Change chart | 256 | 286 |
| Save list | 344 | 394 |

Across five runs, the largest JavaScript heap sample after loading was 5.93 MiB. This excludes native browser memory. The Python renderer took 0.41 seconds on the final run. See [machine-readable measurements](scale-results.json).

## Audit and limits

The independent script compared every recovered CSV and report payload with the checkpoint, history and recomputed margins, growth, sector totals and counts. The full-coverage test checked 5,000 indexed series in groups of five, including drawdown and volatility, and compared the entire visit result against independent equal-length windows. All 136 injected outliers were identified. They are simulated moves.

The test does not cover all symbol combinations, public-source accuracy, physical phone hardware, power loss or other filesystems. The crash tests cover a single writer per database. The opt-in weekly example has no active schedule.
