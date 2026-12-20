# Security reads in Chat

Baseline inventory and acceptance plan

    ProtectedRoute admin -> Chat -> /chat/completion -> role client
      -> tool dispatch -> approval for writes -> streamed transcript
    Chat -> local mode -> /chat/security -> named admin + live session
      -> bilingual plan -> optional stage 04 selector -> scoped read
      -> session and installation revision check -> plain evidence
    Correction -> classifier examples -> evaluation -> prior version
      (stage 07, no feedback or training from Chat)

The global admin dependency covers /chat even where handlers also request
authenticated access. Existing search_objects, find_similar_objects,
get_event_image, get_live_context and get_recap use camera data. Profile,
categories and export cases read configuration or case metadata. Camera
state, watch and export tools stay in the original approval flow. Local
reads need a separate dispatch boundary because generic tools may send
images to a configured provider, generate missing embeddings or write.
No shared commercial sessions or imports.

| Requirement | Authority and change | Evidence target | Withdrawal |
| --- | --- | --- | --- |
| Night and zone | Event and main Recordings, local calendar | midnight, missing segments, ambiguous zone | Explore |
| Health | stats emitter and camera config | distinct process, frames and coverage | System |
| Alerts | security repository and journal | simultaneous incidents, reviewed cohorts | incident API |
| Sensor | visible_sites and sensor_status, per-site grants | disconnected, late, absent, denial | Sensors |
| Similarity | existing local thumbnail index | no missing-vector inference, verified anchor | Explore |
| Privacy | live admin session and view memory | cancellation, revocation, deletion | leave Chat |
| Resources | deterministic reads, optional Planner | synthetic p95 <250 ms and p99 <1000 ms, no invented evidence | disable selector |



## Use and boundaries

* Owner. Use Chat > Local security with a named administrator on the
  authenticated TLS entry point. The existing general Chat button returns
  to the separately configured provider and its own conversation. Do not
  put private information into that provider. The local view sends no
  images, creates no profiles and issues no commands. It does not decide
  whether a person is dangerous. Keep independent alarms operational.
* Installer. Use the matching backend, web build and local_ai.py from
  this revision. No new package, license, persistent job, model download,
  schema, WebSocket or hardware requirement. A camera-only installation
  needs the existing Frigate login, event database and a supported browser.
  Set ui.timezone to America/Montevideo or use the browser zone. For the
  optional simulated sites follow [the console guide](../../sensors/console.md).
  Do not expose the internal port. Keep FRIGATE_SECURITY_CHAT_LOCKS unset.
* Operator. Choose a suggestion, edit it and press Enter. Try “What happened
  last night from 22 to 6?” then “Only in deposito”. An unambiguous configured
  camera or zone name is required for narrowing. The last night starts
  yesterday at 22:00 local and ends today at 06:00 or the current cutoff,
  whichever is earlier. Other camera reads use the last hour. Each read
  recomputes the window. Check the displayed scope and time before acting.
  This is a small bilingual vocabulary, not unrestricted language parsing.
  Use Explore for other ranges. Open an event or choose Show similar events
  from its row. Missing vectors never cause embedding work. A visual match
  is a candidate for human review. No image is retrieved in local Chat.
* Administrator. Cancel keeps the editable question. Enter resubmits a read.
  Name, create, resume and delete conversations within the mounted view.
  Only the current draft, short titles and up to four reports in each of
  five conversations live in tab memory. Oldest entries are evicted.
  Inactivity expires a thread 15 minutes after creation or its last result.
  A five-second check while mounted, focus, restore, turn and evidence click
  verify the session. A background browser can delay timers. Leaving the
  view or losing access clears the local history. Cookie renewal may also
  reset it. No history backup, export, prompt log or training enrollment.
  A failed authority check deliberately clears even pending drafts.
  Reauthenticate after a grant change. An already viewed result cannot
  be recalled from a person or an independently opened tab.

### Read contract

POST /chat/security accepts Question only. Empty text verifies access and
returns an opaque revision and whether sensor suggestions apply. The revision
binds the current credential, user session, cameras, zones and visible sites.
It is never an authorization credential. Each request checks the signed
session against Frigate's live user_sessions mapping and expiry. The global
admin gate still covers all chat routes. Named generic streams also check
authority between chunks and before tools. Internal anonymous access to
generic Chat remains unchanged. Local reads reject anonymous, proxy-only,
staff commerce and non-admin credentials. The existing sensor reader checks
still apply. A gateway grants no human reads, an installer has device
status only, and all mapped cameras must be accessible. One NVR remains
one trusted admin domain. Split unrelated camera estates into separate NVRs.

The response contains kind, status, period where applicable, local zone,
cutoff, scope, coverage, rows, partial flags and selector state. dataRevision
is a short digest of the returned rows and coverage for comparison, not a
database transaction ID. These independent sources are sampled sequentially.
No transcript, file path, free SQL, notification, media URL, training call
or model-generated number can enter the local tool dispatch. The UI renders
plain text, escaped labels and encoded internal event IDs. Explore checks
access again. Treat source codes and labels as untrusted observations.

* Event starts are half-open. Up to 30 rows, 12 cameras per time window,
  5000 finalized main segments per camera. Uncovered seconds are the
  complement of the merged segment intervals, including both edges.
  Retention or intentional inactivity may explain missing footage.
  A clip flag is not playback verification. Process presence, current
  capture FPS and connection metrics expire after 120 seconds.
* Visual matches use up to 100 existing thumbnail neighbors and recheck
  both anchor and candidates against authorized Event rows. No matching
  anchor is disclosed outside scope. The local selector cannot see them.
* For alarms compare camera category, zone, simulation flag, event link
  and journal sequence with each authorized site's separate cases.
  The most recent 20 camera incidents have up to 12 transitions each.
  Sensor status shows up to 32 capabilities, 10 open incidents and the last
  20 arrivals per site in arrival order. Device age and reported state
  can differ. A conflicting late reading differs from a preceding live
  reading of that capability in the sample. Check observed and received
  times, tamper and faults in Sensors. A motion reference is not playable
  footage. Never merge incidents because they share a zone name or time.
* The quality view compares equal elapsed local weeks starting Monday.
  Each cohort includes retained camera incidents created in that window,
  including rehearsals. Only explicit false_alarm and confirmed_threat
  journal decisions before the corresponding cutoff count as reviews.
  Later resolution preserves that decision. Coverage divides reviews by
  total. False percentage divides false decisions by reviews. The change
  is in percentage points. Missing reviews or more than 1000 cases in
  either cohort makes the comparison unknown. No claims about unobserved
  cases, retention before the available records or classifier accuracy.
  Stage 07 owns the future authorized learning review link.

### Optional text check, diagnostics and rollback

For an isolated supervised trial only, follow [stage 04](local-ai.md).
Set FRIGATE_SECURITY_CHAT_LOCKS to its protected absolute lock directory.
An independent trusted supervisor must update the healthy file there only
while all six stage 04 safety conditions hold. Without this external
attestation less than two seconds old the selector cannot run. No monitor
is installed here. The manager's loopback chat role receives the two probe
prompts and a canonical event intent only. A selection never widens scope.
Probe and proposal have individual two-second limits. Disabled, malformed,
busy or failed selection leaves deterministic data available. Selector
outcomes exclude the user and question. No real model was approved.

Question limit 256 characters and 768 UTF-8 bytes. Two concurrent reader
slots per process. Saturation returns 429. Deadline ten seconds. Cancel or
disconnect stops the async task, checks between reads prevent further work,
and a running native database call may finish before releasing its slot.
Investigate persistent source errors in System and Sensors. Back up the
existing source stores using their own consistent procedures. Restore to
a new environment with the selector off, invalidate sessions and verify
site bindings before opening evidence. To withdraw, unset the opt-in,
retire only dedicated locks once idle and restore the prior matching
backend and web assets. There is no Chat data migration or journal replay.

Add questions to Read, interpret, the scoped projection, translations and
positive and negative fixtures together. Use the existing sensor contract
and routing for new devices. New providers must pass stage 04 Selector
tests. Classifiers remain in the classification configuration and parity
tests. Keep local_ai.py free of application imports and staff sales tools
out of Chat.


## Reproduction and evidence

Use the existing offline Linux image and temporary filesystems described
in [stage 04](local-ai.md), Python 3.11.2, without network or health checks.
Copy the source directories, generator, generated spec and version module
as in that guide. Run from the disposable root. No image build.

    python3 generate_api_auth_spec.py
    python3 generate_api_auth_spec.py --check
    python3 -u -c 'import tensorflow.keras.applications,unittest;unittest.main(module=None)' frigate.test.test_security_chat frigate.test.test_chat_tool_approval frigate.test.test_classification_input_parity frigate.test.test_security_alerts frigate.test.test_sensor_console sensors.test_lab sensors.test_bridge frigate.test.test_genai_providers frigate.test.test_local_selector commercial.tests.test_local_ai frigate.test.test_sqlitevecq_embeddings
    python3 -m mypy --config-file frigate/mypy.ini frigate/api/chat.py frigate/api/security_chat.py
    python3 -m mypy --follow-imports=silent --ignore-missing-imports --check-untyped-defs frigate/api/security_chat.py

198 directed tests passed in 10.089 seconds. The generator reports 211
operations including 114 admin operations. The config-based mypy run
reproduced two errors in frigate/db/sqlitevecq.py lines 15 and 26 with
the original chat.py too. This environment sees SqliteQueueDatabase as
Any. The extra direct check initially needed annotations for the empty
scope and Peewee tuple/dict projections. Corrected them and it passed.
Ruff 0.17.8 check and format --check passed on both handlers and the test.
A Windows encoding error in a new test was corrected before the run.

| Evidence | Outcome |
| --- | --- |
| SecurityChat.test_reference | 40/40 ASGI cases. Four each for overnight, follow-up, health, quality, incidents, sensors and similarity. Twelve correct abstentions. Zero unexpected references. Inclusive p50/p95/p99 4.80/6.53/10.52 ms, one synthetic client including TestClient overhead |
| test_permissions, test_domain, test_stream | Role and scope loss, blocked history and evidence, staff and anonymous denial, grant change between streamed deltas |
| test_sources, test_late_and_offline | Two concurrent camera incidents, missing video, independent sensor alerts, late conflict, stale contact and camera-only operation. Four alarm assertions initially failed when all device capabilities appeared as incident activity. Limited the extra health rows to source failures and reran |
| test_quality, test_visual_index | Two reviewed cohorts including resolved cases. Candidate filtering with an index double and real SQLite events. Missing vector and unauthorized anchor |
| test_disconnect, test_selector, test_backpressure | Client cancellation, simulated loopback selector contract, memory failure, revocation, slot exhaustion and recovery. No model weights |
| Independent commercial tests | Windows Python 3.11, python -m unittest discover -s commercial/tests passed 150 in 108.263 seconds. Offline npm ci and npm run build in commercial/web, python -m commercial.deployment.package . test.zip and python -m zipfile -t test.zip passed. Extracted into an empty directory with rehearse.py as in stage 04. Backup and restore passed, 1028096 bytes, 47 and 31 ms |

No minimum for real inference or sustained camera capacity was measured.
The synthetic reads stayed within both latency budgets. The host had
9.23 GiB free initially and about 8.32 GiB during builds. No combined
camera load, thermal, GPU, physical panel or field acceptance claim.
Stages 08 and 09 must repeat deployment and coexistence measurements.


### Web verification

Node 24.16.0, Vite 8.4.2. From web run npm ci --offline --no-audit
--no-fund, npm run e2e:build, npm run i18n:extract:ci, npx eslint .
--quiet and node e2e/scripts/lint-specs.mjs. Production TypeScript and
bundle passed with the existing large chunk advisory. Chat chunk 219.69 kB,
61.28 kB gzip. Extraction made no changes. No ESLint errors. After the final
button change repeated ESLint on all four changed application files.
The separate spec linter still fails with 20 errors in 49 files. The
complete Windows output was byte-identical to the same command in an
archive of the parent web/e2e/scripts and web/e2e/specs directories.

    npx playwright test --config e2e/playwright.config.ts chat.spec.ts --workers=2

Used a disposable config extending the project config with launchOptions
executablePath set to cached Chromium headless shell 1259. Production
preview with intercepted APIs passed 31 in 23 seconds, desktop skipped
the mobile-only test. Tested English and Spanish, 390, 768 and 1440 pixels,
light, dark, forced colors, keyboard, focus, hostile labels, name, resume,
delete and stale evidence. Initial cancellation failed in both projects.
The button now prevents submission, drops ownership immediately, aborts
and restores draft focus. Both passed on retry. No manual screen reader
or physical device trial.

An additional desktop run connected the production bundle to the actual
isolated ASGI route. To reproduce, use the same Linux fixture, instantiate
SecurityChat from test_security_chat, call setUp once and forward each
Playwright route.request().postDataJSON() for **/api/chat/security to
fixture.client.post(fixture.path, json=body). Return the response status
and JSON to route.fulfill. Serialize requests over the disposable
container's stdin and stdout with no network. Other app APIs use the
normal browser mocks. Unregister routes with behavior wait before
closing stdin and always call fixture.doCleanups(). The first harness
closed the pipe during a refresh. After fixing shutdown the run passed
in 27.8 seconds. The Spanish overnight question returned two event links,
the deposito follow-up returned one and Show similar events reported an
unavailable visual index. This checks the browser and handler together
with synthetic credentials, not a running proxy or production camera.
