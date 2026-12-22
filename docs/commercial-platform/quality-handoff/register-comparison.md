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
