"""End-to-end security, encryption, authorization, and lifecycle tests for private profiles."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from commercial.campaign_rules import Rules
from commercial.db import Database
from commercial.models import PrivateKeyring, Settings
from commercial.portal import create_app as create_portal_app
from commercial.private_crypto import generate_key, init_keyring_file
from commercial.store import Row, Store
from commercial.tests.test_api import ORIGIN, PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture

PRIVATE_ROOT = ROOT + "customers/private/"
SENTINEL_GREETING = "AmbarSentinel9821"
SENTINEL_GIVEN = "LuciaSentinel4412"
SENTINEL_FAMILY = "PereiraSentinel7731"
SENTINEL_PHONE_RAW = "099 887 766"
SENTINEL_PHONE_E164 = "+59899887766"
SENTINEL_EMAIL_RAW = "Lucia.Sentinel+Premio99@Example.TEST"
SENTINEL_EMAIL_NORM = "Lucia.Sentinel+Premio99@example.test"


class PrivateProfileTest(PortalFixture):
    """Verify encrypted private profile isolation, key lifecycle, and rights."""

    def setUp(self) -> None:
        super().setUp()
        self.key_file = Path(self.directory) / "private-keyring.json"
        init_keyring_file(self.key_file, "k1")
        self.private_config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring_file=self.key_file,
            )
        )
        self.owner_private = self.login(settings=self.private_config)
        self.portal_private = self.enterContext(
            TestClient(
                create_portal_app(self.private_config),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )

    def _enroll_portal(
        self,
        number: str,
        alias: str,
        *,
        settings: Settings | None = None,
        join_loyalty: bool = False,
    ) -> tuple[TestClient, str]:
        invite = self.staff_action("invite")["code"]
        cfg = settings or self.private_config
        client = self.enterContext(
            TestClient(
                create_portal_app(cfg),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        reg = client.post(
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
        self.assertEqual(reg.status_code, 200, reg.text)
        client.headers["X-CSRF-Token"] = reg.json()["csrf"]
        if join_loyalty:
            joined = client.post(
                ROOT + "account",
                json=dict(action="join", version=1, confirmed=True, segmentation=True),
            )
            self.assertEqual(joined.status_code, 200, joined.text)
        with self.db.transaction() as conn:
            customer_id = str(
                conn.execute(
                    "SELECT customer_id FROM portal_account WHERE number=?", (number,)
                ).fetchone()[0]
            )
        return client, customer_id

    def _staff_private(
        self,
        action: str,
        customer_id: str,
        status: int = 200,
        *,
        client: TestClient | None = None,
        branch_id: str | None = None,
        key: str | None = None,
        **fields: Any,
    ) -> Row:
        read = action in {"summary", "reveal", "export", "history"}
        response = (client or self.owner_private).post(
            PRIVATE_ROOT + ("read" if read else "write"),
            headers={} if read else {"Idempotency-Key": key or str(uuid4())},
            json={
                "action": action,
                "branch_id": branch_id or self.branch_id,
                "customer_id": customer_id,
                **fields,
            },
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
            for secret in (
                SENTINEL_GREETING,
                SENTINEL_PHONE_E164,
                SENTINEL_EMAIL_NORM,
            ):
                self.assertNotIn(secret, response.text)
        return dict(response.json())

    def _portal_private(
        self,
        client: TestClient,
        action: str,
        status: int = 200,
        **fields: Any,
    ) -> Row:
        response = client.post(ROOT + "account", json={"action": action, **fields})
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
        return dict(response.json())

    def test_default_off_settings_and_input_validation(self) -> None:
        """Private profiles stay disabled by default and reject forbidden or ambiguous fields."""
        # Default flag is off on self.staff / self.portal.
        self.assertFalse(self.staff.get(ROOT + "me").json()["private_profiles"])
        self.assertTrue(self.owner_private.get(ROOT + "me").json()["private_profiles"])

        # Settings boundaries reject misconfiguration.
        with self.assertRaises(ValidationError):
            Settings.model_validate(
                {
                    "database": str(self.settings.database),
                    "origin": ORIGIN,
                    "secret": self.settings.secret.get_secret_value(),
                    "customers": False,
                    "private_profiles": True,
                }
            )
        with self.assertRaises(ValidationError):
            Settings.model_validate(
                {
                    "database": str(self.settings.database),
                    "origin": ORIGIN,
                    "secret": self.settings.secret.get_secret_value(),
                    "customers": True,
                    "private_profiles": True,
                    "private_keyring": {
                        "active_key_id": "k1",
                        "keys": {"k1": generate_key()},
                    },
                    "private_keyring_file": str(self.key_file),
                }
            )
        with self.assertRaises(ValidationError):
            Settings.model_validate(
                {
                    "database": str(self.settings.database),
                    "origin": ORIGIN,
                    "secret": self.settings.secret.get_secret_value(),
                    "customers": True,
                    "private_profiles": True,
                    "private_keyring_file": str(self.settings.database),
                }
            )
        # Reusing Settings.secret as an inline encryption key is rejected.
        secret_key = generate_key()
        with self.assertRaises(ValidationError):
            Settings.model_validate(
                {
                    "database": str(self.settings.database),
                    "origin": ORIGIN,
                    "secret": secret_key,
                    "customers": True,
                    "private_profiles": True,
                    "private_keyring": {
                        "active_key_id": "k1",
                        "keys": {"k1": secret_key},
                    },
                }
            )
        with self.assertRaises(ValidationError):
            PrivateKeyring.model_validate(
                {"active_key_id": "k1", "keys": {"k1": "not-32-bytes"}}
            )

        # Disabled endpoints return 403 on both staff and portal.
        client_disabled, cust_disabled = self._enroll_portal(
            "11" * 8, "DisabledUser", settings=self.config
        )
        self.assertFalse(
            self._portal_private(client_disabled, "view")["profile"]["private_profiles"]
        )
        self._portal_private(client_disabled, "private_view", 403)
        self._staff_private(
            "summary",
            cust_disabled,
            403,
            client=self.staff,
            purpose="customer_request",
        )

        # Strict validation on enabled portal.
        titular, cust_id = self._enroll_portal("22" * 8, "ValidatorUser")
        self.assertTrue(
            self._portal_private(titular, "view")["profile"]["private_profiles"]
        )
        # Prohibited fields (IDs, address, medical, DOB, notes, biometrics, verification flags).
        for forbidden in (
            {"document_id": "12345678"},
            {"address": "Main St 123"},
            {"medical": "none"},
            {"birth_date": "1990-01-01"},
            {"notes": "free note"},
            {"biometric": "vec"},
            {"phone_verified": True},
            {"email_verified": True},
            {"consent": True},
            {"customer_id": cust_id},
        ):
            self._portal_private(
                titular,
                "private_update",
                422,
                password=PASSWORD,
                version=0,
                **forbidden,
            )

        # Phone without explicit country code is rejected (no hardcoded +598 default).
        self._portal_private(
            titular,
            "private_update",
            422,
            password=PASSWORD,
            version=0,
            phone="099 123 456",
        )
        # Country mismatch is rejected.
        self._portal_private(
            titular,
            "private_update",
            422,
            password=PASSWORD,
            version=0,
            phone="+1 415 555 0199",
            phone_country="UY",
        )
        # WhatsApp without phone is rejected.
        self._portal_private(
            titular,
            "private_update",
            422,
            password=PASSWORD,
            version=0,
            whatsapp_available=True,
        )
        # Bidi override in greeting name is rejected.
        self._portal_private(
            titular,
            "private_update",
            422,
            password=PASSWORD,
            version=0,
            greeting_name="Bad\u202eName",
        )
        # Invalid email addresses are rejected.
        for bad_email in (
            "no-at-sign",
            "a..b@example.test",
            "user@localhost",
            "a b@example.test",
        ):
            self._portal_private(
                titular,
                "private_update",
                422,
                password=PASSWORD,
                version=0,
                email=bad_email,
            )

        # Valid international phones (+598 via explicit country, +54, +1) and exact-local email.
        created = self._portal_private(
            titular,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name=SENTINEL_GREETING,
            phone=SENTINEL_PHONE_RAW,
            phone_country="UY",
            whatsapp_available=True,
            email=SENTINEL_EMAIL_RAW,
            timezone="America/Montevideo",
            preferred_channel="whatsapp",
        )
        self.assertEqual(created["version"], 1)
        self.assertEqual(created["phone_version"], 1)
        self.assertEqual(created["email_version"], 1)
        view = self._portal_private(titular, "private_view")
        self.assertEqual(view["phone"], SENTINEL_PHONE_E164)
        self.assertEqual(view["phone_local"], "+598 99 887 766")
        self.assertEqual(view["email"], SENTINEL_EMAIL_NORM)

        # Switching to non-Uruguay E.164 works without hardcoding +598.
        updated = self._portal_private(
            titular,
            "private_update",
            password=PASSWORD,
            version=1,
            phone="+1 (415) 555-0199",
            whatsapp_available=False,
            email="First.Second+Tag@Example.TEST",
            timezone="America/New_York",
            preferred_channel="sms",
        )
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["phone_version"], 2)
        self.assertEqual(updated["email_version"], 2)
        view2 = self._portal_private(titular, "private_view")
        self.assertEqual(view2["phone"], "+14155550199")
        self.assertEqual(view2["email"], "First.Second+Tag@example.test")

    def test_strict_permission_matrix_and_isolation(self) -> None:
        """Only authenticated titular and scoped owner can access private profile data."""
        other_branch = self.branch("South")
        titular_a, cust_a = self._enroll_portal("AA" * 8, "Member A")
        titular_b, _ = self._enroll_portal("BB" * 8, "Member B")

        # Re-authentication is mandatory for portal private writes and export.
        self._portal_private(
            titular_a,
            "private_update",
            401,
            password="wrong password value",
            version=0,
            greeting_name=SENTINEL_GREETING,
        )
        self._portal_private(
            titular_a,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name=SENTINEL_GREETING,
            given_name=SENTINEL_GIVEN,
            family_name=SENTINEL_FAMILY,
            phone=SENTINEL_PHONE_E164,
            whatsapp_available=True,
            email=SENTINEL_EMAIL_RAW,
            preferred_channel="whatsapp",
        )

        # Titular B cannot see Titular A's profile or inject customer_id.
        self._portal_private(titular_b, "private_view", 422, customer_id=cust_a)
        view_b = self._portal_private(titular_b, "private_view")
        self.assertFalse(view_b["exists"])
        self.assertIsNone(view_b["phone"])

        # Create every non-owner staff role (including an employee who also has a customer session).
        staff_roles: dict[str, TestClient] = {}
        for role, branch in (
            ("admin", None),
            ("manager", self.branch_id),
            ("cashier", self.branch_id),
            ("seller", self.branch_id),
        ):
            self.change(
                "users",
                username=f"p_{role}",
                role=role,
                branch_id=branch,
                password=PASSWORD,
            )
            staff_roles[role] = self.login(f"p_{role}", settings=self.private_config)
            self.assertFalse(
                staff_roles[role].get(ROOT + "me").json()["private_profiles"]
            )

        # Every non-owner role is denied 403 on all private read and write actions.
        for role, client in staff_roles.items():
            with self.subTest(role=role):
                self._staff_private(
                    "summary", cust_a, 403, client=client, purpose="award_contact"
                )
                self._staff_private(
                    "reveal",
                    cust_a,
                    403,
                    client=client,
                    purpose="award_contact",
                    fields=["phone"],
                    confirmed=True,
                )
                self._staff_private("export", cust_a, 403, client=client)
                self._staff_private("history", cust_a, 403, client=client)
                self._staff_private(
                    "assisted_upsert",
                    cust_a,
                    403,
                    client=client,
                    version=1,
                    request_evidence="in_person_verified",
                    titular_verified_in_person=True,
                    greeting_name="Denied",
                )
                self._staff_private(
                    "log_copy",
                    cust_a,
                    403,
                    client=client,
                    purpose="award_contact",
                    field="phone",
                )
                self._staff_private(
                    "clear",
                    cust_a,
                    403,
                    client=client,
                    version=1,
                    purpose="customer_request",
                    confirmed=True,
                )

        # Owner gets masked summary by default (never plaintext phone/email).
        summary = self._staff_private("summary", cust_a, purpose="award_contact")
        self.assertTrue(summary["exists"])
        self.assertEqual(summary["greeting_name"], SENTINEL_GREETING)
        self.assertNotIn("phone", summary)
        self.assertNotIn("email", summary)
        self.assertEqual(summary["phone_masked"], "+598 ******66")
        self.assertEqual(summary["email_masked"], "L***@example.test")

        # Explicit audited reveal returns only requested unmasked fields.
        reveal = self._staff_private(
            "reveal",
            cust_a,
            purpose="award_contact",
            fields=["phone"],
            confirmed=True,
        )
        self.assertEqual(reveal["phone"], SENTINEL_PHONE_E164)
        self.assertEqual(reveal["phone_local"], "+598 99 887 766")
        self.assertNotIn("email", reveal)
        self._staff_private("log_copy", cust_a, purpose="award_contact", field="phone")

        # Cross-branch owner lookup returns 404.
        self._staff_private(
            "summary", cust_a, 404, branch_id=other_branch, purpose="award_contact"
        )

        # Cross-organization owner returns 404.
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            foreign_org = store.provision("OtherOrg", "owner", owner["password_hash"])
        foreign_owner = self.login(org=foreign_org, settings=self.private_config)
        self._staff_private(
            "summary", cust_a, 404, client=foreign_owner, purpose="award_contact"
        )

        # Membership QR lookup never exposes private profile fields.
        present_code = self._portal_private(titular_a, "present")["code"]
        lookup = self.owner_private.post(
            ROOT + "customers/read",
            json=dict(action="lookup", branch_id=self.branch_id, code=present_code),
        )
        self.assertEqual(lookup.status_code, 200, lookup.text)
        self.assertEqual(set(lookup.json()), {"id", "name", "version", "visits"})

        # Employee who is also a customer keeps staff and portal sessions strictly separated.
        emp_portal, emp_cust = self._enroll_portal("AB" * 8, "EmployeeAsCustomer")
        self._portal_private(
            emp_portal,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="SelfEmployee",
            email="emp.self@example.test",
        )
        self.assertEqual(
            self._portal_private(emp_portal, "private_view")["greeting_name"],
            "SelfEmployee",
        )
        # Same person's manager staff session still cannot open even their own private profile via staff API.
        self._staff_private(
            "summary",
            emp_cust,
            403,
            client=staff_roles["manager"],
            purpose="customer_request",
        )
        # Portal session cookie cannot authenticate to staff private endpoints and vice versa.
        portal_cookie = emp_portal.cookies["__Host-customer"]
        cross_resp = self.owner_private.post(
            PRIVATE_ROOT + "read",
            headers={"Cookie": f"__Host-commercial={portal_cookie}"},
            json=dict(
                action="summary",
                branch_id=self.branch_id,
                customer_id=emp_cust,
                purpose="customer_request",
            ),
        )
        self.assertEqual(cross_resp.status_code, 401)

        # Concurrent optimistic-lock updates: only one writer wins for the same version.
        def race_update(idx: int) -> int:
            return self.owner_private.post(
                PRIVATE_ROOT + "write",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(
                    action="assisted_upsert",
                    branch_id=self.branch_id,
                    customer_id=emp_cust,
                    version=1,
                    request_evidence="in_person_verified",
                    titular_verified_in_person=True,
                    greeting_name=f"Race{idx}",
                ),
            ).status_code

        with ThreadPoolExecutor(max_workers=3) as pool:
            statuses = list(pool.map(race_update, range(3)))
        self.assertCountEqual(statuses, [200, 409, 409])

        # Revoked sessions are denied immediately.
        self.assertEqual(titular_a.post(ROOT + "logout", json={}).status_code, 200)
        self._portal_private(titular_a, "private_view", 401)
        revoked_owner = self.login(settings=self.private_config)
        self.assertEqual(revoked_owner.post(ROOT + "logout", json={}).status_code, 204)
        self._staff_private(
            "summary", cust_a, 401, client=revoked_owner, purpose="award_contact"
        )

    def test_encryption_aad_tamper_missing_key_and_key_rotation(self) -> None:
        """Ciphertext stays opaque in SQLite, resists row swapping, fails closed without key, and rotates cleanly."""
        self.prepare()
        titular_a, cust_a = self._enroll_portal("CC" * 8, "Crypto A", join_loyalty=True)
        titular_b, cust_b = self._enroll_portal("DD" * 8, "Crypto B", join_loyalty=True)

        self._portal_private(
            titular_a,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name=SENTINEL_GREETING,
            given_name=SENTINEL_GIVEN,
            family_name=SENTINEL_FAMILY,
            phone=SENTINEL_PHONE_E164,
            whatsapp_available=True,
            email=SENTINEL_EMAIL_RAW,
            preferred_channel="whatsapp",
        )
        self._portal_private(
            titular_b,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="SecondMember",
            email="second@example.test",
        )

        # Sentinel plaintext must never appear in SQLite dump or raw database bytes.
        with self.db.transaction() as conn:
            dump = "".join(conn.iterdump())
        raw_db = self.settings.database.read_bytes()
        for sentinel in (
            SENTINEL_GREETING,
            SENTINEL_GIVEN,
            SENTINEL_FAMILY,
            SENTINEL_PHONE_E164,
            SENTINEL_EMAIL_NORM,
            "99887766",
            "second@example.test",
        ):
            self.assertNotIn(sentinel, dump)
            self.assertNotIn(sentinel.encode("utf-8"), raw_db)

        # Missing key fails closed on private reads/writes without destroying rows or blocking checkout.
        no_key_config = self.config.model_copy(
            update=dict(
                private_profiles=True, private_keyring=None, private_keyring_file=None
            )
        )
        owner_no_key = self.login(settings=no_key_config)
        portal_no_key = self.enterContext(
            TestClient(
                create_portal_app(no_key_config),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        login_res = portal_no_key.post(
            ROOT + "login", json=dict(number="CC" * 8, password=PASSWORD)
        )
        self.assertEqual(login_res.status_code, 200, login_res.text)
        portal_no_key.headers["X-CSRF-Token"] = login_res.json()["csrf"]

        res_sum = self._staff_private(
            "summary", cust_a, 503, client=owner_no_key, purpose="award_contact"
        )
        self.assertEqual(res_sum["detail"], "encryption_key_unavailable")
        res_pview = self._portal_private(portal_no_key, "private_view", 503)
        self.assertEqual(res_pview["detail"], "encryption_key_unavailable")
        res_pupd = self._portal_private(
            portal_no_key,
            "private_update",
            503,
            password=PASSWORD,
            version=1,
            greeting_name="Blocked",
        )
        self.assertEqual(res_pupd["detail"], "encryption_key_unavailable")

        # Checkout remains completely operational even when the private encryption key is absent.
        present_code = self._portal_private(portal_no_key, "present")["code"]
        preview = owner_no_key.post(
            ROOT + "sales/read",
            json=dict(
                action="preview",
                branch_id=self.branch_id,
                register_id=self.register,
                amount=50000,
                code=present_code,
            ),
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        sale = owner_no_key.post(
            ROOT + "sales/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="purchase",
                branch_id=self.branch_id,
                register_id=self.register,
                amount=50000,
                expected_points=preview.json()["points"],
                code=present_code,
                version=preview.json()["version"],
                program_version=1,
                payments={"cash": 50000},
            ),
        )
        self.assertEqual(sale.status_code, 200, sale.text)

        # Row is untouched after missing-key attempts and decrypts once key is restored.
        self.assertEqual(
            self._staff_private("summary", cust_a, purpose="award_contact")[
                "greeting_name"
            ],
            SENTINEL_GREETING,
        )

        # CLI key rotation: add k2 active, verify old k1 rows cannot be retired yet, rotate, then retire k1.
        cli = [sys.executable, "-m", "commercial.admin"]
        add_out = subprocess.run(
            [*cli, "add-private-key", str(self.key_file), "k2", "--activate"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        self.assertIn("k2", add_out.stdout)
        # Never leak actual key material to stdout.
        keyring_json = json.loads(self.key_file.read_text(encoding="utf-8"))
        for raw_key in keyring_json["keys"].values():
            self.assertNotIn(raw_key, add_out.stdout + add_out.stderr)

        # Retiring k1 before rotating stored rows must fail.
        retire_early = subprocess.run(
            [
                *cli,
                "retire-private-key",
                str(self.key_file),
                str(self.settings.database),
                "k1",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(retire_early.returncode, 0)

        # Rotate database rows from k1 to k2.
        rot_out = subprocess.run(
            [
                *cli,
                "rotate-private-keys",
                str(self.settings.database),
                str(self.key_file),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        self.assertIn("Rotated 2 profiles", rot_out.stdout)
        self.assertNotIn(SENTINEL_GREETING, rot_out.stdout + rot_out.stderr)

        # Now k1 can be safely retired and profiles still decrypt under k2 only.
        subprocess.run(
            [
                *cli,
                "retire-private-key",
                str(self.key_file),
                str(self.settings.database),
                "k1",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        retired_ring = json.loads(self.key_file.read_text(encoding="utf-8"))
        self.assertEqual(list(retired_ring["keys"]), ["k2"])
        self.assertEqual(
            self._staff_private("summary", cust_a, purpose="award_contact")[
                "greeting_name"
            ],
            SENTINEL_GREETING,
        )

        # AAD swap attack: copying A's ciphertext into B's row must fail authentication cleanly.
        with self.db.transaction(write=True) as conn:
            row_a = conn.execute(
                "SELECT key_id, nonce, ciphertext FROM customer_private_profile WHERE customer_id=?",
                (cust_a,),
            ).fetchone()
            conn.execute(
                "UPDATE customer_private_profile SET key_id=?, nonce=?, ciphertext=? WHERE customer_id=?",
                (row_a["key_id"], row_a["nonce"], row_a["ciphertext"], cust_b),
            )
        tampered = self._staff_private("summary", cust_b, 503, purpose="award_contact")
        self.assertEqual(tampered["detail"], "private_data_corrupt")

        # Even when key is missing or ciphertext is corrupt, clear succeeds so erasure is never blocked.
        self._staff_private(
            "clear",
            cust_b,
            client=owner_no_key,
            version=1,
            purpose="customer_request",
            confirmed=True,
        )
        self.assertFalse(
            self._staff_private("summary", cust_b, purpose="award_contact")["exists"]
        )

    def test_assisted_profile_rights_awards_close_and_erase(self) -> None:
        """Support no-phone/no-portal customers, assisted edits, rights awards export, close purge, and erasure."""
        self.prepare()
        # Enroll a branch customer without a portal account and without a phone.
        enrolled = self.owner_private.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="enroll",
                branch_id=self.branch_id,
                name="NoPhone Member",
                language="es-UY",
                consent=True,
                visits=False,
            ),
        )
        self.assertEqual(enrolled.status_code, 200, enrolled.text)
        no_phone_id = enrolled.json()["id"]

        # Owner assisted creation requires evidence + in-person verification, and supports idempotent retries.
        idem = str(uuid4())
        assisted = self._staff_private(
            "assisted_upsert",
            no_phone_id,
            key=idem,
            version=0,
            request_evidence="in_person_verified",
            titular_verified_in_person=True,
            greeting_name="Don Carlos",
            preferred_channel="in_person",
        )
        self.assertEqual(assisted["version"], 1)
        self.assertFalse(assisted["has_phone"])
        self.assertTrue(assisted["assisted_pending"])
        # Idempotent replay returns identical non-PII receipt.
        replay = self._staff_private(
            "assisted_upsert",
            no_phone_id,
            key=idem,
            version=0,
            request_evidence="in_person_verified",
            titular_verified_in_person=True,
            greeting_name="Don Carlos",
            preferred_channel="in_person",
        )
        self.assertEqual(replay, assisted)
        # Conflicting body with same Idempotency-Key returns 409.
        self._staff_private(
            "assisted_upsert",
            no_phone_id,
            409,
            key=idem,
            version=0,
            request_evidence="in_person_verified",
            titular_verified_in_person=True,
            greeting_name="Different Name",
            preferred_channel="in_person",
        )

        # Portal winner with campaign award to verify rights export omits proof and actor_id.
        winner, winner_id = self._enroll_portal("EE" * 8, "Winner", join_loyalty=True)
        cid = str(
            command(
                self,
                "draft",
                rules={
                    **edition(),
                    "budget": 10,
                    "manual": False,
                    "prizes": [dict(reward="tea", kind="place", threshold=1, cost=10)],
                },
            )["id"]
        )
        command(self, "simulate", id=cid, version=1)
        command(self, "approve", id=cid, version=2)
        code = self._portal_private(winner, "present")["code"]
        preview = self.staff_action("preview", amount=80000, code=code)
        self.staff_action(
            "purchase",
            amount=80000,
            expected_points=preview["points"],
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": 80000},
        )
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            command(self, "close", id=cid, version=3)

        award_in_portal = self._portal_private(winner, "view")["campaigns"][0][
            "awards"
        ][0]
        award_proof = award_in_portal["proof"]
        self.assertTrue(award_proof)

        # Owner assists updating winner's profile, then titular confirms with password.
        self._staff_private(
            "assisted_upsert",
            winner_id,
            version=0,
            request_evidence="written_request",
            titular_verified_in_person=True,
            greeting_name=SENTINEL_GREETING,
            phone=SENTINEL_PHONE_E164,
            email=SENTINEL_EMAIL_RAW,
            preferred_channel="email",
        )
        confirmed = self._portal_private(
            winner, "private_confirm", password=PASSWORD, version=1, confirmed=True
        )
        self.assertFalse(confirmed["assisted_pending"])

        # Rights export via sales/read, owner private/read(export), and portal private_export
        # all include the campaign award and strictly exclude the secret proof and staff actor_id.
        sales_rights = self.staff_action("rights", customer_id=winner_id)
        self.assertEqual(len(sales_rights["awards"]), 1)
        self.assertEqual(sales_rights["awards"][0]["id"], award_in_portal["id"])
        self.assertNotIn("proof", sales_rights["awards"][0])
        self.assertNotIn(award_proof, json.dumps(sales_rights))

        owner_export = self._staff_private("export", winner_id)
        self.assertEqual(owner_export["private_profile"]["phone"], SENTINEL_PHONE_E164)
        self.assertEqual(len(owner_export["awards"]), 1)
        self.assertNotIn(award_proof, json.dumps(owner_export))
        for evt in owner_export["private_events"]:
            self.assertNotIn("actor_id", evt)

        portal_export = self._portal_private(
            winner, "private_export", password=PASSWORD
        )
        self.assertEqual(portal_export["private_profile"]["email"], SENTINEL_EMAIL_NORM)
        self.assertEqual(len(portal_export["awards"]), 1)
        self.assertNotIn(award_proof, json.dumps(portal_export))

        # Closing customer via portal immediately purges private contact ciphertext while preserving awards accounting.
        self._portal_private(winner, "close", confirmed=True, password=PASSWORD)
        self.assertFalse(
            self._staff_private("summary", winner_id, purpose="customer_request")[
                "exists"
            ]
        )
        hist = self._staff_private("history", winner_id)["items"]
        self.assertEqual([e["action"] for e in hist[:2]], ["read", "purge_close"])

        # Staff close + erase cascades completely and leaves zero PII or customer_id in audit/commands/DB.
        cust_version = self.owner_private.post(
            ROOT + "customers/read",
            json=dict(action="history", branch_id=self.branch_id, id=winner_id),
        ).json()["profile"]["version"]
        self.owner_private.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="close",
                branch_id=self.branch_id,
                id=winner_id,
                version=cust_version,
            ),
        )
        # Sales rights still lists the award after close (before erase) using sales_subject fallback.
        rights_after_close = self.staff_action("rights", customer_id=winner_id)
        self.assertEqual(len(rights_after_close["awards"]), 1)

        self.owner_private.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="erase",
                branch_id=self.branch_id,
                id=winner_id,
                version=cust_version + 1,
            ),
        )
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_private_event WHERE customer_id=?",
                    (winner_id,),
                ).fetchone()[0],
                0,
            )
            dump = "".join(conn.iterdump())
            # Immutable economic evidence (campaign_award & sales_entry) survives erasure without identity.
            self.assertEqual(
                conn.execute("SELECT count(*) FROM campaign_award").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM sales_entry WHERE action='purchase'"
                ).fetchone()[0],
                1,
            )
        audit_items = self.owner_private.get(ROOT + "audit").json()["items"]
        self.assertNotIn(winner_id, json.dumps(audit_items))
        for sentinel in (
            SENTINEL_GREETING,
            SENTINEL_PHONE_E164,
            SENTINEL_EMAIL_NORM,
            "Don Carlos",
        ):
            self.assertNotIn(sentinel, json.dumps(audit_items))
            self.assertNotIn(sentinel, dump)

    def test_restore_revalidation_and_sentinel_leakage_isolation(self) -> None:
        """Restore flags private profiles for revalidation and AI/reports never leak private data."""
        self.prepare()
        titular, cust_id = self._enroll_portal(
            "FF" * 8, "RestoreUser", join_loyalty=True
        )
        self._portal_private(
            titular,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name=SENTINEL_GREETING,
            given_name=SENTINEL_GIVEN,
            family_name=SENTINEL_FAMILY,
            phone=SENTINEL_PHONE_E164,
            whatsapp_available=True,
            email=SENTINEL_EMAIL_RAW,
            preferred_channel="whatsapp",
        )

        # Verify AI staff_chat and sales reports never expose sentinel private profile fields.
        for question in ("sales", "repeat", "expiry"):
            ai_reply = self.owner_private.post(
                ROOT + "sales/ask",
                json=dict(
                    branch_id=self.branch_id,
                    conversation=uuid4().hex,
                    question=question,
                ),
            )
            self.assertEqual(ai_reply.status_code, 200, ai_reply.text)
            for sentinel in (
                SENTINEL_GREETING,
                SENTINEL_GIVEN,
                SENTINEL_PHONE_E164,
                SENTINEL_EMAIL_NORM,
            ):
                self.assertNotIn(sentinel, ai_reply.text)

        for action in ("report", "ranking", "brief"):
            rep = self.owner_private.post(
                ROOT + "sales/read",
                json=dict(action=action, branch_id=self.branch_id),
            )
            self.assertEqual(rep.status_code, 200, rep.text)
            for sentinel in (
                SENTINEL_GREETING,
                SENTINEL_GIVEN,
                SENTINEL_PHONE_E164,
                SENTINEL_EMAIL_NORM,
            ):
                self.assertNotIn(sentinel, rep.text)

        # Backup and restore into an isolated database.
        snapshot = Path(self.directory) / "pre-restore.db"
        restored = Path(self.directory) / "post-restore.db"
        self.db.backup(snapshot)
        Database(snapshot).restore(restored)

        restored_cfg = self.private_config.model_copy(update=dict(database=restored))
        restored_owner = self.login(settings=restored_cfg)

        # Summary and export remain available for reconciliation, clearly flagged revalidation_required.
        summary = self._staff_private(
            "summary", cust_id, client=restored_owner, purpose="customer_request"
        )
        self.assertTrue(summary["revalidation_required"])
        self.assertFalse(summary["active"])
        self.assertEqual(summary["version"], 2)

        # Reveal and assisted edits are blocked while organization is frozen after restore.
        reveal_frozen = self._staff_private(
            "reveal",
            cust_id,
            409,
            client=restored_owner,
            purpose="award_contact",
            fields=["phone"],
            confirmed=True,
        )
        self.assertEqual(reveal_frozen["detail"], "frozen")

        # Even after sales_freeze is cleared and customer re-activated in reconciliation,
        # reveal stays blocked until explicit revalidation is completed.
        with Database(restored).transaction(write=True) as conn:
            conn.execute("DELETE FROM sales_freeze")
            conn.execute("UPDATE customer SET active=1 WHERE id=?", (cust_id,))

        reveal_reval = self._staff_private(
            "reveal",
            cust_id,
            409,
            client=restored_owner,
            purpose="award_contact",
            fields=["phone"],
            confirmed=True,
        )
        self.assertEqual(reveal_reval["detail"], "revalidation_required")

        # Explicit revalidation lifts the block and audits the recovery check.
        revalidated = self._staff_private(
            "revalidate",
            cust_id,
            client=restored_owner,
            version=2,
            request_evidence="in_person_verified",
            titular_verified_in_person=True,
        )
        self.assertFalse(revalidated["revalidation_required"])
        self.assertEqual(revalidated["version"], 3)

        revealed = self._staff_private(
            "reveal",
            cust_id,
            client=restored_owner,
            purpose="award_contact",
            fields=["phone"],
            confirmed=True,
        )
        self.assertEqual(revealed["phone"], SENTINEL_PHONE_E164)
