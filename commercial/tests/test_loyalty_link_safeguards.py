"""Tests for cross-branch loyalty link preview and owner-only unlink (AUDIT-05)."""

from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial.store import Row
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_sales import TICKET, SalesFixture


class TestLoyaltyLinkSafeguards(SalesFixture):
    """Verify host alias preview before link and zero-activity owner unlink."""

    def setUp(self) -> None:
        super().setUp()
        with self.db.transaction() as conn:
            business_id = str(
                conn.execute(
                    "SELECT business_id FROM branches WHERE id=?", (self.branch_id,)
                ).fetchone()[0]
            )
        self.branch_b = self.change(
            "branches", name="Branch B", business_id=business_id
        )["id"]
        self.register_b = self.change(
            "registers", name="Register B", branch_id=self.branch_b
        )["id"]
        self.change(
            "users",
            username="org_admin",
            password=PASSWORD,
            role="admin",
            branch_id=None,
        )
        self.change(
            "users",
            username="branch_b_mgr",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_b,
        )
        self.change(
            "users",
            username="branch_b_cashier",
            password=PASSWORD,
            role="cashier",
            branch_id=self.branch_b,
        )
        self.admin_client = self.operator("org_admin")
        self.mgr_b = self.operator("branch_b_mgr")
        self.cashier_b = self.operator("branch_b_cashier")

        # Publish Branch A's loyalty program and share it into Branch B.
        self.sales_cmd(
            self.owner_session,
            "write",
            branch_id=self.branch_id,
            action="publish",
            version=0,
            config=dict(
                unit=10000,
                expiry_days=30,
                tiers=[dict(name="Gold", min_spend=100000)],
                rewards=[dict(id="tea", name="Tea", kind="coupon", cost=2, stock=5)],
            ),
        )
        self.sales_cmd(
            self.owner_session,
            "write",
            branch_id=self.branch_b,
            action="share",
            host_branch_id=self.branch_id,
        )

    def sales_cmd(
        self,
        client: TestClient,
        kind: str,
        status: int = 200,
        **body: Any,
    ) -> Row:
        """Send a sales read or write request and assert HTTP status."""
        headers = {} if kind == "read" else {"Idempotency-Key": str(uuid4())}
        response = client.post(ROOT + "sales/" + kind, json=body, headers=headers)
        self.assertEqual(response.status_code, status, response.text)
        return dict(response.json())

    def enroll_at(self, branch_id: str, name: str) -> Row:
        """Enroll a customer in a given branch."""
        response = self.owner_session.post(
            ROOT + "customers/write",
            json=dict(
                branch_id=branch_id,
                action="enroll",
                name=name,
                language="es-UY",
                consent=True,
                visits=False,
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return dict(response.json())

    def test_preview_mistaken_link_unlink_and_relink(self) -> None:
        """Preview host alias, unlink mistaken link before purchases, and re-link cleanly."""
        host_alice = self.enroll_at(self.branch_id, "Host Alice")
        host_bob = self.enroll_at(self.branch_id, "Host Bob")
        for person in (host_alice, host_bob):
            self.sales_cmd(
                self.owner_session,
                "write",
                branch_id=self.branch_id,
                action="join",
                code=person["code"],
                consent=True,
                segmentation=False,
            )

        branch_b_alice = self.enroll_at(self.branch_b, "Branch B Alice")

        # Admin and owner can preview host alias; manager and cashier cannot.
        preview = self.sales_cmd(
            self.admin_client,
            "read",
            branch_id=self.branch_b,
            action="link_preview",
            host_branch_id=self.branch_id,
            host_customer_id=host_bob["id"],
        )
        self.assertEqual(preview["host_alias"], "Host Bob")
        self.assertEqual(preview["host_branch_id"], self.branch_id)
        self.assertTrue(preview["host_branch_name"])
        self.assertFalse(preview["blocked_closed"])

        self.sales_cmd(
            self.mgr_b,
            "read",
            status=403,
            branch_id=self.branch_b,
            action="link_preview",
            host_branch_id=self.branch_id,
            host_customer_id=host_bob["id"],
        )
        self.sales_cmd(
            self.cashier_b,
            "read",
            status=403,
            branch_id=self.branch_b,
            register_id=self.register_b,
            action="link_preview",
            host_branch_id=self.branch_id,
            host_customer_id=host_bob["id"],
        )
        self.sales_cmd(
            self.owner_session,
            "read",
            status=404,
            branch_id=self.branch_b,
            action="link_preview",
            host_branch_id=self.branch_id,
            host_customer_id=uuid4().hex,
        )
        self.sales_cmd(
            self.owner_session,
            "read",
            status=409,
            branch_id=self.branch_b,
            action="link_preview",
            host_branch_id=self.branch_b,
            host_customer_id=branch_b_alice["id"],
        )

        # Accidentally link Branch B Alice to Host Bob.
        self.sales_cmd(
            self.admin_client,
            "write",
            branch_id=self.branch_b,
            action="link",
            code=branch_b_alice["code"],
            consent=True,
            segmentation=False,
            host_branch_id=self.branch_id,
            host_customer_id=host_bob["id"],
        )

        b_account = self.sales_cmd(
            self.owner_session,
            "read",
            branch_id=self.branch_b,
            action="account",
            code=branch_b_alice["code"],
        )
        self.assertTrue(b_account["can_unlink"])

        # Host Bob's original join link in Branch A cannot be unlinked.
        a_account = self.sales_cmd(
            self.owner_session,
            "read",
            branch_id=self.branch_id,
            action="account",
            code=host_bob["code"],
        )
        self.assertFalse(a_account["can_unlink"])
        self.sales_cmd(
            self.owner_session,
            "write",
            status=409,
            branch_id=self.branch_id,
            action="unlink",
            code=host_bob["code"],
            reason="Should refuse host join",
        )

        # Admin and manager cannot unlink (owner only).
        self.sales_cmd(
            self.admin_client,
            "write",
            status=403,
            branch_id=self.branch_b,
            action="unlink",
            code=branch_b_alice["code"],
            reason="Admin attempt",
        )
        self.sales_cmd(
            self.mgr_b,
            "write",
            status=403,
            branch_id=self.branch_b,
            action="unlink",
            code=branch_b_alice["code"],
            reason="Manager attempt",
        )

        # Owner unlinks mistaken cross-branch link cleanly.
        self.sales_cmd(
            self.owner_session,
            "write",
            branch_id=self.branch_b,
            action="unlink",
            code=branch_b_alice["code"],
            reason="Mistyped host customer ID",
        )

        # Host Bob remains active and untouched on Branch A; Branch B Alice is unenrolled.
        bob_after = self.sales_cmd(
            self.owner_session,
            "read",
            branch_id=self.branch_id,
            action="account",
            code=host_bob["code"],
        )
        self.assertTrue(bob_after["active"])
        b_after = self.sales_cmd(
            self.owner_session,
            "read",
            branch_id=self.branch_b,
            action="account",
            code=branch_b_alice["code"],
        )
        self.assertNotIn("version", b_after)

        # Consent history preserves action='unlink' (not 'close').
        with self.db.transaction() as conn:
            actions = [
                r[0]
                for r in conn.execute(
                    "SELECT action FROM loyalty_consent WHERE branch_id=? ORDER BY seq",
                    (self.branch_b,),
                )
            ]
        self.assertEqual(actions, ["link", "unlink"])

        # Re-linking to the correct Host Alice now succeeds cleanly.
        self.sales_cmd(
            self.admin_client,
            "write",
            branch_id=self.branch_b,
            action="link",
            code=branch_b_alice["code"],
            consent=True,
            segmentation=False,
            host_branch_id=self.branch_id,
            host_customer_id=host_alice["id"],
        )
        relinked = self.sales_cmd(
            self.owner_session,
            "read",
            branch_id=self.branch_b,
            action="account",
            code=branch_b_alice["code"],
        )
        self.assertTrue(relinked["can_unlink"])

        # Once a purchase posts in Branch B, unlink is permanently refused.
        self.sales_cmd(
            self.cashier_b,
            "write",
            branch_id=self.branch_b,
            register_id=self.register_b,
            action="open",
            opening=0,
        )
        sale_preview = self.sales_cmd(
            self.cashier_b,
            "read",
            branch_id=self.branch_b,
            register_id=self.register_b,
            action="preview",
            code=branch_b_alice["code"],
            amount=TICKET["amount"],
        )
        self.sales_cmd(
            self.cashier_b,
            "write",
            branch_id=self.branch_b,
            register_id=self.register_b,
            action="purchase",
            code=branch_b_alice["code"],
            version=sale_preview["version"],
            program_version=sale_preview["program_version"],
            expected_points=sale_preview["points"],
            **TICKET,
        )
        after_purchase = self.sales_cmd(
            self.owner_session,
            "read",
            branch_id=self.branch_b,
            action="account",
            code=branch_b_alice["code"],
        )
        self.assertFalse(after_purchase["can_unlink"])
        self.sales_cmd(
            self.owner_session,
            "write",
            status=409,
            branch_id=self.branch_b,
            action="unlink",
            code=branch_b_alice["code"],
            reason="Attempt after purchase",
        )

        # Ledger reconciliation remains completely clean across both branches.
        self.assertEqual(
            self.sales_cmd(
                self.owner_session,
                "read",
                branch_id=self.branch_b,
                action="reconcile",
            )["mismatches"],
            0,
        )
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_link_preview_flags_previously_closed_branch_link(self) -> None:
        """Preview warns blocked_closed=True when a member previously closed in this branch."""
        host_charlie = self.enroll_at(self.branch_id, "Host Charlie")
        self.sales_cmd(
            self.owner_session,
            "write",
            branch_id=self.branch_id,
            action="join",
            code=host_charlie["code"],
            consent=True,
            segmentation=False,
        )
        branch_b_charlie = self.enroll_at(self.branch_b, "Branch B Charlie")
        self.sales_cmd(
            self.owner_session,
            "write",
            branch_id=self.branch_b,
            action="link",
            code=branch_b_charlie["code"],
            consent=True,
            segmentation=False,
            host_branch_id=self.branch_id,
            host_customer_id=host_charlie["id"],
        )
        closed = self.owner_session.post(
            ROOT + "customers/write",
            json=dict(
                branch_id=self.branch_b,
                action="close",
                id=branch_b_charlie["id"],
                version=1,
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(closed.status_code, 200, closed.text)

        preview = self.sales_cmd(
            self.owner_session,
            "read",
            branch_id=self.branch_b,
            action="link_preview",
            host_branch_id=self.branch_id,
            host_customer_id=host_charlie["id"],
        )
        self.assertTrue(preview["blocked_closed"])
