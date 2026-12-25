# Local implementation sequence

## 01 Mobile orders

Parent 087b8671e356650924a895e11892dad20c4a80ef includes the sensor console.
No change to the security question -> authorized tools -> response or classifier
example -> evaluation -> rollback paths. No new model, process or dependency.

| Requirement | Existing authority and extension | Local checks | Rollback |
| --- | --- | --- | --- |
| Branch seller | Staff session and CSRF, restrict a branch account before dispatch | denied overview and foreign branch | deactivate account |
| Independent switches | Owner, immutable organization > business > branch > register restrictions | denial and stale prices | publish off |
| Handoff | Seller draft -> sent -> leased by one open shift -> returned or released to queue -> sold only by lease holder | concurrent claims, stale revisions, timeout, QR | cancel before posting |
| Recovery | Purchase -> journal + payments + loyalty + order link + merit in one SQLite writer | lost reply, receipt lookup, forced rollback | independent return request and approval |
| Merit | Receipt -> versioned proposal -> participant response -> independent correction | split rounding, pending POS, dispute | append correction |
| Scale | Two simultaneous operators with 100, 1000 and 10000 profiles | target p95 under 250 ms and p99 under 1 s | disable orders |

Seller edits return to draft and revoke codes. Unsold orders expire after a day.
Transfer releases the lease to the branch queue. A five minute abandoned lease
can be reclaimed. Version conflicts require refresh. Restore invalidates open
orders and freezes sales pending independent reconciliation.

### Installation and authority

Use the released tree of this branch as a unit. Only the final revision of
011 is intended for installation. Never migrate from an intermediate
development commit. Follow [foundation](foundation.md) and [sales](sales.md)
for backup, local origin, secret, currency, timezone and register setup.
Start the staff service with sales enabled on a private synthetic database.
Upgrade both bundles together. No new package, license, background process,
inference, broker or NVR route is required. The existing QR encoder and
Inter assets ship in the staff bundle. Keep locked wheels and the unsigned
rehearsal package offline. No live use is authorized.

| Account | Allowed actions | Boundary |
| --- | --- | --- |
| Seller | Prepare, change, send, cancel own orders and answer own credit proposals | One assigned branch. No sales reads, drawer, membership lookup, reports, grants or media |
| Cashier | Review queue, take, release, return and post with own open shift | Membership code optional at checkout. Never enter payment credentials |
| Manager | Review branch disputes, correct and cancel abandoned work | Existing explicit register grant needed to post |
| Owner | Configure, approve, pause, close, map POS and review across own branches | An active register shift still belongs to its operator |
| Independent reviewer | Manager or owner outside the cashier, creator and current and proposed recipients | Supply a reason. Corrections append evidence and restart participant responses |
| Admin | Manage accounts and existing program rights | No order policy authority. Existing register assignments still apply |

Use Staff access to create a dedicated Presale only identity. For a branch
change, resolve outstanding work before reassigning. This restriction on the
legacy branch role is decoded before authorization, including on session
refresh. Account changes revoke sessions, register grants and POS mappings.
Deactivation, loss of presale status or reassignment cancels open drafts and
leases. Never derive authority from the stored legacy role alone.

### Operator rehearsal

1. In Sales and loyalty select a branch and open Orders. Edit the owner
   settings locally. Inherit leaves a scope unspecified. An explicit off at
   any parent wins, and the smallest explicit discount cap wins. With no
   applicable rule, switches and discounts are off. The confirmation previews
   effective switches, limits and a sample before applying the next version
   immediately. Cancel discards approval. Publish off to stop new work and
   keep history. Publish a new version to reopen. This has zero compensation
   budget. The shared loyalty program remains independent.
2. For a synthetic clothing store enable both switches. Enter two lines in
   the price list, A 30000 and B 40000. Use integer minor units per unit
   here only. The branch list allows up to 100 codes. A blank list explicitly
   selects manual verification. A discount of 500 permits up to 5 percent
   off listed gross. Recheck configuration after currency changes.
3. In another browser sign in as seller. Add two A with line total 600
   and one B with line total 400. Choose individual, team, pending, none
   or shared. For a split use two active branch IDs and 6000 plus 4000.
   Observations are fixed choices. A voluntary identification request leaves
   the customer credential with the customer until checkout. Save, then send.
   Local edits expire after 15 minutes or on leaving the editor. On lost
   connectivity retry the unchanged draft or refresh and compare revisions.
4. In a separate cashier session open the assigned register. Select the
   queued order, type its opaque code or scan with a keyboard reader and
   Enter. The QR expires in five minutes and resend replaces it. Ten code
   submissions per actor per minute are allowed. A code grants no permissions.
   Review creator, participants, prices and line totals. Return for correction
   or release to the queue for transfer. Re-save and send after policy changes.
   A stale review must never be copied into a direct sale.
5. Enter the customer code only with consent. Check the award preview or
   proceed anonymously. Record 300 cash and 700 card, review and confirm.
   A reported outage requires status lookup on the same register and user.
   The existing durable key survives reload. Never submit an independent
   replacement. Refresh on the phone for the receipt ID without tenders.
6. In Orders review credit by receipt ID or inbox. Accept or dispute.
   A reviewer checks the original proposal and records a reason for any
   correction. To reverse a correction, append a new independently reviewed
   allocation. A claim, duplicate suspicion or declared self-purchase is
   evidence for review only. Use Operations and Approvals for actual returns.
   A 250 card refund leaves 750. Gross shares remain historical. Review the
   remaining sale separately. No automatic debt or award is created.

| Example | Orders | Attribution | Procedure |
| --- | --- | --- | --- |
| Kiosk | Off | Off | Direct anonymous or voluntary loyalty |
| Clothing | On | On | Listed prices, split credit |
| Furniture | On | On | Assisted order with pickup or delivery |
| Restaurant | On | On | Branch collective |
| Self-service | Off | On | Reviewed POS import, unmapped credit pending |

### Integration and recovery

Staff POST /api/v1/sales/orders uses the existing Origin, session, CSRF
and UUID key. See Command in commercial/orders.py for list, configure, map,
save, send, claim, release, return, cancel, history, accept, dispute and
correct. Administrative retry receipts omit the raw code. Reissue after
a lost handoff reply. Lists show at most 50 recent personal entries or 50
active queue entries with the current shift first. The credit inbox is a
bounded projection. Use receipt lookup for older claims. Direct purchases
still use sales/write. Pre-upgrade purchase fingerprints omit absent new
fields. The shift, order version, policy digest, line totals, currency and
participants are checked in the same writer as the receipt. Refresh and
resubmit after conflicts. Indexes trade additional writes and space for
scoped queue retrieval, unique token and sale lookups, and recent reviews.

Only use synthetic pos-v1 deliveries. The owner associates an external code
with an active branch ID. Clear the staff ID to remove it. The optional
seller and occurred fields are an external code and UTC epoch seconds.
The import preview and original batch/reference controls remain mandatory.
Only current mappings effective at the supplied time through posting can
produce individual proposals. Unmapped, future, undated and other formats
stay pending. This adapter has no independent external identity attestation.

For stage 02 reuse LINES, PURCHASE and RETURN in commercial/tests/test_orders.py.
For stage 03 join sales_entry.id to order_event.subject by authorized branch
and receipt. Version 1 is the proposal. Read later responses and corrections
in order. Evidence carries policy versions, actor, source, creator when
applicable, cashier, mapping when available, basis points and gross minor
units. Largest remainder resolves ties by staff ID. Count the original sale
once, including collective cases. Derive approved returns from the sales
journal. Do not infer working time, eligibility or commission from credit.
Team still excludes imported tickets and requires original manual shift
ownership. Customer awards, working hours, compensation and assistant
questions belong to later stages.

Use the existing storage reserve and protected offline backup procedures.
Expiry limits use, not audit retention. Keep the synthetic database only
for the authorized rehearsal. Remove the entire disposable copy afterward.
Do not delete individual journal entries. Restore only to a new path.
Open orders expire, external mappings clear, sessions and grants are revoked,
and the sales freeze blocks new writes. Compare the latest independent
receipts and returns, including all activity after the snapshot. Internal
checks alone cannot identify missing later sales. Resolve discrepancies
before owner resume. To withdraw, disable orders and credit, resolve reviews,
deactivate sellers and retain the upgraded database. Downgrade requires the
matching old backup and independent reconciliation of all later operations.

### Local evidence

Windows, Python 3.11.18, Node 24.16.0, Ruff 0.17.8, mypy 2.5.0 and
Vite 8.4.4. No lockfile or dependency change.

| Check | Local result |
| --- | --- |
| python -m unittest discover -s commercial/tests | 126 passed in 95.475 s including prior revision upgrades, independent returns, package and restore |
| commercial.tests.test_orders | Included in discovery. Real ASGI, SQLite and synthetic accounts. Branch and organization isolation, denial, code expiry and throttling, permission loss, competing leases and competing purchases, rollback after journaling, hold, stale rules, mapping, allocation and dispute |
| ruff check commercial and ruff format --check commercial | Passed |
| python -m mypy --strict --follow-imports=silent commercial | Passed on 68 files |
| npm ci --no-audit --no-fund, npm run build, npm run lint, npm run i18n:check in commercial/web | Both production bundles passed. Lazy Orders 10.79 kB, 3.75 kB gzip. Sales 26.50 kB, 7.88 kB gzip |
| Focused Playwright run below | 15 passed. Chromium desktop, tablet and 375 px. Independent owner, seller and cashier contexts share the isolated ASGI bridge. The portal runs its own isolated customer fixture |
| python -m commercial.deployment.package . stage01.zip and python -m zipfile -t stage01.zip | Passed on code revision 9ee2492f3. Extract to an empty directory, copy commercial/deployment/rehearse.py there and run python -m rehearse. Staff and portal assets, backup and restore passed. Disposable store 937984 bytes, backup and restore about 47 ms each |

    npm run e2e -- --workers=2 --timeout=90000 --grep "orders:|sales: lost|sales: split|sales: cashier|independent customer"

The seller switched to Spanish and back in dark high contrast. The checkout
used keyboard Enter, manual input and a production SVG. For a synthetic
decoder check set ORDER_QR_FIXTURE to a temporary PNG path on a single
worker, run the orders test, then use OpenCV QRCodeDetector.detectAndDecode
in the existing isolated Linux lab. It decoded the expected O- prefix and
16 uppercase hexadecimal characters. Delete the temporary image. The
browser injected the displayed code and aborted the successful write
response. Reload and status restored the original receipt. The independent
API case verifies one 100000 minor unit sale and one proposal. The member
case verifies exactly ten pending points under a program hold.

Initial test harness failures included using an administrative PATCH helper
for POST, type annotations, a hidden settings preview and a misencoded test
selector. Corrected and reran the affected suites. The desktop commercial
interpreter lacked requests for NVR tests. The first Linux run needed the
Makefile version module. Cold Keras import also bypassed the existing
MobileNetV2 test mock for the first crop and tried to fetch weights.
Network isolation prevented the download. Repeated offline with the
applications module loaded before the test mocks. No production classifier
change or model download. For reproduction extract a git archive containing
frigate, sensors and migrations into a disposable working directory in the
existing local Linux image, use temporary memory filesystems for the working
directory and /tmp, disable networking and health checks, and generate
frigate/version.py using the Makefile version and short commit. Run

    python3 -u -c 'import tensorflow.keras.applications,unittest;unittest.main(module=None)' frigate.test.test_chat_tool_approval frigate.test.test_classification_input_parity frigate.test.test_security_alerts frigate.test.test_sensor_console sensors.test_lab sensors.test_bridge

All 93 directed tests passed after preloading. This is an input parity
check with mocked fitting. The unmodified NVR tree reproduced the parent
20 errors in 49 files using node web/e2e/scripts/lint-specs.mjs. No change
to Frigate endpoints, WebSocket topics or generated contracts. No complete
NVR suite, real inference, physical scanner, screen reader or field trial.

### Load and operating limits

Run python -m commercial.tests.order_load. To repeat the baseline, extract
the commercial directory from the parent with git archive, copy only
commercial/tests/order_load.py into its tests and run from that isolated tree.

    python -c "from commercial.tests.order_load import measure; measure(False)"

Each cell is p50 / p95 / p99 in ms, inclusive quantiles of 100 ASGI calls
with two open register sessions. The parent posts anonymous payments.
The new purchase also records collective credit. Overview measures server
access to the open till, not device rendering. Each queue response includes
50 two-line pending orders. The parent has no order queue.

| Synthetic profiles | Parent overview | Current overview | Parent purchase | Current purchase | Current queue |
| --- | --- | --- | --- | --- | --- |
| 100 | 15.88 / 28.01 / 184.82 | 14.32 / 21.10 / 44.37 | 12.79 / 21.02 / 27.89 | 14.62 / 22.20 / 27.89 | 10.28 / 16.28 / 18.64 |
| 1000 | 13.40 / 19.54 / 33.45 | 16.47 / 26.89 / 29.82 | 12.80 / 20.75 / 28.85 | 15.88 / 23.06 / 24.81 | 11.78 / 20.57 / 36.20 |
| 10000 | 13.32 / 19.97 / 22.08 | 13.99 / 21.25 / 22.91 | 14.48 / 22.68 / 184.45 | 14.06 / 21.64 / 23.78 | 10.08 / 15.36 / 17.15 |

Both predeclared budgets passed. Do not infer speedups from outliers or
extrapolate to sustained saturation, larger queues, networked clients,
real compensation or ranking workloads. No production capacity claim.

## 02 Customer campaigns

Parent 6a3397700d4ace467ddd45447184be3b558233a8. See the
[campaign guide and evidence](campaigns.md) for schema 012, permission
matrix, walkthrough, privacy boundary, load comparison and recovery.
Final commercial discovery passed 132 tests in 74.492 seconds including
two organizations, two branches each, permission loss and a reopened
staff application. The directed NVR run passed 93 tests and the selected
production browser suite passed 24. The prior NVR spec lint baseline
remains 20 errors in 49 files. No field deployment or live approval.

Keep stage 01 sales and credit evidence as the staff source. Do not count
campaign awards as sales or commission, share customer balances, access
customer aliases or derive staff identity from customers. The next staff
implementation can reuse the synthetic order fixtures and review the
period and tie tests independently. Assistant integration and combined
workload acceptance remain separate. Restore only to a fresh database and
check post-snapshot activity independently before resuming.

## 03 Team periods and incentives

Parent fff2f4efdaa0aeea7dc1d1712cb249409e10284c. See the
[staff guide, access matrix and H1 through H8 evidence](team-incentives.md).
Schema 013 adds isolated rehearsal events. Keep Team off outside synthetic
trials. The original Team, order proposal and customer program retain their
own rules. No new Frigate route, model, device, payroll or external action.

Stage 06 may use only authenticated list and view projections from
team/incentives. Honor the actor, source time, rule, approval history,
incomplete fees and absent comparisons. Never forward commands from model
output. Reuse Incentives.test_combined and test_late for independent
amounts and reversals. Retain the sales freeze after restore until all
later receipts and staff decisions have been checked separately.

Commercial discovery passed 143 tests, focused browser checks passed 30
and the isolated NVR checks passed 93. The inherited NVR specification
lint still reports 20 errors in 49 files. Full campaign review remains
slower than the checkout target at 10000 profiles. No field acceptance.

## 04 Local inference and resources

Parent 7bd058a4298760685a3c656e5d61c1af58a3d359. See the
[local planner contract, lab measurements and recovery](local-ai.md).
Ship local_ai.py with either application. Keep disabled pending an
approved offline runtime, weights, isolation and resource qualification.

05 reuses the manager chat role and admin authority. 06 binds the staff
service independently. Use Planner.probe and propose with separate
Scope, permission, health and audit callbacks. Share only the local
provider and admission locks. Never execute model text. Both stages
should reuse commercial.tests.test_local_ai and commercial.tests.ai_load
and add domain evidence, history, denial and question fixtures.

All five synthetic recording windows passed with real CPU detection.
Language selection was simulated. The Linux retry passed 177 directed
tests after a sensor subprocess timeout under load. The existing NVR
spec lint failure remains 20 errors in 49 files. No field acceptance.

## 05 Security assistant

Parent 709d52c174d6b99d0a46bf5576d97af6361f4551. See the
[security Chat guide, permissions, tests and withdrawal](security-chat.md).
Keep local inference off pending qualification. No new commercial
dependency, learning state, recording command or external delivery.
Stage 06 should use only the stage 04 leaf and staff authority.
Stage 07 owns the future learning review link. Preserve unknown results
where reviews or historical coverage are missing.

Local results include 40 bilingual cases, 198 directed Linux tests,
150 commercial tests, package restoration, 31 browser passes with one
platform skip and a separate desktop ASGI replay. The inherited 20 spec
lint errors and two Linux sqlitevecq typing errors reproduce on the parent.
No live model, device or field trial. Repeat combined load and operational
acceptance in stages 08 and 09.

## 06 Commercial assistant

Parent c8d83797cf550572c2ba0c6c803547edb8b4c70f. See the
[staff guide, access matrix and joint bank](staff-chat.md).
The executable bank pairs 40 staff cases with 40 security cases in
separate test modules. Stage 07 should preserve that separation and
keep learning outside both histories. Stage 08 should replay both banks
with its combined workload and stage 09 should repeat operational checks.
Keep the selector unbound pending qualified local inference.

Commercial discovery passed 162 cases, followed by 14 focused passes
including two additional tests. All 30 selected commercial browser
checks and 198 isolated Linux regressions passed. The inherited NVR
spec lint baseline remains 20 errors in 49 files. Standalone package,
backup, restore and prior session rejection passed on schema 013.
No model weights, real commerce, media authorization, deployment or
field validation. No change to Frigate or the customer portal API.

## 07 Adaptive analysis and supervised models

Parent fb344fc8b555b40f5eff822bba220018c2006cc0. Local verification complete on
codex/adaptive-learning. See [operation, measurement and withdrawal](adaptive.md).
This supersedes the interim status at c2ab18fef. The following evidence
uses synthetic inputs and offline integrations. Stage 07 is locally closed.
Do not treat this entry as authorization for deployment or advancement.
08 owns combined replay after completion and 09 owns the final independent
operational review. Field claims require separate evidence.

|ID|Owner and executable evidence|Measured effect, scope and withdrawal|Unverified or absent|
|---|---|---|---|
|A|security_alerts/habits.py, test_learning.test_temporal_spikes and test_security_chat.test_review_geometry|Four spikes in 37 covered slots, zero false versus 23 static. Admin [pauses all series](adaptive.md#a-paused-hours), removes hours or records a one-hour exception|test_reviewed_hours derives reviewed alarms. Other source series need reviewed inputs. No independent seasonal validation|
|B|api/learning.py, test_security_chat.test_review_operations, sensors.test_quality|Named admin review and revocation. Combined sensitivity 0.833 versus 0.667, false rate doubled. Keep baseline|No automatic sensor truth or field calibration. test_trial simulates an 80% gate. One false and one correct alert removed. No independent field validation|
|C|security_alerts/learning.py, test_local_detector and test_learning|6/6 synthetic states versus 2/6 baseline. [Laptop parity and CPU replay](adaptive.md#debian-laptop-replay) covers the shared input helper, eight marker boxes and four negatives. Retire lab model|test_masked_review verifies the opt-in frame adapter through approval, prediction and withdrawal. No real corpus, general detector fine-tuning or field accuracy|
|D|review_policy.py, ReviewLab.tsx, test_learning and review-lab.spec.ts|One local slot, explicit approval, rollback and [restore quarantine](adaptive.md#d-restore-and-withdrawal). Purge before uninstall|Changed file identity triggers quarantine even with a reused generation. In-place restores still require a new generation. Tests cover quota reduction, expiration, reviewed input changes and holdout reuse|
|A01|commercial/insights/forecast.py and commercial.tests.test_forecast|Owner, admin and manager per source permission. Two cuts MAE 0 versus 400 minor units. Pause forecast|[Calendar replay](adaptive.md#a01-dated-calendars) requires supplied local snapshots. Legacy static exclusions have no revision history|
|A02|service_capacity.py, Weekly.test_queue and admin.spec.ts|One crossing anticipated. [Exact limits](adaptive.md#a02-exact-limits) prevent false crossings from rounding. Owner pauses capacity|Plateau four false warnings/hour. test_independent_queue_replay tests a wider margin against a certified opening balance. It eliminates plateau warnings but misses a short peak. Reject live use|
|A03|coverage.py, test_adaptive_coverage and test_review_geometry|100 normal samples and 20 partial obstructions classified correctly. Admin purge or recalibrate|Twenty simulated rain samples stable. Mask changes invalidate calibration. No automatic PTZ position or field reliability|
|A04|security_chat.py, test_storage and test_late_and_offline|Ten minutes to reserve, two to low FPS on fixture. [Camera interruptions](adaptive.md#a04-camera-interruptions) separate decoder restarts. Stop querying. No machine actions|test_battery_projection estimates 60 minutes to 20 percent. No disk-write latency or battery lifetime claim|
|A05|insights/report.py, Insights.tsx and test_insights.test_access_rates|24 versus 12 crossings/hour, dwell down 15 seconds, no congestion claim. Owner pauses rates. Same revision and whole weeks|Sampled coverage only, no physical traffic attribution|
|A06|campaign_rules.py, campaigns.py, CampaignComparison and Projections.test_campaign|Five tickets, 300010 minor units. Matched difference 40010, margin 15005. Owner pauses outcomes or removes study. See [study limits](adaptive.md#a06-matched-campaign-windows)|Exposure and controls require independent review. No causal claim. Interrupted windows suppress comparison. Shared purchases suppress both sales totals|
|A07|service_capacity.py and Weekly.test_hour|Two stations, 90 minute deficit. [A01 and A07](adaptive.md#a01-and-a07-forecast-selection) agreed on 72 entries with baseline and 30 with median. Withdraw staffing input or pause capacity|test_post_history checks a closure and 15 lost station minutes against later waits. Requires reviewed aggregate inputs|
|A08|api/learning.py and test_review_geometry|50 point hypothetical gain after masking. test_plan checks single-device loss and footprint uncertainty. Withdraw plans. Named administrator only|One calibrated image plane, no installed coverage assertion|
|A09|security_chat.py, test_zone_matrix, test_projection_limits and test_late_and_offline|Admin plus monitor permissions. One missing channel. Remove bindings. [Independent sample, event and recording checks](adaptive.md#a09-independent-zone-evidence) on up to 12 cameras|test_recording_recovery measures finalized recording resumption and overlap. No continuous useful-vision SLA|
|A10|security_chat.py, test_patterns, test_pattern_holdout and test_signal_order|Two confirmations in three reviews. 0.286 per recorded hour. [Observed sensor episodes](adaptive.md#a10-observed-sensor-episodes) matched 2/3 then 2/4. Remove optional device to withdraw|Separate rule revisions and monitor authorization. The observed sample cannot measure unreported opportunities or establish causation|

Schema 014 only records explicit branch pauses. Staff tools remain
read-only and a separate owner command is audited. The standalone
archive from ef87d0c1d passed validation. Earlier desktop runs covered 278
combined NVR and sensor tests including CPU conversion, 172
commercial tests, 69 commercial browser cases and subsequent
nine-case and six-case rebuild checks. Rehearsal restored 1036288
bytes and refused the previous session. The third and fourth six-window CPU
recording replays passed following two failed attempts. The fourth
used the branch at 52c3b61c8 and ended at 3900 frames per source
with zero discrepancies and zero measured gaps. See the
[work log](adaptive.md) for costs, cold startup, failed offsets and
interpretation limits. No production weights or equipment were used.

The [laptop package rehearsal](adaptive.md#laptop-verification-of-the-commercial-package)
passed 174 commercial tests and 69 browser cases. Two [supplemental CPU
replays](adaptive.md#supplemental-cpu-replay) preserved 6000 frames each.
The [laptop recorder replay](adaptive.md#laptop-recorder-replay) resolved
the engine blocker using cached images and OpenVINO CPU. All six windows
passed with zero skips, drops, recording gaps or count discrepancies.
The last sequential checks covered 3000 and 3100 finalized frames.
Four driver tests passed. No services or models were deployed.

The [laptop regression](adaptive.md#laptop-regression-and-browser-checks)
passed 184 core and 271 additional tests, OpenAPI verification and
the real review UI against an isolated API. The 20 inherited spec
diagnostics remain unchanged. No production or field approval.

## 08 Platform integration

Parent e78ce5547eb04a1d4e1ac97a3f32931429220e1c. Local runtime candidate
bb17f378c6726e15d2190ebe26d06defe5e30296 on codex/platform-integration.
See the [ownership map, A01 through A10, installation matrix, budgets,
reproduction commands and recovery evidence](platform-integration.md).
Optional sensors no longer block startup. Commercial imports are acyclic.
Full reviews release the register writer and recheck authority and consent
before release. At 10000 profiles mixed purchase, queue, ranking and
review p95 were 118.00, 84.70, 203.48 and 336.27 ms respectively.

Linux passed 460 cases, the commercial suite passed 175 and the affected
economic subset passed 38 after adding concurrent withdrawal. Both
40-question banks, 69 commercial browser cases, three extra staff cases,
three NVR browser cases and the unsigned restore passed. All six OpenVINO
CPU windows passed with 3100 finalized frames per camera at recovery,
zero discrepancies and zero offset. The 20 settings spec diagnostics
match the parent. Linux project mypy passed with the development stubs.
The lab project, preview and disposable test assets were retired.

For the phase 09 owner, use the final documentation commit on this branch
as the parent, with the runtime revision above for package comparison.
Repeat the catalog and cumulative checks. Generative inference remains
off pending an authorized offline runtime and weights, capability probes
and a new resource trial. Physical and field acceptance remain external.
No production activation, publication or deployment.

## 09 Release validation

Branch codex/release-validation from codex/platform-integration
4db84dceb2baec9ddf8707c5163773cba8669e86. Runtime and unsigned
package reference 75a68931a538c5918f1f6adf471c81f2b421cbf2.
Browser test correction efc3be47c3a7d313f78f2cf886be31496cb16967.
See [independent acceptance and operating guide](release-validation.md)
for measurements, failure history, recovery and acceptance by catalog ID.

Use the private snapshot comparison before restoration. A match cannot
authorize promotion. Keep later receipts and decisions for independent
review. The old reader opened the recovered frozen copy. Offline imports,
deterministic packaging, 183 commercial and 462 Linux tests, both
40-question banks, 69 commercial browser cases and the corrected strict
NVR tests passed. The separate single input and seven dual OpenVINO
windows passed after reducing observer contention. Earlier detection
failures remain relevant. Global spec lint retains the same 20 findings.

Temporary projects, preview, archives and test environments were retired.
Lab only. Field reliability, physical devices, accessibility with actual
users, generative inference, licensing and site acceptance remain open.
Keep optional learning reversible and disabled outside the approved lab.
No signed artifact, stable integration, release or deployment.
