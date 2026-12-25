# Frigate sensor console

This fork adds an optional local console. The standalone [lab](README.md),
[capability catalog](profiles.md) and [earlier evidence](validation.md) remain
usable without a running NVR. All installation examples are synthetic. The
monitor accepts normalized input but has no verified panel driver. Keep the
certified local alarm independent of Frigate and its network.

## Choose a configuration

* Cameras only. Keep existing Frigate settings and leave
  `FRIGATE_SENSOR_BRIDGE` unset. Existing camera alerts can stay enabled.
  No sensor manifest, database, timed work, new process, listener, broker,
  subscriber, hardware or browser polling is required. The built image includes
  Python source and API definitions. The page is lazy loaded.
* Simulation. In a disposable test configuration, use built-in authentication,
  set `security_alerts.enabled: true` and `security_alerts.dry_run: true`
  and leave outbound channels unconfigured. Copy [example.json](example.json)
  to `sensors.json` beside the security alert database (normally in
  `/config`). Replace the example account keys with enrolled test usernames.
  Set the Frigate process environment variable `FRIGATE_SENSOR_BRIDGE=1`
  before startup. Use a build containing both the Python and web changes.
  No settings are changed automatically. The manifest is private to the
  service account and loads once at startup.
* Monitor rehearsal. Use a different installation ID, set mode to
  `monitor`, set the view device gateway to `nvr`, and add
  `"cameras":{"front":"view"}` and the user mapping `"panel":"gateway"`.
  Use only a synthetic camera named front and a fictional panel account.
  For sensor-only monitoring remove the view device and omit cameras.
  The test in [test_sensor_console.py](../frigate/test/test_sensor_console.py)
  builds this second organization in memory. Run that test for a rehearsal
  without starting Frigate or exposing any port.

## Data path and boundaries

```mermaid
flowchart LR
  Panel[Enrolled gateway] -->|Signal v1| API
  Browser -->|Named Frigate session| API
  API -->|Installation ACL and camera checks| Station
  Motion[Configured camera motion] -->|Bounded queue| Station
  Station --> Lab --> SQLite
  SQLite --> Router --> IncidentRepository
  IncidentRepository --> Preview[Local preview jobs only]
  Camera --> Recording
  Panel --> Independent[Independent local alarm]
```

The existing dispatcher still handles video and ordinary camera alerts.
Only ON and OFF motion edges enter the bridge, without retained publications.
There are no new WebSocket topics. The worker consumes up to 32 edges per
pass, then services each installation's preview timers. A full 256-entry
memory queue drops new edges and increments the loss counter. A shutdown
can lose uncommitted edges. No frame, person label, identity, biometric
data or commercial record enters this path. A motion reference is a local
reading ID and timestamp, never proof of a person or a playable recording.

Use one trusted Frigate process and administrator domain. Stores and locks
are separate per installation. This does not isolate hostile OS administrators
or provide multi-tenant hosting. The manifest allows up to eight installations,
64 devices and 120 usernames per installation, with one mapping per camera.
A binding records mode and camera mapping to prevent reusing history under
a different camera authorization scope. An invalid manifest disables the
bridge and logs an error class. Ordinary alert processing continues.
Never reuse installation, device or user IDs for a new principal.

Use only Frigate's authenticated TLS entry point with trusted identity
headers, CSRF handling and isolated internal ports. Never expose FastAPI
directly. The sensor router requires a named user with authentication
enabled, a registered Frigate role and a site assignment. Even admins need
an assignment. Human readers must have Frigate access to every camera
mapped to the installation on each request. A site is the smallest human
permission boundary. Split areas into different installations when access
differs. The five-second page refresh is scoped to the mounted console.
Review account expiry and revoke active sessions when removing access.
Update the private manifest and restart to change assignments. Internal
short-lived lab grants are created in process and never returned to browsers.

| Manifest role | Operations |
| --- | --- |
| installer | Device status, simulation exercises |
| operator, supervisor | Status, timeline, history, motion references, exercises, assignment, acknowledgment, escalation, coded closure |
| auditor, owner | Read status and history, export the latest 200 readings with audit |
| gateway | Submit only to its registered monitor devices |

For gateways require a dedicated identity per installation and restrict
its entry point to the readings route. The manifest does not remove
ordinary Frigate permissions. Independent machine credential provisioning,
session rotation and enforcement of an ingress allowlist remain deployment
gates. Never store passwords in the manifest. Do not grant a gateway an
admin session.

## Rehearse a shift

Open Sensors from the settings menu or visit `/sensors`. Check the
organization, location, installation, mode and role before acting. A blank
device has no observation. Recent telemetry does not establish equipment
health. A stale motion edge has unknown availability. Check camera health
and recording continuity separately. Loss counters are process-local.

1. In simulation, open entrance. Inspect the cause and lack of motion.
   Trigger view activity within ten seconds. Check the references and rule
   revision in history. Repeat in reverse order with a fresh incident.
2. Assign to a registered operator, escalate before acknowledgment, then
   acknowledge. Closure requires inspected, false alarm or transferred.
   Preview jobs and human decisions have separate states. Sent means
   processed locally. There is no delivery to an external recipient.
3. Try smoke alarm without video. Check the critical priority. Use a
   normal battery exercise to compare readings. Filter by zone. The open
   list shows up to 201 incidents and warns at the limit. Recent activity
   and audited JSON export cover up to 200 readings across the site before
   filtering. Protect downloaded files and delete per the approved policy.
4. In monitor mode the exercise route is denied. A gateway submits
   `POST /api/sensor-console/west/readings` with the following example body.
   Replace the synthetic timestamp with the fixture clock. Use a fresh
   event ID and increasing epoch/sequence for each new observation.
   Repeat exactly the same body after uncertain receipt. Mark retained
   input with `?retained=true`. Never send customer or access identifiers.

```json
{"version":1,"device":"entrance","event":"open1","capability":"contact","epoch":1,"sequence":1,"utc":1700000000,"quality":"synced","state":"open"}
```

The gateway comes from authentication. Site, partition and zone come from
the registry. The gateway cannot submit motion for an NVR device. The
normalizer enforces the lab's strict schema, 2048-byte normalized frame
and 64 submissions per source second. Set an upstream HTTP body and rate
limit before field use. FastAPI parses JSON before normalization.
Use the optional installation `rules` object following Rulebook in
[contract.py](contract.py). Assign a new version to changed content.
Restore an old version only with identical policy content. Keep schedules
offline. Existing camera security channels retain their own configuration.

## Recovery and rollback

The first opt-in start creates schema v1 files named
`simulation-<installation>.db` or `monitor-<installation>.db`. No migration
of the camera, alert or commercial database is needed. Keep a separate
storage budget for the 32768-page cap per store (128 MiB with 4 KiB pages),
WAL, backups and free disk reserve. No automatic archival exists.
If storage fails, treat coverage as incomplete. Keep the independent alarm
active, check free space, preserve evidence, reconcile the gateway sequence
and inspect pending work before resuming. Do not erase the journal.

Stop the writer in an authorized maintenance window. Preserve the manifest
and use a consistent SQLite backup including committed WAL content.
For an offline rehearsal use the following with private paths and a fresh
destination. Verify the site and mode against the saved manifest.

```python
import sqlite3
from contextlib import closing
from pathlib import Path
from sensors.contract import Site
from sensors.storage import copy_database, restore

site = Site(organization="demo", location="shop", installation="lab")
with closing(
    sqlite3.connect(Path("simulation-lab.db").resolve().as_uri() + "?mode=ro", uri=True)
) as db:
    copy_database(db, Path("snapshot.db"))
restore(Path("snapshot.db"), Path("recovered/simulation-lab.db"), site)
```

Create the private recovered directory first. Start against the recovered
copy only after review. Restored incidents are frozen, grants revoked,
pending jobs held uncertain and unrouted historical observations quarantined.
The console reports the hold. Reconcile missing events independently.
Do not copy a standalone lab database into the bridge. For rollback unset
the bridge flag, retain the files offline and restore the earlier UI and
backend together. Revert camera alert settings only if changed for the
rehearsal. Never reset a preexisting camera alert database.

## Validation record

Base 9700c0dd2 on the local continuation branch. Windows used Python
3.11 and the existing isolated lab dependencies. Linux used the cached
Frigate aa063a2 image, Python 3, no networking, no NVR entry point and
a private 128 MiB tmpfs. Use a generated local frigate/version.py as in
the development image. Run from the repository root.

```sh
python -m unittest sensors.test_lab sensors.test_bridge
python -m unittest discover -s frigate/test -p test_security_alerts.py
python -m unittest discover -s frigate/test -p test_sensor_console.py
python -m unittest discover -s commercial/tests
python generate_api_auth_spec.py --check
python -m ruff check sensors frigate/api/sensor_console.py frigate/test/test_sensor_console.py
python -m mypy --strict --follow-imports=silent sensors
cd web
npm ci
npm run i18n:extract:ci
npm run e2e:build
npx playwright install chromium --only-shell
npx playwright test --config e2e/playwright.config.ts e2e/specs/sensors.spec.ts
```

| Scope | Result | Limitation |
| --- | --- | --- |
| Existing lab, camera alerts, commercial regressions | 18, 33 and 117 passed respectively on Windows and Linux | Commercial Linux setup initially failed 67 cases because 256 MiB tmpfs could not satisfy its free-space reserve. All passed at 512 MiB with unchanged checks. |
| Bridge | Two portable tests passed on Windows, including all 45 capabilities and rejection of shared gateway identities | Only the synthetic JSON adapter was exercised. |
| API | Six Linux tests passed with real FastAPI routes, communicator, policy and temporary SQLite files | TestClient supplies proxy headers. No live proxy, TLS or JWT lifecycle test. Native Windows import stops at the Linux resource module. |
| Recovery | Backup, fresh restore, frozen decisions, preview quarantine and camera rebinding rejection exercised | No physical power interruption or customer recovery objective measured. |
| Browser | Four Chromium tests passed, desktop and mobile for simulation and monitor/auditor restrictions | API responses mocked. Browser revision 1255 was installed in a temporary directory after a missing executable failure. No tablet, assistive technology or field usability sign-off. |
| Build and quality | TypeScript and Vite E2E production build passed. Sensor page 8.11 kB, 2.79 kB gzip. Translation extraction, OpenAPI generation and check, Ruff and focused mypy passed. | Existing large bundle warnings. Repository lint reports 20 E2E violations in unchanged settings specs. No full NVR image build or complete repository test suite. |

The read-only monitor and simulated preview are a development boundary.
Before customer use, validate gateway isolation and revocation end to end,
review retention and applicable requirements, test the chosen hardware and
firmware, evaluate nuisance alarms against independent ground truth and
verify the complete recording pipeline under sustained load. The earlier
[desktop discontinuities](../docs/commercial-platform/desktop-rtx4060.md)
remain open. This work does not establish camera capacity, recording
continuity, field sensitivity, emergency response or vendor compatibility.

## Paired microbenchmark

Run `python -m sensors.console_benchmark off` and then
`python -m sensors.console_benchmark on` in separate Linux test containers
with two CPUs, 1 GiB RAM and the same 128 MiB tmpfs. The predeclared
local status target was p95 below 250 ms. Both runs initialize the test
fixture, then use fresh measurement directories. The camera alert
communicator processes 200 alternating synthetic motion edges one
logical second apart. The enabled run also drains the bridge synchronously
after each edge. Measurements exclude container startup, network, video
decode and background scheduling. Percentiles use nearest rank.

| Measurement | Bridge off | Bridge on |
| --- | ---: | ---: |
| Process CPU seconds for 200 edges | 0.00334 | 0.06854 |
| Peak process RSS before status queries, KiB | 170656 | 169512 |
| Database files including WAL and shared memory, bytes | 144016 | 4929000 |
| Edge p50 / p95 / p99, ms | 0.012 / 0.054 / 0.074 | 0.300 / 0.689 / 1.021 |
| 100 TestClient status reads p50 / p95 / p99, ms | unavailable | 5.256 / 7.185 / 9.310 |

The local p95 target passed. All 200 readings were present and the
monitor loss counters were empty. The CPU delta includes correlation,
storage and preview processing. Peak RSS includes fixture initialization
and varies between processes. It cannot establish a memory saving.
File sizes measure occupied space, not physical write traffic. Docker
Desktop temporarily stopped answering during verification. After it
recovered, all eight combined Linux bridge and API tests passed in 0.773 s.
No image was built, published or deployed.
