"""Single-use 24h in-person award vouchers and member experience isolation tests."""

from __future__ import annotations

import base64
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from pydantic import SecretStr

from commercial.campaign_rules import Rules
from commercial.db import Database
from commercial.loyalty import Loyalty
from commercial.models import PrivateKeyring
from commercial.portal import create_app as create_portal_app
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition, launch
from commercial.tests.test_portal import PORTAL, PortalFixture


def _fresh_keyring() -> PrivateKeyring:
    return PrivateKeyring(
        active_key_id="k1",
        keys={
            "k1": SecretStr(base64.b64encode(secrets.token_bytes(32)).decode("ascii"))
        },
    )


class TestAwardVouchersAndMemberExperience(PortalFixture):
    """Verify 24h single-use counter vouchers, portal wallet reward names, and isolation."""

    def setUp(self) -> None:
        super().setUp()
        self.photos_dir = self.settings.database.parent / "private_photos"
        self.config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring=_fresh_keyring(),
                private_photos_dir=self.photos_dir,
            )
        )
        self.staff = self.login(settings=self.config)
        self.portal = self.enterContext(
            TestClient(
                create_portal_app(self.config),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )

    def _enroll_portal_customer(
        self, number: str, alias: str
    ) -> tuple[TestClient, str]:
        invite = self.staff_action("invite")["code"]
        client = self.enterContext(
            TestClient(
                create_portal_app(self.config),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        res = client.post(
            ROOT + "register",
            json=dict(
                number=number,
                password=PASSWORD,
                code=invite,
                consent=True,
                profile=dict(name=alias, language="es-UY"),
                visits=False,
            ),
        )
        self.assertEqual(res.status_code, 200, res.text)
        client.headers["X-CSRF-Token"] = res.json()["csrf"]
        with self.db.transaction() as conn:
            cust_id = str(
                conn.execute(
                    "SELECT customer_id FROM portal_account WHERE number=?",
                    (number,),
                ).fetchone()[0]
            )
        return client, cust_id

    def _pcall(
        self, client: TestClient, action: str, status: int = 200, **values: Any
    ) -> Row:
        res = client.post(ROOT + "account", json=dict(action=action, **values))
        self.assertEqual(res.status_code, status, res.text)
        return dict(res.json())

    def _create_walkin_customer(self, alias: str) -> tuple[str, str]:
        """Create a branch customer without a portal account and link loyalty."""
        res = self.staff.post(
            ROOT + "customers/write",
            json=dict(
                action="enroll",
                branch_id=self.branch_id,
                name=alias,
                language="es-UY",
                consent=True,
                visits=False,
            ),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        cust_id = str(data["id"])
        qr_code = str(data["code"])
        with self.db.transaction(write=True) as conn:
            Loyalty(
                conn, self.org, self.branch_id, None, int(time.time()), uuid4().hex
            ).join(cust_id, segmentation=True)
        return cust_id, qr_code

    def _buy_for_code(self, code: str, amount: int) -> None:
        preview = self.staff_action("preview", amount=amount, code=code)
        self.staff_action(
            "purchase",
            amount=amount,
            expected_points=preview["points"],
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": amount},
        )

    def _close_campaign(self, cid: str, version: int = 3) -> int:
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        close_ts = max(due + 1, int(time.time()) + 10)
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = close_ts
            command(self, "close", id=cid, version=version)
        return close_ts

    def test_walkin_voucher_lifecycle_revoke_expiry_and_single_redemption(self) -> None:
        """Walk-in winners without phone get a single-use 24h revocable counter voucher."""
        self.prepare()
        cid = launch(self)
        walkin_id, walkin_qr = self._create_walkin_customer("Walkin Winner")
        self._buy_for_code(walkin_qr, 50000)

        # Create manager for counter operations.
        self.change(
            "users",
            username="counter_mgr",
            role="manager",
            branch_id=self.branch_id,
            password=PASSWORD,
        )
        manager = self.login("counter_mgr", settings=self.config)

        close_ts = self._close_campaign(cid)
        rev = command(self, "review", client=manager, id=cid, version=4)
        self.assertEqual(len(rev["awards"]), 1)
        award = rev["awards"][0]
        award_id = str(award["id"])
        self.assertEqual(award["state"], "available")
        self.assertIsNone(award["voucher"])
        self.assertNotIn("customer_id", award)
        self.assertNotIn("notice", award)

        # Customer purchase QR cannot be reused as an award delivery proof (neither uppercase nor lowercase).
        command(
            self,
            "deliver",
            422,
            client=manager,
            id=cid,
            version=4,
            award=award_id,
            proof=walkin_qr,
        )
        command(
            self,
            "deliver",
            409,
            client=manager,
            id=cid,
            version=4,
            award=award_id,
            proof=walkin_qr.lower(),
        )

        # Missing independent identity confirmation is rejected.
        command(
            self,
            "issue_voucher",
            422,
            client=manager,
            id=cid,
            version=4,
            award=award_id,
            request_evidence="in_person_verified",
            titular_verified_in_person=False,
        )

        # Manager issues 24h voucher for walk-in winner (no portal account -> without_device not required).
        idem_key = str(uuid4())
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = close_ts + 60
            res1 = manager.post(
                ROOT + "sales/campaigns",
                json=dict(
                    branch_id=self.branch_id,
                    action="issue_voucher",
                    id=cid,
                    version=4,
                    award=award_id,
                    request_evidence="in_person_verified",
                    titular_verified_in_person=True,
                ),
                headers={"Idempotency-Key": idem_key},
            )
            self.assertEqual(res1.status_code, 200, res1.text)
            issued = res1.json()

            # Replaying the exact idempotency key returns safe metadata without plaintext code.
            res_replay = manager.post(
                ROOT + "sales/campaigns",
                json=dict(
                    branch_id=self.branch_id,
                    action="issue_voucher",
                    id=cid,
                    version=4,
                    award=award_id,
                    request_evidence="in_person_verified",
                    titular_verified_in_person=True,
                ),
                headers={"Idempotency-Key": idem_key},
            )
            self.assertEqual(res_replay.status_code, 200, res_replay.text)
            self.assertNotIn("voucher_code", res_replay.json())
            self.assertEqual(res_replay.json()["voucher_id"], issued["voucher_id"])

        code1 = str(issued["voucher_code"])
        voucher1_id = str(issued["voucher_id"])
        self.assertEqual(len(code1), 32)
        self.assertEqual(issued["voucher_expires"], close_ts + 60 + 86400)

        # Plaintext voucher code must never exist in any database table.
        with self.db.transaction() as conn:
            tables = [
                str(r[0])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"
                ).fetchall()
            ]
            self.assertGreater(len(tables), 10)
            for table in tables:
                rows = conn.execute(f'SELECT * FROM "{table}"').fetchall()
                for row in rows:
                    self.assertNotIn(code1, str(dict(row)), f"Leaked in {table}")

        # Review exposes active voucher metadata (never code).
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = close_ts + 120
            rev_active = command(self, "review", client=manager, id=cid, version=4)
        self.assertEqual(rev_active["awards"][0]["voucher"]["id"], voucher1_id)
        self.assertNotIn("code", rev_active["awards"][0]["voucher"])
        self.assertNotIn("code_hash", rev_active["awards"][0]["voucher"])

        # Cannot issue a second active voucher without revoking first.
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = close_ts + 120
            dup = command(
                self,
                "issue_voucher",
                409,
                client=manager,
                id=cid,
                version=4,
                award=award_id,
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
            )
            self.assertEqual(dup["detail"], "voucher_exists")

        # Revoke first voucher -> old code immediately rejected.
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = close_ts + 180
            revoked = command(
                self,
                "revoke_voucher",
                client=manager,
                id=cid,
                version=4,
                award=award_id,
                voucher_id=voucher1_id,
            )
            self.assertTrue(revoked["voucher_revoked"])
            command(
                self,
                "deliver",
                409,
                client=manager,
                id=cid,
                version=4,
                award=award_id,
                proof=code1,
            )

            # Issue second voucher, then let it expire after 24h -> rejected on deliver.
            issued2 = command(
                self,
                "issue_voucher",
                client=manager,
                id=cid,
                version=4,
                award=award_id,
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
            )
            code2 = str(issued2["voucher_code"])

        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = int(issued2["voucher_expires"]) + 1
            command(
                self,
                "deliver",
                409,
                client=manager,
                id=cid,
                version=4,
                award=award_id,
                proof=code2,
            )
            # Expired voucher auto-transitions so a fresh voucher can be issued cleanly.
            issued3 = command(
                self,
                "issue_voucher",
                client=manager,
                id=cid,
                version=4,
                award=award_id,
                request_evidence="written_request",
                titular_verified_in_person=True,
            )
            code3 = str(issued3["voucher_code"])

            # Redeem once using the fresh voucher -> produces independent receipt.
            delivered = command(
                self,
                "deliver",
                client=manager,
                id=cid,
                version=4,
                award=award_id,
                proof=code3,
            )
            self.assertTrue(delivered["receipt"])
            # Second redemption rejected.
            command(
                self,
                "deliver",
                409,
                client=manager,
                id=cid,
                version=4,
                award=award_id,
                proof=code3,
            )

        with self.db.transaction() as conn:
            states = {
                row["id"]: row["state"]
                for row in conn.execute(
                    "SELECT id, state FROM campaign_award_voucher WHERE award_id=?",
                    (award_id,),
                ).fetchall()
            }
            self.assertEqual(states[voucher1_id], "revoked")
            self.assertEqual(states[str(issued2["voucher_id"])], "expired")
            self.assertEqual(states[str(issued3["voucher_id"])], "redeemed")
        self.assertTrue(walkin_id)

    def test_portal_proof_guard_atomic_race_and_restore_revocation(self) -> None:
        """Portal wallet proof guard, concurrent race protection, and restore revocation."""
        self.prepare()
        cid = launch(self)
        client_a, _cust_a = self._enroll_portal_customer("A1" * 8, "Portal A")
        client_b, _cust_b = self._enroll_portal_customer("B2" * 8, "Portal B")
        self._pcall(client_a, "join", version=1, confirmed=True, segmentation=True)
        self._pcall(client_b, "join", version=1, confirmed=True, segmentation=True)

        # Both earn awards so we can test cross-award voucher rejection too.
        self._buy_for_code(self._pcall(client_a, "present")["code"], 60000)
        self._buy_for_code(self._pcall(client_b, "present")["code"], 40000)
        close_ts = self._close_campaign(cid)

        # Portal wallet exposes reward_name on awards & prizes, isolated per titular.
        view_a = self._pcall(client_a, "view")
        view_b = self._pcall(client_b, "view")
        award_a = view_a["campaigns"][0]["awards"][0]
        award_b = view_b["campaigns"][0]["awards"][0]
        self.assertEqual(award_a["reward_name"], "Tea")
        self.assertEqual(view_a["campaigns"][0]["prizes"][0]["reward_name"], "Tea")
        self.assertNotEqual(award_a["id"], award_b["id"])
        self.assertEqual(view_a["unread_reward_notices"], 1)

        # Opting out of notices must never cancel or hide a valid award.
        self._pcall(
            client_a,
            "contact_opt_out",
            password=PASSWORD,
            channel="all",
            confirmed=True,
        )
        still_available = self._pcall(client_a, "view")["campaigns"][0]["awards"][0]
        self.assertEqual(still_available["state"], "available")
        portal_proof_a = str(still_available["proof"])

        # Since A has a portal wallet, issuing a counter voucher without confirming without_device is refused.
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = close_ts + 30
            denied = command(
                self,
                "issue_voucher",
                409,
                id=cid,
                version=4,
                award=award_a["id"],
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
                without_device=False,
            )
            self.assertEqual(denied["detail"], "portal_proof_exists")

            # Explicitly confirming without_device=True issues the 24h counter voucher.
            voucher_a = command(
                self,
                "issue_voucher",
                id=cid,
                version=4,
                award=award_a["id"],
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
                without_device=True,
            )
            voucher_code_a = str(voucher_a["voucher_code"])

            # Voucher for Award A cannot redeem Award B.
            command(
                self,
                "deliver",
                409,
                id=cid,
                version=4,
                award=award_b["id"],
                proof=voucher_code_a,
            )

        # Restore into an isolated DB must revoke all active vouchers AND rotate portal proofs.
        restored = self.settings.database.with_name("voucher_restored.db")
        self.db.restore(restored)
        with Database(restored).transaction() as conn:
            v_row = conn.execute(
                "SELECT state, revoked_by, revoked_reason FROM campaign_award_voucher WHERE id=?",
                (voucher_a["voucher_id"],),
            ).fetchone()
            self.assertEqual(v_row["state"], "revoked")
            self.assertIsNone(v_row["revoked_by"])
            self.assertEqual(v_row["revoked_reason"], "restore")

        # Concurrent race: Terminal 1 uses portal proof while Terminal 2 uses 24h voucher code.
        # Strictly one succeeds (200) and the other is refused (409).
        proofs = [portal_proof_a, voucher_code_a]

        def attempt(idx: int) -> int:
            return self.staff.post(
                ROOT + "sales/campaigns",
                json=dict(
                    branch_id=self.branch_id,
                    action="deliver",
                    id=cid,
                    version=4,
                    award=award_a["id"],
                    proof=proofs[idx],
                ),
                headers={"Idempotency-Key": str(uuid4())},
            ).status_code

        with ThreadPoolExecutor(2) as pool:
            statuses = sorted(pool.map(attempt, range(2)))
        self.assertEqual(statuses, [200, 409])

        # Active voucher is either redeemed or revoked after atomic delivery, never left active.
        with self.db.transaction() as conn:
            final_state = conn.execute(
                "SELECT state FROM campaign_award_voucher WHERE id=?",
                (voucher_a["voucher_id"],),
            ).fetchone()[0]
            self.assertIn(final_state, ("redeemed", "revoked"))

    def test_voucher_role_branch_and_tenant_isolation_and_correction(self) -> None:
        """Non-authorized roles, other branches, and other tenants are denied; correct revokes voucher."""
        self.prepare()
        cid = launch(self)
        _walkin_id, walkin_qr = self._create_walkin_customer("Walkin Isolated")
        self._buy_for_code(walkin_qr, 30000)
        close_ts = self._close_campaign(cid)
        award_id = str(command(self, "review", id=cid, version=4)["awards"][0]["id"])

        other_branch = self.branch("Second Branch")
        for username, role, br in (
            ("v_admin", "admin", None),
            ("v_cashier", "cashier", self.branch_id),
            ("v_seller", "seller", self.branch_id),
            ("v_other_mgr", "manager", other_branch),
        ):
            self.change(
                "users",
                username=username,
                role=role,
                branch_id=br,
                password=PASSWORD,
            )
            client = self.login(username, settings=self.config)
            with self.subTest(role=username):
                command(
                    self,
                    "issue_voucher",
                    403,
                    client=client,
                    id=cid,
                    version=4,
                    award=award_id,
                    request_evidence="in_person_verified",
                    titular_verified_in_person=True,
                )
                command(
                    self,
                    "revoke_voucher",
                    403,
                    client=client,
                    id=cid,
                    version=4,
                    award=award_id,
                )

        # Cross-organization owner denied.
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            other_org = store.provision("Other Org", "owner", owner["password_hash"])
        foreign_owner = self.login(org=other_org, settings=self.config)
        command(
            self,
            "issue_voucher",
            403,
            client=foreign_owner,
            id=cid,
            version=4,
            award=award_id,
            request_evidence="in_person_verified",
            titular_verified_in_person=True,
        )

        # Owner issues voucher, then corrects undelivered award -> voucher is atomically revoked.
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = close_ts + 30
            issued = command(
                self,
                "issue_voucher",
                id=cid,
                version=4,
                award=award_id,
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
            )
            command(
                self,
                "correct",
                id=cid,
                version=4,
                award=award_id,
                reason="return",
            )
        with self.db.transaction() as conn:
            v_row = conn.execute(
                "SELECT state, revoked_reason FROM campaign_award_voucher WHERE id=?",
                (issued["voucher_id"],),
            ).fetchone()
            self.assertEqual(v_row["state"], "revoked")
            self.assertEqual(v_row["revoked_reason"], "award_corrected")

    def test_voucher_expiry_capped_by_award_expiry(self) -> None:
        """A counter voucher can never outlive the underlying award expiry."""
        self.prepare()
        cid = launch(self)
        _walkin_id, walkin_qr = self._create_walkin_customer("Near Expiry")
        self._buy_for_code(walkin_qr, 30000)
        self._close_campaign(cid)
        award = command(self, "review", id=cid, version=4)["awards"][0]
        award_id = str(award["id"])
        award_expires = int(award["expires"])
        # Simulate issuing 2 hours before the award itself expires.
        near_ts = award_expires - 7200
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = near_ts
            issued = command(
                self,
                "issue_voucher",
                id=cid,
                version=4,
                award=award_id,
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
            )
        self.assertEqual(issued["voucher_expires"], award_expires)
        # Ensure today's timezone import stays valid for smoke sanity.
        self.assertTrue(datetime.now(ZoneInfo("America/Montevideo")).date())
