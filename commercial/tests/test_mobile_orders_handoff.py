"""Verify mobile order return reasons and deactivated-seller recovery (AUDIT-08)."""

import json

from commercial.tests.test_orders import PURCHASE, RULES, OrdersFixture


class TestMobileOrdersHandoff(OrdersFixture):
    def test_return_reason_persists_in_order_and_event_and_clears_on_resend(
        self,
    ) -> None:
        """Closed return_reason is visible to seller, stored in order_event, and cleared on resend."""
        self.order("configure", self.owner_session, rules=RULES)
        sent = self.sent()
        desk = dict(client=self.desk, register_id=self.register)
        self.order("claim", id=sent["id"], version=2, **desk)

        # Invalid free-text return_reason is rejected by strict validation.
        self.order(
            "return",
            status=422,
            id=sent["id"],
            version=3,
            return_reason="Customer phone 099123456",
            **desk,
        )

        # Valid closed return_reason persists in details and order_event.
        returned = self.order(
            "return",
            id=sent["id"],
            version=3,
            return_reason="price",
            **desk,
        )
        self.assertEqual(returned["state"], "returned")

        seller_list = self.order("list")["items"]
        self.assertEqual(len(seller_list), 1)
        self.assertEqual(seller_list[0]["state"], "returned")
        self.assertEqual(seller_list[0]["return_reason"], "price")
        self.assertIsNotNone(seller_list[0]["returned_at"])
        self.assertTrue(seller_list[0]["creator_active"])

        with self.db.transaction() as conn:
            ev = conn.execute(
                "SELECT action, evidence FROM order_event WHERE subject=? AND version=4",
                (sent["id"],),
            ).fetchone()
            self.assertEqual(ev["action"], "return")
            payload = json.loads(ev["evidence"])
            self.assertEqual(payload["return_reason"], "price")
            self.assertEqual(payload["state"], "returned")

        # Editing and resending clears the previous return_reason.
        self.order("save", id=sent["id"], version=4, draft=self.draft)
        self.order("send", id=sent["id"], version=5)
        re_list = self.order("list")["items"]
        self.assertEqual(re_list[0]["state"], "sent")
        self.assertNotIn("return_reason", re_list[0])

    def test_deactivated_seller_taken_order_surfaces_creator_inactive(self) -> None:
        """Deactivating a seller cancels their taken order and surfaces creator_inactive on stale actions."""
        self.order("configure", self.owner_session, rules=RULES)
        sent = self.sent()
        desk = dict(client=self.desk, register_id=self.register)
        self.order("claim", id=sent["id"], version=2, **desk)
        stamp = self.order("list", **desk)["policy"]["stamp"]
        link = dict(id=sent["id"], version=3, policy=stamp)

        # Deactivate seller while register holds the taken order.
        self.change(
            "users/" + self.seller_id,
            active=False,
            version=1,
            branch_id=self.branch_id,
            role="seller",
        )

        # Stale checkout conversion returns deterministic 409 creator_inactive.
        failed_purchase = self.call("purchase", 409, **PURCHASE, order=link)
        self.assertEqual(failed_purchase["detail"], "creator_inactive")

        # Stale return or release from the cashier also returns 409 creator_inactive.
        failed_release = self.order(
            "release", status=409, id=sent["id"], version=3, **desk
        )
        self.assertEqual(failed_release["detail"], "creator_inactive")

        # Refreshing the register queue shows the cancelled order is gone cleanly.
        self.assertEqual(self.order("list", **desk)["items"], [])
