# Offline security sensor lab

Camera-only operation stays available. Run Frigate as usual. No panel,
sensor module, commercial account, extra broker or configuration change
is required. The [Frigate console](console.md) is a separate opt-in path.
The standalone exercises below have no startup hook. Their inputs
are fictional. No command, live collection, real notification, service
installation, legal approval or vendor certification is provided.

[Profiles and materials](profiles.md) | [Validation and release gates](validation.md)

## Start and stop

Use this fork at the recorded revision, Python 3.11, Pydantic 2, ruamel.yaml
and IANA time zone data (tzdata on Windows). Run from the repository root.
The examples allocate temporary files and close them on exit. Never
point this code at production storage. The optional measurement also
needs psutil, FFmpeg with libx264 and FFprobe on PATH.

```sh
python -m sensors.simulator
python -m unittest -v sensors.test_lab
python -m sensors.quality
python -m sensors.benchmark
```

The demo prints synthetic IDs, timelines and preview outcomes. A pending
result means the simulated transport failed. A sent result records a
successful simulation only. There are no external recipients. Stop the
process to stop observation. Existing Frigate video, recording, detection,
alarm automation and any independent panel continue on their own.

## Architecture and trust

```mermaid
flowchart LR
  subgraph Untrusted_fixture
    Panel --> Broker
    Video --> Broker
  end
  subgraph Trusted_local_process
    Broker -->|token and exact topic| Registry
    Registry -->|approved profile| Adapter
    Adapter -->|Signal v1| Readings
    Readings --> Router
    Router --> IncidentRepository
    Operator -->|scoped grant| Lab
    Lab --> IncidentRepository
    IncidentRepository --> Preview
    Preview --> Journal
  end
  subgraph Independent
    Camera --> Frigate
    PhysicalPanel --> LocalAlarm
  end
```

Use one process, writer, file and private directory per organization,
location and installation. Python callers, the registry, adapters, file
owner and clock are trusted. Role checks protect operations at the lab
boundary. They cannot sandbox code in the same interpreter or prevent an
OS administrator reading SQLite. No network listener, asynchronous loop,
background timer, MQTT subscription, browser, WebSocket, commercial
database or media path exists in the standalone lab.

```mermaid
sequenceDiagram
  participant P as Panel or video fixture
  participant L as Lab
  participant D as Dedicated SQLite
  participant R as IncidentRepository
  P->>L: Bounded message
  L->>D: Check grant, profile, quota and stable key
  L->>D: Commit reading, current cursor, audit and routing intent
  L->>R: Match nearby case or detect once
  R->>D: Persist detecting case and verification job
  L->>D: Commit evidence, preview, transitions and routed marker
  L-->>P: Verdict
  L->>R: Tick, claim and finish preview
  Note over L,R: Human acknowledgment and closure are separate
```

### Integration inventory

| Source in this fork | Decision and regression |
| --- | --- |
| frigate/app.py, config/config.py, comms/dispatcher.py | Leave opt-in startup and synchronous fan-out untouched. No lab I/O runs on the publisher. |
| frigate/security_alerts/service.py | publish accepts events, tracked_object_update and selected motion, yell, shatter and glass suffixes. consume evaluates policy outside dispatch. Arbitrary sensor topics cannot create cases there. |
| frigate/comms/mqtt.py, ws.py | Disconnected non-retained messages can disappear. The WebSocket classifier rejects unknown topics. No internal topics or synthetic person events are published. |
| frigate/api/security_alerts.py | Named administrator dependency restricts existing mode, health, audit, list, detail, action and notification-test operations. No external creation contract. Keep existing authentication and OpenAPI unchanged. |
| frigate/security_alerts/config.py, policy.py | Reuse validated identifiers, schedules, holidays, injected Clock and SecurityPolicyEngine.mode. Ignore occupancy, faces and internal track rules. Test schedule_revision_rollback. |
| frigate/security_alerts/store.py | Compose IncidentRepository on new files only. Reuse detect, once, transitions, journal, notify, claim, finish, rate limit and uncertain restart. Local SQL depends on this exact schema. Rerun recovery and delivery tests before upgrading. |
| frigate/security_alerts/channels.py | No channel instantiated. Use the repository preview job with an explicitly supplied simulated outcome. No relay or call path. |
| commercial/ | Keep out of the runtime and identity model. Prior lab observations inform the comparison only. |

A future approved bridge could expose one internal POST for a validated
observation, authenticated with a per-gateway client certificate and
write-only observation permission, explicit installation, device and
capability grants, size/rate limits and a stable idempotency key. Resolve
scope server-side, persist before accepting, return only an opaque receipt,
reject conflicts and revoked credentials, and audit without payloads.
Use a dedicated sensor policy input. Do not grant administrator access,
write into another store, widen publish filters or impersonate a camera.
Review auth, generated OpenAPI, negative access tests, new WebSocket
classifications and rollback before implementing that change. A separate
read-only gateway would require protected transport, certificate rotation,
exact topic ACLs, disconnection detection and a manual-backed replay policy.

## Wire contract and decisions

A trusted adapter receives up to 2,048 bytes on lab/{gateway}/{device}.
The fixture broker has 32 slots. At consumption the token must identify
the configured gateway. Neither scope, partition, zone nor model is
accepted from the payload. All names are opaque ASCII identifiers up to
64 characters. Do not encode personal information or secrets in IDs.

```json
{"version":1,"device":"door","event":"e1","capability":"contact","epoch":0,"sequence":1,"utc":1735689600,"quality":"synced","state":"open"}
```

Use an explicit state or a numeric value and exact unit. UTC is Unix
seconds. The local receipt time, effective correlation time, priority,
rule version and source verdict are persisted separately. A stable key
is installation plus gateway plus event. The event must remain unique
across devices and resets. A changed payload under the same key fails.
Increment epoch on a confirmed reset. An equal or older cursor within a
device and capability cannot roll back current state. Retained samples
are historical and consume their ID. Replay with the same identity has
no further effect. Uncertain clocks and skew beyond supervision use
receipt time and cannot corroborate live observations. Sequence gaps
alone do not establish loss. There is no external exactly-once guarantee.

Unknown means no observation or explicitly unknown. Normal and restored
are observations. Alarm, fault, tamper, out_of_service, offline and
inhibited are distinct adverse states. Maintenance is a bounded local
test interval or a reported state. Freshness is separate. After 60 seconds
by default, silence shows offline with the last reported value. A closing
contact, restored power, disarming, an operator acknowledgment and closing
a case are independent actions. A valid heartbeat cannot refresh the
last segment. Reported partition arming never commands the panel.

Local time defaults to America/Montevideo. Scheduled disarmed mode lowers
ordinary priority to medium. Armed mode uses high. A zone override takes
precedence. Critical alarms always get a separate critical case, even
during testing, on late or retained input and without video. Treat stale
critical reports as unverified history requiring review. Noncritical
maintenance, late and retained events are recorded without paging.
Video alone and sensor alone can each open a case. Live related signals
share the same partition and zone, a default ten-second source window
and a receipt window anchored at creation. Search examines at most 64
nearby observations. Two contacts stay separate even when sharing video.
The evidence flag indicates a synthetic reference only. No identity,
person count, confidence guarantee or automatic intervention follows.

## Operations and training

1. Start with a private, empty path and a Site in a trusted process.
   Lab.bootstrap returns the initial owner secret once. Keep it in
   memory. Reissue grants before expiry, including the owner. Rotation
   replaces the old digest. Revoke departing identities. A lost last
   owner requires offline recovery. Never print tokens.
2. Owner issues role grants, rotates or revokes, reads, exports and backs
   up. Installer registers immutable IDs and profiles, sets timed tests
   and retires devices. Use a new ID for replacements and keep display
   names external. Confirm sensitive operations explicitly. Service with
   minutes from 1 through 60 starts a test. Zero permanently retires.
3. Practicing operators should compare status and timeline filtered by
   main/entry, inspect history and authorized evidence, assign a current
   colleague, acknowledge, and resolve with inspected, transferred or
   false_alarm. An auditor can read and export the most recent 200 rows
   and cannot open evidence. The supervisor can also configure immutable
   rule versions. Reapply the original Rulebook to roll back.
4. Advance tick explicitly. Pending previews retry with repository
   backoff and jitter. Acknowledgment stops pending previews. A case
   still notified after 60 seconds escalates to a supervisor preview.
   Expire work older than 120 seconds. Check diagnostics for uncertain
   work, failures, retries, skew and loss. A notified state means the
   case reached notification processing. Verify delivery separately.
5. For missing video, stale segments, power loss, time skew or a broken
   link, keep the case open, check independent panel indications and
   follow the site's approved human response procedure. Never depend
   on this lab for emergency response. No real emergency test is allowed.

## Storage, recovery and privacy

Revision 1 creates new files only. Unrecognized revisions or ownership
fail closed. SQLite WAL with FULL synchronization and a 32,768 page
main-file limit bounds the lab. Reserve additional space for WAL,
temporary files and verified backups. No automatic pruning or archive
policy is assumed. Up to 256 registered IDs, 256 active grant rows, 64
admitted reports per gateway per integer second and 256 pending previews
are supported as limits, not capacity promises. The repository permits
30 preview dispatches per minute. On overflow retain committed cases,
record queue cancellation and expose loss. Precommit drops and storage
failures may exist only in memory. Stop intake on a storage error, mark
coverage incomplete externally, preserve the files and independent
alarm, free capacity outside the evidence set and reconcile against the
source before replay. Never delete the WAL from an active database.

Use Lab.backup(owner, new_path) during a quiet period. Restrict access
to copies as tightly as originals. Close the lab. Run storage.restore
on a verified snapshot into a fresh path with the expected Site. Open
the copy separately and bootstrap a new owner. Old grants are removed,
pending or running jobs become uncertain, unresolved routing is held
and old cases are frozen. Compare the last observation, jobs and journal
with independent records. Missing later events cannot be inferred.
Do not resume from a stale snapshot without reconciliation. Preserve
the original and both copies until review. Revert by closing the copy
and reopening the intact matching original with its matching code.
To remove the feature, stop using this directory and return to the
parent revision. No NVR schema or service rollback is needed.

Only fabricated data is appropriate. Local SQLite is unencrypted.
No store, staff, customer, media, biometric or financial identifiers
belong here. No production retention, deletion workflow, legal basis,
field training, vendor licensing, independent security review, monitoring
or off-host disaster recovery has been approved.
