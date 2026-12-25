# Phase 9 | Local validation

Branch `codex/phase-09-validation` started clean at the phase 8 tip
`b80fb16257d20dda53e861bf4d551341e7d571cd`. Commit `cff491c3d` changes
commercial loyalty processing and adds regression checks and a benchmark.
No migration, dependency, NVR, alert or deployment change. See the
[installation, operator and recovery manual](support.md).

## Checks and scope

Use [the local reproduction commands](phase-02.md#reproduction) with
existing dependencies. Use only the production bundles and in-process
bridges. Run the following additional checks individually from the root
with protected temporary space. Use isolated alert dependencies only for
the last command.

```powershell
python -u -m commercial.lot_benchmark
python -u -m commercial.sales_benchmark --profiles 10000
python -u -m commercial.customer_benchmark
python -B -m unittest discover -s frigate/test -p test_security_alerts.py
```

- Windows, Python 3.11.9, SQLite 3.45.1, Node 24.24.0. Dependency
  consistency, Ruff check and format, strict mypy, ESLint, Prettier,
  locale parity, TypeScript and both production builds passed.
  The isolated alert suite passed 33 tests.
- Chromium passed 48 scenarios across 1366 by 768, 820 by 1024 and
  touch-emulated 375 by 812. Coverage includes setup, role boundaries,
  observations, consent, customer rights, checkout, interrupted responses,
  refunds, imports, reports, Team and portal. Keyboard checks cover dialog
  entry and focus return, Escape and Team navigation. Other checks cover
  language metadata, error announcements via alert roles, theme selection,
  named tables and horizontal overflow on selected screens.
- Independent read-only review found the Team notice could appear without
  a refresh. The revised test waits for a successful read after Enter and
  checks empty history. It passed again on all three profiles. The reviewer
  confirmed the fix and reviewed expiry ordering and debit index selection.
  Team attribution, refund, appeal and recovery use HTTP fixtures.
  No claim of WCAG conformance, contrast measurement, screen reader
  compatibility or physical device acceptance.
- Final commercial discovery passed 100 cases in 116.591 seconds.
  This includes authorization, idempotency, isolation, fragmented allocation,
  posting, provenance, Team, rollback and recovery tests. Expected injected
  failures include storage errors and economic verification freezes.
- The upgrade test creates each prior schema 001 through 008 with one
  organization, migrates twice to 009, backs up, restores to a new path
  and validates schema, integrity, foreign keys and the retained name.
  The two focused upgrade and expiration tests took 6.045 seconds together
  under load. This is not a recovery objective. Separate current fixtures
  cover sales freeze, reconciliation, session invalidation and open goal
  revocation with retained events. Historical fixtures lack complete trading
  histories. No power failure or off-host recovery was simulated.

## Load and optimization

The phase 4 account transaction expired one lot at a time. The replacement
writes ordered immutable movements in SQL, clears due lots and updates the
member once while advancing its version once per lot. All steps remain
inside the existing writer transaction. A tie, partial consumption, future
lot and repeated refresh are covered. For fragmented debits the original
query plan selected loyalty_lot_member and a temporary ordering tree for
each allocation. The new query requires the existing loyalty_first_expiry
index. A preferred refund lot still precedes deadline and sequence order.

One member per disposable file, one-point adjustments, eight days elapsed
for expiration or one full debit without aging. Times include a count check
and commit. Balance and reconciliation checks follow the timer. Each cell
is a single observation in milliseconds. Scheduling and disk contention
vary. Do not infer a throughput guarantee.

For the paired run, load the phase 8 commercial/loyalty.py from Git into
a temporary Python module in the commercial package. Substitute its Loyalty
class in the test fixture, then the current class, for each size. Run
measure(size, True) and measure(size, False) in that order for each class.
No other validation suite ran alongside it.

| Lots | Prior expiry | Current expiry | Prior debit | Current debit |
| --- | --- | --- | --- | --- |
| 100 | 85.98 | 50.85 | 21.26 | 39.75 |
| 1,000 | 380.17 | 113.74 | 176.30 | 58.20 |
| 10,000 | 3720.76 | 891.28 | 18232.17 | 400.69 |

The small debit was slower in this sample. The largest expiry still leaves
little margin for competing writers. An earlier isolated 10,000-lot
expiry measured 2033.23 ms before batching and 501.83 ms after batching
before explicit index selection. Repeat across machines and cold caches.

During overlapping suites the intermediate batch implementation took
2,421.73 ms for 10,000 expirations. Before debit index selection the same
load exercise took 25,736.95 ms for 10,000 fragmented allocations.
With browser work still running, the final version took 600.96 and
345.61 ms respectively. The background workloads differed.

### Register load

Use the [phase 4 method](phase-04.md#measurement-conditions). Two, two
and four registers respectively, ten initial movements per profile,
three warmups per action, serial reads and concurrent writes. Inclusive
percentiles cover the final call in milliseconds. Throughput includes
preparation. Retry counts include setup and warmup with up to two retries
per call using the same key. Database and sidecar bytes at stage start
were 2,002,944, 14,258,176 and 122,396,672. The largest sampled process
peak working set was 96,862,208 bytes, sampled every two seconds after
startup. No browser or unit suite ran during these stages.

| Profiles | Action | Samples | p50 | p95 | p99 | Flows/s | 503 retries |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | account | 20 | 28.5 | 68.21 | 612.56 | 15.49 | 0 |
| 100 | purchase | 100 | 43.17 | 71.15 | 84.11 | 24.53 | 0 |
| 100 | redeem | 100 | 39.6 | 69.61 | 96.48 | 13.66 | 0 |
| 100 | approve | 100 | 49.77 | 97.38 | 120.92 | 10.05 | 1 |
| 100 | report | 20 | 31.56 | 35.06 | 37.23 | 31.35 | 0 |
| 100 | ranking | 20 | 35.08 | 41.9 | 46.98 | 28.05 | 0 |
| 1000 | account | 20 | 25.72 | 30.52 | 30.8 | 37.99 | 0 |
| 1000 | purchase | 100 | 42.67 | 72.38 | 91.41 | 19.05 | 1 |
| 1000 | redeem | 100 | 44.19 | 88.33 | 1512.3 | 10.69 | 1 |
| 1000 | approve | 100 | 145.94 | 748.97 | 1044.33 | 3.24 | 0 |
| 1000 | report | 20 | 54.17 | 88.9 | 97.36 | 16.18 | 0 |
| 1000 | ranking | 20 | 93.36 | 174.12 | 1030.28 | 6.71 | 0 |
| 10000 | account | 20 | 48.13 | 62.04 | 62.89 | 21.32 | 0 |
| 10000 | purchase | 100 | 128.69 | 231.0 | 582.46 | 14.16 | 0 |
| 10000 | redeem | 100 | 128.48 | 198.11 | 617.62 | 10.3 | 0 |
| 10000 | approve | 100 | 106.45 | 153.11 | 160.26 | 11.96 | 0 |
| 10000 | report | 20 | 144.61 | 282.95 | 287.6 | 5.91 | 0 |
| 10000 | ranking | 20 | 490.13 | 851.42 | 939.59 | 1.84 | 0 |

All three retries resolved. Each stage met the 100 ms balance and
250 ms sale p95 targets on this run. Report p95 stayed below 500 ms.
Ranking missed that dashboard target at 10,000. Approval p95 at 1,000
and redemption p99 at 1,000 warrant further profiling. These are
end-to-end local calls, without isolated lock timing. The acquisition
budget remains one second. Keep transactions atomic and measure lock
admission, disk flushes and ranking plans under sustained mixed loads
before considering proactive expiry or additional indexes.

### Customer load

An overlapping run stopped on HTTP 503 during visits at 1,000 profiles.
The sequential rerun completed without retries. Each stage used 100 serial
searches and 100 visits across four clients. Search p95 stayed below
150 ms. The final database was 357,990,400 bytes at stage start.
Traced Python peaks for 20 further searches ranged from 168,855 to
170,091 bytes. They exclude native and operating system memory.

| Profiles | Search p50/p95/p99 ms | Searches/s | Visit p50/p95/p99 ms | Visits/s |
| --- | --- | --- | --- | --- |
| 1,000 | 40.08 / 61.50 / 79.19 | 23.1 | 71.50 / 184.21 / 247.90 | 46.4 |
| 10,000 | 41.33 / 63.09 / 115.66 | 17.5 | 69.11 / 243.13 / 478.92 | 40.8 |
| 100,000 | 36.96 / 57.65 / 86.12 | 18.7 | 69.09 / 212.69 / 256.54 | 44.9 |

### Insights and remaining gates

The [Insights fixture](phase-02.md#measurements) checks totals before
reporting 100 timed samples per operation after five warmups. Under
overlapping load p50/p95/p99 in ms were 97.577 / 179.307 / 1911.253
for writes and 510.573 / 759.947 / 888.738 for history. Alone they
were 86.406 / 131.550 / 1120.686 and 376.374 / 768.002 / 1120.281.
The isolated run took 57.46 seconds and ended at 11,694,080 database
bytes. History missed the 500 ms target in both runs.

Local regression is complete. Performance acceptance remains open.
Prioritize historical aggregation, ranking and writer contention.
Repeat on representative Linux hardware with recording continuity,
storage pressure, prolonged concurrent use, independent accessibility
testing, labeled field counts and authorized device and provider checks.
Require off-host restore drills, agreed recovery objectives, security,
privacy, retention, licensing, fiscal and labor reviews. Keep phase 6
blocked without independent legal and technical approval. No biometrics,
real personnel use, pilot, publication or production authorization.

## Performance follow-up after 91a47cbdb

The owner requested another synthetic pass on the same local branch.
Reproduce with the commands above and the Insights benchmark. Run one
workload at a time. Same Windows laptop, schema, dependency versions,
durability settings and request deadlines. Samples vary with disk and
scheduler load. The earlier numbers remain the baseline.

### Ranking

EXPLAIN QUERY PLAN on a fresh 10,000-profile benchmark fixture showed
sales_period scanning by day for each member's latest qualifying purchase.
The correlated queries now require sales_recency and loyalty_first_expiry
so both start at the member key. Consent, branch filters, tie breaking,
page boundaries and the final authorization check remain in place.
Three raw queries before the change took 238.10, 224.79 and 225.81 ms.
Afterward they took 65.63, 65.51 and 66.91 ms. These exclude HTTP and audit.

The full staff benchmark repeated all 18 stages without a 503 retry.
The table shows p95 in ms. At 10,000 profiles, ranking p50/p99 were
89.59/459.13 ms at 8.32 flows/s. Purchase p99 was 509.14 ms.

| Profiles | Account | Purchase | Redeem | Approve | Report | Ranking |
| --- | --- | --- | --- | --- | --- | --- |
| 100 | 20.41 | 51.41 | 49.56 | 47.37 | 21.75 | 48.16 |
| 1,000 | 18.04 | 54.23 | 54.75 | 45.74 | 29.13 | 31.34 |
| 10,000 | 24.01 | 167.22 | 107.74 | 65.73 | 74.43 | 275.32 |

### Insights

The history cursor projects metric columns in accumulator order and uses
tuples locally. It skips comparison signatures once a quality defect or
missing prior period rules out comparison. The historical read over
10,105 buckets measured 116.803 / 292.910 / 372.125 ms at p50/p95/p99.
The traced peak was 58,412 bytes. Writes measured 63.830 / 71.692 /
1047.546 ms. This standalone engine exercise does not run the staff
lifespan. The write tail still warrants investigation.

### Writer contention

Staff startup opens one idle query-only connection per app to avoid a
final connection checkpoint and WAL reopen between requests. It holds
no read transaction and closes on shutdown. Account for WAL and shared
memory sidecars when sizing disk. Use the backup command even when idle.
Independent Database instances in the process share one writer lock per
absolute path. SQLite still coordinates separate processes. Writer
admission retains the one-second local timeout and FULL synchronization.

A timer around successful write transaction entry included connection
setup, lock acquisition, BEGIN IMMEDIATE and version checks. Across 2,776
admissions including setup and verification, p50/p95/p99 were 5.89 /
50.96 / 91.12 ms and maximum was 534.52 ms. The measure excludes commit.

A separate paired test used four Database instances on one disposable
file per version. Four threads met at a barrier before each of 50 rounds,
then each attempted one organization version increment without retries.
The current run held one staff WAL handle. Both runs verified the final
version against successful commits. Times in ms include successful calls
only. The second series ends after commit and connection close.

| Revision | Committed | Admission p50/p95/p99 | Total p50/p95/p99 | Commits/s |
| --- | --- | --- | --- | --- |
| 91a47cbdb | 197/200 | 24.98 / 64.40 / 1104.90 | 29.00 / 715.90 / 1622.85 | 21.01 |
| Follow-up | 200/200 | 12.85 / 18.82 / 19.82 | 15.94 / 22.31 / 23.04 | 195.29 |

Customer search p95 at 1,000 / 10,000 / 100,000 profiles was 227.89 /
15.71 / 15.60 ms. Visit p95 was 67.73 / 63.70 / 66.75 ms. The smallest
search stage exceeded 150 ms. Database size reported by the customer
benchmark and health panel covers only the main file. For example,
the 1,000-profile main file still occupied 851,968 bytes before checkpoint.
Monitor total volume use including sidecars.

Two fresh repetitions restricted to 1,000 profiles measured search p95
of 21.43 and 15.79 ms and visit p95 of 50.93 and 50.01 ms. The original
spike remains unexplained. Do not extrapolate to sustained mixed traffic,
other storage media or shared NVR hosts.

Commit c2730bc34 passed 103 commercial tests including new coverage for
expired balances and tied ranking pages, repeated civil hours, weighted
metrics, writer timeout, checkpoint progress and read-only idle behavior.
Ruff check and format, strict mypy and the focused repeated-hour retest
passed. Six targeted Chromium cases passed on the existing production
bundle through the bridge across desktop, tablet and mobile for Insights
measurements and split-payment reports. All external gates remain open.
