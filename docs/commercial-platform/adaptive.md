# Adaptive analysis work log

This file records successive checkpoints in chronological order.
Use the [stage 07 matrix](implementation-sequence.md#07-adaptive-analysis-and-supervised-models)
for current coverage and the outstanding validation limits. Earlier
measurements and incomplete runs are preserved for comparison.

## Design and acceptance plan

Existing staff question -> sales/ask -> staff_chat._access -> Counter
-> sales_reports and insights.report -> StaffChat. Keep that path and
add bounded calculations over the same indexed branch buckets. Insights
access revisions, intake deduplication, flow transitions, occupancy anchors
and retention remain authoritative. Monitoring does not certify a queue.
Orders and sales can represent the same transaction. Campaign reserves
are not exposure. Team incentives do not establish service capacity.

Existing security question -> admin security_chat -> Event, Recordings,
security_alerts and sensors -> SecurityChat. Preserve the camera filter.
StatsEmitter and watchdog report operational signals. A frame timestamp
does not certify a recording. Zone polygons and masks are view specific.
Planned review -> incident repository settings plus journal -> isolated
training -> shadow score -> explicit approval -> atomic pointer -> rollback.
Keep classifier examples separate from operational confirmations.

|ID|Owner and extension|Reference and test|Withdrawal|
|---|---|---|---|
|A, A01|sales_day by branch and currency|previous week MAE, 4 weeks plus 2 cuts|remove branch setting|
|A02|Insights and measured service|static capacity, queue error|ignore simulation|
|A03|camera sample|unchanged calibrated view, false alarms|discard reference|
|A04|StatsEmitter|current pressure, time error|ignore trend|
|A05|Insights flow|covered hour rate, missing cells|hide layer|
|A06|campaigns and net ledger|control rate, exact reconciliation|drop comparison|
|A07|team and queue|current stations, capacity deficit|ignore scenario|
|A08|zone editor|current coverage, known geometry|discard proposal|
|A09|recordings and sensors|verified capabilities, missed outages|withdraw matrix|
|A10|resolved incidents|prior covered period, duplicate count|remove grouping|
|B|incident repository|video versus corroboration, false positives|revoke|
|C, D|classification and Health|held out confusion versus incumbent|restore pointer|

Before measurement require exact synthetic arithmetic and isolation,
zero extra false positives for promotion and no worse held out error.
Target under 100 ms per small in-memory calculation, 1 MiB per model,
one training operation per installation. No provider downloads, customer
access, automatic changes to alerts, roster or ledger. Pending rows are
design targets until linked to executable evidence.

## A01 daily staff integration

In commercial Settings set forecasts[branch_id] to an object with
minimum (4 to 10), horizon (1 to 6 local days) and excluded (local ISO
dates for holidays, promotions, stockouts or exceptional hours). Remove
the key and reload to pause. Owner, manager and admin can ask Net sales
forecast or Pronóstico de ventas netas. Evidence rechecks access and
reads the current sales_day primary key. No new retention. Inspect
closures before relying on the sample. A closed shift cannot certify
all hours. An absent day with no shifts is unknown. The backtest
uses current corrected totals, without historical correction timestamps.

Run python -m unittest commercial.tests.test_forecast. Two tests passed
including six synthetic shifts, median MAE 0 versus 400 minor units
over two cuts, a losing rising series, zero demand and denial. Strict
commercial mypy initially rejected inferred evidence row types, then
passed after explicit typing. Ruff, commercial build, lint and locale
check passed. No field accuracy claim. Hourly orders and entries pending.

## B, C and D offline state lab

Run python3 -m unittest frigate.test.test_learning in the NVR runtime.
Two tests passed on Python 3.11.2. StateLab is an internal synthetic
fixture runner. It trusts its caller for the administrator identity,
view and sequence boundaries. Do not expose it as an API. Use a disposable
dry-run IncidentRepository and discard that fixture after testing. No
startup hooks, production model replacement or background training.

The lab stores an 8 by 8 grayscale feature array per accepted example,
which can still carry sensitive information. Use generated crops only.
The settings key includes camera and calibrated view, within the
installation database. A review invalidates dependent versions. The
journal records changes. At most 256 sequences, eight candidates and
1 MiB of JSON per view. One process slot and four Health checks.
The holdout scored 6/6 versus 2/6 always unknown. An equal candidate
was rejected. Later synthetic illumination shift allowed replacement.
An audit write error rolled back the transaction. After restart an
incompatible format fell back to the predecessor. Explicit rollback
and revocation left zero jobs. Two examples per label are a smoke test.
No detector conversion, operator UI, sensor adjudication, live deployment,
automatic drift monitor or production restore policy demonstrated.

## A05 sampled access rates

In Insights select one access outside calibration. The new table
normalizes recorded entries per sampled hour by local weekday and hour
and displays mean dwell separately. The existing heat layer counts
entries. Neither measures pixels, queue waits or physical space.
Mixed revisions, fewer than 60 sampled minutes or five entries and
quality flags suppress estimates. Disable by clearing the selection.
No retained layer. Run python -m unittest commercial.tests.test_insights
(19 passes, including a 24 entries/hour cell withdrawn on late data).
Commercial strict typing, build, lint and locale checks passed.

## Security reads and classification regression

A04 and A10 extend admin-only SecurityChat and security_chat._read.
Ask Storage pressure or Presión de almacenamiento and Recurring incidents
or Incidentes recurrentes. The former reads up to 30 StatsEmitter points.
Five clean samples at 10 MiB/min with 200 of 1000 MiB free resulted in
10 minutes to reserve. Rotation reset the estimate. The latter reads
resolved confirmations through incident_time and journal history, keeping
dry runs separate. Two confirmations, one false alarm and an unresolved
case yielded two cases. Counts have no exposure denominator. Discontinue
these reads by reverting the chat changes. The additive index can remain.

Linux test setup used the existing security-local-frigate image without
networking. Copy frigate, sensors and local_ai.py into the temporary
working directory and supply the image's generated frigate/version.py.
The initial mount lacked version.py, then the temporary directory lacked
sensors/example.json. The 54-test run after correcting both had two
failures. The mocked clock also mocked fromtimestamp, and a cold Keras
lazy module bypassed the parity test's model replacement and attempted
a weight download, blocked by network isolation. Delegate timestamp
conversion to datetime and patch the exact imported applications module.
Four focused retries passed together, including test_patterns,
test_storage and test_classification_input_parity. No weights downloaded.
The security bank reported p50/95/99 of 4.17/6.18/152.5 ms in that run.
Web e2e:build and i18n:extract:ci passed. Lint still reports 20 inherited
spec errors across 49 files. No spec changes.

## A02, A06 and A07 staff scenarios

Set queues[branch_id] to a reviewed QueueSample (end as UTC seconds,
stations, waiting, three to twelve consecutive five-minute arrivals,
served and abandoned arrays, optional hourly capacity per station,
target and horizon in minutes, queue limit and complete flag). Omit
the branch to pause. Reject incomplete or stale samples after 300 s.
Ask Simulate another register or Puestos necesarios as a report reader.
The queue is measured separately from entry counts. A 10-person queue
with 7 arrivals, 5 served and 1 abandonment every five minutes yielded
13 versus 0 after 15 minutes with one versus two stations. Capacity
range assumes constant demand and equal stations, without scheduling.
No live ingestion, hysteresis, validated staffing hours or wait feedback.

For owner or manager add the branch to campaign_outcomes and ask
Campaign outcomes or Resultados de la campaña. Select a campaign and
reopen evidence to refresh. Remove the branch to withdraw. Uses the
pinned campaign rules, qualified purchases net of posted refunds,
allocation and redemption counts. Never sum overlapping campaigns.
No exposure, causal lift, actual prize cost or ROI claim. Under five
qualifying accounts the tool abstains. Positive large-cohort replay
remains pending. Test fixture initially created the same branch twice,
then reused it. The focused test passed after adding the opt-in gate.

Run python -m unittest discover -s commercial/tests (168 passes before
the final opt-in gate), commercial.tests.test_forecast and
commercial.tests.test_staff_chat.Projections.test_campaign. Staff bank
p50/95/99 was 14.63/18.68/128.02 ms. The production staff bundle and
ASGI bridge passed the existing staff questions on desktop, tablet and
mobile. Those browser cases do not exercise the new controls.

## A03, A08 and A09

frigate/security_alerts/coverage.py and frigate/test/test_adaptive_coverage.py
exercise explicit grayscale references in memory and polygons in one
calibrated plane. Replacing ImageCheck is a recalibration decision.
Stalled source timestamps, loss, blur, occlusion and shifted synthetic
crops latch the guard. No inference of cause. This guard is not wired
to production capture or a model dispatcher. Drop the instance to release
the reference. The synthetic plan excluded 20 of 100 pixels, increased
single coverage from 50 to 80 and had 20 double-covered pixels. Removing
one footprint reduced double coverage to zero. No physical placement,
automatic registration, verified obstacles or editor integration.

The admin question Zone coverage or Cobertura por zona compares current
FPS with actual recording gaps over the previous hour. A synthetic live
camera had 0% stored video. Useful vision and detection remain unknown.
No inference of sensor redundancy. Withdraw by reverting the read.
Final Linux replay of test_security_chat, test_adaptive_coverage,
test_learning and test_classification_input_parity passed 20 tests.
Security bank p50/95/99 was 4.49/5.93/70.04 ms. Rebuilt NVR bundle,
checked the component with ESLint and reran locale extraction in CI mode.

## B signal comparison

Run python3 -m sensors.quality and python3 -m unittest sensors.test_quality
sensors.test_bridge sensors.test_lab in the NVR image. Windows Python
lacked Pydantic and the commercial environment lacked ruamel.yaml. No
additional dependency installed. All 21 Linux cases passed. The original
one-hour rate includes a five-minute outage. The new covered-hour rate
is 1.09 for video or contact alone versus 2.18 combined. Precision fell
from 0.80 to 0.714 while sensitivity rose from 0.667 to 0.833. Both
arrival orders agreed. Reject promotion under the false-positive gate.
No dispatch or inference policy changed.

## A01 hourly extension

Set forecasts[branch_id].hour from 0 through 23 to switch net sales
to the local hour and offer Entry forecast with midnight Insights or
Sold order forecast with order permissions. One current revision and
12 clean buckets per hour are required for entries. A reconciled shift
must span the entire hour for economic data. Up to 100 shifts and
2,000 postings per sampled date. The sales_till index bounds posting
lookups by shift. A reconciliation mismatch stops the sample. Skip
DST transition dates. The same six synthetic weeks yielded 24 crossings,
one sold order and 100 minor units, with abstention after a gap.
The scope is sold mobile orders only, without unsold demand.

Run python -m unittest commercial.tests.test_forecast (four passes).
The real staff ASGI bridge now configures the disposable Centro branch.
The first E2E check incorrectly expected one occurrence of 13 across
both wait and queue columns. Match by row header and verify 13 and 0
in both scenarios. Six Playwright passes across desktop, tablet and
mobile with keyboard, high contrast and locale switching. Rerun from
commercial/web with npm run build and npm run e2e -- --workers=1
-g "adaptive staff|staff questions:".

## C detector conversion and D follow-up

Run python3 -m unittest frigate.test.test_learning
frigate.test.test_local_detector in the offline NVR image, with
TF_NUM_INTEROP_THREADS, TF_NUM_INTRAOP_THREADS and OPENBLAS_NUM_THREADS
set to one. Four passes. The test creates a temporary manifest of 48
seeded RGB sequences (24 fit, 12 validation and 12 test), fits a linear
color classifier per grid cell using NumPy and converts its single
marker output into SSD-compatible boxes, classes, scores and count.
Frigate TFLiteDetectionModel on CPU returned eight exact boxes and four
empty frames. A 3,792-byte model took 0.017/0.127/0.183 ms p50/95/99
for twelve calls in the repeat. No real detector weights were modified.
The fixture depends on the existing TensorFlow converter and FlatBuffers
schema. The runtime warned about deprecated interpreter and conversion
APIs. Retest those bindings before runtime upgrades. No model is installed.

StateLab.monitor evaluates up to 48 subsequent reviews with per-class
precision and sensitivity. With six or more and every class represented,
an increase in unsafe decisions, fewer correct predictions than the
predecessor or a coverage loss over 25 percentage points quarantines
the lab version. A 33.3 point loss persisted as quarantined after
restart. This is an explicit lab call, with no production scheduler.

A focused silent-import mypy check found eight security_chat typing
errors. Validate finite telemetry and separate the datetime window
from epoch values. Three focused Linux tests passed after correction,
including malformed storage. Focused mypy passed for security_chat,
coverage and learning. No new routes, dependencies or WebSocket topics.

## A weekly reference and remaining integration risks

WeeklyReference in frigate/security_alerts/habits.py accepts reviewed
hourly aggregates with explicit coverage and exclusion flags. Revisions
replace an hour or store a tombstone. Later reads use at most twelve
weeks, matching local weekday and hour, with the median and three scaled
median absolute deviations (one unit floor). Holidays and ambiguous
hours are excluded. In test_learning.test_weekly, eleven out-of-order
weeks with one incomplete and one unreviewed yielded nine samples.
Replaying corrected history matched the incremental state. A spike from
10 to 50 was exceptional for 60 seconds and then anomalous again.
The four test_learning tests passed together. The helper has no product
ingestion or UI. The caller must supply trusted aggregates and identities.
Use only disposable stores until automated erasure and review are in place.

## Cross-cutting review

Initial host snapshot was Ryzen 5 7600X, 15,893,668 KiB RAM with
2,615,712 KiB free, RTX 4060 with 5,277 MiB free, 15.31 GiB free disk.
Neither a free-memory guarantee nor a capacity rating. No generative
inference or NVDEC changes. No images built. Anonymous customer access
and physical controls have no new routes. No production authorization.
Cold conversion and local inference used the existing runtime. The NVR
recording motion_heatmap is a 16 by 16 pixel-motion grid, separate from
the Insights crossing map and sampled rates. Never project it into staff
traffic or infer a person from a sensor.

The package from 3a25640db passed zip validation. The commercial
restoration rehearsal passed on schema 013 including old session denial
and a frozen ledger. The disposable backup was 1,028,096 bytes. These
tests do not establish recovery of an active NVR lab on a new host.
At the initial checkpoint, remaining work included authorized review
and lifecycle UI, protected source adapters and correction provenance,
per-installation quotas, background expiration, measured queue feedback,
full matrix and editor integration, plan calibration, model restore
quarantine, branch change audit, independent workload saturation and
complete security browser checks. Keep all laboratory paths isolated.

## A02 and A07 feedback

Use queues[branch_id].waits for optional measured waits in minutes at
the end of each five-minute bucket. Configure recovery in queue units
(default one below the limit) and cooldown in minutes (default ten).
The current-station row replays one step ahead using prior arrivals and
abandonment and the reviewed station capacity. The first two buckets
warm up the estimator. Reconstruct queue lengths from the last count
and the reviewed flows. Never substitute room occupancy for waiting.
Only complete, fixed-capacity windows are supported. Start a new sample
on a station change. Precision and sensitivity refer to threshold
crossings. A five-minute lead refers to the next sample, not to the
actual instant of crossing. The wait comparison uses the previous queue
as reference. Rates and errors round to whole units for the staff API.

In commercial.tests.test_forecast.Weekly.test_queue the single rising
crossing was anticipated, wait MAE 0 versus 1 minute. In a plateau
the rule gave 4 false warnings per hour despite cooldown. Reject
automated warning use. The first simultaneous load attempt exposed
a conflict on fractional measures. The integer projection passed all
four forecast tests and strict typing. Remove the queue key to withdraw
all projections. No extra table, counter write or individual schedule.

## A05 comparison extension

Insights reuses the ordered history query. It adds at most 168 prior
weekday/hour cells per selected access. The rate and dwell table shows
the comparison only for whole weeks with identical slot signatures,
a single access revision and no quality exclusions. Five entries per
cell are required and dwell requires five duration samples. Changing
the access filter withdraws the comparison. In test_access_rates the
same 12 clean slots one week apart showed 12 to 24 crossings per hour
and 45 to 30 seconds inside. A late slot hid the estimate. That result
does not measure checkout waiting or establish why flow changed.

## A06 opt-ins and redemption

In Projections.test_campaign, five synthetic members made five purchases
totaling 300010 minor units. An identical receipt initially tripped
the existing duplicate protection. Use distinct amounts and keep the
guard enabled. A pending erasure brought the cohort to four and the
staff evidence refresh withheld the report. Recheck opt-ins and awards
against active membership and segmentation. No awards means an unknown
redemption percentage. A redeemed slot uses its pinned planned cost.
An opt-in is not exposure. Budget is not realized cost. There is no
joined impression log or randomized comparison in this installation.
Never sum qualifying totals across overlapping promotions. Disable
campaign_outcomes for the branch to remove the projection.

## A07 verified staffing window

Optionally add staffing to the current branch queue sample. Supply
hour as epoch seconds matching the local entry forecast, complete
as true, available_minutes as total staffed station minutes in that
hour, opening_backlog as a scenario input and queue_share_pct from
a reviewed count. These are assumptions, never inferred attendance.
The staff capacity reader requires entryForecast access and the current
service sample. It uses the last comparable count when the median
loses, and expands the observed range by the selected MAE around its
center. Convert crossings to arrivals, allow capacity for initial
backlog within the goal, round stations up and compare station minutes.
No additional write. In test_forecast.test_hour, 24 crossings at
50 percent with one already waiting, target five minutes, capacity
12 per hour and 30 minutes available yielded two posts and a 90 minute
shortfall. The estimate disappeared after a data gap. All four tests
passed. Remove staffing to withdraw the future scenario.

## A through D and A03 through A10 security integration

This section supersedes the standalone lab restrictions above for the
new guarded dry-run route only. The ordinary assistant remains read-only.
A named administrator opens Chat, Local security, Review and model lab.
The session digest is checked against current grants on every operation
and before saving. An extra administrator POST owns mutations outside
the question interpreter. No new provider, WebSocket, database, worker
or external service. One operation slot per process, no pending queue.

### Installer

Use an isolated dry-run installation. Set FRIGATE_REVIEW_POLICY to a
protected absolute local JSON file (8192 bytes maximum). Example for
a disposable camera with existing named editor zones follows.

```json
{
  "generation": "lab1",
  "views": {"front": "gate1"},
  "days": 60,
  "kib": 512,
  "synthetic": true,
  "samples": {"front": "area"},
  "plans": {
    "front": {
      "area": "area",
      "private": ["hidden"],
      "current": ["left"],
      "proposed": "right",
      "verified": true,
      "redundancy": 1,
      "cost_minor": 100
    }
  }
}
```

Omit samples and plans for generated examples alone. Never enable samples
without authorization for the full named zone and privacy exclusions.
Use verified polygons on one camera plane with range, mounting and
obstructions already applied. Withdraw unverified footprints. No PTZ
readback or control. Position and light are installer attestations.
The current frame processor provides the existing decoded image.
Mask edges and private polygons are excluded. A 128 by 128 reference
stays in process memory, valid for one hour with five-second spacing.
Inspect within two minutes of a gated job. Stale samples block training.
After a change of light, position or scene verify and recalibrate.
Change the view identifier on a layout change. A displaced or obscured
image freezes training even if a later sample appears stable.

A reviewed weekly series can be supplied under hours.front with zone,
source (activity, opening, alarm, traffic or telemetry), revision,
stamp (start of the last completed local hour in epoch seconds),
minimum, verified and values, newest first, up to 13 weeks at the
same local hour. Use null for gaps, unreviewed or exceptional slots.
Only comparable observations within days are used. Holidays and DST
ambiguities are excluded. A temporary exception needs an audit reason
and expires after one hour. The installer owns updates and removal
of the source file. Automatic extraction of reviewed aggregates is
still absent.

### Operator and owner

Load the selected camera. Choose a dry-run incident or a missing
window. Record the decision, label and a short nonpersonal reason.
Metadata stays separate from synthetic features. Correct or revoke
a sequence to invalidate dependent artifacts. Inspect the last changes
in the view and use the existing security audit for the detailed log.
Do not put private information in reasons. The append-only audit
survives purge. The health supervisor from stage 04 must attest all
six signals through the protected FRIGATE_SECURITY_CHAT_LOCKS lease.
Never fabricate a lease on an operational system.

For the disposable exercise, load 18 synthetic examples, train and
compare, approve and then activate in the lab. A second load adds
12 independent later sequences with shifted illumination. Evaluate
and inspect the confusion scores before replacement. Restore the
previous version explicitly or retire the active lab model. Pause
blocks training. The lab cannot change alarm rules or dispatch.
The browser can cancel a request. Refresh before retrying a mutation
because a committed transaction survives client disconnect.

### Recovery and removal

Use SQLite online backup under the incident repository lock. Keep
the protected policy separate. Before opening a restored copy, assign
a new generation and verify administrators, permissions, views, health
and provenance. The first maintenance transaction demotes approvals,
clears pointers and pauses. A copied generation cannot detect cloning.
Use a fresh isolated repository for any rehearsal. With the policy
installed, housekeeping checks every five minutes and on mutations.
Up to 16 views, 256 reviews and eight versions per view, 64 through
1024 KiB of serialized state per view, 1 through 90 days. These bounds
exclude the existing audit, WAL and backups. Purge each view first,
remove its source data, unset the variable and restart. A missing or
invalid policy denies access and cannot safely infer deletion intent.

### Verification

The isolated Linux run passed 61 cases in security_chat, sensor_console,
security_alerts, learning and adaptive_coverage. The 40-question bank
measured 4.97/9.34/89.66 ms p50/95/99. After adding weekly exceptions
and backup quarantine, nine targeted cases passed in test_learning,
test_adaptive_coverage and SecurityChat.test_review_operations and
test_review_geometry. SQLite backup retained the original active scope,
paused the copy and blocked over-quota approval. Generation replay was
idempotent. The masked plan gained 50 percentage points. The weekly
fixture reported a spike, exception and return of the spike after expiry.
The API generator and its check passed with an administrator-only POST.
No private footage, physical camera or live alarm was used.

Security health adds reconnections, skipped and dropped frames plus
a five-sample median slope to 80 percent of configured FPS. The test
ramp yielded two minutes. Recurring incidents checks current corrections
and reports counts per recorded hour only for seven fully recorded
matching hours, at most four groups. The fixture yielded 0.286 for
the current week and unknown for the incomplete comparison. A recording
denominator does not certify sensor exposure or useful detection.

## Commercial owner controls and scale

Schema 014 adds analysis_policy, an empty keyed table with four
possible rows per organization and branch. The compound primary key
serves both the branch menu and per-module decisions. Migration cannot
install sources or initiate work. Installed modules retain their
deployment settings. The Sales owner opens Staff assistant and Branch
analysis settings to pause or resume forecasts, capacity, campaign
outcomes or sampled access rates independently. Versioned POST
sales/analysis uses the administrative transaction, current owner and
CSRF, retry receipt and immutable audit. The staff question catalog
cannot call this command. Forecast pause also withdraws forecast-based
staffing. A rate pause suppresses cell aggregation on reports and
exports. Ordinary crossing totals and register functions remain available.
The operator still configures thresholds and approved inputs offline.

Run python -m unittest commercial.tests.test_forecast. Six tests passed,
including retry without a second audit event, stale version refusal,
cashier denial, a new owner session and evidence denial after pause.
Eight serial reads rotating through one, two and four users averaged
16.47, 18.01 and 19.42 ms. Bursts of one, two, four and eight returned
zero, zero, two and six busy responses. Recovery passed. The two
existing staff reader slots are process-wide. These observations do
not establish fairness across branches or a production capacity.
The staff browser tests passed all six combinations, including owner
pause and resume, with the actual staff API. Commercial lint, both
bundles, locale checks and strict mypy (86 files) passed.

## Concurrent recording replay

With the cached Linux images and offline commercial environment, run
python frigate/test/adaptive_replay.py from the root. Invoking the
module with -m instead imports the NVR on the host and fails on the
standalone environment. Requires Docker Compose with port reset support
and the cached images pinned in commercial/deployment/lab/compose.yaml.
GPU sampling is optional on hosts without nvidia-smi.
The runner selects a unique temporary project, internal synthetic NVR,
unpublished broker and disconnected CPU worker. Do not supply real data.
Two identical synthetic 640 by 480 sources at 10 FPS recording, 5 FPS
OpenVINO CPU detection, 2 CPU and 3 GiB NVR limits. Worker limit one
CPU and 1 GiB. The pinned reference recorder runs beside the branch
ASGI readers with temporary databases, not a rebuilt recorder image.

The first cold start took 160 seconds. The staff workload in the
combined window failed on a fractional projection. Corrected the
staff output contract. On repeat, cold start took 61 seconds. The
security window showed 0.1 skipped FPS on both sources. Later cumulative
segment checks showed offsets from -1.575 to +1.574 seconds, despite
zero frame-count discrepancies. Worker shutdown exceeded 70 seconds.
The temporary project was removed. These are failed runs. Attribution
to a single cause is unproven. The new runner names the disposable
worker and limits cleanup to the current project. Sessions renew
between windows. A further replay kept identical camera quotas.

The next run took 88 seconds to health. Each probe sampled 30 seconds
and verified finalized segments with ffprobe. Reads ran 42 seconds
per applicable window. Timings below are warm p50/p95/p99 in ms.

|Window|Security|Staff|Register read|Mean NVR CPU cores|Finalized frames A/B|
|---|---|---|---|---|---|
|Off|None|None|None|0.327|2700/2800|
|Security|6.30/8.43/10.26|None|None|0.324|3100/3100|
|Staff|None|14.49/22.71/26.67|10.73/16.48/19.63|0.355|3500/3500|
|Both|6.15/8.06/9.55|13.52/18.75/21.60|10.05/14.90/16.62|0.311|4000/4000|
|Training|6.25/7.89/8.92|13.95/19.89/23.31|10.05/14.14/16.23|0.306|4400/4400|
|Recovery|None|None|None|0.298|4800/4800|

All six probes returned zero. No sampled skips, drops, offsets or
frame discrepancies. The sources finalize independently. Each ended
with 48 segments, 480 seconds and 14081936 bytes in temporary storage.
NVR cgroup samples ranged from 891641856 to 971710464 bytes. GPU
free memory at window boundaries ranged from 5480 to 5609 MiB.
First security request 442.19 ms, staff 13.45 ms. Seven synthetic
training calls at most 74.98 ms each, excluding preparation. There
was no language provider or first token. No continuous queue depth
trace, physical write latency or field capacity claim. The commercial
schema 014 controls and sensor extension were verified separately
after this replay. A successful repeat cannot erase the earlier failure.

## Review checkpoint after the six-window replay

Linux Python 3.11 ran 65 focused security and learning tests and
206 regression tests including media authorization, classification
and detection. These suites overlap. The first regression setup lacked
the migration directory. Mounting the migrations in the disposable
working directory fixed four missing-table errors. The second isolated
Chromium run passed the ASGI review lifecycle including reload,
keyboard, contrast, English, Spanish and three widths in 1.4 minutes.

The 40 security questions took 4.23/6.51/9.69 ms at p50/p95/p99.
Queries for 1/12/24 cameras took 8.95/6.30/6.43 ms with a 12-camera
cap. At 10/1000/5001 overlapping recording segments, coverage took
4.93/7.24/11.75 ms and returned unknown above the 5000-row budget.
The weekly fixture detected all four spikes within the observed
hour in 37 eligible slots across 52 weeks. The static threshold
produced 23 false alerts versus zero. The image fixture averaged
0.369 ms per sample, with zero false warnings on 100 normal frames
and 20 of 20 partial masks detected at the next five-second sample.
These measurements describe fixtures on this host.

Changing the protected review policy invalidates existing review
sessions. Sensor counts require a verified match on site, zone,
partition, sensor zone and video channel plus monitor authority.
Missing or stale sensor data cannot establish protection. Reviewed
incident counts use recorded hours and omit comparisons on gaps.
A doubtful correction withdraws the recurrence. No operational
threshold, notification, detector or device state changed.

### A09 recording continuity

The query now merges overlapping files per camera before counting
simultaneous views in a verified site, partition and sensor zone.
Only matched views returned by the bounded report contribute. The
fixture in test_recording_recovery measures a 30-second camera gap,
40 seconds of simultaneous absence, 25 seconds of redundancy and
resumption at second 150. A different site cannot fill the gap.
Trailing absence may include segments awaiting finalization.
Reversed timestamps or truncation invalidate the aggregate. All 66
focused tests, mypy on the changed API, Ruff, ESLint on the changed
component and extraction of 2669 translation keys passed.

### B score replay

Read the review laboratory again after a correction to replay an 80%
peak score threshold on explicitly reviewed, resolved dry-run intrusions.
The query uses at most 256 reviews. It matches camera and zone, excludes
duplicate event IDs and separates labels and model hashes. The report
shows up to eight groups with five or more scores and both decisions.
It cannot recover events that never triggered an incident. It measures
selection on reviewed alerts, with no estimate of field sensitivity.
The fixture retained three of five, rejecting one false positive and
losing one correct alert. Keep the existing settings. A doubtful
correction removed the result. No command applies this gate.
The 67-test Linux suite, focused type and style checks, extraction
and production E2E build passed with the existing large chunk warning.

### D smaller quotas after restore

Maintenance now quarantines oversized views on the next review read
or cleanup pass. It preserves unexpired examples, resets active and
previous pointers, and sends approved models back to shadow. A larger
quota or expiry permits explicit resumption. Purge remains available.
The byte limit covers the serialized view, excluding the shared audit
log and SQLite overhead. The shrink test retained 248 reviews, denied
resumption, removed dependent versions exactly at the retention
boundary and allowed a purge. Linux reran 68 tests successfully.
The latest bounded segment measurements were 4.12/6.22/14.48 ms
at 10/1000/5001 segments. Security questions took 4.44/6.57/9.75 ms
at p50/p95/p99. The updated web production build passed.

### A02 and A07 planned and observed staffing

QueueSample accepts paired planned_posts and open_posts arrays for
the same consecutive five-minute intervals as arrivals. Zero means
a closed station group. Positive service during closure is invalid.
Use complete=false for occlusion, gaps or unreviewed counts. Never
derive attendance from a camera. The first two slots initialize
demand. Subsequent predictions use prior demand and the plan.
Actual open stations and waits score the result after each interval.
The historical test observed 15 missing station minutes and two
target misses in three scored intervals. Only one coincided with
fewer stations than projected. Holding the observations fixed and
changing the actual staffing did not alter the predicted wait error.
Remove both arrays to return to constant staffing. The owner can
pause capacity analysis. Ruff, strict mypy, locale checks, lint
and staff and portal builds passed. The NVR review browser retest
also passed in 23.1 seconds.

### A06 overlapping windows

The optional outcome read now compares qualifying ledger sequence
numbers and timestamps against other approved intervals on this
branch. Any potential overlap suppresses net and ticket totals in
both views. Over 64 candidate intervals also causes abstention.
This conservative rule can withhold unrelated audiences sharing
a window. It does not change award scoring, close or payment.
Test_campaign verifies clean totals after a later launch, suppression
in both directions on overlap and removal on a privacy request.
The commercial suite passed 172 tests during the staffing change.
After the campaign change 26 campaign, chat and forecast tests
passed, along with strict mypy, Ruff, localization and lint.

### A10 rule-specific weekly holdout

New incidents created by the rule engine carry the rule fingerprint,
required dwell and activity-to-audio window. The cooldown and dispatch
path are unchanged. A rolling seven-day retrospective check compares
two confirmations in the prior week against two in the next. Both
windows require complete recorded local hours. Missing fingerprints,
late prior resolutions, review exclusions and holidays suppress this
check. The test counted one false recurrence with only one repeat
and then a recurrence with a first repeat 28 hours after cutoff when
a second, earlier event arrived. Duplicates and changed rules did
not inflate the count. This is a retrospective, corrected screen.
It cannot establish live warning performance or identify a physical
camera replacement. All 69 focused Linux tests passed. Type checks
on the three changed runtime modules, Ruff and extraction passed.

### A reviewed alarm hours

In a protected hours entry, set source to alarm and supply the
16-character rule_revision from a rule-specific recurrence report.
Omit values. Set reviewed_weeks to up to 13 Boolean certifications,
newest first. True certifies that the rule and camera were monitored
for that hour, including zeros. False excludes the week. The stamp
is the start of the latest completed hour. Use a retention period
long enough for the minimum number of weeks.

Each read matches camera, zone and revision, verifies complete main
recording and counts individually reviewed dry-run intrusions. Open,
doubtful, unreviewed or mixed-revision incidents invalidate a slot.
The 256-case and 5000-segment bounds apply per hour. Removing the
entry withdraws the comparison. No frame or raw event is duplicated.
The geometry and reviewed hours tests check baseline, correction,
expiration, exceptions and abstention. The latest Linux run passed
70 focused tests. The web build, focused type checks, lint and
translation extraction passed. The commercial browser run passed
69 desktop, tablet and mobile tests in 4.9 minutes with synthetic ASGI
fixtures. The subsequent campaign translation build is separate.

### A04 bounded telemetry

The detector emitter uses decimal strings for process memory.
The projection parses those strings and requires five readings
on a stable PID. It reports a 90 percent crossing only within
60 minutes. Lower uptime resets disk, memory and FPS trends.
Storage now reports next-sample free-space mean absolute error.
The fixture measured zero MiB error on a linear decline and
5.5 minutes to the detector threshold. This is a process share.
Inspect memory limits and competing processes before acting.

The sensor read reuses the authorized 200-item timeline, taking
at most 12 live battery readings per channel. It needs five
samples spanning an hour with gaps up to an hour, stable version
and area, synchronized time and no increase. The fixture projected
60 minutes to 20 percent. Projection stops at 24 hours. Check
the latest synchronized status and sensor supervision. No
remaining lifetime, physical write latency or failure is inferred.
The read never changes a device. The 71-test Linux run passed,
including late data, replacement, missing observations and restarts.
Security latency p50/p95/p99 was 4.17/5.94/10.45 ms over 40 questions.

The updated commercial build passed nine Playwright cases across
three sizes for campaigns and staff questions. The NVR lifecycle
retest passed in 25.5 seconds. The local archive produced with
python -m commercial.deployment.package from 6c218565a passed
python -m zipfile -t. SHA-256 was
3afdd36812caa636f8f3e86f18aecdd4abbddd352348254762794a1972ed620c.
The archive is a disposable verification artifact.

### A03 calibration invalidation

The training health check, image report and review form now validate
the current mask and all included and excluded contours against the
in-memory reference. An observed change invalidates that reference
even after restoring the previous mask. Recalibrate explicitly.
No new frame storage is required. The test suite includes 20 light
rain samples with zero false alerts, maintenance, an infrared switch
and a changed position. The latter three require verification.
The final focused Linux run with test_local_detector passed 73 tests
and measured 3792 bytes and 0.031/0.137/0.204 ms for CPU marker
inference. The generated API authorization specification passed
the read-only check. No public route changed in this follow-up.

### A05 access comparisons

The existing table displays absolute changes for matched sampled
hours. A joint increase in entries per sampled hour and dwell suggests
timing a queue before and after a layout trial. A joint decline
suggests checking opening hours and signage. Neither is evidence
of a cause. Mixed directions and sparse dwell suppress suggestions.
The fixture measured an increase of 12 entries per hour with a
15-second decline in dwell and no suggestion. It also exercises
both directions and missing samples. Duration in a zone is distinct
from measured waiting time. Test_access_rates, strict mypy, locale
checks, lint, builds and six Insights browser tests passed.

### A08 placement sensitivity

A projection now includes the worst covered pixel count after losing
one footprint and a separate sensitivity check that shrinks every
footprint by one pixel. These scenarios use the existing calibrated
plane, private exclusions and required source depth. They give no
statistical confidence or real installation guarantee. The synthetic
plan covers 80 eligible pixels, falling to 50 on a single loss and
56 on inset. Requiring two sources gives 20 and then zero in either
stress case. Degenerate polygons are invalid. Limit the plan to
32 Mi pixel-footprint combinations. The Linux suite passed 72 tests
after this change, plus focused mypy, Ruff, lint, extraction and
the E2E production build.

### A01 posting reconciliation

Daily and hourly forecasts now compare gross sales and refunds
separately against at most 2000 shift postings per day. Both require
the local shift timezone and posting timestamps within the shift.
The historical cut uses signed postings, excluding the later mutable
refund balance of an original ticket. Changing gross and refunds by
one each leaves the net unchanged but invalidates the test sample.
Check exceptional calendar dates manually. Historical snapshots of
the configured exclusions and schedule are unavailable. The last
commercial discovery run passed all 172 tests in 112.639 seconds.
The staff bank p50/p95/p99 was 16.84/22.57/23.50 ms.

Combined Linux regression on Python 3.11 passed 278 tests in
49.696 seconds, including the detector, classification, media,
proxy, WebSocket, stop-camera-watch, chat approval, similar objects,
sensors, security, learning and geometry suites. The security bank
took 5.75/7.95/13.25 ms at p50/p95/p99. Ruff checked and verified
formatting on all 36 changed Python sources. Strict commercial
mypy passed on 86 files. The 20 NVR spec lint errors match the
parent line for line after removing the fixture directory prefix
and summary. They are in unchanged settings specs.

### C review before approval and final local package check

Each reference and candidate has a keyboard-accessible table
with true states in rows, predictions in columns and explicit
unknown values for undefined ratios. It also displays the training
and validation boundaries. The isolated Chromium and ASGI retest
opened the table in English and Spanish on all three viewport sizes
and passed in 38.8 seconds. ESLint on the component and spec,
translation extraction and the production E2E build passed.

The commercial application archive at ef87d0c1d passed
python -m zipfile -t with SHA-256
9f0d9d6137b168aaa926f890222f0b62766ae71b2d9dd37e4690692c9d49f4b7.
The schema 014 rehearsal used 1036288 bytes. Backup took 0.0339
seconds and restore took 0.0324 seconds. No runtime dependency
or lockfile change. The six-window recording measurements predate
the later refinements. No repeat on a field installation or real
language model is implied.

## Six-window repeat on 52c3b61c8

Ran python -u frigate/test/adaptive_replay.py with the same offline
profile after the review, telemetry and forecast changes. Cold health
took 52.254 seconds, before worker readiness and a 55-second warmup.
All six probes returned zero. Values below are p50/p95/p99 in ms,
NVR CPU cores and cumulative finalized frames for each camera.

|Window|Security|Staff|Overview|CPU|Frames per camera|
|---|---|---|---|---|---|
|Off|None|None|None|0.304|1800|
|Security|6.20/7.82/8.87|None|None|0.304|2100|
|Staff|None|13.50/17.45/21.68|9.95/13.66/15.72|0.300|2600|
|Both|6.21/8.11/10.11|13.85/18.12/21.35|10.10/13.95/17.14|0.306|3000|
|Training|6.19/7.69/8.26|13.90/17.65/20.45|10.13/13.72/15.98|0.297|3400|
|Recovery|None|None|None|0.336|3900|

All 42 samples reported zero skips and drops. Each camera ended at
39 finalized segments, 390 seconds and 11441573 bytes. All measured
gaps and frame discrepancies were zero. NVR memory ranged from
929210368 to 1010073600 bytes. Available GPU memory at the boundaries
was 5835 to 5876 MiB. First security request 341.90 ms, first staff
request 12.85 ms. The slowest of six training calls took 139.48 ms
including repository work, above the earlier 74.98 ms maximum.
No isolated compute breakdown was collected. A 100 ms end-to-end
training guarantee would be unsupported. No language provider ran.
The harness exited successfully and its project containers, networks
and volumes were absent after teardown. This repeat supersedes the
earlier timing caveat for the current branch. It uses the pinned
reference recorder and two synthetic sources only.

## Follow-up after 995447032

A02 now accepts opening_waiting independently of the current balance.
The input must reconcile with arrivals, completed service and departures.
Only an independently supplied opening count enables the additional
margin comparison. The existing reference still issues four false
warnings per hour in the plateau fixture. A candidate using the
configured recovery width above the limit reduced those to zero
but missed one of one short peaks. It caught the larger crossing.
Keep the reference and never dispatch either replay as a live alarm.
Remove opening_waiting to withdraw the comparison.

The model registry now advances its last evaluated timestamp on
rejection as well as acceptance. A changed split cannot reuse the
failed holdout even if a correction revokes the model. The next
evaluation needs new test sequences. Ran eight forecast tests,
72 Linux security and learning tests, strict commercial mypy,
Ruff, locale validation and both commercial builds successfully.

## B, C and D authorized sample adapter

A named administrator in a dry-run installation can use an existing
calibrated zone only when capture and samples both map that camera
to the exact zone. Set synthetic to false and use a separate empty
review view. Without capture, inspection cannot enroll a sample.
The current omission option permits a new manually labeled example
without a detector event. The separate sample command uses the
actual frame timestamp, the chosen label, decision, a required
reason and confirmation. It never fetches a historical frame.
Masks are applied before the existing classification resize helper.
The view retains 64 brightness values per accepted example, with a
two-minute separation and one position, geometry and light per fit.
Treat these features as sensitive. Only use independently authorized
scenes. The laboratory never applies a prediction to an incident.

Inspect the same calibrated view to see a local model prediction.
Pause or withdraw capture to stop. Removing the capture authorization
and refreshing the view expires its samples and dependent versions.
Purge before removing the policy file. Generation changes also revoke
sample permits. An interrupted or stale health lease prevents sampling.
The protected policy is local to the installation.

The synthetic frame-interface fixture covers denied access before
frame retrieval, stale health, missing confirmation, closely spaced
examples, 18 manually labeled samples, 6/6 test predictions, approval,
activation, prediction and removal on permit withdrawal. Linux
ran 73 tests successfully. Generated the API authorization spec and
verified it with --check. Focused mypy, Ruff, ESLint, localization,
production bundle and the browser review lifecycle passed. No real
camera, private image or production installation was used.

## A06 matched campaign windows

The laptop resumed from bb37ed9c4453cdf34f7ce110497a2c2b68e6fac5,
including the comparison settings from 088975417. The study follows
the existing staff outcomes permission, campaign scope and ledger
read. There is no new customer or security tool. The owner can pause
outcomes for the branch. To withdraw only the comparison, remove the
campaign ID from Settings.campaign_comparisons and reload settings.

Use CampaignComparison in commercial/models.py with the closed
version, organization, branch, currency, effective start, exclusive
end and review cutoff in Unix seconds. Use the same retained purchase
definition on both sides. Every ticket has at least one minor unit
remaining after refunds. Review exposure separately from enrollment.
Only mark matched after checking independent selection, concurrent
coverage, equal durations, weekday mix, fixed populations and four
to twelve paired prior periods. The application cannot verify those
external observations. The result displays the study cutoff separately
from the live query time. Recheck the source after any correction.

The synthetic cohort and control each have ten eligible members.
The observed net of 300010 less 250000 and the median prior gap
of 10000 gives 40010 minor units. The historical sensitivity range
is 30010 to 50010. At 5000 basis points and 5000 total costs the
estimated margin is 15005 and rounded return is 300 percent.
Missing costs suppress margin and return. Zero cost suppresses return.
These are conditional estimates, with no causal or field validation.

Projections.test_campaign reproduced an incorrect 40010 difference
after a pause and resume with no intervening sales. Read at most two
rows using campaign_period and require one finalized interval.
The study has no per-interval controls. A split now keeps 300010
observed but withholds the comparison on a fresh evidence read.
Removing the synthetic split restores the original estimate. A late
refund instead shows 300000 provisional and withholds the comparison.
The validator also previously accepted four minor units across five
retained tickets or control buyers. Both cases must fail validation.

Windows Python 3.11.9, isolated commercial/requirements-test.txt.
The initial interval fix passed python -m unittest discover -s
commercial/tests (173 tests). After adding the input checks, python
-m unittest commercial.tests.test_staff_chat commercial.tests.test_forecast
passed 22 tests including the 40-question staff bank. Strict mypy
with --follow-imports=silent passed on 86 files. Ruff, TypeScript,
ESLint, Prettier, check-locales.js and both commercial builds passed.
Playwright with the production admin bundle and temporary ASGI
bridge passed six cases matching "campaigns: owner|adaptive staff questions"
in 55.5 seconds across desktop, tablet and mobile. Browser coverage
includes small-group suppression. The positive matched comparison
was exercised through the API only. No language model ran.

## A01 and A07 forecast selection

Previously the staffing calculation chose the reference by checking
for a warning key. The forecast response exposed both estimates but
omitted the selected value. The rolling evaluator now selects once
using total absolute errors before rounding. It returns recommended
and selectedMae in minor units, or with a count_ prefix for entries
and sold orders. The authorized station simulation displays the same
entry count and uncertainty and retains the baseline warning on ties
and losses. Pause forecasts to withdraw this input from staffing.
Queue scenarios continue to use the independent service sample.

Weekly.test_hour uses twelve buckets per hour. Increasing hourly
counts from 12 to 72 in steps of 12 retained 72 with MAE 12.
For 24, 24, 24, 120, 24, 36 the median won with MAE 6. The first
test expectation used 24 from an earlier cut. The last four counts
give 30 for the next hour. Both staff tools returned 30. Missing
coverage still removes the staffing range. No shifts were changed.

The staff and forecast suites passed 22 tests, followed by eight
forecast tests after extending the two hourly scenarios. The same
six production browser regressions passed in 50.3 seconds. Populated
forecast comparisons used ASGI tests. Ruff, strict commercial mypy,
TypeScript, ESLint, Prettier, locale parity and the admin build passed.

## C and D offline input parity

On the Windows laptop (i7-6500U, Intel HD 520), importing StateLab
to review a synthetic crop pulled in the training process, messaging,
configuration and Unix services. The initial isolated run stopped at
zmq. With the messaging dependencies installed, full classification
and security chat imports stopped at the Unix resource module.
Keep a single implementation of the 224 by 224 OpenCV resize in
frigate/util/classification_input.py. The previous classification
module still exposes the helper and size. The offline lab now imports
only the image helper. There is no model schema, input size, runtime
dependency or permission change. Reverting the extraction restores
the full import chain without migrating any examples.

On Windows, run python -m unittest discover -s frigate/test -p
test_learning.py and repeat for test_adaptive_coverage.py and
test_security_alerts.py. Use discovery to avoid the NVR configuration
import in frigate.test. The suites passed 8, 4 and 33 tests. Sensor
discovery with -s sensors -t . passed 21. TestClassificationInput
checked each resized pixel and all 64 derived features on three
synthetic shapes. The cycle test recovered the previous model after
interrupted activation and rejected a losing candidate. Weekly spikes
had four detections and zero false alarms versus 23 for the static
rule in 37 covered slots. The synthetic coverage test reported
0.867 ms per sample in the last run. Ruff passed on four files and
mypy with skipped imports passed on the helper and lab only.

### Debian laptop replay

Used disposable WSL Debian 13, Python 3.11.18, NumPy 1.26.4,
OpenCV headless 4.11, TensorFlow CPU 2.21.0 and the repository
TFLite 2.17.1 x86_64 wheel. The environment used PyPI py3nvml
0.2.7 for imports only. No GPU telemetry or recorder qualification.
Limit TF_NUM_INTRAOP_THREADS, TF_NUM_INTEROP_THREADS, OMP_NUM_THREADS
and OPENBLAS_NUM_THREADS to one. Keep model hubs offline. Provide
the repository labelmap.txt at /labelmap.txt in the isolated runtime.
Missing Python packages and label map caused import and configuration
errors. After adding transformers and the map, seven tests still
failed without the CPU detector. Installing the pinned TFLite wheel
resolved them. The final command passed 177 tests in 25.897 seconds.

```sh
python -m unittest frigate.test.test_learning frigate.test.test_adaptive_coverage \
  frigate.test.test_security_alerts frigate.test.test_security_chat \
  frigate.test.test_sensor_console frigate.test.test_classification_input_parity \
  frigate.test.test_classification_examples frigate.test.test_classification_metrics \
  frigate.test.test_classification_enabled frigate.test.test_review_classification_state \
  frigate.test.test_chat_tool_approval frigate.test.test_chat_find_similar_objects \
  frigate.test.test_chat_stop_camera_watch frigate.test.test_local_detector \
  sensors.test_bridge sensors.test_lab sensors.test_quality
```

The 40 security questions took 12.18/16.85/23.11 ms at p50/p95/p99.
The synthetic marker artifact was 3792 bytes and CPU inference took
0.0299/0.0682/0.0929 ms. The parity test intentionally stops training
after checking inputs. No real images, provider, field devices or
production detector training. Windows and WSL test environments and
the temporary label map link were removed. The inherited final blank
line in continuation-pack/mandato-original.txt remains unchanged.
This run does not repeat the six-window recording workload.

## D restore and withdrawal

The incident repository owns both the manifest and the artifact.
Review maintenance compares a digest of the SQLite file location,
device and inode with the last accepted storage identity. A different
file, missing previous binding or changed generation pauses existing
views and removes approval and active pointers. A normal restart of
the same file keeps its binding. A storage lookup failure blocks the
operation. No hardware serial, path or image is added to the audit.
On first upgrade review paused models before resuming and explicitly
approving. Keep changing generation on every restore, especially an
in-place overwrite, a filesystem snapshot or a clone that preserves
the file identity. This check cannot detect identical storage metadata.

The laboratory rechecks the recorded dataset, split boundaries and
artifact against the existing version before use. Withdrawing a later
review invalidates its derived monitoring report. Recompute only with
enough independent later reviews. No additional training work runs on
startup. To withdraw, pause and purge the view before removing policy.

Before the fix the same-generation backup kept its active pointer,
a changed label did not block activation and a revoked follow-up
remained in the stable report. All three cases passed in the ten
Windows learning tests. Debian reran the 17 modules listed above
with 179 passes in 35.745 seconds. Ruff passed on the three changed
Python files and focused mypy with skipped imports on the two modules.

## A09 independent zone evidence

Zone coverage previously returned unknown for both vision and detection
even with a current calibrated sample and an object event. The existing
administrator read now reports the last sample time and whether the
calibrated view passed. A frozen view stays failed until recalibration.
Stale or changed geometry gives unknown. Query the latest 256 events
starting in the requested interval per camera, plus one overflow row.
SQLite EXPLAIN QUERY PLAN selected event_camera_start_time for the
camera equality and both start bounds. Match exact zones, object type
and false_positive=false. Return only the latest matching start time
and observed status. A missing match stays unknown. One event does
not establish detector uptime, current object presence or recording.
No frames or new records are stored. Withdraw samples to remove vision
evidence. Removing a binding removes the associated sensor counts.

The zone and geometry tests failed before the change and passed
afterward. All 23 security chat tests passed including a 256-event
burst hiding an older match and a case with zero recorded coverage.
The production bundle checked the coverage labels and model cycle
against the isolated ASGI process in English and Spanish at 1440,
768 and 390 pixels. Browser time was 26.5 seconds after replacing an
unavailable local model catalog with the empty test catalog. Optional
OpenVINO was absent from this run. No camera or provider was started.
TypeScript, production build, extraction parity, focused ESLint and
Ruff passed. Vite reported large chunks. For a prepared offline Linux
environment, set FRIGATE_REVIEW_TEST_PYTHON to its Python executable
and optionally FRIGATE_REVIEW_TEST_WSL to the Debian distribution
name on Windows. Run the desktop review-lab.spec.ts Playwright test
after e2e:build. The existing offline image option remains available.

## A10 observed sensor episodes

Existing security administrator read -> verified monitor binding ->
authorized console timeline -> bounded comparison of resolved
confirmations. No second incident store, personal identifiers or
automatic alarm changes. In a verified bindings entry set
opportunity_device to the device in the same partition and zone,
opportunity_capability to contact or pir and opportunity_seconds
to 1 through 120 (default 30). Remove opportunity_device to keep
only the camera report. The actor also needs monitor timeline
access. The first twelve cameras and first four comparable groups
bound the calculation. The settings digest invalidates old sessions.

The denominator counts observed openings or PIR activations in the
same local hour. Combine bursts from the first edge for the configured
window. Match confirmations once in time order within that distance
on either side. Never cross the weekly split. Report signal first,
incident first and simultaneous pairs separately. Require two observed
episodes in each period and one sensor rule version. Suppress on a
full 200-row timeline, late or uncertain readings, excessive lag,
holiday, missing recorded hours, withdrawn binding or insufficient
access. No assumption of complete sensor supervision. A low percentage
does not authorize reducing protection.

The prior API lacked the denominator. In test_pattern_holdout the
two weekly matches yielded 66.7 and 50 percent over three and four
observed episodes. A duplicate burst added no episode. Installer,
simulation and wrong-area reads retained the independent camera
result without the sensor comparison. test_signal_order covered
reversed arrival, both orders, equal timestamps, changed version,
late data, maintenance and clock uncertainty. All 24 security chat
tests passed on Debian, including the 40-question bank.

## A01 dated calendars

For each branch, supply up to 90 entries in forecasts[branch].snapshots
instead of static excluded dates. Each entry has issued (ISO local date
when available at the start of the day), schedule (positive revision)
and excluded (complete list of exceptional local dates known then).
Use a new schedule when opening hours or comparable operating conditions
change. Keep issued strictly increasing and schedule nondecreasing.
Never backdate an observation. Use separate branch settings and retain
the source history under the operator's approved retention policy.

For each of the twelve weekly candidates use the latest snapshot known
on that date minus the configured horizon. Missing snapshots or a
different schedule stop the window. A target exclusion suppresses
the projection. Later retrospective exclusions cannot erase a bad
historical result. The staff read and station simulation report the
calendar date and schedule revision. Evidence gives each weekly issue
date. To withdraw, pause forecasts or revert to the legacy static
calendar without claiming historical calendar verification.

Weekly.test_read initially rejected the unknown snapshots field.
The first expanded fixture exhausted the earlier test session. Signing
in again verified the original posting mismatch check. All eight
forecast tests passed. A later exclusion retained the original 400
minor unit baseline error. A schedule change, missing history or a
known closure withheld the estimate. Strict mypy passed on 86 files,
along with Ruff, locale parity and Prettier on the edited catalogs.

## A02 exact limits

Weekly.test_exact_queue_limit reproduced a false alarm with one arrival
every five minutes, eight services per hour and three waiting. At minute
15 the old projection reported five waiting and 31 minutes. Rational
rates through the final rounding give four and 30. The first crossing
is minute 16. Another station gives two and eight. The same calculation
applies to replay and staffing bounds. All nine forecast tests, Ruff and
strict commercial mypy passed. Pause capacity to withdraw the estimate.

## A04 camera interruptions

SecurityChat.test_camera_interruptions first reproduced a two-minute
low-FPS forecast spanning two decoder processes. FPS samples now
restart with FFmpeg. The capture watchdog can retain its hourly
counters across that boundary. A changed capture PID, a new FPS target
or a gap over two minutes resets both histories. The projections use
at most 30 existing samples and require five for a positive horizon.
A declining counter resets its own window. A reached threshold shows
zero. The synthetic linear ramp reached 11 reconnects in seven minutes
and 101 stalls in two with zero projection error. These thresholds
come from stats/util.py. They do not establish a hardware fault.
Check the stream and decoder load. Stop querying to withdraw.
The Linux regression set passed 181 tests including the new case.

## A paused hours

SecurityChat.test_review_geometry reproduced a paused view returning an
activity anomaly (50 versus 10) from installer-supplied hours. The pause
check now covers every series before evaluation or an exception write.
Pause and read withhold the result, resume restores the signal and purge
leaves it unavailable. Purge does not edit installer configuration.
Remove the corresponding hours there to withdraw the source permanently.
The expanded Linux run passed 184 tests.

## Laptop verification of the commercial package

Windows Python 3.11 ran python -u -m unittest discover -s commercial/tests.
All 174 cases passed in 429.457 seconds. The 40 staff questions measured
38.33/70.27/82.16 ms at p50/p95/p99. Eight simultaneous reads returned
six backpressure responses. Two returned none. The test logs include
intentional storage and integrity failures. The owner and staff paths
remain separate. No transactions were sent to a live installation.

From git archive at 18e8e5155, built both Vite bundles with the installed
commercial dependencies. TypeScript, locale parity, ESLint and Prettier
passed. Playwright ran all 69 cases with two workers in 7.4 minutes.
Used commercial/deployment/package.py with this staging tree. The unsigned
ZIP SHA-256 was 0657e8442a1f3ad847c881762e376e23e74520b5bf90d4b64ab76ea230810fee.
The test harness is external to the package. An initial module invocation
could not import it. Ran commercial/deployment/rehearse.py by absolute path
from the extracted root with only that root on PYTHONPATH. Backup and
restore took 0.125 and 0.156 seconds for 1036288 bytes. Integrity, migration
14 and rejection of the old session passed. No commercial sources changed
after this package was assembled.

## Supplemental CPU replay

Run python -u -m frigate.test.adaptive_media_probe in the disposable Linux
test environment with the same thread limits as the Debian replay. PyAV
18.1.1 came from the test environment. No runtime requirement changed.
Use two distinct synthetic moving patterns, each encoded at 640 by 480
and 10 FPS. Each 50-second window has five ten-second segments per source.
Reject a frame count mismatch at any segment, a timestamp deviation over
1 ms or encoding lag over 100 ms. Decode every frame before removing the
temporary directory. The 42-second workloads use the existing ASGI test
drivers. They perform no generative inference, so first-token latency and
GPU memory are unavailable. Encoded timestamps are assigned from the frame
index. Report wall-clock lag separately.

The first run started in 12.15 seconds with maximum lag 40.89 ms.
The driver now bounds startup and per-window responses, checks the
expected workload, skips absent NVIDIA tooling and reaps a staff process
after a probe timeout. test_adaptive_replay covers an unterminated pipe,
wrong response, missing GPU utility and simulated cleanup after timeout.

The second run started in 12.08 seconds. Both runs decoded 3000 frames
per camera with zero timestamp error. Files totaled 665213 and 436440
bytes. Encoder RSS was 166563840 to 166576128 bytes on the second run.
Quantiles below exclude the first query of each window. Values in each
latency column are p50/p95/p99 in milliseconds. CPU is encoder process
time in seconds, excluding the separate query processes.

|Window|Encoder CPU|Max lag ms|Security|Staff|Register overview|
|---|---:|---:|---|---|---|
|Off|3.26|32.21|n/a|n/a|n/a|
|Security|3.10|20.96|16.40/25.52/33.06|n/a|n/a|
|Staff|3.04|29.82|n/a|17.08/29.35/37.38|12.59/18.70/22.27|
|Both|2.94|29.40|15.84/23.70/32.10|16.52/22.51/36.85|12.21/16.55/19.84|
|Training|3.06|58.05|15.84/24.90/36.57|16.77/27.62/41.31|12.49/17.76/24.78|
|Recovery|3.14|23.20|n/a|n/a|n/a|

The first security read took 128.81 ms. Thirteen synthetic training runs
took at most 26.44 ms each. Training increased encoder lag relative to
the combined window. This checks local CPU coexistence only. There is
no Frigate recorder, detection pipeline or recorder queue in this probe.
Compose config passed with adaptive_isolation.yaml. Both local Docker
contexts failed docker version with missing engine pipes. No WSL daemon
socket was available. No service was started and no images were built
or pulled during this attempt. This checkpoint required a later run
with the recorder, broker and worker on an authorized engine. Run
python -u frigate/test/adaptive_replay.py from the repository root.
Require all six windows, zero lost frames, zero count discrepancies,
no gaps and segment offsets within 1 ms. Retain the existing pressure
pause and lab-only model activation until verification.

## Laptop regression and browser checks

Repeated the Debian command above with frigate.test.test_adaptive_replay.
All 184 tests passed in 30.968 seconds. The 40-question security bank
took 11.93/14.82/21.45 ms at p50/p95/p99. The 3792-byte synthetic marker
ran on CPU at 0.0319/0.0745/0.1044 ms. A separate unittest run passed 271
cases in 3.925 seconds across test_media_auth, test_proxy_auth,
test_recording_coverage, test_ws_auth, test_ws_origin,
test_ws_outbound_filter, test_ws_send_queue, test_output_ws_auth,
test_stats_emitter_latest and test_detector_stats under frigate.test.
The spec check initially lacked MarkupSafe. After installing 3.0.4
in the disposable environment, python generate_api_auth_spec.py --check
passed twice. No new endpoint, permission or WebSocket topic.

Ruff checked formatting and lint on 19 changed Python files. The regular
Frigate mypy settings suppress API and test diagnostics. Checking nine
files with --config-file= --ignore-missing-imports --follow-imports=skip
--check-untyped-defs exposed four type errors around optional scores and
numeric counter narrowing. Explicitly exclude missing scores and narrow
the metric to an integer after validation. The same check now passes.
test_trial keeps five eligible scores despite null, boolean and string
inputs. test_camera_interruptions excludes a boolean counter.

The NVR bundle passed TypeScript, i18n extraction in CI mode and Vite.
The temporary preview config used the local Vite binary on loopback.
Full ESLint reported two formatting warnings in that temporary config,
zero errors. The spec checker retained the same 20 errors as the parent
after comparing messages, with 50 versus 49 files. The changed spec passed
ESLint and Prettier. The production bundle and isolated ASGI bridge
passed review-lab.spec.ts in 22.5 seconds with the new reviewed hours.
At 1440, 768 and 390 pixels the named weekly group disappeared on
keyboard pause and returned on resume. The session retained the model
until retirement. English, Spanish, light, dark and forced colors were
exercised. The model catalog was simulated. This does not certify
screen reader behavior on field equipment.

Removed the isolated Windows and Debian test directories, including
the unsigned archive, builds, databases and temporary dependencies.
Verified the label map link was gone and preview port 4173 was free.
The diff from the transfer revision passes git diff --check. The
full parent comparison retains the original terminal blank line in
continuation-pack/mandato-original.txt for transfer integrity.

## Laptop recorder replay

Docker Desktop started on request. Engine 29.10.2 exposed four CPUs
and 6153613312 bytes. The cached lab images matched the Compose digests
for Mosquitto and Frigate. The old local worker tag was absent. The
driver now resolves the NVR image from docker compose config --format
json before creating resources. It requires the Frigate repository
and a SHA-256 digest. The disconnected worker runs the branch's Python
modules from the read-only checkout on that same runtime. The NVR uses
the pinned reference binary. No tag changes, builds or pulls.

From the repository root, install commercial/requirements-test.txt
into a disposable Python 3.11 environment. Run
python -u frigate/test/adaptive_replay.py. The existing isolation
override removes the broker port. Inspect the NVR configuration and
detector statistics inside the test container. The model loaded on
openvino:CPU. A cold /api/version request saw an upstream 502 before
FastAPI startup. Compose reported healthy at 18.72 seconds.

The security driver issued 250, 249 and 225 queries in its three
windows. Each commercial window ran 210 staff and 210 register reads.
Training added twelve synthetic fits of at most 31.49 ms each. The
first security and staff reads took 73.95 and 16 ms respectively.
Windows host timings for staff and register have coarse clock resolution.
The table reports warm p50/p95/p99 in ms and cumulative frames per
camera from finalized recordings. CPU is mean NVR cores over 30 seconds.

|Window|Security|Staff|Register|CPU|Frames A/B|
|---|---|---|---|---:|---|
|Off|None|None|None|0.638|900/900|
|Security|15.26/31.66/50.30|None|None|0.763|1300/1300|
|Staff|None|31/47/47|16/31/32|0.776|1700/1700|
|Both|16.17/31.85/46.96|31/47/47|16/31/32|0.775|2100/2100|
|Training|16.23/34.24/48.13|31/47/47|16/31/32|0.787|2600/2600|
|Recovery|None|None|None|0.673|3000/3100|

All six probes and the runner exited successfully. Across 42 samples
capture was 5.0 to 5.1 FPS and processing and detection were 4.9 to
5.1 FPS. No skipped or dropped frames were reported. OpenVINO inference
was 20.50 to 84.59 ms. NVR memory ranged from 1534369792 to 1653301248
bytes. The worker peak sampled after training was 178364416 bytes.
The NVR reported CPU throttling in 240 of 2944 periods at that check.
Neither cgroup reported an out-of-memory event. Recovery CPU remained
above the initial baseline. No generative model, token timing or GPU use.

The final per-camera database queries ran sequentially. A had 30
finalized segments (300 seconds, 8801210 bytes) and B had 31 (310
seconds, 9091475 bytes). Each segment matched its expected frame count
at 10 FPS according to ffprobe. All measured offsets between adjacent
segments were zero. The extra finalized segment on B is outside the
common interval. The test makes no claim about unfinalized video.

An additional five-second observer collected 57 snapshots of the cache
and watchdog counters before the API stopped during teardown. Its next
request got connection refused. The cache held two to four MP4 files
(96 to 590134 bytes). Neither camera reported reconnects or stalls.
The stats endpoint provided no internal detection queue depth. Cache
occupancy measures recording backlog only. Two identical synthetic
streams do not establish field capacity or physical storage reliability.

All four test_adaptive_replay cases passed in the pinned image, including
rejection of a mutable worker tag and cleanup on timeout. Focused mypy,
Ruff lint and formatting passed. The project, networks, worker, volumes
and disposable Python environment were removed. Docker Desktop remains
running. Replay changes are test-only and can be withdrawn independently
of the lab policy and production services.
