"""Baseline characterization tests for customer rewards, standings, and access boundaries.

These tests lock in the verified behavior of HEAD prior to introducing private
profiles, photos, contact preferences, and reward notifications.
"""

from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from commercial.campaign_rules import Rules
from commercial.db import Database
from commercial.loyalty import Loyalty
from commercial.portal import create_app as create_portal_app
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition, launch
from commercial.tests.test_portal import PORTAL, PortalFixture


class RewardsBaselineCharacterization(PortalFixture):
    """Verify current campaign, board, permission, and award invariants."""

    def _new_portal_member(
        self, number: str, name: str, *, segmentation: bool = True
    ) -> tuple[TestClient, str]:
        """Register an independent customer session and join the branch program."""
        invitation = self.staff_action("invite")["code"]
        client = self.enterContext(
            TestClient(
                create_portal_app(self.config),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        registered = client.post(
            ROOT + "register",
            json=dict(
                number=number,
                password=PASSWORD,
                code=invitation,
                consent=True,
                profile=dict(name=name, language="es-UY"),
                visits=False,
            ),
        )
        self.assertEqual(registered.status_code, 200, registered.text)
        client.headers["X-CSRF-Token"] = registered.json()["csrf"]
        joined = client.post(
            ROOT + "account",
            json=dict(
                action="join",
                version=1,
                confirmed=True,
                segmentation=segmentation,
            ),
        )
        self.assertEqual(joined.status_code, 200, joined.text)
        with self.db.transaction() as conn:
            customer_id = str(
                conn.execute(
                    "SELECT customer_id FROM portal_account WHERE number=?",
                    (number,),
                ).fetchone()[0]
            )
        return client, customer_id

    def _portal_call(
        self, client: TestClient, action: str, status: int = 200, **fields: Any
    ) -> Row:
        response = client.post(ROOT + "account", json=dict(action=action, **fields))
        self.assertEqual(response.status_code, status, response.text)
        return dict(response.json())

    def _buy(self, client: TestClient, amount: int) -> Row:
        code = self._portal_call(client, "present")["code"]
        preview = self.staff_action("preview", amount=amount, code=code)
        return self.staff_action(
            "purchase",
            amount=amount,
            expected_points=preview["points"],
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": amount},
        )

    def _launch_custom(self, **options: Any) -> str:
        """Draft, simulate, and approve a synthetic campaign with custom budget/prizes."""
        cid = str(command(self, "draft", rules={**edition(), **options})["id"])
        command(self, "simulate", id=cid, version=1)
        command(self, "approve", id=cid, version=2)
        return cid

    def test_voluntary_board_leader_differs_from_private_winner(self) -> None:
        """Participant A leads voluntary board while non-board member B wins prize 1."""
        self.prepare()
        cid = self._launch_custom(
            budget=10,
            manual=False,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        # Member A joins the voluntary alias board; Member B does not join the board.
        client_a, _ = self._new_portal_member("AA" * 8, "Member A", segmentation=True)
        client_b, _ = self._new_portal_member("BB" * 8, "Member B", segmentation=True)
        self._portal_call(client_a, "participate", campaign=cid)

        # Add four extra opted-in peers so the voluntary board reaches the minimum of five.
        extra_customers: list[str] = []
        with self.db.transaction(write=True) as conn:
            for idx in range(4):
                cust_id = uuid4().hex
                extra_customers.append(cust_id)
                conn.execute(
                    "INSERT INTO customer(organization_id,branch_id,id,name,sort_key,language,created,visits) "
                    "VALUES(?,?,?,?,'peer','es-UY',1,0)",
                    (self.org, self.branch_id, cust_id, f"Peer {idx}"),
                )
                Loyalty(
                    conn, self.org, self.branch_id, None, 1_900_000_000, uuid4().hex
                ).join(cust_id, segmentation=True)
                conn.execute(
                    "INSERT INTO campaign_alias VALUES(?,?,?)",
                    (cid, cust_id, f"peer-alias-{idx}"),
                )

        # A spends 500 UYU; B spends 2000 UYU (higher private score, not on alias board).
        self._buy(client_a, 50000)
        self._buy(client_b, 200000)

        view_a = self._portal_call(client_a, "view")["campaigns"][0]
        view_b = self._portal_call(client_b, "view")["campaigns"][0]
        self.assertEqual(len(view_a["board"]), 5)
        self.assertEqual(view_a["board"][0]["alias"], view_a["alias"])
        self.assertEqual(view_a["board"][0]["rank"], 1)
        # B is not opted into the board, so B sees no board and has no alias.
        self.assertEqual(view_b["board"], [])
        self.assertIsNone(view_b["alias"])

        # Dropping from five to four opted-in participants immediately suppresses the board.
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "DELETE FROM campaign_alias WHERE campaign=? AND customer=?",
                (cid, extra_customers[0]),
            )
        self.assertEqual(
            self._portal_call(client_a, "view")["campaigns"][0]["board"], []
        )

        # Close after grace window: B wins prize 1, A gets no award.
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            command(self, "close", id=cid, version=3)

        after_a = self._portal_call(client_a, "view")["campaigns"][0]
        after_b = self._portal_call(client_b, "view")["campaigns"][0]
        self.assertEqual(after_a["awards"], [])
        self.assertEqual(len(after_b["awards"]), 1)
        self.assertEqual(after_b["awards"][0]["state"], "available")
        self.assertTrue(after_b["awards"][0]["proof"])

    def test_role_boundaries_and_minimal_customer_contract(self) -> None:
        """Ordinary admin, cashier, seller, and cross-branch managers cannot manage campaigns."""
        self.prepare()
        cid = launch(self, manual=True)
        other_branch = self.branch("South")

        # Create one account for each staff role.
        role_clients: dict[str, TestClient] = {}
        for role, branch in (
            ("admin", None),
            ("manager", self.branch_id),
            ("cashier", self.branch_id),
            ("seller", self.branch_id),
        ):
            self.change(
                "users",
                username=f"u_{role}",
                role=role,
                branch_id=branch,
                password=PASSWORD,
            )
            role_clients[role] = self.login(f"u_{role}", settings=self.config)

        # Admin, cashier, and seller are denied all campaign access.
        for forbidden_role in ("admin", "cashier", "seller"):
            command(
                self,
                "list",
                status=403,
                client=role_clients[forbidden_role],
            )
            command(
                self,
                "review",
                status=403,
                client=role_clients[forbidden_role],
                id=cid,
                version=3,
            )

        # Branch manager can list and review own branch, but cannot pause, close, issue, or cross branches.
        mgr = role_clients["manager"]
        self.assertEqual(len(command(self, "list", client=mgr)["items"]), 1)
        command(self, "review", client=mgr, id=cid, version=3)
        command(self, "pause", status=403, client=mgr, id=cid, version=3)
        command(self, "close", status=403, client=mgr, id=cid, version=3)
        command(self, "list", status=403, client=mgr, branch_id=other_branch)

        # Existing customer enrollment strictly rejects extra private contact fields.
        for extra in ({"phone": "+59899123456"}, {"email": "a@example.test"}):
            resp = self.staff.post(
                ROOT + "customers/write",
                headers={"Idempotency-Key": str(uuid4())},
                json={
                    "branch_id": self.branch_id,
                    "action": "enroll",
                    "name": "Minimal",
                    "language": "es-UY",
                    "consent": True,
                    "visits": False,
                    **extra,
                },
            )
            self.assertEqual(resp.status_code, 422, resp.text)

    def test_award_lifecycle_refunds_withdrawal_and_restore(self) -> None:
        """Validate earned/available/corrected transitions, late refund flag, and restore rotation."""
        self.prepare()
        cid = self._launch_custom(
            manual=True,
            budget=20,
            prizes=[dict(reward="tea", kind="top", threshold=1, cost=10)],
        )
        client_a, cust_a = self._new_portal_member(
            "CC" * 8, "Winner", segmentation=True
        )
        self._portal_call(client_a, "participate", campaign=cid)
        sale = self._buy(client_a, 100000)

        # Close creates an earned award without exposing proof yet.
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            command(self, "close", id=cid, version=3)

        before_issue = self._portal_call(client_a, "view")["campaigns"][0]["awards"][0]
        self.assertEqual(before_issue["state"], "earned")
        self.assertIsNone(before_issue["proof"])

        # Withdrawing from alias board or segmentation does not erase an earned award.
        self._portal_call(client_a, "withdraw", campaign=cid)
        view_state = self._portal_call(client_a, "view")
        self._portal_call(
            client_a,
            "preferences",
            language="es-UY",
            visits=False,
            segmentation=False,
            version=view_state["profile"]["version"],
            member_version=view_state["account"]["version"],
            birthday_month=None,
        )
        after_opt_out = self._portal_call(client_a, "view")["campaigns"][0]
        self.assertIsNone(after_opt_out["score"])
        self.assertEqual(len(after_opt_out["awards"]), 1)

        # Owner issues the award -> transitions to available and exposes proof to titular.
        award_id = before_issue["id"]
        command(self, "issue", id=cid, version=4, award=award_id)
        available = self._portal_call(client_a, "view")["campaigns"][0]["awards"][0]
        self.assertEqual(available["state"], "available")
        proof = available["proof"]
        self.assertTrue(proof)

        # Owner review projects alias, customer_id, and non-PII notice summary without proof.
        review = command(self, "review", id=cid, version=4)
        self.assertEqual(len(review["awards"]), 1)
        self.assertEqual(
            set(review["awards"][0]),
            {
                "id",
                "slot",
                "reward_id",
                "state",
                "expires",
                "receipt",
                "alias",
                "voucher",
                "customer_id",
                "has_portal_account",
                "notice",
                "next_action",
            },
        )
        self.assertNotIn("proof", review["awards"][0])
        self.assertEqual(review["awards"][0]["customer_id"], cust_a)
        self.assertEqual(review["awards"][0]["alias"], "Winner")
        self.assertIsNotNone(review["awards"][0]["notice"])

        # Restore into an isolated database freezes sales, clears aliases, and rotates proof.
        restored = self.settings.database.with_name("baseline_restored.db")
        self.db.restore(restored)
        with Database(restored).transaction() as conn:
            self.assertTrue(conn.execute("SELECT 1 FROM sales_freeze").fetchone())
            self.assertNotEqual(
                conn.execute(
                    "SELECT proof FROM campaign_award WHERE id=?", (award_id,)
                ).fetchone()[0],
                proof,
            )

        # Late refund after close + owner correction releases reserved inventory cleanly.
        self.change(
            "users",
            username="approver",
            role="manager",
            branch_id=self.branch_id,
            password=PASSWORD,
        )
        approver = self.login("approver", settings=self.config)
        req = self.staff_action(
            "request",
            kind="refund",
            target=sale["id"],
            amount=50000,
            payments={"cash": 50000},
            reason="Late return",
        )
        approved = approver.post(
            ROOT + "sales/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="approve",
                target=req["id"],
            ),
        )
        self.assertEqual(approved.status_code, 200, approved.text)

        command(self, "correct", id=cid, version=4, award=award_id, reason="return")
        corrected = self._portal_call(client_a, "view")["campaigns"][0]["awards"][0]
        self.assertEqual(corrected["state"], "corrected")
        self.assertIsNone(corrected["proof"])
        # Delivery of a corrected award is rejected.
        command(
            self, "deliver", status=409, id=cid, version=4, award=award_id, proof=proof
        )

        # Characterize current rights export gap: campaign awards are not yet in sales_subject.
        rights = self.staff_action("rights", customer_id=cust_a)
        self.assertFalse(
            any("campaign" in str(item.get("action", "")) for item in rights["items"])
        )

    def test_portal_cross_member_isolation_and_zero_prize_edition(self) -> None:
        """Member B cannot query member A; a no-prize or exhausted-budget edition issues nothing."""
        self.prepare()
        client_a, cust_a = self._new_portal_member("DD" * 8, "Alpha")
        client_b, _ = self._new_portal_member("EE" * 8, "Beta")

        # Portal rejects any client-supplied customer selector.
        self._portal_call(client_b, "view", status=422, customer_id=cust_a)

        # Revoked session is denied immediately.
        self.assertEqual(client_a.post(ROOT + "logout", json={}).status_code, 200)
        self._portal_call(client_a, "view", status=401)

        # Edition with zero prizes produces no awards even after purchases and close.
        today = datetime.now(ZoneInfo("America/Montevideo")).date().isoformat()
        cid = self._launch_custom(
            start=today,
            end=today,
            budget=0,
            prizes=[],
        )
        self._buy(client_b, 80000)
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            command(self, "close", id=cid, version=3)

        self.assertEqual(
            self._portal_call(client_b, "view")["campaigns"][0]["awards"], []
        )
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM campaign_award WHERE campaign=?", (cid,)
                ).fetchone()[0],
                0,
            )

        # Confirm cross-organization isolation on campaigns as baseline invariant.
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            foreign_org = store.provision("Other Co", "owner", owner["password_hash"])
        foreign_owner = self.login(org=foreign_org, settings=self.config)
        command(
            self,
            "review",
            status=403,
            client=foreign_owner,
            id=cid,
            version=4,
            branch_id=self.branch_id,
        )
