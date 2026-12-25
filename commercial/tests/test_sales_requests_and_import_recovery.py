"""Verify overlapping refund request visibility and POS import recovery (AUDIT-07)."""

from commercial.tests.test_sales import TICKET, SalesFixture


class TestSalesRequestsAndImportRecovery(SalesFixture):
    def test_overlapping_refund_visibility_in_history_and_requests(self) -> None:
        """Surface pending refund counts and overlap counts without blocking concurrent requests."""
        sale = self.call("purchase", **TICKET)
        before_req = next(
            row for row in self.call("history")["items"] if row["id"] == sale["id"]
        )
        self.assertEqual(before_req["pending_requests"], 0)
        self.assertEqual(before_req["pending_refund_amount"], 0)

        first = self.call(
            "request",
            kind="refund",
            target=sale["id"],
            amount=10000,
            reason="Partial return 1",
            payments={"cash": 10000},
        )
        second = self.call(
            "request",
            kind="refund",
            target=sale["id"],
            amount=10000,
            reason="Partial return 2",
            payments={"card": 10000},
        )

        during_req = next(
            row for row in self.call("history")["items"] if row["id"] == sale["id"]
        )
        self.assertEqual(during_req["pending_requests"], 2)
        self.assertEqual(during_req["pending_refund_amount"], 20000)

        queue = self.manage("requests")
        self.assertEqual(len(queue["items"]), 2)
        self.assertTrue(
            all(item["target_pending_count"] == 2 for item in queue["items"])
        )

        # Approving one updates remaining pending counts to 1 / 10000.
        self.manage("approve", target=first["id"])
        after_first = next(
            row for row in self.call("history")["items"] if row["id"] == sale["id"]
        )
        self.assertEqual(after_first["pending_requests"], 1)
        self.assertEqual(after_first["pending_refund_amount"], 10000)
        queue_after = self.manage("requests")
        self.assertEqual(len(queue_after["items"]), 1)
        self.assertEqual(queue_after["items"][0]["id"], second["id"])
        self.assertEqual(queue_after["items"][0]["target_pending_count"], 1)

        # Rejecting the second clears pending counters completely.
        self.manage("reject", target=second["id"])
        after_reject = next(
            row for row in self.call("history")["items"] if row["id"] == sale["id"]
        )
        self.assertEqual(after_reject["pending_requests"], 0)
        self.assertEqual(after_reject["pending_refund_amount"], 0)

    def test_import_conflict_surfaces_alert_and_retains_excluded_references(
        self,
    ) -> None:
        """Conflicted and paused POS batches appear in Approvals and retain excluded_references on resolve."""
        csv_source = dict(
            kind="csv",
            payload=(
                "reference,amount,channel,currency\n"
                "IMP-01,1000,card,UYU\n"
                "IMP-02,2000,card,UYU\n"
                "IMP-03,3000,card,UYU\n"
            ),
        )
        preview = self.delivery("preview", source=csv_source)
        self.assertEqual(preview["errors"], [])
        batch = self.delivery("approve", preview, source=csv_source)

        # Post row 1 cleanly, then post a manual purchase with reference IMP-02 to trigger conflict.
        synced = self.delivery("sync", batch)
        self.assertEqual(synced["posted"], 1)
        self.call(
            "purchase",
            amount=2000,
            payments={"card": 2000},
            reference="IMP-02",
        )
        conflict = self.delivery("sync", synced)
        self.assertEqual(conflict["status"], "conflict")
        self.assertEqual(conflict["conflict_reference"], "IMP-02")

        # Shift close stays blocked while active=1.
        self.call("close", 409, declared=50000)

        # Manager Approvals surfaces the conflicted batch with register name and conflict_reference.
        queue = self.manage("requests")
        alerts = queue["import_alerts"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["register_id"], self.register)
        self.assertEqual(alerts[0]["register_name"], "Desk")
        self.assertEqual(alerts[0]["batch_id"], conflict["id"])
        self.assertEqual(alerts[0]["status"], "conflict")
        self.assertEqual(alerts[0]["posted"], 1)
        self.assertEqual(alerts[0]["count"], 3)
        self.assertEqual(alerts[0]["conflict_reference"], "IMP-02")

        # Resolving preserves non-PII excluded_references, clears rows, clears alert, and unblocks shift close.
        resolved = self.delivery("resolve", conflict, owner=True)
        self.assertEqual(resolved["status"], "excluded")
        self.assertEqual(resolved["rows"], [])
        self.assertEqual(resolved["excluded_references"], ["IMP-02", "IMP-03"])
        self.assertEqual(self.manage("requests")["import_alerts"], [])

        # Status read continues to expose excluded_references after resolution.
        latest = self.delivery("status", resolved)
        self.assertEqual(latest["status"], "excluded")
        self.assertEqual(latest["excluded_references"], ["IMP-02", "IMP-03"])

        # Shift can now close cleanly.
        self.assertEqual(self.call("close", declared=50000)["difference"], 0)
