"""Tests for AUDIT-01: sales_outbox failed-row inspection and fail-closed recovery."""

import contextlib
import io
import json
import sys
from unittest.mock import patch

from commercial import admin
from commercial.db import Database
from commercial.sales_verification import (
    inspect_failed_outbox,
    reverify_failed_outbox,
    verify_page,
)
from commercial.service import Service
from commercial.tests.test_sales import TICKET, SalesFixture


class TestSalesOutboxRecovery(SalesFixture):
    """Verify inspection, fail-closed checks, and audited recovery for failed outbox rows."""

    def test_transient_outbox_failure_inspect_dry_run_and_confirmed_recovery(
        self,
    ) -> None:
        """A transient verification failure can be inspected, reverified, and resumed."""
        service = Service(self.config)
        with patch("commercial.sales_verification.verify_page", return_value=0):
            # Drain shift-open verification first, then fail one purchase verification.
            self.assertGreater(verify_page(service), 0)
            sale = self.call("purchase", **TICKET)
            with patch("commercial.sales_verification.json") as decoder:
                decoder.loads.return_value = {}
                self.assertEqual(verify_page(service), 1)

            rec = self.manage("reconcile")
            self.assertTrue(rec["frozen"])
            self.assertEqual(rec["failed_checks"], 1)
            self.assertEqual(rec["mismatches"], 1)
            self.manage("resume", 409, reason="Still blocked by failed outbox")

            items = inspect_failed_outbox(self.config.database, self.org)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["entry_id"], sale["id"])
            self.assertEqual(items[0]["organization_id"], self.org)
            self.assertEqual(items[0]["branch_id"], self.branch_id)
            self.assertTrue(items[0]["valid_now"])
            self.assertEqual(items[0]["failure_reasons"], [])
            self.assertEqual(inspect_failed_outbox(self.config.database, "0" * 32), [])

            dry = reverify_failed_outbox(self.config.database, self.org, confirm=False)
            self.assertEqual(dry["failed_found"], 1)
            self.assertEqual(dry["reverified_valid"], 1)
            self.assertEqual(dry["still_invalid"], 0)
            self.assertEqual(dry["ledger_errors"], 0)
            self.assertEqual(dry["cleared"], 0)
            self.assertFalse(dry["ready_to_resume"])
            self.assertEqual(self.manage("reconcile")["failed_checks"], 1)

            cleared = reverify_failed_outbox(
                self.config.database, self.org, confirm=True
            )
            self.assertEqual(cleared["cleared"], 1)
            self.assertTrue(cleared["ready_to_resume"])
            # Recovery keeps sales_freeze active until owner explicitly reconciles & resumes.
            self.assertTrue(self.call("overview")["frozen"])
            self.manage("resume", 409, reason="Must reconcile after clear")

            rec_after = self.manage("reconcile")
            self.assertEqual(rec_after["failed_checks"], 0)
            self.assertEqual(rec_after["mismatches"], 0)
            self.manage("resume", reason="Verified after console outbox recovery")
            self.assertFalse(self.call("overview")["frozen"])

            # Verify immutable audit event and resumed checkout.
            with Database(self.config.database).transaction() as conn:
                actions = [
                    r[0]
                    for r in conn.execute(
                        "SELECT action FROM audit WHERE organization_id=? ORDER BY seq",
                        (self.org,),
                    )
                ]
            self.assertIn("sales.outbox_console_reverify", actions)
            self.call("purchase", amount=5000, payments={"card": 5000})

    def test_corrupt_receipt_fails_closed_and_refuses_clear(self) -> None:
        """Real receipt corruption stays failed even with --confirm."""
        service = Service(self.config)
        with patch("commercial.sales_verification.verify_page", return_value=0):
            self.assertGreater(verify_page(service), 0)
            self.call("purchase", **TICKET)
            with patch("commercial.sales_verification.json") as decoder:
                decoder.loads.return_value = {}
                self.assertEqual(verify_page(service), 1)
                items = inspect_failed_outbox(self.config.database, self.org)
                self.assertEqual(len(items), 1)
                self.assertFalse(items[0]["valid_now"])
                self.assertIn("receipt_mismatch", items[0]["failure_reasons"])

                attempt = reverify_failed_outbox(
                    self.config.database, self.org, confirm=True
                )
                self.assertEqual(attempt["cleared"], 0)
                self.assertEqual(attempt["still_invalid"], 1)
                self.assertFalse(attempt["ready_to_resume"])
            self.assertEqual(self.manage("reconcile")["failed_checks"], 1)
            self.manage("resume", 409, reason="Corrupt receipt cannot resume")

    def test_ledger_error_blocks_outbox_clear(self) -> None:
        """Even if an outbox row re-validates, branch ledger errors block clearing."""
        service = Service(self.config)
        with patch("commercial.sales_verification.verify_page", return_value=0):
            self.assertGreater(verify_page(service), 0)
            self.call("purchase", **TICKET)
            with patch("commercial.sales_verification.json") as decoder:
                decoder.loads.return_value = {}
                self.assertEqual(verify_page(service), 1)
            with Database(self.config.database).transaction(write=True) as conn:
                conn.execute("UPDATE sales_shift SET expected=0")

            attempt = reverify_failed_outbox(
                self.config.database, self.org, confirm=True
            )
            self.assertEqual(attempt["cleared"], 0)
            self.assertGreaterEqual(attempt["ledger_errors"], 1)
            self.assertFalse(attempt["ready_to_resume"])

    def test_admin_cli_inspect_and_reverify_exit_codes(self) -> None:
        """Console CLI prints sanitized JSON and exits non-zero when still invalid."""
        service = Service(self.config)
        with patch("commercial.sales_verification.verify_page", return_value=0):
            self.assertGreater(verify_page(service), 0)
            self.call("purchase", **TICKET)
            with patch("commercial.sales_verification.json") as decoder:
                decoder.loads.return_value = {}
                self.assertEqual(verify_page(service), 1)

                stdout = io.StringIO()
                with (
                    patch.object(
                        sys,
                        "argv",
                        [
                            "commercial.admin",
                            "inspect-sales-outbox",
                            str(self.config.database),
                            "--organization",
                            self.org,
                        ],
                    ),
                    contextlib.redirect_stdout(stdout),
                ):
                    admin.main()
                parsed = json.loads(stdout.getvalue())
                self.assertEqual(parsed["count"], 1)
                self.assertFalse(parsed["items"][0]["valid_now"])

                # --confirm against still-corrupt receipt exits non-zero.
                stdout = io.StringIO()
                stderr = io.StringIO()
                with (
                    patch.object(
                        sys,
                        "argv",
                        [
                            "commercial.admin",
                            "reverify-sales-outbox",
                            str(self.config.database),
                            self.org,
                            "--confirm",
                        ],
                    ),
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                    self.assertRaises(SystemExit) as exit_ctx,
                ):
                    admin.main()
                self.assertEqual(exit_ctx.exception.code, 1)

            # Once underlying receipt validates cleanly, CLI --confirm exits 0.
            stdout = io.StringIO()
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "commercial.admin",
                        "reverify-sales-outbox",
                        str(self.config.database),
                        self.org,
                        "--confirm",
                    ],
                ),
                contextlib.redirect_stdout(stdout),
            ):
                admin.main()
            confirmed = json.loads(stdout.getvalue())
            self.assertEqual(confirmed["cleared"], 1)
            self.assertTrue(confirmed["ready_to_resume"])
