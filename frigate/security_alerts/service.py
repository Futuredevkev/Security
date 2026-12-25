"""Lifecycle adapter for the Frigate dispatcher and persistent workers."""

import json
import logging
import os
import queue
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests

from frigate.comms.base_communicator import Communicator
from frigate.const import CLIPS_DIR, CONFIG_DIR, RECORD_DIR
from frigate.notices import raise_notice
from frigate.util.env import substitute_frigate_vars

from . import summary
from .channels import (
    AlertChannel,
    DeterrenceActuator,
    DryRunProvider,
    EmailSmtpChannel,
    PushChannel,
    PushClient,
    SipAsteriskProvider,
    SmsChannel,
    TelegramChannel,
    VlmVerifier,
    WebhookChannel,
    WhatsAppChannel,
    fetch_image,
    message,
    post,
    snapshot,
)
from .config import Rule, SecurityAlertsConfig
from .policy import CameraHealthWatchdog, Clock, SecurityPolicyEngine
from .store import IncidentRepository, Record
from .tamper import Sample, ViewGuard

if TYPE_CHECKING:
    from sensors.bridge import Bridge

    from .evidence import RecordingEvidence

logger = logging.getLogger(__name__)

QUEUE_SIZE = 4096
# Motion only helps to correlate audio, so it gives way to detections first
MOTION_LIMIT = QUEUE_SIZE * 3 // 4
# The recording around an incident is complete by then
EVIDENCE_SECONDS = 90
# One lost signal is ordinary, several in a row need a person
HEARTBEAT_FAILURES = 3
VIEW_PROBLEMS = ("camera_obscured", "camera_blurred", "camera_moved")


class SecurityService(Communicator):
    def __init__(
        self,
        config: SecurityAlertsConfig,
        metrics: Mapping[str, Any],
        cameras: Mapping[str, Any],
        broker: Any = None,
        path: str = f"{CONFIG_DIR}/security-alerts.db",
        clock: Clock = time.time,
        evidence: "RecordingEvidence | None" = None,
        push: PushClient | None = None,
    ) -> None:
        self.config = config
        self.metrics = metrics
        self.cameras = cameras
        self.broker = broker
        self.clock = clock
        self.repo = IncidentRepository(path, config, clock)
        self.evidence = evidence
        self.repo.evidence_delay = EVIDENCE_SECONDS
        self.heartbeat_sent: float | None = None
        self.heartbeat_failures = 0
        self.next_review_cleanup = 0.0
        self.review_references: dict[str, Record] = {}
        self.sensors: Bridge | None = None
        if os.getenv("FRIGATE_SENSOR_BRIDGE") == "1":
            try:
                from sensors import bridge

                self.sensors = bridge.Bridge(Path(path).parent, set(cameras), clock)
            except Exception as exc:
                logger.error("Sensor integration unavailable (%s)", type(exc).__name__)
        self.policy = SecurityPolicyEngine(config, clock)
        self.watch = CameraHealthWatchdog(config.offline_threshold_seconds, clock)
        self.watch.failed.update(self.repo.load("outages", []))
        self.guards = self._guards()
        self.view_since: dict[str, float] = {}
        self.verifier = VlmVerifier(config)
        self.verification: threading.Thread | None = None
        self.inbox: queue.Queue[tuple[str, Any]] = queue.Queue(QUEUE_SIZE)
        self.dropped = 0
        self.dropped_reported = 0
        self.unsaved: list[tuple[Rule, Record]] = []
        self.next_purge = 0.0
        self.stop_event = threading.Event()
        self.threads: list[threading.Thread] = []
        self.telegram = TelegramChannel(config)
        self.email = EmailSmtpChannel(config)
        self.preview = DryRunProvider(config)
        devices = PushChannel(config)
        devices.client = push
        self.channels: dict[str, AlertChannel] = {
            "push": devices,
            "sms": SmsChannel(config),
            "whatsapp": WhatsAppChannel(config),
            "preview": self.preview,
            "telegram": self.telegram,
            "clip": self.telegram,
            "email": self.email,
            "voice": SipAsteriskProvider(config),
            "webhook": WebhookChannel(config),
            "on": DeterrenceActuator(config),
            "off": DeterrenceActuator(config),
        }

    def subscribe(self, receiver: Callable) -> None:
        """This observer never injects dispatcher commands."""

    def publish(self, topic: str, payload: Any, retain: bool = False) -> None:
        """Bound memory and never block Frigate's publisher on network or disk."""
        if self.sensors and not retain and topic.endswith("/motion"):
            self.sensors.motion(topic, payload)
        if topic in ("events", "tracked_object_update") or topic.endswith(
            ("/motion", "/audio/yell", "/audio/shatter", "/audio/glass")
        ):
            if topic.endswith("/motion") and self.inbox.qsize() >= MOTION_LIMIT:
                self.dropped += 1
                return
            try:
                self.inbox.put_nowait((topic, payload))
            except queue.Full:
                self.dropped += 1

    def start(self) -> None:
        """Recover pending jobs and start independently scheduled workers."""
        for incident in sorted(self.repo.interrupted):
            if self.repo.delivery(incident) == "uncertain":
                self.report(incident, "undelivered")
        if self.repo.load("running"):
            self.repo.detect("system", "", "unexpected_restart", "high", verify=False)
        with self.repo.transaction():
            self.repo.save("running", True)
        tasks: dict[str, tuple[Callable[[], bool | None], float]] = {
            "events": (self.consume, 0.2),
            "health": (self.health, 2.0),
        }
        if self.sensors:
            tasks["sensors"] = (self.sensors.work, 0.25)
        if self.config.telegram and not self.config.dry_run:
            tasks["callbacks"] = (self.poll, 1.0)
        if self.evidence and self.config.preserve_video and not self.config.dry_run:
            tasks["evidence"] = (partial(self.work, "evidence"), 1.0)
        if self.config.tamper:
            tasks["views"] = (self.look, self.config.tamper.interval_seconds)
        if self.config.heartbeat and not self.config.dry_run:
            tasks["heartbeat"] = (self.beat, self.config.heartbeat.interval_seconds)
        if self.config.summary and not self.config.dry_run:
            tasks["summary"] = (self.summarize, 30.0)
        for name in ["verify", *self.channels]:
            if (
                name in ("verify", "preview")
                or (name == "clip" and self.config.telegram and self.config.public_url)
                or getattr(self.config, name, None)
                or (name in ("on", "off") and self.config.relay)
            ):
                tasks[name] = (partial(self.work, name), 0.25)
        for name, (task, interval) in tasks.items():
            thread = threading.Thread(
                name=f"security-{name}",
                target=self._run,
                args=(task, interval),
                daemon=True,
            )
            self.threads.append(thread)
            thread.start()

    def _run(self, task: Callable[[], bool | None], interval: float) -> None:
        while not self.stop_event.is_set():
            try:
                if task():
                    continue
            except Exception as exc:
                logger.error(
                    "Security worker %s failed (%s)",
                    threading.current_thread().name,
                    type(exc).__name__,
                )
            self.stop_event.wait(interval)

    def stop(self) -> None:
        """Leave interrupted jobs for explicit recovery on the next start."""
        self.stop_event.set()
        deadline = time.monotonic() + self.config.timeout_seconds + 1
        for thread in self.threads:
            thread.join(max(0, deadline - time.monotonic()))
        if not any(t.is_alive() for t in self.threads):
            with self.repo.transaction():
                self.repo.save("running", False)
            self.repo.db.close()
            if self.sensors:
                self.sensors.close()

    def consume(self) -> None:
        """Evaluate occupancy and audio outside the publishing thread."""
        for _ in range(256):
            try:
                topic, payload = self.inbox.get_nowait()
            except queue.Empty:
                break
            if topic in ("events", "tracked_object_update") and isinstance(
                payload, (str, bytes)
            ):
                payload = json.loads(payload)
            self.unsaved.extend((r, {}) for r in self.policy.ingest(topic, payload))
        while self.policy.left:
            # Saved before it leaves the list, like the detections below
            self.repo.stayed(*self.policy.left[0])
            self.policy.left.pop(0)
        override = self.repo.load("override")
        if override and self.clock() >= override["until"]:
            with self.repo.transaction():
                if self.repo.load("override") == override:
                    self.repo.save("override", None)
                    self.repo.audit("", "override_expired", mode=self.policy.mode())
        self.unsaved.extend(self.policy.ready())
        # A detection leaves this list only after storage accepts it
        while self.unsaved:
            try:
                self.evaluate(*self.unsaved[0])
            except sqlite3.Error:
                if len(self.unsaved) > QUEUE_SIZE:
                    self.dropped += len(self.unsaved) - QUEUE_SIZE
                    del self.unsaved[QUEUE_SIZE:]
                raise
            except Exception:
                self.unsaved.pop(0)
                raise
            self.unsaved.pop(0)

    def report(self, incident: str, problem: str) -> None:
        """Show a delivery problem in the web app, which needs no channel."""
        item = self.repo.get(incident)
        logger.error("Security incident %s is %s", incident, problem)
        raise_notice(
            f"security_alert_{problem}",
            scope=incident,
            params={
                "camera": item["camera"],
                "category": item["category"],
                "incident": incident,
            },
        )

    def evaluate(self, rule: Rule, event: Record) -> None:
        """Record a suppression or create an incident at the current mode."""
        if self.policy.mode(self.repo.load("override")) not in rule.modes:
            return
        match = self.policy.authorized(rule, event) if event else None
        if match:
            with self.repo.transaction():
                if self.repo.once(
                    f"{rule.camera}/{rule.zone or ''}/{rule.kind}/{event['id']}"
                ):
                    self.repo.audit(
                        "",
                        "authorized_face",
                        person=match[0],
                        confidence=match[1],
                        event=event["id"],
                        camera=rule.camera,
                        zone=rule.zone,
                    )
            return
        self.repo.detect(
            rule.camera,
            rule.zone or "",
            rule.kind,
            rule.severity,
            event.get("id", ""),
            rule.verify,
            rule_revision=rule.revision,
            correlation=rule.correlation_seconds,
            dwell=rule.min_duration_seconds,
        )

    def _image(self, item: Record) -> bytes:
        if self.config.dry_run:
            return b""
        try:
            return snapshot(item, self.config.timeout_seconds)
        except Exception as exc:
            logger.warning("Security snapshot unavailable (%s)", type(exc).__name__)
            return b""

    def _verify(self, item: Record) -> Record:
        """Bound total latency including DNS, snapshot retrieval and slow responses."""
        if not self.config.vlm or not item["verify"] or self.config.dry_run:
            return self.verifier.verify(item, b"")
        result: queue.Queue[Record] = queue.Queue(1)
        if self.verification and self.verification.is_alive():
            return {"vlm_status": "unavailable"}

        def check() -> None:
            try:
                result.put(self.verifier.verify(item, self._image(item)))
            except Exception as exc:
                logger.warning("Security verifier failed (%s)", type(exc).__name__)
                result.put({"vlm_status": "unavailable"})

        self.verification = threading.Thread(
            target=check, name="security-vision", daemon=True
        )
        self.verification.start()
        try:
            return result.get(timeout=self.config.timeout_seconds)
        except queue.Empty:
            return {"vlm_status": "unavailable"}

    def work(self, channel: str) -> bool:
        """Run one claimed job, keeping network waits outside transactions."""
        job = self.repo.claim(channel)
        if not job:
            return False
        i = job["incident"]
        item = self.repo.get(i)
        if channel == "verify":
            try:
                verdict = self._verify(item)
            except Exception as exc:
                logger.warning(
                    "Security verification unavailable (%s)", type(exc).__name__
                )
                verdict = {"vlm_status": "unavailable"}
            with self.repo.transaction():
                self.repo.notify(i, verdict)
                self.repo.finish(job, True)
            return True
        try:
            if channel == "evidence":
                if not self.evidence:
                    raise RuntimeError("Recorder unavailable")
                saved = self.evidence.save(item)
                with self.repo.transaction():
                    if saved:
                        self.repo.finish(job, True)
                    else:
                        self.repo.postpone(job, 10)
                return True
            adapter = self.preview if self.config.dry_run else self.channels[channel]
            image = self._image(item) if channel in ("email", "telegram") else b""
            if channel == "voice" and self.repo.get(i)["state"] != "escalated":
                with self.repo.transaction():
                    self.repo.db.execute(
                        "UPDATE jobs SET status='cancelled' WHERE id=?", (job["id"],)
                    )
                    self.repo.audit(i, "call_cancelled")
                return True
            answer = adapter.send(job, item, image)
            if answer and channel == "voice" and self.config.voice:
                operator = self.config.voice.contacts[int(job["id"].split(":")[-1])]
                self.repo.action(i, answer, f"sip/{operator}", job["id"])
        except Exception as exc:
            logger.warning(
                "Security delivery %s failed (%s)", channel, type(exc).__name__
            )
            with self.repo.transaction():
                problem = self.repo.finish(job, False)
        else:
            with self.repo.transaction():
                if channel == "telegram" and "clip_index" in job:
                    self.repo.enqueue(i, "clip", 8, job["clip_index"])
                if self.config.dry_run:
                    self.repo.audit(
                        i,
                        "simulated",
                        channel=channel,
                        preview=message(item, self.config),
                    )
                problem = self.repo.finish(job, True)
        if problem and not self.config.dry_run:
            self.report(i, problem)
        return True

    def beat(self) -> None:
        """Tell a receiver outside the store that this recorder is running."""
        target = self.config.heartbeat
        if not target:
            return
        now = self.clock()
        try:
            post(
                str(target.url),
                {"site": target.site, "sent": now},
                self.config.timeout_seconds,
                sign=("X-Heartbeat-Signature", substitute_frigate_vars(target.secret)),
            )
        except Exception:
            self.heartbeat_failures += 1
            if self.heartbeat_failures == HEARTBEAT_FAILURES:
                raise_notice("security_heartbeat_failing")
            raise
        self.heartbeat_sent = now
        self.heartbeat_failures = 0

    def summarize(self) -> None:
        """Send the daily summary to the owner, each channel on its own."""
        state = summary.due(self.repo, self.config)
        if not state or not self.config.summary:
            return
        body = summary.text(
            summary.figures(self.repo, self.watch.failed.copy()), self.config
        )
        sent = []
        for channel in state["left"]:
            try:
                if channel == "telegram":
                    self.telegram.call(
                        "sendMessage",
                        {"chat_id": self.config.summary.telegram, "text": body},
                    )
                elif self.config.email:
                    self.email.deliver(
                        self.config.email.recipient, body.splitlines()[0], body
                    )
                sent.append(channel)
            except Exception as exc:
                logger.warning(
                    "Security summary by %s failed (%s)", channel, type(exc).__name__
                )
        summary.record(self.repo, state, sent)

    def poll(self) -> None:
        """Consume authenticated Bot API updates with a persistent cursor."""
        updates = self.telegram.call(
            "getUpdates",
            {
                "offset": self.repo.load("offset", 0),
                "allowed_updates": ["callback_query"],
                "limit": 20,
            },
        )
        for update in updates:
            query = update.get("callback_query")
            try:
                if query:
                    i, action, actor = self.telegram.authorize(query)
                    self.repo.action(i, action, actor, str(query["id"]))
            except (PermissionError, ValueError, KeyError, TypeError):
                logger.warning("Rejected security callback")
            with self.repo.transaction():
                self.repo.save("offset", update["update_id"] + 1)
            if query:
                self.telegram.call(
                    "answerCallbackQuery", {"callback_query_id": query["id"]}
                )

    def sample(self, key: str, ok: bool) -> None:
        """Publish a single edge per health change."""
        change = self.watch.sample(key, ok)
        if change:
            with self.repo.transaction():
                self.repo.save("outages", sorted(self.watch.failed))
            kind, _, source = change.partition("/")
            if change.endswith("_recovered"):
                source = key.partition("/")[2]
            self.repo.detect(
                source if key.startswith("camera_") else "system",
                source,
                kind,
                "low" if kind.endswith("_recovered") else "high",
                verify=False,
            )

    def _guards(self) -> dict[str, ViewGuard]:
        """Load the usual views and forget problems of cameras no longer watched."""
        tamper = self.config.tamper
        names = tamper.cameras if tamper else []
        for key in list(self.watch.failed):
            kind, _, name = key.partition("/")
            if kind in VIEW_PROBLEMS and name not in names:
                self.watch.failed.discard(key)
        return {
            name: ViewGuard(
                self.repo.load(f"view/{name}", {}),
                tamper.confirm_seconds,
                name in tamper.night_vision,
            )
            for name in names
            if tamper
        }

    def look(self) -> None:
        """Compare what each camera shows with its usual view."""
        for name in self.guards:
            key, camera = f"camera_offline/{name}", self.cameras.get(name)
            if (
                not (camera and camera.enabled)
                or key in self.watch.failed
                or not self.watch.status.get(key)
            ):
                self.view_since.pop(name, None)
                continue
            try:
                image = fetch_image(
                    f"{name}/latest.jpg?height=360", self.config.timeout_seconds
                )
            except requests.RequestException as exc:
                logger.warning("Camera view unavailable (%s)", type(exc).__name__)
                continue
            sample = Sample.read(image)
            if sample:
                self.judge(name, sample)

    def judge(self, name: str, sample: Sample) -> None:
        """Open one incident per lasting problem and close it when the view returns."""
        guard, now = self.guards[name], self.clock()
        active = next(
            (
                f"{k}/{name}"
                for k in VIEW_PROBLEMS
                if f"{k}/{name}" in self.watch.failed
            ),
            None,
        )
        incident = self.repo.load(f"view_incident/{name}")
        if active and not active.startswith("camera_obscured"):
            rows = self.repo.rows("SELECT state FROM incidents WHERE id=?", incident)
            if not rows or rows[0]["state"] in ("resolved", "false_alarm"):
                # A person looked at it, so what it shows now is the usual view
                guard.references.clear()
                self._view_changed(active, False)
                active = None
        view, changed = guard.look(sample, now)
        if changed:
            with self.repo.transaction():
                self.repo.save(f"view/{name}", guard.saved())
        if view in ("dark", "learning"):
            self.view_since.pop(name, None)
        elif (view == "ok") == (active is None):
            # Nothing new: a good view, or a problem that is already known
            self.view_since.pop(name, None)
        elif now - self.view_since.setdefault(name, now) >= guard.confirm:
            self.view_since.pop(name)
            if active:
                self._view_changed(active, False)
                with self.repo.transaction():
                    self.repo.audit(incident or "", "view_restored")
                return
            key = f"camera_{view}/{name}"
            assert self.config.tamper
            created = self.repo.detect(
                name, "", f"camera_{view}", self.config.tamper.severity, verify=False
            )
            with self.repo.transaction():
                self.repo.save(f"view_incident/{name}", created)
            self._view_changed(key, True)

    def _view_changed(self, key: str, failed: bool) -> None:
        (self.watch.failed.add if failed else self.watch.failed.discard)(key)
        with self.repo.transaction():
            self.repo.save("outages", sorted(self.watch.failed))

    def health(self) -> None:
        """Read the same capture and frame metrics used by Frigate."""
        dropped = self.dropped - self.dropped_reported
        if dropped:
            self.dropped_reported += dropped
            logger.warning("Security event queue dropped %d updates", dropped)
            with self.repo.transaction():
                self.repo.audit("", "events_dropped", count=dropped)
            raise_notice("security_events_dropped")
        if self.clock() >= self.next_purge:
            self.next_purge = self.clock() + 3600
            self.repo.purge()
        for name, camera in list(self.cameras.items()):
            if camera.enabled:
                metric = self.metrics.get(name)
                self.sample(
                    f"camera_offline/{name}",
                    bool(
                        metric
                        and metric.camera_fps.value > 0
                        and self.clock() - metric.detection_frame.value < 5
                    ),
                )
        if self.broker is not None:
            client = self.broker.client
            self.sample("mqtt_offline", bool(client and client.is_connected()))
        for path in (RECORD_DIR, CLIPS_DIR):
            try:
                ok = shutil.disk_usage(path).free >= self.config.disk_min_mb * 1024**2
            except OSError:
                ok = False
            self.sample("disk_low/" + path.rsplit("/", 1)[1], ok)
        if self.config.wan_url and not self.config.dry_run:
            try:
                ok = requests.head(
                    str(self.config.wan_url),
                    timeout=self.config.timeout_seconds,
                    allow_redirects=False,
                ).ok
            except requests.RequestException:
                ok = False
            self.sample("wan_offline", ok)
        if (
            self.review_references or os.getenv("FRIGATE_REVIEW_POLICY")
        ) and self.clock() >= self.next_review_cleanup:
            from .review_policy import maintain, policy

            self.next_review_cleanup = self.clock() + 300
            settings = policy() if self.config.dry_run else None
            for key, ref in list(self.review_references.items()):
                if (
                    not settings
                    or ref.get("policy") != settings
                    or key not in settings.keys()
                    or ref["expires"] <= self.clock()
                ):
                    self.review_references.pop(key, None)
            if settings:
                maintain(self.repo, settings)
