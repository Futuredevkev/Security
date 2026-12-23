"""Customer self-service operations with no client-provided account scope."""

import logging
import secrets
import sqlite3
import time
from typing import Annotated, Literal

from pydantic import Field, field_validator

from . import (
    contact_preferences,
    private_photo,
    private_profile,
    push_subscriptions,
    reward_notices,
)
from . import portal_access as access
from .campaign_portal import Participation, decide, wallet
from .contact_preferences import (
    ChannelAwareVerificationSender,
    PortalContactConsentSet,
    PortalContactOptOut,
    PortalContactVerifyConfirm,
    PortalContactVerifyRequest,
    PortalContactView,
    VerificationDelivery,
    VerificationSender,
    VerifyChannel,
)
from .loyalty import Loyalty
from .loyalty_rules import Points, Slug
from .models import Identifier, Input, Password, Settings, Version
from .portal_auth import Auth, Subject, clear_session_codes
from .private_crypto import unlink_encrypted_blob
from .private_photo import (
    PortalPhotoConfirm,
    PortalPhotoDelete,
    PortalPhotoPrepare,
)
from .private_profile import (
    PortalPrivateClear,
    PortalPrivateCommand,
    PortalPrivateConfirm,
    PortalPrivateExport,
    PortalPrivateUpdate,
    PortalPrivateView,
)
from .push_subscriptions import (
    PortalPushConfig,
    PortalPushSubscribe,
    PortalPushSyncDevice,
    PortalPushUnsubscribe,
)
from .reward_notices import PortalRewardNoticeRead, PortalRewardNoticesList
from .service import Refusal, Session
from .store import Row

logger = logging.getLogger(__name__)


class Page(Input):
    """Seek older movements or purchases from the same session."""

    action: Literal["view"]
    movements: Version | None = None
    purchases: Identifier | None = None
    registers: Identifier | None = None


class Proof(Input):
    """Rotate a presentation or revoke a digital spending proof."""

    action: Literal["present", "cancel", "logout"]


class Confirm(Input):
    """Reject unconfirmed enrollment, closure and redemption operations."""

    confirmed: bool

    @field_validator("confirmed")
    @classmethod
    def affirmative(cls, value: bool) -> bool:
        """Require an affirmative action."""
        if not value:
            raise ValueError("Confirmation required")
        return value


class Join(Confirm):
    """Join the displayed version of the current branch program."""

    action: Literal["join"]
    version: Version
    segmentation: bool


class Preferences(Input):
    """Change independent decisions and reject stale customer versions."""

    action: Literal["preferences"]
    language: Literal["en", "es-UY"]
    visits: bool
    segmentation: bool | None
    version: Version
    member_version: Version | None
    birthday_month: int | None = Field(ge=1, le=12)


class Close(Confirm):
    """Suspend access and request a staff review of outstanding benefits."""

    action: Literal["close"]
    password: Password


class Approve(Confirm):
    """Authorize exactly one reward or coupon at one register."""

    action: Literal["authorize"]
    password: Password
    reward_id: Slug
    cost: Points
    register_id: Identifier
    version: Version
    member_version: Version


Command = Annotated[
    Participation
    | Page
    | Proof
    | Join
    | Preferences
    | Close
    | Approve
    | PortalPrivateView
    | PortalPrivateUpdate
    | PortalPrivateClear
    | PortalPrivateExport
    | PortalPrivateConfirm
    | PortalPhotoPrepare
    | PortalPhotoDelete
    | PortalPhotoConfirm
    | PortalContactView
    | PortalContactVerifyRequest
    | PortalContactVerifyConfirm
    | PortalContactConsentSet
    | PortalContactOptOut
    | PortalPushConfig
    | PortalPushSubscribe
    | PortalPushUnsubscribe
    | PortalPushSyncDevice
    | PortalRewardNoticesList
    | PortalRewardNoticeRead,
    Field(discriminator="action"),
]


class Portal:
    """Keep current authorization and all dependent writes in one transaction."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        subject: Subject,
        settings: Settings,
        *,
        session_hash: str = "",
        unlink_photos: list[str] | None = None,
    ):
        self.conn = conn
        self.settings = settings
        self.scope = (subject.org, subject.branch)
        self.customer = subject.customer
        self.subject = subject
        self.session_hash = session_hash
        self.unlink_photos = unlink_photos if unlink_photos is not None else []
        self.loyalty = Loyalty(
            conn, *self.scope, None, int(time.time()), secrets.token_hex(16)
        )

    def _profile(self) -> Row:
        row = self.conn.execute(
            """SELECT c.name,c.language,c.visits,c.version,c.count,c.last,
            b.name AS branch,o.name AS organization,o.timezone FROM customer c
            JOIN branches b ON b.id=c.branch_id JOIN organizations o ON o.id=c.organization_id
            WHERE c.organization_id=? AND c.branch_id=? AND c.id=?""",
            (*self.scope, self.customer),
        ).fetchone()
        return dict(
            row,
            visits=bool(row["visits"]),
            private_profiles=bool(self.settings.private_profiles),
            private_photos=bool(
                self.settings.private_profiles
                and self.settings.private_photos_dir is not None
            ),
            push_enabled=bool(
                self.settings.private_profiles
                and self.settings.push is not None
                and self.settings.push.enabled
            ),
            number=self.subject.number,
            expires=self.subject.expires,
        )

    def _registers(self, after: str | None) -> Row:
        rows = self.conn.execute(
            """SELECT r.id,r.name FROM registers r
            WHERE r.organization_id=? AND r.branch_id=? AND r.id>?
            AND EXISTS(SELECT 1 FROM sales_shift s WHERE s.register_id=r.id AND s.closed IS NULL)
            ORDER BY r.id LIMIT 26""",
            (*self.scope, after or ""),
        ).fetchall()
        return dict(
            items=[dict(r) for r in rows[:25]],
            next=rows[24][0] if len(rows) > 25 else None,
        )

    def _purchases(self, member: str, before: str | None) -> Row:
        cursor = 2**63 - 1
        if before:
            previous = self.conn.execute(
                """SELECT seq FROM sales_entry WHERE organization_id=? AND branch_id=?
                 AND member_id=? AND action='purchase' AND id=?""",
                (*self.scope, member, before),
            ).fetchone()
            if not previous:
                raise Refusal(409, "conflict")
            cursor = previous[0]
        rows = self.conn.execute(
            """SELECT id,ts,currency,amount,refunded FROM sales_entry
            WHERE organization_id=? AND branch_id=? AND member_id=? AND seq<? AND action='purchase'
            ORDER BY seq DESC LIMIT 26""",
            (*self.scope, member, cursor),
        ).fetchall()
        return dict(
            items=[dict(r) for r in rows[:25]],
            next=rows[24][0] if len(rows) > 25 else None,
        )

    def _view(self, page: Page) -> Row:
        program = self.loyalty.program()
        result: Row = dict(
            as_of=self.loyalty.now,
            profile=self._profile(),
            program=None,
            account=None,
            unread_reward_notices=reward_notices.portal_unread_count(
                self.conn, *self.scope, self.customer
            ),
        )
        if not program["version"]:
            return result
        config = program["config"]
        result["program"] = dict(
            version=program["version"],
            currency=program["currency"],
            timezone=program["timezone"],
            **{
                k: config[k]
                for k in (
                    "name",
                    "points",
                    "unit",
                    "expiry_days",
                    "visit_points",
                    "tiers",
                )
            },
        )
        account = self.loyalty.account(self.customer, page.movements)
        if not account:
            return result
        result["account"] = {
            k: account[k]
            for k in (
                "version",
                "available",
                "debt",
                "held",
                "pending",
                "tier",
                "segmentation",
                "birthday_month",
                "next_expiry",
                "next_tier",
            )
        }
        result["account"]["rewards"] = [
            dict(
                id=r["id"],
                name=r["name"],
                kind=r["kind"],
                cost=r["cost"],
                days=r["days"],
                eligible=bool(
                    not account["held"]
                    and r["stock"] > 0
                    and r["tier"] in (None, account["tier"])
                    and account["available"] >= r["cost"]
                ),
            )
            for r in account["rewards"]
        ]
        result["account"]["coupons"] = [
            {k: c[k] for k in ("id", "name", "expires")} for c in account["coupons"]
        ]
        result["account"]["movements"] = [
            {k: m[k] for k in ("seq", "ts", "kind", "points")}
            for m in account["movements"]
        ]
        result["account"]["next"] = account.get("next")
        result["account"]["purchases"] = self._purchases(
            account["member_id"], page.purchases
        )
        result["campaigns"] = wallet(self.loyalty, self.customer, account)
        result["account"]["registers"] = self._registers(page.registers)
        return result

    def _preferences(self, body: Preferences) -> None:
        profile = self._profile()
        account = self.loyalty.account(self.customer)
        if (
            profile["version"] != body.version
            or body.member_version != account.get("version")
            or bool(account) != (body.segmentation is not None)
            or (not account and body.birthday_month is not None)
        ):
            raise Refusal(409, "stale_version")
        if (
            body.segmentation is not None
            and body.segmentation != account["segmentation"]
        ):
            self.loyalty.segment(self.customer, body.segmentation)
            access.log(
                self.conn, self.customer, "segment", "segment-v1", body.segmentation
            )
        if account and account["birthday_month"] != body.birthday_month:
            self.loyalty.birthday(self.customer, body.birthday_month)
            access.log(
                self.conn,
                self.customer,
                "birthday",
                "birthday-v1",
                body.birthday_month is not None,
            )
        if profile["visits"] != body.visits:
            access.log(self.conn, self.customer, "consent", "visits-v1", body.visits)
        self.conn.execute(
            "UPDATE customer SET language=?,visits=?,version=version+1 WHERE id=?",
            (body.language, body.visits, self.customer),
        )
        access.log(self.conn, self.customer, "preferences")

    def _authorize(self, body: Approve) -> Row:
        account = self.loyalty.account(self.customer)
        if (
            not account
            or account["held"]
            or account["version"] != body.member_version
            or self.loyalty.program()["version"] != body.version
        ):
            raise Refusal(409, "stale_version")
        if body.cost:
            eligible = any(
                r["id"] == body.reward_id
                and r["cost"] == body.cost
                and r["stock"] > 0
                and r["tier"] in (None, account["tier"])
                and account["available"] >= body.cost
                for r in account["rewards"]
            )
        else:
            eligible = any(
                c["id"] == body.reward_id and c["expires"] > time.time()
                for c in account["coupons"]
            )
        shift = self.conn.execute(
            """SELECT id FROM sales_shift WHERE organization_id=?
            AND branch_id=? AND register_id=? AND closed IS NULL""",
            (*self.scope, body.register_id),
        ).fetchone()
        if not eligible or not shift:
            raise Refusal(409, "conflict")
        code = access.issue(
            self.conn,
            *self.scope,
            self.customer,
            "authorize",
            body.reward_id,
            body.cost,
            body.register_id,
            body.version,
            shift["id"],
        )
        access.log(self.conn, self.customer, "authorize")
        return dict(code=code)

    def perform(self, body: Command) -> Row:
        """Apply one command for the current registration."""
        if body.action == "logout":
            clear_session_codes(self.conn, self.customer)
            self.conn.execute(
                "DELETE FROM customer_private_photo_grant WHERE customer_id=? AND actor_kind='titular'",
                (self.customer,),
            )
            self.conn.execute(
                "DELETE FROM customer_contact_challenge WHERE customer_id=? AND status='pending'",
                (self.customer,),
            )
            push_subscriptions.revoke_for_session_in_tx(
                self.conn, *self.scope, self.customer, self.session_hash
            )
            self.conn.execute(
                "UPDATE portal_account SET session=NULL WHERE customer_id=?",
                (self.customer,),
            )
            access.log(self.conn, self.customer, "logout")
            return {}
        if isinstance(body, Close):
            self.conn.execute(
                "UPDATE customer SET visits=0,digest=NULL,version=version+1 WHERE id=?",
                (self.customer,),
            )
            link = self.conn.execute(
                "SELECT segmentation,birthday_month FROM loyalty_link WHERE customer_id=?",
                (self.customer,),
            ).fetchone()
            if link and link[1]:
                self.loyalty.birthday(self.customer, None)
                access.log(self.conn, self.customer, "birthday", "birthday-v1", False)
            if link and link[0]:
                self.loyalty.segment(self.customer, False)
            self.conn.execute(
                "INSERT INTO portal_request VALUES(?,?,?,unixepoch())",
                (self.customer, *self.scope),
            )
            self.conn.execute(
                "DELETE FROM portal_code WHERE customer_id=?", (self.customer,)
            )
            self.conn.execute(
                "DELETE FROM portal_account WHERE customer_id=?", (self.customer,)
            )
            private_profile.purge_on_close(
                self.conn,
                *self.scope,
                self.customer,
                actor_kind="titular",
                actor_id=None,
            )
            purged_photo = private_photo.purge_on_close(
                self.conn,
                *self.scope,
                self.customer,
                actor_kind="titular",
                actor_id=None,
            )
            if purged_photo:
                self.unlink_photos.append(purged_photo)
            contact_preferences.purge_on_close(
                self.conn,
                *self.scope,
                self.customer,
                actor_kind="titular",
                actor_id=None,
            )
            access.log(self.conn, self.customer, "consent", "visits-v1", False)
            access.log(self.conn, self.customer, "close", "portal-v1", False)
            return {}
        frozen = bool(
            self.conn.execute(
                "SELECT 1 FROM sales_freeze WHERE organization_id=?",
                (self.subject.org,),
            ).fetchone()
        )
        if isinstance(
            body,
            (
                PortalPrivateView,
                PortalPrivateUpdate,
                PortalPrivateClear,
                PortalPrivateExport,
                PortalPrivateConfirm,
            ),
        ):
            private_cmd: PortalPrivateCommand = body
            return private_profile.execute_portal(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                private_cmd,
                frozen=frozen,
                unlink_photos=self.unlink_photos,
            )
        if isinstance(body, PortalPhotoPrepare):
            return private_photo.prepare_portal(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                self.session_hash,
                body,
                frozen=frozen,
            )
        if isinstance(body, PortalPhotoDelete):
            result, old_photo = private_photo.delete_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                body,
            )
            self.unlink_photos.append(old_photo)
            return result
        if isinstance(body, PortalPhotoConfirm):
            return private_photo.confirm_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                body,
                frozen=frozen,
            )
        if isinstance(body, PortalContactOptOut):
            return contact_preferences.opt_out_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                body,
            )
        if isinstance(body, PortalContactView):
            return contact_preferences.view_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                frozen=frozen,
            )
        if isinstance(body, PortalContactConsentSet):
            return contact_preferences.set_consents_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                body,
                frozen=frozen,
            )
        if isinstance(body, PortalPushUnsubscribe):
            return push_subscriptions.unsubscribe_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                body,
            )
        if isinstance(body, PortalPushSyncDevice):
            return push_subscriptions.sync_device_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                self.session_hash,
                body,
            )
        if isinstance(body, PortalPushConfig):
            return push_subscriptions.push_config_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                self.session_hash,
                frozen=frozen,
            )
        if isinstance(body, PortalPushSubscribe):
            return push_subscriptions.subscribe_portal_in_tx(
                self.conn,
                self.settings,
                *self.scope,
                self.customer,
                self.session_hash,
                body,
                frozen=frozen,
            )
        if frozen:
            raise Refusal(503, "unavailable")
        if isinstance(body, PortalRewardNoticesList):
            return reward_notices.portal_list_notices_in_tx(
                self.conn,
                *self.scope,
                self.customer,
                before=body.before,
                held=self.loyalty.held,
            )
        if isinstance(body, PortalRewardNoticeRead):
            return reward_notices.portal_mark_read_in_tx(
                self.conn,
                *self.scope,
                self.customer,
                body.notice_id,
            )
        if isinstance(body, Participation):
            return decide(self.loyalty, self.customer, body)
        if isinstance(body, Page):
            return self._view(body)
        if isinstance(body, Approve):
            return self._authorize(body)
        if isinstance(body, Join):
            if self.loyalty.program()["version"] != body.version:
                raise Refusal(409, "stale_version")
            self.loyalty.join(self.customer, segmentation=body.segmentation)
            access.log(self.conn, self.customer, "join", "loyalty-v1", True)
            access.log(
                self.conn, self.customer, "segment", "segment-v1", body.segmentation
            )
        elif isinstance(body, Preferences):
            self._preferences(body)
        elif body.action == "present":
            return dict(
                code=access.issue(self.conn, *self.scope, self.customer, "present")
            )
        else:
            clear_session_codes(self.conn, self.customer)
        return {}


def _sender_supports_channel(
    sender: VerificationSender | None, channel: VerifyChannel
) -> bool:
    if sender is None:
        return False
    if isinstance(sender, ChannelAwareVerificationSender):
        return sender.supports_channel(channel)
    return True


def execute(
    auth: Auth,
    session: Session,
    body: Command,
    *,
    verification_sender: VerificationSender | None = None,
) -> Row:
    """Recheck the same session after expensive password work outside the lock."""
    if isinstance(
        body,
        (
            Approve,
            Close,
            PortalPrivateUpdate,
            PortalPrivateClear,
            PortalPrivateExport,
            PortalPrivateConfirm,
            PortalPhotoPrepare,
            PortalPhotoDelete,
            PortalPhotoConfirm,
            PortalContactVerifyRequest,
            PortalContactConsentSet,
            PortalContactOptOut,
            PortalPushSubscribe,
        ),
    ):
        auth.recheck(session, body.password)
    session_hash = auth.session_hash(session.token)

    if isinstance(body, PortalContactVerifyRequest):
        pending_delivery: VerificationDelivery | None = None
        channel_supported = _sender_supports_channel(verification_sender, body.channel)
        with auth.db.transaction(write=True) as conn:
            subject = auth.subject(conn, session)
            frozen = bool(
                conn.execute(
                    "SELECT 1 FROM sales_freeze WHERE organization_id=?",
                    (subject.org,),
                ).fetchone()
            )
            result, pending_delivery = (
                contact_preferences.request_verification_portal_in_tx(
                    conn,
                    auth.settings,
                    subject.org,
                    subject.branch,
                    subject.customer,
                    session_hash,
                    body,
                    frozen=frozen,
                    sender_configured=channel_supported,
                )
            )
        if (
            pending_delivery is not None
            and verification_sender is not None
            and channel_supported
        ):
            succeeded = False
            try:
                verification_sender(pending_delivery)
                succeeded = True
            except (OSError, RuntimeError, ValueError):
                logger.warning("Verification delivery failed outside transaction")
            with auth.db.transaction(write=True) as conn:
                contact_preferences.record_challenge_dispatch_result(
                    conn, pending_delivery.challenge_id, succeeded=succeeded
                )
        return result

    if isinstance(body, PortalContactVerifyConfirm):
        confirm_result: Row | None = None
        failure: Refusal | None = None
        with auth.db.transaction(write=True) as conn:
            subject = auth.subject(conn, session)
            frozen = bool(
                conn.execute(
                    "SELECT 1 FROM sales_freeze WHERE organization_id=?",
                    (subject.org,),
                ).fetchone()
            )
            confirm_result, failure = (
                contact_preferences.confirm_verification_portal_in_tx(
                    conn,
                    auth.settings,
                    subject.org,
                    subject.branch,
                    subject.customer,
                    session_hash,
                    body,
                    frozen=frozen,
                )
            )
        if failure is not None:
            raise failure
        assert confirm_result is not None
        return confirm_result

    unlink_photos: list[str] = []
    with auth.db.transaction(write=True) as conn:
        subject = auth.subject(conn, session)
        result = Portal(
            conn,
            subject,
            auth.settings,
            session_hash=session_hash,
            unlink_photos=unlink_photos,
        ).perform(body)
    for photo_id in unlink_photos:
        unlink_encrypted_blob(auth.settings.private_photos_dir, photo_id)
    return result
