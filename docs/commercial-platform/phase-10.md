# Phase 10 | Local camera and usability checks

The owner authorized local camera diagnostics, Docker, synthetic users,
usability changes and a separate read-only review. The baseline was
1707ab193 on codex/phase-06-synthetic. Work is local to
codex/phase-10-camera-readiness. No Frigate sources, security alerts,
database schema, package locks or production settings changed.

## Walkthrough

Use the dedicated Python and Node environments in the
[reproduction guide](phase-02.md#reproduction). Prepare Chromium and build
both bundles first. Run the following in PowerShell from the repository
root with the commercial test environment active.

```powershell
$env:COMMERCIAL_PYTHON = (Get-Command python).Source
$env:COMMERCIAL_WALKTHROUGH = "1"
$env:COMMERCIAL_INTERACTIVE = "1"
Set-Location commercial/web
node node_modules/@playwright/test/cli.js test --project=desktop --workers=1 --headed --grep "local synthetic walkthrough"
```

Wait for the Spanish Insights heading before interacting. The browser
starts in English to run the fixture. It creates a synthetic business,
Centro branch, register, installation, alias, open shift and one anonymous
125.50 sale. Historical entries are seeded. No live camera is connected.
Select the branch and register in Sales to explore the open shift, receipts,
reports and Team. Never enter real customer, employee or payment details.
This is a temporary owner session in an isolated browser. Closing it
discards the database. Native confirmation prompts may be dismissed by
the test runner. Reopen a fresh session to start over. Omit the interactive
flag and --headed for a repeatable smoke test. Both flags are optional
and absent during normal test discovery. The portal uses a separate
disposable fixture in e2e/portal.spec.ts.

## Interface and regression

An independent read-only review identified six usability problems.
Commit d348c9908 implements the changes. Commit d3a410e88 includes the
walkthrough and regression coverage.

- Staff navigation now has visible section names. Smaller screens use
  an expandable menu with Escape and focus return. Selecting a section
  focuses the heading. The old icon-only layout and an intermediate
  horizontally clipped layout were both reviewed in browser captures.
- Returning from purchase review preserves quantities, payment split,
  amount and receipt within the mounted form. A code is cleared after
  submission. After two minutes the cashier receives a message and focus
  returns to the scanner. Explicit reset, leaving checkout and reload
  discard the draft. Uncertain committed operations still use the existing
  receipt and retry workflow.
- Access confirmation identifies grant or revocation, operator and branch.
- The portal focuses the QR heading with validity instructions and applies
  the saved language at login and session restoration. Temporary language
  switching does not save a preference. A fresh synthetic membership in
  the browser fixture receives 51 test adjustments for real page traversal.
  The three pagers have distinct group names and independent cursor stacks
  for registers, point history and purchases. Refresh resets the stacks.
- Initial portal tests exposed a language reset. A later navigation test
  incorrectly expected a protected heading after a simulated 401. The
  corrected scenario still requires sign-in and removal of prior data.

## Isolated Linux and video exercises

Docker Desktop ran the existing local image
`ghcr.io/blakeblackshear/frigate:aa063a2` without pulling, networking,
published ports, host camera mounts or an NVR service. Containers were
temporary with read-only root, dropped capabilities, no new privileges,
one CPU and temporary writable scratch. Linux unittest runs used the
checkout's frigate directory mounted read-only. No real configuration or
recording path was mounted. Hardware acceleration was unavailable there.

Python 3.11.2 passed two groups of 199 and 300 tests respectively. Use
`python3 -B -m unittest` with each module prefixed by `frigate.test.test_`.
The first group included the following modules.

security_alerts, motion_detector, video, ws_auth, ws_origin, ws_outbound_filter, ws_send_queue, output_ws_auth.

The second group included the following modules.

birdseye, camera_config_updater, camera_lifecycle, camera_maintainer, camera_watchdog, detection_runners, detections_updater, detector_restart, dispatcher_recordings_insert, events_should_update_db, ffmpeg_path_resolution, ffmpeg_presets, ffmpeg_progress, go2rtc_exec_config, motion_search_batch, motion_search_decode, motion_search_spatial, norfair_tracker_deregister, norfair_tracker_modes, record_cleanup_reviews, record_cleanup_sub, record_retention, record_sub_maintainer, recording_coverage, skipped_detections, tracked_object_zones.

Two concurrent synthetic 640 by 480 H.264 clips used FFmpeg 7.0,
15 frames/s, 300 frames each and OpenCV 4.11.0. White geometric figures
followed repeating ABBA and BAAB cycles at one zone sample per second.
Each stream used a distinct entrance with opposite orientation. Generation,
encoding and decoding completed in 3.52 seconds on one CPU with a
768 MiB memory limit. Both decoded 300 frames. One sample per second
provided the zone sequence. The host converted those sequences into
synthetic person observations with one track per four-second cycle.
The commercial Insights engine recorded five entries, five exits and
five visits at each entrance. This tested zone processing with known
tracks. It does not establish detector precision, MQTT delivery, sustained
recording, latency on live cameras or physical counting accuracy.

## Final validation

110 commercial unittest cases passed in 172.789 seconds. Both production
builds, TypeScript, Ruff check and format, strict mypy, dependency checks,
locale parity, ESLint and Prettier passed. The final Chromium run passed
51 cases in 3.7 minutes across desktop, tablet and mobile using the
in-process bridges. A separate desktop walkthrough smoke test passed in
15.8 seconds. A visible Spanish walkthrough was also opened. The portal
fixture verified keyboard focus on the QR, language persistence and
forward, previous and first page controls on point history. The initial run covered point history pagination only. See the
follow-up below for register and purchase coverage. No screen reader, physical mobile device, contrast certification
or user acceptance claim follows from these checks.

## Physical checks and recovery

Windows reported HD WebCam present and healthy. The USB Camera entry
was present only in device history (CM_PROB_PHANTOM). An interactive
browser diagnostic was opened locally after automatic review rejected
a combined background start and capture attempt. It requires a visible
button press and browser permission. No hardware frame counts were
received. This remains an open gate.

1. Connect the USB camera directly. In PowerShell run
   `Get-PnpDevice -PresentOnly -Class Camera` and verify two healthy
   devices. Close any application holding an exclusive device handle.
2. Point both cameras at test objects, away from people. Open the local
   diagnostic, request a test and grant video permission only. Inspect
   ten seconds of frame counts, dimensions and rates for both streams.
   Stop the test or close the page to release devices. No microphone,
   still image, streaming service or recording is required.
3. A USB test alone does not connect a camera to Frigate. Before field
   use validate authorized input streams, host device mapping, sustained
   recording continuity, MQTT, dropped frames, hardware acceleration,
   camera loss and recovery, resource isolation and reference counts.
   Keep the security installation separate and biometrics disabled.
   Require policy reviews and pilot authorization before real operations.
4. The desktop shortcuts are laptop-local conveniences outside Git.
   The diagnostic file runs locally. The demo shortcut depends on the
   installed interpreter, Node runtime, local builds and checkout path.
   Recreate the demo from the instructions above if those paths change.
   Close the demo to discard its session. For rollback rebuild both
   bundles from 1707ab193 with matching commercial code. No migration
   or change to the stable branch is involved.

## Follow-up on the six usability findings

The baseline a94b599b4 already kept the draft in its mounted form, cleared
the scanned code, distinguished the two permission changes, focused the
QR heading, restored profile language and kept separate cursor stacks.
The follow-up keeps those behaviors and adds the following checks.

- Exercise the two-minute deadline with a two-unit item, split tender,
  receipt reference and amount. Require a blank, focused scanner and a
  successful second scan. Separately cancel review and verify the split
  and reference remain editable.
- Grant and revoke the synthetic operator's access and inspect both
  confirmation messages for action, user and Centro branch.
- Check focus for both identification and approval codes. The heading
  includes the two-minute validity text and is a polite live region.
  Browser checks do not establish speech output on a real screen reader.
- Smaller screens expose authorized Insights, Customers and Sales
  shortcuts plus More. More lists secondary sections and supports Escape.
  With all shortcuts disabled the control retains the Menu label.
- Include the listing name in each paging button's accessible name.
  Exercise next, previous and first for registers, points and purchases.
  The disposable bridge seeds listing rows for 26 sales and 26 additional
  registers alongside the 51 adjustments. These are test projections
  only and must never be used for reconciliation or accounting evidence.
- Verify the saved Spanish preference across reload and sign-in after
  temporarily switching to English. Keep both language catalogs aligned.

All 15 focused Playwright cases passed in 3.4 minutes across desktop,
tablet and mobile using the production bundles and disposable bridge.
The build, TypeScript, lint, formatting, translation checks and strict
type check for the Python fixture passed. This follow-up ran five
scenarios per viewport. The full 51-case run predates this follow-up.
