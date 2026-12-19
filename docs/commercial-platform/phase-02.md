# Phase 2 validation record

Implementation target `codex/phase-02-business-insights`, published base `291d641984b8d1df1fef8ef20dadcdf7989301c2`, local code through `9d004366b`. See [operating instructions](insights.md), [approved design](phase-02-approved-design.md) and [handoff](handoff.md). Local synthetic evidence only. No integration or production approval.

## Reproduction

Follow the [phase 1 installation guide](foundation.md). Use Python 3.11 in a dedicated environment and Node 24. From the repository root, using a disposable test host without live inputs, run the following.

```powershell
python -m pip install -r commercial/requirements-test.txt
python -m pip check
python -m unittest discover -s commercial/tests
ruff check commercial
ruff format --check commercial
mypy --strict commercial
python -m commercial.insights.benchmark
$env:COMMERCIAL_PYTHON = (Get-Command python).Source
Set-Location commercial/web
npm.cmd ci
npm.cmd run lint
npm.cmd run i18n:check
npm.cmd run build
npx.cmd playwright install chromium
npx.cmd playwright test --workers=2
```

Windows local results on December 19, 2026. Python 3.11.9, SQLite 3.45.1, Node 24.24.0, npm 11.6.2 via its local CLI. All 46 commercial tests passed in the final run. Injected storage and batch failures produced the expected sanitized errors. Dependency check, Ruff lint and format, strict mypy on 31 files, ESLint, Prettier, locale parity, TypeScript and Vite production build passed. The JavaScript bundle measured 402.67 kB, 128.37 kB gzip.

Chromium ran 18 passing cases, six per viewport. The first Insights scenario originally timed out looking up a translated select by exact label. Switched to its accessible combobox role and name. All six Insights cases passed again after export changes. Playwright serves the production bundle by interception and sends requests to a real ASGI TestClient. It provisions a temporary database, offline camera settings and sample aggregate for the measurement scenario. No server, live broker or video source was used for these flows.

With isolated NVR test dependencies, `python -B -m unittest discover -s frigate/test -p test_security_alerts.py` passed 33 tests. The extra outbound WebSocket test could not import the NVR stack (missing aiohttp after adding ws4py). The Windows interpreter also lacks the Unix resource module imported by frigate.util.services. The full NVR suite requires a compatible environment. No NVR code, endpoints or generated specifications changed.

## Measurements

Intel Core i7-6500U, Windows, one synchronous writer followed by one reader. One run, temporary local SQLite, five warmups then 100 timed operations each. No broker, HTTP, TLS, accelerator, camera or NVR workload. Elapsed 34.68 s including fixture preparation within the timed section. Zero failed assertions. Numbers describe the measured code path and machine only.

| Operation | p50 ms | p95 ms | p99 ms |
| --- | ---: | ---: | ---: |
| Commit 100 observations with Python allocation tracing enabled | 63.202 | 83.914 | 112.271 |
| Read a 40-day window over 10105 buckets, tracing disabled | 220.533 | 357.954 | 515.817 |

Each batch contains 25 concurrent outside-inside-inside-outside tracks. Across 105 batches, 10500 observations produced 5250 crossings, 2625 entries, 2625 exits and 2625 completed visits. Added 10000 synthetic historical buckets for the read check. Each read returned 12625 entries. Read p95 was below the provisional 500 ms target for the storage rollup only. Measure authenticated end-to-end latency separately.

| Batches | Main database bytes | Current traced bytes | Peak traced bytes |
| ---: | ---: | ---: | ---: |
| 0 | 241664 | n/a | n/a |
| 5 | 495616 | 49578 | 78887 |
| 55 | 3153920 | 58806 | 87691 |
| 105 | 5763072 | 61030 | 89971 |

After historical seeding the file was 11071488 bytes. One extra traced history read peaked at 60688 Python bytes. File figures exclude sidecars and snapshots. Tracemalloc excludes native SQLite allocations and is not process RSS. These tests do not establish sustained capacity, memory isolation, broker throughput or shared-host safety.

## Acceptance matrix

Rows describe implementation or test evidence unless marked partial or pending. Test references are in [commercial/tests](../../commercial/tests) and [browser scenarios](../../commercial/web/e2e/admin.spec.ts).

| ID | Evidence and boundary |
| --- | --- |
| F2-01 | Owner creation, revision, stale edit and disable in test_mappings_calibration_and_disable. |
| F2-02 | Installation ownership and private camera allowlist checked. Conflicting camera rejected by unique active index. Zone names require operator verification. |
| F2-03 | Labeled AB and BA paths plus multi-track reference totals in test_flow and test_reference_reconciliation_and_scope. |
| F2-04 | Durable receipt and duplicate replay in test_atomic_reentry_restore_and_retention. |
| F2-05 | ABBAAB reentry, fresh evidence after expiry and per-track sequence recovery. |
| F2-06 | Overlaps, immediate reversals and conflicting same-time frames in the same batch quarantined. Already committed crossings are not retroactively changed by late evidence. |
| F2-07 | Expiry, end and tracking loss leave incomplete evidence. Test groups, late loss and ambiguity. |
| F2-08 | Verified count of 3 becomes 4 after two entries and one exit. Gaps invalidate the estimate. |
| F2-09 | Opening and correction histories persisted and snapshot verified. |
| F2-10 | Independent expected inside dwell of 1 second and complete visit of 2 seconds in labeled sequences. |
| F2-11 | All four calendar resolutions exercised against seeded history. |
| F2-12 | Matched prior business days with identical local slots and revisions. Suppression on unmatched evidence. |
| F2-13 | Local weekday and hour cell asserted. Accessible table inspected in Chromium. |
| F2-14 | Bounded CSV download tested through API and browser. Print stylesheet targets the current report page. No printer certification. |
| F2-15 | Calibration access excluded from ordinary report. Manual comparison is local to the page. |
| F2-16 | Receipt, crossing, occupancy and bucket share one SQLite transaction. Failure injection and recovery exercised. |
| F2-17 | Replayed committed observations against a new engine. Stored totals preserved. Unflushed observations can be lost. |
| F2-18 | Adapter outage and loss tests with gap invalidation. Unknown coverage remains explicit. |
| F2-19 | Reverse-order input buffered and late observations quarantined. |
| F2-20 | Limits, overflow, track pressure and batch ceiling tested. See private settings. |
| F2-21 | Optional consumer runs in the commercial process outside the MQTT callback. No NVR dependency. See F2-49 for hardware. |
| F2-22 | Revision foreign keys retain historical totals after disable and mapping edits. |
| F2-23 | Snapshot restore preserves counts and correction history, disables intake and invalidates sessions and occupancy. |
| F2-24 | Direct per-bucket SQL compared to the crossing ledger and separately calculated labeled round trips. |
| F2-25 | America/Montevideo 03:55 belongs to the previous business date with a 04:00 boundary. |
| F2-26 | Foreign organization owner denied report and CSV with valid credentials. |
| F2-27 | Assigned manager allowed, other branch denied. |
| F2-28 | Owner export switch, CSRF, concurrency and revocation before release covered. Cashier and manager download denied. |
| F2-29 | Synthetic extra attributes dropped before projection. Database dump inspected for excluded attributes and raw track ID. |
| F2-30 | Dry run and bounded deletion verified with intake disabled. See retention exclusions. |
| F2-31 | Commands use existing scoped audit and receipts. Calibration revisions and correction reasons retained. |
| F2-32 | Independent commercial credentials. No NVR permission or command path added. |
| F2-33 | Existing navigation, shared UI primitives, modal, tokens, fonts and theme styles reused. |
| F2-34 | Chromium at 1366 by 768, 820 by 1024 and 375 by 812. Mobile screenshot inspected and viewport width asserted. |
| F2-35 | English and es-UY key parity and language switch exercised. |
| F2-36 | Light, dark and high-contrast workflows exercised. |
| F2-37 | Shared loading and retry UI plus unavailable, degraded and empty cases. |
| F2-38 | Keyboard modal focus restoration, labeled controls and numeric heatmap table. Screen reader certification remains external. |
| F2-39 | 18 production-bundle Chromium scenarios passed. |
| F2-40 | Missing intervals omitted. Unknown occupancy and insufficient durations shown explicitly. Coverage never inferred from silence. |
| F2-41 | Reproducible synthetic benchmark and percentiles above. |
| F2-42 | Indexed range query over revision-scoped flow_bucket records. |
| F2-43 | Database and Python allocation samples above. Native RSS and sustained growth require host testing. |
| F2-44 | 30 original commercial cases retained, original four browser workflows on three sizes and 33 alert regressions passed. Full Linux NVR regression remains open. |
| F2-45 | Partial. Separate labeled oracle, direct SQL reconciliation and fault injection passed. Independent reviewer sign-off is outstanding. |
| F2-46 | Updated handoff, operator guide and evidence record. |
| F2-47 | Source disable, grant checks, engine restart, backup restore and offline cleanup exercised. |
| F2-48 | Pending representative hardware and independently labeled human counts. No physical accuracy claimed. |
| F2-49 | Pending representative NVR coexistence measurements. No production safety claim. |
| F2-50 | Reviewed changes against 291d64198, checked paths and whitespace and organized local commits. No publication. |

## Remaining gates

Use the [measurement protocol](operations.md) after separate authorization. For F2-48 obtain reference observations per entrance and direction across lighting, crowding and occlusion. Report sample size, matching rules, precision, recall, F1, ambiguous fraction, coverage, interval count error and occupancy drift. A difference of aggregate counts cannot demonstrate precision or recall. For F2-49 compare NVR alone, disabled, normal, overload, outage, disk pressure and recovery under matched workloads. Record recording gaps, frame loss, detection latency, alert delivery, CPU, RSS, I/O and network usage. Stop on recording disruption. Require independent review, site privacy approval and separate integration approval.
