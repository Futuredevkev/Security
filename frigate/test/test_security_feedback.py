"""Answers about past incidents and the suggestions they support."""

from typing import Any
from unittest import TestCase

from fastapi import FastAPI
from fastapi.testclient import TestClient

from frigate.security_alerts.config import SecurityAlertsConfig
from frigate.security_alerts.feedback import summarize
from frigate.security_alerts.service import SecurityService
from frigate.test import test_security_alerts

RULE = {"camera": "cam", "zone": "yard", "modes": ["disarmed"]}


class TestFeedback(TestCase):
    app = test_security_alerts.TestSecurityAlerts.app

    def setUp(self) -> None:
        # Midnight in UTC, so the hours of the incidents are easy to follow
        self.now = 1_800_057_600.0
        self.count = 0
        self.svc = self.create()

    def create(self, rule: dict[str, Any] = RULE) -> SecurityService:
        config = SecurityAlertsConfig(enabled=True, rules=[rule])
        svc = SecurityService(config, {}, {}, path=":memory:", clock=lambda: self.now)
        self.addCleanup(svc.repo.db.close)
        return svc

    def client(self) -> TestClient:
        app: FastAPI = self.app(self.svc)
        return TestClient(app, headers={"remote-user": "owner", "remote-role": "admin"})

    def visit(
        self, seconds: float, label: str | None = None, cause: str | None = None
    ) -> str:
        """Someone stays in the zone, leaves, and a person answers what it was."""
        self.count += 1
        after = {
            "id": f"{self.count}.0-abc",
            "camera": "cam",
            "label": "person",
            "current_zones": ["yard"],
        }
        self.svc.publish("events", {"type": "new", "after": after})
        self.svc.consume()
        self.now += seconds
        self.svc.publish(
            "events", {"type": "update", "after": {**after, "current_zones": []}}
        )
        self.svc.consume()
        (row,) = self.svc.repo.rows(
            "SELECT id FROM incidents ORDER BY rowid DESC LIMIT 1"
        )
        with self.svc.repo.transaction():
            for state in ("notified", "resolved"):
                self.svc.repo.transition(row["id"], state, "admin/owner")
        if label:
            self.svc.repo.label(row["id"], label, cause, "admin/owner")
        self.now += 600
        return str(row["id"])

    def advice(self) -> dict[str, Any]:
        (rule,) = summarize(self.svc.repo, self.svc.config)["rules"]
        return {item["code"]: item for item in rule["advice"]}

    def test_stay_is_measured_and_a_shorter_one_can_be_required(self) -> None:
        for seconds in (2, 3, 3, 4):
            self.visit(seconds, "false_alarm", "animal")
        real = self.visit(40, "real")
        self.assertEqual(self.svc.repo.get(real)["stay"], 40)
        found = self.advice()["duration"]
        self.assertEqual((found["seconds"], found["avoided"], found["real"]), (5, 4, 1))

    def test_a_real_visit_that_was_short_blocks_the_suggestion(self) -> None:
        """Never trade a quicker thief for fewer warnings."""
        for seconds in (5, 6, 6, 7):
            self.visit(seconds, "false_alarm")
        self.visit(8, "real")
        self.assertNotIn("duration", self.advice())

    def test_few_answers_or_unanswered_incidents_suggest_nothing(self) -> None:
        for _ in range(4):
            self.visit(2, "false_alarm")
        for _ in range(10):
            self.visit(2)
        (rule,) = summarize(self.svc.repo, self.svc.config)["rules"]
        self.assertEqual((rule["total"], rule["false_alarm"]), (14, 4))
        self.assertEqual(rule["advice"], [])

    def test_a_changed_rule_starts_counting_again(self) -> None:
        for _ in range(6):
            self.visit(2, "false_alarm")
        self.assertTrue(self.advice())
        changed = SecurityAlertsConfig(
            enabled=True, rules=[{**RULE, "min_duration_seconds": 3}]
        )
        (rule,) = summarize(self.svc.repo, changed)["rules"]
        self.assertEqual((rule["total"], rule["advice"]), (0, []))

    def test_allowed_people_at_the_same_time_point_at_the_schedule(self) -> None:
        for _ in range(5):
            self.visit(60, "false_alarm", "authorized")
            self.now += 86400 - 660
        found = self.advice()["schedule"]
        self.assertEqual((found["count"], found["end"]), (5, "03:00"))

    def test_answers_can_be_corrected_and_every_one_is_kept(self) -> None:
        incident = self.visit(2, "false_alarm", "animal")
        url = f"/security-alerts/incidents/{incident}/label"
        client = self.client()
        reply = client.put(url, json={"label": "real", "cause": "animal"})
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual((reply.json()["label"], reply.json()["cause"]), ("real", None))
        self.assertEqual(reply.json()["state"], "resolved")
        self.assertEqual(
            len(self.svc.repo.rows("SELECT * FROM journal WHERE action='labelled'")), 2
        )
        self.assertEqual(client.put(url, json={"label": "x"}).status_code, 422)
        self.assertEqual(
            client.get("/security-alerts/feedback").json()["rules"][0]["real"], 1
        )

    def test_open_incidents_and_other_cameras_are_refused(self) -> None:
        incident = self.svc.repo.detect("cam", "yard", "intrusion", "high")
        url = f"/security-alerts/incidents/{incident}/label"
        client = self.client()
        self.assertEqual(client.put(url, json={"label": "real"}).status_code, 409)
        viewer = {"remote-user": "eve", "remote-role": "viewer"}
        for reply in (
            client.put(url, json={"label": "real"}, headers=viewer),
            client.get("/security-alerts/feedback", headers=viewer),
        ):
            self.assertEqual(reply.status_code, 403)
