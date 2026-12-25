# Security alerts decision record

Use an optional outbound Communicator on the existing dispatcher. It receives the
same publications as MQTT without requiring a broker or accepting commands.
Keep the detection, recording and WebSocket paths unchanged. Use a dedicated
SQLite file under CONFIG_DIR instead of migrating the shared event database.
Serialize short transactions, use an append-only journal and a persistent outbox.
Run verification, each channel, private operator paging and actuator work on
independent threads. Use UTC deadlines and an injected clock. The scheduler
rechecks state before claiming a call. External gateways must deduplicate by
job ID and enforce a local expiring actuator lease even during a network failure.

New files
* docs/security-alerts.md records the decision and pilot.
* frigate/security_alerts/__init__.py identifies the package.
* frigate/security_alerts/config.py validates rules and secret references.
* frigate/security_alerts/policy.py owns Clock, SecurityPolicyEngine and CameraHealthWatchdog.
* frigate/security_alerts/store.py owns IncidentRepository and EscalationStateMachine.
* frigate/security_alerts/channels.py implements AlertChannel, VlmVerifier,
  VoiceEscalationProvider and DeterrenceActuator adapters.
* frigate/security_alerts/service.py connects publications, workers and timers.
* frigate/api/security_alerts.py exposes admin operations.
* frigate/test/test_security_alerts.py covers policy, delivery, recovery and API.

Existing integration points
* frigate/config/config.py registers and cross-checks the optional section.
* frigate/app.py registers the communicator for startup and shutdown.
* frigate/api/app.py omits private operator settings from the shared config response.
* frigate/api/fastapi_app.py and generate_api_auth_spec.py register the router
  for runtime and generated docs/static/frigate-api.yaml respectively.

Use Telegram polling to keep inbound ports closed. Use a private SIP gateway
with signed responses instead of a public phone webhook. No public dialing,
emergency dispatch or automatic police protocol exists. Confirmation records
a human decision only. Use a separate OpenAI-compatible vision endpoint because
Frigate's description methods do not impose this verdict schema. Model output
is advisory and cannot cancel a rule. Defer the optional UI.


## Upstream audit

Based on dev aa063a28da370fd4ef6951ed36f22256fec2be2a, 644 commits past
v0.18.4. AGENTS.md specifies Python 3.11, unittest, English source, Ruff
and generated OpenAPI. CONTRIBUTING.md calls for a maintainer discussion
and personal review before submission. pyproject.toml enables import sorting,
modern syntax, logging, async I/O and exception chaining checks.

The dispatcher publishes these payloads without the configurable MQTT prefix
(default frigate). See docs/docs/integrations/mqtt.md and audio-labelmap.txt.

| Topic | Data and use |
| --- | --- |
| available | online or offline. Reconnection is not proof of process restart. |
| restart | Exit command. Never publish it from this integration. |
| events | JSON type new/update/end, before and after. Read after.id, camera, label, current_zones, false_positive and sub_label [name, score]. |
| tracked_object_update | Face attempts include type face, id, name, score, camera and timestamp. Require a matching confirmed sub_label too. Description, LPR and classification updates cannot authorize a face. |
| reviews | JSON type, before and after with severity and data including detections and audio. Not a second event source. |
| triggers | Semantic trigger name, camera, event_id, type and score. Not a security command. |
| CAMERA/audio/glass, CAMERA/audio/shatter, CAMERA/audio/yell | ON and OFF edges from AudioActivityManager. ON creates a candidate. |
| CAMERA/motion | ON updates the most recent activity time. Person updates also qualify. |
| stats | Same source as GET /api/stats. Read camera_fps and detection_frame directly from CameraMetrics. |

The existing events maintainers, audio classifier, face processor and GenAI
description providers remain unchanged. The API already serves
/api/events/{event_id}/snapshot.jpg, /api/events/{event_id}/clip.mp4,
/api/{camera_name}/latest.jpg, /api/export/{camera_name}/start/{start_time}/end/{end_time}
and /api/jobs/export/{export_id}. Do not export a second recording.
Event media is checked against the Peewee Event model. Numbered migrations
remain dedicated to the upstream database. The util package supplies secret
resolution. Tests live in frigate/test. A later web view can reuse the Radix
dialog, button and badge in web/src/components/ui.

## Store pilot

Merge into your configuration. Replace the example stream with a camera that
provides audio and define FRIGATE_STORE_RTSP through Frigate's environment or
secrets.yaml. The first block runs without any delivery credentials.

~~~yaml
mqtt:
  enabled: false
cameras:
  tienda:
    ffmpeg:
      inputs:
        - path: "{FRIGATE_STORE_RTSP}"
          roles: [detect, audio, record]
    detect: {width: 1920, height: 1080, fps: 5}
    audio:
      enabled: true
      listen: [glass, shatter, yell]
    record: {enabled: true}
    snapshots: {enabled: true}
    zones:
      muro_trasero:
        coordinates: "0.1,0.1,0.9,0.1,0.9,0.5,0.1,0.5"
security_alerts:
  enabled: true
  dry_run: true
  timezone: America/Montevideo
  base_mode: disarmed
  schedules:
    - days: [0, 1, 2, 3, 4, 5, 6]
      start: "21:00"
      end: "07:30"
      mode: armed_away
  holidays:
    "2027-01-01": armed_away
  authorized_faces: [Owner]
  confidence: 0.96
  rules:
    - camera: tienda
      zone: muro_trasero
      min_duration_seconds: 5
      modes: [armed_away, armed_home]
    - camera: tienda
      kind: glass_shatter
      severity: critical
      modes: [disarmed, armed_home, armed_away]
      correlation_seconds: 8
    - camera: tienda
      kind: audio_critical
      severity: high
  offline_threshold_seconds: 30
  ack_timeout_seconds: 60
  cooldown_seconds: 90
  per_minute: 30
  # retention_days: 180
  preserve_video: true
  evidence_max_mb: 5120
~~~

Monday is 0. First matching schedule wins. An overnight tail belongs to the
previous start day. A holiday replaces the current local day. A manual override
takes priority until its UTC expiry. Set correlation_seconds to 0 for audio
without prior motion. Set up face recognition separately and use an exact
enrolled name. A zero dwell can alert before recognition completes.
Only presence can be suppressed by a face. Silence applies to the same camera
and zone for 900 seconds. Health alerts bypass modes and silence.

Add selected keys below to security_alerts. Replace every example hostname,
alias and ID. Use individual high-entropy signing keys. Put only placeholders
in the configuration. Never put secrets in URL paths or query strings.

~~~yaml
  public_url: https://nvr.example.org:8971
  telegram:
    token: "{FRIGATE_STORE_BOT}"
    allowed_chat_ids: [-1001234567890]
    allowed_user_ids: [123456789]
  email:
    host: smtp.example.org
    port: 587
    sender: nvr@example.org
    recipient: owner@example.org
    password: "{FRIGATE_STORE_SMTP}"
  webhook:
    url: https://notify.example.org/incidents
    secret: "{FRIGATE_STORE_HMAC}"
  vlm:
    url: https://vision.example.org/v1/chat/completions
    model: vision
    secret: "{FRIGATE_STORE_VLM}"
  voice:
    url: https://pbx.example.org/private-page
    secret: "{FRIGATE_STORE_PBX}"
    contacts: [operator_owner, operator_backup]
    fallback_seconds: 45
    immediate_critical: true
  relay:
    url: https://relay.example.org/lease
    secret: "{FRIGATE_STORE_RELAY}"
    max_duration_seconds: 15
~~~

Restart after changing settings. In simulation the verifier uses a synthetic
unknown result when configured. No frames leave Frigate. Delivery previews
and timers run locally. WAN probes and Telegram polling stay off. For a live
pilot set dry_run to false with one private notification channel first.
Verify TLS, access controls, attachment delivery, cooldown, outages and ACK
before adding a voice gateway or relay. Use an exclusive polling bot without
an active webhook. Enable a WAN probe only with a trusted HTTPS wan_url.
An optional public_url must point at authenticated Frigate. Keep 5000 private.
A Telegram clip button is added by editing the original message after recording
is available. The retry window is finite. Long events may outlast it.

## Settings page

A named administrator can change most of these settings in Settings, Security
alerts: schedule, rules, channels, responders and shifts. The page writes only
the settings that changed, then asks for a restart. Until then the previous ones
keep running. The recorder checks the whole configuration before accepting it,
so a refused change leaves the file as it was.

Try it describes a situation, such as a person in a zone on Sunday at 23:00, and
shows which rules apply, who would be told, when and by which channel. It runs
the real rules on the draft over a temporary store. It does not save or send
anything, and does not prove that a message will be delivered. Use Send a test
for that, after the restart.

The page asks for the names of environment variables, never for passwords.
Holidays, authorized faces, the deterrent, the image model, the outside monitor
and retention are still set in the configuration file.

## Covered or moved cameras

A camera with tape on its lens still sends video, so camera_offline does not
notice it. The tamper section compares what a fixed camera shows with its usual
view and opens an incident that asks for a review.

~~~yaml
  tamper:
    cameras: [tienda, deposito]
    night_vision: [deposito]
    interval_seconds: 30
    confirm_seconds: 120
    severity: high
~~~

- camera_obscured means a plain image, camera_blurred an image without detail
  and camera_moved a different scene. None of them says who did it or why.
- Each camera first learns its usual view, once with daylight and once with
  infrared light, and keeps a 128 by 128 gray copy in the local database. Until
  then Incidents says that the camera cannot be checked. Check that the camera
  sees well on that first day, because what it shows becomes the reference.
- The reference follows slow changes once an hour. Someone patient enough to
  move a camera a little every hour would not be noticed.
- After moving a camera on purpose, resolve the incident or mark it as a false
  alarm. The current view becomes the usual one. After uncovering a camera there
  is nothing to do: the warning ends by itself and the history says so.
- List in night_vision only the cameras that see without light. For the others
  a black image is normal, so covering them in the dark is not noticed.
- Cameras that turn by themselves are rejected. Problems shorter than
  confirm_seconds are ignored, such as a person in front of the lens.
- It also works in rehearsal, without sending messages. Start that way for a
  week and look at what it would have reported.

It was measured on 20 photographs with simulated changes. Dim and strong light,
shadows, a lamp, rain, vibration, a person and a van gave no false alarm in
1,120 comparisons. Tape, a bag, spray, a blurred lens, and turned, tilted and
rotated views were missed once in 1,200. It has not been measured with a real
store camera over days, so expect to tune confirm_seconds.

## Incident inbox

Named administrators and responders open Incidents from the main navigation
when security alerts and authentication are enabled. Incidents that nobody has
taken come first. The page refreshes every five seconds
and says so when the connection is lost. It shows the current mode, open
incidents, delivery results, the next scheduled call and the history. It
records decisions and changes the mode for a limited time. Only
administrators change the mode. It never activates a relay. Everything is served by the recorder, so it works without internet.

## Learning from false alarms

Once an incident is closed, its page asks what it was in the end: real or a
false alarm, and what caused it. Responders and administrators can answer, and
correct the answer later. The history keeps every answer. It never reopens an
incident.

Settings, Security alerts, shows for each running rule how many incidents were
real, false or left without an answer during the last 30 days. Changing a rule
starts its count again, so the page also shows whether the change helped. With
at least five answers it can suggest:

- Requiring some seconds of presence. The recorder measures how long the first
  person stayed in the zone. The suggestion has to drop three false alarms and
  30 percent of them, and stay under half of the shortest real visit. Without
  a real incident to compare with, it never goes over 10 seconds and says so.
- Reviewing the schedule, when allowed people come at the same hours.
- Choosing a zone, checking where the camera points or asking for a recent
  movement, depending on the causes.

The numbers come from counting, not from a model. A button copies the seconds
into the rule. Nothing changes until an administrator saves it, and Try it
shows its effect first.

## Responders and shifts

A responder attends incidents without being an administrator. Create a normal
Frigate account and write its name in user. Shifts decide who is told first
and who follows.

~~~yaml
  responders:
    - name: ana
      user: ana
      email: ana@example.org
    - name: luis
      telegram_chat_id: 987654321
      voice_contact: operator_backup
  shifts:
    - days: [0, 1, 2, 3, 4]
      start: "20:00"
      end: "08:00"
      cameras: [tienda]
      primary: [ana]
      backup: [luis]
  backup_after_seconds: 60
~~~

- telegram_chat_id must also be in telegram.allowed_chat_ids, and voice_contact
  in voice.contacts. Email needs the email section. A mistake stops the start.
- The people in primary get the message at once. The ones in backup get it after
  backup_after_seconds if nobody took the incident, or sooner if the first
  messages fail.
- Calls go to primary, then backup, then the remaining voice contacts.
- When no shift applies, or its primary people have no email or chat, the usual
  recipients are told. The webhook always is.
- Overlapping shifts add up. An empty camera list means every camera. Equipment
  problems go to whoever is on any shift.

A responder can open Incidents at any time, on duty or not, and take, confirm,
dismiss, resolve or silence an incident. They see only the cameras their role
allows, and equipment problems only when it allows all of them. They cannot
change the mode, run a deterrent or read the audit log. Remove the entry and
restart to withdraw access.

## Push, WhatsApp and text messages

These channels work like Telegram and email: each one is optional, dry_run only
simulates them, and a failed message is retried for about three minutes.

~~~yaml
  push:
    users: [owner]
  whatsapp:
    phone_number_id: "123456789012345"
    token: "{FRIGATE_STORE_WHATSAPP}"
    template: security_incident
    template_language: es
    recipients: ["+59899000001"]
  sms:
    account_sid: AC00000000000000000000000000000000
    token: "{FRIGATE_STORE_TWILIO}"
    sender: "+15005550006"
    recipients: ["+59899000001"]
  responders:
    - name: ana
      user: ana
      push: true
      whatsapp: "+59899000002"
      sms: "+59899000002"
~~~

- Push needs no provider account. It uses the devices that each person registers
  in Settings, Notifications, so notifications must be enabled with an email.
  An incident ignores the cooldown and any suspension of ordinary alerts, takes
  the place of the ordinary alert about the same activity, and opens the incident
  when touched. A person without access to the camera receives nothing.
- WhatsApp needs a Meta business number and an approved template whose body has
  one variable. It receives the kind of incident, the place and the time.
- Text messages need a Twilio account. Use sender or messaging_service_sid. With
  public_url set, the text includes a link to the incident.
- A responder uses a channel only when its section exists. Numbers use the
  international format, and never appear in the journal or the API.
- "Accepted" means that the provider or the push service took the message. It
  does not prove that the person saw it. Only taking the incident stops the
  backup and the calls.
- When a provider does not answer in time the message is sent again, so a person
  may receive it twice.

Send a test from the settings page before relying on them. WhatsApp and
text messages have been tested against simulated providers only.

## Signal to an outside monitor

A recorder without power or internet cannot warn anyone. Set heartbeat to send
a signed signal every 30 to 3600 seconds to a receiver that you run away from
the store. heartbeat/README.md in this repository explains how to install it.
The signal carries only the site name and the time.
The receiver tells you when the signals stop. Three failed signals in a row
raise a notice on the recorder. Nothing is sent during dry_run.

~~~yaml
  heartbeat:
    url: https://heartbeat.example.org/heartbeat
    secret: "{FRIGATE_HEARTBEAT_SECRET}"
    site: store_1
    interval_seconds: 60
~~~

## Daily summary for the owner

Incidents shows administrators the last 24 hours: incidents by type, false
alarms, those that nobody attended or that had no confirmed message, and
equipment problems. To receive the same figures once a day, add:

~~~yaml
  summary:
    time: "08:00"
    telegram: 123456789
    email: true
~~~

telegram is one of the allowed_chat_ids. email uses the recipient of the email
channel. Without either of them only the page shows the summary. A failed
message is tried up to five times in about half an hour. If an answer was lost,
the same summary may arrive twice. A recorder that starts more than six hours
late waits for the next day. Nothing is sent during dry_run.

Sales are not here. The commercial application sends its own summary, and each
one works without the other.

## Incident video

In live mode the service saves the recording of every intrusion, broken glass
and critical sound, from 30 seconds before to 60 seconds after detection. It
uses the recorder's export queue, so the file appears under Exports and is not
deleted by recording retention. Turn it off with preserve_video. New incidents
stop being saved once saved files reach evidence_max_mb. Nothing is deleted
automatically. Delete exports by hand to make room, including those of
incidents removed by retention_days. A recording that cannot be saved after
nine attempts raises a notice, for example when recording is off. An incident
marked as a false alarm before its recording is saved keeps no video.

## API and transport contracts

Use an authenticated session on 8971 with the normal Frigate CSRF headers.
Internal anonymous admins are rejected. Responders can use GET /mode, GET
/health, the incidents and every action except deterrence. The rest needs a
named administrator. All paths below use
/api/security-alerts. A disabled service returns 404 to a named admin.

| Method and suffix | Contract |
| --- | --- |
| GET /mode | Effective mode, active override, dry_run and who is on duty |
| GET /settings | Saved settings, whether they wait for a restart, cameras and zones |
| POST /simulate | Mistakes in a draft and who it would tell. Saves and sends nothing |
| DELETE /mode | End the override and follow the schedule |
| POST /mode | JSON {"mode":"armed_home","ttl_seconds":900}, TTL 1 to 86400 |
| GET /health | Latest signals, sustained failures, queue depth, dropped updates and open incidents that are undelivered or unattended |
| GET /incidents and GET /audit | limit 1 to 100 and offset, newest first. Incidents also accept status all, open or closed. Open ones start with those that nobody has taken |
| GET /incidents/{id} | Evidence, delivery summary, journal entries and outbox |
| POST /incidents/{id}/{action} | ack, false_alarm, confirm_threat, resolve, silence or deterrence |
| POST /test-notification | Rate-limited test with no automatic call |

HTTPS gateways receive a version 1 JSON body with job and an Idempotency-Key
header. Verify X-Security-Signature as lowercase hexadecimal HMAC-SHA256 of
the exact bytes. The generic webhook can override the header and carries
incident. No public callback endpoints are required. The PBX must map
operator_[a-z]+ to authenticated private accounts only, with no trunk,
forwarding, emergency routes or transfers. It receives operator, incident
ID and category. Return JSON with the same job and operator plus digit
"1" for ACK, "2" for false alarm, "9" for human confirmation or an empty
string for no answer. Sign the raw response with the PBX key and the same
header. The response must arrive within voice.response_timeout_seconds (default 30, max 90).
A failed request advances the contact list. A successful page without a digit
waits for fallback_seconds. No automatic call to authorities exists.
A relay accepts active and max_duration_seconds. Require an independent
device-side shutdown timer and replay protection. Test network loss before
connecting a load. Software alone cannot de-energize disconnected equipment.

## Operational boundaries

One Frigate process owns /config/security-alerts.db. Back up SQLite including
WAL state, restrict file access and monitor growth. There is no automatic
audit retention by default. Set retention_days (7 to 3650) to delete resolved
and false alarm incidents, and journal rows without an incident, once they are
older than that. Open incidents are always kept. SQL triggers reject updates and deletes but cannot
protect against a privileged file replacement. A crash during dispatch leaves
uncertain work for manual review. Verification and off jobs are replayable.
An ACK before the final dispatch check cancels pending calls. An already
submitted external call cannot be recalled. A lost response may result in a
retry for ordinary notifications. Gateways must deduplicate by job ID.
The bounded in-memory event queue may drop publications under overload. Motion
gives way first. Drops are counted in health, the journal and a notice.
The incident state notified means that messages were scheduled. The delivery
field tells what happened: scheduled, retrying, sent, partial, uncertain,
failed, cancelled or simulated. Messages get eight attempts over about three
minutes. After the third failure with nothing delivered, a pending voice call
is brought forward. If every message fails, or every operator is called without
an answer, an error appears under System health, which needs no channel.
Voice calls do not count against per_minute.
Health uses frame progress, not visual comparison of identical pixels.
Never expose the internal HTTP port or a header-spoofable reverse proxy.
