"""Rehearsal and real use: automatic conditions, recorded reviews and permissions."""

from typing import Any

from fastapi.testclient import TestClient

from commercial import readiness_rules
from commercial.models import SmtpSettings
from commercial.readiness import Command
from commercial.store import Row
from commercial.tests.test_api import ROOT
from commercial.tests.test_orders import OrdersFixture


class TestReadiness(OrdersFixture):
    def ask(self, client: TestClient, status: int = 200, **fields: Any) -> Row:
        response = client.post(ROOT + "readiness", json={"action": "list", **fields})
        self.assertEqual(response.status_code, status, response.text)
        return dict(response.json())

    def feature(self, reply: Row, name: str) -> Row:
        return next(dict(x) for x in reply["items"] if x["feature"] == name)

    def test_review_moves_a_feature_from_rehearsal_to_ready_and_back(self) -> None:
        owner = self.owner_session
        before = self.feature(self.ask(owner), "sales")
        self.assertEqual(before["state"], "rehearsal")
        self.assertIn("sales", owner.get(ROOT + "me").json()["rehearsal"])
        fields: dict[str, Any] = {"feature": "sales", "review": "fiscal_review"}
        reply = self.ask(owner, action="approve", note="Accountant, file 12", **fields)
        after = self.feature(reply, "sales")
        self.assertEqual(after["state"], "ready")
        review = after["conditions"][0]["review"]
        self.assertEqual(review["note"], "Accountant, file 12")
        self.assertTrue(review["username"])
        self.assertNotIn("sales", owner.get(ROOT + "me").json()["rehearsal"])
        self.ask(owner, 409, action="approve", note="Again", **fields)
        reply = self.ask(owner, action="withdraw", **fields)
        self.assertEqual(self.feature(reply, "sales")["state"], "rehearsal")
        self.ask(owner, 409, action="withdraw", **fields)
        with self.db.transaction() as conn:
            found = [
                tuple(row)
                for row in conn.execute(
                    """SELECT action,resource_id FROM audit
                    WHERE action LIKE 'readiness.%' ORDER BY seq"""
                )
            ]
        self.assertEqual(
            found,
            [
                ("readiness.approve", "sales:fiscal_review"),
                ("readiness.withdraw", "sales:fiscal_review"),
            ],
        )

    def test_simulated_imports_never_become_ready(self) -> None:
        item = self.feature(self.ask(self.owner_session), "imports")
        self.assertEqual(item["state"], "rehearsal")
        self.assertEqual(
            item["conditions"],
            [{"name": "pos_connector", "met": False, "review": None}],
        )

    def test_only_the_owner_records_reviews(self) -> None:
        for client in (self.seller, self.desk):
            self.ask(client, 403)
        for fields in (
            {"action": "approve", "feature": "sales", "review": "fiscal_review"},
            {"action": "approve", "note": "No feature"},
            {
                "action": "approve",
                "feature": "sales",
                "review": "labor_review",
                "note": "Wrong review",
            },
            {"action": "list", "feature": "sales", "review": "fiscal_review"},
        ):
            self.ask(self.owner_session, 422, **fields)

    def test_channel_needs_provider_dispatch_recipients_and_review(self) -> None:
        smtp = SmtpSettings.model_construct(maturity="live_enabled")
        settings = self.config.model_copy(
            update={"smtp": smtp, "reward_dispatcher": True}
        )

        def email() -> Row:
            with self.db.transaction() as conn:
                items = readiness_rules.evaluate(conn, settings, self.org)
            return self.feature({"items": items}, "reward_email")

        def pending() -> set[str]:
            return {x["name"] for x in email()["conditions"] if not x["met"]}

        self.assertEqual(pending(), {"sending", "real_recipients", "legal_review"})
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """INSERT INTO reward_dispatch_policy(organization_id,
                dispatcher_enabled,paused,rehearsal,email_enabled,updated_by,updated_ts)
                VALUES(?,1,0,0,1,?,1)""",
                (self.org, self.identity["id"]),
            )
        self.assertEqual(pending(), {"legal_review"})
        settings = settings.model_copy(update={"smtp": None})
        self.assertEqual(email()["state"], "off")

    def test_every_review_belongs_to_a_feature(self) -> None:
        for feature, reviews in readiness_rules.REVIEWS.items():
            for review in reviews:
                Command(
                    action="approve", feature=feature, review=review, note="Checked"
                )
