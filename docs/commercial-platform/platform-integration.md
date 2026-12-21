# Local platform integration

Base e78ce5547eb04a1d4e1ac97a3f32931429220e1c. This plan precedes measurements
on the laptop. Use synthetic traffic only. No production activation.

## Ownership and acceptance map

Keep the existing flow. The proposed changes test the import boundaries,
remove redundant work from campaign reads and check optional installation.
No new service, shared store or authority.

|Requirement|Current flow and owner|Check and failure response|Withdrawal|
|---|---|---|---|
|01 orders and receipts|Orders and register -> sales/orders -> orders and sales_entry under staff session and branch grant|test_orders and test_sales cover replay, split and dispute. Freeze on failed independent verification|Disable order rules, retain receipts|
|02 customer awards|Campaigns -> sales/campaigns -> campaigns and campaign_rules -> local loyalty links, ticket ledger and audit|Owner or authorized branch manager. Compare full scores, ties, consent, shortage and contention with test_campaigns and order_load|Pause edition. Preserve claims and grants|
|03 team|Team -> team/incentives -> versioned incentive events|test_incentives checks opportunity, 60/40, late returns and independent approval. Missing evidence stays pending|Disable rehearsal and retain decisions|
|04 inference|Both planners -> local_ai admission and typed plan -> distinct grant checks|test_local_ai checks refusal, saturation and fallback|Leave selector unbound|
|05 security, A03/04/08/09/10|Chat -> admin chat/security -> authorized events, recordings, statistics and optional station snapshots -> verified rows|test_security_chat and review-lab. Missing or stale inputs remain unknown|Remove station bindings and pause reviews|
|06 staff, A01/02/05/06/07|StaffChat -> sales/ask -> staff_chat -> scoped sales reports and Insights buckets -> verified answer|test_staff_chat, test_forecast and admin.spec. Deny revoked scopes and suppress incomplete weeks|Owner pauses projections|
|07 supervised review|Admin correction -> security-alerts/learning -> StateLab reviews and journal -> separate evaluation -> approval -> lab pointer|test_learning and review-lab check rejected models, restart, pause and withdrawal|Roll back the pointer or purge the view|

## Measurement contract

Use Python 3.11, local SQLite, two authenticated sessions, 50 calls per
session and operation, 100/1000/10000 synthetic profiles, 50 queued drafts.
Keep the existing purchase and queue p95 below 250 ms and p99 below
1000 ms. Use the same target for ranking. Full administrative review
returns the complete score and rank maps and writes an audit entry.
Budget 750 ms p95 and 1500 ms p99 for that operation, zero wrong decisions
or failed requests. Keep a peak working set below 512 MiB for the harness.
Measure inclusive warm distribution p50/p95/p99 with setup excluded.
Compare parent and candidate on the same machine at rest and with the
same combined load. Record errors and contention separately. Preserve the
existing six recording gates, 1 ms maximum offset and zero discrepancies.
Use a five-second local opening budget for the compiled register on synthetic
data. A staging result does not establish real operator capacity.

## Installation and authority checks

|Installation|Boundary and test|
|---|---|
|Camera only|A fresh interpreter blocks both optional packages before importing FastAPI. The parent failed importing the console. The candidate omits that router and UI grant and answers absent. Run test_optional_installation offline.|
|Camera and sensors|test_sensor_console checks site-specific roles, signed intake, simulation and incident recovery. Only the installed console supplies station data.|
|Commerce only|Run unittest discovery under commercial/tests with commercial/requirements-test.txt. OrderArchitecture traverses runtime imports including Insights and function-local imports. The parent had a service, portal_access, db cycle. Both entry points now share the refusal type from the package root.|
|Independent assistants|test_security_chat and test_staff_chat use separate identities, stores, tool catalogs and revocation. local_ai is the shared stateless contract. No cross-domain session or data API.|
|Combined|adaptive_replay runs separate synthetic stores, worker and recorder under fixed quotas. The NVR never opens a commercial database.|
|Optional AI disabled|test_local_ai, test_local_selector, the register and security reference banks use deterministic results with unbound selectors. OpenVINO object detection in the recorder trial is a separate workload.|

The isolated Docker regression ran 458 tests including classification, media,
proxy, WebSocket permissions and queues, security, sensor and learning tests.
The commercial discovery run passed 175 tests before the extra withdrawal
case. Both reference banks passed all 40 checks each. Security p50/p95/p99
were 26.23/74.80/132.56 ms and staff 66.73/116.66/172.74 ms. These are
whole deterministic requests with evidence and refusal assertions. No token
stream or generative model accuracy is implied. No new runtime dependency,
schema, topic or permission. Revert the optional import guard only with the
sensor package installed. The refusal remains importable from service.

## Integration checklist for operators

Use the existing [architecture](architecture.md), [contracts](contracts.md),
[role guide](interface-and-access.md), [support](support.md),
[privacy controls](privacy.md) and [operations](operations.md).
The original catalog continues to use the seven entries in the
[handoff index](implementation-sequence.md). This review adds no second
installation process. Exercise the following on disposable databases.

|Journey|Authority and expected observation|Failure or reversal|
|---|---|---|
|A01|Branch sales days and hours to staff forecast. Compare forward cuts with prior week in test_forecast.|Pause in branch settings. Short weeks abstain.|
|A02|Reviewed five-minute counts to queue scenario. The fixture ends at 13 or zero with an extra station.|Discard the scenario. Missing capacity cannot predict a wait.|
|A03|Camera sample and view revision to admin image health. test_quality in test_security_chat checks reference quality.|Remove the calibration when moving the camera.|
|A04|Emitter history to storage pressure. test_storage checks missing history, service changes and trend.|Ignore estimates across restart or loss of coverage.|
|A05|One access revision and branch currency to hourly entries. test_flow checks coverage against receipts.|Late samples remove the comparison. Disable the layer.|
|A06|Owner study and net receipts to campaign outcomes. Compare control and exposed cohorts separately.|Withdraw the study. Awards stay under the approved edition.|
|A07|Queue and staffing to peak stations. test_forecast checks the four-station example.|Pause capacity. Never create a shift or change pay from an estimate.|
|A08|Verified camera geometry to placement in security chat. test_review_geometry checks proposals.|Discard a trial. No automatic zone changes.|
|A09|Zone, video continuity and optional station bindings to coverage. test_zone_matrix and test_recording_recovery verify gaps.|Remove bindings or withdraw the view. Missing signals remain unknown.|
|A10|Closed episodes and periods to recurring alarms. test_patterns and test_pattern_holdout check grouping.|Remove the policy. Source incidents stay intact.|

The owner enables one branch at a time and checks consent and coverage.
The seller saves a mobile draft with two units totaling 600 UYU and
another line of 400. An independent cashier accepts the reference once,
records synthetic cash 300 and card 700 and checks the single receipt
after reload. Use test_orders for two tills, expiry and competing stock.
Use test_incentives for a 2 percent 60/40 split (12 and 8 UYU, then 9
and 6 after a 250 return), disputes, collective work and late corrections.
Use test_campaigns for overlapping awards, ties, claims, withdrawal and
redemption. The manager proposes and a separate approver checks the
current version. Keep pending work frozen after restore until the
independent ledger matches. A direct sale requires none of these extras.

For security, the installer checks authorized sites before binding an
area. The operator acknowledges a simulated contact and closes with an
inspection reason. Monitoring must refuse simulation even by direct POST.
The administrator compares a held-out view, approves only a passing
candidate, pauses, resumes and withdraws it in the lab. See
[adaptive](adaptive.md) for retention, restore, model rollback and the
per-view contract. No candidate changes an alarm or production detector.

Extend providers through the existing role selector and capability and
failure tests. Add a question to one typed catalog, its scoped server
report, both locales and its reference bank. Add device profiles through
the sensor contract, simulator and routing tests. New classifier inputs
need parity, held-out metrics and withdrawal tests before any activation.
Keep deterministic answers available throughout.

## Browser and build evidence

Use npm ci in each web root. Build commercial/web with tsc --noEmit,
check-locales.js, Vite build and Vite build --config portal.config.ts.
Set COMMERCIAL_PYTHON to the isolated interpreter and run Playwright
with two workers, no retries and a 90 second case timeout. The 69
desktop, tablet and mobile cases passed. After adding coverage and
peak staffing assertions the three adaptive staff cases passed again
with one worker. Eighteen clicks to a ready checkout took 141.8 to
495.3 ms at 375, 820 and 1366 px. This measures a loaded local app.
Staff and portal main JS were 492.40 and 352.44 kB (159.04 and
112.63 gzip). Both use the shared visual inputs and independent origins.

In web run i18n:extract:ci, tsc --noEmit and Vite build --base=/.
Extraction found 2674 keys without changes. Use Chromium, a loopback
preview of dist on port 4173, e2e/playwright.config.ts and
FRIGATE_REVIEW_TEST_IMAGE from the lab compose digest. On Windows
the temporary config used node to invoke the same Vite preview binary
on 127.0.0.1 without npx or server reuse. Run review-lab.spec.ts
and sensors.spec.ts on desktop with one worker, E2E_STRICT_ERRORS=1.
The first run passed both mocked console tests but failed the extended
ASGI test because storage received an unconfigured mock history.
Supply an empty history to exercise missing data. All three then passed.
The monitor POST explicitly expects 403. The ASGI bridge limits paths
and uses the synthetic admin and site roles. Navigation shell data
remains fixture-backed. This does not exercise a deployed reverse proxy.
Checked keyboard, translated labels, width and theme changes including
forced colors at 768 px, light at 1440 and dark at 375. No human screen
reader or field usability validation.

Both npm trees passed targeted ESLint and commercial Prettier. The full
Frigate ESLint run reported one formatting warning in the temporary
preview config only. The parent and candidate e2e/scripts/lint-specs.mjs
outputs were identical (20 diagnostics in 50 files, all in unrelated
settings specs, 14 missing mobile tags, five fixed waits and one vacuous
assertion). No rule changes. Commercial strict mypy with silent imports
passed on 86 files on both trees. Windows Frigate mypy with only the
commercial environment produced the same 78 errors in 26 files on both
revisions, including Linux APIs and untyped missing media dependencies.
The commercial interpreter cannot import the Frigate test package.
The reverse import check also runs directly via runpy without that package.
