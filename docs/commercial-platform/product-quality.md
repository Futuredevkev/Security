# Product quality checkpoint

Control afcf975831b908f751139e9c645688f7bb093195. Compare with
aa063a28da370fd4ef6951ed36f22256fec2be2a and its child b0c13d07b.
Use synthetic data only. Keep recording, alerts and permissions ahead
of optional reporting. Budget before reporting changes: zero additional
recorder queries, network calls, background workers or writes. Limit the
optional offline calibration check to 256 cells per hour and the temporal
table to 168 cells. Reject missing scope or calibration. Require zero
additional lost segments and missed critical alerts in paired trials.
These are acceptance criteria, not measured results.

## Lab notes, December 21, 2026

The product is still restricted to synthetic lab use. Pilot and production
remain on hold under [release validation](release-validation.md).
The comparison used Windows 11 x64, Ryzen 5 7600X, RTX 4060, about 15 GiB
usable RAM, Python 3.11, Node 24.16 and a network-isolated Linux image
ghcr.io/blakeblackshear/frigate:aa063a2. No hardware inference was run.

### Checks and boundaries

- From the repository root run python testing-scripts/check_continuation.py.
  This needs local history. Checks cover HEAD and the original manifest.
  The 13 transfer files matched locally after BOM and newline normalization.
  Only alcances.json matched the original digest as a Git blob.
- Run python -u -m unittest discover -s commercial/tests and
  python -u -m unittest discover -s sensors -t . in a disposable environment.
  Commercial passed 183 before and 186 after. Sensors passed 22.
  The synthetic 40-question staff bank measured 15.38/20.57/24.40 ms
  for p50/p95/p99 before and 18.45/26.46/28.46 ms after. Background load
  differed. No performance inference is justified.
- In commercial/web run npm ci, npm run build, npm run i18n:check,
  npm run lint and npm run e2e -- --workers 2. The three browser profiles
  passed 69 checks. Repeat the Insights measurements test to capture the
  compact table and full grid. Keep the synthetic clock in mind.
- From web run node e2e/scripts/lint-specs.mjs then npm run e2e:build
  and npx playwright test --config e2e/playwright.config.ts --workers 2
  e2e/specs/settings. The historical 20 diagnostics matched by file and rule.
  The 14 changed specs passed 206 checks with 10 existing mobile skips.
  After narrowing the drag exception, a separate transcode run passed 12
  with two desktop-only drag cases skipped. Do not sum these overlapping runs.
  A missing browser and a preview startup timeout required isolated retries.
- Linux OpenAPI matched. Generating config translations added 180 lines
  for security_alerts in global.json. The other config files matched.
  A missing generated version module broke the first integration run.
  Use the image's version.py in a disposable Linux source copy. Avoid
  concurrent Linux runs on this host. The virtual disk stalled under load.
  A pending or interrupted run gives no evidence of recorder reliability.

### Data boundaries

Frigate owns video, detection, alerts and camera permissions. The sensor
adapter supplies observations independently. Commercial administration
and the customer portal have separate clients. For merchant counts,
Insights.tsx reads the scoped API. insights/views.py checks actor, role,
organization, installation and branch before insights/report.py joins
flow_bucket to access_revision. Export requires the owner grant. The
five-minute rows show activity only. Missing rows cannot certify coverage.

The compact view lists only hours with recorded crossings. An exit alone
can produce an observed entry count of zero. The full grid uses a fixed
visual cap of 60 entries per selected weekday/hour across the entire date
range. Compare raw counts only over comparable periods. The cap is a
display choice, never a capacity or alert threshold.

insights/spatial.py is a separate offline contract. A trusted caller must
supply an authorized disjoint 16 by 16 plan mask, source, installation,
organization, plan revision and UTC hour. Change revision on recalibration.
One counter represents crossings within independently verified minutes.
Zero minutes means uncovered. Under 30 minutes or one to four crossings
means insufficient evidence. Otherwise divide crossings by covered hours.
These are provisional lab thresholds. Counter rows cannot verify their own
origin, geometry or duration. No ingestion, persistence, role grant or live
map is enabled. Never derive these inputs from dwell samples or video identity.

### Facilitated usability script

Use disposable accounts, synthetic evidence and no real transactions.
Record task time, steps, errors, unprompted recovery and whether participants
can explain remaining uncertainty. Repeat with keyboard and screen reader,
both themes and a narrow viewport. Stop before any physical action.

| Role | Task | Expected explanation |
| --- | --- | --- |
| Administrator | Open an alert, locate the clip, inspect a gap and undo a test correction | Detection and playable evidence can differ |
| Installer | Disconnect a simulated sensor and check a simulated camera | Identify the affected source and last good observation |
| Merchant | Compare recorded hours and the full grid, simulate a campaign and trace a refund | A missing hour is unknown and a refund affects net sales |
| Staff | Claim a synthetic order by QR, share credit and dispute the result | Credit comes from explicit records and can be reviewed |
| Customer | Place a test order, check points, redeem and withdraw consent | Explain the effect on future processing |
| Assistant user | Ask both assistants for a sourced answer and an unavailable period | Distinguish evidence from abstention |

### Recovery

Revert the compact table before the earlier legend change. The offline
projection can be removed independently. Neither change migrates data.
Revert test-only changes independently. Regenerate config translations
when reverting their underlying fields. Preserve evidence before retrying
any interrupted suite. Follow the separate restore and reconciliation
procedures in [operations](operations.md) and [integration](platform-integration.md).

## Recovery and visual follow-up

The unsigned commercial archive at 26c89cc53ef64dac4b780a7414b3c7c4a78fad10
had SHA-256 c1c0f447758787d3c2c27f7e7339086aa53085d41412aea59b9d7675fe60afff.
Follow the package procedure in platform-integration.md with
COMMERCIAL_PREVIOUS set to a fresh extraction of afcf97583 containing
commercial and local_ai.py. ZIP integrity, previous reader and recovery
passed. One synthetic 1,036,288-byte backup took 32 ms and restore took
15 ms. This does not cover NVR media, field cutover or concurrent writes.

The short viewport regression passed for 320, 375, 390, 768, 820, 1024,
1366, 1440 and 1920 pixels in each commercial browser profile. It checks
the first recorded count and page width. It does not certify the rest of
the application, zoom, speech output or user comprehension.

Paired desktop captures of the historical original and received NVR
show the extra navigation item with similar panel placement. The fixture
left Live loading and rendered Invalid Time in Review on both revisions.
Investigate mock shapes and wait for decoded frames before video comparisons.

The two disposable Linux containers were stopped after disk contention.
One group of 230 tests passed in the full run. Neither the full suite nor
the 30-module integration run completed. Repeat serially in an isolated
Linux environment with storage headroom. No release decision should rely
on these incomplete runs.

### A02 replay regression

With one station serving five per bucket, an opening queue of zero and
arrivals 10, 6, 9, 2, 6, 7, the reference catches the first crossing and
the wider margin catches only the second. Both miss one crossing. The
trial reduces false warnings from one to zero but loses an earlier hit.
The former count comparison labeled this an improvement. Require every
reference hit to remain at the same five-minute slot. The two internal
sets hold at most ten indices each and never leave the replay. The positive
control uses arrivals 10, 7, 8, 2, 5 and preserves the original hit.

Run python -m unittest commercial.tests.test_forecast commercial.tests.test_staff_chat.
All 24 passed. The previous full commercial run predates this change.
No live warning, capacity change or staff assignment is authorized.
Revert the replay change independently if needed and disregard improvement
labels from the prior version.
