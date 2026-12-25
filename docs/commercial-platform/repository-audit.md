# Repository audit

## Baseline and scope

This static review uses line numbers at the stable commit. No runtime reliability,
throughput, detection accuracy, or delivery guarantees were measured.

| Reference | Observed value |
| --- | --- |
| Parent of the security change | `aa063a28da370fd4ef6951ed36f22256fec2be2a` |
| Stable branch | `feat/security-automation-suite` at `b0c13d07b994d188eb19862dfce6f49ee99b9a3b` |
| Local recovery tag | `baseline/security-automation-suite-v1` |
| Integration and documentation branches | `codex/commercial-platform` and `codex/phase-00-architecture`, both created at the stable commit |

The stable commit adds 2,874 lines across 15 files with no deletions. The
change includes six package files, API routes, configuration and lifecycle
wiring, the API spec generator and generated spec, tests, and a decision record.
The local `origin/feat/security-automation-suite` matches the stable branch at
review time. Git proves parentage. The only configured remote is `origin`.
The local clone lacks the `v0.18.4` reference needed to reproduce the release
distance claimed in [the security notes](../security-alerts.md).

## NVR lifecycle and boundaries

- **Startup.** `frigate/app.py:681-771` initializes metrics, queues, and the
  database, starts recording, review, and embedding managers, then binds
  models. Detectors and the dispatcher start before camera processing.
  Profile and runtime state are applied before new workers copy configuration.
  Authentication precedes the Uvicorn listener. A synchronous dependency in
  dispatcher startup can therefore prevent cameras and the API from starting.
- **Storage.** `frigate/app.py:188-255,293-324` runs Peewee migrations and binds
  models to `SqliteVecQueueDatabase`. `EventCleanup` and `RecordingCleanup`
  expire events and media independently in `frigate/events/cleanup.py` and
  `frigate/record/cleanup.py`. Keep commercial migrations, recovery, and
  retention independent. Evidence references can outlive their targets.
- **Observations.** `frigate/track/tracked_object.py:159-368,419` maintains zone
  membership. `frigate/track/object_processing.py:144-204` publishes JSON
  `events` with `before`, `after`, and `type` (new, update, end), without
  retention. A separate internal path sends tracked object state. A track
  can generate many updates. It does not establish a unique visitor or sale.
  `frigate/comms/mqtt.py:606-656` uses configured QoS. Even successful local
  submission cannot establish a durable history of crossings.
- **Access.** `frigate/comms/ws.py:187-189,297-338,393-469` classifies outbound
  messages and scopes them per recipient. Unknown topics are dropped. Camera
  access does not establish membership in a commercial organization.
- **Shutdown.** `frigate/app.py:773-855` closes unfinished events and reviews,
  stops detectors and processors, drains queues, stops the dispatcher and
  database, then releases communication and shared memory resources. Keep
  commercial I/O and shutdown deadlines outside this sequence.

## Existing security automation

`frigate/security_alerts/config.py` defaults to disabled with simulation on.
`frigate/config/config.py:1489-1505` checks camera, zone, and audio references.
`SecurityService` observes dispatcher messages without accepting commands.
Its policy checks local schedules and manual overrides. Face suppression
requires matching evidence and a confirmed sub-label
(`frigate/data_processing/real_time/face.py:251-268`, `policy.py:47-68`).
The optional vision verdict is advisory. The incident repository commits state,
journal entries, and outgoing jobs together in a separate SQLite WAL database.
Interrupted deliveries can become uncertain, while verification and relay
shutdown can be retried. External gateways must enforce deduplication and
relay expiration.

`frigate/api/security_alerts.py:20-142` exposes eight operations through a named
administrator check that requires enabled authentication and trusted proxy
headers. `frigate/api/app.py:301` removes the section from the shared config
response. Keep commercial identities, roles, and delivery destinations separate.

## Preexisting risks and checks

Paths below are relative to `frigate/security_alerts/` unless otherwise marked.
These are code observations and failure hypotheses for separate review.
This documentation change leaves all behaviors intact.

| Priority | Evidence and consequence | Verification before relying on the behavior |
| --- | --- | --- |
| High | `frigate/app.py:370-394`, `service.py:52`, `store.py:54-94`. Database opening and recovery occur on startup. `frigate/comms/dispatcher.py:130-133,490-498,522-526` catches publish exceptions but calls start and stop directly. | Simulate a locked, read-only, corrupt, and full alert store in an isolated fixture. Check NVR startup, camera processing, API availability, and shutdown separately. |
| High | `service.py:77-85,141-161`, `policy.py:70-94,117-127`. A full 4,096-item queue drops messages. Up to 256 items are ingested before dwell evaluation. An exit in the same batch can remove even a zero-duration candidate. Dwell uses processing time. | Replay same-batch entry and exit, delayed updates, missing end, and queue overflow against labeled traces. Measure lost edges and delay. Keep counting independent of alert suppression. |
| High | `service.py:169-181`, `store.py:60-68`. A suppression can retain a name, confidence, camera, zone, and event in a journal whose triggers prevent updates and deletes. No automatic expiration is defined. | Inventory copies and backups. Review purpose, access, retention, and deletion with the operator before any identity pilot. Exclude this journal from commercial ingestion. |
| High | `store.py:78-94`, `channels.py:237,299-303,388-407`. Startup checks simulation and channel availability. Some pending jobs resolve recipients or operator indexes from current settings. Telegram rechecks the chat allowlist. | Change recipients, endpoints, and operator order between enqueue and recovery using fake transports. Verify that previous evidence cannot reach an unintended recipient. |
| High | `store.py:221-250,313-330`, `service.py:201-242`. The notified state precedes delivery. Verification runs through one worker. Voice shares the dispatch limit with routine deliveries. | Saturate ordinary channels, delay verification, and race acknowledgment against escalation. Measure time to actual delivery and distinguish scheduled, sent, and acknowledged states. |
| Medium | `store.py:54-110`, `frigate/api/security_alerts.py:82-114`. One lock serializes access. Recovery materializes pending jobs. Global incident ordering and job lookup by incident lack dedicated indexes. Detail includes all history and deliveries. | Compare query plans and lock waits on synthetic histories of increasing size. Measure response size, deep offset cost, restart memory, and write latency under concurrent reads. |
| Medium | `service.py:87-91,130-139` allows at most 16 seconds for joins. `config.py` permits voice response timeouts up to 90 seconds. A surviving worker leaves the running flag set. | Stop during a delayed call and restart. Check unexpected restart classification, uncertain work, and fallback behavior. |
| Maintenance | `frigate/config/config.py:586` adds a field missing from `web/public/locales/en/config/global.json`. `generate_config_translations.py:238-284,445` includes public sections. | Regenerate in a disposable worktree and review the diff. Keep generated files under generator control. |

## Verification plan

The baseline contains 33 test methods in `frigate/test/test_security_alerts.py`.
Their presence establishes coverage intent only. In an isolated supported
environment, run the focused unittest module, the full Frigate suite, and
`python3 generate_api_auth_spec.py --check`. Use fake clocks, synthetic events,
temporary databases, and stubbed gateways for the cases above. Never energize
a relay or contact an operator during regression tests.

Compare identical camera replays with commerce absent, active, offline, and
overloaded. Record frame rates, detection latency, recording gaps, security
delivery latency, CPU, memory, disk pressure, and lost observations. Report
hardware, fixture versions, run duration, and baseline variability. Require
independent NVR startup and shutdown and no additional recording gaps before
accepting an integration. Establish numerical performance budgets from
repeated baseline measurements before judging performance.
