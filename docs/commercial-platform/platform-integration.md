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

## Register and campaign comparison

Reference Core i7-6500U (two cores, four threads), 12 GB RAM,
Windows, Python 3.11 and disposable SQLite WAL. Copy only
commercial/tests/order_load.py to an archive of the parent. On each
revision run the following in fresh interpreters, once as shown and
once with mixed=True. psutil is optional test-only instrumentation
for peak_wset. Setup is excluded. Each action has 100 successful
requests per size with no busy retry. Paired sessions run each action
separately. Mixed uses two registers alternating purchase and queue
plus two reviewers alternating ranking and full review. This is a
finite concurrent ramp, not four permanently saturated sources.
The first mixed actions can finish before the slowest. Neither run
estimates a sustained arrival rate. Columns give p50/p95/p99 including
the response check. List means the 50-item register queue.

    from commercial.tests.order_load import measure
    measure(True, mixed=False)

The parent missed the queue, purchase, ranking and full review targets.
SQLite trace and EXPLAIN QUERY PLAN on the isolated 10000-profile fixture
showed redundant referral joins and sorting, a split-ticket self join
and full profile lookups before pagination. Five-pass means on the parent
were 105.86 ms for scores, 15.15 for grants, 91.69 for signals and 65.04
for ranking. An intermediate query plan reduced signals to 37.00 and
ranking to 38.26 but scores still took 111.69. A reordered join also
regressed the shortlist. Pin the period before the scoped lookup, keep
the original stable spend and ID ordering and run the full query on
short or filtered pages. Use existing sales_log, sales_by_member,
sales_segment and sales_period. No index or migration bytes added.

An intermediate mixed run still reached 446.34 ms queue p95 and 664.17
ranking p95. A concurrent pause reproduced a busy writer. Read one
snapshot, then reauthorize the same actor, session, CSRF, scope, freeze,
edition and exact ordered segmentation set inside a short writer before
auditing and returning. Reviews are observations at that cut. Stock,
granting, approval and close remain serialized. An intervening pause
or withdrawal refuses release without a successful review event.
The first split still missed mixed ranking (260.67) and review
(1228.28/1996.68 p95/p99). Batch spend rows in groups of at most 512
branch sequence numbers across the SQLite boundary and sum exact
integers in Python. Other metrics retain their required date order.
Tests include an erasure inside the tied first page and both races.
The 38 campaign, sales and order tests passed after these changes.

Final runs had zero errors and no exhausted writers. Validate all
10000 identical scores at 10000 minor units and rank one before timing.
The complete response remained 786762 bytes. A separate paired probe
took 259.74/7.97/9.37 ms for HTTP/decode/re-encode on the parent and
129.87/6.55/9.69 on the candidate. Mixed probes measured
291.92/6.68/10.05 and 154.94/8.06/38.91 respectively. Serialization
varied. Keep the full contract. Peak process working sets in bytes
were 103718912/102813696 on the parent and 104329216/104148992 on
the candidate (paired/mixed). Small sets sometimes cost more and the
working set includes clients. All candidate percentiles met the original
budgets. Keep the number of reviewers bounded. Roll back these three
commercial modules together if needed, without reverting ledger data.

|Load|Profiles|Operation|Parent ms|Candidate ms|
|---|---:|---|---:|---:|
|paired|100|purchase|25.92/34.24/35.85|30.27/38.6/72.94|
|paired|100|list|22.04/30.31/31.11|27.0/31.64/37.37|
|paired|100|ranking|34.78/40.24/49.59|41.45/46.99/56.67|
|paired|100|review|36.02/39.28/347.1|39.48/46.67/79.41|
|paired|1000|purchase|27.72/38.57/50.7|27.76/59.47/99.17|
|paired|1000|list|22.69/31.18/35.15|23.9/31.34/35.36|
|paired|1000|ranking|37.27/44.36/46.42|40.03/72.59/93.32|
|paired|1000|review|56.94/119.13/131.49|48.17/82.12/157.27|
|paired|10000|purchase|46.46/94.23/129.07|28.15/55.7/63.42|
|paired|10000|list|29.46/144.84/211.93|27.6/47.18/55.84|
|paired|10000|ranking|183.02/337.05/352.23|94.77/169.26/227.65|
|paired|10000|review|484.54/779.71/901.76|176.1/316.23/358.64|
|mixed|100|purchase|54.85/81.47/111.84|51.44/87.47/348.64|
|mixed|100|list|49.65/68.76/127.26|47.0/81.32/416.8|
|mixed|100|ranking|72.98/116.57/153.41|76.82/113.05/124.23|
|mixed|100|review|57.83/92.32/127.94|65.93/101.01/385.71|
|mixed|1000|purchase|69.17/113.87/144.03|51.41/82.04/126.02|
|mixed|1000|list|58.13/106.48/133.61|44.77/63.54/67.81|
|mixed|1000|ranking|91.37/141.29/176.83|81.1/122.56/143.46|
|mixed|1000|review|67.88/137.85/157.69|81.78/122.93/161.57|
|mixed|10000|purchase|50.71/325.03/832.87|57.45/118.0/211.4|
|mixed|10000|list|285.73/315.39/440.84|47.58/84.7/170.23|
|mixed|10000|ranking|371.77/485.07/553.76|84.27/203.48/300.49|
|mixed|10000|review|290.58/448.4/557.15|167.87/336.27/489.41|

## Recording and failure rehearsal

Run python -u frigate/test/adaptive_replay.py from the root with the
commercial test environment and the cached, digest-pinned lab images.
Docker Desktop Linux, no builds or pulls, no production sources. Real
OpenVINO CPU inference on the lab recorder, two synthetic streams of the
same content, 10 recorded fps and 5 detection fps. The independent review
worker runs the branch on one CPU and 1 GiB. The recorder uses the pinned
image and existing two CPU and 3 GiB limits. No replacement recorder
image was built. Health took 23.73 seconds. Startup and warm-up precede
sampling. Counts include the finalized startup segments. Each row
contains seven samples over 30 seconds. Memory is maximum sampled
recorder cgroup usage and CPU is average recorder cores. Frame and
byte counts are cumulative per source, not additive.

|Window|MiB|CPU|Frames|Bytes|OpenVINO ms range|Security p50/p95/p99 ms|Staff p50/p95/p99 ms|
|---|---:|---:|---:|---:|---|---|---|
|Assistants off|1371.2|0.796|1000|2930628|21.88 to 28.27|off|off|
|Security|1468.7|0.676|1300|3810749|21.88 to 23.70|15.22/21.79/29.28|off|
|Staff|1471.8|0.752|1800|5280726|23.42 to 56.80|off|31/47/62.04|
|Both|1474.9|0.795|2200|6451112|28.51 to 30.69|17.28/29.91/45.13|31/47/62.95|
|Training|1478.3|0.785|2700|7921089|26.69 to 28.44|17.18/29.67/40.98|31/47/61.25|
|Recovery|1482.0|0.689|3100|9091475|20.75 to 25.82|off|off|

All six probes passed on the first run. Capture, processing and detection
were 5.0 to 5.1 fps with zero reported skips and drops. Independent
ffprobe counts had zero discrepancies and all measured offsets were
zero. The last cut covered 310 seconds per camera. Warm distributions
exclude the first request (security 106.07/49.68/30.76 ms and staff
16/16/47 ms in active window order). Register overview p99 was 32 ms.
Twelve lab fits took at most 13.67 ms each with six correct held-out
samples. During training, role loss and a removed camera invalidated
access. Two occupied slots returned 429 and recovered. An injected
11 second sensor delay returned 503 while coverage reads continued.
The next authorized sensor read returned rows. Commercial probes
exercised invalid plans, failed and successful capability checks,
pressure, cancellation, cross-domain contention and simulated provider
loss and recovery outside the timed reads.

The available laptop had no llama-server or ollama on PATH, Ollama
manifest store or supplied authorized model. Keep both selectors
unbound. No first token or dedicated GPU memory measurement exists.
Follow the [offline enablement checks](local-ai.md) before accepting
any weights. Probe the allowed plan and abstention, require separate
keys, repeat both banks and the recording gates. Neither lab success
nor synthetic timing authorizes field use.

Run sensors.test_bridge in the pinned runtime. A direct run in the
commercial environment lacked ruamel.yaml. In Linux all three passed.
For one reading, mean authorized status plus timeline over 20 calls
was 0.17/0.50/2.62 ms at 1/16/64 devices. Device 65 failed before
database creation. For one device, 1/100/250 samples cost 0.17/1.02/2.75
ms and the last result kept the newest 200. The commercial ramp
returned 0/0/2/6 backpressure responses at 1/2/4/8 concurrent reads.
The sensor overload fixtures retain incidents at preview saturation.
These limits are tested rejection behavior, not a capacity promise.

## Static checks and reproduction

Windows Python 3.11.9, SQLite 3.45.1, Ruff 0.17.8, mypy 2.5.0,
Node 24.24.0, npm 11.6.2. Use the existing commercial test requirements
and docker/main/requirements-dev.txt for Linux typing. No production
package added. Ruff check and format --check passed on 21 Python files.
Full web ESLint passed again after the temporary config was removed.
The browser fixtures use synthetic inputs. Regenerating
with python3 generate_api_auth_spec.py in the isolated pinned image
matched the tracked YAML byte for byte and --check passed (212 paths
and operations counted by the generator, 11 conservative admin flags).
The original WebSocket policy is unchanged.

Run python -m mypy --strict --follow-imports=silent commercial and
python3 -m mypy --config-file frigate/mypy.ini frigate. The pinned
runtime alone (mypy 2.4.1) reported seven identical errors on both
revisions before the final fixes. With types-peewee 4.0.8.20260712
loaded from the test wheel in the disposable container, the parent
had five, all in coverage and classification. Import the resize helper
from its defining module. Use single-channel OpenCV color tuples,
explicit array contrast and uint8 erosion results. The initial tuple
fix exposed one additional in-place addition type mismatch. After
narrowing the result, Linux mypy passed on 516 files. An extra
--config-file= --ignore-missing-imports --follow-imports=skip
--check-untyped-defs pass retained eight existing app.py diagnostics
in both revisions (optional parameters, container inference, URL
imports and key types outside the changed config path). No test,
permission or static rule was disabled.

Run python -u -m unittest discover -s commercial/tests. Repeat the
campaign, order and sales modules after changes. For Linux, mount the
repository read-only, use the pinned recorder image with --network none,
supply its generated frigate/version.py in a disposable source copy
and run python3 -m unittest with the following module list from that
root. Keep commercial/deployment/lab in the copy. An intermediate
37-case subset omitted that directory and failed two driver checks
before starting any recorder. Retest with the full fixture tree.

    frigate.test.test_optional_installation
    frigate.test.test_adaptive_replay
    frigate.test.test_learning
    frigate.test.test_adaptive_coverage
    frigate.test.test_security_alerts
    frigate.test.test_security_chat
    frigate.test.test_sensor_console
    frigate.test.test_classification_input_parity
    frigate.test.test_classification_examples
    frigate.test.test_classification_metrics
    frigate.test.test_classification_enabled
    frigate.test.test_review_classification_state
    frigate.test.test_chat_tool_approval
    frigate.test.test_chat_find_similar_objects
    frigate.test.test_chat_stop_camera_watch
    frigate.test.test_local_detector
    frigate.test.test_local_selector
    sensors.test_bridge
    sensors.test_lab
    sensors.test_quality
    frigate.test.test_media_auth
    frigate.test.test_proxy_auth
    frigate.test.test_recording_coverage
    frigate.test.test_ws_auth
    frigate.test.test_ws_origin
    frigate.test.test_ws_outbound_filter
    frigate.test.test_ws_send_queue
    frigate.test.test_output_ws_auth
    frigate.test.test_stats_emitter_latest
    frigate.test.test_detector_stats

The final Linux run passed all 460 in 81.805 seconds without skips.
The security bank repeated at 12.82/16.23/27.98 ms. The 3792 byte
synthetic CPU marker measured 0.0457/0.1601/0.2182 ms. All 69 commercial
browser cases ran without automatic retries. The extra three commercial
cases and the strict three-case NVR rerun also passed without skips.

## Package and recovery

Runtime candidate bb17f378c6726e15d2190ebe26d06defe5e30296.
Use git archive of that revision for commercial, local_ai.py,
web/src/components/ui, web/themes and web/src/assets/fonts. Stage
the fresh staff and portal dist directories under their original paths.
Run python commercial/deployment/package.py STAGE OUTPUT.zip. Check
with python -m zipfile -t, extract to an empty directory and run
commercial/deployment/rehearse.py by absolute path from the extraction
root with only that root on PYTHONPATH. The unsigned test ZIP had SHA256
466e8ccf37aa104976606ad6bb1d1209c4a16dd8c4df10baa9d2b513c2b937b6.
Both origins and assets passed. Backup took 94 ms and restore took
78 ms for 1036288 bytes. The previous session received 401, the sales
freeze remained and no session or pending incentive was replayed.
The disposable archive is not a release artifact. Preserve the source
revision and rebuild after any dependency change. Review field capacity,
device manuals, model licenses and operator acceptance separately.
