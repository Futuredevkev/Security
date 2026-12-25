"""Tests for independent settlement of unanswered sales credit (AUDIT-03)."""

from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from commercial.store import Row
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_orders import PURCHASE
from commercial.tests.test_sales import SalesFixture


class IncentivePendingRecovery(SalesFixture):
    def setUp(self) -> None:
        """Provision a branch with two sellers, a manager, and an independent owner."""
        super().setUp()
        self.config = self.config.model_copy(update={"team": True})
        self.desk = self.login("desk", settings=self.config)
        self.owner_session = self.operator("owner")
        self.ids = [
            self.change(
                "users",
                username=name,
                password=PASSWORD,
                role=role,
                branch_id=self.branch_id,
            )["id"]
            for name, role in (
                ("first", "seller"),
                ("second", "seller"),
                ("lead", "manager"),
            )
        ]
        self.first, self.second, self.lead = [
            self.operator(n) for n in ("first", "second", "lead")
        ]
        self.plan: Row = {}
        self.rules: Row = dict(
            name="Team",
            members=self.ids[:2],
            cycle="daily",
            start=datetime.now(ZoneInfo("America/Montevideo")).date().isoformat(),
            features=["commission", "challenge"],
            rate=200,
            target=20000,
            cap=5000,
            budget=10000,
        )
        self.credit(self.owner_session, "configure", rules=dict(attribution=True))

    def credit(self, client: TestClient, action: str, **fields: Any) -> Row:
        """Issue one sales/orders command expecting 200."""
        return self.credit_status(client, action, status=200, **fields)

    def credit_status(
        self,
        client: TestClient,
        action: str,
        status: int = 200,
        **fields: Any,
    ) -> Row:
        """Send an orders command expecting a specific HTTP status."""
        reply = client.post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(branch_id=self.branch_id, action=action, **fields),
        )
        self.assertEqual(reply.status_code, status, reply.text)
        return dict(reply.json())

    def send(
        self,
        action: str,
        client: TestClient | None = None,
        status: int = 200,
        **fields: Any,
    ) -> Row:
        """Track the optimistic period revision."""
        if (
            action in ("close", "adjust", "reconcile", "proof", "inspect")
            and "stamp" not in fields
        ):
            fields["stamp"] = self.send("view")["stamp"]
        response = (client or self.owner_session).post(
            ROOT + "team/incentives",
            json={"branch_id": self.branch_id, "action": action, **self.plan, **fields},
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, status, response.text)
        reply = dict(response.json())
        if status == 200 and action not in ("list", "view", "restrict"):
            self.plan = reply
        return reply

    def launch(self) -> None:
        """Publish a manager proposal."""
        self.send("draft", self.lead, rules=self.rules)
        self.send("publish")

    def test_deactivated_worker_settlement_preserves_credit_and_unblocks_close(
        self,
    ) -> None:
        """Deactivating an unanswered participant enables audited settlement."""
        self.launch()
        a, b = self.ids[:2]
        sale = str(
            self.call(
                "purchase",
                **PURCHASE,
                reference="unanswered-deactivated",
                credit=dict(mode="shared", shares={a: 6000, b: 4000}),
            )["id"]
        )
        # Only second accepts; first remains unanswered while active in live period.
        self.credit(self.second, "accept", id=sale, version=1)

        history = self.credit(self.owner_session, "history", id=sale)
        self.assertEqual(history["settle_reasons"], [])
        self.assertEqual(self.credit(self.owner_session, "list")["unanswered"], [])
        for reason in ("inactive_staff", "transferred_staff", "period_ended"):
            self.credit_status(
                self.owner_session,
                "settle",
                status=409,
                id=sale,
                version=2,
                reason=reason,
            )

        # Deactivate first before first clicks accept.
        self.change(
            "users/" + a,
            active=False,
            version=1,
            branch_id=self.branch_id,
            role="seller",
        )

        view = self.send("view")
        self.assertEqual(view["pending"], [sale])
        self.assertEqual(
            view["pending_details"],
            [{"id": sale, "reasons": ["inactive_staff"], "can_settle": True}],
        )
        self.assertEqual(self.credit(self.owner_session, "list")["unanswered"], [sale])
        self.assertEqual(
            self.credit(self.owner_session, "history", id=sale)["settle_reasons"],
            ["inactive_staff"],
        )

        # Non-independent actors and mismatched reasons are rejected.
        self.credit_status(
            self.desk,
            "settle",
            status=403,
            id=sale,
            version=2,
            reason="inactive_staff",
        )
        self.credit_status(
            self.second,
            "settle",
            status=403,
            id=sale,
            version=2,
            reason="inactive_staff",
        )
        self.credit_status(
            self.owner_session,
            "settle",
            status=409,
            id=sale,
            version=2,
            reason="transferred_staff",
        )
        self.credit_status(
            self.owner_session,
            "settle",
            status=409,
            id=sale,
            version=2,
            reason="other",
        )
        self.credit_status(
            self.owner_session,
            "correct",
            status=403,
            id=sale,
            version=2,
            reason="inactive_staff",
            credit=dict(mode="collective"),
        )

        end = view["end"]
        with patch("commercial.incentives.time") as iclock:
            iclock.time.return_value = end
            # Period cannot close while sale is still pending.
            self.send("close", status=409)

        # Independent owner settles without altering credit shares.
        settled = self.credit(
            self.owner_session,
            "settle",
            id=sale,
            version=2,
            reason="inactive_staff",
        )
        self.assertEqual(settled["version"], 3)
        self.assertEqual(self.credit(self.owner_session, "list")["unanswered"], [])

        post_history = self.credit(self.owner_session, "history", id=sale)
        self.assertEqual(post_history["settle_reasons"], [])
        latest = post_history["events"][0]
        self.assertEqual(latest["action"], "settle")
        self.assertEqual(latest["evidence"]["responses"], {b: "accept", a: "settled"})
        self.assertEqual(latest["evidence"]["allocated"], {a: 60000, b: 40000})
        self.assertEqual(
            latest["evidence"]["settlements"][a]["reason"], "inactive_staff"
        )

        # Audit records orders.settle and incentive period can close with credit intact.
        audit_items = self.owner_session.get(ROOT + "audit").json()["items"]
        self.assertTrue(
            any(
                item["action"] == "orders.settle" and item["resource_id"] == sale
                for item in audit_items
            )
        )

        post_view = self.send("view")
        self.assertEqual(post_view["pending"], [])
        self.assertEqual(post_view["pending_details"], [])
        self.assertTrue(post_view["independent"])
        self.assertEqual(post_view["signals"][0]["reasons"], ["settled"])
        self.assertEqual(
            [post_view["people"][u]["individual"] for u in (a, b)], [1200, 800]
        )

        with patch("commercial.incentives.time") as iclock:
            iclock.time.return_value = end
            self.send("close")
        closed = self.send("view")
        self.assertEqual(closed["status"], "close")
        self.assertEqual([closed["people"][u]["amount"] for u in (a, b)], [1200, 800])

    def test_transferred_worker_settlement_unblocks_close(self) -> None:
        """Moving an unanswered worker to another branch enables transferred_staff settlement."""
        self.launch()
        a = self.ids[0]
        other_branch = self.branch("Second Branch")
        sale = str(
            self.call(
                "purchase",
                **PURCHASE,
                reference="unanswered-transferred",
                credit=dict(mode="individual", shares={a: 10000}),
            )["id"]
        )
        self.change(
            "users/" + a,
            active=True,
            version=1,
            branch_id=other_branch,
            role="seller",
        )

        view = self.send("view")
        self.assertEqual(
            view["pending_details"],
            [{"id": sale, "reasons": ["transferred_staff"], "can_settle": True}],
        )
        self.assertEqual(
            self.credit(self.owner_session, "history", id=sale)["settle_reasons"],
            ["transferred_staff"],
        )
        self.credit_status(
            self.owner_session,
            "settle",
            status=409,
            id=sale,
            version=1,
            reason="inactive_staff",
        )
        self.credit(
            self.owner_session,
            "settle",
            id=sale,
            version=1,
            reason="transferred_staff",
        )

        end = view["end"]
        with patch("commercial.incentives.time") as iclock:
            iclock.time.return_value = end
            self.send("close")
        self.assertEqual(self.send("view")["people"][a]["amount"], 2000)

    def test_period_ended_settlement_and_worker_post_settlement_dispute(self) -> None:
        """Active unanswered staff can be settled after period end and still dispute."""
        self.launch()
        a = self.ids[0]
        sale = str(
            self.call(
                "purchase",
                **PURCHASE,
                reference="unanswered-ended",
                credit=dict(mode="individual", shares={a: 10000}),
            )["id"]
        )
        end = self.send("view")["end"]

        # Before period end: cannot settle active staff.
        self.credit_status(
            self.owner_session,
            "settle",
            status=409,
            id=sale,
            version=1,
            reason="period_ended",
        )

        with (
            patch("commercial.orders.time") as oclock,
            patch("commercial.incentives.time") as iclock,
        ):
            oclock.time.return_value = end
            iclock.time.return_value = end

            view = self.send("view")
            self.assertEqual(
                view["pending_details"],
                [{"id": sale, "reasons": ["unanswered"], "can_settle": True}],
            )
            self.assertEqual(
                self.credit(self.owner_session, "history", id=sale)["settle_reasons"],
                ["period_ended"],
            )
            self.assertEqual(
                self.credit(self.owner_session, "list")["unanswered"], [sale]
            )
            self.credit(
                self.owner_session,
                "settle",
                id=sale,
                version=1,
                reason="period_ended",
            )
            self.send("close")
            self.assertEqual(self.send("view")["people"][a]["amount"], 2000)

        # Active participant can still dispute a settled credit share later.
        self.credit(self.first, "dispute", id=sale, version=2)
        self.assertIn(sale, self.credit(self.owner_session, "list")["reviews"])
        disputed_view = self.send("view")
        self.assertTrue(disputed_view["provisional"])
        self.assertEqual(disputed_view["pending"], [sale])
        self.assertEqual(
            disputed_view["pending_details"],
            [{"id": sale, "reasons": ["disputed"], "can_settle": False}],
        )

    def test_disputed_sale_cannot_be_settled_even_after_deactivation(self) -> None:
        """Disputes always require independent correction, never settle."""
        self.launch()
        a = self.ids[0]
        sale = str(
            self.call(
                "purchase",
                **PURCHASE,
                reference="disputed-deactivated",
                credit=dict(mode="individual", shares={a: 10000}),
            )["id"]
        )
        self.credit(self.first, "dispute", id=sale, version=1)
        self.change(
            "users/" + a,
            active=False,
            version=1,
            branch_id=self.branch_id,
            role="seller",
        )
        self.assertEqual(
            self.credit(self.owner_session, "history", id=sale)["settle_reasons"],
            [],
        )
        self.credit_status(
            self.owner_session,
            "settle",
            status=409,
            id=sale,
            version=2,
            reason="inactive_staff",
        )
