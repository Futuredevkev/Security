# Register and campaign load on the laptop

December 22, 2026. These measurements compare the received commercial
implementation with the candidate after the optional selector import fix.
Use this as a local acceptance check for this workload. The two checkouts
use identical benchmark code. No change to the ranking algorithm is
implied. Relative timings from one run per revision cannot isolate an
implementation effect.

## Workload and reproduction

Extract commercial and local_ai.py with git archive at afcf97583 and
45dff2f3d into separate empty directories. The runs used isolated Python
3.11.9, SQLite 3.45.1 and psutil 7.2.2 on Windows. Run from each extracted
root in a fresh process. Use False for paired and True for mixed. Run
paired received, paired candidate, mixed candidate and mixed received,
sequentially, keeping other test suites idle. The laptop was not reserved
exclusively. Logs remain under `../quality-ramp01/<revision>-<mode>.log`
relative to the worktree.

    import psutil
    import time
    from commercial.tests.order_load import measure

    process = psutil.Process()
    start = time.monotonic()
    measure(True, mixed=False)
    print(time.monotonic() - start, process.memory_info().peak_wset)
    print(process.cpu_times()[:2])

Both modes use temporary SQLite databases and synthetic ASGI requests.
Paired uses two sessions for each operation in turn. Mixed alternates
purchase and list on two registers while two reviewers alternate ranking
and review. Faster workers can finish early. The test checks 100 requests
per action and size. Timings exclude setup. Process totals include setup.
The list action reads the order queue. The separate full-review sample
checks all 10,000 ranks and is outside the percentile series.

## Thresholds and observed exceptions

The [release criteria](../release-validation.md) require p95/p99 below
250/1,000 ms for purchases, order queues and rankings, 750/1,500 ms
for reviews and a peak working set below 512 MiB. Overview is descriptive.
The benchmark does not certify end-to-end human checkout duration.
The candidate failed its first mixed run. At 100 profiles, campaign
review returned HTTP 503 with DatabaseBusy. The worktree and the archived
candidate both use a one-second writer timeout. Keep the failed attempt
in 45dff2f3d-mixed.log. The two mixed columns below are fresh runs, candidate first, in
`<revision>-mixed-repeat.log` after system resume. The zero-error requirement
remains open. The initial received mixed run is preserved separately
below. Do not compare across power states as if they were controlled.

Windows recorded Kernel-Power events 42 and 107 during a separate traced
candidate run (trace1.log). Its elapsed time includes a long interruption
during database setup. It cannot establish a latency baseline. That
interruption came after the original 503. A processor sample during the
candidate repeat reported 93 percent busy and 53 percent processor
performance. There is no equivalent full-series processor trace, so the
cause of the difference remains open.

- afcf97583 paired, 1,000 profiles, ranking p95 measured 378.98 ms against a limit of 250 ms.
- afcf97583 paired, 10,000 profiles, ranking p95 measured 395.34 ms against a limit of 250 ms.
- afcf97583 paired, 10,000 profiles, review p99 measured 1538.85 ms against a limit of 1500 ms.
- afcf97583 mixed, 100 profiles, purchase p95 measured 296.01 ms against a limit of 250 ms.
- afcf97583 mixed, 100 profiles, ranking p95 measured 380.46 ms against a limit of 250 ms.
- afcf97583 mixed, 1,000 profiles, ranking p95 measured 379.01 ms against a limit of 250 ms.
- afcf97583 mixed, 10,000 profiles, purchase p95 measured 280.70 ms against a limit of 250 ms.
- afcf97583 mixed, 10,000 profiles, ranking p95 measured 689.20 ms against a limit of 250 ms.
- afcf97583 mixed, 10,000 profiles, review p95 measured 1298.44 ms against a limit of 750 ms.
- 45dff2f3d mixed, 100 profiles, purchase p95 measured 674.71 ms against a limit of 250 ms.
- 45dff2f3d mixed, 100 profiles, purchase p99 measured 1083.71 ms against a limit of 1000 ms.
- 45dff2f3d mixed, 100 profiles, list p95 measured 374.08 ms against a limit of 250 ms.
- 45dff2f3d mixed, 100 profiles, ranking p95 measured 629.40 ms against a limit of 250 ms.
- 45dff2f3d mixed, 100 profiles, ranking p99 measured 1145.05 ms against a limit of 1000 ms.
- 45dff2f3d mixed, 1,000 profiles, purchase p95 measured 436.50 ms against a limit of 250 ms.
- 45dff2f3d mixed, 1,000 profiles, purchase p99 measured 1178.48 ms against a limit of 1000 ms.
- 45dff2f3d mixed, 1,000 profiles, list p95 measured 332.37 ms against a limit of 250 ms.
- 45dff2f3d mixed, 1,000 profiles, list p99 measured 1575.50 ms against a limit of 1000 ms.
- 45dff2f3d mixed, 1,000 profiles, ranking p95 measured 583.41 ms against a limit of 250 ms.
- 45dff2f3d mixed, 1,000 profiles, ranking p99 measured 1041.07 ms against a limit of 1000 ms.
- 45dff2f3d mixed, 1,000 profiles, review p99 measured 2250.64 ms against a limit of 1500 ms.
- 45dff2f3d mixed, 10,000 profiles, purchase p95 measured 463.33 ms against a limit of 250 ms.
- 45dff2f3d mixed, 10,000 profiles, list p95 measured 345.52 ms against a limit of 250 ms.
- 45dff2f3d mixed, 10,000 profiles, ranking p95 measured 840.77 ms against a limit of 250 ms.
- 45dff2f3d mixed, 10,000 profiles, ranking p99 measured 1075.44 ms against a limit of 1000 ms.
- 45dff2f3d mixed, 10,000 profiles, review p95 measured 1275.96 ms against a limit of 750 ms.
- 45dff2f3d mixed, 10,000 profiles, review p99 measured 2072.42 ms against a limit of 1500 ms.

## Latency in milliseconds

Each triplet shows p50 / p95 / p99 using inclusive quantiles.

| Mode | Profiles | Operation | Received | Candidate |
| --- | ---: | --- | ---: | ---: |
| paired | 100 | overview | 65.85 / 221.08 / 312.33 | 26.72 / 37.55 / 41.57 |
| paired | 100 | purchase | 39.33 / 87.89 / 182.45 | 29.29 / 37.11 / 40.93 |
| paired | 100 | list | 31.97 / 70.17 / 215.53 | 26.46 / 36.37 / 272.03 |
| paired | 100 | ranking | 50.25 / 59.47 / 96.38 | 48.19 / 64.38 / 73.22 |
| paired | 100 | review | 45.69 / 72.61 / 111.11 | 36.64 / 55.82 / 110.66 |
| paired | 1,000 | overview | 32.74 / 46.37 / 526.55 | 28.41 / 34.00 / 36.70 |
| paired | 1,000 | purchase | 30.78 / 43.34 / 67.62 | 40.12 / 68.83 / 247.98 |
| paired | 1,000 | list | 26.01 / 37.44 / 43.15 | 38.51 / 52.69 / 54.85 |
| paired | 1,000 | ranking | 47.01 / 378.98 / 874.68 | 63.97 / 167.61 / 267.92 |
| paired | 1,000 | review | 54.59 / 83.79 / 163.35 | 82.46 / 260.82 / 641.93 |
| paired | 10,000 | overview | 31.43 / 76.67 / 372.18 | 33.73 / 49.25 / 51.87 |
| paired | 10,000 | purchase | 37.69 / 128.37 / 314.80 | 39.63 / 83.84 / 599.85 |
| paired | 10,000 | list | 26.17 / 47.68 / 136.35 | 34.45 / 45.83 / 53.10 |
| paired | 10,000 | ranking | 144.34 / 395.34 / 638.86 | 132.36 / 184.67 / 775.07 |
| paired | 10,000 | review | 302.78 / 726.99 / 1538.85 | 296.59 / 698.73 / 1212.86 |
| mixed | 100 | purchase | 162.23 / 296.01 / 314.33 | 144.01 / 674.71 / 1083.71 |
| mixed | 100 | list | 151.38 / 241.84 / 308.23 | 135.36 / 374.08 / 702.22 |
| mixed | 100 | ranking | 210.96 / 380.46 / 410.81 | 199.26 / 629.40 / 1145.05 |
| mixed | 100 | review | 182.12 / 421.96 / 449.16 | 170.85 / 554.25 / 1375.17 |
| mixed | 1,000 | purchase | 138.40 / 246.37 / 277.10 | 152.92 / 436.50 / 1178.48 |
| mixed | 1,000 | list | 130.51 / 248.76 / 337.50 | 145.65 / 332.37 / 1575.50 |
| mixed | 1,000 | ranking | 212.43 / 379.01 / 447.75 | 235.59 / 583.41 / 1041.07 |
| mixed | 1,000 | review | 211.28 / 434.26 / 528.60 | 262.16 / 672.49 / 2250.64 |
| mixed | 10,000 | purchase | 136.23 / 280.70 / 300.15 | 143.44 / 463.33 / 778.06 |
| mixed | 10,000 | list | 114.79 / 242.41 / 338.88 | 131.18 / 345.52 / 359.12 |
| mixed | 10,000 | ranking | 396.19 / 689.20 / 864.74 | 327.21 / 840.77 / 1075.44 |
| mixed | 10,000 | review | 844.14 / 1298.44 / 1453.95 | 580.69 / 1275.96 / 2072.42 |

## Process totals

| Mode | Revision | Elapsed s | Peak MiB | User CPU s | System CPU s |
| --- | --- | ---: | ---: | ---: | ---: |
| paired | afcf97583 | 109.44 | 100.57 | 58.19 | 29.72 |
| paired | 45dff2f3d | 80.74 | 100.80 | 58.98 | 30.91 |
| mixed | afcf97583 | 155.17 | 99.32 | 117.06 | 54.66 |
| mixed | 45dff2f3d | 159.11 | 99.18 | 104.50 | 51.55 |

## Initial received mixed run before suspension

These measurements complete the pre-suspension record. The matching
candidate failed at 100 profiles before emitting any percentile series.
The trace and subsequent repeats kept the writer deadline intact.

| Profiles | Operation | p50 | p95 | p99 |
| ---: | --- | ---: | ---: | ---: |
| 100 | purchase | 58.21 | 78.51 | 81.77 |
| 100 | list | 60.0 | 74.49 | 78.26 |
| 100 | ranking | 93.83 | 119.42 | 147.74 |
| 100 | review | 75.48 | 107.34 | 115.33 |
| 1000 | purchase | 53.82 | 85.81 | 127.97 |
| 1000 | list | 53.45 | 91.18 | 767.24 |
| 1000 | ranking | 73.29 | 127.22 | 152.55 |
| 1000 | review | 81.78 | 157.59 | 808.01 |
| 10000 | purchase | 64.08 | 132.64 | 203.77 |
| 10000 | list | 55.88 | 101.37 | 121.55 |
| 10000 | ranking | 98.24 | 247.03 | 308.62 |
| 10000 | review | 186.99 | 548.47 | 887.56 |

The original received run took 57.33 seconds. Its measured peak working
set was 104,144,896 bytes. No activation is authorized by these results.
Keep the system in the lab. Use the same receipt key to look up an
uncertain checkout and verify the journal before considering another
attempt. A review outage must never become a second payment.

## Ranking release experiment

The staff API computes a page on a read snapshot. Before release it
acquires the writer, rechecks the staff scope, checks each member and
records an audit entry. The original release function ran one statement
per person. The page has a maximum of 50 rows. The first proposed IN
filter passed the functional checks but SQLite searched sales_segment
by organization, branch and segmentation only. It could examine all
10,000 members. The median for 50 rows increased from 0.8666 to 13.8764
ms in ../ranking-benchmark1.log. This version was discarded.

baad2f556 drives the query from the requested pairs using VALUES. In
../ranking-benchmark2.log the plan scans 50 constants and also constrains
member_id and customer_id on sales_segment. A changed name, membership,
branch, eligibility, active state or pending portal request must withhold
the page. The checks run inside the existing writer transaction. Internal
identifiers are stripped before delivery. No schema changes are needed.

| Members | Version | Median ms | p95 ms | p99 ms | Mean ms |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Original | 0.0416 | 0.4629 | 0.8317 | 0.1133 |
| 1 | Requested pairs | 0.0517 | 0.7145 | 1.7480 | 0.1696 |
| 50 | Original | 0.4831 | 7.2285 | 15.6533 | 1.7055 |
| 50 | Requested pairs | 0.3652 | 6.0779 | 8.4024 | 1.1706 |

These are isolated release times inside an open transaction. They exclude
lock acquisition, page construction, commit, transport and rendering.
The one-row case costs more. Do not use this experiment as evidence that
a 503 or an end-to-end latency failure is resolved.

To reproduce, use the Sales test fixture from commercial.tests.test_sales,
call setUp and member, then call commercial.sales_benchmark._seed in batches
of 500 over IDs 1 through 10,000. Use a single write transaction for both
functions. Load the original commercial/sales_reports.py from 45dff2f3d
as a second module in the commercial package. For each page size use five
warmups and 200 samples per version. Alternate the first function on
each iteration. Start at 1 + (47 * iteration modulo 9,900) and feed each
function a fresh list of sequential members with the fixture names.
Measure only release_ranking with perf_counter_ns. Assert output names
in order and absence of internal IDs. Use inclusive quantiles. Call
doCleanups in a finally block. To roll back, revert baad2f556 and repeat
the privacy, pagination and saturation checks before any pilot decision.

## Batched release at baad2f556

The same harness ran mixed first, then paired. All requests completed
in these runs. The earlier HTTP 503 remains unresolved. Rates below use
the original budgets. Times are milliseconds. Overview has no separate
gate in this comparison.

### Mixed

Elapsed 127.28 seconds, peak working set in bytes 105627648 and CPU seconds (105.6875, 52.109375).

| Profiles | Operation | p50 | p95 | p99 | Gate |
|---:|---|---:|---:|---:|---|
| 100 | purchase | 127.42 | 228.82 | 269.58 | Pass |
| 100 | list | 126.28 | 228.49 | 274.27 | Pass |
| 100 | ranking | 200.09 | 312.4 | 400.93 | Miss |
| 100 | review | 153.23 | 343.04 | 378.92 | Pass |
| 1000 | purchase | 134.05 | 275.75 | 340.58 | Miss |
| 1000 | list | 129.16 | 248.05 | 267.58 | Pass |
| 1000 | ranking | 201.18 | 406.9 | 501.85 | Miss |
| 1000 | review | 220.36 | 465.49 | 490.09 | Pass |
| 10000 | purchase | 136.96 | 295.21 | 357.76 | Miss |
| 10000 | list | 120.43 | 283.49 | 618.44 | Miss |
| 10000 | ranking | 281.42 | 678.87 | 733.55 | Miss |
| 10000 | review | 592.68 | 1231.2 | 1696.86 | Miss |

### Paired

Elapsed 162.45 seconds, peak working set in bytes 103964672 and CPU seconds (105.625, 55.515625).

| Profiles | Operation | p50 | p95 | p99 | Gate |
|---:|---|---:|---:|---:|---|
| 100 | overview | 83.95 | 176.52 | 253.67 | Unrated |
| 100 | purchase | 95.7 | 196.52 | 336.79 | Pass |
| 100 | list | 87.32 | 227.5 | 262.96 | Pass |
| 100 | ranking | 159.66 | 355.14 | 478.68 | Miss |
| 100 | review | 170.52 | 269.84 | 353.49 | Pass |
| 1000 | overview | 88.68 | 251.41 | 450.15 | Unrated |
| 1000 | purchase | 95.01 | 190.42 | 325.47 | Pass |
| 1000 | list | 73.8 | 167.07 | 219.14 | Pass |
| 1000 | ranking | 143.84 | 249.48 | 308.0 | Pass |
| 1000 | review | 196.28 | 345.03 | 380.38 | Pass |
| 10000 | overview | 68.52 | 128.33 | 208.88 | Unrated |
| 10000 | purchase | 69.94 | 112.51 | 133.67 | Pass |
| 10000 | list | 61.54 | 139.43 | 194.38 | Pass |
| 10000 | ranking | 271.87 | 425.6 | 522.31 | Miss |
| 10000 | review | 497.37 | 669.42 | 723.01 | Pass |

### Connection setup

A disposable migrated database with an idle WAL connection ran 10 warmups
and 200 samples per variant. Alternate fresh, prepared, held and the
reverse order. For prepared, read one row of sqlite_schema before taking
the write reservation. Each transaction uses BEGIN IMMEDIATE, _version,
a lookup for a missing organization by ID and commit. Include open and
close in fresh and prepared totals. Use perf_counter_ns and inclusive
quantiles. See ../connectionbench1.log.

| Variant | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|
| Fresh | 4.4476 | 30.6872 | 40.6448 |
| Prepared | 3.9593 | 26.9350 | 36.6575 |
| Held | 0.0421 | 0.3023 | 0.5640 |

Preparing the schema reduced median reservation through commit from
0.0988 to 0.0717 ms but increased p99 from 1.2052 to 2.1020 ms. This
single-threaded experiment excludes authorization and HTTP overhead.
It does not establish safe reuse across sessions or explain the 503.
Keep per-request connections and the one-second timeout for now.
