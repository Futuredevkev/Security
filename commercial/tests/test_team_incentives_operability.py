"""Tests for team and incentives operability improvements (AUDIT-09)."""

from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial.store import Row
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_incentives import Incentives
from commercial.tests.test_orders import PURCHASE
from commercial.tests.test_sales import TICKET, SalesFixture


class TeamGoalOperability(SalesFixture):
    """Verify narrowed team_revoke trigger and unclaimed shift-sale picker."""

    def setUp(self) -> None:
        super().setUp()
        self.config = self.config.model_copy(update={"team": True})
        self.desk = self.login("desk", settings=self.config)
        self.lead_user = self.change(
            "users",
            username="lead",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        self.lead = self.login("lead", settings=self.config)
        self.other = self.change(
            "users",
            username="other",
            password=PASSWORD,
            role="cashier",
            branch_id=self.branch_id,
        )
        self.other_client = self.login("other", settings=self.config)
        self.owner_client = self.login("owner", settings=self.config)
        with self.db.transaction() as conn:
            self.desk_id = str(
                conn.execute(
                    "SELECT id FROM users WHERE organization_id=? AND username='desk'",
                    (self.org,),
                ).fetchone()[0]
            )
        self.shift = str(self.call("overview")["shift"]["id"])
        self.scope = dict(branch_id=self.branch_id, register_id=self.register)

    def _team(
        self,
        client: TestClient,
        action: str = "",
        expected: int = 200,
        **data: Any,
    ) -> Row:
        payload: Row = {**self.scope, **data}
        if action:
            payload.update(action=action, shift=self.shift)
        reply = client.post(
            ROOT + "team/" + ("write" if action else "read"),
            json=payload,
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(reply.status_code, expected, reply.text)
        return dict(reply.json())

    def test_password_reset_preserves_open_goal_while_role_branch_or_active_revokes(
        self,
    ) -> None:
        """Migration 021 keeps active goals intact on password-only user edits."""
        self._team(self.lead, "offer", rate=1, hours=2)
        self._team(self.desk, "accept")
        sale = str(
            self.call(
                "purchase", amount=4000, payments={"cash": 4000}, reference="KeepGoal"
            )["id"]
        )
        self._team(self.desk, "claim", sale=sale)

        # Password-only reset invalidates active session (security boundary),
        # but must NOT revoke the open shift team_goal.
        new_password = PASSWORD + "New!"
        self.change(
            "users/" + self.desk_id,
            version=1,
            active=True,
            branch_id=self.branch_id,
            role="cashier",
            password=new_password,
        )
        self.assertEqual(self.desk.get(ROOT + "me").status_code, 401)
        rel = self.connect(self.config)
        login_reply = rel.post(
            ROOT + "login",
            json={
                "organization_id": self.org,
                "username": "desk",
                "password": new_password,
            },
        )
        self.assertEqual(login_reply.status_code, 200, login_reply.text)
        rel.headers["X-CSRF-Token"] = login_reply.json()["csrf"]
        self.desk = rel
        goal = self._team(self.desk)["items"][0]
        self.assertFalse(goal["revoked"])
        self.assertEqual(goal["count"], 1)

        # Deactivating the cashier must immediately revoke the open goal.
        self.change(
            "users/" + self.desk_id,
            version=2,
            active=False,
            branch_id=self.branch_id,
            role="cashier",
        )
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT revoked FROM team_goal WHERE shift=?", (self.shift,)
                ).fetchone()[0],
                1,
            )

    def test_branch_move_or_presale_toggle_revokes_open_goal(self) -> None:
        """Moving branch or switching to seller (presale=1) revokes active goal."""
        other_branch = self.branch("East")
        for mode in ("branch", "presale"):
            with self.subTest(mode=mode):
                # Re-seed a clean active shift goal on a fresh cashier per subtest.
                uname = f"cash_{mode}"
                user = self.change(
                    "users",
                    username=uname,
                    password=PASSWORD,
                    role="cashier",
                    branch_id=self.branch_id,
                )
                reg = self.change(
                    "registers", name=f"Reg-{mode}", branch_id=self.branch_id
                )["id"]
                cashier = self.login(uname, settings=self.config)
                opened = cashier.post(
                    ROOT + "sales/write",
                    json=dict(
                        action="open",
                        branch_id=self.branch_id,
                        register_id=reg,
                        opening=1000,
                    ),
                    headers={"Idempotency-Key": str(uuid4())},
                )
                self.assertEqual(opened.status_code, 200, opened.text)
                overview = cashier.post(
                    ROOT + "sales/read",
                    json=dict(
                        action="overview",
                        branch_id=self.branch_id,
                        register_id=reg,
                    ),
                )
                self.assertEqual(overview.status_code, 200, overview.text)
                shift_id = overview.json()["shift"]["id"]
                offer = self.lead.post(
                    ROOT + "team/write",
                    json=dict(
                        branch_id=self.branch_id,
                        register_id=reg,
                        shift=shift_id,
                        action="offer",
                        hours=1,
                        rate=1,
                    ),
                    headers={"Idempotency-Key": str(uuid4())},
                )
                self.assertEqual(offer.status_code, 200, offer.text)
                accept = cashier.post(
                    ROOT + "team/write",
                    json=dict(
                        branch_id=self.branch_id,
                        register_id=reg,
                        shift=shift_id,
                        action="accept",
                    ),
                    headers={"Idempotency-Key": str(uuid4())},
                )
                self.assertEqual(accept.status_code, 200, accept.text)
                if mode == "branch":
                    self.change(
                        "users/" + user["id"],
                        version=1,
                        active=True,
                        branch_id=other_branch,
                        role="cashier",
                    )
                else:
                    self.change(
                        "users/" + user["id"],
                        version=1,
                        active=True,
                        branch_id=self.branch_id,
                        role="seller",
                    )
                with self.db.transaction() as conn:
                    self.assertEqual(
                        conn.execute(
                            "SELECT revoked FROM team_goal WHERE shift=?", (shift_id,)
                        ).fetchone()[0],
                        1,
                    )

    def test_claimable_sales_picker_is_scoped_and_excludes_ineligible(self) -> None:
        """Only owning cashier sees eligible post-accept unrefunded manual sales."""
        pre_accept = str(self.call("purchase", **TICKET)["id"])
        self._team(self.lead, "offer", rate=1, hours=2)
        # Before accept: claimable is empty.
        self.assertEqual(self._team(self.desk)["items"][0]["claimable"], [])
        self._team(self.desk, "accept")

        eligible_a = str(
            self.call(
                "purchase", amount=2500, payments={"cash": 2500}, reference="PickA"
            )["id"]
        )
        eligible_b = str(
            self.call(
                "purchase", amount=3500, payments={"cash": 3500}, reference="PickB"
            )["id"]
        )

        # Cashier sees both post-accept sales, never pre_accept.
        desk_items = self._team(self.desk)["items"][0]["claimable"]
        self.assertEqual([item["id"] for item in desk_items], [eligible_b, eligible_a])
        self.assertNotIn(pre_accept, [item["id"] for item in desk_items])
        self.assertEqual(desk_items[0]["amount"], 3500)
        self.assertEqual(desk_items[0]["reference"], "PICKB")

        # Manager and owner never receive another worker's claimable list.
        self.assertEqual(self._team(self.lead)["items"][0]["claimable"], [])
        self.assertEqual(self._team(self.owner_client)["items"][0]["claimable"], [])
        self.assertEqual(self._team(self.other_client)["items"], [])

        # Claiming eligible_a removes it from claimable immediately.
        self._team(self.desk, "claim", sale=eligible_a)
        after_claim = self._team(self.desk)["items"][0]["claimable"]
        self.assertEqual([item["id"] for item in after_claim], [eligible_b])

        # Refunding eligible_b removes it from claimable.
        req = self.call(
            "request",
            target=eligible_b,
            kind="refund",
            amount=500,
            reason="Partial",
            payments={"cash": 500},
        )
        self.manage("approve", target=req["id"])
        self.assertEqual(self._team(self.desk)["items"][0]["claimable"], [])


class IncentiveListAndBenefitOperability(Incentives):
    """Verify actor-scoped status/pending counts in list() and reverse reasons."""

    def test_list_returns_status_and_actor_scoped_pending_without_leaks(self) -> None:
        """Managers see full pending counts; workers see only their own items."""
        self.send("draft", self.lead, rules=self.rules)
        draft_list = self.send("list", self.owner_session)["items"]
        self.assertEqual(len(draft_list), 1)
        self.assertEqual(draft_list[0]["status"], "draft")
        self.assertEqual(draft_list[0]["pending"]["total"], 0)
        self.assertEqual(self.send("list", self.first)["items"], [])

        self.send("publish")
        # Both workers have pending opt-in choice on live period.
        first_live = self.send("list", self.first)["items"][0]
        self.assertEqual(first_live["status"], "live")
        self.assertEqual(first_live["pending"]["choice"], 1)
        self.assertEqual(first_live["pending"]["total"], 1)

        self.send("join", self.first)
        self.send("enroll", self.first)
        first_joined = self.send("list", self.first)["items"][0]
        self.assertEqual(first_joined["pending"]["choice"], 0)
        self.assertEqual(first_joined["pending"]["total"], 0)

        # Unanswered attributed sale creates 1 pending sale for manager only.
        a, b = self.ids[:2]
        unanswered = str(
            self.call(
                "purchase",
                **PURCHASE,
                reference="pending-list",
                credit=dict(mode="shared", shares={a: 6000, b: 4000}),
            )["id"]
        )
        # Worker first records an unvalidated work shift and files an appeal.
        start = self.send("view")["start"]
        with patch("commercial.incentives.time") as clock:
            clock.time.return_value = start + 300
            self.send(
                "record",
                self.first,
                span=dict(
                    start=start,
                    end=start + 120,
                    rest=0,
                    task="sales",
                    opportunity="low",
                ),
            )
            self.send("appeal", self.first, reason="opportunity", ref=unanswered)

            mgr_item = self.send("list", self.owner_session)["items"][0]
            self.assertEqual(
                mgr_item["pending"],
                dict(total=3, claims=1, shifts=1, orders=0, sales=1, choice=0),
            )

            # Worker first sees only own claim + own shift (sales=0).
            first_item = self.send("list", self.first)["items"][0]
            self.assertEqual(
                first_item["pending"],
                dict(total=2, claims=1, shifts=1, orders=0, sales=0, choice=0),
            )

            # Worker second MUST NOT see first's claim or shift or branch sales!
            second_item = self.send("list", self.second)["items"][0]
            self.assertEqual(
                second_item["pending"],
                dict(total=1, claims=0, shifts=0, orders=0, sales=0, choice=1),
            )

        # Accept sale, validate shift, resolve appeal, close period, redeem benefit.
        for version, client in enumerate((self.first, self.second), 1):
            self.credit(client, "accept", id=unanswered, version=version)
        view = self.send("view")
        self.send("validate", ref=view["shifts"][0]["ref"])
        self.send("resolve", ref=view["claims"][0]["ref"], reason="verified")

        with patch("commercial.incentives.time") as clock:
            clock.time.return_value = view["end"]
            self.send("close")
            self.send("redeem", self.first, code="tea")

            mgr_after = self.send("list", self.owner_session)["items"][0]
            self.assertEqual(mgr_after["status"], "close")
            self.assertEqual(
                mgr_after["pending"],
                dict(total=1, claims=0, shifts=0, orders=1, sales=0, choice=0),
            )
            self.assertEqual(
                self.send("list", self.first)["items"][0]["pending"]["orders"], 1
            )
            self.assertEqual(
                self.send("list", self.second)["items"][0]["pending"]["orders"], 0
            )

            # Approve, deliver, and reverse with explicit non-default reason.
            order_ref = self.send("view")["orders"][0]["ref"]
            self.send("approve", ref=order_ref)
            self.send("deliver", ref=order_ref)
            delivered_list = self.send("list", self.owner_session)["items"][0]
            self.assertEqual(delivered_list["pending"]["orders"], 0)
            self.assertEqual(delivered_list["pending"]["total"], 0)

            self.send("reverse", ref=order_ref, reason="calculation")
            reversed_order = self.send("view")["orders"][0]
            self.assertEqual(reversed_order["status"], "reverse")
            self.assertEqual(reversed_order["reason"], "calculation")
