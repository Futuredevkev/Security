"""Tests for cardless customer portal recovery and closure_requested flag (AUDIT-04)."""

from uuid import uuid4

from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_portal import LOGIN, PortalFixture


class TestCustomerPortalRecovery(PortalFixture):
    """Verify invite-enrolled customers can recover access directly from Customers."""

    def test_cardless_invite_customer_recovers_without_minting_card(self) -> None:
        """Manager issues activate and physical proofs by customer_id without a card code."""
        customer_id = self.enroll()
        self.change(
            "users",
            username="branch_manager",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        self.change(
            "users",
            username="desk_cashier",
            password=PASSWORD,
            role="cashier",
            branch_id=self.branch_id,
        )
        manager = self.login("branch_manager", settings=self.config)
        cashier = self.login("desk_cashier", settings=self.config)

        # Customer enrolled via portal invite has no printed card and no pending closure.
        history = manager.post(
            ROOT + "customers/read",
            json=dict(branch_id=self.branch_id, action="history", id=customer_id),
        )
        self.assertEqual(history.status_code, 200, history.text)
        profile = history.json()["profile"]
        self.assertFalse(profile["credential"])
        self.assertTrue(profile["active"])
        self.assertFalse(profile["closure_requested"])

        # Cashier cannot issue activate or physical recovery proofs.
        for action in ("activate", "physical"):
            denied = cashier.post(
                ROOT + "sales/write",
                json=dict(
                    branch_id=self.branch_id,
                    register_id=self.register,
                    action=action,
                    customer_id=customer_id,
                ),
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(denied.status_code, 403, denied.text)

        # Manager issues activate directly without register_id or card code.
        act = manager.post(
            ROOT + "sales/write",
            json=dict(
                branch_id=self.branch_id,
                action="activate",
                customer_id=customer_id,
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(act.status_code, 200, act.text)
        recovery_code = act.json()["code"]
        self.assertEqual(len(recovery_code), 32)

        # Old portal session and old password are immediately invalidated.
        self.call("view", 401)
        self.assertEqual(self.portal.post(ROOT + "login", json=LOGIN).status_code, 401)

        # Customer recovers portal access using activate code + fresh password.
        new_number = "B2" * 8
        new_password = "Recovered.portal.password.99"
        recovered = self.portal.post(
            ROOT + "register",
            json=dict(
                number=new_number,
                password=new_password,
                code=recovery_code,
                consent=True,
            ),
        )
        self.assertEqual(recovered.status_code, 200, recovered.text)
        self.portal.headers["X-CSRF-Token"] = recovered.json()["csrf"]
        self.assertEqual(self.call("view")["profile"]["name"], "Synthetic")

        # Manager can also issue 24h physical authorization directly without a card.
        phys = manager.post(
            ROOT + "sales/write",
            json=dict(
                branch_id=self.branch_id,
                action="physical",
                customer_id=customer_id,
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(phys.status_code, 200, phys.text)
        self.assertEqual(len(phys.json()["code"]), 32)

        # Customer still has no printed card minted during recovery.
        after_history = manager.post(
            ROOT + "customers/read",
            json=dict(branch_id=self.branch_id, action="history", id=customer_id),
        ).json()
        self.assertFalse(after_history["profile"]["credential"])

        # Once customer submits portal self-closure, closure_requested=True and recovery refuses.
        self.call("close", confirmed=True, password=new_password)
        closing_profile = manager.post(
            ROOT + "customers/read",
            json=dict(branch_id=self.branch_id, action="history", id=customer_id),
        ).json()["profile"]
        self.assertTrue(closing_profile["closure_requested"])
        blocked = manager.post(
            ROOT + "sales/write",
            json=dict(
                branch_id=self.branch_id,
                action="activate",
                customer_id=customer_id,
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(blocked.status_code, 404, blocked.text)
