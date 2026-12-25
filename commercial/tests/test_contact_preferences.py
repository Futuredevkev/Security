"""End-to-end tests for destination verification, versioned consents, and suppressions."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial import contact_preferences
from commercial.campaign_rules import Rules
from commercial.contact_preferences import (
    CHALLENGE_MAX_ATTEMPTS,
    CHALLENGE_RESEND_COOLDOWN_SECONDS,
    CHALLENGE_TTL_SECONDS,
    NOTICE_VERSIONS,
    VerificationDelivery,
    channel_eligibility,
    lift_provider_suppression,
    record_provider_suppression_by_destination,
)
from commercial.db import Database
from commercial.models import Settings
from commercial.portal import create_app as create_portal_app
from commercial.private_crypto import init_keyring_file
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture

PRIVATE_ROOT = ROOT + "customers/private/"
SENTINEL_PHONE_A = "+59899112233"
SENTINEL_PHONE_B = "+59899445566"
SENTINEL_EMAIL_A = "Titular.A+Award@example.test"
SENTINEL_EMAIL_B = "Titular.B+Award@example.test"


class ContactPreferencesTest(PortalFixture):
    """Verify destination verification, versioned consents, opt-outs, and restore rules."""

    def setUp(self) -> None:
        super().setUp()
        self.key_file = Path(self.directory) / "private-keyring.json"
        init_keyring_file(self.key_file, "k1")
        self.pref_config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring_file=self.key_file,
            )
        )
        self.owner_pref = self.login(settings=self.pref_config)
        self.deliveries: list[VerificationDelivery] = []

    def _capture_delivery(self, delivery: VerificationDelivery) -> None:
        self.deliveries.append(delivery)

    def _enroll_portal(
        self,
        number: str,
        alias: str,
        *,
        settings: Settings | None = None,
        join_loyalty: bool = False,
        visits: bool = False,
        use_sender: bool = True,
    ) -> tuple[TestClient, str]:
        invite = self.staff_action("invite")["code"]
        cfg = settings or self.pref_config
        sender = self._capture_delivery if use_sender else None
        client = self.enterContext(
            TestClient(
                create_portal_app(cfg, verification_sender=sender),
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
                visits=visits,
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

    def _portal(
        self, client: TestClient, action: str, status: int = 200, **fields: Any
    ) -> Row:
        response = client.post(ROOT + "account", json={"action": action, **fields})
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
        return dict(response.json())

    def _staff(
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
        read = action in {"summary", "reveal", "export", "history", "contact_history"}
        response = (client or self.owner_pref).post(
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
        return dict(response.json())

    def test_defaults_strict_separation_and_no_inheritance(self) -> None:
        """All external and optional consents start off, never inherit visits/segmentation/other accounts."""
        self.prepare()
        # Customer A enables visits and loyalty segmentation, plus saves phone/email/whatsapp.
        titular_a, cust_a = self._enroll_portal(
            "11" * 8, "Member A", join_loyalty=True, visits=True
        )
        self._portal(
            titular_a,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Ana",
            phone=SENTINEL_PHONE_A,
            whatsapp_available=True,
            email=SENTINEL_EMAIL_A,
            preferred_channel="whatsapp",
        )

        # Every consent row defaults to granted=False (zero pre-checked boxes).
        view = self._portal(titular_a, "contact_view")
        for purpose in (
            "award_available",
            "award_reminder",
            "final_rank_no_prize",
            "promotional",
        ):
            for channel in ("portal", "email", "sms", "whatsapp", "push"):
                self.assertFalse(view["consents"][purpose][channel]["granted"])
                self.assertFalse(view["consents"][purpose][channel]["explicit"])

        # Local portal inbox is eligible by default only for award_available; optional/external stay off.
        self.assertTrue(view["eligibility"]["award_available"]["portal"]["eligible"])
        self.assertEqual(
            view["eligibility"]["award_available"]["portal"]["reason"],
            "portal_local_default",
        )
        self.assertFalse(view["eligibility"]["award_reminder"]["portal"]["eligible"])
        self.assertEqual(
            view["eligibility"]["award_reminder"]["portal"]["reason"],
            "consent_missing",
        )
        self.assertFalse(
            view["eligibility"]["final_rank_no_prize"]["portal"]["eligible"]
        )
        for ch in ("email", "sms", "whatsapp"):
            self.assertFalse(view["eligibility"]["award_available"][ch]["eligible"])
            self.assertEqual(
                view["eligibility"]["award_available"][ch]["reason"],
                "destination_unverified",
            )
        self.assertEqual(
            view["eligibility"]["award_available"]["push"]["reason"], "consent_missing"
        )
        self.assertEqual(
            view["eligibility"]["promotional"]["email"]["reason"], "purpose_disabled"
        )

        # Promotional consent cannot be granted (bulk marketing is out of scope).
        promo_denied = self._portal(
            titular_a,
            "contact_consent_set",
            403,
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="promotional",
                    channel="email",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["promotional"],
                )
            ],
        )
        self.assertEqual(promo_denied["detail"], "promotional_disabled")

        # Outdated notice version or wrong password is rejected.
        self._portal(
            titular_a,
            "contact_consent_set",
            422,
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="sms",
                    granted=True,
                    notice_version="wrong-version",
                )
            ],
        )
        self._portal(
            titular_a,
            "contact_consent_set",
            401,
            password="wrong password value",
            decisions=[
                dict(
                    purpose="award_available",
                    channel="sms",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                )
            ],
        )

        # Verify A's phone via SMS, then verify SMS verification does NOT enable SMS or WhatsApp consent!
        req_a = self._portal(
            titular_a,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        self.assertEqual(len(self.deliveries), 1)
        code_a = self.deliveries[-1].code
        # HTTP response MUST NOT leak OTP code or raw destination.
        self.assertNotIn(code_a, json.dumps(req_a))
        self.assertNotIn(SENTINEL_PHONE_A, json.dumps(req_a))
        confirmed = self._portal(
            titular_a,
            "contact_verify_confirm",
            challenge_id=req_a["challenge_id"],
            code=code_a,
        )
        self.assertTrue(confirmed["verified"])

        after_verify = self._portal(titular_a, "contact_view")
        self.assertTrue(after_verify["verification"]["phone"]["verified"])
        self.assertFalse(after_verify["verification"]["email"]["verified"])
        # Phone verification NEVER auto-enables SMS or WhatsApp!
        self.assertFalse(after_verify["consents"]["award_available"]["sms"]["granted"])
        self.assertFalse(
            after_verify["consents"]["award_available"]["whatsapp"]["granted"]
        )
        self.assertEqual(
            after_verify["eligibility"]["award_available"]["sms"]["reason"],
            "consent_missing",
        )
        self.assertEqual(
            after_verify["eligibility"]["award_available"]["whatsapp"]["reason"],
            "consent_missing",
        )

        # Granting SMS for award_available does NOT enable WhatsApp, email, or award_reminder.
        self._portal(
            titular_a,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="sms",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                )
            ],
        )
        after_sms = self._portal(titular_a, "contact_view")
        self.assertTrue(after_sms["eligibility"]["award_available"]["sms"]["eligible"])
        self.assertFalse(
            after_sms["eligibility"]["award_available"]["whatsapp"]["eligible"]
        )
        self.assertFalse(after_sms["eligibility"]["award_reminder"]["sms"]["eligible"])
        self.assertFalse(
            after_sms["eligibility"]["final_rank_no_prize"]["sms"]["eligible"]
        )

        # Shared/recycled phone on Customer B NEVER inherits Customer A's verification or consent,
        # and saving the same phone does not enumerate Customer A!
        titular_b, _ = self._enroll_portal("22" * 8, "Member B", join_loyalty=True)
        self._portal(
            titular_b,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Bruno",
            phone=SENTINEL_PHONE_A,
            whatsapp_available=True,
        )
        view_b = self._portal(titular_b, "contact_view")
        self.assertFalse(view_b["verification"]["phone"]["verified"])
        self.assertFalse(view_b["consents"]["award_available"]["sms"]["granted"])
        self.assertEqual(
            view_b["eligibility"]["award_available"]["sms"]["reason"],
            "destination_unverified",
        )

        # Customer without portal or phone still evaluates cleanly for owner.
        enrolled = self.owner_pref.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="enroll",
                branch_id=self.branch_id,
                name="CounterOnly",
                language="es-UY",
                consent=True,
                visits=False,
            ),
        )
        self.assertEqual(enrolled.status_code, 200, enrolled.text)
        no_portal_id = enrolled.json()["id"]
        owner_sum = self._staff("summary", no_portal_id, purpose="award_contact")
        self.assertEqual(
            owner_sum["contact"]["eligibility"]["award_available"]["portal"]["reason"],
            "no_portal_account",
        )
        self.assertEqual(
            owner_sum["contact"]["eligibility"]["award_available"]["sms"]["reason"],
            "no_destination",
        )

    def test_verification_lifecycle_expiry_lockout_ratelimit_and_invalidation(
        self,
    ) -> None:
        """Exercise single-use OTP bounds, durable attempt lockout, cooldown, expiry, and change invalidation."""
        titular_a, cust_a = self._enroll_portal("33" * 8, "Verify A")
        titular_b, _ = self._enroll_portal("44" * 8, "Verify B")
        self._portal(
            titular_a,
            "private_update",
            password=PASSWORD,
            version=0,
            phone=SENTINEL_PHONE_A,
            whatsapp_available=True,
            email=SENTINEL_EMAIL_A,
        )
        self._portal(
            titular_b,
            "private_update",
            password=PASSWORD,
            version=0,
            phone=SENTINEL_PHONE_B,
        )

        base_ts = 1_770_000_000
        with patch.object(contact_preferences, "now", return_value=base_ts):
            req1 = self._portal(
                titular_a,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="phone",
                channel="sms",
            )
            code1 = self.deliveries[-1].code
            self.assertEqual(req1["expires_ts"], base_ts + CHALLENGE_TTL_SECONDS)

            # Immediate resend inside cooldown is rate-limited (429).
            self._portal(
                titular_a,
                "contact_verify_request",
                429,
                password=PASSWORD,
                destination_type="phone",
                channel="sms",
            )

            # Titular B cannot confirm Titular A's challenge (neutral 409 verification_failed).
            cross = self._portal(
                titular_b,
                "contact_verify_confirm",
                409,
                challenge_id=req1["challenge_id"],
                code=code1,
            )
            self.assertEqual(cross["detail"], "verification_failed")

            # Wrong code attempts MUST persist across 409 responses and lock on attempt 5!
            wrong_code = "000000" if code1 != "000000" else "999999"
            for attempt_num in range(1, CHALLENGE_MAX_ATTEMPTS + 1):
                fail = self._portal(
                    titular_a,
                    "contact_verify_confirm",
                    409,
                    challenge_id=req1["challenge_id"],
                    code=wrong_code,
                )
                self.assertEqual(fail["detail"], "verification_failed")
                with self.db.transaction() as conn:
                    ch_row = conn.execute(
                        "SELECT attempts, status FROM customer_contact_challenge WHERE id=?",
                        (req1["challenge_id"],),
                    ).fetchone()
                    self.assertEqual(int(ch_row["attempts"]), attempt_num)
                    expected_status = (
                        "locked" if attempt_num >= CHALLENGE_MAX_ATTEMPTS else "pending"
                    )
                    self.assertEqual(str(ch_row["status"]), expected_status)

            # Once locked, even the genuine code MUST fail.
            locked_fail = self._portal(
                titular_a,
                "contact_verify_confirm",
                409,
                challenge_id=req1["challenge_id"],
                code=code1,
            )
            self.assertEqual(locked_fail["detail"], "verification_failed")

        # After cooldown, request a fresh challenge and test expiration at TTL boundary.
        t2 = base_ts + CHALLENGE_RESEND_COOLDOWN_SECONDS + 5
        with patch.object(contact_preferences, "now", return_value=t2):
            req2 = self._portal(
                titular_a,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="phone",
                channel="whatsapp",
            )
            code2 = self.deliveries[-1].code

        with patch.object(
            contact_preferences, "now", return_value=t2 + CHALLENGE_TTL_SECONDS
        ):
            expired_fail = self._portal(
                titular_a,
                "contact_verify_confirm",
                409,
                challenge_id=req2["challenge_id"],
                code=code2,
            )
            self.assertEqual(expired_fail["detail"], "verification_failed")
            with self.db.transaction() as conn:
                status_val = conn.execute(
                    "SELECT status FROM customer_contact_challenge WHERE id=?",
                    (req2["challenge_id"],),
                ).fetchone()[0]
                self.assertEqual(status_val, "expired")

        # Request challenge #3, confirm once, and prove single-use replay fails.
        t3 = t2 + CHALLENGE_TTL_SECONDS + 10
        with patch.object(contact_preferences, "now", return_value=t3):
            req3 = self._portal(
                titular_a,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="phone",
                channel="whatsapp",
            )
            code3 = self.deliveries[-1].code
            ok = self._portal(
                titular_a,
                "contact_verify_confirm",
                challenge_id=req3["challenge_id"],
                code=code3,
            )
            self.assertTrue(ok["verified"])
            self.assertEqual(ok["method"], "whatsapp")
            self.assertEqual(ok["destination_version"], 1)

            # Replaying the exact same single-use code fails cleanly.
            replay = self._portal(
                titular_a,
                "contact_verify_confirm",
                409,
                challenge_id=req3["challenge_id"],
                code=code3,
            )
            self.assertEqual(replay["detail"], "verification_failed")

            # Verify email as well, and request another phone challenge to test invalidation on change.
            email_req = self._portal(
                titular_a,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="email",
                channel="email",
            )
            email_code = self.deliveries[-1].code
            self._portal(
                titular_a,
                "contact_verify_confirm",
                challenge_id=email_req["challenge_id"],
                code=email_code,
            )

        t4 = t3 + CHALLENGE_RESEND_COOLDOWN_SECONDS + 5
        with patch.object(contact_preferences, "now", return_value=t4):
            pending_req = self._portal(
                titular_a,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="phone",
                channel="sms",
            )
            pending_code = self.deliveries[-1].code

            # Changing phone immediately revokes prior phone verification AND cancels pending challenge,
            # while leaving email verification intact!
            self._portal(
                titular_a,
                "private_update",
                password=PASSWORD,
                version=1,
                phone=SENTINEL_PHONE_B,
                whatsapp_available=True,
                email=SENTINEL_EMAIL_A,
            )
            view_after = self._portal(titular_a, "contact_view")
            self.assertFalse(view_after["verification"]["phone"]["verified"])
            self.assertEqual(
                view_after["verification"]["phone"]["destination_version"], 2
            )
            self.assertTrue(view_after["verification"]["email"]["verified"])

            # Submitting the pre-change pending challenge code fails.
            self._portal(
                titular_a,
                "contact_verify_confirm",
                409,
                challenge_id=pending_req["challenge_id"],
                code=pending_code,
            )

            # Even reverting back to the original phone number bumps phone_version=3 and requires fresh verification.
            self._portal(
                titular_a,
                "private_update",
                password=PASSWORD,
                version=2,
                phone=SENTINEL_PHONE_A,
                whatsapp_available=True,
                email=SENTINEL_EMAIL_A,
            )
            view_reverted = self._portal(titular_a, "contact_view")
            self.assertFalse(view_reverted["verification"]["phone"]["verified"])
            self.assertEqual(
                view_reverted["verification"]["phone"]["destination_version"], 3
            )

        # Hourly cap: 5 challenges within one hour succeeded/exhausted -> 6th fails 429.
        # (We already had 4 phone challenges within the last 1800 seconds.)
        t5 = t4 + CHALLENGE_RESEND_COOLDOWN_SECONDS + 5
        with patch.object(contact_preferences, "now", return_value=t5):
            req5 = self._portal(
                titular_a,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="phone",
                channel="sms",
            )
            code5 = self.deliveries[-1].code
        t6 = t5 + CHALLENGE_RESEND_COOLDOWN_SECONDS + 5
        with patch.object(contact_preferences, "now", return_value=t6):
            self._portal(
                titular_a,
                "contact_verify_request",
                429,
                password=PASSWORD,
                destination_type="phone",
                channel="sms",
            )
            # Logout destroys pending challenges so they cannot be confirmed after re-login.
            self.assertEqual(titular_a.post(ROOT + "logout", json={}).status_code, 200)
            relog = titular_a.post(
                ROOT + "login", json=dict(number="33" * 8, password=PASSWORD)
            )
            self.assertEqual(relog.status_code, 200)
            titular_a.headers["X-CSRF-Token"] = relog.json()["csrf"]
            self._portal(
                titular_a,
                "contact_verify_confirm",
                409,
                challenge_id=req5["challenge_id"],
                code=code5,
            )

        # Unconfigured sender (rehearsal without external transport) never confirms an undelivered challenge.
        titular_no_sender, _ = self._enroll_portal(
            "45" * 8, "NoSender", use_sender=False
        )
        self._portal(
            titular_no_sender,
            "private_update",
            password=PASSWORD,
            version=0,
            email=SENTINEL_EMAIL_B,
        )
        unconf = self._portal(
            titular_no_sender,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="email",
            channel="email",
        )
        self.assertTrue(unconf["accepted"])
        with self.db.transaction() as conn:
            dstate = conn.execute(
                "SELECT dispatch_state FROM customer_contact_challenge WHERE id=?",
                (unconf["challenge_id"],),
            ).fetchone()[0]
            self.assertEqual(dstate, "unconfigured")

        # Plaintext OTP codes and raw contacts never appear in SQLite dump or staff audit logs.
        with self.db.transaction() as conn:
            dump = "".join(conn.iterdump())
        for secret in (
            SENTINEL_PHONE_A,
            SENTINEL_PHONE_B,
            SENTINEL_EMAIL_A,
            SENTINEL_EMAIL_B,
        ):
            self.assertNotIn(secret, dump)
        # Owner history reads cleanly without exposing raw destinations or OTP codes.
        hist = self._staff("contact_history", cust_a)
        self.assertTrue(hist["contact_events"])
        self.assertNotIn(SENTINEL_PHONE_A, json.dumps(hist))

    def test_authorization_opt_out_provider_suppression_and_award_preservation(
        self,
    ) -> None:
        """Owners cannot fake verification/consent, provider opt-outs block bypass, awards remain redeemable."""
        self.prepare()
        winner, winner_id = self._enroll_portal(
            "55" * 8, "Award Winner", join_loyalty=True
        )
        self._portal(
            winner,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Sofia",
            phone=SENTINEL_PHONE_A,
            whatsapp_available=True,
            email=SENTINEL_EMAIL_A,
            preferred_channel="sms",
        )

        # Create a real available campaign award for winner.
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
        present = self._portal(winner, "present")["code"]
        preview = self.staff_action("preview", amount=80000, code=present)
        self.staff_action(
            "purchase",
            amount=80000,
            expected_points=preview["points"],
            code=present,
            version=preview["version"],
            program_version=1,
            payments={"cash": 80000},
        )
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            command(self, "close", id=cid, version=3)

        award_before = self._portal(winner, "view")["campaigns"][0]["awards"][0]
        self.assertEqual(award_before["state"], "available")
        award_proof = str(award_before["proof"])

        # Owner CANNOT verify destinations, grant consent, or lift suppressions via API.
        for forbidden_action in (
            "contact_verify",
            "contact_consent_set",
            "contact_lift_suppression",
        ):
            self._staff(forbidden_action, winner_id, 422)
        self._staff(
            "assisted_upsert",
            winner_id,
            422,
            version=1,
            request_evidence="in_person_verified",
            titular_verified_in_person=True,
            phone_verified=True,
        )

        # Non-owner roles (manager, admin, cashier, seller) are denied 403 on all contact actions.
        for role, branch in (
            ("admin", None),
            ("manager", self.branch_id),
            ("cashier", self.branch_id),
            ("seller", self.branch_id),
        ):
            self.change(
                "users",
                username=f"cp_{role}",
                role=role,
                branch_id=branch,
                password=PASSWORD,
            )
            client = self.login(f"cp_{role}", settings=self.pref_config)
            self._staff("contact_history", winner_id, 403, client=client)
            self._staff(
                "contact_record_opt_out",
                winner_id,
                403,
                client=client,
                channel="sms",
                request_evidence="in_person_verified",
                confirmed=True,
            )
            self._staff(
                "contact_record_provider_suppression",
                winner_id,
                403,
                client=client,
                destination_type="phone",
                channel="sms",
                source="provider_opt_out",
                reason="sms_stop",
                confirmed=True,
            )

        # Titular verifies phone and email and opts into SMS, WhatsApp, and Email for award_available.
        p_req = self._portal(
            winner,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        self._portal(
            winner,
            "contact_verify_confirm",
            challenge_id=p_req["challenge_id"],
            code=self.deliveries[-1].code,
        )
        e_req = self._portal(
            winner,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="email",
            channel="email",
        )
        self._portal(
            winner,
            "contact_verify_confirm",
            challenge_id=e_req["challenge_id"],
            code=self.deliveries[-1].code,
        )
        self._portal(
            winner,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel=ch,
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                )
                for ch in ("sms", "whatsapp", "email")
            ],
        )

        # Verify authoritative backend channel_eligibility() returns eligible=True for all 3.
        with self.db.transaction() as conn:
            for ch in ("sms", "whatsapp", "email"):
                dec = channel_eligibility(
                    conn,
                    self.pref_config,
                    self.org,
                    self.branch_id,
                    winner_id,
                    "award_available",
                    ch,
                )
                self.assertTrue(dec.eligible, f"{ch}: {dec}")
                self.assertEqual(dec.reason, "eligible")

        # Titular self-service opt-out on email revokes email immediately without touching SMS or WhatsApp.
        opt_email = self._portal(
            winner,
            "contact_opt_out",
            password=PASSWORD,
            channel="email",
            confirmed=True,
        )
        self.assertTrue(opt_email["opted_out"])
        view_after_opt = self._portal(winner, "contact_view")
        self.assertEqual(
            view_after_opt["eligibility"]["award_available"]["email"]["reason"],
            "titular_suppressed",
        )
        self.assertTrue(
            view_after_opt["eligibility"]["award_available"]["sms"]["eligible"]
        )
        # Re-opting into email without lift_self_opt_out is blocked (409 opt_out_active).
        email_ver = view_after_opt["consents"]["award_available"]["email"]["version"]
        self._portal(
            winner,
            "contact_consent_set",
            409,
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="email",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                    expected_version=email_ver,
                )
            ],
        )
        # Explicit titular re-opt-in with lift_self_opt_out=True restores email eligibility.
        self._portal(
            winner,
            "contact_consent_set",
            password=PASSWORD,
            lift_self_opt_out=True,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="email",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                    expected_version=email_ver,
                )
            ],
        )
        self.assertTrue(
            self._portal(winner, "contact_view")["eligibility"]["award_available"][
                "email"
            ]["eligible"]
        )

        # Provider STOP on SMS (via owner or webhook) blocks SMS strictly, even if titular tries lift_self_opt_out=True!
        sup = self._staff(
            "contact_record_provider_suppression",
            winner_id,
            destination_type="phone",
            channel="sms",
            source="provider_opt_out",
            reason="sms_stop",
            provider_ref="carrier-stop-001",
            confirmed=True,
        )
        self.assertEqual(sup["revoked_count"], 1)

        view_stopped = self._portal(winner, "contact_view")
        self.assertEqual(
            view_stopped["eligibility"]["award_available"]["sms"]["reason"],
            "provider_suppressed",
        )
        # WhatsApp on the same phone remains eligible because carrier STOP targeted SMS only.
        self.assertTrue(
            view_stopped["eligibility"]["award_available"]["whatsapp"]["eligible"]
        )

        # Titular CANNOT bypass provider STOP even with lift_self_opt_out=True.
        sms_ver = view_stopped["consents"]["award_available"]["sms"]["version"]
        bypass = self._portal(
            winner,
            "contact_consent_set",
            409,
            password=PASSWORD,
            lift_self_opt_out=True,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="sms",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                    expected_version=sms_ver,
                )
            ],
        )
        self.assertEqual(bypass["detail"], "provider_suppressed")

        # Another customer with the same carrier-stopped number also receives neutral response on verify_request
        # and does NOT dispatch an SMS!
        other, _ = self._enroll_portal("56" * 8, "OtherSamePhone")
        self._portal(
            other,
            "private_update",
            password=PASSWORD,
            version=0,
            phone=SENTINEL_PHONE_A,
        )
        before_count = len(self.deliveries)
        neutral_req = self._portal(
            other,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        self.assertTrue(neutral_req["accepted"])
        self.assertEqual(len(self.deliveries), before_count)

        # Owner records in-person customer opt-out on WhatsApp (restrictive only).
        self._staff(
            "contact_record_opt_out",
            winner_id,
            channel="whatsapp",
            request_evidence="in_person_verified",
            confirmed=True,
        )
        self.assertEqual(
            self._portal(winner, "contact_view")["eligibility"]["award_available"][
                "whatsapp"
            ]["reason"],
            "titular_suppressed",
        )

        # Revoking ALL consents (including portal) NEVER annuls an available campaign award!
        self._portal(
            winner,
            "contact_opt_out",
            password=PASSWORD,
            channel="all",
            confirmed=True,
        )
        wallet_after = self._portal(winner, "view")["campaigns"][0]["awards"][0]
        self.assertEqual(wallet_after["state"], "available")
        self.assertEqual(wallet_after["proof"], award_proof)
        delivered = command(
            self,
            "deliver",
            id=cid,
            version=4,
            award=award_before["id"],
            proof=award_proof,
        )
        self.assertEqual(delivered["receipt"], delivered["receipt"])
        self.assertTrue(delivered["receipt"])
        with self.db.transaction() as conn:
            final_state = conn.execute(
                "SELECT state FROM campaign_award WHERE id=?",
                (award_before["id"],),
            ).fetchone()[0]
            self.assertEqual(final_state, "redeemed")

        # Backend provider webhook helper + system re-opt-in helper work cleanly.
        with self.db.transaction(write=True) as conn:
            sup_id = record_provider_suppression_by_destination(
                conn,
                self.pref_config,
                self.org,
                branch_id=None,
                destination_type="email",
                normalized_destination=SENTINEL_EMAIL_B,
                channel="email",
                source="provider_hard_bounce",
                reason="hard_bounce",
                provider_ref="smtp-550-01",
            )
            self.assertEqual(len(sup_id), 32)
            lifted = lift_provider_suppression(
                conn,
                self.pref_config,
                self.org,
                destination_type="email",
                normalized_destination=SENTINEL_EMAIL_B,
                channel="email",
            )
            self.assertEqual(lifted, 1)

    def test_key_rotation_restore_reconciliation_clear_close_erase_and_isolation(
        self,
    ) -> None:
        """Verify key rotation of verifications/suppressions, post-restore zero resurrection, purge, and isolation."""
        self.prepare()
        titular, cust_id = self._enroll_portal(
            "66" * 8, "Lifecycle Member", join_loyalty=True
        )
        self._portal(
            titular,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Lucia",
            phone=SENTINEL_PHONE_A,
            whatsapp_available=True,
            email=SENTINEL_EMAIL_A,
            preferred_channel="email",
        )
        # Verify both phone and email, grant email + sms consent, and create one provider suppression on SENTINEL_EMAIL_B.
        p_req = self._portal(
            titular,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        self._portal(
            titular,
            "contact_verify_confirm",
            challenge_id=p_req["challenge_id"],
            code=self.deliveries[-1].code,
        )
        e_req = self._portal(
            titular,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="email",
            channel="email",
        )
        self._portal(
            titular,
            "contact_verify_confirm",
            challenge_id=e_req["challenge_id"],
            code=self.deliveries[-1].code,
        )
        self._portal(
            titular,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="email",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                ),
                dict(
                    purpose="award_available",
                    channel="sms",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                ),
            ],
        )
        with self.db.transaction(write=True) as conn:
            record_provider_suppression_by_destination(
                conn,
                self.pref_config,
                self.org,
                branch_id=None,
                destination_type="email",
                normalized_destination=SENTINEL_EMAIL_B,
                channel="email",
                source="provider_hard_bounce",
                reason="hard_bounce",
            )

        # CLI key rotation from k1 -> k2 re-keys profile, verifications, and suppressions cleanly!
        cli = [sys.executable, "-m", "commercial.admin"]
        subprocess.run(
            [*cli, "add-private-key", str(self.key_file), "k2", "--activate"],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        rot = subprocess.run(
            [
                *cli,
                "rotate-private-keys",
                str(self.settings.database),
                str(self.key_file),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertIn("2 verifications", rot.stdout)
        self.assertIn("1 suppressions", rot.stdout)
        subprocess.run(
            [
                *cli,
                "retire-private-key",
                str(self.key_file),
                str(self.settings.database),
                "k1",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        # After retiring k1, verification & eligibility remain intact under k2.
        post_rot = self._portal(titular, "contact_view")
        self.assertTrue(post_rot["verification"]["phone"]["verified"])
        self.assertTrue(post_rot["verification"]["email"]["verified"])
        self.assertTrue(post_rot["eligibility"]["award_available"]["email"]["eligible"])

        # Verify AI staff_chat, sales reports, and audit logs never leak contact sentinels or codes.
        for question in ("sales", "repeat", "expiry"):
            ai_reply = self.owner_pref.post(
                ROOT + "sales/ask",
                json=dict(
                    branch_id=self.branch_id,
                    conversation=uuid4().hex,
                    question=question,
                ),
            )
            self.assertEqual(ai_reply.status_code, 200, ai_reply.text)
            for sentinel in (SENTINEL_PHONE_A, SENTINEL_EMAIL_A, SENTINEL_EMAIL_B):
                self.assertNotIn(sentinel, ai_reply.text)
        for action in ("report", "ranking", "brief"):
            rep = self.owner_pref.post(
                ROOT + "sales/read",
                json=dict(action=action, branch_id=self.branch_id),
            )
            self.assertEqual(rep.status_code, 200, rep.text)
            for sentinel in (SENTINEL_PHONE_A, SENTINEL_EMAIL_A, SENTINEL_EMAIL_B):
                self.assertNotIn(sentinel, rep.text)
        audit_text = json.dumps(self.owner_pref.get(ROOT + "audit").json()["items"])
        for sentinel in (SENTINEL_PHONE_A, SENTINEL_EMAIL_A, SENTINEL_EMAIL_B, cust_id):
            self.assertNotIn(sentinel, audit_text)

        # Open a pending challenge before backup to verify restore deletes it.
        with patch.object(
            contact_preferences, "now", return_value=contact_preferences.now() + 120
        ):
            self._portal(
                titular,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="phone",
                channel="sms",
            )

        # Backup at T1 (while SMS and email are granted), then restore to isolated DB.
        snapshot = Path(self.directory) / "pref-backup.db"
        restored = Path(self.directory) / "pref-restored.db"
        self.db.backup(snapshot)
        Database(snapshot).restore(restored)

        # Verify restore destroyed open challenges, flagged consents & verifications, and prevented resurrection!
        restored_db = Database(restored)
        restored_cfg = self.pref_config.model_copy(update=dict(database=restored))
        with restored_db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_contact_challenge"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_contact_consent WHERE revalidation_required=1"
                ).fetchone()[0],
                2,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_contact_verification WHERE revalidation_required=1"
                ).fetchone()[0],
                2,
            )
            # While frozen, eligibility is organization_frozen.
            self.assertEqual(
                channel_eligibility(
                    conn,
                    restored_cfg,
                    self.org,
                    self.branch_id,
                    cust_id,
                    "award_available",
                    "email",
                ).reason,
                "organization_frozen",
            )

        # Even after clearing sales_freeze and re-activating customer + owner revalidating profile,
        # restored consents and verifications MUST STILL stay blocked (zero silent resurrection!).
        with restored_db.transaction(write=True) as conn:
            conn.execute("DELETE FROM sales_freeze")
            conn.execute("UPDATE customer SET active=1 WHERE id=?", (cust_id,))
        restored_owner = self.login(settings=restored_cfg)
        self._staff(
            "revalidate",
            cust_id,
            client=restored_owner,
            version=2,
            request_evidence="in_person_verified",
            titular_verified_in_person=True,
        )
        with restored_db.transaction() as conn:
            dec_after_owner = channel_eligibility(
                conn,
                restored_cfg,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "email",
            )
            self.assertFalse(dec_after_owner.eligible)
            self.assertEqual(dec_after_owner.reason, "revalidation_required")

        # Only fresh in-person recovery activation + fresh verification + fresh consent re-confirmation re-enables email!
        act_resp = restored_owner.post(
            ROOT + "sales/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="activate",
                branch_id=self.branch_id,
                customer_id=cust_id,
            ),
        )
        self.assertEqual(act_resp.status_code, 200, act_resp.text)
        activate_code = act_resp.json()["code"]
        restored_deliveries: list[VerificationDelivery] = []
        restored_portal = self.enterContext(
            TestClient(
                create_portal_app(
                    restored_cfg,
                    verification_sender=restored_deliveries.append,
                ),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        relog = restored_portal.post(
            ROOT + "register",
            json=dict(
                number="66" * 8,
                password=PASSWORD,
                code=activate_code,
                consent=True,
            ),
        )
        self.assertEqual(relog.status_code, 200, relog.text)
        restored_portal.headers["X-CSRF-Token"] = relog.json()["csrf"]

        r_req = self._portal(
            restored_portal,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="email",
            channel="email",
        )
        self._portal(
            restored_portal,
            "contact_verify_confirm",
            challenge_id=r_req["challenge_id"],
            code=restored_deliveries[-1].code,
        )
        r_view = self._portal(restored_portal, "contact_view")
        # Consent is still flagged revalidation_required even after email is verified!
        self.assertEqual(
            r_view["eligibility"]["award_available"]["email"]["reason"],
            "revalidation_required",
        )
        email_cver = r_view["consents"]["award_available"]["email"]["version"]
        self._portal(
            restored_portal,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="email",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                    expected_version=email_cver,
                )
            ],
        )
        r_final = self._portal(restored_portal, "contact_view")
        self.assertTrue(r_final["eligibility"]["award_available"]["email"]["eligible"])
        # SMS was not re-confirmed, so SMS stays strictly blocked!
        self.assertEqual(
            r_final["eligibility"]["award_available"]["sms"]["reason"],
            "revalidation_required",
        )

        # Verify portal and owner rights exports include contact consent & verification history without actor_id.
        p_export = self._portal(titular, "private_export", password=PASSWORD)
        self.assertTrue(p_export["contact_verification"]["email"]["verified"])
        self.assertTrue(p_export["contact_consent_events"])
        self.assertTrue(p_export["contact_events"])
        for evt in p_export["contact_consent_events"] + p_export["contact_events"]:
            self.assertNotIn("actor_id", evt)

        o_export = self._staff("export", cust_id)
        self.assertTrue(o_export["contact_consent_events"])
        for evt in o_export["contact_consent_events"] + o_export["contact_events"]:
            self.assertNotIn("actor_id", evt)

        # Missing encryption key blocks external eligibility fail-closed, but portal opt-out STILL works!
        no_key_cfg = self.config.model_copy(
            update=dict(
                private_profiles=True, private_keyring=None, private_keyring_file=None
            )
        )
        with self.db.transaction() as conn:
            self.assertEqual(
                channel_eligibility(
                    conn,
                    no_key_cfg,
                    self.org,
                    self.branch_id,
                    cust_id,
                    "award_available",
                    "email",
                ).reason,
                "encryption_key_unavailable",
            )
            # Local portal inbox stays operational even without the encryption key.
            self.assertTrue(
                channel_eligibility(
                    conn,
                    no_key_cfg,
                    self.org,
                    self.branch_id,
                    cust_id,
                    "award_available",
                    "portal",
                ).eligible
            )
        portal_no_key = self.enterContext(
            TestClient(
                create_portal_app(no_key_cfg),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        nk_login = portal_no_key.post(
            ROOT + "login", json=dict(number="66" * 8, password=PASSWORD)
        )
        self.assertEqual(nk_login.status_code, 200)
        portal_no_key.headers["X-CSRF-Token"] = nk_login.json()["csrf"]
        nk_opt = self._portal(
            portal_no_key,
            "contact_opt_out",
            password=PASSWORD,
            channel="sms",
            confirmed=True,
        )
        self.assertTrue(nk_opt["opted_out"])
        self.assertTrue(nk_opt["destination_suppression_skipped"])

        # Re-login with key, clear private profile -> purges verifications, challenges, and revokes consents.
        relog_main = titular.post(
            ROOT + "login", json=dict(number="66" * 8, password=PASSWORD)
        )
        titular.headers["X-CSRF-Token"] = relog_main.json()["csrf"]
        self._portal(
            titular,
            "private_clear",
            password=PASSWORD,
            version=1,
            confirmed=True,
        )
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_contact_verification WHERE customer_id=?",
                    (cust_id,),
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_contact_consent WHERE customer_id=? AND granted=1",
                    (cust_id,),
                ).fetchone()[0],
                0,
            )

        # Close and erase cascades all subject-linked tables while preserving anonymous provider suppression!
        self._portal(titular, "close", password=PASSWORD, confirmed=True)
        cust_ver = self.owner_pref.post(
            ROOT + "customers/read",
            json=dict(action="history", branch_id=self.branch_id, id=cust_id),
        ).json()["profile"]["version"]
        self.owner_pref.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="close",
                branch_id=self.branch_id,
                id=cust_id,
                version=cust_ver,
            ),
        )
        self.owner_pref.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="erase",
                branch_id=self.branch_id,
                id=cust_id,
                version=cust_ver + 1,
            ),
        )
        with self.db.transaction() as conn:
            for tbl in (
                "customer_contact_verification",
                "customer_contact_challenge",
                "customer_contact_consent",
                "customer_contact_consent_event",
                "customer_contact_event",
            ):
                self.assertEqual(
                    conn.execute(
                        f"SELECT count(*) FROM {tbl} WHERE customer_id=?", (cust_id,)
                    ).fetchone()[0],
                    0,
                )
            # Anonymous provider hard-bounce suppression survives erasure cleanly.
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_contact_suppression WHERE active=1"
                ).fetchone()[0],
                1,
            )
            dump = "".join(conn.iterdump())
            for sentinel in (SENTINEL_PHONE_A, SENTINEL_EMAIL_A, SENTINEL_EMAIL_B):
                self.assertNotIn(sentinel, dump)

        # Cross-organization isolation: foreign owner cannot read contact_history or record opt-outs.
        _, other_cust = self._enroll_portal("77" * 8, "Scoped Target")
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner_cred = store.credentials(self.org, "owner")
            assert owner_cred
            foreign_org = store.provision(
                "ForeignOrg", "owner", owner_cred["password_hash"]
            )
        foreign_owner = self.login(org=foreign_org, settings=self.pref_config)
        self._staff("contact_history", other_cust, 404, client=foreign_owner)
        self._staff(
            "contact_record_opt_out",
            other_cust,
            404,
            client=foreign_owner,
            channel="all",
            request_evidence="written_request",
            confirmed=True,
        )
