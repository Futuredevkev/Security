# Local Business Insights

Use this guide with the [commercial foundation](foundation.md), [approved scope](phase-02-approved-design.md) and [acceptance evidence](phase-02.md). This phase is for synthetic evaluation only. Field observation, integration, publication and deployment need separate approval. Follow the [privacy gates](privacy.md).

## Prepare and disable

Use one local commercial process and one dedicated database per organization. Keep the private configuration, database and snapshots outside the repository. No Frigate setting, service, database, video path, command or permission is required by the reporting application.

1. Stop commercial intake. Use the phase 1 tools to back up revision 001 **before** upgrading. Keep that version and its private configuration for rollback. Rehearse on a temporary copy. Startup applies revision 002 in a commercial transaction even if Insights is off. There is no automatic downgrade.
2. Omit the top-level `insights` key to keep this feature off. An empty object enables the console and consumer. Existing MQTT authorization is still required for ingestion. Only use an isolated synthetic source. The installation, source digest, camera list and mapping revision must match. The phase 1 queue remains a separate transport limit.
3. Select an installation in Business Insights. As owner, choose one primary camera, enter exact outside and inside zone names and save. Zones are operator mappings, with no automatic camera discovery or verification. Start in calibration. Verify orientation and manually compare matching intervals. Reference fields are transient and show signed count differences. They cannot measure individual detection accuracy. Edit to leave calibration or clear Enabled to retire the mapping. Revisions remain linked to prior records. Reapprove changed sources and revise incompatible mappings.
4. Verify the installation count after configuration, restart, recovery or known loss. Use a complete manual count and select opening, correction or recovery. Keep the integration disabled outside authorized trials.
5. Disable intake through System health and confirm the source stopped. Removing Insights alone allows phase 1 observation to continue. Stopping commerce leaves the NVR independent. A stop can discard buffered evidence. Restore to an unused path with the [snapshot tools](foundation.md#recovery-and-disablement). Verify counts, grants and version offline. Restoring revokes sessions, disables integration and invalidates occupancy. Reconcile later activity before switching. To roll back, retain the new data and separately recover the compatible phase 1 backup with its prior application.

### Private settings

| Field in insights | Default | Accepted range or meaning |
| --- | ---: | --- |
| queue | 1024 | 1 to 1024 normalized observations pending ordering |
| tracks | 2048 | 1 to 2048 per installation, including recently closed tracks |
| ordering | 2 | 0 to 10 seconds of event-time delay |
| expiry | 120 | 15 to 600 seconds of inactivity, plus ordering and cleanup cadence |
| batch | 100 | 1 to 100 observations per transaction and cleanup rows per table |
| wait_ms | 250 | 10 to 250 milliseconds between batch attempts, subject to consumer scheduling and storage latency |
| retention_days | 90 | 1 to 3650 days, provisional synthetic policy only |
| business_hour | 0 | Local hour 0 to 23, applied with the current organization time zone to all queried history |
| allow_export | false | Additional owner-only permission |
| export_rows | 10000 | 1 to 10000 aggregate rows per synchronous download |

The consumer prunes expired receipts, crossings and five-minute buckets in bounded pages, using a completed UTC bucket boundary. Check inactive stores offline with `python -m commercial.insights.retention PRIVATE_JSON`. Review counts and the policy first. Adding `--apply` removes one page per table and reports remaining expired rows. Repeat as needed. Logical deletion does not erase backup copies, WAL files or free pages. Protect and expire those separately. Configuration versions, corrections and security audit history require a separate archival policy. Hashes of track IDs and event fingerprints are pseudonymous. No media, raw observations or identity attributes belong in the database.

## Interpretation and failure behavior

Only the existing normalized person projection reaches the engine. A bounded heap delays frames until the ordering window closes. Pending observations for the same camera, track and frame time are combined before batching. Conflicting zone or false-positive evidence for that frame is quarantined even with a batch size of one. Durable fingerprints identify camera, track and frame time within the organization and installation. They exclude receipt time. A later variant of an already committed frame is ignored, including a delayed end marker. Exact older receipts are still recognized. A confirmed outside to inside transition increments entries, the reverse increments exits. Repeating the destination side rearms the track. Neither simultaneous membership nor an unarmed reversal establishes direction. Late frames are recorded as quality issues without reversing committed crossings. An externally repeated identifier with different frame times is not a guaranteed duplicate. Sequence numbers resume from retained crossings, but transient track state never crosses a restart.

A completed estimated visit requires a linked entry and exit on one active track and revision. Inside dwell uses the first and last distinct observed times in a continuous inside run, finalized when it ends or leaves the zone. Durations belong to the completion bucket. Lost tracks with insufficient evidence do not contribute invented durations. Multiple people, fragmented tracks, reused IDs and multiple cameras can bias counts. There is no cross-camera person matching. Never interpret visits as unique customers.

One transaction claims observations and updates crossings, occupancy and affected buckets. Occupancy applies only to the installation, from an anchor plus subsequent valid directions. Negative drift, ambiguous or late evidence, source loss, disabled intake and mapping changes can invalidate it. Calibration has its own historical filter and never updates the live count. A manual verification is necessary after invalidation. The server rejects a new anchor with HTTP 409 while the source is offline, a loss is pending or the engine is recovering. After a disconnect, rejected message or queue overflow, the consumer discards queued observations from before the loss. A new track must establish direction again. A valid displayed estimate still cannot guarantee full coverage.

Check the last receipt, evidence slots and quality columns. Each slot is a five-minute interval with a stored measurement or quality event. Coverage remains unknown even when online. Missing intervals are absent. A bucket with only loss signals shows unknown entries, exits and visits. The selected access label follows the authorized access ID across list pages. A dot in the weekday by local hour heatmap denotes missing evidence. The preceding equal number of business days is compared only when local observation slots, folds, accesses and versions match and neither period has known quality flags. This is a comparison of observed samples only. Week starts Monday. Changing time zone or business hour reinterprets historical dates. Keep settings stable for comparisons.

Queue pressure, storage failures and detected disconnects invalidate transient evidence. A failed batch rolls back and can be lost. The broker does not guarantee replay. The next successful write records a gap for active mappings. Delivery during outages and exact loss duration cannot be reconstructed. Watch phase 1 diagnostics, Insights failure/drop counters and storage reserve. A quiet feed cannot establish camera health.

## Commercial API

Use the same private origin, session and CSRF contract as phase 1. Owners and administrators can read within their organization. Managers can read their assigned branch. Cashiers cannot read Insights. Only owners manage mappings, anchors and separately enabled downloads. No NVR role is inherited.

| Route under /api/v1 | Request and behavior |
| --- | --- |
| GET /insights | Required installation_id. Optional access_id, calibration, end (inclusive local date), days (1 to 366, default 7), period (hour, day, week or month), offset, limit (default 50, max 100) and access_offset for pages of 100 current mappings. The dashboard refreshes five seconds after completion while visible. Narrow the window if over 220000 source buckets across both periods. |
| POST /insights/access | Idempotency-Key, installation_id, name, camera, outside, inside, enabled, calibration, version 0 for creation. Supply access_id and expected version for changes. |
| POST /insights/anchor | Idempotency-Key, installation_id, version (anchor_version), people and reason (opening, correction or recovery). Counts replace the previous estimate. |
| POST /insights/export | Same query as the report, JSON empty object and CSRF. All matching aggregate rows within the export ceiling. One concurrent generation per installation. Permissions checked before acquisition and again before release. Fixed column names and generated values only. Each successful export is audited. Print uses the visible page. |

No new runtime packages are required. The separate commercial API has no Frigate OpenAPI changes.
