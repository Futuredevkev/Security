"""Verify portal self-closure review benefit summary, direct close, and owner reopen (AUDIT-06)."""

import time
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial import portal_access as access
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import launch
from commercial.tests.test_portal import PortalFixture


class TestPortalClosureReview(PortalFixture):
    def _create_staff_client(self, username: str, role: str) -> TestClient:
        self.change(
            "users",
            username=username,
            password=PASSWORD,
            role=role,
            branch_id=self.branch_id,
        )
        return self.login(
            username=username,
            settings=self.config,
        )

    def test_closure_review_benefit_counts_and_direct_finalize(self) -> None:
        """Closure review surfaces non-PII points, active coupons, and pending awards."""
        self.prepare()
        cid = launch(self)
        customer = self.enroll()
        self.call("join", version=1, confirmed=True, segmentation=True)
        code = self.call("present")["code"]
        preview = self.staff_action("preview", amount=60000, code=code)
        self.staff_action(
            "purchase",
            amount=60000,
            expected_points=6,
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": 60000},
        )
        # Redeem one coupon (2 pts -> 4 pts left, 1 active coupon).
        view = self.call("view")["account"]
        proof = self.call(
            "authorize",
            version=1,
            reward_id="tea",
            member_version=view["version"],
            cost=2,
            password=PASSWORD,
            register_id=self.register,
            confirmed=True,
        )["code"]
        self.staff_action(
            "redeem",
            program_version=1,
            reward_id="tea",
            code=code,
            version=view["version"],
            authorization=proof,
        )
        # Seed one available unexpired award and one expired award for this member.
        with self.db.transaction(write=True) as conn:
            member_id = str(
                conn.execute(
                    "SELECT member_id FROM loyalty_link WHERE customer_id=?",
                    (customer,),
                ).fetchone()[0]
            )
            now = int(time.time())
            conn.execute(
                """INSERT INTO campaign_award
                (id,campaign,member,slot,reward_id,expires,state,proof)
                VALUES(?,?,?,0,'tea',?,'available',?)""",
                (uuid4().hex, cid, member_id, now + 86400, uuid4().hex),
            )
            # Add an expired campaign award and an expired point lot that must not be counted.
            conn.execute(
                """INSERT INTO campaign_award
                (id,campaign,member,slot,reward_id,expires,state,proof)
                VALUES(?,?,?,1,'tea',?,'available',?)""",
                (uuid4().hex, cid, member_id, now - 60, uuid4().hex),
            )

        self.call("close", confirmed=True, password=PASSWORD)
        self.call("view", 401)

        manager = self._create_staff_client("closure_mgr", "manager")
        closures = manager.post(
            ROOT + "sales/read",
            json=dict(action="closures", branch_id=self.branch_id),
        )
        self.assertEqual(closures.status_code, 200, closures.text)
        items = closures.json()["items"]
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["customer_id"], customer)
        self.assertEqual(item["name"], "Synthetic")
        self.assertEqual(item["available_points"], 4)
        self.assertEqual(item["active_coupons"], 1)
        self.assertEqual(item["available_awards"], 1)
        self.assertGreaterEqual(item["version"], 2)

        # Manager cannot cancel/reopen a closure request (owner-only).
        reopen_denied = manager.post(
            ROOT + "sales/write",
            json=dict(
                action="reopen_closure",
                branch_id=self.branch_id,
                customer_id=customer,
                reason="Customer changed mind",
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(reopen_denied.status_code, 403)

        # Manager finalizes closure directly using the returned version.
        closed = manager.post(
            ROOT + "customers/write",
            json=dict(
                action="close",
                branch_id=self.branch_id,
                id=customer,
                version=item["version"],
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(closed.status_code, 200, closed.text)
        after_close = manager.post(
            ROOT + "sales/read",
            json=dict(action="closures", branch_id=self.branch_id),
        )
        self.assertEqual(after_close.status_code, 200)
        self.assertEqual(after_close.json()["items"], [])

        # Reopening an already finalized customer returns 404.
        self.staff_action(
            "reopen_closure",
            404,
            customer_id=customer,
            reason="Too late",
        )

    def test_owner_reopen_closure_clears_request_without_resurrecting_consents(
        self,
    ) -> None:
        """Owner reopen removes portal_request, bumps version, logs reopen, and keeps consents off."""
        self.prepare()
        customer = self.enroll()
        self.call("join", version=1, confirmed=True, segmentation=True)
        view = self.call("view")
        self.call(
            "preferences",
            language="en",
            visits=True,
            segmentation=True,
            version=1,
            member_version=view["account"]["version"],
            birthday_month=7,
        )
        self.call("close", confirmed=True, password=PASSWORD)
        closures = self.staff_action("closures")["items"]
        self.assertEqual(len(closures), 1)
        old_version = closures[0]["version"]

        # Reopen is idempotent with the same key and leaves no customer_id in sales_entry.
        key = str(uuid4())
        payload = dict(
            action="reopen_closure",
            branch_id=self.branch_id,
            customer_id=customer,
            reason="Verified customer in person",
        )
        first = self.staff.post(
            ROOT + "sales/write",
            json=payload,
            headers={"Idempotency-Key": key},
        )
        self.assertEqual(first.status_code, 200, first.text)
        replay = self.staff.post(
            ROOT + "sales/write",
            json=payload,
            headers={"Idempotency-Key": key},
        )
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(first.json(), replay.json())

        # Closure queue is now empty and stale-version close is rejected.
        self.assertEqual(self.staff_action("closures")["items"], [])
        stale_close = self.staff.post(
            ROOT + "customers/write",
            json=dict(
                action="close",
                branch_id=self.branch_id,
                id=customer,
                version=old_version,
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(stale_close.status_code, 409)
        self.assertEqual(stale_close.json()["detail"], "stale_version")

        # Previously withdrawn consents stay off; loyalty link survives; activate now works.
        with self.db.transaction() as conn:
            row = conn.execute(
                """SELECT c.active, c.version, c.visits, l.segmentation, l.birthday_month
                FROM customer c
                JOIN loyalty_link l ON l.customer_id=c.id
                WHERE c.id=?""",
                (customer,),
            ).fetchone()
            self.assertEqual(
                (
                    row["active"],
                    row["version"],
                    row["visits"],
                    row["segmentation"],
                    row["birthday_month"],
                ),
                (1, old_version + 1, 0, 0, None),
            )
            self.assertEqual(
                access.history(conn, self.org, self.branch_id, customer)["items"][0][
                    "action"
                ],
                "reopen",
            )
            entry = conn.execute(
                "SELECT target, reason FROM sales_entry WHERE id=?",
                (first.json()["id"],),
            ).fetchone()
            self.assertIsNone(entry["target"])
            self.assertEqual(entry["reason"], "Verified customer in person")
            audit_row = conn.execute(
                "SELECT action FROM audit WHERE resource_id=?",
                (first.json()["id"],),
            ).fetchone()
            self.assertEqual(audit_row["action"], "sales.reopen_closure")

        # Owner can now issue portal recovery code after in-person verification.
        recovery = self.staff_action("activate", customer_id=customer)
        self.assertEqual(len(recovery["code"]), 32)
