"""Deterministic incident policy, delivery, recovery and HTTP contract tests."""

import hashlib
import hmac
import json
import sqlite3
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from frigate.api.security_alerts import router
from frigate.security_alerts.channels import (
    SipAsteriskProvider,
    VlmVerifier,
    message,
    snapshot,
)
from frigate.security_alerts.config import Rule, SecurityAlertsConfig, Voice
from frigate.security_alerts.service import MOTION_LIMIT, QUEUE_SIZE, SecurityService
from frigate.security_alerts.store import (
    NOTIFICATION_ATTEMPTS,
    EscalationStateMachine,
    Record,
)
from frigate.util.env import FRIGATE_ENV_VARS

ENDPOINT = {"url": "https://gateway.example.org/action", "secret": "{FRIGATE_TEST_KEY}"}
CONTACTS = ["operator_alex", "operator_lee"]
VOICE = {**ENDPOINT, "url": "https://pbx.example.org/page", "contacts": CONTACTS}
TELEGRAM = {
    "token": "{FRIGATE_TEST_BOT}",
    "allowed_chat_ids": [-3],
    "allowed_user_ids": [7],
}
EMAIL = dict(
    sender="sender@example.org",
    recipient="owner@example.org",
    password="{FRIGATE_TEST_KEY}",
    host="smtp.example.org",
)
SMS = dict(
    account_sid="AC" + "0" * 32,
    token="{FRIGATE_TEST_KEY}",
    sender="+15005550006",
    recipients=["+59899000001"],
)
WHATSAPP = dict(
    phone_number_id="123456789",
    token="{FRIGATE_TEST_KEY}",
    template="security_incident",
    recipients=["+59899000001"],
)
ADMIN = {"remote-user": "owner", "remote-role": "admin"}
CHANNELS = "frigate.security_alerts.channels."
NOTICE = "frigate.security_alerts.service.raise_notice"


class TestSecurityAlerts(TestCase):
    def setUp(self) -> None:
        self.now = 1000.0
        self.enterContext(
            patch.dict(
                FRIGATE_ENV_VARS,
                FRIGATE_TEST_KEY="sample",
                FRIGATE_TEST_BOT="123:fixture",
            )
        )
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.svc = self.create()
        self.repo = self.svc.repo

    def create(self, path: str = ":memory:", **settings: object) -> SecurityService:
        config = SecurityAlertsConfig(enabled=True, **settings)
        service = SecurityService(config, {}, {}, path=path, clock=lambda: self.now)
        self.addCleanup(service.repo.db.close)
        return service

    def app(self, svc: SecurityService) -> FastAPI:
        app = FastAPI()
        app.include_router(router)
        app.frigate_config = SimpleNamespace(
            auth=SimpleNamespace(
                enabled=True, roles={"admin": [], "viewer": [], "yard": ["cam"]}
            ),
            cameras={"cam": None, "garage": None},
            security_alerts=svc.config,
            proxy=SimpleNamespace(separator=","),
        )
        app.dispatcher = SimpleNamespace(comms=[svc])
        return app

    def on_shift(self, **settings: object) -> SecurityService:
        """Ana attends at any hour and Luis follows her."""
        return self.create(
            dry_run=False,
            telegram={**TELEGRAM, "allowed_chat_ids": [-3, 5]},
            email=EMAIL,
            voice=VOICE,
            responders=[
                dict(name="ana", user="ana", email="ana@example.org"),
                dict(name="luis", telegram_chat_id=5, voice_contact="operator_lee"),
            ],
            shifts=[
                dict(
                    days=list(range(7)),
                    start="00:00",
                    end="00:00",
                    cameras=["cam"],
                    primary=["ana"],
                    backup=["luis"],
                )
            ],
            **settings,
        )

    def alarm(self, svc: SecurityService) -> str:
        i = svc.repo.detect("cam", "wall", "intrusion", "high", "123.1-test")
        assert i
        self.assertTrue(svc.work("verify"))
        return i

    def test_default_and_invalid_configuration(self) -> None:
        self.assertFalse(SecurityAlertsConfig().enabled)
        for bad in (
            {"timezone": "Bad/Zone"},
            {"dry_run": False},
            {"webhook": {**ENDPOINT, "url": "http://example.org"}},
            {"webhook": {**ENDPOINT, "secret": "{FRIGATE_UNKNOWN_TEST}"}},
        ):
            with self.assertRaises(ValidationError):
                self.create(**bad)

    def test_local_day_overnight_holiday_override(self) -> None:
        p = self.create(
            timezone="America/Montevideo",
            schedules=[
                dict(days=[0], start="21:00", end="07:30", mode="armed_away"),
                dict(days=[1], start="10:00", end="11:00", mode="armed_home"),
            ],
            holidays={"2025-01-01": "armed_home"},
        ).policy
        for iso, mode in [
            ("2024-12-30T23:59", "disarmed"),
            ("2024-12-31T00:00", "armed_away"),
            ("2024-12-31T10:29", "armed_away"),
            ("2024-12-31T10:30", "disarmed"),
            ("2024-12-31T13:00", "armed_home"),
            ("2025-01-01T14:00", "armed_home"),
        ]:
            self.now = datetime.fromisoformat(iso + "+00:00").timestamp()
            self.assertEqual(p.mode(), mode)
        override = {"mode": "disarmed", "until": self.now + 1}
        self.assertEqual(p.mode(override), "disarmed")
        self.now += 1
        self.assertEqual(p.mode(override), "armed_home")

    def test_face_requires_confirmed_label_and_confidence(self) -> None:
        svc = self.create(authorized_faces=["Owner"], base_mode="armed_away")
        rule = Rule(camera="cam")
        event = {"id": "one", "sub_label": ["Owner", 0.96]}
        for score in (0.9, 0.95):
            svc.policy.ingest(
                "tracked_object_update",
                dict(type="face", id="one", camera="cam", name="Owner", score=score),
            )
            self.assertEqual(bool(svc.policy.authorized(rule, event)), score >= 0.95)
        self.assertIsNone(svc.policy.authorized(rule, {"id": "one"}))
        for kind in ("glass_shatter", "audio_critical", "sabotage"):
            self.assertIsNone(
                svc.policy.authorized(rule.model_copy(update={"kind": kind}), event)
            )
        svc.evaluate(rule, event)
        self.assertIn(
            "Owner",
            svc.repo.rows("SELECT detail FROM journal WHERE action='authorized_face'")[
                0
            ]["detail"],
        )
        self.assertFalse(svc.repo.rows("SELECT id FROM incidents"))

    def test_continuous_dwell_and_exit(self) -> None:
        svc = self.create(
            rules=[dict(camera="cam", zone="wall", min_duration_seconds=4)],
            base_mode="armed_home",
        )
        event = dict(id="one", camera="cam", label="person", current_zones=["wall"])
        for delta, zones in [(0, ["wall"]), (2, []), (1, ["wall"])]:
            self.now += delta
            event["current_zones"] = zones
            svc.publish("events", json.dumps({"type": "update", "after": event}))
            svc.consume()
        self.now += 3
        svc.consume()
        self.assertFalse(svc.work("verify"))
        self.now += 1
        svc.consume()
        self.assertTrue(svc.work("verify"))

    def test_audio_requires_recent_same_camera_activity(self) -> None:
        p = self.create(
            rules=[dict(camera="cam", kind="glass_shatter", correlation_seconds=3)]
        ).policy
        p.ingest("other/motion", "ON")
        self.assertFalse(p.ingest("cam/audio/glass", "ON"))
        p.ingest("cam/motion", "ON")
        self.now += 3
        self.assertTrue(p.ingest("cam/audio/shatter", "ON"))
        self.now += 1
        self.assertFalse(p.ingest("cam/audio/shatter", "ON"))

    def test_structured_verification_and_fail_safe(self) -> None:
        svc = self.create(vlm={**ENDPOINT, "model": "vision"})
        verdict = dict(
            threat_detected=True,
            category="intrusion",
            confidence=0.9,
            summary="wall",
            recommended_severity="high",
        )
        item = svc.repo.get(self.alarm(svc))
        verifier = VlmVerifier(svc.config)
        with patch(CHANNELS + "post") as request:
            for value, status in [
                (verdict, "verified"),
                ({**verdict, "confidence": 2}, "invalid_response"),
                ({**verdict, "threat_detected": "true"}, "invalid_response"),
            ]:
                request.return_value = (
                    json.dumps(
                        {"choices": [{"message": {"content": json.dumps(value)}}]}
                    ),
                    "",
                )
                self.assertEqual(verifier.verify(item, b"jpeg")["vlm_status"], status)
            request.return_value = (b"{", "")
            self.assertEqual(
                verifier.verify(item, b"jpeg")["vlm_status"], "invalid_response"
            )
            for error in (TimeoutError(), ConnectionError(), OSError("HTTP error")):
                request.side_effect = error
                self.assertEqual(
                    verifier.verify(item, b"jpeg")["vlm_status"], "unavailable"
                )
        self.assertIn("no verificado por IA", message(item, svc.config))
        self.assertTrue(svc.work("preview"))

    def test_cooldown_groups_updates_and_rejects_replays(self) -> None:
        i = self.alarm(self.svc)
        self.assertEqual(self.repo.detect("cam", "wall", "intrusion", "high", "new"), i)
        self.now += 91
        self.assertIsNone(self.repo.detect("cam", "wall", "intrusion", "high", "new"))
        self.assertNotEqual(
            self.repo.detect("cam", "wall", "intrusion", "high", "another"), i
        )

    def test_transitions_and_append_only_journal(self) -> None:
        i = self.alarm(self.svc)
        with self.assertRaises(ValueError):
            EscalationStateMachine.check("detected", "escalated", "system")
        for action in ("ack", "confirm_threat", "resolve"):
            self.repo.action(i, action, "admin/owner")
        self.assertEqual(self.repo.get(i)["state"], "resolved")
        with self.assertRaises(ValueError):
            self.repo.action(i, "false_alarm", "admin/owner")
        with self.assertRaises(sqlite3.IntegrityError), self.repo.transaction():
            self.repo.db.execute("DELETE FROM journal")

    def test_emergency_dispatch_is_impossible(self) -> None:
        for target in ("911", "112", "+598911", "sip:police", "operator_911"):
            with self.assertRaises(ValidationError):
                Voice(**ENDPOINT, contacts=[target])
        svc = self.create(voice=VOICE)
        svc.config.voice.contacts[0] = "911"
        with self.assertRaises(ValueError):
            SipAsteriskProvider(svc.config).send({"id": "job:0"}, {}, b"")
        i = self.alarm(svc)
        for action in ("confirm_threat", "police"):
            with self.assertRaises(ValueError):
                svc.repo.action(i, action, "system")

    def test_ack_during_timer_claim_wins(self) -> None:
        svc = self.create(voice=VOICE)
        i = self.alarm(svc)
        self.now += 60
        claimed = threading.Event()
        release = threading.Event()
        original = svc.repo.claim

        def claim(channel: str) -> Record | None:
            job = original(channel)
            claimed.set()
            release.wait(5)
            return job

        with (
            patch.object(svc.repo, "claim", side_effect=claim),
            patch.object(svc.preview, "send") as send,
        ):
            worker = threading.Thread(target=svc.work, args=("voice",))
            worker.start()
            self.assertTrue(claimed.wait(5))
            svc.repo.action(i, "ack", "admin/owner")
            release.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
            send.assert_not_called()
        self.assertFalse(svc.work("voice"))

    def test_restart_and_fallback_do_not_replay(self) -> None:
        path = self.tmp + "/state.db"
        svc = self.create(path, voice=VOICE)
        i = self.alarm(svc)
        svc.work("preview")
        self.now += 60
        self.assertTrue(svc.work("voice"))
        svc.repo.db.close()
        svc = self.create(path, voice=VOICE)
        self.assertFalse(svc.work("preview"))
        self.assertFalse(svc.work("voice"))
        self.now += 45
        self.assertTrue(svc.work("voice"))
        self.assertFalse(svc.work("voice"))
        self.assertEqual(svc.repo.get(i)["state"], "escalated")

    def test_health_hysteresis_with_mocked_disk_and_broker(self) -> None:
        svc = self.svc
        svc.broker = Mock()
        svc.broker.client.is_connected.return_value = False
        with patch(
            "frigate.security_alerts.service.shutil.disk_usage",
            return_value=SimpleNamespace(free=10**12),
        ):
            svc.health()
            self.now += 29
            svc.health()
            self.assertFalse(svc.repo.rows("SELECT * FROM incidents"))
            self.now += 1
            svc.health()
            svc.broker.client.is_connected.return_value = True
            svc.health()
            svc.health()
        self.assertEqual(len(svc.repo.rows("SELECT * FROM incidents")), 2)

    def test_camera_microcut_and_recovery(self) -> None:
        for delta, ok in [
            (0, False),
            (1, True),
            (1, False),
            (30, False),
            (5, False),
            (1, True),
            (1, True),
        ]:
            self.now += delta
            self.svc.sample("camera_offline/cam", ok)
        self.assertEqual(
            [
                r["scope"]
                for r in self.repo.rows("SELECT scope FROM incidents ORDER BY rowid")
            ],
            ["cam/cam/camera_offline", "cam/cam/camera_recovered"],
        )

    def test_dry_run_actuator_lease_and_idempotence(self) -> None:
        svc = self.create(
            relay=ENDPOINT, telegram=TELEGRAM, voice=VOICE, webhook=ENDPOINT
        )
        with (
            patch(CHANNELS + "post") as network,
            patch("frigate.security_alerts.service.snapshot") as media,
        ):
            i = self.alarm(svc)
            for _ in range(2):
                svc.repo.action(i, "deterrence", "telegram/7", "same")
            for channel in ("telegram", "webhook", "on"):
                self.assertTrue(svc.work(channel))
            self.assertFalse(svc.work("off"))
            self.now += 15
            self.assertTrue(svc.work("off"))
            self.assertFalse(svc.work("off"))
            self.now += 45
            self.assertTrue(svc.work("voice"))
            network.assert_not_called()
            media.assert_not_called()

    def test_callback_identity_and_replay(self) -> None:
        svc = self.create(telegram=TELEGRAM)
        i = self.alarm(svc)
        query = {
            "id": "one",
            "data": i + ":ack",
            "from": {"id": 7, "is_bot": False},
            "message": {"chat": {"id": -3}},
        }
        for chat, user in [(-4, 7), (-3, 8)]:
            with self.assertRaises(PermissionError):
                svc.telegram.authorize(
                    {
                        **query,
                        "from": {"id": user, "is_bot": False},
                        "message": {"chat": {"id": chat}},
                    }
                )
        with patch.object(
            svc.telegram,
            "call",
            return_value=[{"update_id": 3, "callback_query": query}],
        ):
            svc.poll()
            svc.poll()
        self.assertEqual(
            len(svc.repo.rows("SELECT * FROM journal WHERE action='acknowledged'")), 1
        )

    def test_signed_operator_reply(self) -> None:
        svc = self.create(voice=VOICE)
        provider = SipAsteriskProvider(svc.config)
        raw = json.dumps(dict(job="job:0", operator=CONTACTS[0], digit="9")).encode()
        with patch.object(provider, "signed", return_value=(raw, "bad")) as signed:
            with self.assertRaises(PermissionError):
                provider.send(
                    {"id": "job:0"}, {"id": "i", "category": "intrusion"}, b""
                )
            signed.return_value = (
                raw,
                hmac.new(b"sample", raw, hashlib.sha256).hexdigest(),
            )
            self.assertEqual(
                provider.send(
                    {"id": "job:0"}, {"id": "i", "category": "intrusion"}, b""
                ),
                "confirm_threat",
            )

    def test_no_traversal_or_external_media_urls(self) -> None:
        with patch(CHANNELS + "requests.Session") as session:
            for event in ("../secrets", "https://example.org", "1.2-abc/../../"):
                self.assertFalse(snapshot({"event": event, "camera": "cam"}, 1))
            session.assert_not_called()

    def test_backoff_rate_limit_and_sanitized_failure(self) -> None:
        svc = self.create(webhook=ENDPOINT, dry_run=False, per_minute=1)
        self.alarm(svc)
        with (
            patch(CHANNELS + "post", side_effect=OSError("private-value")),
            self.assertLogs("frigate.security_alerts", level="WARNING") as log,
        ):
            self.assertTrue(svc.work("webhook"))
            self.now += 5
            self.assertFalse(svc.work("webhook"))
            self.now += 60
            self.assertTrue(svc.work("webhook"))
        self.assertNotIn("private-value", str(log.output))

    def test_api_admin_mode_actions_and_redaction(self) -> None:
        app = self.app(self.create(telegram=TELEGRAM))
        with TestClient(app, base_url="https://testserver/security-alerts/") as client:
            for headers in (
                {},
                {**ADMIN, "remote-user": "anonymous"},
                {**ADMIN, "remote-role": "viewer"},
            ):
                self.assertEqual(client.get("mode", headers=headers).status_code, 403)
            client.headers.update(ADMIN)
            self.assertEqual(
                client.post(
                    "mode", json={"mode": "armed_home", "ttl_seconds": 10}
                ).json()["mode"],
                "armed_home",
            )
            self.now += 10
            self.assertEqual(client.get("mode").json()["mode"], "disarmed")
            i = client.post("test-notification").json()["id"]
            app.dispatcher.comms[0].work("verify")
            self.assertEqual(client.post(f"incidents/{i}/ack").status_code, 200)
            self.assertEqual(client.post(f"incidents/{i}/police").status_code, 422)
            for url in ("health", "incidents", "audit", f"incidents/{i}"):
                resp = client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertNotIn("123:fixture", resp.text)

    def test_api_lists_open_incidents_and_clears_override(self) -> None:
        svc = self.svc
        closed = self.alarm(svc)
        svc.repo.action(closed, "resolve", "admin/owner")
        opened = svc.repo.detect("cam", "door", "intrusion", "high")
        app = self.app(svc)
        client = TestClient(app, headers=ADMIN)
        base = "/security-alerts"
        listed = {
            status: [
                item["id"]
                for item in client.get(f"{base}/incidents?status={status}").json()
            ]
            for status in ("all", "open", "closed")
        }
        self.assertEqual(
            listed, {"all": [opened, closed], "open": [opened], "closed": [closed]}
        )
        item = client.get(f"{base}/incidents?status=open").json()[0]
        self.assertEqual(
            [item[k] for k in ("camera", "zone", "category", "severity", "delivery")],
            ["cam", "door", "intrusion", "high", "none"],
        )
        self.assertEqual(client.get(f"{base}/health").json()["open"], 1)
        client.post(f"{base}/mode", json={"mode": "armed_away", "ttl_seconds": 60})
        self.assertEqual(client.get(f"{base}/mode").json()["mode"], "armed_away")
        for _ in range(2):
            reply = client.delete(f"{base}/mode").json()
            self.assertEqual((reply["mode"], reply["override"]), ("disarmed", None))
        self.assertEqual(
            len(svc.repo.rows("SELECT 1 FROM journal WHERE action='override_cleared'")),
            1,
        )

    def test_api_rejects_disabled_auth_and_missing_service(self) -> None:
        app = self.app(self.svc)
        app.frigate_config.auth.enabled = False
        app.dispatcher.comms.clear()
        with TestClient(app, headers=ADMIN) as client:
            self.assertEqual(client.get("/security-alerts/health").status_code, 403)
            app.frigate_config.auth.enabled = True
            self.assertEqual(client.get("/security-alerts/health").status_code, 404)

    def test_disabled_simulation_jobs_cannot_become_live(self) -> None:
        path = self.tmp + "/sim.db"
        svc = self.create(path, voice=VOICE)
        i = self.alarm(svc)
        svc.repo.action(i, "silence", "admin/owner")
        svc.repo.db.close()
        live = self.create(path, voice=VOICE, webhook=ENDPOINT, dry_run=False)
        self.now += 61
        self.assertFalse(live.work("voice"))
        self.assertIsNone(live.repo.load("mute/cam/wall"))
        self.assertNotEqual(
            i, live.repo.detect("cam", "wall", "intrusion", "high", "different")
        )

    def test_telegram_updates_original_message_only_after_clip(self) -> None:
        svc = self.create(
            telegram=TELEGRAM,
            public_url="https://frigate.example.org:8971",
            dry_run=False,
        )
        self.alarm(svc)
        with (
            patch.object(svc, "_image", return_value=b"photo"),
            patch.object(svc.telegram, "call", return_value={"message_id": 15}) as send,
            patch(CHANNELS + "clip_ready", return_value=True),
        ):
            self.assertTrue(svc.work("telegram"))
            self.assertEqual(send.call_args.args[0], "sendPhoto")
            self.assertFalse(svc.work("clip"))
            self.now += 8
            self.assertTrue(svc.work("clip"))
            self.assertEqual(send.call_args.args[0], "editMessageReplyMarkup")
            self.assertEqual(send.call_args.args[1]["message_id"], 15)
            self.assertIn("/api/events/123.1-test/clip.mp4", str(send.call_args))

    def test_smtp_tls_html_escaping_and_attachment(self) -> None:
        svc = self.create(email=EMAIL, dry_run=False)
        item = svc.repo.get(self.alarm(svc))
        item.update(vlm_status="verified", verdict={"summary": "<b>unsafe</b>"})
        with patch(CHANNELS + "smtplib.SMTP") as smtp:
            svc.channels["email"].send({"id": "x:email:"}, item, b"photo")
            server = smtp.return_value.__enter__.return_value
            server.starttls.assert_called_once()
            mail = server.send_message.call_args.args[0]
            self.assertIn("&lt;b&gt;", mail.get_body(("html",)).get_content())
            self.assertEqual(
                next(mail.iter_attachments()).get_payload(decode=True), b"photo"
            )

    def test_webhook_signature_covers_exact_bytes(self) -> None:
        svc = self.create(webhook=ENDPOINT, dry_run=False)
        self.alarm(svc)
        with patch(CHANNELS + "http.client.HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b""
            svc.work("webhook")
            _, _, body, headers = conn.return_value.request.call_args.args
            self.assertEqual(
                headers["X-Security-Signature"],
                hmac.new(b"sample", body, hashlib.sha256).hexdigest(),
            )
            self.assertEqual(json.loads(body)["version"], 1)
            self.assertNotIn(b"sample", body)

    def test_unavailable_verifier_still_notifies_and_escalates(self) -> None:
        svc = self.create(
            webhook=ENDPOINT,
            dry_run=False,
            voice=VOICE,
            vlm={**ENDPOINT, "model": "vision"},
        )
        with (
            patch.object(svc, "_image", return_value=b"image"),
            patch(CHANNELS + "post", side_effect=TimeoutError()),
        ):
            i = self.alarm(svc)
        self.assertEqual(svc.repo.get(i)["vlm_status"], "unavailable")
        self.assertEqual(
            [
                job["channel"]
                for job in svc.repo.rows(
                    "SELECT channel FROM jobs WHERE status='pending' ORDER BY channel"
                )
            ],
            ["evidence", "voice", "webhook"],
        )

    def test_failed_first_operator_falls_back_and_ack_stops_calls(self) -> None:
        svc = self.create(webhook=ENDPOINT, dry_run=False, voice=VOICE)
        i = self.alarm(svc)
        self.now += 60
        with (
            patch.object(
                svc.channels["voice"], "send", side_effect=[OSError(), "ack"]
            ) as send,
            self.assertLogs("frigate.security_alerts", level="WARNING"),
        ):
            self.assertTrue(svc.work("voice"))
            self.assertTrue(svc.work("voice"))
            self.assertFalse(svc.work("voice"))
            self.assertEqual(send.call_count, 2)
        self.assertEqual(svc.repo.get(i)["state"], "acknowledged")

    def test_phone_channels_reach_the_right_person(self) -> None:
        """Numbers and accounts are resolved late and stay out of the store."""
        device = Mock()
        device.deliver.return_value = True
        svc = self.create(
            dry_run=False,
            public_url="https://nvr.example.org",
            push={"users": ["owner"]},
            sms=SMS,
            whatsapp=WHATSAPP,
            responders=[
                dict(name="ana", user="ana1", push=True, sms="+59899000003"),
                dict(name="luis", whatsapp="+59899000004"),
            ],
            shifts=[
                dict(
                    days=list(range(7)),
                    start="00:00",
                    end="00:00",
                    cameras=["cam"],
                    primary=["ana", "luis"],
                )
            ],
        )
        svc.channels["push"].client = device
        with patch(CHANNELS + "post", return_value=(b"{}", "")) as request:
            i = self.alarm(svc)
            for channel in ("push", "sms", "whatsapp"):
                self.assertTrue(svc.work(channel))
                self.assertFalse(svc.work(channel))
            self.assertEqual(device.deliver.call_args.args[:2], ("ana1", "cam"))
            self.assertEqual(device.deliver.call_args.args[4], f"/incidents?id={i}")
            text, template = (call.args[1] for call in request.call_args_list)
            self.assertEqual(text["To"], "+59899000003")
            self.assertIn(f"https://nvr.example.org/incidents?id={i}", text["Body"])
            self.assertEqual(template["to"], "59899000004")
            self.assertEqual(svc.repo.delivery(i), "sent")

            # Nobody covers the garage, so the usual recipients are told
            other = svc.repo.detect("garage", "", "intrusion", "high", "9.9-test")
            assert other
            svc.work("verify")
            for channel in ("push", "sms", "whatsapp"):
                self.assertTrue(svc.work(channel))
            self.assertEqual(device.deliver.call_args.args[0], "owner")
            self.assertEqual(request.call_args_list[2].args[1]["To"], "+59899000001")
        stored = "".join(svc.repo.db.iterdump())
        self.assertNotIn("+59899", stored)

    def test_push_without_a_device_counts_as_undelivered(self) -> None:
        svc = self.create(dry_run=False, push={"users": ["owner"]})
        svc.channels["push"].client = Mock(deliver=Mock(return_value=False))
        i = self.alarm(svc)
        with patch(NOTICE):
            for _ in range(8):
                self.assertTrue(svc.work("push"))
                self.now += 600
        self.assertEqual(svc.repo.delivery(i), "failed")

    def test_rejects_incomplete_phone_channels(self) -> None:
        for bad in (
            {"sms": {**SMS, "messaging_service_sid": "MG" + "0" * 32}},
            {"sms": {**SMS, "recipients": ["099123456"]}},
            {"responders": [dict(name="ana", push=True)]},
            {"responders": [dict(name="ana", sms="+59899000001")]},
            {"push": {"users": ["a:b"]}},
        ):
            with self.assertRaises(ValidationError):
                self.create(**bad)

    def test_simulation_explains_every_rule_without_side_effects(self) -> None:
        svc = self.on_shift(
            timezone="America/Montevideo",
            base_mode="armed_away",
            schedules=[
                dict(days=[0], start="09:00", end="18:00", mode="disarmed"),
            ],
            rules=[
                dict(camera="cam", min_duration_seconds=5),
                dict(camera="cam", zone="wall", severity="critical"),
                dict(camera="cam"),
                dict(camera="garage"),
            ],
        )
        app = self.app(svc)
        app.frigate_config.check_security_alerts = Mock(
            side_effect=ValueError("Unknown security alert camera or zone")
        )
        client = TestClient(app, headers=ADMIN)
        draft = svc.config.model_dump(mode="json")
        draft["telegram"]["token"] = "{FRIGATE_NOT_SET_YET}"
        case = dict(camera="cam", seconds=1, at="2024-12-30T20:00")

        def ask(**changes: object) -> dict:
            response = client.post(
                "/security-alerts/simulate",
                json={"settings": draft, "case": {**case, **changes}},
            )
            self.assertEqual(response.status_code, 200, response.text)
            return dict(response.json())

        night = ask()
        self.assertIn("FRIGATE_NOT_SET_YET", night["problems"][0]["message"])
        rules = night["outcome"]["rules"]
        self.assertEqual(
            [r["result"] for r in rules], ["duration", "zone", "alert"], rules
        )
        self.assertEqual(
            rules[2]["messages"],
            [
                dict(after=0, channel="email", who="ana", backup=False),
                dict(after=60, channel="telegram", who="luis", backup=True),
            ],
        )
        self.assertEqual(
            rules[2]["calls"]["contacts"], ["operator_lee", "operator_alex"]
        )
        both = ask(zone="wall", seconds=9)["outcome"]["rules"]
        self.assertEqual([r["result"] for r in both], ["alert", "alert", "grouped"])
        day = ask(at="2024-12-30T12:00")["outcome"]
        self.assertEqual(day["mode"], "disarmed")
        self.assertEqual(day["rules"][2]["result"], "mode")

        draft["telegram"]["token"] = "{FRIGATE_TEST_BOT}"
        self.assertEqual(
            ask()["problems"][0]["message"], "Unknown security alert camera or zone"
        )
        draft["rules"][0]["severity"] = "huge"
        broken = ask()
        self.assertEqual(broken["problems"][0]["field"], "rules.0.severity")
        self.assertNotIn("huge", json.dumps(broken))
        self.assertIsNone(broken["outcome"])
        self.assertFalse(svc.repo.rows("SELECT id FROM incidents"))
        viewer = {"remote-user": "ana", "remote-role": "viewer"}
        for call in (
            client.post(
                "/security-alerts/simulate", json={"settings": {}}, headers=viewer
            ),
            client.get("/security-alerts/settings", headers=viewer),
        ):
            self.assertEqual(call.status_code, 403)

    def test_saved_settings_wait_for_a_restart(self) -> None:
        svc = self.create(base_mode="armed_home")
        app = self.app(svc)
        app.frigate_config.cameras = {"cam": SimpleNamespace(zones={"wall": None})}
        client = TestClient(app, headers=ADMIN)
        root = self.enterContext(tempfile.TemporaryDirectory())
        file = Path(root) / "config.yml"
        with patch(
            "frigate.api.security_alerts.find_config_file", return_value=str(file)
        ):
            for text, restart in (
                ("security_alerts: {enabled: true, base_mode: armed_home}", False),
                ("security_alerts: {enabled: true, base_mode: disarmed}", True),
                ("security_alerts: {enabled: maybe}", False),
                ("security_alerts: [", False),
            ):
                file.write_text(text)
                result = client.get("/security-alerts/settings").json()
                self.assertEqual(result["restart_required"], restart, text)
        self.assertEqual(result["settings"]["base_mode"], "armed_home")
        self.assertEqual(result["cameras"], [{"name": "cam", "zones": ["wall"]}])

    def jobs(self, svc: SecurityService, i: str) -> dict[str, tuple[str, float]]:
        """List the messages and calls of an incident with their waits."""
        return {
            row["id"].partition(":")[2]: (row["status"], row["due"] - self.now)
            for row in svc.repo.rows(
                "SELECT * FROM jobs WHERE incident=? AND channel IN ('telegram','email','voice')",
                i,
            )
        }

    def test_shift_decides_who_is_told_and_who_follows(self) -> None:
        svc = self.on_shift()
        i = self.alarm(svc)
        self.assertEqual(
            self.jobs(svc, i),
            {
                "email:ana": ("pending", 0),
                "telegram:backup:5": ("pending", 60),
                "voice:1": ("pending", 60),
            },
        )
        self.assertEqual(
            svc.repo.get(i)["duty"], {"primary": ["ana"], "backup": ["luis"]}
        )
        with patch(CHANNELS + "smtplib.SMTP") as smtp:
            self.assertTrue(svc.work("email"))
            server = smtp.return_value.__enter__.return_value
            self.assertEqual(
                server.send_message.call_args.args[0]["To"], "ana@example.org"
            )
        self.assertEqual(svc.repo.delivery(i), "sent")
        self.assertFalse(svc.work("telegram"))
        svc.repo.action(i, "ack", "responder/ana")
        self.now += 60
        self.assertFalse(svc.work("telegram"))
        self.assertEqual(self.jobs(svc, i)["telegram:backup:5"][0], "cancelled")

        # Nobody is on duty for this camera, so the usual recipients are told
        other = svc.repo.detect("garage", "", "intrusion", "high")
        assert other
        svc.work("verify")
        self.assertEqual(
            set(self.jobs(svc, other)),
            {"telegram:-3", "telegram:5", "email:", "voice:0"},
        )

    def test_failed_messages_bring_the_backup_forward(self) -> None:
        svc = self.on_shift(backup_after_seconds=3600)
        i = self.alarm(svc)
        with (
            patch.object(svc.channels["email"], "send", side_effect=OSError()),
            patch.object(svc.channels["telegram"], "send") as told,
            self.assertLogs("frigate.security_alerts", level="WARNING"),
        ):
            for _ in range(3):
                self.assertTrue(svc.work("email"))
                self.assertFalse(told.called)
                self.now += 70
            self.assertTrue(svc.work("telegram"))
        self.assertEqual(told.call_args.args[0]["id"], f"{i}:telegram:backup:5")
        self.assertEqual(svc.repo.delivery(i), "partial")

    def test_calls_follow_the_shift_and_then_everyone_else(self) -> None:
        svc = self.on_shift()
        i = self.alarm(svc)
        self.now += 60
        with (
            patch.object(svc.channels["voice"], "send", side_effect=OSError()) as call,
            patch(NOTICE),
            self.assertLogs("frigate.security_alerts", level="WARNING"),
        ):
            while svc.work("voice"):
                self.now += 60
        self.assertEqual(
            [args.args[0]["id"] for args in call.call_args_list],
            [f"{i}:voice:1", f"{i}:voice:0"],
        )

    def test_responder_settings_must_reach_someone(self) -> None:
        shift = dict(days=[0], start="08:00", end="09:00", primary=["ana"])
        for bad in (
            dict(responders=[dict(name="ana")]),
            dict(responders=[dict(name="ana", user="a"), dict(name="b", user="a")]),
            dict(responders=[dict(name="ana", telegram_chat_id=9)], telegram=TELEGRAM),
            dict(responders=[dict(name="ana", voice_contact="operator_x")]),
            dict(responders=[dict(name="ana", email="a@example.org")]),
            dict(shifts=[shift]),
        ):
            with self.subTest(bad), self.assertRaises(ValidationError):
                self.create(**bad)

    def test_responder_attends_only_visible_cameras(self) -> None:
        svc = self.on_shift()
        svc.watch.failed.update({"camera_offline/garage", "camera_offline/cam"})
        own = self.alarm(svc)
        other = svc.repo.detect("garage", "", "intrusion", "high")
        equipment = svc.repo.detect("system", "", "disk_low", "high")
        base = "/security-alerts/"
        app = self.app(svc)
        person = TestClient(app, headers={"remote-user": "ana", "remote-role": "yard"})
        listed = person.get(base + "incidents").json()
        self.assertEqual([item["id"] for item in listed], [own])
        health = person.get(base + "health").json()
        self.assertEqual(
            (health["failed"], health["open"]), (["camera_offline/cam"], 1)
        )
        self.assertEqual(
            person.get(base + "mode").json()["duty"],
            {"primary": ["ana"], "backup": ["luis"]},
        )
        for hidden in (other, equipment, "0" * 32):
            self.assertEqual(person.get(f"{base}incidents/{hidden}").status_code, 404)
            self.assertEqual(
                person.post(f"{base}incidents/{hidden}/ack").status_code, 404
            )
        self.assertEqual(
            person.post(f"{base}incidents/{own}/deterrence").status_code, 403
        )
        self.assertEqual(
            person.post(f"{base}incidents/{own}/confirm_threat").json()["state"],
            "confirmed_threat",
        )
        self.assertTrue(
            svc.repo.rows("SELECT 1 FROM journal WHERE actor='responder/ana'")
        )

        whole = TestClient(app, headers={"remote-user": "ana", "remote-role": "viewer"})
        self.assertEqual(len(whole.get(base + "incidents").json()), 3)
        # Unattended incidents come first
        self.assertEqual(
            whole.get(base + "incidents?status=open").json()[-1]["id"], own
        )

        stranger = TestClient(
            app, headers={"remote-user": "other", "remote-role": "viewer"}
        )
        for method, path in (
            (
                method,
                route.path.replace("{incident_id}", own).replace("{action}", "ack"),
            )
            for route in router.routes
            for method in route.methods
        ):
            with self.subTest(method + path):
                self.assertEqual(stranger.request(method, path).status_code, 403)
        for method, path in (
            ("POST", "mode"),
            ("DELETE", "mode"),
            ("GET", "audit"),
            ("POST", "learning"),
            ("POST", "test-notification"),
        ):
            with self.subTest(method + path):
                self.assertEqual(whole.request(method, base + path).status_code, 403)

    def test_silence_expires_and_false_alarm_cancels_escalation(self) -> None:
        svc = self.create(voice=VOICE)
        i = self.alarm(svc)
        svc.repo.action(i, "silence", "admin/owner")
        svc.repo.action(i, "false_alarm", "admin/owner")
        self.now += 899
        self.assertFalse(svc.work("voice"))
        self.assertIsNone(svc.repo.detect("cam", "wall", "intrusion", "high", "next"))
        self.now += 1
        self.assertIsNotNone(
            svc.repo.detect("cam", "wall", "intrusion", "high", "later")
        )

    def test_critical_call_and_independent_actuator_shutdown(self) -> None:
        svc = self.create(
            voice={**VOICE, "immediate_critical": True}, relay=ENDPOINT, per_minute=2
        )
        i = svc.repo.detect("cam", "", "glass_shatter", "critical")
        svc.work("verify")
        self.assertTrue(svc.work("voice"))
        svc.repo.action(i, "deterrence", "admin/owner")
        self.assertTrue(svc.work("on"))
        self.now += 15
        self.assertTrue(svc.work("off"))

    def test_inflight_job_after_crash_is_audited_not_repeated(self) -> None:
        path = self.tmp + "/crash.db"
        svc = self.create(path, webhook=ENDPOINT)
        self.alarm(svc)
        self.assertTrue(svc.repo.claim("webhook"))
        svc.repo.db.close()
        new = self.create(path, webhook=ENDPOINT)
        self.assertFalse(new.work("webhook"))
        self.assertEqual(
            len(new.repo.rows("SELECT * FROM journal WHERE action='uncertain'")), 1
        )

    def test_dispatcher_start_process_stop_and_clean_restart(self) -> None:
        path = self.tmp + "/lifecycle.db"
        svc = self.create(path, base_mode="armed_away", rules=[{"camera": "cam"}])
        sent = threading.Event()
        with (
            patch.object(svc, "health"),
            patch.object(svc.preview, "send", side_effect=lambda *_: sent.set()),
        ):
            svc.publish(
                "events",
                json.dumps(
                    {
                        "type": "new",
                        "after": {
                            "id": "123.2-id",
                            "camera": "cam",
                            "label": "person",
                            "current_zones": [],
                        },
                    }
                ),
            )
            svc.start()
            try:
                self.assertTrue(sent.wait(5))
            finally:
                svc.stop()
        self.assertFalse(any(t.is_alive() for t in svc.threads))
        reopened = self.create(path)
        self.assertFalse(reopened.repo.load("running"))
        self.assertFalse(reopened.work("preview"))

    def test_unexpected_restart_emits_one_health_incident(self) -> None:
        with self.repo.transaction():
            self.repo.save("running", True)
        with patch("frigate.security_alerts.service.threading.Thread") as thread:
            thread.return_value.is_alive.return_value = False
            self.svc.start()
            self.assertEqual(
                len(
                    self.repo.rows(
                        "SELECT * FROM incidents WHERE scope='system//unexpected_restart'"
                    )
                ),
                1,
            )
            self.svc.stop()

    def test_invalid_callback_does_not_change_incident(self) -> None:
        svc = self.create(telegram=TELEGRAM)
        i = self.alarm(svc)
        query = {
            "id": "two",
            "data": i + ":confirm_threat",
            "from": {"id": 7, "is_bot": False},
            "message": {"chat": {"id": -4}},
        }
        with (
            patch.object(
                svc.telegram,
                "call",
                return_value=[{"update_id": 4, "callback_query": query}],
            ),
            self.assertLogs("frigate.security_alerts", level="WARNING"),
        ):
            svc.poll()
        self.assertEqual(svc.repo.get(i)["state"], "notified")

    def test_relay_sends_expiring_lease_and_off_retries(self) -> None:
        svc = self.create(relay=ENDPOINT, webhook=ENDPOINT, dry_run=False)
        i = self.alarm(svc)
        svc.repo.action(i, "deterrence", "admin/owner")
        with patch(
            CHANNELS + "post", side_effect=[(b"", ""), OSError(), (b"", "")]
        ) as post:
            svc.work("on")
            self.assertEqual(post.call_args.args[1]["max_duration_seconds"], 15)
            self.now += 15
            with self.assertLogs("frigate.security_alerts", level="WARNING"):
                svc.work("off")
            self.now += 3
            self.assertTrue(svc.work("off"))
            self.assertFalse(post.call_args.args[1]["active"])
            self.assertFalse(svc.work("off"))

    def fail(self, svc: SecurityService, channel: str, times: int) -> None:
        """Exhaust delivery attempts, letting each retry become due."""
        with (
            patch.object(svc.channels[channel], "send", side_effect=OSError()),
            self.assertLogs("frigate.security_alerts", level="WARNING"),
        ):
            for _ in range(times):
                self.assertTrue(svc.work(channel))
                self.now += 70

    def test_exhausted_delivery_is_reported_once(self) -> None:
        svc = self.create(webhook=ENDPOINT, dry_run=False)
        i = self.alarm(svc)
        self.assertEqual(svc.repo.delivery(i), "scheduled")
        with patch(NOTICE) as notice:
            self.fail(svc, "webhook", NOTIFICATION_ATTEMPTS - 1)
            self.assertEqual(svc.repo.delivery(i), "retrying")
            notice.assert_not_called()
            self.fail(svc, "webhook", 1)
        notice.assert_called_once_with(
            "security_alert_undelivered",
            scope=i,
            params={"camera": "cam", "category": "intrusion", "incident": i},
        )
        self.assertFalse(svc.work("webhook"))
        self.assertEqual(svc.repo.delivery(i), "failed")
        self.assertEqual(svc.repo.unresolved("undelivered"), 1)
        svc.repo.action(i, "ack", "admin/owner")
        self.assertEqual(svc.repo.unresolved("undelivered"), 0)

    def test_failing_messages_bring_the_call_forward(self) -> None:
        svc = self.create(
            webhook=ENDPOINT, dry_run=False, voice=VOICE, ack_timeout_seconds=3600
        )
        i = self.alarm(svc)
        with patch(NOTICE):
            self.fail(svc, "webhook", 2)
            self.assertFalse(svc.work("voice"))
            self.fail(svc, "webhook", 1)
        with patch.object(svc.channels["voice"], "send", return_value="ack"):
            self.assertTrue(svc.work("voice"))
        self.assertEqual(svc.repo.get(i)["state"], "acknowledged")

    def evidence(self, **settings: object) -> tuple[SecurityService, Mock, str]:
        svc = self.create(dry_run=False, webhook=ENDPOINT, **settings)
        svc.evidence = Mock()
        i = self.alarm(svc)
        return svc, svc.evidence.save, i

    def test_video_waits_for_the_export_without_using_attempts(self) -> None:
        svc, save, i = self.evidence()
        self.assertFalse(svc.work("evidence"))
        self.now += 90
        save.return_value = False
        for _ in range(20):
            self.assertTrue(svc.work("evidence"))
            self.assertFalse(svc.work("evidence"))
            self.now += 10
        self.assertEqual(svc.repo.recording(i), "pending")
        svc.repo.action(i, "resolve", "admin/owner")
        save.return_value = True
        self.assertTrue(svc.work("evidence"))
        self.assertEqual(svc.repo.recording(i), "sent")
        self.assertEqual(svc.repo.delivery(i), "scheduled")

    def test_unsaved_video_is_reported_once(self) -> None:
        svc, save, i = self.evidence()
        save.side_effect = RuntimeError
        self.now += 90
        with patch(NOTICE) as notice:
            for _ in range(9):
                notice.assert_not_called()
                self.assertTrue(svc.work("evidence"))
                self.now += 70
            self.assertFalse(svc.work("evidence"))
        self.assertEqual(notice.call_args.args, ("security_alert_unsaved",))
        self.assertEqual(svc.repo.recording(i), "failed")

    def test_video_is_skipped_when_not_wanted(self) -> None:
        svc, save, i = self.evidence()
        svc.repo.action(i, "false_alarm", "admin/owner")
        self.now += 90
        self.assertFalse(svc.work("evidence"))
        self.assertEqual(svc.repo.recording(i), "cancelled")
        save.assert_not_called()
        for settings in ({"dry_run": True}, {"preserve_video": False}):
            svc = self.create(**{"webhook": ENDPOINT, "dry_run": False, **settings})
            self.assertEqual(svc.repo.recording(self.alarm(svc)), "none")

    def test_heartbeat_names_only_the_site_and_reports_failures(self) -> None:
        target = {
            "url": "https://monitor.example.org/heartbeat",
            "secret": "{FRIGATE_TEST_BEAT}",
            "site": "store_1",
        }
        with self.assertRaises(ValidationError):
            self.create(heartbeat=target)
        secret = "example-secret-with-32-characters"
        with patch.dict(FRIGATE_ENV_VARS, FRIGATE_TEST_BEAT=secret):
            svc = self.create(dry_run=False, webhook=ENDPOINT, heartbeat=target)
            with patch(CHANNELS + "http.client.HTTPSConnection") as connection:
                connection().getresponse().status = 204
                connection().getresponse().read.return_value = b""
                svc.beat()
                body, headers = connection().request.call_args.args[2:]
            self.assertEqual(json.loads(body), {"site": "store_1", "sent": 1000.0})
            self.assertEqual(
                headers["X-Heartbeat-Signature"],
                hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
            )
            self.assertEqual(svc.heartbeat_sent, 1000.0)
            with (
                patch(NOTICE) as notice,
                patch("frigate.security_alerts.service.post", side_effect=OSError),
            ):
                for _ in range(5):
                    with self.assertRaises(OSError):
                        svc.beat()
            notice.assert_called_once_with("security_heartbeat_failing")

    def test_interrupted_video_is_resumed(self) -> None:
        path = f"{self.tmp}/evidence.db"
        settings = {"path": path, "dry_run": False, "webhook": ENDPOINT}
        svc = self.create(**settings)
        i = self.alarm(svc)
        self.now += 90
        self.assertIsNotNone(svc.repo.claim("evidence"))
        self.assertEqual(self.create(**settings).repo.recording(i), "pending")

    def test_one_delivered_channel_is_not_a_failure(self) -> None:
        svc = self.create(
            webhook=ENDPOINT,
            telegram=TELEGRAM,
            dry_run=False,
            voice=VOICE,
            ack_timeout_seconds=3600,
        )
        i = self.alarm(svc)
        with (
            patch.object(svc, "_image", return_value=b""),
            patch.object(svc.telegram, "send"),
        ):
            self.assertTrue(svc.work("telegram"))
        with patch(NOTICE) as notice:
            self.fail(svc, "webhook", NOTIFICATION_ATTEMPTS)
        notice.assert_not_called()
        self.assertEqual(svc.repo.delivery(i), "partial")
        self.assertFalse(svc.work("voice"))

    def test_unanswered_calls_are_reported(self) -> None:
        svc = self.create(webhook=ENDPOINT, dry_run=False, voice=VOICE)
        i = self.alarm(svc)
        with (
            patch(NOTICE) as notice,
            patch.object(svc.channels["voice"], "send", return_value=None),
        ):
            self.now += 60
            self.assertTrue(svc.work("voice"))
            notice.assert_not_called()
            self.now += 45
            self.assertTrue(svc.work("voice"))
        self.assertEqual(notice.call_args.args, ("security_alert_unattended",))
        self.assertEqual(svc.repo.unresolved("unattended"), 1)
        self.assertEqual(svc.repo.get(i)["state"], "escalated")

    def test_message_burst_does_not_hold_back_calls(self) -> None:
        svc = self.create(
            webhook=ENDPOINT,
            telegram=TELEGRAM,
            dry_run=False,
            voice=VOICE,
            per_minute=1,
        )
        self.alarm(svc)
        self.now += 60
        self.assertTrue(svc.repo.claim("webhook"))
        self.assertIsNone(svc.repo.claim("telegram"))
        self.assertTrue(svc.repo.claim("voice"))

    def test_interrupted_message_is_reported_after_restart(self) -> None:
        path = self.tmp + "/interrupted.db"
        svc = self.create(path, webhook=ENDPOINT, dry_run=False)
        i = self.alarm(svc)
        self.assertTrue(svc.repo.claim("webhook"))
        svc.repo.db.close()
        new = self.create(path, webhook=ENDPOINT, dry_run=False)
        with patch(NOTICE) as notice, patch.object(threading.Thread, "start"):
            new.start()
        self.assertEqual(new.repo.delivery(i), "uncertain")
        self.assertEqual(notice.call_args.kwargs["scope"], i)

    def test_full_queue_counts_drops_and_keeps_detections(self) -> None:
        for _ in range(MOTION_LIMIT + 5):
            self.svc.publish("cam/motion", "ON")
        self.assertEqual(self.svc.dropped, 5)
        for _ in range(QUEUE_SIZE - MOTION_LIMIT + 1):
            self.svc.publish("events", "{}")
        self.assertEqual(self.svc.dropped, 6)
        with (
            patch(NOTICE) as notice,
            self.assertLogs("frigate.security_alerts", level="WARNING"),
            patch("frigate.security_alerts.service.shutil.disk_usage") as disk,
        ):
            disk.return_value.free = 10**12
            self.svc.health()
            self.svc.health()
        notice.assert_called_once_with("security_events_dropped")
        rows = self.repo.rows(
            "SELECT detail FROM journal WHERE action='events_dropped'"
        )
        self.assertEqual([json.loads(r["detail"]) for r in rows], [{"count": 6}])

    def test_detection_survives_a_storage_error(self) -> None:
        svc = self.create(rules=[{"camera": "cam"}], base_mode="armed_away")
        event = dict(id="123.4-id", camera="cam", label="person", current_zones=[])
        svc.publish("events", json.dumps({"type": "new", "after": event}))
        with (
            patch.object(
                svc.repo, "detect", side_effect=sqlite3.OperationalError("locked")
            ),
            self.assertRaises(sqlite3.OperationalError),
        ):
            svc.consume()
        svc.consume()
        svc.consume()
        self.assertEqual(len(svc.repo.rows("SELECT id FROM incidents")), 1)

    def test_retention_deletes_only_old_closed_incidents(self) -> None:
        path = self.tmp + "/retention.db"
        self.now = time.time() - 40 * 86400
        svc = self.create(path)
        closed = self.alarm(svc)
        svc.repo.action(closed, "resolve", "admin/owner")
        opened = svc.repo.detect("cam", "door", "intrusion", "high")
        self.now = time.time()
        recent = svc.repo.detect("cam", "roof", "intrusion", "high")
        self.assertEqual(svc.repo.purge(), 0)
        with self.assertRaises(sqlite3.IntegrityError):
            svc.repo.db.execute("DELETE FROM journal")
        svc.repo.db.close()

        limited = self.create(path, retention_days=30)
        self.assertGreater(limited.repo.purge(), 0)
        kept = {r["id"] for r in limited.repo.rows("SELECT id FROM incidents")}
        self.assertEqual(kept, {opened, recent})
        self.assertTrue(
            limited.repo.rows("SELECT seq FROM journal WHERE incident=?", opened)
        )
        with self.assertRaises(sqlite3.IntegrityError):
            limited.repo.db.execute("DELETE FROM journal WHERE incident=?", (recent,))
