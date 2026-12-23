"""Tests for AUDIT-02: shift-bound refund/void request visibility and closed-shift recovery."""

from commercial.tests.test_api import ROOT
from commercial.tests.test_sales import TICKET, SalesFixture


class TestSalesShiftRequestLifecycle(SalesFixture):
    """Verify open_shift_requests warnings, shift_open flags, and shift_closed errors."""

    def test_refund_request_after_shift_close_reports_shift_closed_and_recovers(
        self,
    ) -> None:
        """Closed-shift refund/void requests surface shift_open=False and explicit shift_closed."""
        sale = self.call("purchase", **TICKET)
        self.assertEqual(self.call("overview")["open_shift_requests"], 0)

        req_id = self.call(
            "request",
            kind="refund",
            target=sale["id"],
            amount=5000,
            reason="Customer returned item",
            payments={"cash": 5000},
        )["id"]
        self.assertEqual(self.call("overview")["open_shift_requests"], 1)

        items = self.manage("requests")["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], req_id)
        self.assertTrue(items[0]["shift_open"])
        self.assertTrue(items[0]["shift_id"])

        # Close shift S1 while refund request is still pending.
        expected = self.call("overview")["shift"]["expected"]
        self.call("close", declared=expected)
        self.assertEqual(self.call("overview")["open_shift_requests"], 0)

        # Pending request now clearly flags shift_open=False even after shift S2 opens.
        stale_items = self.manage("requests")["items"]
        self.assertEqual(len(stale_items), 1)
        self.assertFalse(stale_items[0]["shift_open"])

        # Approving while no shift is open returns 409 shift_closed (not opaque conflict).
        r1 = self.owner_session.post(
            ROOT + "sales/write",
            headers={
                "X-CSRF-Token": self.owner_session.cookies.get("csrf", "")
                or self.owner_session.get(ROOT + "me").json()["csrf"],
                "Idempotency-Key": "11111111-1111-4111-8111-111111111111",
            },
            json={
                "action": "approve",
                "branch_id": self.branch_id,
                "target": req_id,
            },
        )
        self.assertEqual(r1.status_code, 409)
        self.assertEqual(r1.json()["detail"], "shift_closed")

        # Opening shift S2 still reports shift_open=False and detail=shift_closed.
        self.call("open", opening=20000)
        self.assertEqual(self.call("overview")["open_shift_requests"], 0)
        stale_after_s2 = self.manage("requests")["items"]
        self.assertFalse(stale_after_s2[0]["shift_open"])
        r2 = self.owner_session.post(
            ROOT + "sales/write",
            headers={
                "X-CSRF-Token": self.owner_session.get(ROOT + "me").json()["csrf"],
                "Idempotency-Key": "22222222-2222-4222-8222-222222222222",
            },
            json={
                "action": "approve",
                "branch_id": self.branch_id,
                "target": req_id,
            },
        )
        self.assertEqual(r2.status_code, 409)
        self.assertEqual(r2.json()["detail"], "shift_closed")

        # Manager rejects stale request, cashier re-requests in S2, manager approves cleanly.
        self.manage("reject", target=req_id)
        self.assertEqual(self.manage("requests")["items"], [])
        fresh_req = self.call(
            "request",
            kind="refund",
            target=sale["id"],
            amount=5000,
            reason="Re-opened in current shift",
            payments={"cash": 5000},
        )["id"]
        self.assertEqual(self.call("overview")["open_shift_requests"], 1)
        self.assertTrue(self.manage("requests")["items"][0]["shift_open"])
        self.manage("approve", target=fresh_req)
        self.assertEqual(self.call("overview")["open_shift_requests"], 0)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_loyalty_adjust_request_stays_approvable_after_shift_close(self) -> None:
        """Non-cash loyalty adjust requests do not depend on the originating shift staying open."""
        member = self.member()
        req_id = self.call(
            "request",
            kind="adjust",
            target=member["id"],
            amount=25,
            reason="Manual loyalty correction",
        )["id"]
        # Loyalty adjust does not count as a shift-blocking cash refund/void.
        self.assertEqual(self.call("overview")["open_shift_requests"], 0)
        expected = self.call("overview")["shift"]["expected"]
        self.call("close", declared=expected)

        items = self.manage("requests")["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], req_id)
        self.assertTrue(items[0]["shift_open"])
        self.manage("approve", target=req_id)
        self.assertEqual(self.manage("requests")["items"], [])
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)
