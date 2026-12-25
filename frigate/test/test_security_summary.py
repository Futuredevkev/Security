"""The daily message with incidents and equipment, for the owner."""

from typing import Any
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from frigate.security_alerts import summary
from frigate.security_alerts.config import SecurityAlertsConfig
from frigate.security_alerts.service import SecurityService
from frigate.test import test_security_alerts

LIVE = {
    "enabled": True,
    "dry_run": False,
    "timezone": "America/Montevideo",
    "telegram": {
        "token": "{FRIGATE_TOKEN}",
        "allowed_chat_ids": [7, 8],
        "allowed_user_ids": [7],
    },
    "summary": {"time": "08:00", "telegram": 8},
}


class TestSummary(TestCase):
    app = test_security_alerts.TestSecurityAlerts.app

    def setUp(self) -> None:
        # 08:00 in Montevideo, three hours behind UTC
        self.now = 1_800_097_200.0
        with patch.dict(
            "frigate.util.env.FRIGATE_ENV_VARS", {"FRIGATE_TOKEN": "1:abc"}
        ):
            config = SecurityAlertsConfig.model_validate(LIVE)
        self.svc = SecurityService(
            config, {}, {}, path=":memory:", clock=lambda: self.now
        )
        self.addCleanup(self.svc.repo.db.close)
        self.sent: list[dict[str, Any]] = []
        self.online = True
        self.svc.telegram.call = self.call  # type: ignore[method-assign]

    def call(self, method: str, data: dict[str, Any], image: bytes = b"") -> Any:
        if not self.online:
            raise OSError("offline")
        self.sent.append(data)
        return {"message_id": 1}

    def test_it_arrives_once_a_day_in_local_time(self) -> None:
        self.now -= 60
        self.svc.summarize()
        self.assertEqual(self.sent, [])
        for _ in range(3):
            self.now += 60
            self.svc.summarize()
        self.assertEqual([item["chat_id"] for item in self.sent], [8])
        self.assertIn("Sin incidentes", self.sent[0]["text"])
        self.now += 86400
        self.svc.summarize()
        self.assertEqual(len(self.sent), 2)

    def test_a_short_outage_delays_it_and_a_long_one_gives_up(self) -> None:
        self.online = False
        self.svc.summarize()
        self.online = True
        self.svc.summarize()
        self.assertEqual(self.sent, [])
        self.now += 180
        self.svc.summarize()
        self.assertEqual(len(self.sent), 1)

        self.online = False
        self.now += 86400
        for _ in range(60):
            self.now += 120
            self.svc.summarize()
        self.assertEqual(self.svc.repo.load("summary")["tries"], 5)

    def test_figures_separate_incidents_from_equipment(self) -> None:
        repo = self.svc.repo
        first = repo.detect("shop", "door", "intrusion", "high", verify=False)
        repo.detect("yard", "yard", "camera_offline", "high", verify=False)
        with repo.transaction():
            repo.audit(str(first), "unattended")
        self.svc.watch.failed.add("camera_offline/yard")
        data = summary.figures(repo, self.svc.watch.failed)
        self.assertEqual(
            (data["incidents"], data["equipment"], data["unattended"]), (1, 1, 1)
        )
        text = summary.text(data, self.svc.config)
        self.assertIn("Ahora fallan: cámara sin conexión (yard)", text)
        self.now += 2 * 86400
        data = summary.figures(repo, set())
        self.assertEqual((data["incidents"], data["open"]), (0, 2))

    def test_only_administrators_read_it(self) -> None:
        client = TestClient(self.app(self.svc))
        for role, code in (("admin", 200), ("viewer", 403)):
            reply = client.get(
                "/security-alerts/summary",
                headers={"remote-user": "ana", "remote-role": role},
            )
            self.assertEqual(reply.status_code, code, reply.text)

    def test_a_recipient_has_to_exist(self) -> None:
        for wrong in ({"telegram": 9}, {"email": True}):
            with self.assertRaises(ValidationError):
                SecurityAlertsConfig.model_validate({**LIVE, "summary": wrong})
