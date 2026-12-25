"""Tests for loyalty expiry clarity, stock alerts, credit inbox status, and staff labels (AUDIT-10 + AUDIT-11)."""

from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial.store import Row
from commercial.tests.test_api import ROOT
from commercial.tests.test_campaigns import edition
from commercial.tests.test_incentives import Incentives
from commercial.tests.test_orders import LINES, PURCHASE, RULES
from commercial.tests.test_portal import CATALOG, PortalFixture
from commercial.tests.test_sales import TICKET, SalesFixture


class StockAlertsAndSalesBadges(SalesFixture):
    """Verify stock_remaining in program/campaigns and pending badges + staff_names in sales."""

    def test_program_and_campaigns_report_remaining_stock(self) -> None:
        """Both loyalty program and campaigns list report remaining reward stock."""
        member = self.member()
        program = self.manage("program")
        reward_id = program["config"]["rewards"][0]["id"]
        initial_stock = program["config"]["rewards"][0]["stock"]
        self.assertEqual(program["stock_remaining"][reward_id], initial_stock)

        # Redeem one reward to decrement shared loyalty_inventory.
        preview = self.call("preview", code=member["code"], amount=TICKET["amount"])
        self.call(
            "purchase",
            code=member["code"],
            expected_points=preview["points"],
            version=preview["version"],
            program_version=preview["program_version"],
            **TICKET,
        )
        account_version = self.call("account", code=member["code"])["version"]
        proof = self.manage("physical", customer_id=member["id"])["code"]
        self.call(
            "redeem",
            code=member["code"],
            reward_id=reward_id,
            version=account_version,
            program_version=1,
            authorization=proof,
        )
        updated_program = self.manage("program")
        self.assertEqual(
            updated_program["stock_remaining"][reward_id], initial_stock - 1
        )

        owner = self.operator("owner")
        campaigns = owner.post(
            ROOT + "sales/campaigns",
            json=dict(branch_id=self.branch_id, action="list"),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(campaigns.status_code, 200, campaigns.text)
        rewards = {r["id"]: r for r in campaigns.json()["rewards"]}
        self.assertEqual(rewards[reward_id]["remaining"], initial_stock - 1)
        self.assertEqual(rewards[reward_id]["stock"], initial_stock)

    def test_overview_badges_and_request_staff_names_respect_rbac(self) -> None:
        """Managers see pending review counts and actor usernames; cashiers see 0 reviews."""
        sale = str(self.call("purchase", **TICKET)["id"])
        before_mgr = self.manage("overview")
        self.assertEqual(before_mgr["pending_reviews"], 0)

        self.call(
            "request",
            target=sale,
            kind="refund",
            amount=5000,
            payments={"cash": 5000},
            reason="Return",
        )
        after_mgr = self.manage("overview")
        self.assertEqual(after_mgr["pending_reviews"], 1)
        # Cashiers cannot access Review and must always get pending_reviews=0.
        self.assertEqual(self.call("overview")["pending_reviews"], 0)

        reqs = self.manage("requests")
        self.assertEqual(len(reqs["items"]), 1)
        actor_id = reqs["items"][0]["actor_id"]
        self.assertEqual(reqs["staff_names"][actor_id], "desk")

    def test_staff_chat_campaign_choices_include_readable_labels(self) -> None:
        """StaffChat campaign selection includes choice_labels alongside choices."""
        self.member()
        program = self.manage("program")
        reward_id = program["config"]["rewards"][0]["id"]
        owner = self.operator("owner")
        draft = owner.post(
            ROOT + "sales/campaigns",
            json=dict(
                branch_id=self.branch_id,
                action="draft",
                rules=edition(reward_id),
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(draft.status_code, 200, draft.text)
        cid = draft.json()["id"]
        reply = owner.post(
            ROOT + "sales/ask",
            json=dict(
                branch_id=self.branch_id,
                conversation=uuid4().hex,
                question="Campaign budget",
            ),
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        body = reply.json()
        self.assertEqual(body["choices"], [cid])
        self.assertEqual(body["choice_labels"][cid], "Club challenge")


class CreditInboxAndStaffLabels(Incentives):
    """Verify credit_inbox mine_status separation, StaffChat team labels, and scoped staff_names."""

    def test_credit_inbox_status_and_scoped_staff_names(self) -> None:
        """Pending vs accepted credit status separates cleanly and staff_names never leaks."""
        self.credit(self.owner_session, "configure", version=1, rules=RULES)
        self.launch()
        a, b = self.ids[:2]

        # Draft and send a mobile order from first, then claim and sell.
        draft = self.credit(
            self.first,
            "save",
            draft=dict(
                currency="UYU",
                items=LINES,
                credit=dict(mode="shared", shares={a: 6000, b: 4000}),
            ),
        )
        sent = self.credit(self.first, "send", id=draft["id"], version=1)

        # Cashier overview shows the waiting sent mobile order in pending_orders.
        self.assertGreaterEqual(self.call("overview")["pending_orders"], 1)

        claimed = self.credit(
            self.desk, "claim", register_id=self.register, token=sent["token"]
        )
        policy = self.credit(self.desk, "list", register_id=self.register)["policy"]
        sale = str(
            self.call(
                "purchase",
                **PURCHASE,
                reference="inbox-clarity",
                order=dict(
                    id=sent["id"], version=claimed["version"], policy=policy["stamp"]
                ),
            )["id"]
        )

        # Before acceptance, first sees status='pending' in mine_status + own staff_names.
        first_list = self.credit(self.first, "list")
        self.assertIn(sale, first_list["mine"])
        self.assertEqual(first_list["mine_status"][sale], "pending")
        self.assertEqual(first_list["staff_names"][a], "first")
        self.assertEqual(first_list["staff_names"][b], "second")

        # After first accepts, status becomes 'accept' while second remains 'pending'.
        self.credit(self.first, "accept", id=sale, version=1)
        self.assertEqual(self.credit(self.first, "list")["mine_status"][sale], "accept")
        self.assertEqual(
            self.credit(self.second, "list")["mine_status"][sale], "pending"
        )

        # History resolves staff_names for visible actors.
        hist = self.credit(self.first, "history", id=sale)
        self.assertEqual(hist["staff_names"][a], "first")
        self.assertEqual(hist["staff_names"][b], "second")
        self.assertIn("desk", hist["staff_names"].values())

        # Incentives view scopes staff_names strictly to visible actors.
        first_view = self.send("view", self.first)
        self.assertEqual(first_view["staff_names"], {a: "first"})
        self.assertNotIn(b, first_view["staff_names"])

        owner_view = self.send("view", self.owner_session)
        self.assertEqual(owner_view["staff_names"][a], "first")
        self.assertEqual(owner_view["staff_names"][b], "second")

        # StaffChat team tool returns choice_labels with readable period name.
        chat = self.first.post(
            ROOT + "sales/ask",
            json=dict(
                branch_id=self.branch_id,
                conversation=uuid4().hex,
                question="My target",
            ),
        )
        self.assertEqual(chat.status_code, 200, chat.text)
        chat_body = chat.json()
        plan_id = self.plan["id"]
        self.assertEqual(chat_body["choices"], [plan_id])
        self.assertEqual(chat_body["choice_labels"][plan_id], "Team")

    def test_team_read_returns_scoped_staff_names(self) -> None:
        """team/read includes usernames only for visible current/worker IDs."""
        scope = dict(branch_id=self.branch_id, register_id=self.register)
        shift = str(self.call("overview")["shift"]["id"])
        lead_reply = self.lead.post(
            ROOT + "team/read",
            json=scope,
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(lead_reply.status_code, 200, lead_reply.text)
        lead_data = lead_reply.json()
        desk_id = lead_data["current"]["actor_id"]
        self.assertEqual(lead_data["staff_names"][desk_id], "desk")

        def run_team(client: TestClient, action: str = "", **extra: Any) -> Row:
            payload: Row = {**scope, **extra}
            if action:
                payload.update(action=action, shift=shift)
            res = client.post(
                ROOT + "team/" + ("write" if action else "read"),
                json=payload,
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(res.status_code, 200, res.text)
            return dict(res.json())

        run_team(self.lead, "offer", hours=1, rate=1)
        desk_data = run_team(self.desk)
        self.assertEqual(desk_data["staff_names"], {desk_id: "desk"})


class PortalExpiryClarity(PortalFixture):
    """Verify portal view provides server as_of for local <7d expiry warnings without outbound sends."""

    def test_portal_view_includes_server_as_of_without_external_notices(self) -> None:
        """Short-expiry points surface locally via as_of with zero outbound reward notices."""
        short_catalog = {**CATALOG, "expiry_days": 5}
        self.staff_action("publish", version=0, config=short_catalog)
        self.enroll()
        self.call("join", version=1, confirmed=True, segmentation=False)
        view = self.call("view")
        self.assertIsInstance(view["as_of"], int)
        self.assertGreater(view["as_of"], 0)
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_notice").fetchone()[0], 0
            )
