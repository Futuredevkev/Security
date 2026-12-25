# Active checkpoint

Desktop transfer, December 21, 2026. Branch `codex/product-quality`.
Last implementation `2fa566136d01e53d0540be9ac6c9c20a4040012b`.
The next commit contains transfer material only. No desktop test process
needs to be resumed. Docker was closed by the owner on the desktop.
Laptop Docker and tests are authorized for isolated synthetic work.
No real cameras, private data, model downloads, services, scheduled jobs,
deployment, external messages, further pushes or merges to stable.

## Immediate next work

1. Align the laptop with origin as described in [README](README.md).
   Review the full source mandate, rules and evidence. Record laptop
   resources, versions, time, branch, local edits and baseline hashes.
   Inspect `git diff 4215c8eb9..2fa566136 -- web`. The last four web
   commits have not been built or tested. Earlier green runs described in
   [product quality](../product-quality.md) predate them. The desktop
   offline npm install missed zwitch (ENOTCACHED). Use a clean locked
   install with the approved registry on the laptop. Keep lockfiles intact.
2. In web run npm ci, npm run i18n:extract in a disposable copy, inspect
   changes, npm run i18n:extract:ci, npm run lint, npm run build,
   node e2e/scripts/lint-specs.mjs and npm run e2e:build. Start with
   the command below, then run npm run e2e. Use the project's built
   preview and mocked sources. Never start a development server.
   Preserve failed output, diagnose failures and repeat after fixes.

~~~sh
npx playwright test --config e2e/playwright.config.ts --workers 2 e2e/specs/live.spec.ts e2e/specs/review.spec.ts e2e/specs/preview-rollover.spec.ts e2e/specs/export.spec.ts
~~~

3. Inspect Live WebP dimensions and timestamps, Review tabs and counts,
   keyboard selection and focus return at 320 px, touch, shortcuts, retry,
   timeout, denial, concurrent selection changes and server time zones.
   The generic mock acknowledges mutations without persisting them.
   Consider a per-test review store and server-day counts with explicit
   overrides. Confirm the real contract before changing behavior.
   In frigate/api/review.py a missing ID can yield success, and an
   existing HTTP test expects that behavior. A generic acknowledgement
   alone cannot prove every write persisted. Exercise missing and mixed
   IDs, racing updates and permission changes without weakening tests.
   Trace AnimatedEventCard, ReviewCard and Events independently.
4. Recapture original, received and candidate views with identical
   synthetic inputs, viewport, clock and theme. Inspect differences by
   eye. Keep old evidence. Run all profiles from the full mandate.
5. Continue the entire audit. Prioritize recording continuity and alarm
   delivery under sustained combined load, access revocation, economic
   integrity, retention, recovery, then usability, performance and design.
   Keep A02 live activation blocked pending peak evidence. A05 offline
   projection has no certified field input. The temporal grid cannot
   establish spatial coverage. Revisit all A through D and A01 through A10.
   Extend role exercises and both deterministic chat banks. Keep real
   inference, participant and site gates distinct from synthetic checks.
6. Repeat Python 3.11 commercial, sensor, integration and complete Frigate
   runs, OpenAPI, generated translations, static checks, both web packages,
   reversible upgrades and separate restores on the final candidate.
   Use product-quality.md, platform-integration.md, release-validation.md
   and package instructions. The prior Linux run needed executable tmpfs,
   a version module from the matching image and serialized workloads.
   Inspect capacity first. Do not clean Docker globally or build restricted
   images. Keep project-specific ports, volumes and data isolated.

## Exit criteria

Close every locally actionable item with evidence, including negative
and simultaneous cases. Maintain one working matrix. Resolve historical
duplicates explicitly. Do not convert missing evidence to a pass.
Deliver the owner's entire section 6, with separate lab, pilot and
production decisions. Last decision was synthetic lab only. No field
approval. Record blockers with responsible party, required evidence and
exact restart step while continuing all independent local work.

## Laptop intake, December 21, 2026, 14:22 UTC-3

The full current Spanish request is preserved locally in ../owner.txt relative
to the new repository root. Read it with the source mandate on resume. Only
one writer. Local commits only. No scheduled work or old camera permissions.

From the original Desktop/frigate checkout, git status, remote -v, branch -avv,
worktree list and fetch origin showed a clean adaptive-learning e78ce5547
13 ahead of its tracking branch. The other two clean worktrees remain at
afcf97583 and 4db84dceb. No product-quality checkout existed. The new
quality/frigate worktree tracks origin/codex/product-quality at
c944ddbaffa9ed7d50820b057bc3093e0f464ece, clean on entry.
git rev-list --left-right --count e78ce5547...c944ddbaf returned 0 and 30.
git rev-parse --is-shallow-repository returned false. rev-parse confirmed
origin/codex/release-validation at afcf975831b908f751139e9c645688f7bb093195,
16 commits behind intake, and the parent of stable b0c13d07b (security
automation) at aa063a28da370fd4ef6951ed36f22256fec2be2a.
check_continuation.py reported 12 representation differences and one
identical digest as expected. No current upstream comparison.

Windows build 26200 amd64, i7-6500U, four logical processors, Intel HD
520, 12460960 KiB usable RAM, 5491912 KiB free initially, 63.1 GB free
disk. Python 3.11.9 and Node 24.24.0. No Git author configured, use
per-command Codex <codex@localhost>. Docker 29.10.2 could not start
because WSL CreateVm timed out. Debian uname worked on retry.
Use ../py/Scripts/python and prepend the absolute parent directory to
PATH for npm.cmd and npx.cmd (isolated npm 11.6.2, verified registry
SHA512, corrected initial npm launcher path). Logs in that parent.
Keep the budgets in product-quality.md. Browser fixtures should add
zero production requests, writes, bundle bytes or recorder load.

Next inspect npm.log, build.log, sensor-deps.log, sensors.log and
commercial.log. Run the focused command above on an unused preview
port. Continue full source and matrix review. CSV parsing is not
individual evaluation. The desktop evidence remains historical.

## Laptop browser fixtures, December 21, 2026

Implementation 63ca3232d54559cd4cd58110b86dacbcf1dd5e5e follows intake
2936b9872. Revert 63ca3232d alone to remove the two test file changes.
No product runtime, API, data migration or deployed bundle changed.
The mock used to acknowledge every POST and serve unrelated June dates.
A test now owns its review rows. Calendar and rolling counts use those
rows and the requested time zone. The retry test delegates a successful
second attempt to that store. Missing IDs are ignored like review.py.
This does not prove that a real write succeeded. Camera filters apply to
the summary only. Label, zone, authorization and concurrent DB behavior
still need dedicated checks. Keep the four new owner.txt rows partial.

- Examined light.png and dark.png. Both pairs show Live spinners and
  Invalid Time on Review. Explore uses placeholders. Inspect full PNGs
  and capture all three revisions again.
- All five CSV files parsed with consistent column counts. inventory
  has 356 entries and modules 617. Matrix now has 1034 unique IDs
  including 983 unassessed, 35 partial, 15 complete and 1 external.
  Historical marks still need review. Read the entire remaining corpus.
- From the root ../py/Scripts/python -u -m unittest discover -s sensors
  -t . passed 22 in 22.291 s. Locked commercial requirements plus the
  pinned sensor packages and types-psutil installed. Commercial discovery
  with -s commercial/tests is running, check ../commercial.log for final
  counts and actual errors. Do not count injected storage logs as results.
- In web, npm.cmd ci --no-fund --no-audit added 592 packages with peer
  warnings. npm.cmd run e2e:build passed tsc and Vite with the chunk
  warning above 500 kB. lint-specs passed 50 files and ESLint passed on
  both changed files. Chromium headless shell 1255 installed in ../browsers
  relative to repository root. No global Node installation.
- The first no-preview calendar test config failed due to CommonJS loading.
  A disposable calendar.config.mts imports the real config with webServer
  disabled for route-only tests. In web run node node_modules/playwright/cli.js
  test --config ../../calendar.config.mts --workers 1 --reporter=list
  e2e/specs/review.spec.ts --grep 'calendar uses|mixed IDs'. Four passed
  in 22.3 s (../store.log), including UTC vs Montevideo year change,
  duplicate, absent and mixed IDs and unmarking. No real API involved.

### Resume first

From quality/frigate use PowerShell with profile disabled. Set
$lab=(Resolve-Path ..).Path and $env:Path="$lab;$env:Path" and
$env:PLAYWRIGHT_BROWSERS_PATH="$lab/browsers" and
$env:PROXY_HOST='127.0.0.1:1' to isolate unexpected proxy traffic.
Check ../focused.log (158 tests started, two workers on free 4173,
command in section 2 above with --reporter=list instead of HTML).
The desktop decoded frame test passed at item 39. Never claim a full
pass from partial output. If interrupted, preserve first log and rerun.
Do not compete with active test processes or reuse an unrelated server.
Inspect failed screenshots and logs before retrying. Unexpected Vite
proxy requests include /api/genai/roles and /api/review/activity/motion.
For no configured roles and no motion, verify empty object and empty
array respectively per frigate/genai/manager.py and frigate/api/review.py.
Add specific fixtures and regression checks after the run. Verify strict
errors, reload, delayed selection, shortcuts and failures, then complete
all outstanding tasks above and in ../owner.txt. Do not terminate other
projects to fix Docker. No scheduled jobs, no publication. Lab only.

## Laptop historical inventory and initial browser results

December 21, 2026. Fetched origin again. Clean entry at 5c5d4d983 with
three unpublished commits above c944ddbaf. Stable remains b0c13d07b.
At that HEAD, git diff --find-renames against aa063a28d, b0c13d07b and
afcf97583 respectively reported 372, 364 and 71 changed files. Local
stat and numstat logs in the parent folder use those short hashes.

All 356 inventory.csv rows matched SHA256 and decoded line counts using
git cat-file --batch with revision:path and UTF-8-sig splitlines. There
are 161 distinct digests. The first tree comparison used UTF-8 and
failed on the BOM. With UTF-8-sig, git ls-tree -r showed 99, 100 and
158 Markdown paths. The index omits two symlink entries per revision
(CLAUDE.md and .github/copilot-instructions.md with AGENTS.md as link
text) and includes five extra transfer JSON/TXT files at afcf97583.
This checks index integrity only. Full content review remains open.

- Laptop commercial discovery completed, 187 passed in 777.113 seconds
  (../commercial.log). Sensor run above stands separately. Docker info
  still reports Desktop unable to start. Debian WSL starts but lacks
  python3. No global changes.
- ../focused.log finished in six minutes with 125 passed and 33 skipped
  by existing suite conditions. Both Chromium profiles passed decoded
  frames, date display, keyboard R, reload, retry and 320x568 focus
  return. No failure screenshots. Results copied to ../focused-results.
  Soft error mode missed four HTTP proxy gaps. Strict run ../strict1.log
  uses E2E_STRICT_ERRORS=1 with the same four specs and two workers.
  Inspect final results before another run. Desktop mixed IDs reported
  three aborted POST responses despite a correct summary screenshot.
  Read and verify response bodies. Investigate remaining WS proxy errors.
  Next run the gated concurrent selection case staged in ../delayed.txt.
  Preserve prior failures and keep all earlier work and restrictions open.

## Laptop delayed selection, December 21, 2026

- b20ec03fa added four empty API fixtures matching genai/manager.py,
  api/review.py, api/record.py and util/recording_coverage.py. No motion
  or configured roles. Empty recordings leave the entire interval unavailable.
  The setting is per browser fixture and says nothing about recorded media.
- ../strict1.log finished with 123 passed, 33 existing skips and four
  failures. Inspected all four screenshots in ../strict1-results. The mixed
  ID tests showed the correct summary but unloaded unread POST bodies.
  Two mobile tests sent touchstart with no touch coordinates. 789301af3
  checks the HTTP and application acknowledgments and supplies touch data.
  ../strict2.log reran those cases with five passes and one platform skip.
- ../delay-before.log and ../delay-before-results reproduce a product bug
  on both profiles at 789301af3. Press Space on A, R twice with the POST
  held, then Space on B. Release the response. Only B was visibly checked
  but the toolbar showed two selected and could act on hidden A again.
  8891ad5059823146d0820a528ac65458045bb1f3 filters submitted IDs on
  success. The next R sends only B. No additional requests or storage.
  The Events chunk changed from 60.59 to 60.60 kB gzip per Vite.
  Revert this commit to undo the UI change and its regression test.
- ../build2.log passed npm run e2e:build with the large chunk warning.
  ../delay-after.log passed both delayed cases, 12 passed overall, one
  existing skip and one desktop reload failure (aborted config request).
  The result snapshot in ../delay-after-results showed two alerts.
  c4c9cb1b5 now checks the server-derived count before and after reload.
  ../repeat.log passed all 12 with E2E_STRICT_ERRORS=1, --repeat-each 3
  --grep 'delayed review|survives reload' on review.spec.ts, two workers.
  This cannot establish that every network race is resolved.
- Next inspect ../strict3.log, the four focused specs with strict errors,
  and ../commerce-npm.log and ../commerce-lang.log. Review JSMpeg close
  handling and remaining failures. Continue the original full scope.

## Laptop Live requests and commerce, December 21, 2026

- 1d37f7e3a simulates an unavailable JSMpeg socket and removes the old
  console exemption. ../strict3.log had zero proxy errors but four
  cancellations (125 passed, 33 skipped). Inspected ../strict3.png.
  Test patterns appeared on Live and the single-camera view was waiting
  for video. The mock does not decode a continuous stream. Review showed
  two remaining alerts despite the config abort. Check the rolling count
  and settle revalidation before reloading. Require decoded stills before
  camera interactions. No timeout changes or new error exemptions.
- ../strict4.log passed 18, skipped nine and failed all three mobile
  returns. Waiting for network idle still failed one of three in
  ../strict5.log. Temporary request instrumentation in ../trace.log
  reproduced three failures. For front_door on returning from Review,
  the first request used height 360, then 269, then 269 with a new
  cache key. In one example the three starts were 1797875445795,
  1797875445801 and 1797875445809 ms. The first two were canceled.
  The initial sizing change still issued two requests in all three
  attempts (../strict6.log). No instrumentation remains in source.
- 4520cf4d5765e554ef4b5093126f401c21b33849 uses the mounted size
  before the first observer report and reuses a still younger than
  the existing 200 ms minimum interval when visibility changes. It
  schedules the next refresh even if the initial image finished while
  paused. No persistent state. Revert this commit for both changes.
  There is one initial layout read when the observer has no height.
  Recheck real load and layout cost. ../strict7.log passed nine
  with three desktop skips across three repeats. One fresh request
  for front_door per mobile return, plus a separate 31-second simulated
  clock check in both profiles. ../strict8.log passed 131 and skipped
  33 by existing conditions in four minutes. No proxy errors. Command
  as in section 2, E2E_STRICT_ERRORS=1 and --reporter=list.
  build3.log passed TypeScript and Vite before the final timer change.
  vite4.log rebuilt the bundle afterward. Repeat the full build.
- 8997c746e46f2138eb81185e4464d2a10cb3a465 aligns ID-only writes with
  ReviewModifyMultipleBody and rejects empty identifiers. Two mixed ID
  tests passed in ../default.log. Full npm run lint passed (web-lint.log).
  Both cards send only IDs. Check failure handling and actual write
  confirmation next. The API still ignores missing IDs.
- commercial/web locked install added 260 packages. Build, i18n:check
  and lint passed. Playwright shell 1248 with COMMERCIAL_PYTHON set to
  the absolute ../py/Scripts/python.exe and --workers 1 --reporter=list
  passed 69 in 10.7 minutes (commerce-e2e.log). Local overviews cds.png,
  cts.png and cms.png in the parent show staff access, forms, health,
  customer details and Insights. Mobile full grid only shows the initial
  hours at first. Compact alternative shows Monday 14:00 with four
  entries. Review long identifiers and horizontal scroll discoverability.
- Docker unavailable. Debian 13 WSL has no system Python. An initial WSL
  invocation expanded a shell variable early. Verified timestamps and
  contents of the three new directories /cache, /python and /venv and
  moved them into /var/tmp/security-quality.hhRMWk8t. Recreated the venv
  there and verified sys.prefix. Use wsl -d Debian --exec sh -c and an
  explicit path. ../linux-tools/uv 0.14.0 and Python 3.11.18. No models.
  With private cache and HOME, Ruff passed check and format on 515
  Frigate files. WSL source is a git archive of 8997c746e with version.py
  generated according to Makefile. This is not an image-equivalent run.
  Check ../linux-review*.log and ../http-deps*.log for import attempts,
  then run actual tests in isolation. Initial missing requests, py3nvml,
  version, filelock, regex and sherpa_onnx. PyPI py3nvml differs from
  the Git dependency. Keep raw trials. Matrix 1042 distinct IDs.
  All remaining earlier tasks stay open. Lab only. No external actions.

## Laptop SQLite confirmation

- In Debian use wsl -d Debian --exec unshare -mnpf bash ../linux-tools/full.sh
  followed by the test command. The script creates private mounts, PID and
  network namespaces, enables loopback only and uses a chroot with a
  temporary root. The API source in /var/tmp/security-quality.hhRMWk8t/api
  is a disposable archive of 92b953353 plus the three Python changes at
  efbd14e71 and its generated spec. Version uses Makefile 0.19.0 with
  archive hash. Replace this snapshot before testing a newer revision.
  Do not modify it during a run. No model weights, camera or site data.
- ../linux-review7.log failed 48 without /labelmap.txt. Mounted the two
  repository label lists. Attempt 8 failed 48 with no CPU runtime.
  Installed the pinned tflite-runtime wheel and OpenVINO runtime.
  Attempt 9 passed 48. 92b953353 adds repeated mixed and duplicate IDs,
  unmarking, list and summary readback and a second user's view. Attempt
  10 passed 49. FastAPI uses test auth and real migrated SQLite.
- ../linux-full1.log at 92b953353 ran 2760 in 340.6 seconds, groups 2,
  3 and 8 failed. Two embedding deletion failures with sqlite-vec absent,
  four training parity subtest errors and one CPU detector error without
  TensorFlow. Installed sqlite-vec 0.1.9 and tensorflow-cpu 2.21.0.
  Copy vec0.so only into a temporary /usr/local/lib mount inside the lab.
  Inspect ../linux-full2.log for the new serial run. No field inference.
- efbd14e71 preserves success for missing IDs and adds confirmed for
  the entire batch. It checks every distinct camera before a scoped
  INSERT SELECT with conflict update and checks the requesting user's
  persisted value. A concurrent change can invalidate the result later.
  Mixed batches still update existing rows. Retrying is idempotent.
  ../user-review1.log passed 49 and ../user-review2.log passed 50
  including a simulated denial of one camera with no writes to either.
  OpenAPI generated and --check passed twice. Shortened a description
  and regenerated to remove a trailing space. Ruff passed 515 files.
  Revert dependent web changes first if rolling back. No migration.
- Next check ../build5.log, ../card-lint.log and ../cards.log. The web
  client in progress treats absent confirmation as uncertain on old
  servers and times out after 15 seconds. Inspect the pending diff.
  Continue full audit, including all unassessed rows and remaining
  Linux, visual, resilience and product gates. No production approval.

## Laptop scope review at 885de6294

At 885de6294f1d969087dae8ec59ff9ebe8dce5fde, merge-base --is-ancestor
returned zero for aa063a28d, b0c13d07b, a22b9d1e3, 9700c0dd2, 087b8671e,
afcf97583 and c944ddbaf. Origin still points to c944ddbaf. Worktree list
retained e78ce5547, afcf97583 and 4db84dceb outside quality. No messages
to third parties or branch publication. User updates in Uruguayan Spanish.
The handoff records the Frigate discussion notice. The current branch
instruction supersedes the original historical branch request. At afcf97583
git ls-tree shows web/src/pages/Sensors.tsx and sensors/example.json.
No difference through 885de6294 for that page, sensors or sensor_console.py.
The first 22 mandate entries now have individual dispositions. Matrix counts
are 1042 IDs, 958 unassessed, 53 partial, 28 complete, two out of scope
and one external. Historical completion still requires final revalidation.

885de6294 uses use-review-status.ts in Events, AnimatedEventCard and
ReviewCard. The 15-second timeout is a client decision, not a server SLA.
With an older API the client reports uncertainty even if the write
succeeded. Upgrade the API first. Roll back the client first. A confirmed
history write revalidates active review lists and summaries. Test history
menus directly. Initial ../cards.log passed 12, failed two Live cases with
duplicate notifications and missing MP4. Removed the redundant toaster.
Generated a two-second VP9 test pattern locally with PyAV, no site images.
Both Live cases passed in ../cards2.log with decoded 320x180 preview,
uncertain response, retry and reload. Build5 passed before the toaster
removal, vite6 rebuilt afterward. No claim of actual camera playback.

At this checkpoint ../linux-full2.log and ../nvr-full.log are in progress.
The latter runs npm run e2e -- --workers 2 --reporter=list with
E2E_STRICT_ERRORS=1 and --output=../../nvr-full-results from web.
Keep that source stable through completion. Inspect raw failures,
including genuine missing fixtures vs expected test.fail self-tests.
Use a separate copy for targeted fixes. Do not run a competing preview
on 4173. Preserve the user's full scope and single-writer constraints.

## Recovery editor and strict browser checks

The second offline Linux run in ../linux-full2.log ran 2,761 tests.
Eleven groups passed. Group 10 and its first repeat in ../group10b.log
timed out waiting for a spawned worker while Chromium was active.
The unchanged test passed alone in 17.172 seconds in ../process-alone.log.
The same 17 modules passed in ../group10c.log with browsers idle
(230 tests, three skips, 33.137 seconds). Keep original deadlines.
The 30 integration modules ran 462 tests successfully in ../integration1.log
before the validation endpoint was added. Run a fresh full suite separately
from Playwright. Retain resource warnings for follow-up.

After an interruption ../nvr-full.log ends at item 696 of 992 and
../config-http1.log has no summary. Preserve both attempts. The isolated
4186 preview under ../browser-fixes used the same distribution with
separate tests. ../browser1.log had 47 passes, four profile skips and
four failures. ../browser2.log had 15 passes, one skip and two failures.
The editor threw an unhandled rejection on a deliberate 400. The other
failure was the expected null detector exception in a recovery test.

00c528d73 adds admin-only POST /config/validate. Install the API before
the editor. A legacy API cannot write through this new path. Validation
checks schema and syntax only. Save still enforces source restrictions.
../config-http2.log passed 36 tests with a temporary configuration,
including viewer denial, syntax error privacy, unchanged content and
no restart. ../spec-new2.log records OpenAPI generation and check.
4194e645c sanitizes URLs in the collector. Do not share original logs.
c8189e8bc links three events, models missing endpoints and unavailable
MSE, and removes global exceptions for HTTP 500 and missing dialog titles.
50767daa9 scopes the expected status bar exception to its own test.

../editor1.log had 39 passes, 11 profile skips and two failures because
the editor needed its local toaster. The three deliberate test.fail
cases per profile are collector self-tests. After restoring the toaster
and testing late responses, ../editor2.log had 14 passes, eight profile
skips and two mobile failures. Chromium with the Safari user agent
activated Monaco's deferred clipboard workaround. Check ../editor3.log.
The matrix now has 1,046 rows. Full review, outstanding original scope,
fresh strict web run and Linux reruns remain open. Keep one writer in
the quality worktree. No push, site access, models or deployment.

### Editor follow-up and assistant boundaries

../editor3.log reproduced Monaco cancellation failures with clipboard
write permission for the Safari user agent in Chromium. Removed that
permission. The two new keyboard cases use a Chromium mobile user agent
at the same touch viewport. Existing mobile cases retain the original
profile. ../editor4.log passed 16 with eight profile skips. Real WebKit
and denied clipboard behavior remain unverified. d22cfe56e preserves
newer edits during a save, blocks overlapping submissions and requires
a confirmed response for restart. Deploy the API first and revert the
client first. No actual recorder was restarted.

36219353b extends architecture.md with the two read paths and lab pointer
rollback. The matrix retains all original rows. Five historical rows
received initial individual assessments. 953 rows remain unassessed.
Linux reruns use ../linux-full3.log and ../integration2.log. The isolated
snapshot matched all six changed Python, test and generated OpenAPI files
relative to 92b953353. ../chat-build.log passed TypeScript and Vite with
a chunk warning. Next verify chat, navigation, review lab and legacy grid
loading in strict Playwright before repeating the complete browser suite.

### Assistant replay and offline verification

../linux-full3.log reports OK for 2,762 tests in 413.9 seconds across
12 groups. ../integration2.log reports 462 tests OK in 40.517 seconds.
These overlap. The later 65ddb2372 adds one expiry test to the security
module. Run the final suites again after the candidate stabilizes.

../chat-nav1.log reproduced the late permission response after a newer
check cleared access. d83946f4d waits for decoded images before layout
reload. df2758855 separates model chat from authenticated evidence and
invalidates pending checks when a session is cleared. ../chat-nav2.log
passed 52 with 16 profile or environment skips. ../review-bridge.log
then passed both browser projects against isolated ASGI using the offline
WSL wrapper ../linux-tools/python-review, synthetic sensor and lab data,
FRIGATE_REVIEW_TEST_WSL=Debian and FRIGATE_REVIEW_TEST_PYTHON set to
/var/tmp/security-quality.hhRMWk8t/python-review. Use one worker for
the bridge when running it separately. The full run includes this path.

../security-bank1.log passed 27 tests including 40 reference questions,
session expiry, changed camera access and conflicting late sensor readings.
../staff-conflict1.log reproduced mislabeled hourly evidence when either
gross or ticket count disagreed with the daily total. f5a61e344 withholds
the breakdown and requests reconciliation. A late bucket instead needs
coverage review. Restoring totals restores the same rows. ../staff-conflict2.log
passed 15 tests including 40 questions and expired commercial sessions.
Both banks used fixtures and deterministic reads. Selector tests use
doubles. No model was downloaded or invoked. The matrix has 948 unassessed
rows. No production or hardware acceptance is implied.

../build-full4.log passed with a chunk warning. ../nvr-full4.log is a strict
1,002-case run of df2758855 with the bridge. Keep its source and artifacts
stable. The first five unexpected failures include grid transitions and
a deliberate model-list 429. Investigate ../grid3.log on a separate
4186 preview. Check ../mypy-full3.log using the pinned OpenCV contrib
package mounted privately for type analysis. The headless package alone
lacked cv2.face. MYPYPATH incorrectly treated vendor code as project code
in the second attempt. Preserve all attempts and the single working CSV.

## History, selection and grid regression review

Continue the full owner.txt and PROMPT-AUDITORIA-INTEGRAL mandate. Only
codex/product-quality is writable. No push, deployment, camera, private
data, real model or scheduled work. Preserve the external lab logs.

- ../mypy-full3.log passed 516 source files with the private OpenCV contrib
  type mount. The earlier isolated Linux baseline in ../linux-full3.log
  reported 2,762 tests OK. ../integration2.log reported 462 OK with overlap.
- ../nvr-full4.log finished with 843 passes, 152 profile skips and seven
  failures. Four Live transitions involved camera frames, two cases used
  an intentional model-list 429 and mobile storage reached a missing mock.
  fefca0d2a waits for the measured grid. bdb28c335 scopes the expected
  response and provides synthetic admin storage. ../grid3.log passed 16
  with two skips, ../grid4.log passed 48 with six skips and the worktree
  rerun ../grid-final.log passed 21 with 17 profile skips. A full repeat
  is still required.
- e6f2b8de5 makes History actions operable with Shift+F10 and Enter or
  touch. The drawer has a title and deletion returns focus on cancellation.
  Viewer review retries require confirmation. The API owns authorization.
  ../history2.log passed four cases. ../history3.log passed 16 including
  exports. The synthetic timeline provides no playback quality evidence.
- a5c63d16c shares the request between ReviewCard and ReviewActionGroup.
  They used different criteria for the same POST. Both now require a true
  success flag, keep failed items available and stop duplicate submission
  in the mounted control. Only the submitted IDs leave the selection.
  A 15-second timeout does not cancel server work. Refresh before retrying.
  ../delete1.log passed six cases including 320 px and delayed responses.
  ../deletelint1.log found an unused import, fixed before deletelint2.log.
  test_post_reviews_delete_non_existent_id documents idempotent success.
  Do not infer physical removal from this response. Reverting the UI
  cannot restore video. No actual footage was used.
- The received tree contains all 15 commercial guides in mandate line 9
  and root AGENTS.md. No separately named final sensor transfer was found.
  Keep the guide check separate from functional acceptance. The two table
  markup rows remain in the matrix. 1,049 IDs include 942 unassessed.

../delete2.log passed all six cases with the revised success notice. Check
../linux-full4.log, ../integration3.log and ../mypy-full4.log for the
isolated snapshot updated with the three Python changes since d22cfe56e.
Run the full strict browser suite with the documented WSL review bridge.
Continue individual matrix review, storage failure tests and role flows.

## Historical settings comparison and question boundaries

Correction to the sensor inventory above. The first stage handoff
(continuation-pack/01-commercial-mobile-orders.md line 8) explicitly
identifies sensors/console.md and sensors/validation.md at 087b8671e.
Both match afcf97583 and 8ae001bc1. Simulated UI and isolated API evidence
remain separate. The guide lookup is resolved.

For each revision extract web/e2e/specs and web/e2e/scripts/lint-specs.mjs
with git archive into a separate empty directory. From that directory run
node web/e2e/scripts/lint-specs.mjs. Normalize separators and compare
multisets of relative paths and rules, retaining repeated diagnostics.
../spec-history-01 contains all five raw outputs. aa063a28d (48 files),
afcf97583 and 1347e593c (50 each) all exited 1 with identical multisets.
da5a31627 and 8ae001bc1 passed all 50 with the same checker. The worktree
also passed. Each stem below denotes web/e2e/specs/settings/<stem>.spec.ts.

| Stem | Missing mobile test | Fixed wait | Vacuous text length |
| --- | ---: | ---: | ---: |
| camera-detect-scene | 1 | 0 | 0 |
| camera-ffmpeg-streams | 1 | 0 | 0 |
| camera-live-streams | 1 | 0 | 0 |
| camera-live-transcode | 1 | 0 | 0 |
| detection-models | 1 | 0 | 0 |
| genai | 1 | 1 | 0 |
| go2rtc-streams | 1 | 0 | 0 |
| hwaccel-args | 1 | 0 | 0 |
| object-filters | 1 | 0 | 0 |
| runtime-overrides | 1 | 0 | 0 |
| section-reset | 1 | 0 | 0 |
| semantic-search | 1 | 1 | 0 |
| telemetry-analytics | 1 | 0 | 0 |
| ui-settings | 1 | 3 | 1 |

The prior transcode suite skipped all mobile tests. da5a31627 kept the
desktop-only limitation on two drag cases and enabled the other mobile
cases. Static lint does not demonstrate that touch drag works.

../linux-full4.log reported 2,763 tests OK in 435.1 seconds. Check skips
separately. ../selector-contract1.log passed all seven tests run with
../py/Scripts/python -u -m unittest -v commercial.tests.test_local_ai.
A loopback double cannot demonstrate real provider capabilities. Keep
real model validation blocked on explicit approval. The two assistants
retain separate identities, routes and authorities. Further cross-session
browser work is pending. Stable feat/security-automation-suite remains at
b0c13d07b994d188eb19862dfce6f49ee99b9a3b.

../build-full5.log passed TypeScript and Vite. ../nvr-full5.log started
1,008 strict tests with two workers and the Debian review bridge against
8ae001bc1. Preserve this web source and output during the run. Check
../integration3.log and ../mypy-full4.log before reporting their results.

## A05 sampled traffic and economic consistency

The previous integration run completed 463 tests OK in 100.488 seconds.
The watch setup exception uses labels=[1] in test_chat_stop_camera_watch.py
to check cleanup. Parity replaces fit with a mock. ../mypy-full4.log
reported no issues in 516 files and an unused frigate.http config section.
The Linux snapshot predates the following commercial-only changes.

- ../a05-mixed1.log reproduced a five-entry bucket and 11 dwell-only
  buckets producing 60 reported minutes. 198199e4c counts only intervals
  with a crossing for the sampled rate and includes crossing availability
  in the period match. An exit can support a zero entry count. This is
  activity evidence, never a claim of monitored uptime. All quality flags
  still apply. ../a05-mixed2.log passed all 23 Insights and spatial tests.
- ../a05-econ1.log reproduced misleading hourly results and a forecast on
  incomplete evidence. d04124f2c counts unsupported slots in the official
  report, staff questions and weekly entry forecast using one SQL predicate.
  Filtering rows would conceal duplicates. ../a05-econ2.log passed both
  failures. ../a05-econ3.log passed 26 tests in test_staff_chat,
  test_forecast and Sales.test_aggregate_coverage. No money or historical
  data changes. Hide traffic comparisons before reverting these commits.
- The offline spatial contract remains distinct from the time grid and
  pixel motion. Inspect ../a05-build1.log, ../a05-browser1.log and rates.png
  for the separate commercial interface changes. Continue monitoring
  ../nvr-full5.log. Both tests use synthetic evidence only. No push.

## A05 narrow screens, zone masks and A02 replay

69a1e7978 uses a fixed visual ceiling of 60 entries per sampled hour.
This is a presentation choice. A bar at 24 uses 40 percent and one at 72
fills the bar while preserving the value. No staffing limit is implied.
The initial change passed three profiles but inspection at 320 px showed
tightly packed columns. The revised layout keeps a table on wide screens
and pairs values with visible labels on narrow screens. Both versions
used a real temporary ASGI service, two sampled hours and one dwell-only
hour. The fixture uses relative timestamps so the displayed time can vary.

| 320 px profile | Intermediate scale change | Labeled values |
| --- | --- | --- |
| Desktop, light | [Before](visual/a05-1-desktop-320.png) | [After](visual/a05-2-desktop-320.png) |
| Mobile, dark | [Before](visual/a05-1-mobile-320.png) | [After](visual/a05-2-mobile-320.png) |

These pairs compare iterations on this laptop, not upstream Frigate.
Both commercial builds, locale checks, three browser cases in each run
and ../a05-lint1.log passed. Run the commercial Playwright test matching
'Insights uses a fixed' with COMMERCIAL_PYTHON set to the isolated Python.
For b2e42b94b use python -m unittest -v commercial.tests.test_spatial.
Five tests passed. project_zones accepts trusted disjoint cell sets and
an explicit exclusion mask for one scope. It rejects overlaps, invalid
indices and changed plans. It never combines camera sources. The offline
contract cannot prove geometry or sensor quality. No online ingestion.

../a05-econ3.log includes Weekly.test_independent_queue_replay. A wider
margin removed four false warnings per hour in the plateau fixture. It
lost the only peak on another trace. Identical totals can hide a swap of
detected peaks. The replay rejects that trial. Live warnings remain off.

Strict commercial mypy passed 88 files. Monitor ../commercial-after-a05.log
and ../nvr-full5.log. Case 781 in the latter reported four aborted requests
from the extra Review navigation. Inspect the isolated 4186 reproduction
in ../hist-seed1.log. Preserve the original web tree until the run ends.

## Review navigation, independent checkout and recovery

- ../nvr-full5.log finished in 23.4 minutes with 855 passed, 152 skipped
  and one failure out of 1,008. Case 781 reached the mobile failure notice
  and reopened the actions. The strict collector found four abandoned
  initial requests for review, review/summary, recordings/summary and
  preview. The setup navigated twice before those responses completed.
  d670c7dae seeds the selected profile on a one-use blank origin page.
  No application load or request exemption is needed for that step.
  ../hist-seed1.log passed 12 cases on isolated port 4186. The formatted
  worktree passed 16 in ../hist-seed2.log with two workers and two repeats
  of History event actions, delayed deletion and keyboard selection at
  320 px. ESLint and the 50-file checker passed. Repeat the full suite.
- ../commercial-after-a05.log reported 192 commercial tests OK in
  491.391 seconds before the optional import change. The 14 commercial
  migrations are unchanged relative to afcf97583. test_db upgrades
  synthetic copies from each prior revision twice and checks the restored
  organization. The order snapshot test captures an independent receipt,
  repeats the purchase key after migration and checks the change in the
  journal. The older copy restores to quarantine with the order expired
  and sales frozen. No operating database was used.
- ../standalone-optional1.log reproduced an import failure before checkout.
  The application factory required local_ai even with no selector.
  45dff2f3d moves runtime imports into the optional selector path. Fresh
  child process checkout blocks local_ai, frigate, cv2 and sensors.
  ../standalone-optional2.log passed four tests, including malformed
  selector fallback and cancellation. ../standalone-types1.log passed
  strict commercial mypy on 88 files. Retain local_ai.py in deployments
  using a planner. Restore that file before reverting this change.
- The working matrix preserves 1,050 IDs, including 892 unassessed,
  118 partial, 34 complete, four out of scope and two external. Recheck
  statuses against current data and keep compound tasks open.
- Review ../quality-ramp01 for the paired and mixed register runs at
  afcf97583 and 45dff2f3d. Both archives contain the same order_load.py.
  No performance conclusion until all four runs finish. Follow with
  the test_order_policy_scope_and_price_boundaries case under development.
  Keep commercial Python tests separate from latency measurements.

## Register load and scope precedence

e85ed73fb exercises the price boundary on a two-unit line. The business
cap rejects an amount one minor unit below the minimum. A tighter register
cap prevents claiming the order. Even a later relaxation needs a fresh
seller review. The old code cannot claim the new revision. See
../order-policy1.log and Orders.test_order_policy_scope_and_price_boundaries.

The [register comparison](register-comparison.md) records 45dff2f3d
against afcf97583. The first candidate mixed run failed with HTTP 503
DatabaseBusy during a 100-profile review. The initial paired candidate
passed the latency gates. Both post-resume mixed runs exceeded thresholds.
Keep all original attempts including ../quality-ramp01/trace1.log. In that
trace a system suspension affected the synthetic seed transaction. A later
review waited up to 578 ms to enter a write transaction, including setup.
The trace cannot locate the original timeout. Do not increase the one-second
writer deadline, discard observations, or activate the service.

Recheck the 50-lookups release path in commercial/sales_reports.py.
../ranking-page1.log showed 50 statements for 50 members. Check
../ranking-page2.log and ../ranking-benchmark1.log before deciding on
the batched implementation. The working matrix has 885 unassessed rows.

## Batched ranking release and follow-up load

baad2f556 replaces per-member release queries with indexed pair lookups.
The first IN approach regressed and was discarded. Four focused tests
passed in ../ranking-page3.log and mypy passed on 88 files. See
[register comparison](register-comparison.md) for both page sizes,
the new mixed and paired runs and connection setup costs. Both runs
completed without request errors but ranking still missed p95.
No rollout. Continue checking attribution, recovery and the strict NVR
suite in ../nvr-full6.log. Preserve prior attempts.

## Credit evidence and independent roles

37dce89a1 and 7ea0e6498 add commercial tests only. Repeat using the lab
interpreter with python -m unittest -v and these fully qualified cases.

- commercial.tests.test_orders.CreditAllocation
- commercial.tests.test_orders.Orders.test_unassigned_credit_and_independent_correction
- commercial.tests.test_orders.Orders.test_creator_is_not_the_credited_seller
- commercial.tests.test_orders.Orders.test_pos

The allocation check uses 103 amounts times three weight vectors (two,
three and eight participants), forward and reversed. It verifies conservation,
error below one minor unit per participant and stable ties. The first
correction fixture supplied a reason outside the enum and got HTTP 422
(../credit1.log). With a valid reason both checks passed (../credit2.log).
A pending sale kept the original evidence, identified the reviewer, left
the review queue and allowed acceptance by the new participant.

../posbound1.log and ../posbound2.log preserve both POS attempts. In
the final run, an exact mapping time qualified. Earlier and future sales,
missing time or identity, unknown, remapped and deactivated staff each
produced an empty allocation with pending credit. A distinct presale
creator could not read the credited seller's history before being included.
A separate cashier converted the order. The credited participant disputed
it and a fourth account corrected it, requiring new responses. Both
tests passed. Prior integration evidence for shared and collective sales,
half-cent rounding, partial returns and symbolic opt-out comes from
../commercial-after-a05.log. Repeat the whole suite after these additions.

The matrix now has 870 unassessed entries. Keep browser and import
provenance checks distinct from these synthetic API results. The NVR
strict browser run is in ../nvr-full6.log after a successful build.

## Main PC transfer requested by the owner

Start with [Antigravity handoff](ANTIGRAVITY.md). d94dd33ae adds optional
offline QR decoding to the mobile seller and cashier journey. qr1.log
timed out after decoding. qr2.log passed in 36.5 seconds, including
the lost acknowledgment and reload. qr3.log passed manual entry and
verified the cleared input. qr4.log timed out with a null decoder status.
No longer assume reliable cold starts. All attempts used the original
45-second browser timeout.

draft1.log reproduced product code A becoming empty when Refresh remounted
the unsaved editor. eee1eb810 disables Refresh and credit decisions while
editing, explains the timer in both languages and tests two lines and
recovery. Locale check and both production bundles passed. draft2.log
passed the mobile manual journey in 24.3 seconds. Verify the final QR
variant, expiry, logout, credit actions and all profiles on the main PC.
Reverting eee1eb810 would restore the draft loss. No schema change.
The owner requested a push and transfer now, before full validation.
No other writer should continue on the laptop.

## Main PC continuation and comprehensive audit (December 22, 2026)

Host: Windows 11 x64, AMD Ryzen 5 7600X (6c/12t), 15.16 GiB RAM, RTX 4060,
Node v24.16.0, isolated Python 3.11.18 venv (`D:\proyectos\.quality-lab\py311`),
Docker Desktop (offline image `security-local-frigate:latest`). Stable branch
`feat/security-automation-suite` remains untouched at
`b0c13d07b994d188eb19862dfce6f49ee99b9a3b`; original baseline verified at
`aa063a28da370fd4ef6951ed36f22256fec2be2a`; received handoff HEAD `b8600e19d`.
No `git push`, no external messages, no real cameras or private data, and user
Docker containers left untouched.

### Implemented fixes and verified evidence (b8600e19d..55d9fdfb7)

1. `c1ec25a5f`: Restored flow `"coverage"` warning in `commercial/staff_chat.py`
   when day data is incomplete (regressed by `f5a61e344`); added two tests in
   `commercial/tests/test_staff_chat.py` (15/15 unit + 3/3 Playwright OK).
2. `c3a56c675`: Added `"ready"` handshake in `commercial/web/e2e/bridge.py` and
   non-poisoning promise queues in `admin.spec.ts` and `portal.spec.ts`.
3. `69cb1930a`: Fixed mobile `Orders.tsx` credit gating after reassignment,
   15-minute draft expiry status notice and focus restoration, `break-words`
   prose wrapping, order/POS provenance display, and upgraded `<QRCodeSVG>` to
   `208x208` level M margin 4 (fixing real OpenCV `QRCodeDetector` failure on
   mobile dark HC); added SKU pattern/trimming in `OrderForms.tsx` and full
   Playwright regression coverage (75/75 `commercial/web` tests OK).
4. `cc758fd49`: Unified NVR SWR `/api/profile` key (`"profile"`) and gated
   unauthenticated chrome mounting in `web/src/App.tsx`, eliminating strict-mode
   `net::ERR_ABORTED` on login redirect (`auth.spec.ts` + `error-collector`
   215/215 passed across 5 repeats; `detection-models.spec.ts` 3/3 passed).
5. `5fa25da55`: Moved read-only `orders`/`campaigns` list routes off the SQLite
   writer lock, streamlined `sales.read` release re-authorization, and narrowed
   single-interval `campaign_rules.py` seeks while preserving 512-row gen-0
   batching. Symmetric desktop `order_load` (`afcf97583` vs `5fa25da55`, 0
   errors, `_BUSY_SECONDS=1.0`, `synchronous=FULL`) passed all paired and mixed
   gates (10k mixed p95/p99: purchase 30.92/34.61 ms, list 30.27/36.11 ms,
   ranking 75.27/88.64 ms, review 111.97/124.75 ms, peak_wset 100.7 MiB). All
   13 subsystem benchmarks plus offline Docker `sensors.console_benchmark` and
   `frigate.test.adaptive_media_probe` (0.0096s max lag, 174.2 MiB RSS) ran
   cleanly; see [register-comparison.md](register-comparison.md).
6. `3a7eed6bc`: Upgraded `commercial/web` WCAG 2.2 AA contrast, uniform form
   control borders/padding (`textarea`, `select`, `Team.tsx` `<Input>`),
   `forced-colors` button/panel borders, `prefers-reduced-motion`, and keyboard
   scroll on `SalesReports.tsx` (`tabIndex=0`).
7. `55d9fdfb7`: Upgraded NVR `theme-default.css` and `theme-high-contrast.css`
   WCAG 2.2 AA contrast tokens, styled `ReviewLab.tsx` `<select>` controls,
   added `tabIndex=0` keyboard scroll to `Sensors.tsx` open incidents, and added
   `crypto.getRandomValues` UUIDv4 fallback in `SecurityChat.tsx` for HTTP LAN
   deployments. Captured and personally inspected 15 before/after PNGs under
   `visual/`; targeted NVR strict Playwright (`sensors`, `chat`, `review-lab`
   with offline Linux ASGI) passed 41/41 (1 desktop-only skip).

### Matrix, inventories, and documentation completion

- `matrix.csv`: all 1,050 rows individually evaluated with zero `unassessed`
  entries (`691 complete`, `269 partial`, `80 out of scope`, `10 externally blocked`).
- `modules.csv`: regenerated at `55d9fdfb7` across 619 Python files; AST audit
  confirms 0 cross-domain leaks and 0 circular imports.
- `inventory.csv`: preserved all 356 historical rows (`aa063a28d`, `b0c13d07b`,
  `afcf97583`) and appended 166 candidate rows at `55d9fdfb7`.
- `product-quality.md` and `register-comparison.md` updated with complete
  desktop benchmarks, visual before/after evidence, quick role manuals,
  rollback procedures, and independent decisions: Laboratory APPROVED, Pilot
  HOLD (conditional), Production NOT APPROVED (HOLD).
- Next: commit Step 6 documentation updates and run Step 7 final serial
  revalidation across all suites on the committed final candidate.

### Final serial revalidation (runtime HEAD 76b4401fd)

Final serial validation uncovered and closed two additional NVR frontend races
before sealing the candidate:

- `4a5122486`: Mounted NVR chrome (`Sidebar`, `Statusbar`, `CommandMenu`,
  `Bottombar`) and `#pageRoot` atomically only after `AuthProvider` settles
  (redirecting unauthenticated sessions to `/login` without mounting child
  routes), disabled `shouldRetryOnError` on `AuthProvider` `"profile"`, and set
  `revalidateIfStale: false, revalidateOnFocus: false` in `AccountSettings.tsx`
  and `GeneralSettings.tsx`. Resolved 14 strict-mode failures observed during
  the first full 1,010-test NVR run (`auth.spec.ts` profile abort + 12
  `command-menu`/`RestartDialog` early-mount races).
- `76b4401fd`: Switched `SecurityChat.tsx` thread updates (`ask`, rename, new,
  delete) to functional `setThreads((old) => ...)` updaters and guarded the
  post-reply `requestAnimationFrame` focus restoration so it never steals focus
  from `Chat name` or other focused controls. Resolved the final 1/1,010 race
  failure (`chat.spec.ts:597`, verified 30/30 on 5x repeats).

Preserved prior attempts during Step 7:

- First `commercial/web` Playwright run after harness server restart timed out
  on test 1 cold Chromium screenshot (`74/75`); immediate clean repeat passed
  `75/75` (test 1 in 3.4 s).
- First full strict NVR Playwright run at `86831d2d8` produced 14 failures
  (fixed in `4a5122486`); second run at `4a5122486` produced 1 failure (fixed
  in `76b4401fd`); third run at `76b4401fd` passed with zero failures.

Final verified results (all run serially, zero relaxed gates):

- `python testing-scripts/check_continuation.py`: PASS (12 normalized match + 1 identical digest).
- `ruff check` and `ruff format --check` (`commercial sensors frigate local_ai.py`): PASS (621 files formatted, 0 errors).
- `mypy --strict --follow-imports=silent commercial sensors local_ai.py`: PASS (102 source files, 0 issues).
- `unittest discover -s sensors -t .`: **22/22 OK** (2.7 s).
- `unittest discover -s commercial/tests`: **200/200 OK** (120.7 s; Staff bank 40: 13.57 / 19.02 / 23.04 ms).
- `commercial.deployment.package` + `zipfile -t` + `rehearse.py` (`COMMERCIAL_PREVIOUS=afcf97583`): **2/2 OK** (1.04 s; ZIP SHA-256 `d58d41d4bc35faadc903f0579f2a63adc261fee7849221ef81d1b37bf27ec4e8`, 937,309 bytes; DB 1,036,288 bytes, backup 31 ms, restore 15 ms, schema 14, `sales_freeze=1`, `sessions=0`).
- Clean-archive `order_load` (paired + mixed, 100 / 1,000 / 10,000 profiles, 0 errors): 10k paired `purchase 12.94/20.66/23.67`, `list 7.49/12.17/24.56`, `ranking 46.09/60.91/64.68`, `review 82.25/97.72/135.27 ms` (peak 101.7 MiB); 10k mixed `purchase 21.86/37.22/42.27`, `list 14.22/27.51/46.35`, `ranking 41.69/79.56/90.59`, `review 86.16/107.01/112.91 ms` (peak 101.2 MiB).
- Offline Linux Docker (`security-local-frigate:latest`, `--network none --cpus 2 --memory 3g --tmpfs /tmp:size=1024m,exec`):
  - `generate_api_auth_spec.py --check`: PASS (`docs/static/frigate-api.yaml is up to date`).
  - `generate_config_translations.py`: PASS (`global.json` and `cameras.json` byte-identical after LF normalization).
  - 30-module integration suite: **463/463 OK** (22.6 s).
  - Full `python3 -u -m frigate.test -j 1`: **12/12 groups, 2,763/2,763 OK** (142.3 s).
- `commercial/web` (`i18n:check`, `lint`, `build`, `playwright test --workers=1` with real OpenCV `ORDER_QR_PYTHON`): **75/75 passed** (0 failed, 0 skipped, 5.0 m).
- `web` (`i18n:extract:ci` 2,682 keys 0 diff, `e2e:lint` 50 specs OK, `e2e:build`, full strict Playwright `E2E_STRICT_ERRORS=1` with offline Linux ASGI `FRIGATE_REVIEW_TEST_IMAGE=security-local-frigate:latest`): **858 passed, 152 skipped (desktop-only on mobile project), 0 failed** (6.9 m).
- Temporary staging directories retired; repository clean; `feat/security-automation-suite` untouched at `b0c13d07b994d188eb19862dfce6f49ee99b9a3b`; no `git push` performed.
- Independent decisions: Laboratory **APPROVED**; Pilot **HOLD (conditional)**; Production **NOT APPROVED (HOLD)**.
