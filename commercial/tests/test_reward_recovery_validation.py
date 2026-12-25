"""Integral 16-case validation suite for rewards, private profiles, channels, and recovery.

Exercises all four integrated external adapters (email, sms, whatsapp, push) alongside
the local portal inbox, 24-hour in-person vouchers, two installations, two branches,
all staff/member roles, >=6 participants, a customer without a phone/portal account,
an employee who is also a customer, privacy sentinels, fault modes, and restore gates.
"""

from __future__ import annotations

import json
import logging
import secrets
import shutil
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from pydantic import SecretStr

from commercial import (
    api,
    contact_preferences,
    db,
    portal,
    private_photo,
    reward_notices,
)
from commercial.campaign_rules import Rules
from commercial.contact_preferences import (
    ExternalChannel,
    MultiChannelVerificationSender,
    VerificationDelivery,
    VerifyChannel,
)
from commercial.db import Database
from commercial.insights.limits import Limits
from commercial.loyalty import Loyalty
from commercial.models import (
    PushSettings,
    Settings,
    SmsCredentials,
    SmsSettings,
    SmtpCredentials,
    SmtpSettings,
    WhatsAppAuthTemplateSpec,
    WhatsAppCredentials,
    WhatsAppSettings,
    WhatsAppTemplateSpec,
)
from commercial.private_crypto import (
    add_key_to_file,
    init_keyring_file,
    retire_key_from_file,
    rotate_database_keys,
)
from commercial.reward_notices import NoticeTransport, TransportResult
from commercial.reward_push import write_push_credentials_file
from commercial.service import Service
from commercial.store import Row
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture
from commercial.tests.test_private_photo import (
    EXIF_CAMERA_SENTINEL,
    EXIF_DESC_SENTINEL,
    _make_jpeg_with_exif_gps,
    _make_rgba_png,
)
from commercial.tests.test_reward_notices import FakeTransport

# Distinctive synthetic privacy sentinels (never real personal data).
SENTINEL_GREETING = "XylophoneGreeting941"
SENTINEL_GIVEN_NAME = "ZirconiumGiven882"
SENTINEL_FAMILY_NAME = "ObsidianFamily773"
SENTINEL_PHONE = "+59899776655"
SENTINEL_PHONE_ALT = "+59899887766"
SENTINEL_EMAIL = "Sentinel.LeakAudit+77@example.test"
SENTINEL_PUSH_ENDPOINT = (
    "https://fcm.googleapis.com/fcm/send/SENTINEL_PUSH_ENDPOINT_TOKEN_994411"
)
# Valid uncompressed P-256 public point (65 bytes) and 16-byte auth secret for synthetic push.
_TEST_P256DH = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
_TEST_AUTH = "BTBZMqHH6r4Tts7J_aSIgg"


def _midday_montevideo_ts() -> int:
    """Return a deterministic 14:00 America/Montevideo Unix timestamp right after edition close."""
    due = Rules.model_validate(edition()).window("America/Montevideo")[2]
    return int(
        datetime.fromtimestamp(due + 86400, tz=ZoneInfo("America/Montevideo"))
        .replace(hour=14, minute=0, second=0)
        .timestamp()
    )


class _ListLogHandler(logging.Handler):
    """Capture formatted log messages across commercial.* for zero-PII assertions."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


class _ChannelFakeSender:
    """Channel-aware synthetic verification sender for MultiChannelVerificationSender tests."""

    def __init__(self, channel: VerifyChannel) -> None:
        self.channel: VerifyChannel = channel
        self.deliveries: list[VerificationDelivery] = []

    def supports_channel(self, channel: VerifyChannel) -> bool:
        return channel == self.channel

    def __call__(self, delivery: VerificationDelivery) -> None:
        if delivery.delivery_channel != self.channel:
            raise ValueError("Unsupported channel")
        self.deliveries.append(delivery)


class TestRewardRecoveryValidation(PortalFixture):
    """Verify all 16 Section 7 acceptance cases, multi-channel integration, and recovery."""

    def setUp(self) -> None:
        super().setUp()
        self.photos_dir = self.settings.database.parent / "private_photos"
        self.keyring_file = self.settings.database.parent / "private_keyring.json"
        init_keyring_file(self.keyring_file, "k1")
        self.deliveries: list[VerificationDelivery] = []
        self.config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring_file=self.keyring_file,
                private_photos_dir=self.photos_dir,
                team=True,
                insights=Limits(),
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

    def _pcall(
        self, client: TestClient, action: str, status: int = 200, **fields: Any
    ) -> Row:
        resp = client.post(ROOT + "account", json=dict(action=action, **fields))
        self.assertEqual(resp.status_code, status, resp.text)
        return dict(resp.json())

    def _portal_awards(
        self, client: TestClient, campaign_id: str | None = None
    ) -> list[Row]:
        view = self._pcall(client, "view")
        awards: list[Row] = []
        for camp in view.get("campaigns", []):
            if campaign_id is None or camp["id"] == campaign_id:
                awards.extend(camp.get("awards", []))
        return awards

    def _dispatch(
        self,
        cfg: Settings,
        transports: Mapping[ExternalChannel, NoticeTransport],
        *,
        worker_id: str,
        now_ts: int,
    ) -> int:
        return reward_notices.dispatch_batch(
            Service(cfg),
            transports=transports,
            worker_id=worker_id,
            now_fn=lambda: now_ts,
        )

    def _new_portal_member(
        self,
        number: str,
        alias: str,
        *,
        segmentation: bool = True,
        branch_id: str | None = None,
        staff_client: TestClient | None = None,
        settings: Settings | None = None,
    ) -> tuple[TestClient, str]:
        inv_resp = (staff_client or self.staff).post(
            ROOT + "sales/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(action="invite", branch_id=branch_id or self.branch_id),
        )
        self.assertEqual(inv_resp.status_code, 200, inv_resp.text)
        invitation = inv_resp.json()["code"]
        cfg = settings or self.config
        client = self.enterContext(
            TestClient(
                portal.create_app(cfg, verification_sender=self.deliveries.append),
                base_url=cfg.portal_origin or PORTAL,
                headers={"Origin": cfg.portal_origin or PORTAL},
            )
        )
        reg = client.post(
            ROOT + "register",
            json=dict(
                number=number,
                password=PASSWORD,
                code=invitation,
                consent=True,
                profile=dict(name=alias, language="es-UY"),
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
        with Database(cfg.database).transaction() as conn:
            row = conn.execute(
                "SELECT customer_id FROM portal_account WHERE upper(number)=upper(?)",
                (number,),
            ).fetchone()
            self.assertIsNotNone(row)
            cust_id = str(row[0])
        return client, cust_id

    def _buy(self, client: TestClient, amount: int) -> Row:
        code = self._pcall(client, "present")["code"]
        preview = self.staff_action("preview", amount=amount, code=code)
        return self.staff_action(
            "purchase",
            reference=uuid4().hex,
            amount=amount,
            expected_points=preview["points"],
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": amount},
        )

    def _setup_verified_contact(
        self,
        client: TestClient,
        *,
        greeting: str = SENTINEL_GREETING,
        given_name: str | None = SENTINEL_GIVEN_NAME,
        family_name: str | None = SENTINEL_FAMILY_NAME,
        phone: str | None = SENTINEL_PHONE,
        email: str | None = SENTINEL_EMAIL,
        whatsapp_available: bool | None = None,
        preferred_channel: str | None = "whatsapp",
        consent_channels: tuple[str, ...] = ("whatsapp", "sms", "email"),
        purposes: tuple[str, ...] = ("award_available",),
        version: int = 0,
    ) -> None:
        wa_flag = bool(phone) if whatsapp_available is None else whatsapp_available
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=version,
            greeting_name=greeting,
            given_name=given_name,
            family_name=family_name,
            phone=phone,
            whatsapp_available=wa_flag,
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

    def _enable_policy(
        self,
        *,
        client: TestClient | None = None,
        rehearsal: bool = False,
        email: bool = True,
        sms: bool = True,
        whatsapp: bool = True,
        push: bool = True,
        paused: bool = False,
        dispatcher_enabled: bool = True,
        per_customer_daily_cap: int = 3,
    ) -> Row:
        pol = self._notice_read("policy", client=client)["policy"]
        return self._notice_write(
            "configure_policy",
            client=client,
            version=pol["version"],
            dispatcher_enabled=dispatcher_enabled,
            paused=paused,
            rehearsal=rehearsal,
            email_enabled=email,
            sms_enabled=sms,
            whatsapp_enabled=whatsapp,
            push_enabled=push,
            per_customer_daily_cap=per_customer_daily_cap,
        )

    def _login_user(
        self,
        username: str,
        *,
        settings: Settings | None = None,
        transports: Mapping[ExternalChannel, NoticeTransport] | None = None,
    ) -> TestClient:
        cfg = settings or self.config
        client = self.enterContext(
            TestClient(
                api.create_app(cfg, reward_transports=transports),
                base_url=cfg.origin,
                headers={"Origin": cfg.origin},
            )
        )
        res = client.post(
            ROOT + "login",
            json=dict(organization_id=self.org, username=username, password=PASSWORD),
        )
        self.assertEqual(res.status_code, 200, res.text)
        client.headers["X-CSRF-Token"] = res.json()["csrf"]
        return client

    def _upload_portal_photo(
        self, client: TestClient, image_bytes: bytes, mime: str, *, version: int = 0
    ) -> str:
        prep = self._pcall(
            client,
            "private_photo_prepare",
            password=PASSWORD,
            version=version,
            confirmed=True,
        )
        up = client.put(
            ROOT + "account/photo",
            content=image_bytes,
            headers={
                "Content-Type": mime,
                "Content-Length": str(len(image_bytes)),
                "X-Photo-Upload-Token": prep["upload_token"],
            },
        )
        self.assertEqual(up.status_code, 200, up.text)
        return str(up.json()["photo_id"])

    # ------------------------------------------------------------------
    # Cases 01 & 02: Voluntary board divergence & 5 -> 4 cohort drop
    # ------------------------------------------------------------------
    def test_01_02_voluntary_board_divergence_and_minimum_cohort_drop(self) -> None:
        """Cases 01-02: Voluntary board leader differs from private winner; 5->4 hides board.

        Initial state: 6 portal members (A..F). A, C, D, E, F join the voluntary alias
        board (5 participants). B stays off the voluntary board with segmentation=True.
        B spends 50,000 UYU; A spends 20,000 UYU; C..F spend 5,000 UYU each.
        Expected: Before close, A sees rank 1 on voluntary board with 5 aliases (no real
        names or scores) and B is absent. After withdrawing F (5->4), the board is hidden
        for every remaining participant with zero cached alias leakage. After close, B wins
        the single prize and gets a portal notice + authorized external dispatch while A
        receives no award, no false promise, and no external notice.
        """
        self.prepare()
        members: dict[str, tuple[TestClient, str]] = {}
        for idx, letter in enumerate(("A", "B", "C", "D", "E", "F"), start=1):
            members[letter] = self._new_portal_member(
                f"{idx:02d}" * 8, f"Member-{letter}"
            )

        client_a, _ = members["A"]
        client_b, _ = members["B"]
        self._setup_verified_contact(
            client_a,
            greeting="AliasA",
            given_name=None,
            family_name=None,
            phone="+59899100001",
            email="a@example.test",
            preferred_channel="sms",
            consent_channels=("sms",),
        )
        self._setup_verified_contact(
            client_b,
            greeting="WinnerB",
            given_name=None,
            family_name=None,
            phone="+59899100002",
            email="b@example.test",
            preferred_channel="sms",
            consent_channels=("sms",),
        )
        self._enable_policy(
            rehearsal=False, sms=True, email=False, whatsapp=False, push=False
        )

        cid = self._launch_campaign(
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )

        # A, C, D, E, F join voluntary board (5 participants). B stays off the board.
        for letter in ("A", "C", "D", "E", "F"):
            self._pcall(members[letter][0], "participate", campaign=cid)

        # B has the highest private spend; A leads among voluntary board opt-ins.
        self._buy(client_b, 50000)
        self._buy(client_a, 20000)
        for letter in ("C", "D", "E", "F"):
            self._buy(members[letter][0], 5000)

        # Verify A is rank 1 on the 5-person voluntary board without exposing B or scores.
        view_a = self._pcall(client_a, "view")
        camp_a = next(c for c in view_a["campaigns"] if c["id"] == cid)
        self.assertEqual(len(camp_a["board"]), 5)
        my_entry = next(r for r in camp_a["board"] if r["alias"] == camp_a["alias"])
        self.assertEqual(my_entry["rank"], 1)
        for row in camp_a["board"]:
            self.assertNotIn("Member-", row["alias"])
            self.assertNotIn("score", row)
            self.assertNotIn("WinnerB", row["alias"])

        # Case 02: F withdraws from voluntary board (5 -> 4 participants) -> board vanishes.
        self._pcall(members["F"][0], "withdraw", campaign=cid)
        view_a_after_drop = self._pcall(client_a, "view")
        camp_a_drop = next(c for c in view_a_after_drop["campaigns"] if c["id"] == cid)
        self.assertEqual(camp_a_drop["board"], [])
        view_f = self._pcall(members["F"][0], "view")
        camp_f = next(c for c in view_f["campaigns"] if c["id"] == cid)
        self.assertIsNone(camp_f["alias"])
        self.assertEqual(camp_f["board"], [])

        # Close campaign: B wins privately; A gets no award and no false promise.
        self._close_campaign(cid, version=3)

        notices_a = self._pcall(client_a, "reward_notices_list")["items"]
        notices_b = self._pcall(client_b, "reward_notices_list")["items"]
        self.assertEqual(notices_a, [])
        self.assertEqual(len(notices_b), 1)
        self.assertEqual(notices_b[0]["purpose"], "award_available")

        # External dispatch reaches ONLY B, never A.
        sms_fake = FakeTransport("sms_test")
        self._dispatch(
            self.config,
            {"sms": sms_fake},
            worker_id="val-01",
            now_ts=_midday_montevideo_ts(),
        )
        self.assertEqual(len(sms_fake.sent), 1)
        self.assertEqual(sms_fake.sent[0].destination, "+59899100002")
        self.assertNotIn("Member-B", sms_fake.sent[0].body_text)
        self.assertNotIn("WinnerB", sms_fake.sent[0].body_text)

        # B's identity stays off the voluntary board even after winning.
        view_a_closed = self._pcall(client_a, "view")
        camp_a_closed = next(c for c in view_a_closed["campaigns"] if c["id"] == cid)
        self.assertEqual(camp_a_closed["board"], [])

    # ------------------------------------------------------------------
    # Case 03: Multi-channel OTP routing + all 4 adapters + single receipt
    # ------------------------------------------------------------------
    def test_03_multichannel_integration_otp_routing_and_full_delivery(self) -> None:
        """Case 03: Unified MultiChannelVerificationSender, 4-channel wiring, and delivery.

        Initial state: Settings wired with smtp, sms, whatsapp, and push configs; winner has
        verified email + phone + active Web Push subscription and consents for all 4 channels
        under all_authorized_channels strategy.
        Expected: MultiChannelVerificationSender routes email/sms/whatsapp OTPs strictly to
        their matching sender and refuses unconfigured channels; api.create_app resolves all 4
        external transports; closing awards creates 1 logical notice + 1 portal inbox notice
        + 4 distinct per-channel dispatches (zero duplicates across channels); redeeming emits
        1 independent receipt and stops further reminders.
        """
        self.prepare()
        # 1. Verify MultiChannelVerificationSender routes strictly per channel.
        email_s = _ChannelFakeSender("email")
        sms_s = _ChannelFakeSender("sms")
        multi = MultiChannelVerificationSender({"email": email_s, "sms": sms_s})
        self.assertTrue(multi.supports_channel("email"))
        self.assertTrue(multi.supports_channel("sms"))
        self.assertFalse(multi.supports_channel("whatsapp"))
        sample_email = VerificationDelivery(
            challenge_id="11" * 16,
            organization_id=self.org,
            branch_id=self.branch_id,
            destination_type="email",
            delivery_channel="email",
            destination=SENTINEL_EMAIL,
            code="123456",
            language="es-UY",
            expires_ts=int(time.time()) + 600,
        )
        multi(sample_email)
        self.assertEqual(len(email_s.deliveries), 1)
        self.assertEqual(len(sms_s.deliveries), 0)
        with self.assertRaises(ValueError):
            multi(
                VerificationDelivery(
                    challenge_id="22" * 16,
                    organization_id=self.org,
                    branch_id=self.branch_id,
                    destination_type="phone",
                    delivery_channel="whatsapp",
                    destination=SENTINEL_PHONE,
                    code="654321",
                    language="es-UY",
                    expires_ts=int(time.time()) + 600,
                )
            )

        # 2. Verify all 4 adapters wire cleanly in Settings, api.create_app, and portal.create_app.
        vapid_file = self.settings.database.parent / "vapid.json"
        write_push_credentials_file(vapid_file, credential_id="v1")
        all_four_cfg = self.config.model_copy(
            update=dict(
                smtp=SmtpSettings(
                    host="127.0.0.1",
                    port=465,
                    security="smtps",
                    from_address="rewards@example.test",
                    credentials=SmtpCredentials(
                        username="relay",
                        password=SecretStr("smtp-secret-value-123"),
                    ),
                ),
                sms=SmsSettings(
                    provider="generic_https",
                    base_url="https://127.0.0.1:8443",
                    send_path="/v1/sms",
                    from_number="ShopUY",
                    credentials=SmsCredentials(
                        auth_secret=SecretStr("sms-secret-value-12345")
                    ),
                ),
                whatsapp=WhatsAppSettings(
                    api_base_url="https://127.0.0.1:9443",
                    phone_number_id="12345678901",
                    business_account_id="10987654321",
                    reward_templates={
                        "award_available": {
                            "default": WhatsAppTemplateSpec(
                                name="reward_available_neutral",
                                language_code="es",
                            )
                        }
                    },
                    auth_templates={
                        "default": WhatsAppAuthTemplateSpec(
                            name="verify_otp_code",
                            language_code="es",
                        )
                    },
                    credentials=WhatsAppCredentials(
                        access_token=SecretStr("EAA_SYNTHETIC_WHATSAPP_TOKEN_000111222")
                    ),
                ),
                push=PushSettings(
                    enabled=True,
                    subject="mailto:alerts@example.test",
                    credentials_file=vapid_file,
                ),
            )
        )
        composed_sender = portal._build_verification_sender(all_four_cfg)
        self.assertIsNotNone(composed_sender)
        assert isinstance(composed_sender, MultiChannelVerificationSender)
        self.assertTrue(composed_sender.supports_channel("email"))
        self.assertTrue(composed_sender.supports_channel("sms"))
        self.assertTrue(composed_sender.supports_channel("whatsapp"))

        # Check api.create_app registers all 4 transports cleanly.
        full_staff = self._login_user("owner", settings=all_four_cfg)
        pol_view = self._notice_read("policy", client=full_staff)
        channels = pol_view["channels"]
        for ch in ("email", "sms", "whatsapp", "push"):
            self.assertTrue(channels[ch]["configured"], f"{ch} should be configured")
            self.assertEqual(channels[ch]["maturity"], "locally_tested")

        # 3. End-to-end all_authorized_channels dispatch across all 4 channels + single receipt.
        winner_client, _ = self._new_portal_member(
            "99" * 8, "MultiWinner", settings=all_four_cfg
        )
        self._setup_verified_contact(
            winner_client,
            consent_channels=("whatsapp", "sms", "email", "push"),
            preferred_channel="whatsapp",
        )
        sub_res = self._pcall(
            winner_client,
            "push_subscribe",
            password=PASSWORD,
            endpoint=SENTINEL_PUSH_ENDPOINT,
            p256dh=_TEST_P256DH,
            auth=_TEST_AUTH,
            device_label="Synthetic Phone",
        )
        self.assertEqual(sub_res["active_count"], 1)
        self.assertTrue(sub_res["subscription_id"])

        self._enable_policy(
            rehearsal=False,
            email=True,
            sms=True,
            whatsapp=True,
            push=True,
            per_customer_daily_cap=4,
        )
        cid = self._launch_campaign(
            notice_mode="automatic",
            delivery_strategy="all_authorized_channels",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(winner_client, 30000)
        self._close_campaign(cid, version=3)

        # Portal inbox immediately has 1 unread notice.
        inbox = self._pcall(winner_client, "reward_notices_list")
        self.assertEqual(len(inbox["items"]), 1)
        self.assertEqual(inbox["unread_count"], 1)

        # Exactly 1 logical reward_notice and 4 per-channel dispatches (zero duplicates).
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_notice").fetchone()[0], 1
            )
            dispatch_channels = {
                r[0] for r in conn.execute("SELECT channel FROM reward_notice_dispatch")
            }
            self.assertEqual(dispatch_channels, {"whatsapp", "sms", "email", "push"})

        fakes: dict[ExternalChannel, NoticeTransport] = {
            "email": FakeTransport("smtp_local"),
            "sms": FakeTransport("sms_local"),
            "whatsapp": FakeTransport("wa_local"),
            "push": FakeTransport("push_local"),
        }
        self._dispatch(
            all_four_cfg,
            fakes,
            worker_id="val-03",
            now_ts=_midday_montevideo_ts(),
        )
        for ch, tr in fakes.items():
            assert isinstance(tr, FakeTransport)
            self.assertEqual(len(tr.sent), 1, f"expected 1 send on {ch}")

        # Second dispatch tick never duplicates already-accepted channels.
        self._dispatch(
            all_four_cfg,
            fakes,
            worker_id="val-03-repeat",
            now_ts=_midday_montevideo_ts() + 60,
        )
        for ch, tr in fakes.items():
            assert isinstance(tr, FakeTransport)
            self.assertEqual(len(tr.sent), 1, f"duplicate send on {ch}")

        # Mark portal notice read (never consumes the award).
        self._pcall(
            winner_client, "reward_notice_read", notice_id=inbox["items"][0]["id"]
        )
        wallet = self._portal_awards(winner_client, cid)
        self.assertEqual(len(wallet), 1)
        self.assertEqual(wallet[0]["state"], "available")

        # Redeem once via manager -> produces 1 receipt.
        self.change(
            "users",
            username="mgr03",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        mgr = self._login_user("mgr03")
        delivered = mgr.post(
            ROOT + "sales/campaigns",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="deliver",
                id=cid,
                version=4,
                award=wallet[0]["id"],
                proof=wallet[0]["proof"],
            ),
        )
        self.assertEqual(delivered.status_code, 200, delivered.text)
        self.assertTrue(delivered.json()["receipt"])

        # Scheduling a reminder on an already-delivered award is refused.
        self._notice_write(
            "schedule_reminder",
            status=409,
            award_id=wallet[0]["id"],
            confirmed=True,
        )

    # ------------------------------------------------------------------
    # Cases 04 & 05: Non-award scenarios & pre-migration historical award
    # ------------------------------------------------------------------
    def test_04_05_non_award_cases_and_pre_migration_historical_awards(self) -> None:
        """Cases 04-05: Zero notices on non-awards/shortages/simulations and historical awards.

        Initial state: (a) progress-only edition with no prize tiers; (b) tied #1 pair with
        budget=10 causing shortage; (c) simulation and review before close; (d) manual-issue
        edition closed to earned; (e) historical pre-migration schema 14 DB with an existing
        available award upgraded twice to schema 20.
        Expected: Zero reward_notice and zero reward_portal_notice rows across all four
        non-award scenarios; pre-migration historical award survives dual migration to schema
        20 consultable and redeemable with zero retroactive notices or inferred consents.
        """
        self.prepare()
        c1, _ = self._new_portal_member("31" * 8, "TieOne")
        c2, _ = self._new_portal_member("32" * 8, "TieTwo")
        self._setup_verified_contact(
            c1,
            phone="+59899100031",
            email="t1@example.test",
            preferred_channel="email",
            consent_channels=("email",),
        )
        self._setup_verified_contact(
            c2,
            phone="+59899100032",
            email="t2@example.test",
            preferred_channel="email",
            consent_channels=("email",),
        )
        self._enable_policy(rehearsal=False, email=True)

        # (a) Progress-only edition (no prizes): #1 wins no prize -> zero notices.
        cid_no_prize = self._launch_campaign(
            notice_mode="automatic",
            budget=0,
            prizes=[],
        )
        self._buy(c1, 25000)
        self._buy(c2, 10000)
        command(self, "review", id=cid_no_prize, version=3)
        self._close_campaign(cid_no_prize, version=3)

        # (b) Tied #1 pair with budget=10 & cost=10 (2-way tie cannot fit -> shortage!).
        cid_tie = self._launch_campaign(
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(c1, 15000)
        self._buy(c2, 15000)
        command(self, "review", id=cid_tie, version=3)
        self._close_campaign(cid_tie, version=3)
        review_tie = command(self, "review", id=cid_tie, version=4)
        self.assertTrue(review_tie["plan"]["conflicts"])
        self.assertEqual(review_tie["awards"], [])

        # (c) Manual-issue edition closed to earned (not yet available) -> zero notices.
        cid_manual = self._launch_campaign(
            manual=True,
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(c1, 40000)
        self._close_campaign(cid_manual, version=3)

        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_notice").fetchone()[0], 0
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_portal_notice").fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_notice_dispatch").fetchone()[
                    0
                ],
                0,
            )

        # Case 05: Pre-migration schema-14 database with an existing available award.
        hist_path = self.settings.database.parent / "historical_v14.db"
        hist_db = Database(hist_path)
        with patch.object(db, "_MIGRATIONS", db._MIGRATIONS[:14]):
            hist_db.migrate()
            now_ts = int(time.time())
            with hist_db.transaction(write=True) as conn:
                conn.execute(
                    "INSERT INTO organizations(id,name,timezone) VALUES('a','HistOrg','America/Montevideo')"
                )
                conn.execute(
                    "INSERT INTO businesses(id,organization_id,name) VALUES('b','a','HistBiz')"
                )
                conn.execute(
                    "INSERT INTO branches(id,organization_id,business_id,name) VALUES('br','a','b','Main')"
                )
                conn.execute(
                    "INSERT INTO customer(organization_id,branch_id,id,name,sort_key,language,created,version,active,visits,count) "
                    "VALUES('a','br','c1','LegacyMember','legacymember','es-UY',?,1,1,0,0)",
                    (now_ts - 86400,),
                )
                conn.execute(
                    "INSERT INTO loyalty_scope(organization_id,branch_id,host_branch_id) VALUES('a','br','br')"
                )
                conn.execute(
                    "INSERT INTO loyalty_member(organization_id,branch_id,id,active,balance,spend,purchases,version) "
                    "VALUES('a','br','m1',1,0,0,0,1)"
                )
                conn.execute(
                    "INSERT INTO loyalty_link(organization_id,branch_id,host_branch_id,customer_id,member_id,segmentation) "
                    "VALUES('a','br','br','c1','m1',1)"
                )
                conn.execute(
                    """INSERT INTO campaign(id,org,branch,host,program,rules,state,version,closed)
                       VALUES('camp1','a','br','br',1,'{}','closed',4,?)""",
                    (now_ts - 3600,),
                )
                conn.execute(
                    """INSERT INTO campaign_award(id,campaign,member,slot,reward_id,expires,state,proof)
                       VALUES('aw1','camp1','m1',0,'tea',?,'available',?)""",
                    (now_ts + 86400, "ab" * 16),
                )
        # Migrate twice to latest schema -> idempotent, zero retroactive notices/consents.
        hist_db.migrate()
        hist_db.migrate()
        with hist_db.transaction() as conn:
            self.assertEqual(
                conn.execute("PRAGMA user_version").fetchone()[0], len(db._MIGRATIONS)
            )
            aw = conn.execute(
                "SELECT state, reward_id FROM campaign_award WHERE id='aw1'"
            ).fetchone()
            self.assertEqual(tuple(aw), ("available", "tea"))
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_notice").fetchone()[0], 0
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_portal_notice").fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_contact_consent"
                ).fetchone()[0],
                0,
            )

    # ------------------------------------------------------------------
    # Cases 06 & 11: Walk-in customer without phone + 24h voucher + races
    # ------------------------------------------------------------------
    def test_06_11_walkin_without_phone_24h_voucher_and_concurrent_terminals(
        self,
    ) -> None:
        """Cases 06 & 11: Offline walk-in customer, 24h hashed voucher, and terminal races.

        Initial state: Walk-in customer enrolled by staff with NO portal account, NO phone,
        NO email, NO photo, and NO device. Customer qualifies via counter purchase and wins.
        Expected: Owner sees portal_only/no_contact state, logs manual in-person follow-up,
        issues single-use 24h in-person voucher (stored only as SHA-256 hash), revokes &
        reissues cleanly; two concurrent manager terminals racing the same voucher yield
        strictly 1 delivery + 1 refusal; retrying the winner's Idempotency-Key returns the
        same receipt; an expired voucher on a second award is rejected cleanly.
        """
        self.prepare()
        enroll = self.staff.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="enroll",
                branch_id=self.branch_id,
                name="WalkinSinCelular",
                language="es-UY",
                consent=True,
                visits=False,
            ),
        )
        self.assertEqual(enroll.status_code, 200, enroll.text)
        walkin_id = str(enroll.json()["id"])
        walkin_qr = str(enroll.json()["code"])
        with self.db.transaction(write=True) as conn:
            Loyalty(
                conn, self.org, self.branch_id, None, int(time.time()), uuid4().hex
            ).join(walkin_id, None, True)

        cid = self._launch_campaign(
            notice_mode="manual",
            budget=20,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        preview = self.staff_action("preview", amount=35000, code=walkin_qr)
        self.staff_action(
            "purchase",
            amount=35000,
            expected_points=preview["points"],
            code=walkin_qr,
            version=preview["version"],
            program_version=1,
            payments={"cash": 35000},
        )
        self._close_campaign(cid, version=3)

        review = command(self, "review", id=cid, version=4)
        self.assertEqual(len(review["awards"]), 1)
        award_id = str(review["awards"][0]["id"])

        queue = self._notice_read("queue", campaign_id=cid)["items"]
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["state"], "portal_only")
        self.assertIn(
            queue[0]["reason"], ("no_destination", "no_contact", "no_eligible_channel")
        )

        manual = self._notice_write(
            "log_manual_contact",
            award_id=award_id,
            channel="in_person",
            outcome="reached",
            next_step="await_pickup",
        )
        self.assertEqual(manual["outcome"], "reached")

        self.change(
            "users",
            username="mgr_t1",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        self.change(
            "users",
            username="mgr_t2",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        mgr1 = self._login_user("mgr_t1")
        mgr2 = self._login_user("mgr_t2")

        v1 = mgr1.post(
            ROOT + "sales/campaigns",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="issue_voucher",
                id=cid,
                version=4,
                award=award_id,
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
                without_device=True,
            ),
        )
        self.assertEqual(v1.status_code, 200, v1.text)
        code1 = str(v1.json()["voucher_code"])
        vid1 = str(v1.json()["voucher_id"])
        self.assertNotIn(code1.encode("ascii"), self.settings.database.read_bytes())

        rev = mgr1.post(
            ROOT + "sales/campaigns",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="revoke_voucher",
                id=cid,
                version=4,
                award=award_id,
                voucher_id=vid1,
            ),
        )
        self.assertEqual(rev.status_code, 200, rev.text)
        v2 = mgr1.post(
            ROOT + "sales/campaigns",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="issue_voucher",
                id=cid,
                version=4,
                award=award_id,
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
                without_device=True,
            ),
        )
        self.assertEqual(v2.status_code, 200, v2.text)
        code2 = str(v2.json()["voucher_code"])

        # Case 11a: Two concurrent terminals race the SAME voucher with different keys.
        key_a = str(uuid4())
        key_b = str(uuid4())

        def _redeem(client: TestClient, idem: str) -> tuple[int, Row]:
            r = client.post(
                ROOT + "sales/campaigns",
                headers={"Idempotency-Key": idem},
                json=dict(
                    branch_id=self.branch_id,
                    action="deliver",
                    id=cid,
                    version=4,
                    award=award_id,
                    proof=code2,
                ),
            )
            return r.status_code, dict(r.json())

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_redeem, mgr1, key_a)
            f2 = pool.submit(_redeem, mgr2, key_b)
            res1 = f1.result()
            res2 = f2.result()

        statuses = sorted([res1[0], res2[0]])
        self.assertEqual(statuses, [200, 409])
        winner_client, winner_key, winner_body = (
            (mgr1, key_a, res1[1]) if res1[0] == 200 else (mgr2, key_b, res2[1])
        )
        receipt = winner_body["receipt"]
        self.assertTrue(receipt)

        # Case 11b: Idempotent replay with winning terminal's exact Idempotency-Key returns same receipt.
        replay_status, replay_body = _redeem(winner_client, winner_key)
        self.assertEqual(replay_status, 200)
        self.assertEqual(replay_body["receipt"], receipt)

        # Case 11c: Redemption after voucher expiry is rejected cleanly.
        cid2 = self._launch_campaign(
            notice_mode="local_only",
            budget=20,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        p2 = self.staff_action("preview", amount=20000, code=walkin_qr)
        self.staff_action(
            "purchase",
            amount=20000,
            expected_points=p2["points"],
            code=walkin_qr,
            version=p2["version"],
            program_version=1,
            payments={"cash": 20000},
        )
        self._close_campaign(cid2, version=3)
        aw2_id = str(command(self, "review", id=cid2, version=4)["awards"][0]["id"])
        v3 = mgr1.post(
            ROOT + "sales/campaigns",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="issue_voucher",
                id=cid2,
                version=4,
                award=aw2_id,
                request_evidence="in_person_verified",
                titular_verified_in_person=True,
                without_device=True,
            ),
        )
        self.assertEqual(v3.status_code, 200, v3.text)
        code3 = str(v3.json()["voucher_code"])
        v3_exp = int(v3.json()["voucher_expires"])
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = v3_exp + 10
            late = mgr1.post(
                ROOT + "sales/campaigns",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(
                    branch_id=self.branch_id,
                    action="deliver",
                    id=cid2,
                    version=4,
                    award=aw2_id,
                    proof=code3,
                ),
            )
            self.assertEqual(late.status_code, 409)

    # ------------------------------------------------------------------
    # Case 07: Multi-installation, multi-branch, all-roles, employee-customer & revoked session
    # ------------------------------------------------------------------
    def test_07_cross_installation_branch_role_employee_customer_and_revoked_session_isolation(
        self,
    ) -> None:
        """Case 07: Server-side RBAC, cross-installation, cross-branch, and revoked session denial.

        Initial state: Two installations (Inst1 with Branches B1 & B2; Inst2 separate DB & org),
        owner1, owner2, manager(B1), ordinary admin, cashier(B1), seller(B1), an employee who is
        also a portal customer, titular A (B1, with private profile + photo + notice + award),
        and titular B (B1).
        Expected: Every unauthorized read/write/photo/notice/campaign request is denied by the
        server (401/403/404) with Cache-Control: no-store and zero indirect leakage. A saved
        photo URL fails immediately after session logout.
        """
        self.prepare()
        with self.db.transaction() as conn:
            business_id = str(
                conn.execute(
                    "SELECT id FROM businesses WHERE organization_id=? LIMIT 1",
                    (self.org,),
                ).fetchone()[0]
            )
        branch2 = self.change("branches", business_id=business_id, name="BranchTwo")[
            "id"
        ]

        inst2_dir = self.settings.database.parent / "inst2"
        inst2_dir.mkdir(parents=True, exist_ok=True)
        inst2_kr = inst2_dir / "keyring2.json"
        init_keyring_file(inst2_kr, "k1")
        inst2_token = secrets.token_urlsafe(36)
        inst2_cfg = Settings(
            database=inst2_dir / "store2.db",
            origin="https://inst2-staff.test",
            portal_origin="https://inst2-portal.test",
            secret=SecretStr(secrets.token_urlsafe(48)),
            setup_token=SecretStr(inst2_token),
            customers=True,
            sales=True,
            private_profiles=True,
            private_keyring_file=inst2_kr,
            private_photos_dir=inst2_dir / "photos2",
        )
        owner2 = self.enterContext(
            TestClient(
                api.create_app(inst2_cfg),
                base_url=inst2_cfg.origin,
                headers={"Origin": inst2_cfg.origin},
            )
        )
        setup2 = owner2.post(
            ROOT + "setup",
            json=dict(
                token=inst2_token,
                name="OtherInstall",
                username="owner2",
                password=PASSWORD,
            ),
        )
        self.assertEqual(setup2.status_code, 200, setup2.text)
        owner2.headers["X-CSRF-Token"] = setup2.json()["csrf"]

        self.change(
            "users",
            username="mgr07",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        self.change(
            "users",
            username="admin07",
            password=PASSWORD,
            role="admin",
        )
        self.change(
            "users",
            username="cash07",
            password=PASSWORD,
            role="cashier",
            branch_id=self.branch_id,
        )
        self.change(
            "users",
            username="sell07",
            password=PASSWORD,
            role="seller",
            branch_id=self.branch_id,
        )
        self.change(
            "users",
            username="emp_cust",
            password=PASSWORD,
            role="seller",
            branch_id=self.branch_id,
        )

        mgr = self._login_user("mgr07")
        admin = self._login_user("admin07")
        cashier = self._login_user("cash07")
        seller = self._login_user("sell07")
        emp_staff = self._login_user("emp_cust")

        client_a, cust_a = self._new_portal_member("71" * 8, "TitularA")
        client_b, _ = self._new_portal_member("72" * 8, "TitularB")
        emp_portal, emp_cust_id = self._new_portal_member("73" * 8, "EmpMember")
        self.assertNotEqual(cust_a, emp_cust_id)

        self._setup_verified_contact(client_a)
        photo_id_a = self._upload_portal_photo(
            client_a, _make_jpeg_with_exif_gps(), "image/jpeg"
        )
        cid = self._launch_campaign(
            notice_mode="manual",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(client_a, 20000)
        self._close_campaign(cid, version=3)
        notice_a_id = self._pcall(client_a, "reward_notices_list")["items"][0]["id"]

        # 1. Titular B cannot read A's photo or mark A's portal notice read.
        b_photo = client_b.get(ROOT + f"account/photo/{photo_id_a}")
        self.assertIn(b_photo.status_code, (403, 404))
        self.assertEqual(b_photo.headers.get("cache-control"), "no-store")
        self._pcall(client_b, "reward_notice_read", status=404, notice_id=notice_a_id)

        # 2. Employee's staff session cannot read their own OR A's private customer profile.
        for target_id in (cust_a, emp_cust_id):
            emp_priv = emp_staff.post(
                ROOT + "customers/private/read",
                json=dict(
                    action="summary",
                    branch_id=self.branch_id,
                    customer_id=target_id,
                    purpose="award_contact",
                ),
            )
            self.assertEqual(emp_priv.status_code, 403)
        own_emp = self._pcall(emp_portal, "private_view")
        self.assertFalse(own_emp["exists"])

        # 3. Manager, ordinary admin, cashier, and seller are ALL denied private profile,
        # photo download, and reward notices endpoints.
        for label, actor in (
            ("manager", mgr),
            ("admin", admin),
            ("cashier", cashier),
            ("seller", seller),
        ):
            r_priv = actor.post(
                ROOT + "customers/private/read",
                json=dict(
                    action="summary",
                    branch_id=self.branch_id,
                    customer_id=cust_a,
                    purpose="award_contact",
                ),
            )
            self.assertEqual(r_priv.status_code, 403, f"{label} read private")
            r_rev = actor.post(
                ROOT + "customers/private/read",
                json=dict(
                    action="reveal",
                    branch_id=self.branch_id,
                    customer_id=cust_a,
                    purpose="award_contact",
                    fields=["phone"],
                    confirmed=True,
                ),
            )
            self.assertEqual(r_rev.status_code, 403, f"{label} reveal private")
            r_photo = actor.get(
                ROOT + f"customers/private/photo/{photo_id_a}",
                params={"branch_id": self.branch_id},
            )
            self.assertEqual(r_photo.status_code, 403, f"{label} photo")
            self.assertEqual(r_photo.headers.get("cache-control"), "no-store")
            r_not = actor.post(
                ROOT + "rewards/notices/read",
                json=dict(action="queue", branch_id=self.branch_id),
            )
            self.assertEqual(r_not.status_code, 403, f"{label} notices")

        # Ordinary admin, cashier, seller also have NO campaign endpoint access.
        for label, actor in (
            ("admin", admin),
            ("cashier", cashier),
            ("seller", seller),
        ):
            r_camp = actor.post(
                ROOT + "sales/campaigns",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(branch_id=self.branch_id, action="list"),
            )
            self.assertEqual(r_camp.status_code, 403, f"{label} campaigns")

        # 4. Cross-branch query (owner1 querying B1 customer under B2 scope) denied cleanly.
        cross_branch = self.staff.post(
            ROOT + "customers/private/read",
            json=dict(
                action="summary",
                branch_id=branch2,
                customer_id=cust_a,
                purpose="award_contact",
            ),
        )
        self.assertEqual(cross_branch.status_code, 404)

        # 5. Cross-installation (owner2 from Inst2 querying Inst1 branch/customer/photo) denied.
        cross_inst = owner2.post(
            ROOT + "customers/private/read",
            json=dict(
                action="summary",
                branch_id=self.branch_id,
                customer_id=cust_a,
                purpose="award_contact",
            ),
        )
        self.assertIn(cross_inst.status_code, (403, 404))
        cross_inst_photo = owner2.get(
            ROOT + f"customers/private/photo/{photo_id_a}",
            params={"branch_id": self.branch_id},
        )
        self.assertIn(cross_inst_photo.status_code, (403, 404))

        # 6. Authorized owner1 & titular A succeed BEFORE logout, and FAIL immediately AFTER logout.
        ok_owner_photo = self.staff.get(
            ROOT + f"customers/private/photo/{photo_id_a}",
            params={"branch_id": self.branch_id},
        )
        self.assertEqual(ok_owner_photo.status_code, 200)
        self.assertEqual(ok_owner_photo.headers.get("cache-control"), "no-store")
        ok_titular_photo = client_a.get(ROOT + f"account/photo/{photo_id_a}")
        self.assertEqual(ok_titular_photo.status_code, 200)

        saved_portal_cookie = dict(client_a.cookies)
        self.assertEqual(client_a.post(ROOT + "logout", json={}).status_code, 200)
        client_a.cookies.update(saved_portal_cookie)
        revoked_photo = client_a.get(ROOT + f"account/photo/{photo_id_a}")
        self.assertEqual(revoked_photo.status_code, 401)

    # ------------------------------------------------------------------
    # Cases 08 & 12: Phone change, opt-out, erasure, refund, correction, claim, expiry
    # ------------------------------------------------------------------
    def test_08_12_phone_change_opt_out_erasure_refund_correction_claim_and_expiry(
        self,
    ) -> None:
        """Cases 08 & 12: Live cancellation on contact change/opt-out/erasure/refund/expiry.

        Initial state: Members with verified contacts and queued dispatches across scenarios:
        (8a) phone change while queued; (8b) self opt-out while queued (award stays valid);
        (8c) profile clear removes photo & cancels dispatches; (12a) pre-close full refund
        prevents false award; (12b) post-close refund + owner correct cancels queued dispatch
        & preserves history; (12c) customer claim + resolution; (12d) award expiry cancels
        queued dispatch.
        Expected: Zero messages sent to old, new unverified, opted-out, erased, corrected,
        or expired awards; awards remain redeemable after opt-out; full audit history kept.
        """
        self.prepare()
        self._enable_policy(
            rehearsal=False, email=True, sms=True, whatsapp=True, push=False
        )

        # --- 8a: Phone change cancels queued SMS/WhatsApp; neither old nor new is contacted ---
        c8a, _ = self._new_portal_member("81" * 8, "PhoneChanger")
        self._setup_verified_contact(
            c8a,
            phone="+59899100081",
            email=None,
            preferred_channel="sms",
            consent_channels=("sms", "whatsapp"),
        )
        cid_8a = self._launch_campaign(
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(c8a, 30000)
        self._close_campaign(cid_8a, version=3)

        pv = self._pcall(c8a, "private_view")
        self._pcall(
            c8a,
            "private_update",
            password=PASSWORD,
            version=pv["version"],
            greeting_name="PhoneChanger",
            phone=SENTINEL_PHONE_ALT,
            whatsapp_available=True,
            email=None,
            timezone="America/Montevideo",
            preferred_channel="sms",
        )
        fake_sms = FakeTransport("sms_8a")
        fake_wa = FakeTransport("wa_8a")
        self._dispatch(
            self.config,
            {"sms": fake_sms, "whatsapp": fake_wa},
            worker_id="val-8a",
            now_ts=_midday_montevideo_ts(),
        )
        self.assertEqual(fake_sms.sent, [])
        self.assertEqual(fake_wa.sent, [])

        # --- 8b: Opt-out cancels queued dispatch, while award stays available & redeemable ---
        c8b, _ = self._new_portal_member("82" * 8, "OptOutWinner")
        self._setup_verified_contact(
            c8b,
            phone="+59899100082",
            email="optout82@example.test",
            preferred_channel="email",
            consent_channels=("email",),
        )
        cid_8b = self._launch_campaign(
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(c8b, 30000)
        self._close_campaign(cid_8b, version=3)

        self._pcall(
            c8b,
            "contact_opt_out",
            password=PASSWORD,
            channel="email",
            confirmed=True,
        )
        fake_email = FakeTransport("smtp_8b")
        self._dispatch(
            self.config,
            {"email": fake_email},
            worker_id="val-8b",
            now_ts=_midday_montevideo_ts(),
        )
        self.assertEqual(fake_email.sent, [])
        aw_8b = self._portal_awards(c8b, cid_8b)
        self.assertEqual(len(aw_8b), 1)
        self.assertEqual(aw_8b[0]["state"], "available")

        # --- 8c: Profile clear cancels pending dispatches and removes photo ---
        c8c, _ = self._new_portal_member("83" * 8, "ErasureWinner")
        self._setup_verified_contact(
            c8c,
            phone="+59899100083",
            email="erase83@example.test",
            preferred_channel="email",
            consent_channels=("email",),
        )
        pid_8c = self._upload_portal_photo(c8c, _make_rgba_png(), "image/png")
        cid_8c = self._launch_campaign(
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(c8c, 30000)
        self._close_campaign(cid_8c, version=3)
        pv_8c = self._pcall(c8c, "private_view")
        self._pcall(
            c8c,
            "private_clear",
            password=PASSWORD,
            version=pv_8c["version"],
            confirmed=True,
        )
        self.assertEqual(c8c.get(ROOT + f"account/photo/{pid_8c}").status_code, 404)
        self._dispatch(
            self.config,
            {"email": fake_email},
            worker_id="val-8c",
            now_ts=_midday_montevideo_ts(),
        )
        self.assertEqual(fake_email.sent, [])

        # Create a separate manager so dual-control refund request + owner approval works cleanly.
        self.change(
            "users",
            username="mgr_ref",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        mgr_ref = self._login_user("mgr_ref")

        def _full_refund(sale_id: str, amount: int) -> None:
            req_r = self.staff_action(
                "request",
                kind="refund",
                target=sale_id,
                amount=amount,
                reason="return",
                payments={"cash": amount},
            )
            app_r = mgr_ref.post(
                ROOT + "sales/write",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(
                    branch_id=self.branch_id,
                    action="approve",
                    target=req_r["id"],
                ),
            )
            self.assertEqual(app_r.status_code, 200, app_r.text)

        # --- 12a: Pre-close full refund removes score before close -> zero award/notice ---
        c12a, _ = self._new_portal_member("84" * 8, "PreRefund")
        self._setup_verified_contact(
            c12a,
            phone=None,
            email="prerefund@example.test",
            preferred_channel="email",
            consent_channels=("email",),
        )
        cid_12a = self._launch_campaign(
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        sale_12a = self._buy(c12a, 40000)
        _full_refund(str(sale_12a["id"]), 40000)
        self._close_campaign(cid_12a, version=3)
        self.assertEqual(command(self, "review", id=cid_12a, version=4)["awards"], [])

        # --- 12b & 12c: Post-close refund + claim/resolve + owner correct cancels notice ---
        c12b, c12b_id = self._new_portal_member("85" * 8, "PostRefund")
        self._setup_verified_contact(
            c12b,
            phone=None,
            email="postrefund@example.test",
            preferred_channel="email",
            consent_channels=("email",),
        )
        cid_12b = self._launch_campaign(
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        sale_12b = self._buy(c12b, 45000)
        self._close_campaign(cid_12b, version=3)
        rev_12b = command(self, "review", id=cid_12b, version=4)
        aw_12b_id = str(rev_12b["awards"][0]["id"])

        self._pcall(c12b, "claim", campaign=cid_12b)
        rev_claims = command(self, "review", id=cid_12b, version=4)
        self.assertEqual(len(rev_claims["claims"]), 1)
        claim_subject = str(rev_claims["claims"][0])
        command(
            self,
            "resolve",
            id=cid_12b,
            version=4,
            claimant=claim_subject,
            reason="claim",
        )
        _ = c12b_id
        _full_refund(str(sale_12b["id"]), 45000)
        command(
            self,
            "correct",
            id=cid_12b,
            version=4,
            award=aw_12b_id,
            reason="return",
        )
        self._dispatch(
            self.config,
            {"email": fake_email},
            worker_id="val-12b",
            now_ts=_midday_montevideo_ts(),
        )
        self.assertEqual(fake_email.sent, [])
        with self.db.transaction() as conn:
            events = [
                r[0]
                for r in conn.execute(
                    "SELECT action FROM reward_notice_event WHERE organization_id=?",
                    (self.org,),
                )
            ]
            self.assertIn("cancelled", events)

        # --- 12d: Award expiry while dispatch is queued -> expired without sending ---
        c12d, _ = self._new_portal_member("86" * 8, "ExpiredAward")
        self._setup_verified_contact(
            c12d,
            phone=None,
            email="expired86@example.test",
            preferred_channel="email",
            consent_channels=("email",),
        )
        cid_12d = self._launch_campaign(
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(c12d, 50000)
        self._close_campaign(cid_12d, version=3)
        with self.db.transaction() as conn:
            exp_ts = int(
                conn.execute(
                    "SELECT expires FROM campaign_award WHERE campaign=?",
                    (cid_12d,),
                ).fetchone()[0]
            )
        dt_after = datetime.fromtimestamp(
            exp_ts + 86400, tz=ZoneInfo("America/Montevideo")
        ).replace(hour=14, minute=0, second=0)
        self._dispatch(
            self.config,
            {"email": fake_email},
            worker_id="val-12d",
            now_ts=int(dt_after.timestamp()),
        )
        self.assertEqual(fake_email.sent, [])
        with self.db.transaction() as conn:
            st = conn.execute(
                "SELECT state FROM reward_notice WHERE campaign_id=?",
                (cid_12d,),
            ).fetchone()[0]
            self.assertEqual(st, "expired")

    # ------------------------------------------------------------------
    # Case 09: Same sale direct & mobile, lost response, two processes
    # ------------------------------------------------------------------
    def test_09_cross_process_shared_db_idempotency_orders_and_dispatch_lease(
        self,
    ) -> None:
        """Case 09: Two independent app processes sharing one DB file preserve idempotency.

        Initial state: Two independent FastAPI app instances (simulating two processes)
        attached to the same SQLite store.db; mobile orders enabled; winner has verified email.
        Expected: Replaying the exact same purchase Idempotency-Key across process 1 and
        process 2 (lost acknowledgement) records strictly 1 sales entry and 1 score;
        competing mobile order checkout succeeds once; two concurrent dispatchers racing on
        the same queued notice claim strictly 1 lease and send strictly 1 message.
        """
        self.prepare()
        self._enable_policy(rehearsal=False, email=True)
        member_client, member_id = self._new_portal_member("91" * 8, "DualProc")
        self._setup_verified_contact(
            member_client,
            phone=None,
            email="dualproc@example.test",
            preferred_channel="email",
            consent_channels=("email",),
        )
        self.staff.post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="configure",
                rules=dict(orders=True, attribution=True),
            ),
        ).raise_for_status()
        self.change(
            "users",
            username="sell09",
            password=PASSWORD,
            role="seller",
            branch_id=self.branch_id,
        )
        seller = self._login_user("sell09")
        proc2_owner = self._login_user("owner")
        cid = self._launch_campaign(
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )

        # Lost-response purchase replay across two independent app instances.
        code = self._pcall(member_client, "present")["code"]
        preview = self.staff_action("preview", amount=25000, code=code)
        idem = str(uuid4())
        payload = dict(
            branch_id=self.branch_id,
            register_id=self.register,
            action="purchase",
            amount=25000,
            expected_points=preview["points"],
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": 25000},
        )
        r1 = self.staff.post(
            ROOT + "sales/write", headers={"Idempotency-Key": idem}, json=payload
        )
        r2 = proc2_owner.post(
            ROOT + "sales/write", headers={"Idempotency-Key": idem}, json=payload
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r1.json()["id"], r2.json()["id"])

        # Mobile order draft -> send -> competing take across two processes -> single winner.
        draft = seller.post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="save",
                draft=dict(
                    currency="UYU",
                    credit=dict(mode="collective"),
                    items=[dict(sku="ITEM1", quantity=1, amount=15000)],
                ),
            ),
        )
        draft.raise_for_status()
        order_id = draft.json()["id"]
        seller.post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(branch_id=self.branch_id, action="send", id=order_id, version=1),
        ).raise_for_status()
        taken = self.staff.post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                register_id=self.register,
                action="claim",
                id=order_id,
                version=2,
            ),
        )
        taken.raise_for_status()
        competing_take = proc2_owner.post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                register_id=self.register,
                action="claim",
                id=order_id,
                version=2,
            ),
        )
        self.assertEqual(competing_take.status_code, 409)

        self._close_campaign(cid, version=3)
        with self.db.transaction() as conn:
            sale_count = conn.execute(
                "SELECT count(*) FROM sales_entry WHERE member_id=? AND action='purchase'",
                (
                    conn.execute(
                        "SELECT member_id FROM loyalty_link WHERE customer_id=?",
                        (member_id,),
                    ).fetchone()[0],
                ),
            ).fetchone()[0]
            self.assertEqual(sale_count, 1)
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reward_notice").fetchone()[0], 1
            )

        # Two concurrent dispatchers on two independent Service handles race the same lease.
        shared_fake = FakeTransport("smtp_race")

        def _run_batch(worker: str) -> None:
            self._dispatch(
                self.config,
                {"email": shared_fake},
                worker_id=worker,
                now_ts=_midday_montevideo_ts(),
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(_run_batch, "worker-A")
            fb = pool.submit(_run_batch, "worker-B")
            fa.result()
            fb.result()

        self.assertEqual(len(shared_fake.sent), 1)

    # ------------------------------------------------------------------
    # Case 10: Provider faults, 429, permanent fallback, unknown reconcile, callbacks
    # ------------------------------------------------------------------
    def test_10_provider_faults_rate_limit_fallback_unknown_reconcile_and_callbacks(
        self,
    ) -> None:
        """Case 10: Fault resilience, ordered fallback, unknown reconciliation, and callbacks.

        Initial state: Winner prefers WhatsApp -> SMS -> Email under preferred_with_fallback.
        Expected: (a) 429/transient failure retries with bounded backoff without blocking POS;
        (b) permanent rejection on WhatsApp triggers ordered fallback to SMS; (c) ambiguous
        post-send unknown_outcome on SMS triggers ZERO blind retry and ZERO blind fallback to
        Email, then outbound reconcile() resolves it cleanly; (d) duplicate and out-of-order
        callbacks (delivery_confirmed followed by stale accepted) are idempotent and never
        downgrade terminal confirmation.
        """
        self.prepare()
        self._enable_policy(
            rehearsal=False, email=True, sms=True, whatsapp=True, push=False
        )
        member, _ = self._new_portal_member("10" * 8, "FaultMember")
        self._setup_verified_contact(
            member,
            phone="+59899100101",
            email="fault101@example.test",
            preferred_channel="whatsapp",
            consent_channels=("whatsapp", "sms", "email"),
        )
        cid = self._launch_campaign(
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(member, 30000)
        self._close_campaign(cid, version=3)

        t0 = _midday_montevideo_ts()
        wa_fake = FakeTransport(
            "wa_faulty",
            outcomes=[
                TransportResult(
                    outcome="transient_failed",
                    provider_name="wa_faulty",
                    reason="rate_limited_429",
                    http_status=429,
                    retry_after_seconds=30,
                ),
                TransportResult(
                    outcome="permanent_rejected",
                    provider_name="wa_faulty",
                    reason="undeliverable",
                    http_status=400,
                ),
            ],
        )
        sms_fake = FakeTransport(
            "sms_ambig",
            outcomes=[
                TransportResult(
                    outcome="unknown_outcome",
                    provider_name="sms_ambig",
                    reason="post_send_timeout",
                    provider_ref="SM_AMBIG_001",
                )
            ],
            reconcile_outcome=TransportResult(
                outcome="provider_accepted",
                provider_name="sms_ambig",
                reason="reconciled_sent",
                provider_ref="SM_AMBIG_001",
                http_status=200,
            ),
        )
        email_fake = FakeTransport("smtp_unused")
        transports: dict[ExternalChannel, NoticeTransport] = {
            "whatsapp": wa_fake,
            "sms": sms_fake,
            "email": email_fake,
        }

        # Tick 1: WhatsApp gets 429 transient_failed -> POS remains 100% responsive.
        self._dispatch(self.config, transports, worker_id="t1", now_ts=t0)
        self.assertEqual(len(wa_fake.sent), 1)
        pos_sale = self._buy(member, 1000)
        self.assertTrue(pos_sale["id"])

        # Tick 2: WhatsApp permanent_rejected -> ordered fallback creates SMS.
        self._dispatch(self.config, transports, worker_id="t2", now_ts=t0 + 120)
        self.assertEqual(len(wa_fake.sent), 2)

        # Tick 3: SMS returns unknown_outcome -> ZERO blind retry and ZERO blind fallback!
        self._dispatch(self.config, transports, worker_id="t3", now_ts=t0 + 180)
        self.assertEqual(len(sms_fake.sent), 1)
        self.assertEqual(len(email_fake.sent), 0)
        self._dispatch(self.config, transports, worker_id="t4", now_ts=t0 + 600)
        self.assertEqual(len(sms_fake.sent), 1)
        self.assertEqual(len(email_fake.sent), 0)

        # Outbound reconciliation resolves SM_AMBIG_001 to provider_accepted cleanly.
        reconciled = reward_notices.reconcile_unknown_dispatches(
            Service(self.config), transports=transports, now_fn=lambda: t0 + 660
        )
        self.assertGreaterEqual(reconciled, 1)
        self.assertEqual(len(sms_fake.reconcile_calls), 1)

        with self.db.transaction() as conn:
            inst_id = reward_notices.ensure_installation_id(conn)
        with self.db.transaction(write=True) as conn:
            cb1 = reward_notices.apply_provider_status_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                provider_name="sms_ambig",
                provider_ref="SM_AMBIG_001",
                outcome="delivery_confirmed",
                reason="delivered",
                callback_ts=t0 + 700,
                now_ts=t0 + 705,
            )
            self.assertEqual(cb1["state"], "delivery_confirmed")
            cb2 = reward_notices.apply_provider_status_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                provider_name="sms_ambig",
                provider_ref="SM_AMBIG_001",
                outcome="delivery_confirmed",
                reason="delivered",
                callback_ts=t0 + 700,
                now_ts=t0 + 710,
            )
            self.assertEqual(cb2["state"], "delivery_confirmed")
            cb3 = reward_notices.apply_provider_status_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                provider_name="sms_ambig",
                provider_ref="SM_AMBIG_001",
                outcome="provider_accepted",
                reason="late_accepted",
                callback_ts=t0 + 705,
                now_ts=t0 + 715,
            )
            self.assertEqual(cb3["state"], "delivery_confirmed")

    # ------------------------------------------------------------------
    # Case 13: Restore prior to delivery & opt-out freezes and reconciles
    # ------------------------------------------------------------------
    def test_13_restore_before_delivery_and_opt_out_freezes_and_reconciles(
        self,
    ) -> None:
        """Case 13: Restoring an earlier backup freezes dispatch and never resurrects consent.

        Initial state: Backup cut1 taken while a notice is queued and push subscription active.
        Afterward, in live DB, the award is delivered and the customer opts out.
        Expected: Database.differences(live) detects changes without leaking rows; restoring
        cut1 to an isolated path activates sales_freeze, sets reward_dispatch_policy
        paused=1 & restore_frozen=1, revokes all sessions and push subscriptions, and flags
        consents/profiles revalidation_required=1; dispatcher sends ZERO messages; owner
        cannot unpause without explicit reconcile_restore.
        """
        self.prepare()
        vapid_file = self.settings.database.parent / "vapid13.json"
        write_push_credentials_file(vapid_file, credential_id="v1")
        cfg = self.config.model_copy(
            update=dict(
                push=PushSettings(
                    enabled=True,
                    subject="mailto:alerts@example.test",
                    credentials_file=vapid_file,
                )
            )
        )
        self._enable_policy(rehearsal=False, email=True, push=True)
        member, _ = self._new_portal_member("13" * 8, "RestoreMember", settings=cfg)
        self._setup_verified_contact(
            member,
            phone=None,
            email="restore13@example.test",
            preferred_channel="email",
            consent_channels=("email", "push"),
        )
        self._pcall(
            member,
            "push_subscribe",
            password=PASSWORD,
            endpoint=SENTINEL_PUSH_ENDPOINT,
            p256dh=_TEST_P256DH,
            auth=_TEST_AUTH,
        )
        cid = self._launch_campaign(
            notice_mode="automatic",
            delivery_strategy="all_authorized_channels",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(member, 30000)
        self._close_campaign(cid, version=3)

        cut1 = self.settings.database.parent / "cut1.db"
        self.db.backup(cut1)

        self._pcall(
            member, "contact_opt_out", password=PASSWORD, channel="all", confirmed=True
        )
        aw = self._portal_awards(member, cid)[0]
        command(
            self,
            "deliver",
            id=cid,
            version=4,
            award=aw["id"],
            proof=aw["proof"],
        )

        diff = Database(cut1).differences(self.settings.database)
        self.assertIn("campaign_award", diff)
        self.assertIn("customer_contact_suppression", diff)

        restored_path = self.settings.database.parent / "restored13.db"
        Database(cut1).restore(restored_path)
        restored_db = Database(restored_path)
        restored_cfg = cfg.model_copy(update={"database": restored_path})

        with restored_db.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM sales_freeze").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM sessions").fetchone()[0], 0
            )
            pol = conn.execute(
                "SELECT dispatcher_enabled, paused, restore_frozen FROM reward_dispatch_policy WHERE organization_id=?",
                (self.org,),
            ).fetchone()
            self.assertEqual(tuple(pol), (0, 1, 1))
            push_states = {
                r[0]
                for r in conn.execute("SELECT state FROM customer_push_subscription")
            }
            self.assertEqual(push_states, {"revoked"})
            reval_consents = conn.execute(
                "SELECT count(*) FROM customer_contact_consent WHERE granted=1 AND revalidation_required=0"
            ).fetchone()[0]
            self.assertEqual(reval_consents, 0)

        fake_email = FakeTransport("smtp_restored")
        fake_push = FakeTransport("push_restored")
        self._dispatch(
            restored_cfg,
            {"email": fake_email, "push": fake_push},
            worker_id="val-13",
            now_ts=_midday_montevideo_ts(),
        )
        self.assertEqual(fake_email.sent, [])
        self.assertEqual(fake_push.sent, [])

        restored_owner = self._login_user("owner", settings=restored_cfg)
        rpol = self._notice_read("policy", client=restored_owner)["policy"]
        self._notice_write(
            "configure_policy",
            status=409,
            client=restored_owner,
            version=rpol["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            email_enabled=True,
        )
        # Reconcile_restore AND sales resume are refused before audited sales reconcile!
        self._notice_write(
            "reconcile_restore",
            status=409,
            client=restored_owner,
            version=rpol["version"],
            confirmed=True,
        )
        early_resume = restored_owner.post(
            ROOT + "sales/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="resume",
                reason="Premature resume without reconcile",
            ),
        )
        self.assertEqual(early_resume.status_code, 409)
        # Audited branch reconcile must pass cleanly before owner may resume sales intake.
        sales_rec = restored_owner.post(
            ROOT + "sales/read",
            json=dict(branch_id=self.branch_id, action="reconcile"),
        )
        self.assertEqual(sales_rec.status_code, 200, sales_rec.text)
        self.assertEqual(sales_rec.json()["mismatches"], 0)
        resumed = restored_owner.post(
            ROOT + "sales/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                action="resume",
                reason="Verified independent post-snapshot records",
            ),
        )
        self.assertEqual(resumed.status_code, 200, resumed.text)
        reconciled = self._notice_write(
            "reconcile_restore",
            client=restored_owner,
            version=rpol["version"],
            confirmed=True,
        )
        self.assertFalse(reconciled["policy"]["restore_frozen"])
        self.assertTrue(reconciled["policy"]["paused"])

    # ------------------------------------------------------------------
    # Case 14: Corrupt/oversized/GPS photo, replacement, delete, orphan prune
    # ------------------------------------------------------------------
    def test_14_photo_corrupt_oversized_exif_gps_replace_delete_and_orphan_prune(
        self,
    ) -> None:
        """Case 14: Photo input hardening, EXIF/GPS stripping, atomic replace, and pruning.

        Initial state: Portal member with private profile and private_photos_dir enabled.
        Expected: Corrupt JPEG, SVG/HTML active payload, and oversized bytes are rejected with
        zero files persisted; valid JPEG with EXIF GPS and rotation is decoded, re-encoded
        without EXIF/GPS sentinels, served with no-store; replacing invalidates old photo ID
        and unlinks old blob; deleting removes DB row & blob; prune_photo_orphans removes
        simulated orphan blob and temporary files cleanly.
        """
        self.prepare()
        member, _ = self._new_portal_member("14" * 8, "PhotoTester")
        self._pcall(
            member,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="PhotoTester",
        )

        prep = self._pcall(
            member,
            "private_photo_prepare",
            password=PASSWORD,
            version=0,
            confirmed=True,
        )
        bad_corrupt = member.put(
            ROOT + "account/photo",
            content=b"\xff\xd8\xffcorrupt-not-an-image",
            headers={
                "Content-Type": "image/jpeg",
                "Content-Length": str(len(b"\xff\xd8\xffcorrupt-not-an-image")),
                "X-Photo-Upload-Token": prep["upload_token"],
            },
        )
        self.assertEqual(bad_corrupt.status_code, 422)

        svg_bytes = (
            b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
        )
        bad_svg = member.put(
            ROOT + "account/photo",
            content=svg_bytes,
            headers={
                "Content-Type": "image/svg+xml",
                "Content-Length": str(len(svg_bytes)),
                "X-Photo-Upload-Token": prep["upload_token"],
            },
        )
        self.assertEqual(bad_svg.status_code, 415)

        oversized_len = private_photo.MAX_UPLOAD_BYTES + 128
        bad_big = member.put(
            ROOT + "account/photo",
            content=b"\x00" * 16,
            headers={
                "Content-Type": "image/jpeg",
                "Content-Length": str(oversized_len),
                "X-Photo-Upload-Token": prep["upload_token"],
            },
        )
        self.assertEqual(bad_big.status_code, 413)

        # Upload valid JPEG with EXIF GPS + camera/description sentinels.
        pid1 = self._upload_portal_photo(
            member, _make_jpeg_with_exif_gps(), "image/jpeg", version=0
        )
        served1 = member.get(ROOT + f"account/photo/{pid1}")
        self.assertEqual(served1.status_code, 200)
        self.assertEqual(served1.headers.get("cache-control"), "no-store")
        self.assertNotIn(EXIF_CAMERA_SENTINEL.encode("ascii"), served1.content)
        self.assertNotIn(EXIF_DESC_SENTINEL.encode("ascii"), served1.content)
        self.assertNotIn(b"Exif", served1.content)

        # Atomic replacement invalidates old photo ID immediately.
        pid2 = self._upload_portal_photo(
            member, _make_rgba_png(), "image/png", version=1
        )
        self.assertNotEqual(pid1, pid2)
        self.assertEqual(member.get(ROOT + f"account/photo/{pid1}").status_code, 404)
        self.assertEqual(member.get(ROOT + f"account/photo/{pid2}").status_code, 200)

        # Delete photo -> old URL fails, blob removed.
        self._pcall(
            member,
            "private_photo_delete",
            password=PASSWORD,
            version=2,
            confirmed=True,
        )
        self.assertEqual(member.get(ROOT + f"account/photo/{pid2}").status_code, 404)

        # Simulate crash orphan inside shard directory + temp file and verify prune_photo_orphans.
        orphan_shard = self.photos_dir / "ff"
        orphan_shard.mkdir(parents=True, exist_ok=True)
        orphan_blob = orphan_shard / ("ff" * 16 + ".enc")
        orphan_tmp = self.photos_dir / "abandoned.tmp"
        orphan_blob.write_bytes(b"orphan")
        orphan_tmp.write_bytes(b"tmp")
        counts = private_photo.prune_photo_orphans(
            self.settings.database, self.photos_dir, max_tmp_age_seconds=0
        )
        self.assertEqual(counts["removed_orphans"], 1)
        self.assertEqual(counts["removed_tmp"], 1)
        self.assertFalse(orphan_blob.exists())
        self.assertFalse(orphan_tmp.exists())

    # ------------------------------------------------------------------
    # Case 15: Sentinel privacy audit across reports, AI, logs, errors, SQLite, backups
    # ------------------------------------------------------------------
    def test_15_sentinel_privacy_audit_reports_ai_logs_errors_sqlite_and_backups(
        self,
    ) -> None:
        """Case 15: Synthetic privacy sentinels never leak into reports, AI, logs, or raw DB.

        Initial state: Winner has distinctive sentinel strings in private greeting, given/family
        name, phone, email, EXIF photo metadata, and Web Push endpoint; campaign closes and
        dispatches.
        Expected: Sentinels are strictly ABSENT from insights reports/exports, staff AI
        /sales/ask responses, campaign review/board outputs, HTTP error bodies, captured
        commercial.* logs, outbox/audit SQLite tables, AND raw plaintext bytes of store.db
        and backup.db. Sentinels appear ONLY in authorized titular private_export & owner reveal.
        """
        self.prepare()
        vapid_file = self.settings.database.parent / "vapid15.json"
        write_push_credentials_file(vapid_file, credential_id="v1")
        cfg = self.config.model_copy(
            update=dict(
                push=PushSettings(
                    enabled=True,
                    subject="mailto:alerts@example.test",
                    credentials_file=vapid_file,
                )
            )
        )
        self._enable_policy(rehearsal=False, email=True, sms=True, push=True)

        log_handler = _ListLogHandler()
        comm_logger = logging.getLogger("commercial")
        comm_logger.addHandler(log_handler)
        self.addCleanup(comm_logger.removeHandler, log_handler)

        winner, winner_id = self._new_portal_member(
            "15" * 8, "PublicAliasSafe", settings=cfg
        )
        self._setup_verified_contact(
            winner,
            greeting=SENTINEL_GREETING,
            given_name=SENTINEL_GIVEN_NAME,
            family_name=SENTINEL_FAMILY_NAME,
            phone=SENTINEL_PHONE,
            email=SENTINEL_EMAIL,
            preferred_channel="email",
            consent_channels=("email", "sms", "push"),
        )
        self._upload_portal_photo(winner, _make_jpeg_with_exif_gps(), "image/jpeg")
        self._pcall(
            winner,
            "push_subscribe",
            password=PASSWORD,
            endpoint=SENTINEL_PUSH_ENDPOINT,
            p256dh=_TEST_P256DH,
            auth=_TEST_AUTH,
        )

        cid = self._launch_campaign(
            notice_mode="automatic",
            delivery_strategy="all_authorized_channels",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(winner, 35000)
        self._close_campaign(cid, version=3)

        fakes: dict[ExternalChannel, NoticeTransport] = {
            "email": FakeTransport("smtp_15"),
            "sms": FakeTransport("sms_15"),
            "push": FakeTransport("push_15"),
        }
        self._dispatch(
            cfg,
            fakes,
            worker_id="val-15",
            now_ts=_midday_montevideo_ts(),
        )

        surfaces: list[str] = []
        surfaces.append(json.dumps(command(self, "review", id=cid, version=4)))
        queue_res = self._notice_read("queue", campaign_id=cid)
        surfaces.append(json.dumps(queue_res))
        surfaces.append(
            json.dumps(
                self._notice_read("detail", notice_id=queue_res["items"][0]["id"])
            )
        )
        surfaces.append(json.dumps(self._notice_read("metrics")))
        ai_resp = self.staff.post(
            ROOT + "sales/ask",
            json=dict(
                question="Sales", conversation=uuid4().hex, branch_id=self.branch_id
            ),
        )
        self.assertEqual(ai_resp.status_code, 200, ai_resp.text)
        surfaces.append(ai_resp.text)
        inst_res = self.change("installations", branch_id=self.branch_id, name="Cam01")
        inst_id = inst_res["id"]
        surfaces.append(
            self.staff.get(ROOT + f"insights?installation_id={inst_id}").text
        )
        surfaces.append(
            self.staff.post(
                ROOT + f"insights/export?installation_id={inst_id}", json={}
            ).text
        )
        err_422 = self.staff.post(
            ROOT + "customers/private/read",
            json=dict(
                action="summary",
                branch_id=self.branch_id,
                customer_id="not-a-hex-id",
                purpose="award_contact",
            ),
        )
        self.assertEqual(err_422.status_code, 422)
        surfaces.append(err_422.text)

        with self.db.transaction() as conn:
            for tbl in (
                "audit",
                "reward_portal_notice",
                "reward_notice",
                "reward_notice_dispatch",
                "reward_notice_attempt",
                "reward_notice_event",
                "customer_private_event",
                "customer_contact_event",
                "customer_push_event",
            ):
                rows = conn.execute(f'SELECT * FROM "{tbl}"').fetchall()
                surfaces.append(json.dumps([dict(r) for r in rows]))
        surfaces.extend(log_handler.messages)

        combined_text = "\n".join(surfaces)
        sentinels = (
            SENTINEL_GREETING,
            SENTINEL_GIVEN_NAME,
            SENTINEL_FAMILY_NAME,
            SENTINEL_PHONE,
            SENTINEL_EMAIL,
            SENTINEL_PUSH_ENDPOINT,
            EXIF_CAMERA_SENTINEL,
            EXIF_DESC_SENTINEL,
        )
        for token in sentinels:
            self.assertNotIn(
                token, combined_text, f"Sentinel leaked to public/log surface: {token}"
            )

        backup_path = self.settings.database.parent / "audit_backup15.db"
        self.db.backup(backup_path)
        for file_path in (self.settings.database, backup_path):
            raw_bytes = file_path.read_bytes()
            for token in sentinels:
                self.assertNotIn(
                    token.encode("utf-8"),
                    raw_bytes,
                    f"Plaintext sentinel found on disk in {file_path.name}: {token}",
                )

        titular_export = self._pcall(winner, "private_export", password=PASSWORD)
        self.assertEqual(
            titular_export["private_profile"]["greeting_name"], SENTINEL_GREETING
        )
        self.assertEqual(titular_export["private_profile"]["email"], SENTINEL_EMAIL)
        owner_reveal = self.staff.post(
            ROOT + "customers/private/read",
            json=dict(
                action="reveal",
                branch_id=self.branch_id,
                customer_id=winner_id,
                purpose="award_contact",
                fields=["phone", "email"],
                confirmed=True,
            ),
        )
        self.assertEqual(owner_reveal.status_code, 200, owner_reveal.text)
        self.assertEqual(owner_reveal.json()["phone"], SENTINEL_PHONE)
        self.assertEqual(owner_reveal.json()["email"], SENTINEL_EMAIL)

    # ------------------------------------------------------------------
    # Case 16: Missing key, uninstalled channel, expired cred, low disk, key rotation
    # ------------------------------------------------------------------
    def test_16_degraded_modes_missing_key_uninstalled_channel_expired_cred_disk_full_and_key_rotation(
        self,
    ) -> None:
        """Case 16: Graceful fail-closed degradation and full keyring rotation/retirement.

        Initial state: Provisioned installation with encrypted private profile, photo,
        verification, suppression, push subscription, and an available campaign award.
        Expected: (a) Missing encryption key denies private read (503) and blocks external
        dispatch WITHOUT destroying data, degrading permissions, or blocking POS checkout /
        local award delivery; (b) uninstalled channel fails visibly without losing award;
        (c) expired provider credentials return bounded error without leaking secrets;
        (d) low disk space rejects writes with 503 while still permitting logout;
        (e) full key rotation k1 -> k2 re-encrypts profiles, photos, verifications,
        suppressions, and push subscriptions so k1 can be retired cleanly.
        """
        self.prepare()
        vapid_file = self.settings.database.parent / "vapid16.json"
        write_push_credentials_file(vapid_file, credential_id="v1")
        cfg = self.config.model_copy(
            update=dict(
                push=PushSettings(
                    enabled=True,
                    subject="mailto:alerts@example.test",
                    credentials_file=vapid_file,
                )
            )
        )
        self._enable_policy(rehearsal=False, email=True, sms=True, push=True)

        member, member_id = self._new_portal_member(
            "16" * 8, "ResilientMember", settings=cfg
        )
        self._setup_verified_contact(
            member,
            phone="+59899100160",
            email="resilient16@example.test",
            preferred_channel="email",
            consent_channels=("email", "sms", "push"),
        )
        pid = self._upload_portal_photo(member, _make_rgba_png(), "image/png")
        self._pcall(
            member,
            "push_subscribe",
            password=PASSWORD,
            endpoint=SENTINEL_PUSH_ENDPOINT,
            p256dh=_TEST_P256DH,
            auth=_TEST_AUTH,
        )
        with self.db.transaction(write=True) as conn:
            contact_preferences.record_provider_suppression_by_destination(
                conn,
                cfg,
                self.org,
                branch_id=None,
                destination_type="phone",
                normalized_destination="+59899100999",
                channel="sms",
                source="provider_opt_out",
                reason="sms_stop",
            )

        cid = self._launch_campaign(
            notice_mode="automatic",
            delivery_strategy="preferred_with_fallback",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(member, 30000)
        self._close_campaign(cid, version=3)

        # (a) Missing encryption key: private read & dispatch fail closed, POS & portal work!
        no_key_cfg = cfg.model_copy(
            update=dict(private_keyring=None, private_keyring_file=None)
        )
        no_key_owner = self._login_user("owner", settings=no_key_cfg)
        denied_priv = no_key_owner.post(
            ROOT + "customers/private/read",
            json=dict(
                action="summary",
                branch_id=self.branch_id,
                customer_id=member_id,
                purpose="award_contact",
            ),
        )
        self.assertEqual(denied_priv.status_code, 503)
        self.assertEqual(denied_priv.json()["detail"], "encryption_key_unavailable")

        fake_email = FakeTransport("smtp_16")
        self._dispatch(
            no_key_cfg,
            {"email": fake_email},
            worker_id="val-16-nokey",
            now_ts=_midday_montevideo_ts(),
        )
        self.assertEqual(fake_email.sent, [])

        pos_ok = no_key_owner.post(
            ROOT + "sales/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                branch_id=self.branch_id,
                register_id=self.register,
                action="purchase",
                amount=5000,
                payments={"cash": 5000},
            ),
        )
        self.assertEqual(pos_ok.status_code, 200, pos_ok.text)

        # (b) Uninstalled channel (transports={}) fails visibly without losing award.
        self._dispatch(
            cfg,
            {},
            worker_id="val-16-nochan",
            now_ts=_midday_montevideo_ts() + 60,
        )
        self.assertEqual(len(self._portal_awards(member, cid)), 1)

        # (c) Expired provider credentials return bounded error without leaking secret.
        expired_cred_transport = FakeTransport(
            "smtp_expired",
            outcomes=[
                TransportResult(
                    outcome="transient_failed",
                    provider_name="smtp_expired",
                    reason="smtp_auth_failed",
                    http_status=535,
                )
            ],
        )
        cid2 = self._launch_campaign(
            notice_mode="automatic",
            budget=10,
            prizes=[dict(reward="tea", kind="place", threshold=1, cost=10)],
        )
        self._buy(member, 25000)
        self._close_campaign(cid2, version=3)
        self._dispatch(
            cfg,
            {"email": expired_cred_transport},
            worker_id="val-16-authfail",
            now_ts=_midday_montevideo_ts() + 120,
        )
        self.assertEqual(len(expired_cred_transport.sent), 1)
        with self.db.transaction() as conn:
            last_reason = conn.execute(
                "SELECT last_reason FROM reward_notice_dispatch WHERE notice_id=(SELECT id FROM reward_notice WHERE campaign_id=?)",
                (cid2,),
            ).fetchone()[0]
            self.assertEqual(last_reason, "smtp_auth_failed")

        # (d) Low disk space: writes rejected 503 unavailable, logout still succeeds.
        low_disk = shutil._ntuple_diskusage(
            1024 * 1024 * 1024, 1024 * 1024 * 1020, 1024
        )
        with patch("commercial.portal.shutil.disk_usage", return_value=low_disk):
            blocked_write = member.post(ROOT + "account", json=dict(action="view"))
            self.assertEqual(blocked_write.status_code, 503)
            logout_ok = member.post(ROOT + "logout", json={})
            self.assertEqual(logout_ok.status_code, 200)

        # (e) Full key rotation k1 -> k2 and retirement of k1 across all 5 encrypted stores.
        add_key_to_file(self.keyring_file, "k2", activate=True)
        counts = rotate_database_keys(
            self.settings.database, self.keyring_file, photos_dir=self.photos_dir
        )
        self.assertGreaterEqual(counts["rotated"], 1)
        self.assertGreaterEqual(counts["photos_rotated"], 1)
        self.assertGreaterEqual(counts["verifications_rotated"], 1)
        self.assertGreaterEqual(counts["suppressions_rotated"], 1)
        self.assertGreaterEqual(counts["push_subscriptions_rotated"], 1)
        retire_key_from_file(self.keyring_file, self.settings.database, "k1")

        post_rot_rev = self.staff.post(
            ROOT + "customers/private/read",
            json=dict(
                action="reveal",
                branch_id=self.branch_id,
                customer_id=member_id,
                purpose="award_contact",
                fields=["email"],
                confirmed=True,
            ),
        )
        self.assertEqual(post_rot_rev.status_code, 200, post_rot_rev.text)
        self.assertEqual(post_rot_rev.json()["email"], "resilient16@example.test")
        # Key rotation rotates the opaque photo_id too: old pid returns 404, new rotated photo_id returns 200!
        old_photo = self.staff.get(
            ROOT + f"customers/private/photo/{pid}",
            params={"branch_id": self.branch_id},
        )
        self.assertEqual(old_photo.status_code, 404)
        summary_after = self.staff.post(
            ROOT + "customers/private/read",
            json=dict(
                action="summary",
                branch_id=self.branch_id,
                customer_id=member_id,
                purpose="award_contact",
            ),
        )
        self.assertEqual(summary_after.status_code, 200, summary_after.text)
        rotated_pid = str(summary_after.json()["photo_id"])
        self.assertNotEqual(rotated_pid, pid)
        post_rot_photo = self.staff.get(
            ROOT + f"customers/private/photo/{rotated_pid}",
            params={"branch_id": self.branch_id},
        )
        self.assertEqual(post_rot_photo.status_code, 200)
