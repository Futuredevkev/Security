# Component reuse matrix

This design review covers the security automation baseline at `b0c13d07b`.
Paths start at the repository root. Existing symbols describe observed behavior.
Recommendations describe proposed work only. For a new component, the cited
symbol is the closest boundary reviewed, not an implementation of that need.

- **Direct** consumes existing behavior unchanged. **Configure** uses supported settings.
- **Adapt** translates an existing contract or applies a pattern outside Frigate.
- **Extend** would require a change inside Frigate. **Avoid** rejects a candidate.
- **New** requires commercial ownership and a separate contract.

Ratings show **effort / coupling / upstream update risk** using low (L), medium
(M), or high (H). Effort covers the proposed work, or the attempted integration
for rejected candidates. Coupling measures dependence on Frigate internals.
These are engineering judgments, not measurements.

## Security and runtime boundaries

| Need | Existing source and behavior | Decision | Constraint and recommendation |
| --- | --- | --- | --- |
| Camera capture and detection | `frigate/video/ffmpeg.py:765` CameraCapture and `frigate/video/detect.py:57–158` CameraTracker use existing frame buffers, detection and Norfair tracking | Direct L/L/L | Consume tracking results. Keep commercial CPU work outside capture and inference. A track cannot establish cross-camera identity. |
| Access geometry | `frigate/config/camera/zone.py:14` ZoneConfig and `frigate/track/tracked_object.py:159–277` TrackedObject.update apply polygon filters, inertia and loitering | Configure M/M/M | Map existing zones first. Review recording, review segment and alert rules before changing any polygon. A lost object can remain present. |
| Incident automation | `frigate/security_alerts/service.py:77` SecurityService.publish queues selected topics without waiting. `frigate/security_alerts/policy.py:70` SecurityPolicyEngine.ingest evaluates security signals | Direct L/L/L | Preserve the existing service for Security. Its full inbox can drop messages. Keep sales, rewards and visits off that queue. |
| Operator actions | `frigate/api/security_alerts.py:118` incident_action and `frigate/security_alerts/store.py:252` IncidentRepository.action handle incident transitions | Avoid H/H/H | Incident actions and audit records carry security semantics. Never grant cashiers incident privileges to authorize a refund. |
| Lifecycle and configuration | `frigate/app.py:355,681,773` FrigateApp.init_dispatcher, start and stop coordinate NVR services. `frigate/config/config.py:541` FrigateConfig validates NVR settings | New M/L/L | Give commerce independent validation, readiness and shutdown. A bad commerce configuration must leave the NVR operational. |
| Internal event tap | `frigate/comms/dispatcher.py:490` Dispatcher.publish calls each communicator in sequence | Extend H/H/H | Only reconsider if external delivery fails agreed coverage targets. A blocking handler delays peers. Require bounded handoff, explicit drop accounting and regression tests first. |
| Live client updates | `frigate/comms/ws.py:297,393` _classify_outbound and _materialize_for_ws classify topics and scope delivery | Avoid H/H/H | Unknown topics are dropped. Camera scope cannot express customer or branch permissions. Serve authorized commercial views separately. |
| Media retention | `frigate/record/cleanup.py:144,351` RecordingCleanup expires recordings. `frigate/models.py:68` Recordings describes media | Avoid H/H/H | Never depend on footage survival for sale or reward evidence. Keep NVR cleanup independent. |

## Insights

| Need | Existing source and behavior | Decision | Constraint and recommendation |
| --- | --- | --- | --- |
| Live observations | `frigate/track/object_processing.py:126–209` TrackedObjectProcessor.create_camera_state publishes non-retained `events` with `before`, `after` and `type` (`new`, `update`, `end`). `frigate/camera/state.py:439–471` selects updates | Adapt M/M/M | Bind the source to one installation. Allowlist person observations and the minimum fields needed. Test missing, duplicate, delayed and unfamiliar messages. |
| Transport | `frigate/comms/mqtt.py:50–51,83–95,570–654` MqttClient.publish uses the configured topic prefix and QoS | Configure M/L/M | Subscribe read-only to an isolated prefix. Disconnected publication drops non-retained events. QoS cannot restore them. Track gaps and consumer lag. The publisher queue has no explicit size cap. |
| Direction, dwell and repeat entries | `frigate/track/tracked_object.py:258–261,333–354,389–435` TrackedObject.to_dict exposes current zones, first entries, sampled path, attributes and potentially identifying fields | New H/M/M | Order observations by frame time per installation, camera and track. Use stable transitions between paired zones, expiration and rearming. Reject ambiguous transitions. Discard raw paths, names and plates at ingestion. |
| Occupancy cross-check | `frigate/camera/activity_manager.py:98–154` CameraActivityManager.update_activity emits `<zone>/<label>` and `<zone>/<label>/active` | Adapt L/M/M | Counts group same-name zones across cameras. Active counts exclude stationary objects. Use as a diagnostic only. Reconcile estimated occupancy against verified anchors. |
| Gap investigation | `frigate/api/event.py:102–186` events filters cameras. `frigate/events/maintainer.py:22–44,219–251` EventProcessor.handle_object_detection persists selected events. `frigate/timeline.py:57–78,133–157` TimelineProcessor stores selected zone changes | Adapt M/M/M | Clip or snapshot availability affects persistence. Empty zone transitions and stationary changes can be absent from zone entries. Label incomplete intervals even after partial reconciliation. |
| Visits and conversion | `frigate/review/maintainer.py:53–116` PendingReviewSegment.add_object groups objects into review segments | New H/L/L | One segment can cover multiple people. Separate estimated crossings, verified visits and recorded purchases. Expose coverage, denominator and time window for each rate. |
| Historical reporting | `frigate/analytics/collectors/detection.py:34` collect reports inference timing and FPS | New M/L/L | Keep technical telemetry for performance checks. Maintain commercial time buckets incrementally with scoped correction and recomputation. |

## Loyalty, Team and shared commercial capabilities

| Need | Existing source and behavior | Decision | Constraint and recommendation |
| --- | --- | --- | --- |
| Organization and branch access | `frigate/api/auth.py:54,534` require_admin_by_default and require_role guard NVR routes | New H/L/L | Apply default denial independently. Check membership, branch and operation on reads, writes, exports and subscriptions. Include cross-organization negative tests. |
| Customer registry and credentials | `frigate/models.py:152` User represents NVR accounts | New H/L/L | Separate voluntary enrollment, consent history and revocable commercial credentials. Do not issue NVR accounts to customers. |
| Sales, points and redemption | `frigate/security_alerts/store.py:121,136` IncidentRepository.audit and enqueue record incident activity and work | New H/L/L | Own transaction boundaries, unique operation keys, immutable point movements, compensating reversals and notification outbox. Never modify incident tables. |
| Legacy POS and imports | `frigate/security_alerts/channels.py:385` WebhookChannel.send delivers outbound alerts | New H/L/L | An outbound alert cannot authenticate a sale. Support manual entry and staged file validation before authorized connectors. Reconcile by scoped source reference and flag conflicts. |
| Customer campaigns | `frigate/security_alerts/channels.py:218–235` AlertChannel.send and EmailSmtpChannel accept an alert job, incident and image | Avoid M/H/H | Separate recipients, templates, credentials, delivery limits and consent checks. Never reuse operator destinations or send incident images. |
| Voluntary face assistance | `frigate/data_processing/real_time/face.py:95–126,223–269,472–492` FaceRealTimeProcessor.process_frame can publish a sublabel and save attempts. `frigate/data_processing/common/face/recognizer.py:186,304` contains FaceNetRecognizer and ArcFaceRecognizer | Avoid H/H/H | Do not link security galleries or labels to loyalty. Require legal and model license review, independent enrollment, revocation, deletion and measured error rates before reconsidering algorithms. |
| Commercial analysis and AI | `frigate/embeddings/embeddings.py:197,265` Embeddings.embed_thumbnail and embed_description index media content. `frigate/security_alerts/channels.py:139` VlmVerifier.verify assesses an incident image | New H/L/L | Use permission-filtered commercial aggregates and reproducible calculations. Never forward footage by default or let model output post transactions. |
| Employee incentives | `frigate/api/security_alerts.py:20` operator identifies the actor for security actions | New H/L/L | Model employee assignments and goal versions independently. Derive results from verified attributable operations, including reversals, review and dispute history. |
| Commercial storage and recovery | `frigate/app.py:188` FrigateApp.init_database manages the NVR database and its maintenance | New H/L/L | Separate storage, migrations, quotas and recovery tests. Restoring commerce must leave security databases and media untouched. |
| Dashboard and portal | `web/src/components/ui/table.tsx:5` Table renders tabular data. `web/src/hooks/use-api-filter.ts:50` useApiFilterArgs serializes filters. `web/src/utils/i18n.ts` exports i18n | Adapt M/L/L | Reuse interaction and localization conventions. Use scoped server pagination and independent sessions. Keep sensitive search terms out of URLs. |
| Regression coverage | `frigate/test/test_security_alerts.py:42,193,227,255` TestSecurityAlerts exercises replay, timer races and restart behavior | Direct L/L/L | Retain these tests as a security baseline. Add separate commercial failure, isolation, precision and concurrency suites before claiming compatibility. |
