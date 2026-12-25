"""End-to-end tests for reward notices, portal inbox, outbox, dispatcher, and recovery."""

from __future__ import annotations

import base64
import json
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from commercial import api, contact_preferences, portal, reward_notices
from commercial.campaign_rules import Rules
from commercial.contact_preferences import ExternalChannel, VerificationDelivery
from commercial.db import Database
from commercial.loyalty import Loyalty
from commercial.models import PrivateKeyring
from commercial.reward_notices import (
    ChannelMaturity,
    DispatchMessage,
    NoticeTransport,
    TransportResult,
)
from commercial.service import Refusal, Service
from commercial.store import Row, Store
from commercial.tests.test_api import ORIGIN, PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture

SENTINEL_PHONE = "+59899445566"
SENTINEL_EMAIL = "Winner.Sentinel+tag@example.test"


def _make_keyring(key_id: str = "k1") -> PrivateKeyring:
    raw = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    return PrivateKeyring.model_validate(
        {"active_key_id": key_id, "keys": {key_id: raw}}
    )


class FakeTransport:
    """Deterministic local fake transport for contract and failure-mode tests."""

    def __init__(
        self,
        name: str,
        outcomes: list[TransportResult | Exception] | None = None,
        *,
        reconcile_outcome: TransportResult | None = None,
    ) -> None:
        self.name = name
        self.maturity: ChannelMaturity = "locally_tested"
        self._outcomes = list(outcomes or [])
        self._reconcile_outcome = reconcile_outcome
        self.sent: list[DispatchMessage] = []
        self.reconcile_calls: list[tuple[str, str, str, str | None]] = []

    def send(self, message: DispatchMessage) -> TransportResult:
        self.sent.append(message)
        if self._outcomes:
            nxt = self._outcomes.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        return TransportResult(
            outcome="provider_accepted",
            provider_name=self.name,
            reason="accepted",
            provider_ref=f"{self.name}:{len(self.sent)}:{message.dispatch_id[:12]}",
            http_status=200,
        )

    def reconcile(
        self,
        *,
        organization_id: str,
        channel: ExternalChannel,
        idempotency_key: str,
        provider_ref: str | None,
    ) -> TransportResult | None:
        self.reconcile_calls.append(
            (organization_id, channel, idempotency_key, provider_ref)
        )
        return self._reconcile_outcome


class TestRewardNoticeLifecycle(PortalFixture):
    """Exercise portal inbox, transactional outbox, dispatcher, RBAC, and recovery."""

    def setUp(self) -> None:
        super().setUp()
        self.keyring = _make_keyring("k1")
        self.deliveries: list[VerificationDelivery] = []
        self.config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring=self.keyring,
            )
        )
        self.staff = self.login(settings=self.config)
        self.portal = self.enterContext(
            TestClient(
                portal.create_app(
                    self.config,
                    verification_sender=self.deliveries.append,
                ),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )

    def _new_portal_member(
        self, number: str, name: str, *, segmentation: bool = True
    ) -> tuple[TestClient, str]:
        invitation = self.staff_action("invite")["code"]
        client = self.enterContext(
            TestClient(
                portal.create_app(
                    self.config,
                    verification_sender=self.deliveries.append,
                ),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        reg = client.post(
            ROOT + "register",
            json=dict(
                number=number,
                password=PASSWORD,
                code=invitation,
                consent=True,
                profile=dict(name=name, language="es-UY"),
                visits=False,
            ),
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        client.headers["X-CSRF-Token"] = reg.json()["csrf"]
        joined = client.post(
            ROOT + "account",
            json=dict(
                action="join",
                version=1,
                confirmed=True,
                segmentation=segmentation,
            ),
        )
        self.assertEqual(joined.status_code, 200, joined.text)
        with self.db.transaction() as conn:
            cust_id = str(
                conn.execute(
                    "SELECT customer_id FROM portal_account WHERE number=?",
                    (number,),
                ).fetchone()[0]
            )
        return client, cust_id

    def _pcall(
        self, client: TestClient, action: str, status: int = 200, **fields: Any
    ) -> Row:
        resp = client.post(ROOT + "account", json=dict(action=action, **fields))
        self.assertEqual(resp.status_code, status, resp.text)
        return dict(resp.json())

    def _buy(self, client: TestClient, amount: int) -> Row:
        code = self._pcall(client, "present")["code"]
        preview = self.staff_action("preview", amount=amount, code=code)
        return self.staff_action(
            "purchase",
            amount=amount,
            expected_points=preview["points"],
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": amount},
        )

    def _notice_read(
        self,
        action: str,
        status: int = 200,
        *,
        client: TestClient | None = None,
        branch_id: str | None = None,
        **fields: Any,
    ) -> Row:
        resp = (client or self.staff).post(
            ROOT + "rewards/notices/read",
            json={"action": action, "branch_id": branch_id or self.branch_id, **fields},
        )
        self.assertEqual(resp.status_code, status, resp.text)
        return dict(resp.json())

    def _notice_write(
        self,
        action: str,
        status: int = 200,
        *,
        client: TestClient | None = None,
        branch_id: str | None = None,
        key: str | None = None,
        **fields: Any,
    ) -> Row:
        resp = (client or self.staff).post(
            ROOT + "rewards/notices/write",
            headers={"Idempotency-Key": key or str(uuid4())},
            json={"action": action, "branch_id": branch_id or self.branch_id, **fields},
        )
        self.assertEqual(resp.status_code, status, resp.text)
        return dict(resp.json())

    def _setup_verified_contact(
        self,
        client: TestClient,
        *,
        phone: str | None = SENTINEL_PHONE,
        email: str | None = SENTINEL_EMAIL,
        whatsapp_available: bool = True,
        preferred_channel: str | None = "sms",
        consent_channels: tuple[str, ...] = ("sms", "email"),
        purposes: tuple[str, ...] = ("award_available",),
    ) -> None:
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Ana",
            phone=phone,
            whatsapp_available=whatsapp_available,
            email=email,
            timezone="America/Montevideo",
            preferred_channel=preferred_channel,
        )
        if phone is not None:
            self.deliveries.clear()
            req = self._pcall(
                client,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="phone",
                channel="sms",
            )
            self.assertEqual(len(self.deliveries), 1)
            self._pcall(
                client,
                "contact_verify_confirm",
                challenge_id=req["challenge_id"],
                code=self.deliveries[-1].code,
            )
        if email is not None:
            self.deliveries.clear()
            req = self._pcall(
                client,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="email",
                channel="email",
            )
            self.assertEqual(len(self.deliveries), 1)
            self._pcall(
                client,
                "contact_verify_confirm",
                challenge_id=req["challenge_id"],
                code=self.deliveries[-1].code,
            )
        decisions = [
            {
                "purpose": p,
                "channel": ch,
                "granted": True,
                "notice_version": contact_preferences.NOTICE_VERSIONS[p],  # type: ignore[index]
                "expected_version": 0,
            }
            for p in purposes
            for ch in consent_channels
        ]
        if decisions:
            self._pcall(
                client,
                "contact_consent_set",
                password=PASSWORD,
                decisions=decisions,
            )

    def _launch_campaign(self, **options: Any) -> str:
        cid = str(command(self, "draft", rules={**edition(), **options})["id"])
        command(self, "simulate", id=cid, version=1)
        command(self, "approve", id=cid, version=2)
        return cid

    def _close_campaign(self, cid: str, *, version: int = 3) -> Row:
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            return command(self, "close", id=cid, version=version)

    def test_authoritative_transitions_pre_migration_portal_inbox_and_rbac(
        self,
    ) -> None:
        """Only available transitions create notices; inbox, projections, and RBAC hold."""
        self.prepare()
        client_a, cust_a = self._new_portal_member("11" * 8, "Alice")
        client_b, cust_b = self._new_portal_member("22" * 8, "Bob")

        # Manual-issue campaign: close creates earned award -> ZERO notices until owner issue.
        cid_manual = self._launch_campaign(
            manual=True,
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        # Alice buys inside active interval so Alice qualifies.
        self._buy(client_a, 100000)
        self._buy(client_b, 20000)
        # Simulating and reviewing never create notices.
        command(self, "review", id=cid_manual, version=3)
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_notice").fetchone()[0], 0
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_portal_notice").fetchone()[0],
                0,
            )

        self._close_campaign(cid_manual, version=3)
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_notice").fetchone()[0], 0
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_portal_notice").fetchone()[0],
                0,
            )
            award_id = str(
                conn.execute(
                    "SELECT id FROM campaign_award WHERE campaign=?", (cid_manual,)
                ).fetchone()[0]
            )

        # Simulate a pre-migration historical available award (no reward_notice row).
        with self.db.transaction(write=True) as conn:
            legacy_cid = uuid4().hex
            conn.execute(
                "INSERT INTO campaign VALUES(?,?,?,?,?,?,'closed',4,NULL,?,?)",
                (
                    legacy_cid,
                    self.org,
                    self.branch_id,
                    self.branch_id,
                    1,
                    Rules.model_validate(edition()).model_dump_json(),
                    int(time.time()) - 100,
                    int(time.time()) - 200,
                ),
            )
            member_b = str(
                conn.execute(
                    "SELECT member_id FROM loyalty_link WHERE customer_id=?", (cust_b,)
                ).fetchone()[0]
            )
            legacy_award = uuid4().hex
            legacy_proof = uuid4().hex
            conn.execute(
                "INSERT INTO campaign_award VALUES(?,?,?,?,?,?,?, ?,NULL)",
                (
                    legacy_award,
                    legacy_cid,
                    member_b,
                    0,
                    "tea",
                    int(time.time()) + 86400,
                    "available",
                    legacy_proof,
                ),
            )

        # Reviewing legacy campaign and viewing portal NEVER creates retroactive notices.
        legacy_review = command(self, "review", id=legacy_cid, version=4)
        self.assertIsNone(legacy_review["awards"][0]["notice"])
        self.assertEqual(self._pcall(client_b, "view")["unread_reward_notices"], 0)
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM reward_notice WHERE award_id=?",
                    (legacy_award,),
                ).fetchone()[0],
                0,
            )
        # Legacy award remains deliverable cleanly via proof.
        command(
            self,
            "deliver",
            id=legacy_cid,
            version=4,
            award=legacy_award,
            proof=legacy_proof,
        )

        # Now owner issues Alice's manual award -> atomically creates 1 portal notice + 1 logical notice.
        command(self, "issue", id=cid_manual, version=4, award=award_id)
        view_a = self._pcall(client_a, "view")
        self.assertEqual(view_a["unread_reward_notices"], 1)
        camp_a = next(c for c in view_a["campaigns"] if c["id"] == cid_manual)
        award_proof = camp_a["awards"][0]["proof"]
        self.assertTrue(award_proof)

        inbox_a = self._pcall(client_a, "reward_notices_list")
        self.assertEqual(inbox_a["unread_count"], 1)
        self.assertEqual(len(inbox_a["items"]), 1)
        pn = inbox_a["items"][0]
        self.assertEqual(pn["award_id"], award_id)
        self.assertEqual(pn["reward_name"], "Tea")
        self.assertEqual(pn["award_state"], "available")
        self.assertTrue(pn["has_proof"])
        self.assertNotIn(award_proof, json.dumps(inbox_a))

        # Bob cannot read Alice's portal notice and sees empty inbox.
        self.assertEqual(self._pcall(client_b, "reward_notices_list")["items"], [])
        self._pcall(client_b, "reward_notice_read", 404, notice_id=pn["id"])

        # Alice marks notice read -> unread drops to 0, award remains available and unconsumed!
        marked = self._pcall(client_a, "reward_notice_read", notice_id=pn["id"])
        self.assertIsNotNone(marked["read_ts"])
        view_after_read = self._pcall(client_a, "view")
        self.assertEqual(view_after_read["unread_reward_notices"], 0)
        camp_a_after = next(
            c for c in view_after_read["campaigns"] if c["id"] == cid_manual
        )
        self.assertEqual(camp_a_after["awards"][0]["state"], "available")

        # Actor-scoped review projections and strict RBAC on /rewards/notices/*.
        role_clients: dict[str, TestClient] = {}
        for role, br in (
            ("manager", self.branch_id),
            ("admin", None),
            ("cashier", self.branch_id),
            ("seller", self.branch_id),
        ):
            self.change(
                "users",
                username=f"rn_{role}",
                role=role,
                branch_id=br,
                password=PASSWORD,
            )
            role_clients[role] = self.login(f"rn_{role}", settings=self.config)

        mgr_review = command(
            self, "review", client=role_clients["manager"], id=cid_manual, version=4
        )
        mgr_award = mgr_review["awards"][0]
        self.assertEqual(
            set(mgr_award),
            {
                "id",
                "slot",
                "reward_id",
                "state",
                "expires",
                "receipt",
                "alias",
                "voucher",
            },
        )
        self.assertIsNone(mgr_award["voucher"])
        self.assertEqual(mgr_award["alias"], "Alice")
        self.assertNotIn("customer_id", mgr_award)
        self.assertNotIn("notice", mgr_award)
        self.assertNotIn("proof", mgr_award)

        owner_review = command(self, "review", id=cid_manual, version=4)
        own_award = owner_review["awards"][0]
        self.assertEqual(own_award["customer_id"], cust_a)
        self.assertTrue(own_award["has_portal_account"])
        self.assertEqual(own_award["notice"]["state"], "portal_only")
        self.assertIsNotNone(own_award["notice"]["portal_read_ts"])
        self.assertNotIn("proof", own_award)

        # Non-owners denied on all reward notice endpoints.
        for role_name, rclient in role_clients.items():
            with self.subTest(role=role_name):
                self._notice_read("policy", 403, client=rclient)
                self._notice_read("queue", 403, client=rclient)
                self._notice_read("metrics", 403, client=rclient)
                self._notice_write("prune_attempts", 403, client=rclient)

        # Cross-organization owner denied.
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            other_org = store.provision("Other Org", "owner", owner["password_hash"])
        foreign = self.login(org=other_org, settings=self.config)
        self._notice_read("queue", 404, client=foreign)

        # No-portal customer (enrolled via counter) also gets a clean portal_only notice without crashing.
        no_portal = self.staff.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="enroll",
                name="Walkin Winner",
                language="es-UY",
                consent=True,
                visits=False,
            ),
        ).json()
        with self.db.transaction(write=True) as conn:
            Loyalty(
                conn, self.org, self.branch_id, None, int(time.time()), uuid4().hex
            ).join(no_portal["id"], segmentation=True)
        cid_walkin = self._launch_campaign(
            manual=False,
            notice_mode="local_only",
            budget=10,
            prizes=[dict(reward="tea", kind="top", threshold=1, cost=10)],
        )
        preview = self.staff_action("preview", amount=90000, code=no_portal["code"])
        self.staff_action(
            "purchase",
            amount=90000,
            expected_points=preview["points"],
            code=no_portal["code"],
            version=preview["version"],
            program_version=1,
            payments={"cash": 90000},
        )
        self._close_campaign(cid_walkin, version=3)
        walkin_rev = command(self, "review", id=cid_walkin, version=4)["awards"][0]
        self.assertFalse(walkin_rev["has_portal_account"])
        self.assertEqual(walkin_rev["notice"]["state"], "portal_only")
        self.assertEqual(walkin_rev["notice"]["reason"], "local_only")

    def test_modes_rehearsal_strategies_fallback_quiet_hours_and_caps(self) -> None:
        """Exercise manual/auto modes, rehearsal gate, fallback, multi-channel, quiet hours, and caps."""
        self.prepare()
        client_a, cust_a = self._new_portal_member("33" * 8, "Carla")
        client_b, cust_b = self._new_portal_member("44" * 8, "Diego")
        self._setup_verified_contact(
            client_a,
            preferred_channel="sms",
            consent_channels=("sms", "email", "whatsapp"),
        )
        self._setup_verified_contact(
            client_b,
            phone="+59899778899",
            email="diego@example.test",
            preferred_channel="whatsapp",
            consent_channels=("whatsapp", "email"),
        )

        # Configure policy: rehearsal=True, channels enabled, paused=False, dispatcher_enabled=True, empty allowlist!
        pol = self._notice_write(
            "configure_policy",
            version=0,
            dispatcher_enabled=True,
            paused=False,
            rehearsal=True,
            rehearsal_customers=[],
            email_enabled=True,
            sms_enabled=True,
            whatsapp_enabled=True,
            quiet_start_hour=22,
            quiet_end_hour=8,
            per_customer_daily_cap=5,
            per_org_hourly_cap=50,
        )["policy"]
        self.assertEqual(pol["version"], 1)

        # Launch automatic preferred_with_fallback campaign -> Carla wins.
        cid_rehearsal = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 120000)
        self._close_campaign(cid_rehearsal, version=3)

        # Run batch during daytime (14:00 Montevideo): empty allowlist suppresses WITHOUT calling live transport!
        daytime = int(
            datetime(
                2027, 3, 15, 14, 0, tzinfo=ZoneInfo("America/Montevideo")
            ).timestamp()
        )
        live_sms = FakeTransport("fake_sms")
        service = Service(self.config)
        # Patch award expiry to be well after daytime.
        with self.db.transaction(write=True) as conn:
            conn.execute("UPDATE campaign_award SET expires=?", (daytime + 86400 * 7,))
            conn.execute(
                "UPDATE reward_notice SET expires_ts=?", (daytime + 86400 * 7,)
            )
            conn.execute(
                "UPDATE reward_notice_dispatch SET next_attempt_ts=?", (daytime - 10,)
            )

        processed = reward_notices.dispatch_batch(
            service,
            transports={"sms": live_sms},
            now_fn=lambda: daytime,
        )
        self.assertEqual(processed, 0)
        self.assertEqual(len(live_sms.sent), 0)
        q_items = self._notice_read("queue", campaign_id=cid_rehearsal)["items"]
        self.assertEqual(q_items[0]["state"], "suppressed")
        self.assertEqual(q_items[0]["reason"], "rehearsal_allowlist_empty")

        # Now add Carla to rehearsal_customers allowlist and test rehearsal local transport + neutral copy.
        pol = self._notice_write(
            "configure_policy",
            version=pol["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=True,
            rehearsal_customers=[cust_a],
            email_enabled=True,
            sms_enabled=True,
            whatsapp_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )["policy"]

        cid_manual = self._launch_campaign(
            manual=False,
            notice_mode="manual",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 150000)
        self._close_campaign(cid_manual, version=3)
        manual_notice = self._notice_read("queue", campaign_id=cid_manual)["items"][0]
        self.assertEqual(manual_notice["state"], "pending_review")

        # Manual dispatch_now with Idempotency-Key runs rehearsal transport once; second click replays receipt!
        rehearsal_spy = FakeTransport("rehearsal")
        idem = str(uuid4())
        with patch.object(reward_notices, "DEFAULT_REHEARSAL_TRANSPORT", rehearsal_spy):
            # Also verify localhost/private LAN URL is never embedded in neutral copy.
            r1 = self._notice_write(
                "dispatch_now",
                key=idem,
                notice_id=manual_notice["id"],
                version=manual_notice["version"],
            )
            r2 = self._notice_write(
                "dispatch_now",
                key=idem,
                notice_id=manual_notice["id"],
                version=manual_notice["version"],
            )
        self.assertEqual(r1, r2)
        self.assertEqual(r1["state"], "provider_accepted")
        self.assertEqual(len(rehearsal_spy.sent), 1)
        sent_msg = rehearsal_spy.sent[0]
        self.assertTrue(sent_msg.rehearsal)
        self.assertNotIn("localhost", sent_msg.body_text)
        self.assertIn("Novedad de", sent_msg.subject)

        # Verify localhost / RFC1918 URLs are rejected by _trusted_portal_url.
        self.assertIsNone(
            reward_notices._trusted_portal_url(
                self.config.model_copy(
                    update={"portal_origin": "https://localhost:8766"}
                )
            )
        )
        self.assertIsNone(
            reward_notices._trusted_portal_url(
                self.config.model_copy(
                    update={"portal_origin": "https://192.168.1.25:8766"}
                )
            )
        )

        # Switch to live synthetic test transport (rehearsal=False):
        # 1) Test preferred_with_fallback: SMS permanent_rejected (with STOP suppression) -> fallback Email!
        pol = self._notice_write(
            "configure_policy",
            version=pol["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            email_enabled=True,
            sms_enabled=True,
            whatsapp_enabled=True,
            quiet_start_hour=22,
            quiet_end_hour=8,
            quiet_expiry_policy="defer_to_manual",
            per_customer_daily_cap=10,
            per_org_hourly_cap=50,
        )["policy"]

        cid_fb = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 200000)
        self._close_campaign(cid_fb, version=3)
        fb_notice = self._notice_read("queue", campaign_id=cid_fb)["items"][0]
        self.assertEqual(fb_notice["state"], "queued")

        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE campaign_award SET expires=? WHERE id=?",
                (daytime + 86400 * 7, fb_notice["award_id"]),
            )
            conn.execute(
                "UPDATE reward_notice SET expires_ts=? WHERE id=?",
                (daytime + 86400 * 7, fb_notice["id"]),
            )
            conn.execute(
                "UPDATE reward_notice_dispatch SET next_attempt_ts=? WHERE notice_id=?",
                (daytime - 10, fb_notice["id"]),
            )

        sms_reject = FakeTransport(
            "fake_sms",
            [
                TransportResult(
                    outcome="permanent_rejected",
                    provider_name="fake_sms",
                    reason="sms_stop",
                    http_status=400,
                    record_provider_suppression=("provider_opt_out", "sms_stop"),
                )
            ],
        )
        email_ok = FakeTransport("fake_email")
        wa_ok = FakeTransport("fake_wa")
        transports: dict[ExternalChannel, NoticeTransport] = {
            "sms": sms_reject,
            "email": email_ok,
            "whatsapp": wa_ok,
        }

        # Tick 1: SMS permanently rejected -> records provider suppression AND queues authorized fallback (WhatsApp before Email).
        self.assertEqual(
            reward_notices.dispatch_batch(
                service, transports=transports, now_fn=lambda: daytime
            ),
            1,
        )
        detail = self._notice_read("detail", notice_id=fb_notice["id"])
        self.assertEqual(len(detail["dispatches"]), 2)
        self.assertEqual(detail["dispatches"][0]["channel"], "sms")
        self.assertEqual(detail["dispatches"][0]["state"], "permanent_rejected")
        self.assertEqual(detail["dispatches"][1]["channel"], "whatsapp")
        self.assertEqual(detail["dispatches"][1]["state"], "queued")
        # Still ONE logical reward_notice row (fallback did not create a second logical notice).
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM reward_notice WHERE award_id=?",
                    (fb_notice["award_id"],),
                ).fetchone()[0],
                1,
            )
            # SMS provider suppression persisted automatically!
            dec = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_a,
                "award_available",
                "sms",
            )
            self.assertFalse(dec.eligible)
            self.assertEqual(dec.reason, "provider_suppressed")

        # Tick 2: Fallback WhatsApp succeeds -> parent notice state becomes provider_accepted!
        self.assertEqual(
            reward_notices.dispatch_batch(
                service, transports=transports, now_fn=lambda: daytime + 1
            ),
            1,
        )
        detail2 = self._notice_read("detail", notice_id=fb_notice["id"])
        self.assertEqual(detail2["state"], "provider_accepted")
        self.assertEqual(len(wa_ok.sent), 1)

        # 2) Test all_authorized_channels strategy + quiet hours + daily cap.
        cid_multi = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="all_authorized_channels",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_b, 300000)
        self._close_campaign(cid_multi, version=3)
        multi_notice = self._notice_read("queue", campaign_id=cid_multi)["items"][0]
        multi_detail = self._notice_read("detail", notice_id=multi_notice["id"])
        self.assertEqual(
            {d["channel"] for d in multi_detail["dispatches"]},
            {"whatsapp", "email"},
        )

        # Quiet hours check at 23:30 Montevideo when award expires DURING quiet hours (03:00):
        # quiet_expiry_policy='defer_to_manual' moves dispatches to pending_review!
        late_night = int(
            datetime(
                2027, 3, 15, 23, 30, tzinfo=ZoneInfo("America/Montevideo")
            ).timestamp()
        )
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE campaign_award SET expires=? WHERE id=?",
                (late_night + 3 * 3600, multi_notice["award_id"]),
            )
            conn.execute(
                "UPDATE reward_notice SET expires_ts=? WHERE id=?",
                (late_night + 3 * 3600, multi_notice["id"]),
            )
            conn.execute(
                "UPDATE reward_notice_dispatch SET next_attempt_ts=? WHERE notice_id=?",
                (late_night - 10, multi_notice["id"]),
            )
        self.assertEqual(
            reward_notices.dispatch_batch(
                service, transports=transports, now_fn=lambda: late_night
            ),
            0,
        )
        after_quiet = self._notice_read("detail", notice_id=multi_notice["id"])
        self.assertEqual(after_quiet["state"], "pending_review")
        self.assertEqual(after_quiet["reason"], "expires_during_quiet_hours")

        # Extend expiry and approve -> test daily cap = 1 on Diego (only 1 of 2 channels sent in 24h, second deferred).
        pol = self._notice_write(
            "configure_policy",
            version=pol["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            email_enabled=True,
            sms_enabled=True,
            whatsapp_enabled=True,
            quiet_start_hour=22,
            quiet_end_hour=8,
            per_customer_daily_cap=1,
            per_org_hourly_cap=50,
        )["policy"]
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE campaign_award SET expires=? WHERE id=?",
                (daytime + 86400 * 10, multi_notice["award_id"]),
            )
            conn.execute(
                "UPDATE reward_notice SET expires_ts=? WHERE id=?",
                (daytime + 86400 * 10, multi_notice["id"]),
            )
        self._notice_write(
            "approve",
            notice_id=multi_notice["id"],
            version=after_quiet["version"],
        )
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice_dispatch SET next_attempt_ts=? WHERE notice_id=?",
                (daytime - 10, multi_notice["id"]),
            )
        wa_multi = FakeTransport("fake_wa")
        email_multi = FakeTransport("fake_email")
        self.assertEqual(
            reward_notices.dispatch_batch(
                service,
                transports={"whatsapp": wa_multi, "email": email_multi},
                now_fn=lambda: daytime,
            ),
            1,
        )
        capped = self._notice_read("detail", notice_id=multi_notice["id"])
        states_by_ch = {d["channel"]: d["state"] for d in capped["dispatches"]}
        self.assertEqual(states_by_ch["whatsapp"], "provider_accepted")
        self.assertEqual(states_by_ch["email"], "queued")
        reasons_by_ch = {d["channel"]: d["last_reason"] for d in capped["dispatches"]}
        self.assertEqual(reasons_by_ch["email"], "customer_daily_cap")

    def test_cancellations_missing_key_manual_contact_resend_and_reminders(
        self,
    ) -> None:
        """Redeem, correct, contact change, opt-out, and missing key behave safely."""
        self.prepare()
        client_a, cust_a = self._new_portal_member("55" * 8, "Elena")
        self._setup_verified_contact(
            client_a,
            preferred_channel="sms",
            consent_channels=("sms", "email"),
            purposes=("award_available",),
        )
        pol = self._notice_write(
            "configure_policy",
            version=0,
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            email_enabled=True,
            sms_enabled=True,
            whatsapp_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )["policy"]

        # 1) Phone change cancels pending SMS dispatch while preserving Email dispatch.
        cid1 = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="all_authorized_channels",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 100000)
        self._close_campaign(cid1, version=3)
        n1 = self._notice_read("queue", campaign_id=cid1)["items"][0]

        prof = self._pcall(client_a, "private_view")
        self._pcall(
            client_a,
            "private_update",
            password=PASSWORD,
            version=prof["version"],
            greeting_name="Elena",
            phone="+59899001122",
            whatsapp_available=False,
            email=SENTINEL_EMAIL,
            timezone="America/Montevideo",
            preferred_channel="email",
        )
        d1 = self._notice_read("detail", notice_id=n1["id"])
        by_ch = {d["channel"]: (d["state"], d["last_reason"]) for d in d1["dispatches"]}
        self.assertEqual(by_ch["sms"], ("cancelled", "destination_changed"))
        self.assertEqual(by_ch["email"][0], "queued")

        # 2) Missing encryption key: dispatcher defers safely, checkout & redemption keep working!
        keyless_cfg = self.config.model_copy(update={"private_keyring": None})
        keyless_svc = Service(keyless_cfg)
        fake_email = FakeTransport("fake_email")
        daytime = int(time.time()) + 5
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice_dispatch SET next_attempt_ts=? WHERE notice_id=?",
                (daytime - 10, n1["id"]),
            )
        self.assertEqual(
            reward_notices.dispatch_batch(
                keyless_svc, transports={"email": fake_email}, now_fn=lambda: daytime
            ),
            0,
        )
        self.assertEqual(len(fake_email.sent), 0)
        # Checkout still succeeds without key or network, and delivery cancels pending email!
        self._buy(client_a, 10000)
        award_proof = self._pcall(client_a, "view")["campaigns"][0]["awards"][0][
            "proof"
        ]
        command(
            self,
            "deliver",
            id=cid1,
            version=4,
            award=n1["award_id"],
            proof=award_proof,
        )
        d1_after = self._notice_read("detail", notice_id=n1["id"])
        self.assertEqual(d1_after["state"], "cancelled")
        self.assertEqual(d1_after["reason"], "award_redeemed")
        # Portal inbox retains redeemed history with receipt!
        inbox = self._pcall(client_a, "reward_notices_list")["items"][0]
        self.assertEqual(inbox["award_state"], "redeemed")
        self.assertTrue(inbox["receipt"])

        # 3) Manual contact + opt-in reminder + correction cancellation + opt-out cancellation.
        cid2 = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 110000)
        self._close_campaign(cid2, version=3)
        n2 = self._notice_read("queue", campaign_id=cid2)["items"][0]

        # Phone call without external data-exit acknowledgment is rejected (422).
        self._notice_write(
            "log_manual_contact",
            422,
            award_id=n2["award_id"],
            channel="phone_call",
            outcome="reached",
            next_step="await_pickup",
            external_data_exit_acknowledged=False,
        )
        mc = self._notice_write(
            "log_manual_contact",
            award_id=n2["award_id"],
            channel="phone_call",
            outcome="reached",
            next_step="await_pickup",
            external_data_exit_acknowledged=True,
        )
        self.assertEqual(mc["channel"], "phone_call")
        # Manual contact never mutates notice or award state.
        self.assertEqual(
            self._notice_read("detail", notice_id=n2["id"])["state"], "queued"
        )

        # Reminder refused until titular explicitly opts into award_reminder.
        self._notice_write(
            "schedule_reminder", 409, award_id=n2["award_id"], confirmed=True
        )
        self._pcall(
            client_a,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                {
                    "purpose": "award_reminder",
                    "channel": "email",
                    "granted": True,
                    "notice_version": contact_preferences.NOTICE_VERSIONS[
                        "award_reminder"
                    ],
                    "expected_version": 0,
                }
            ],
        )
        rem = self._notice_write(
            "schedule_reminder", award_id=n2["award_id"], confirmed=True
        )
        self.assertEqual(rem["purpose"], "award_reminder")
        self.assertEqual(rem["state"], "queued")
        self._notice_write(
            "schedule_reminder", 409, award_id=n2["award_id"], confirmed=True
        )

        # Portal opt-out immediately cancels queued external notices without annulling the award!
        self._pcall(
            client_a,
            "contact_opt_out",
            password=PASSWORD,
            channel="email",
            confirmed=True,
        )
        self.assertEqual(
            self._notice_read("detail", notice_id=n2["id"])["state"], "cancelled"
        )
        self.assertEqual(
            self._notice_read("detail", notice_id=rem["id"])["state"], "cancelled"
        )
        # Award itself is STILL available!
        self.assertEqual(
            self._pcall(client_a, "view")["campaigns"][0]["awards"][0]["state"],
            "available",
        )

        # Correction cancels active portal notice too.
        command(
            self,
            "correct",
            id=cid2,
            version=4,
            award=n2["award_id"],
            reason="return",
        )
        with self.db.transaction() as conn:
            pn_status = conn.execute(
                "SELECT status FROM reward_portal_notice WHERE award_id=?",
                (n2["award_id"],),
            ).fetchone()[0]
        self.assertEqual(pn_status, "cancelled")

        # 4) Resend guardrails: cooldown + max resends + idempotent double-click.
        client_c, _ = self._new_portal_member("66" * 8, "Franco")
        self._setup_verified_contact(
            client_c,
            phone=None,
            email="franco@example.test",
            whatsapp_available=False,
            preferred_channel="email",
            consent_channels=("email",),
        )
        cid3 = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_c, 120000)
        self._close_campaign(cid3, version=3)
        n3 = self._notice_read("queue", campaign_id=cid3)["items"][0]
        # Dispatch occurrence 1 so state is provider_accepted.
        svc = Service(self.config)
        t0 = int(time.time()) + 5
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice_dispatch SET next_attempt_ts=? WHERE notice_id=?",
                (t0 - 10, n3["id"]),
            )
            # Backdate created_ts to pass cooldown later.
            conn.execute(
                "UPDATE reward_notice SET created_ts=? WHERE id=?",
                (t0 - 10, n3["id"]),
            )
        reward_notices.dispatch_batch(
            svc, transports={"email": FakeTransport("smtp")}, now_fn=lambda: t0
        )
        # Immediate resend hits cooldown (429).
        self._notice_write(
            "resend",
            429,
            award_id=n3["award_id"],
            reason="customer_requested",
            confirmed=True,
        )
        # Age created_ts past 300s -> resend creates occurrence 2; identical Idempotency-Key replays!
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice SET created_ts=? WHERE id=?",
                (int(time.time()) - 400, n3["id"]),
            )
        resend_key = str(uuid4())
        rs1 = self._notice_write(
            "resend",
            key=resend_key,
            award_id=n3["award_id"],
            reason="customer_requested",
            confirmed=True,
        )
        rs2 = self._notice_write(
            "resend",
            key=resend_key,
            award_id=n3["award_id"],
            reason="customer_requested",
            confirmed=True,
        )
        self.assertEqual(rs1, rs2)
        self.assertEqual(rs1["occurrence"], 2)

        # Complete occurrence 2, create occurrence 3, then occurrence 4 must be rejected (MAX_RESENDS=2).
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice SET state='provider_accepted', created_ts=? WHERE id=?",
                (int(time.time()) - 400, rs1["id"]),
            )
        rs3 = self._notice_write(
            "resend",
            award_id=n3["award_id"],
            reason="previous_failed",
            confirmed=True,
        )
        self.assertEqual(rs3["occurrence"], 3)
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice SET state='provider_accepted', created_ts=? WHERE id=?",
                (int(time.time()) - 400, rs3["id"]),
            )
        self._notice_write(
            "resend",
            429,
            award_id=n3["award_id"],
            reason="previous_failed",
            confirmed=True,
        )
        self.assertEqual(pol["version"], 1)

    def test_crash_lease_callbacks_restore_freeze_worker_metrics_and_zero_pii(
        self,
    ) -> None:
        """Verify lease crash recovery, callback guards, restore freeze, worker thread, and zero PII."""
        self.prepare()
        client_a, cust_a = self._new_portal_member("77" * 8, "Gaby")
        self._setup_verified_contact(
            client_a,
            phone=SENTINEL_PHONE,
            email=SENTINEL_EMAIL,
            whatsapp_available=False,
            preferred_channel="email",
            consent_channels=("email",),
        )
        pol = self._notice_write(
            "configure_policy",
            version=0,
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            email_enabled=True,
        )["policy"]

        cid = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 100000)
        self._close_campaign(cid, version=3)
        n_item = self._notice_read("queue", campaign_id=cid)["items"][0]
        detail = self._notice_read("detail", notice_id=n_item["id"])
        disp_id = detail["dispatches"][0]["id"]

        # 1) Simulate crashed worker lease -> next tick recovers to unknown_outcome (no blind retry!).
        now_t = int(time.time()) + 500
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET state='sending', lease_owner='dead-worker', lease_expires_ts=?,
                       provider_name='smtp', provider_ref='msg-ambiguous-1', attempt_count=1
                   WHERE id=?""",
                (now_t - 10, disp_id),
            )
            conn.execute(
                "UPDATE reward_notice SET state='sending' WHERE id=?", (n_item["id"],)
            )
        svc = Service(self.config)
        email_spy = FakeTransport(
            "smtp",
            reconcile_outcome=TransportResult(
                outcome="delivery_confirmed",
                provider_name="smtp",
                reason="delivered",
                provider_ref="msg-ambiguous-1",
            ),
        )
        reward_notices.dispatch_batch(
            svc, transports={"email": email_spy}, now_fn=lambda: now_t
        )
        self.assertEqual(len(email_spy.sent), 0)
        recovered = self._notice_read("detail", notice_id=n_item["id"])
        self.assertEqual(recovered["state"], "unknown_outcome")

        # 2) Outbound reconciliation resolves unknown_outcome -> delivery_confirmed!
        reconciled = reward_notices.reconcile_unknown_dispatches(
            svc, transports={"email": email_spy}, now_fn=lambda: now_t + 5
        )
        self.assertEqual(reconciled, 1)
        self.assertEqual(
            self._notice_read("detail", notice_id=n_item["id"])["state"],
            "delivery_confirmed",
        )

        # 3) Verified callback replay / out-of-order / wrong-installation guards.
        with self.db.transaction(write=True) as conn:
            inst_id = reward_notices.read_installation_id(conn)
            assert inst_id is not None
            # Duplicate delivery_confirmed -> duplicate_avoided.
            dup = reward_notices.apply_provider_status_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                provider_name="smtp",
                provider_ref="msg-ambiguous-1",
                outcome="delivery_confirmed",
                callback_ts=now_t + 10,
                now_ts=now_t + 10,
            )
            self.assertFalse(dup["applied"])
            self.assertEqual(dup["reason"], "duplicate_callback")
            # Out-of-order downgrade to provider_accepted -> ignored.
            ooo = reward_notices.apply_provider_status_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                provider_name="smtp",
                provider_ref="msg-ambiguous-1",
                outcome="provider_accepted",
                callback_ts=now_t + 10,
                now_ts=now_t + 10,
            )
            self.assertFalse(ooo["applied"])
            self.assertEqual(ooo["reason"], "out_of_order")
            # Wrong installation_id -> 403.
            with self.assertRaises(Refusal) as ctx:
                reward_notices.apply_provider_status_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id="0" * 32,
                    provider_name="smtp",
                    provider_ref="msg-ambiguous-1",
                    outcome="delivery_confirmed",
                    now_ts=now_t + 10,
                )
            self.assertEqual(ctx.exception.status, 403)
            # Stale callback outside replay window -> 409.
            with self.assertRaises(Refusal) as ctx2:
                reward_notices.apply_provider_status_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id=inst_id,
                    provider_name="smtp",
                    provider_ref="msg-ambiguous-1",
                    outcome="delivery_confirmed",
                    callback_ts=now_t - 100000,
                    now_ts=now_t + 10,
                )
            self.assertEqual(ctx2.exception.status, 409)

        # 4) Metrics report duplicate avoided and healthy counters; zero PII in all notice/audit tables!
        metrics = self._notice_read("metrics")
        self.assertGreaterEqual(metrics["duplicates_avoided"], 1)
        self.assertFalse(metrics["worker_installed"])
        self.assertFalse(metrics["worker_running"])
        self.assertFalse(metrics["automatic_dispatch_available"])

        with self.db.transaction() as conn:
            for tbl in (
                "reward_portal_notice",
                "reward_notice",
                "reward_notice_dispatch",
                "reward_notice_attempt",
                "reward_notice_event",
                "reward_manual_contact",
                "reward_dispatch_policy",
                "audit",
                "commands",
            ):
                dump = json.dumps(
                    [dict(r) for r in conn.execute(f"SELECT * FROM {tbl}").fetchall()]
                )
                self.assertNotIn(SENTINEL_PHONE, dump, f"Phone leaked in {tbl}")
                self.assertNotIn(SENTINEL_EMAIL, dump, f"Email leaked in {tbl}")
                self.assertNotIn(
                    "winner.sentinel", dump.lower(), f"Email leaked in {tbl}"
                )

        # 5) Backup & db.py restore freeze: in-flight -> unknown_outcome, queued -> pending_review, zero auto-send!
        cid_r = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 150000)
        self._close_campaign(cid_r, version=3)
        n_r = self._notice_read("queue", campaign_id=cid_r)["items"][0]
        self.assertEqual(n_r["state"], "queued")

        restored_path = self.settings.database.with_name("notices_restored.db")
        self.db.restore(restored_path)
        restored_cfg = self.config.model_copy(update={"database": restored_path})
        restored_svc = Service(restored_cfg)
        with Database(restored_path).transaction() as conn:
            r_pol = reward_notices.load_policy(conn, self.org)
            self.assertTrue(r_pol["restore_frozen"])
            self.assertTrue(r_pol["paused"])
            self.assertFalse(r_pol["dispatcher_enabled"])
            r_n = conn.execute(
                "SELECT state, reason FROM reward_notice WHERE id=?", (n_r["id"],)
            ).fetchone()
            self.assertEqual(r_n["state"], "pending_review")
            self.assertEqual(r_n["reason"], "restore_frozen")

        # Dispatcher sends ZERO messages on restored DB!
        restore_spy = FakeTransport("smtp")
        self.assertEqual(
            reward_notices.dispatch_batch(
                restored_svc, transports={"email": restore_spy}
            ),
            0,
        )
        self.assertEqual(len(restore_spy.sent), 0)

        # Clear sales_freeze and verify owner must explicitly reconcile_restore before unpausing.
        with Database(restored_path).transaction(write=True) as conn:
            conn.execute(
                "DELETE FROM sales_freeze WHERE organization_id=?", (self.org,)
            )
        restored_owner = self.login(settings=restored_cfg)
        self._notice_write(
            "configure_policy",
            409,
            client=restored_owner,
            version=r_pol["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=True,
            email_enabled=True,
        )
        rec = self._notice_write(
            "reconcile_restore",
            client=restored_owner,
            version=r_pol["version"],
            confirmed=True,
        )
        self.assertTrue(rec["reconciled"])
        self.assertFalse(rec["policy"]["restore_frozen"])
        self.assertTrue(rec["policy"]["paused"])

        # 6) Optional supervised RewardDispatcher thread starts when reward_dispatcher=True and stops cleanly.
        worker_cfg = self.config.model_copy(update={"reward_dispatcher": True})
        with TestClient(
            api.create_app(worker_cfg),
            base_url=ORIGIN,
            headers={"Origin": ORIGIN},
        ) as w_client:
            login_resp = w_client.post(
                ROOT + "login",
                json=dict(
                    organization_id=self.org, username="owner", password=PASSWORD
                ),
            )
            self.assertEqual(login_resp.status_code, 200)
            w_client.headers["X-CSRF-Token"] = login_resp.json()["csrf"]
            pol_status = self._notice_read("policy", client=w_client)
            self.assertTrue(pol_status["worker_installed"])
            self.assertTrue(pol_status["worker_running"])

        # 7) Attempt retention pruning cleans old sanitized attempt rows.
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """INSERT INTO reward_notice_attempt VALUES(
                    ?, ?, ?, ?, ?, 'email', 9, 1, 1, 'old-key', 'rehearsal', 1,
                    'provider_accepted', 'old', 'ref-old', 200, 12, 100, 100
                )""",
                (
                    secrets.token_hex(16),
                    disp_id,
                    n_item["id"],
                    self.org,
                    self.branch_id,
                ),
            )
        pruned = self._notice_write("prune_attempts")
        self.assertGreaterEqual(pruned["pruned"], 1)
        self.assertEqual(pol["version"], 1)

    def test_zero_decryption_in_review_checkout_isolation_concurrency_and_backoff(
        self,
    ) -> None:
        """Verify review never decrypts, checkout never touches notices, and backoff/concurrency hold."""
        self.prepare()
        client_a, cust_a = self._new_portal_member("88" * 8, "Hugo")
        self._setup_verified_contact(
            client_a,
            phone="+59899112233",
            email="hugo@example.test",
            whatsapp_available=True,
            preferred_channel="sms",
            consent_channels=("sms", "email"),
        )
        self._notice_write(
            "configure_policy",
            version=0,
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            email_enabled=True,
            sms_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )
        cid = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )

        # 1) Checkout (sales.Counter._sale) must never call reward_notices or decrypt profiles.
        with (
            patch(
                "commercial.reward_notices.on_award_available_in_tx",
                side_effect=AssertionError("checkout must not trigger notices"),
            ),
            patch(
                "commercial.private_crypto.resolve_cipher",
                side_effect=AssertionError("checkout must not decrypt private data"),
            ),
        ):
            self._buy(client_a, 100000)

        self._close_campaign(cid, version=3)

        # 2) campaigns.review must NEVER decrypt private profiles per row!
        with patch(
            "commercial.private_crypto.resolve_cipher",
            side_effect=AssertionError("review must not decrypt private profiles"),
        ):
            rev = command(self, "review", id=cid, version=4)
        self.assertEqual(len(rev["awards"]), 1)
        self.assertEqual(rev["awards"][0]["customer_id"], cust_a)
        self.assertEqual(rev["awards"][0]["notice"]["state"], "queued")
        notice_id = rev["awards"][0]["notice"]["id"]

        # 3) Transient failure applies exponential backoff and does NOT fallback to email.
        svc = Service(self.config)
        t0 = int(time.time()) + 10
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice_dispatch SET next_attempt_ts=?, max_attempts=2 WHERE notice_id=?",
                (t0 - 10, notice_id),
            )
            conn.execute(
                "UPDATE campaign_award SET expires=? WHERE id=?",
                (t0 + 86400 * 7, rev["awards"][0]["id"]),
            )
            conn.execute(
                "UPDATE reward_notice SET expires_ts=? WHERE id=?",
                (t0 + 86400 * 7, notice_id),
            )
        sms_flaky = FakeTransport(
            "fake_sms",
            [
                TransportResult(
                    outcome="transient_failed",
                    provider_name="fake_sms",
                    reason="rate_limit_429",
                    http_status=429,
                    retry_after_seconds=120,
                ),
                TimeoutError("lost response after send"),
            ],
        )
        email_spy = FakeTransport("fake_email")
        self.assertEqual(
            reward_notices.dispatch_batch(
                svc,
                transports={"sms": sms_flaky, "email": email_spy},
                now_fn=lambda: t0,
            ),
            1,
        )
        d_after_1 = self._notice_read("detail", notice_id=notice_id)
        self.assertEqual(d_after_1["state"], "transient_failed")
        self.assertEqual(len(d_after_1["dispatches"]), 1)
        self.assertEqual(len(email_spy.sent), 0)
        retry_ts = d_after_1["dispatches"][0]["next_attempt_ts"]
        self.assertGreaterEqual(retry_ts, t0 + 90)

        # 4) Second attempt raises TimeoutError -> unknown_outcome, ZERO blind retry, ZERO blind fallback!
        self.assertEqual(
            reward_notices.dispatch_batch(
                svc,
                transports={"sms": sms_flaky, "email": email_spy},
                now_fn=lambda: retry_ts + 5,
            ),
            1,
        )
        d_after_2 = self._notice_read("detail", notice_id=notice_id)
        self.assertEqual(d_after_2["state"], "unknown_outcome")
        self.assertEqual(len(d_after_2["dispatches"]), 1)
        self.assertEqual(len(email_spy.sent), 0)
        disp_id = d_after_2["dispatches"][0]["id"]

        # Owner resolves unknown_outcome explicitly without blind resend.
        resolved = self._notice_write(
            "resolve_unknown",
            dispatch_id=disp_id,
            resolution="cancel_no_resend",
            confirmed=True,
        )
        self.assertEqual(resolved["dispatch_state"], "cancelled")
        self.assertEqual(resolved["notice_state"], "cancelled")

        # 5) Two concurrent worker threads racing on one queued notice send strictly ONCE!
        cid2 = self._launch_campaign(
            manual=False,
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 130000)
        self._close_campaign(cid2, version=3)
        n2 = self._notice_read("queue", campaign_id=cid2)["items"][0]
        race_ts = int(time.time()) + 50
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice_dispatch SET next_attempt_ts=? WHERE notice_id=?",
                (race_ts - 10, n2["id"]),
            )
        shared_sms = FakeTransport("fake_sms")

        def worker_run(idx: int) -> int:
            return reward_notices.dispatch_batch(
                svc,
                transports={"sms": shared_sms},
                now_fn=lambda: race_ts,
                worker_id=f"race-worker-{idx}",
            )

        with ThreadPoolExecutor(2) as pool:
            counts = list(pool.map(worker_run, range(2)))
        self.assertEqual(sum(counts), 1)
        self.assertEqual(len(shared_sms.sent), 1)
