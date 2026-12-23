"""Destination verification, versioned contact consents, suppressions, and eligibility."""

import json
import secrets
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import Field, StringConstraints, field_validator, model_validator

from . import push_subscriptions, reward_notice_ops
from .models import Identifier, Input, Password, Settings, Version
from .private_crypto import (
    PURPOSE_PROFILE,
    PURPOSE_VERIFICATION,
    CipherEnvelope,
    DecryptionError,
    KeyUnavailableError,
    PrivateCipher,
    resolve_cipher,
    suppression_mac_input,
    verification_mac_input,
)
from .service import Refusal
from .store import Row

ContactPurpose = Literal[
    "award_available", "award_reminder", "final_rank_no_prize", "promotional"
]
ContactChannel = Literal["portal", "email", "sms", "whatsapp", "push"]
ExternalChannel = Literal["email", "sms", "whatsapp", "push"]
DestinationType = Literal["phone", "email"]
VerifyChannel = Literal["email", "sms", "whatsapp"]
SuppressionChannel = Literal["all", "email", "sms", "whatsapp"]
OptOutChannel = Literal["all", "portal", "email", "sms", "whatsapp", "push"]
ProviderSuppressionSource = Literal[
    "provider_opt_out", "provider_hard_bounce", "provider_complaint"
]
ProviderSuppressionReason = Literal[
    "sms_stop",
    "whatsapp_stop",
    "email_unsubscribe",
    "hard_bounce",
    "spam_complaint",
]
ContactReadPurpose = Literal["award_contact", "customer_request", "rights_export"]
RequestEvidence = Literal[
    "in_person_verified", "written_request", "portal_support_ticket"
]

PURPOSES: tuple[ContactPurpose, ...] = (
    "award_available",
    "award_reminder",
    "final_rank_no_prize",
    "promotional",
)
CHANNELS: tuple[ContactChannel, ...] = ("portal", "email", "sms", "whatsapp", "push")
EXTERNAL_CHANNELS: tuple[ExternalChannel, ...] = ("email", "sms", "whatsapp", "push")
DESTINATION_TYPES: tuple[DestinationType, ...] = ("phone", "email")
NOTICE_VERSIONS: dict[ContactPurpose, str] = {
    "award_available": "notice-award-available-v1",
    "award_reminder": "notice-award-reminder-v1",
    "final_rank_no_prize": "notice-final-rank-v1",
    "promotional": "notice-promotional-v1",
}

CHALLENGE_TTL_SECONDS = 900
CHALLENGE_MAX_ATTEMPTS = 5
CHALLENGE_RESEND_COOLDOWN_SECONDS = 60
CHALLENGE_MAX_PER_HOUR = 5

_SCOPE = "organization_id=? AND branch_id=?"
_CHANNEL_TO_DEST: dict[str, DestinationType] = {
    "email": "email",
    "sms": "phone",
    "whatsapp": "phone",
}


def now() -> int:
    """Return current Unix timestamp in seconds."""
    return int(time.time())


@dataclass(frozen=True)
class VerificationDelivery:
    """Ephemeral in-memory handoff for a verification code outside SQLite locks."""

    challenge_id: str
    organization_id: str
    branch_id: str
    destination_type: DestinationType
    delivery_channel: VerifyChannel
    destination: str
    code: str
    language: str
    expires_ts: int


VerificationSender = Callable[[VerificationDelivery], None]


@runtime_checkable
class ChannelAwareVerificationSender(Protocol):
    """Optional channel capability check for runtime verification dispatchers."""

    def supports_channel(self, channel: VerifyChannel) -> bool:
        """Return True only when this sender is configured for the given channel."""
        ...

    def __call__(self, delivery: VerificationDelivery) -> None:
        """Attempt out-of-transaction delivery for one verification challenge."""
        ...


class MultiChannelVerificationSender:
    """Route portal verification OTPs strictly to configured channel senders."""

    def __init__(self, senders: Mapping[VerifyChannel, VerificationSender]) -> None:
        self._senders: dict[VerifyChannel, VerificationSender] = dict(senders)

    def supports_channel(self, channel: VerifyChannel) -> bool:
        """Advertise only channels whose sender is explicitly configured."""
        sender = self._senders.get(channel)
        if sender is None:
            return False
        if isinstance(sender, ChannelAwareVerificationSender):
            return sender.supports_channel(channel)
        return True

    def __call__(self, delivery: VerificationDelivery) -> None:
        """Dispatch a single OTP to its exact channel sender or fail closed."""
        sender = self._senders.get(delivery.delivery_channel)
        if sender is None or not self.supports_channel(delivery.delivery_channel):
            raise ValueError("Unsupported verification channel")
        sender(delivery)


@dataclass(frozen=True)
class ChannelDecision:
    """Authoritative eligibility decision for one (purpose, channel) pair."""

    purpose: ContactPurpose
    channel: ContactChannel
    external: bool
    eligible: bool
    reason: str
    destination_type: DestinationType | None = None
    destination_version: int = 0
    consent_version: int = 0

    def as_dict(self) -> Row:
        """Return a sanitized JSON-serializable summary of this decision."""
        return {
            "eligible": self.eligible,
            "reason": self.reason,
            "external": self.external,
            "destination_type": self.destination_type,
            "destination_version": self.destination_version,
            "consent_version": self.consent_version,
        }


class ConsentDecisionInput(Input):
    """Single explicit consent grant or revocation for one purpose and channel."""

    purpose: ContactPurpose
    channel: ContactChannel
    granted: bool
    notice_version: str = Field(min_length=1, max_length=64)
    expected_version: int = Field(default=0, ge=0, lt=2**63)

    @model_validator(mode="after")
    def validate_notice_version(self) -> "ConsentDecisionInput":
        """Require the caller to acknowledge the current disclosure version."""
        if self.notice_version != NOTICE_VERSIONS[self.purpose]:
            raise ValueError("Outdated or invalid notice version")
        return self


class PortalContactView(Input):
    """Read the signed-in titular's contact verification, consents, and eligibility."""

    action: Literal["contact_view"]


class PortalContactVerifyRequest(Input):
    """Request a single-use destination verification challenge after re-auth."""

    action: Literal["contact_verify_request"]
    password: Password
    destination_type: DestinationType
    channel: VerifyChannel

    @model_validator(mode="after")
    def validate_channel_pair(self) -> "PortalContactVerifyRequest":
        """Match email with email and phone with SMS or WhatsApp."""
        if self.destination_type == "email" and self.channel != "email":
            raise ValueError("Email verification must use the email channel")
        if self.destination_type == "phone" and self.channel not in ("sms", "whatsapp"):
            raise ValueError("Phone verification must use SMS or WhatsApp")
        return self


class PortalContactVerifyConfirm(Input):
    """Confirm a single-use verification code bound to the current session."""

    action: Literal["contact_verify_confirm"]
    challenge_id: Identifier
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]


class PortalContactConsentSet(Input):
    """Record explicit per-purpose and per-channel consent choices after re-auth."""

    action: Literal["contact_consent_set"]
    password: Password
    decisions: list[ConsentDecisionInput] = Field(min_length=1, max_length=20)
    lift_self_opt_out: bool = False

    @field_validator("decisions")
    @classmethod
    def unique_pairs(
        cls, values: list[ConsentDecisionInput]
    ) -> list[ConsentDecisionInput]:
        """Reject duplicate (purpose, channel) entries in one batch."""
        seen: set[tuple[str, str]] = set()
        for item in values:
            pair = (item.purpose, item.channel)
            if pair in seen:
                raise ValueError("Duplicate consent target")
            seen.add(pair)
        return values


class PortalContactOptOut(Input):
    """Immediately revoke consent and record a self-service channel opt-out."""

    action: Literal["contact_opt_out"]
    password: Password
    channel: OptOutChannel = "all"
    confirmed: Literal[True]


PortalContactCommand = (
    PortalContactView
    | PortalContactVerifyRequest
    | PortalContactVerifyConfirm
    | PortalContactConsentSet
    | PortalContactOptOut
)


class StaffContactHistory(Input):
    """Page through sanitized consent and verification events for one customer."""

    action: Literal["contact_history"]
    branch_id: Identifier
    customer_id: Identifier
    purpose: ContactReadPurpose = "customer_request"
    before: Version | None = None


class StaffContactRecordOptOut(Input):
    """Record a customer-requested opt-out (owners can only restrict, never opt in)."""

    action: Literal["contact_record_opt_out"]
    branch_id: Identifier
    customer_id: Identifier
    channel: OptOutChannel
    request_evidence: RequestEvidence
    confirmed: Literal[True]


class StaffContactRecordProviderSuppression(Input):
    """Record a verified carrier or email provider opt-out, hard bounce, or complaint."""

    action: Literal["contact_record_provider_suppression"]
    branch_id: Identifier
    customer_id: Identifier
    destination_type: DestinationType
    channel: SuppressionChannel
    source: ProviderSuppressionSource
    reason: ProviderSuppressionReason
    provider_ref: (
        Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")] | None
    ) = None
    confirmed: Literal[True]

    @model_validator(mode="after")
    def validate_provider_suppression(
        self,
    ) -> "StaffContactRecordProviderSuppression":
        """Enforce coherent destination, channel, source, and reason combinations."""
        if self.destination_type == "email":
            if self.channel not in ("all", "email"):
                raise ValueError("Email suppression requires email or all channel")
            if self.reason not in (
                "email_unsubscribe",
                "hard_bounce",
                "spam_complaint",
            ):
                raise ValueError("Incompatible email suppression reason")
        else:
            if self.channel not in ("all", "sms", "whatsapp"):
                raise ValueError(
                    "Phone suppression requires sms, whatsapp, or all channel"
                )
            if self.reason not in ("sms_stop", "whatsapp_stop", "spam_complaint"):
                raise ValueError("Incompatible phone suppression reason")
            if self.reason == "sms_stop" and self.channel == "whatsapp":
                raise ValueError("SMS stop cannot target whatsapp exclusively")
            if self.reason == "whatsapp_stop" and self.channel == "sms":
                raise ValueError("WhatsApp stop cannot target sms exclusively")
        return self


def _code_mac_input(
    challenge_id: str,
    org: str,
    branch: str,
    customer_id: str,
    destination_type: DestinationType,
    destination_version: int,
    code: str,
) -> bytes:
    return json.dumps(
        [
            "verify-code-v1",
            challenge_id,
            org,
            branch,
            customer_id,
            destination_type,
            destination_version,
            code,
        ],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def _log_contact_event(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    ts: int,
    *,
    action: str,
    actor_kind: Literal["titular", "owner", "staff", "provider", "system"],
    actor_id: str | None,
    destination_type: DestinationType | None = None,
    destination_version: int | None = None,
    channel: str | None = None,
    reason: str | None = None,
    evidence_ref: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO customer_contact_event
           (organization_id, branch_id, customer_id, ts,
            destination_type, destination_version, channel,
            action, actor_kind, actor_id, reason, evidence_ref)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            org,
            branch,
            customer_id,
            ts,
            destination_type,
            destination_version,
            channel,
            action,
            actor_kind,
            actor_id,
            reason,
            evidence_ref,
        ),
    )


def _log_consent_event(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    ts: int,
    *,
    purpose: ContactPurpose,
    channel: ContactChannel,
    notice_version: str,
    consent_version: int,
    action: Literal["grant", "revoke", "opt_out", "restore_flag"],
    decision: int | None,
    actor_kind: Literal["titular", "owner", "staff", "provider", "system"],
    actor_id: str | None,
    source: str,
    reason: str,
    evidence_ref: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO customer_contact_consent_event
           (organization_id, branch_id, customer_id, ts,
            purpose, channel, notice_version, consent_version,
            action, decision, actor_kind, actor_id, source, reason, evidence_ref)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            org,
            branch,
            customer_id,
            ts,
            purpose,
            channel,
            notice_version,
            consent_version,
            action,
            decision,
            actor_kind,
            actor_id,
            source,
            reason,
            evidence_ref,
        ),
    )


def _profile_row(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> sqlite3.Row | None:
    row = conn.execute(
        f"""SELECT organization_id, branch_id, customer_id, profile_ref,
                   enc_version, key_id, nonce, ciphertext, version,
                   phone_version, email_version, has_phone, has_email,
                   whatsapp_available, preferred_channel,
                   revalidation_required, assisted_pending
            FROM customer_private_profile
            WHERE {_SCOPE} AND customer_id=?""",
        (org, branch, customer_id),
    ).fetchone()
    return row if isinstance(row, sqlite3.Row) else None


def _decrypt_profile(cipher: PrivateCipher, row: sqlite3.Row) -> dict[str, object]:
    envelope = CipherEnvelope(
        enc_version=int(row["enc_version"]),
        key_id=str(row["key_id"]),
        nonce=bytes(row["nonce"]),
        ciphertext=bytes(row["ciphertext"]),
    )
    return cipher.decrypt_json(
        envelope,
        org_id=str(row["organization_id"]),
        branch_id=str(row["branch_id"]),
        customer_id=str(row["customer_id"]),
        record_type="profile",
        purpose=PURPOSE_PROFILE,
    )


def _active_suppressions_for_dest(
    conn: sqlite3.Connection,
    cipher: PrivateCipher,
    org: str,
    branch: str,
    destination_type: DestinationType,
    normalized_destination: str,
) -> list[Row]:
    mac_data = suppression_mac_input(org, destination_type, normalized_destination)
    digests = [
        cipher.mac_hex(mac_data, purpose=PURPOSE_VERIFICATION, key_id=kid)[1]
        for kid in cipher.key_ids()
    ]
    if not digests:
        return []
    marks = ",".join("?" for _ in digests)
    rows = conn.execute(
        f"""SELECT id, branch_id, channel, source, reason, provider_ref, created_ts
            FROM customer_contact_suppression
            WHERE organization_id=? AND destination_type=? AND active=1
              AND dest_hmac IN ({marks})
              AND (branch_id IS NULL OR branch_id=?)
            ORDER BY created_ts DESC""",
        (org, destination_type, *digests, branch),
    ).fetchall()
    return [
        {
            "channel": str(row["channel"]),
            "source": str(row["source"]),
            "reason": str(row["reason"]),
            "provider_managed": str(row["source"]).startswith("provider_"),
            "branch_scoped": row["branch_id"] is not None,
            "created_ts": int(row["created_ts"]),
        }
        for row in rows
    ]


def _insert_suppression_in_tx(
    conn: sqlite3.Connection,
    cipher: PrivateCipher,
    org: str,
    branch_id: str | None,
    *,
    destination_type: DestinationType,
    normalized_destination: str,
    channel: SuppressionChannel,
    source: str,
    reason: str,
    provider_ref: str | None = None,
    ts: int | None = None,
) -> str:
    stamp = now() if ts is None else ts
    mac_data = suppression_mac_input(org, destination_type, normalized_destination)
    digests = [
        cipher.mac_hex(mac_data, purpose=PURPOSE_VERIFICATION, key_id=kid)[1]
        for kid in cipher.key_ids()
    ]
    marks = ",".join("?" for _ in digests)
    existing = conn.execute(
        f"""SELECT id FROM customer_contact_suppression
            WHERE organization_id=? AND destination_type=? AND channel=?
              AND source=? AND reason=? AND active=1
              AND dest_hmac IN ({marks})
              AND ((branch_id IS NULL AND ? IS NULL) OR branch_id=?)
            LIMIT 1""",
        (
            org,
            destination_type,
            channel,
            source,
            reason,
            *digests,
            branch_id,
            branch_id,
        ),
    ).fetchone()
    if existing:
        return str(existing["id"])
    sup_id = secrets.token_hex(16)
    key_id, digest = cipher.mac_hex(mac_data, purpose=PURPOSE_VERIFICATION)
    envelope = cipher.encrypt_json(
        {"destination": normalized_destination},
        org_id=org,
        branch_id=branch_id or "",
        customer_id=sup_id,
        record_type="suppression",
        purpose=PURPOSE_VERIFICATION,
        key_id=key_id,
    )
    conn.execute(
        """INSERT INTO customer_contact_suppression (
               id, organization_id, branch_id, destination_type, channel,
               enc_version, key_id, dest_hmac, nonce, ciphertext,
               source, reason, provider_ref, active, created_ts, updated_ts,
               lifted_ts, lifted_by_actor_kind
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, NULL, NULL)""",
        (
            sup_id,
            org,
            branch_id,
            destination_type,
            channel,
            envelope.enc_version,
            envelope.key_id,
            digest,
            envelope.nonce,
            envelope.ciphertext,
            source,
            reason,
            provider_ref,
            stamp,
            stamp,
        ),
    )
    return sup_id


def record_provider_suppression_by_destination(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    *,
    branch_id: str | None,
    destination_type: DestinationType,
    normalized_destination: str,
    channel: SuppressionChannel,
    source: ProviderSuppressionSource,
    reason: ProviderSuppressionReason,
    provider_ref: str | None = None,
    ts: int | None = None,
) -> str:
    """Record an encrypted provider opt-out, hard bounce, or complaint by destination."""
    try:
        cipher = resolve_cipher(settings)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None
    return _insert_suppression_in_tx(
        conn,
        cipher,
        org,
        branch_id,
        destination_type=destination_type,
        normalized_destination=normalized_destination,
        channel=channel,
        source=source,
        reason=reason,
        provider_ref=provider_ref,
        ts=ts,
    )


def apply_provider_opt_out_by_destination_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    *,
    destination_type: DestinationType,
    normalized_destination: str,
    channel: Literal["email", "sms", "whatsapp"],
    reason: ProviderSuppressionReason,
    provider_ref: str | None = None,
    ts: int | None = None,
) -> Row:
    """Record org-wide provider opt-out, revoke matching consents, and cancel queued notices."""
    stamp = now() if ts is None else ts
    try:
        cipher = resolve_cipher(settings)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None
    sup_id = _insert_suppression_in_tx(
        conn,
        cipher,
        org,
        None,
        destination_type=destination_type,
        normalized_destination=normalized_destination,
        channel=channel,
        source="provider_opt_out",
        reason=reason,
        provider_ref=provider_ref,
        ts=stamp,
    )
    rows = conn.execute(
        """SELECT branch_id, customer_id, destination_version, key_id, dest_hmac
           FROM customer_contact_verification
           WHERE organization_id=? AND destination_type=? AND revoked_ts IS NULL""",
        (org, destination_type),
    ).fetchall()
    matched_customers = 0
    revoked_consents = 0
    cancelled_dispatches = 0
    for row in rows:
        branch_id = str(row["branch_id"])
        customer_id = str(row["customer_id"])
        dest_ver = int(row["destination_version"])
        key_id = str(row["key_id"])
        expected_hmac = str(row["dest_hmac"])
        mac_data = verification_mac_input(
            org,
            branch_id,
            customer_id,
            destination_type,
            dest_ver,
            normalized_destination,
        )
        try:
            is_match = cipher.verify_mac(
                mac_data, expected_hmac, purpose=PURPOSE_VERIFICATION, key_id=key_id
            )
        except KeyUnavailableError:
            continue
        if not is_match:
            continue
        matched_customers += 1
        revoked_consents += _revoke_all_consents_in_tx(
            conn,
            org,
            branch_id,
            customer_id,
            actor_kind="provider",
            actor_id=None,
            source="provider_webhook",
            reason=reason,
            channel_filter=channel,
            action="opt_out",
            evidence_ref=provider_ref,
            ts=stamp,
        )
        _log_contact_event(
            conn,
            org,
            branch_id,
            customer_id,
            stamp,
            destination_type=destination_type,
            destination_version=dest_ver,
            channel=channel,
            action="opt_out_recorded",
            actor_kind="provider",
            actor_id=None,
            reason=reason,
            evidence_ref=provider_ref,
        )
        cancelled_dispatches += reward_notice_ops.cancel_for_customer_in_tx(
            conn,
            org,
            branch_id,
            customer_id,
            channels=(channel,),
            reason="provider_suppressed",
            actor_kind="provider",
            actor_id=None,
            ts=stamp,
        )
    return {
        "suppression_id": sup_id,
        "channel": channel,
        "reason": reason,
        "matched_customers": matched_customers,
        "revoked_consents": revoked_consents,
        "cancelled_dispatches": cancelled_dispatches,
    }


def lift_provider_suppression(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    *,
    destination_type: DestinationType,
    normalized_destination: str,
    channel: SuppressionChannel,
    ts: int | None = None,
) -> int:
    """Lift a provider suppression strictly on verified system/provider re-opt-in."""
    try:
        cipher = resolve_cipher(settings)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None
    stamp = now() if ts is None else ts
    mac_data = suppression_mac_input(org, destination_type, normalized_destination)
    digests = [
        cipher.mac_hex(mac_data, purpose=PURPOSE_VERIFICATION, key_id=kid)[1]
        for kid in cipher.key_ids()
    ]
    marks = ",".join("?" for _ in digests)
    cur = conn.execute(
        f"""UPDATE customer_contact_suppression
            SET active=0, lifted_ts=?, lifted_by_actor_kind='system', updated_ts=?
            WHERE organization_id=? AND destination_type=? AND active=1
              AND source IN ('provider_opt_out','provider_hard_bounce','provider_complaint')
              AND (channel=? OR (? = 'all'))
              AND dest_hmac IN ({marks})""",
        (stamp, stamp, org, destination_type, channel, channel, *digests),
    )
    return cur.rowcount


def _lift_self_suppressions_in_tx(
    conn: sqlite3.Connection,
    cipher: PrivateCipher,
    org: str,
    branch: str,
    customer_id: str,
    *,
    destination_type: DestinationType,
    normalized_destination: str,
    channel: ExternalChannel,
    ts: int,
) -> int:
    """Lift only non-provider suppressions when the authenticated titular explicitly re-opts in."""
    if channel == "push":
        return 0
    mac_data = suppression_mac_input(org, destination_type, normalized_destination)
    digests = [
        cipher.mac_hex(mac_data, purpose=PURPOSE_VERIFICATION, key_id=kid)[1]
        for kid in cipher.key_ids()
    ]
    marks = ",".join("?" for _ in digests)
    cur = conn.execute(
        f"""UPDATE customer_contact_suppression
            SET active=0, lifted_ts=?, lifted_by_actor_kind='titular', updated_ts=?
            WHERE organization_id=? AND destination_type=? AND active=1
              AND source IN ('titular_portal','owner_recorded_opt_out')
              AND (channel=? OR channel='all')
              AND (branch_id IS NULL OR branch_id=?)
              AND dest_hmac IN ({marks})""",
        (ts, ts, org, destination_type, channel, branch, *digests),
    )
    if cur.rowcount > 0:
        _log_contact_event(
            conn,
            org,
            branch,
            customer_id,
            ts,
            destination_type=destination_type,
            channel=channel,
            action="suppression_lifted",
            actor_kind="titular",
            actor_id=None,
            reason="self_service",
        )
    return cur.rowcount


def invalidate_destination_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    destination_type: DestinationType,
    destination_version: int,
    actor_kind: Literal["titular", "owner"],
    actor_id: str | None,
    reason: Literal["destination_changed"] = "destination_changed",
    ts: int | None = None,
) -> None:
    """Revoke prior verification and cancel pending challenges when a contact changes."""
    stamp = now() if ts is None else ts
    cancelled = conn.execute(
        f"""UPDATE customer_contact_challenge
            SET status='cancelled', updated_ts=?
            WHERE {_SCOPE} AND customer_id=? AND destination_type=? AND status='pending'""",
        (stamp, org, branch, customer_id, destination_type),
    ).rowcount
    revoked = conn.execute(
        f"""UPDATE customer_contact_verification
            SET revoked_ts=?, revoked_reason=?, updated_ts=?
            WHERE {_SCOPE} AND customer_id=? AND destination_type=? AND revoked_ts IS NULL""",
        (stamp, reason, stamp, org, branch, customer_id, destination_type),
    ).rowcount
    if cancelled or revoked:
        _log_contact_event(
            conn,
            org,
            branch,
            customer_id,
            stamp,
            destination_type=destination_type,
            destination_version=destination_version,
            action="verification_invalidated",
            actor_kind=actor_kind,
            actor_id=actor_id,
            reason=reason,
        )
    affected_channels: tuple[ExternalChannel, ...] = (
        ("sms", "whatsapp") if destination_type == "phone" else ("email",)
    )
    reward_notice_ops.cancel_for_customer_in_tx(
        conn,
        org,
        branch,
        customer_id,
        channels=affected_channels,
        reason=reason,
        actor_kind=actor_kind,
        actor_id=actor_id,
        ts=stamp,
    )


def _revoke_all_consents_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    actor_kind: Literal["titular", "owner", "staff", "provider", "system"],
    actor_id: str | None,
    source: str,
    reason: str,
    channel_filter: OptOutChannel = "all",
    action: Literal["revoke", "opt_out"] = "revoke",
    evidence_ref: str | None = None,
    ts: int,
) -> int:
    if channel_filter == "all":
        rows = conn.execute(
            f"""SELECT purpose, channel, notice_version, version
                FROM customer_contact_consent
                WHERE {_SCOPE} AND customer_id=? AND granted=1""",
            (org, branch, customer_id),
        ).fetchall()
    else:
        rows = conn.execute(
            f"""SELECT purpose, channel, notice_version, version
                FROM customer_contact_consent
                WHERE {_SCOPE} AND customer_id=? AND channel=? AND granted=1""",
            (org, branch, customer_id, channel_filter),
        ).fetchall()
    revoked = 0
    for row in rows:
        next_ver = int(row["version"]) + 1
        purpose = str(row["purpose"])
        channel = str(row["channel"])
        notice_version = str(row["notice_version"])
        conn.execute(
            f"""UPDATE customer_contact_consent
                SET granted=0, version=?, revalidation_required=0, source=?, updated_ts=?
                WHERE {_SCOPE} AND customer_id=? AND purpose=? AND channel=?""",
            (next_ver, source, ts, org, branch, customer_id, purpose, channel),
        )
        _log_consent_event(
            conn,
            org,
            branch,
            customer_id,
            ts,
            purpose=purpose,  # type: ignore[arg-type]
            channel=channel,  # type: ignore[arg-type]
            notice_version=notice_version,
            consent_version=next_ver,
            action=action,
            decision=0,
            actor_kind=actor_kind,
            actor_id=actor_id,
            source=source,
            reason=reason,
            evidence_ref=evidence_ref,
        )
        revoked += 1
    return revoked


def purge_on_clear(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    actor_kind: Literal["titular", "owner"],
    actor_id: str | None,
    ts: int | None = None,
) -> None:
    """Clear challenges, verifications, and granted consents when a private profile clears."""
    stamp = now() if ts is None else ts
    challenges = conn.execute(
        f"DELETE FROM customer_contact_challenge WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    ).rowcount
    verifications = conn.execute(
        f"DELETE FROM customer_contact_verification WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    ).rowcount
    revoked = _revoke_all_consents_in_tx(
        conn,
        org,
        branch,
        customer_id,
        actor_kind=actor_kind,
        actor_id=actor_id,
        source="profile_clear",
        reason="profile_cleared",
        ts=stamp,
    )
    if challenges or verifications or revoked:
        _log_contact_event(
            conn,
            org,
            branch,
            customer_id,
            stamp,
            action="purge_clear",
            actor_kind=actor_kind,
            actor_id=actor_id,
            reason="profile_cleared",
        )
    reward_notice_ops.cancel_for_customer_in_tx(
        conn,
        org,
        branch,
        customer_id,
        reason="profile_cleared",
        actor_kind=actor_kind,
        actor_id=actor_id,
        ts=stamp,
    )
    push_subscriptions.revoke_all_for_customer_in_tx(
        conn,
        org,
        branch,
        customer_id,
        action="purge_clear",
        reason="profile_cleared",
        actor_kind=actor_kind,
        actor_id=actor_id,
        cancel_dispatches=False,
        ts=stamp,
    )


def purge_on_close(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    actor_kind: Literal["titular", "owner", "staff"],
    actor_id: str | None,
    ts: int | None = None,
) -> None:
    """Immediately purge challenges and verifications and revoke consents on customer close."""
    stamp = now() if ts is None else ts
    challenges = conn.execute(
        f"DELETE FROM customer_contact_challenge WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    ).rowcount
    verifications = conn.execute(
        f"DELETE FROM customer_contact_verification WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    ).rowcount
    revoked = _revoke_all_consents_in_tx(
        conn,
        org,
        branch,
        customer_id,
        actor_kind=actor_kind,
        actor_id=actor_id,
        source="closure",
        reason="closure",
        ts=stamp,
    )
    if challenges or verifications or revoked:
        _log_contact_event(
            conn,
            org,
            branch,
            customer_id,
            stamp,
            action="purge_close",
            actor_kind=actor_kind,
            actor_id=actor_id,
            reason="closure",
        )
    reward_notice_ops.cancel_for_customer_in_tx(
        conn,
        org,
        branch,
        customer_id,
        reason="customer_closed",
        actor_kind="owner" if actor_kind == "owner" else "system",
        actor_id=actor_id if actor_kind == "owner" else None,
        ts=stamp,
        cancel_portal_notices=True,
    )
    push_subscriptions.revoke_all_for_customer_in_tx(
        conn,
        org,
        branch,
        customer_id,
        action="purge_close",
        reason="closure",
        actor_kind=actor_kind,
        actor_id=actor_id,
        cancel_dispatches=False,
        ts=stamp,
    )


def _verification_state(
    conn: sqlite3.Connection,
    cipher: PrivateCipher | None,
    org: str,
    branch: str,
    customer_id: str,
    profile_row: sqlite3.Row | None,
    payload: dict[str, object] | None,
    *,
    include_pending_challenge: bool = False,
    ts: int | None = None,
) -> dict[DestinationType, Row]:
    stamp = now() if ts is None else ts
    rows = {
        str(row["destination_type"]): row
        for row in conn.execute(
            f"""SELECT destination_type, destination_version, key_id, dest_hmac,
                       method, verified_ts, revalidation_required, revoked_ts
                FROM customer_contact_verification
                WHERE {_SCOPE} AND customer_id=?""",
            (org, branch, customer_id),
        ).fetchall()
    }
    pending_by_type: dict[str, Row] = {}
    if include_pending_challenge:
        for ch in conn.execute(
            f"""SELECT id, destination_type, destination_version, delivery_channel,
                       dispatch_state, attempts, expires_ts
                FROM customer_contact_challenge
                WHERE {_SCOPE} AND customer_id=? AND status='pending' AND expires_ts>?
                ORDER BY created_ts DESC""",
            (org, branch, customer_id, stamp),
        ).fetchall():
            dtype = str(ch["destination_type"])
            if dtype not in pending_by_type:
                pending_by_type[dtype] = {
                    "challenge_id": str(ch["id"]),
                    "destination_version": int(ch["destination_version"]),
                    "channel": str(ch["delivery_channel"]),
                    "expires_ts": int(ch["expires_ts"]),
                    "attempts_remaining": max(
                        0, CHALLENGE_MAX_ATTEMPTS - int(ch["attempts"])
                    ),
                }

    out: dict[DestinationType, Row] = {}
    for dest_key in DESTINATION_TYPES:
        ver_col = "phone_version" if dest_key == "phone" else "email_version"
        has_col = "has_phone" if dest_key == "phone" else "has_email"
        current_version = int(profile_row[ver_col]) if profile_row is not None else 0
        has_dest = bool(profile_row[has_col]) if profile_row is not None else False
        dest_val = payload.get(dest_key) if payload is not None else None
        row = rows.get(dest_key)
        verified = False
        revalidation_required = False
        method: str | None = None
        verified_ts: int | None = None
        key_error = False
        if (
            row is not None
            and row["revoked_ts"] is None
            and has_dest
            and current_version > 0
            and int(row["destination_version"]) == current_version
        ):
            revalidation_required = bool(row["revalidation_required"])
            method = str(row["method"])
            verified_ts = int(row["verified_ts"])
            if isinstance(dest_val, str) and cipher is not None:
                try:
                    mac_ok = cipher.verify_mac(
                        verification_mac_input(
                            org,
                            branch,
                            customer_id,
                            dest_key,
                            current_version,
                            dest_val,
                        ),
                        str(row["dest_hmac"]),
                        purpose=PURPOSE_VERIFICATION,
                        key_id=str(row["key_id"]),
                    )
                except KeyUnavailableError:
                    mac_ok = False
                    key_error = True
                verified = mac_ok and not revalidation_required
            elif cipher is None:
                key_error = True
        entry: Row = {
            "has_destination": has_dest,
            "destination_version": current_version,
            "verified": verified,
            "method": method if (verified or revalidation_required) else None,
            "verified_ts": verified_ts if (verified or revalidation_required) else None,
            "revalidation_required": revalidation_required,
            "key_unavailable": key_error,
        }
        if include_pending_challenge:
            entry["pending_challenge"] = pending_by_type.get(dest_key)
        out[dest_key] = entry
    return out


def _decide_channel(
    purpose: ContactPurpose,
    channel: ContactChannel,
    *,
    settings: Settings,
    customer_active: bool,
    org_frozen: bool,
    has_portal_account: bool,
    profile_row: sqlite3.Row | None,
    verification: dict[DestinationType, Row],
    consents: dict[tuple[str, str], sqlite3.Row],
    suppressions: dict[DestinationType, list[Row]],
    key_unavailable: bool,
    has_push_subscription: bool = False,
    push_version: int = 0,
    push_revalidation_required: bool = False,
    push_key_unavailable: bool = False,
) -> ChannelDecision:
    external = channel != "portal"
    if purpose == "promotional":
        return ChannelDecision(purpose, channel, external, False, "purpose_disabled")
    if external and not settings.private_profiles:
        return ChannelDecision(
            purpose, channel, external, False, "private_profiles_disabled"
        )
    if org_frozen:
        return ChannelDecision(purpose, channel, external, False, "organization_frozen")
    if not customer_active:
        return ChannelDecision(purpose, channel, external, False, "customer_inactive")

    consent_row = consents.get((purpose, channel))
    if channel == "portal":
        if not has_portal_account:
            return ChannelDecision(purpose, channel, False, False, "no_portal_account")
        if consent_row is not None:
            if consent_row["revalidation_required"]:
                return ChannelDecision(
                    purpose, channel, False, False, "revalidation_required"
                )
            if not consent_row["granted"]:
                return ChannelDecision(
                    purpose, channel, False, False, "consent_revoked"
                )
            return ChannelDecision(
                purpose,
                channel,
                False,
                True,
                "eligible",
                consent_version=int(consent_row["version"]),
            )
        if purpose == "award_available":
            return ChannelDecision(
                purpose, channel, False, True, "portal_local_default"
            )
        return ChannelDecision(purpose, channel, False, False, "consent_missing")

    if channel == "push":
        if not has_portal_account:
            return ChannelDecision(purpose, channel, True, False, "no_portal_account")
        if consent_row is None:
            return ChannelDecision(purpose, channel, True, False, "consent_missing")
        if consent_row["revalidation_required"] or push_revalidation_required:
            return ChannelDecision(
                purpose, channel, True, False, "revalidation_required"
            )
        if not consent_row["granted"]:
            return ChannelDecision(purpose, channel, True, False, "consent_revoked")
        if push_key_unavailable:
            return ChannelDecision(
                purpose, channel, True, False, "encryption_key_unavailable"
            )
        if not has_push_subscription:
            return ChannelDecision(purpose, channel, True, False, "push_not_subscribed")
        return ChannelDecision(
            purpose,
            channel,
            True,
            True,
            "eligible",
            destination_version=push_version,
            consent_version=int(consent_row["version"]),
        )

    dest_type = _CHANNEL_TO_DEST[channel]
    if profile_row is None:
        return ChannelDecision(
            purpose, channel, True, False, "no_destination", destination_type=dest_type
        )
    if profile_row["revalidation_required"]:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "revalidation_required",
            destination_type=dest_type,
        )
    if profile_row["assisted_pending"]:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "assisted_pending",
            destination_type=dest_type,
        )
    has_col = "has_phone" if dest_type == "phone" else "has_email"
    ver_col = "phone_version" if dest_type == "phone" else "email_version"
    dest_version = int(profile_row[ver_col])
    if not profile_row[has_col]:
        return ChannelDecision(
            purpose, channel, True, False, "no_destination", destination_type=dest_type
        )
    if channel == "whatsapp" and not profile_row["whatsapp_available"]:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "whatsapp_unavailable",
            destination_type=dest_type,
            destination_version=dest_version,
        )
    if key_unavailable or verification[dest_type]["key_unavailable"]:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "encryption_key_unavailable",
            destination_type=dest_type,
            destination_version=dest_version,
        )

    matching_suppressions = [
        sup for sup in suppressions[dest_type] if sup["channel"] in ("all", channel)
    ]
    if any(bool(sup["provider_managed"]) for sup in matching_suppressions):
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "provider_suppressed",
            destination_type=dest_type,
            destination_version=dest_version,
        )
    if matching_suppressions:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "titular_suppressed",
            destination_type=dest_type,
            destination_version=dest_version,
        )

    ver_info = verification[dest_type]
    if ver_info["revalidation_required"]:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "revalidation_required",
            destination_type=dest_type,
            destination_version=dest_version,
        )
    if not ver_info["verified"]:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "destination_unverified",
            destination_type=dest_type,
            destination_version=dest_version,
        )

    if consent_row is None:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "consent_missing",
            destination_type=dest_type,
            destination_version=dest_version,
        )
    if consent_row["revalidation_required"]:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "revalidation_required",
            destination_type=dest_type,
            destination_version=dest_version,
        )
    if not consent_row["granted"]:
        return ChannelDecision(
            purpose,
            channel,
            True,
            False,
            "consent_revoked",
            destination_type=dest_type,
            destination_version=dest_version,
        )
    return ChannelDecision(
        purpose,
        channel,
        True,
        True,
        "eligible",
        destination_type=dest_type,
        destination_version=dest_version,
        consent_version=int(consent_row["version"]),
    )


def _load_context(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    *,
    profile_row: sqlite3.Row | None = None,
    payload: dict[str, object] | None = None,
    customer_active: bool | None = None,
    org_frozen: bool | None = None,
    has_portal_account: bool | None = None,
    include_pending_challenge: bool = False,
) -> tuple[
    bool,
    bool,
    bool,
    sqlite3.Row | None,
    dict[DestinationType, Row],
    dict[tuple[str, str], sqlite3.Row],
    dict[DestinationType, list[Row]],
    bool,
    bool,
    int,
    bool,
    bool,
]:
    if customer_active is None:
        cust = conn.execute(
            f"""SELECT active,
                       EXISTS(SELECT 1 FROM portal_request WHERE customer_id=customer.id) AS pending_close
                FROM customer WHERE {_SCOPE} AND id=?""",
            (org, branch, customer_id),
        ).fetchone()
        customer_active = bool(cust and cust["active"] and not cust["pending_close"])
    if org_frozen is None:
        org_frozen = bool(
            conn.execute(
                "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
            ).fetchone()
        )
    if has_portal_account is None:
        has_portal_account = bool(
            conn.execute(
                "SELECT 1 FROM portal_account WHERE customer_id=?", (customer_id,)
            ).fetchone()
        )
    row = (
        profile_row
        if profile_row is not None
        else _profile_row(conn, org, branch, customer_id)
    )

    cipher: PrivateCipher | None = None
    key_unavailable = False
    decrypted: dict[str, object] | None = payload
    if row is not None and (row["has_phone"] or row["has_email"]):
        try:
            cipher = resolve_cipher(settings)
            if decrypted is None:
                decrypted = _decrypt_profile(cipher, row)
        except (KeyUnavailableError, DecryptionError):
            key_unavailable = True
            cipher = None
            decrypted = None
    elif settings.private_profiles:
        try:
            cipher = resolve_cipher(settings)
        except KeyUnavailableError:
            cipher = None

    verification = _verification_state(
        conn,
        cipher,
        org,
        branch,
        customer_id,
        row,
        decrypted,
        include_pending_challenge=include_pending_challenge,
    )
    consents: dict[tuple[str, str], sqlite3.Row] = {
        (str(c["purpose"]), str(c["channel"])): c
        for c in conn.execute(
            f"""SELECT purpose, channel, granted, notice_version, version,
                       revalidation_required, source, updated_ts
                FROM customer_contact_consent
                WHERE {_SCOPE} AND customer_id=?""",
            (org, branch, customer_id),
        ).fetchall()
    }
    suppressions: dict[DestinationType, list[Row]] = {"phone": [], "email": []}
    if cipher is not None and decrypted is not None:
        phone_val = decrypted.get("phone")
        if isinstance(phone_val, str):
            suppressions["phone"] = _active_suppressions_for_dest(
                conn, cipher, org, branch, "phone", phone_val
            )
        email_val = decrypted.get("email")
        if isinstance(email_val, str):
            suppressions["email"] = _active_suppressions_for_dest(
                conn, cipher, org, branch, "email", email_val
            )
    push_active, push_ver, push_reval, push_key_err = (
        push_subscriptions.push_readiness_for_customer(
            conn, cipher, org, branch, customer_id
        )
    )
    return (
        customer_active,
        org_frozen,
        has_portal_account,
        row,
        verification,
        consents,
        suppressions,
        key_unavailable,
        push_active,
        push_ver,
        push_reval,
        push_key_err,
    )


def channel_eligibility(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    purpose: ContactPurpose,
    channel: ContactChannel,
    *,
    profile_row: sqlite3.Row | None = None,
    payload: dict[str, object] | None = None,
    customer_active: bool | None = None,
    org_frozen: bool | None = None,
    has_portal_account: bool | None = None,
    has_push_subscription: bool | None = None,
) -> ChannelDecision:
    """Evaluate single authoritative channel eligibility for a notice dispatch or UI view."""
    (
        active,
        frozen,
        portal_acc,
        row,
        verification,
        consents,
        suppressions,
        key_unavailable,
        db_push_active,
        push_ver,
        push_reval,
        push_key_err,
    ) = _load_context(
        conn,
        settings,
        org,
        branch,
        customer_id,
        profile_row=profile_row,
        payload=payload,
        customer_active=customer_active,
        org_frozen=org_frozen,
        has_portal_account=has_portal_account,
    )
    resolved_push = (
        db_push_active if has_push_subscription is None else has_push_subscription
    )
    return _decide_channel(
        purpose,
        channel,
        settings=settings,
        customer_active=active,
        org_frozen=frozen,
        has_portal_account=portal_acc,
        profile_row=row,
        verification=verification,
        consents=consents,
        suppressions=suppressions,
        key_unavailable=key_unavailable,
        has_push_subscription=resolved_push,
        push_version=push_ver,
        push_revalidation_required=push_reval
        if has_push_subscription is None
        else False,
        push_key_unavailable=push_key_err if has_push_subscription is None else False,
    )


def contact_summary(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    *,
    profile_row: sqlite3.Row | None = None,
    payload: dict[str, object] | None = None,
    customer_active: bool | None = None,
    org_frozen: bool | None = None,
    include_pending_challenge: bool = False,
    has_push_subscription: bool | None = None,
) -> Row:
    """Build complete sanitized verification, consent, suppression, and eligibility view."""
    (
        active,
        frozen,
        portal_acc,
        row,
        verification,
        consents,
        suppressions,
        key_unavailable,
        db_push_active,
        push_ver,
        push_reval,
        push_key_err,
    ) = _load_context(
        conn,
        settings,
        org,
        branch,
        customer_id,
        profile_row=profile_row,
        payload=payload,
        customer_active=customer_active,
        org_frozen=org_frozen,
        include_pending_challenge=include_pending_challenge,
    )
    resolved_push = (
        db_push_active if has_push_subscription is None else has_push_subscription
    )
    consent_matrix: dict[str, dict[str, Row]] = {}
    eligibility_matrix: dict[str, dict[str, Row]] = {}
    for purpose in PURPOSES:
        consent_matrix[purpose] = {}
        eligibility_matrix[purpose] = {}
        for channel in CHANNELS:
            c_row = consents.get((purpose, channel))
            consent_matrix[purpose][channel] = {
                "granted": bool(c_row["granted"]) if c_row is not None else False,
                "explicit": c_row is not None,
                "notice_version": (
                    str(c_row["notice_version"]) if c_row is not None else None
                ),
                "version": int(c_row["version"]) if c_row is not None else 0,
                "revalidation_required": (
                    bool(c_row["revalidation_required"]) if c_row is not None else False
                ),
                "source": str(c_row["source"]) if c_row is not None else None,
                "updated_ts": int(c_row["updated_ts"]) if c_row is not None else None,
            }
            decision = _decide_channel(
                purpose,
                channel,
                settings=settings,
                customer_active=active,
                org_frozen=frozen,
                has_portal_account=portal_acc,
                profile_row=row,
                verification=verification,
                consents=consents,
                suppressions=suppressions,
                key_unavailable=key_unavailable,
                has_push_subscription=resolved_push,
                push_version=push_ver,
                push_revalidation_required=(
                    push_reval if has_push_subscription is None else False
                ),
                push_key_unavailable=(
                    push_key_err if has_push_subscription is None else False
                ),
            )
            eligibility_matrix[purpose][channel] = decision.as_dict()
    return {
        "notice_versions": dict(NOTICE_VERSIONS),
        "verification": verification,
        "consents": consent_matrix,
        "suppressions": suppressions,
        "eligibility": eligibility_matrix,
    }


def contact_events_page(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    before: int | None = None,
    include_actor_id: bool = False,
) -> Row:
    """Return paginated sanitized consent and verification events for one customer."""
    cursor = before or 2**63 - 1
    consent_rows = conn.execute(
        f"""SELECT seq, ts, purpose, channel, notice_version, consent_version,
                   action, decision, actor_kind, actor_id, source, reason, evidence_ref
            FROM customer_contact_consent_event
            WHERE {_SCOPE} AND customer_id=? AND seq<?
            ORDER BY seq DESC LIMIT 51""",
        (org, branch, customer_id, cursor),
    ).fetchall()
    consent_items: list[Row] = []
    for row in consent_rows[:50]:
        entry: Row = {
            "seq": int(row["seq"]),
            "ts": int(row["ts"]),
            "purpose": str(row["purpose"]),
            "channel": str(row["channel"]),
            "notice_version": str(row["notice_version"]),
            "consent_version": int(row["consent_version"]),
            "action": str(row["action"]),
            "decision": (None if row["decision"] is None else bool(row["decision"])),
            "actor_kind": str(row["actor_kind"]),
            "source": str(row["source"]),
            "reason": str(row["reason"]),
            "evidence_ref": row["evidence_ref"],
        }
        if include_actor_id:
            entry["actor_id"] = row["actor_id"]
        consent_items.append(entry)

    event_rows = conn.execute(
        f"""SELECT seq, ts, destination_type, destination_version, channel,
                   action, actor_kind, actor_id, reason, evidence_ref
            FROM customer_contact_event
            WHERE {_SCOPE} AND customer_id=? AND seq<?
            ORDER BY seq DESC LIMIT 51""",
        (org, branch, customer_id, cursor),
    ).fetchall()
    event_items: list[Row] = []
    for row in event_rows[:50]:
        entry = {
            "seq": int(row["seq"]),
            "ts": int(row["ts"]),
            "destination_type": row["destination_type"],
            "destination_version": row["destination_version"],
            "channel": row["channel"],
            "action": str(row["action"]),
            "actor_kind": str(row["actor_kind"]),
            "reason": row["reason"],
            "evidence_ref": row["evidence_ref"],
        }
        if include_actor_id:
            entry["actor_id"] = row["actor_id"]
        event_items.append(entry)

    return {
        "consent_events": consent_items,
        "consent_next": (consent_items[-1]["seq"] if len(consent_rows) > 50 else None),
        "contact_events": event_items,
        "contact_next": (event_items[-1]["seq"] if len(event_rows) > 50 else None),
    }


def view_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    *,
    frozen: bool,
) -> Row:
    """Return the signed-in titular's contact verification, consent, and eligibility state."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    if frozen:
        raise Refusal(503, "unavailable")
    row = _profile_row(conn, org, branch, customer_id)
    payload: dict[str, object] | None = None
    if row is not None:
        try:
            cipher = resolve_cipher(settings)
            payload = _decrypt_profile(cipher, row)
        except KeyUnavailableError:
            raise Refusal(503, "encryption_key_unavailable") from None
        except DecryptionError:
            raise Refusal(503, "private_data_corrupt") from None
    return contact_summary(
        conn,
        settings,
        org,
        branch,
        customer_id,
        profile_row=row,
        payload=payload,
        customer_active=True,
        org_frozen=frozen,
        include_pending_challenge=True,
    )


def request_verification_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    session_hash: str,
    body: PortalContactVerifyRequest,
    *,
    frozen: bool,
    sender_configured: bool,
) -> tuple[Row, VerificationDelivery | None]:
    """Create one single-use throttled verification challenge and prepare out-of-tx dispatch."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    if frozen:
        raise Refusal(503, "unavailable")
    row = _profile_row(conn, org, branch, customer_id)
    if row is None:
        raise Refusal(409, "destination_missing")
    if row["revalidation_required"]:
        raise Refusal(409, "revalidation_required")
    if row["assisted_pending"]:
        raise Refusal(409, "assisted_pending")
    has_col = "has_phone" if body.destination_type == "phone" else "has_email"
    ver_col = "phone_version" if body.destination_type == "phone" else "email_version"
    if not row[has_col]:
        raise Refusal(409, "destination_missing")
    if body.channel == "whatsapp" and not row["whatsapp_available"]:
        raise Refusal(409, "whatsapp_unavailable")
    try:
        cipher = resolve_cipher(settings)
        payload = _decrypt_profile(cipher, row)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None
    except DecryptionError:
        raise Refusal(503, "private_data_corrupt") from None

    dest_val = payload.get(body.destination_type)
    if not isinstance(dest_val, str):
        raise Refusal(409, "destination_missing")
    dest_version = int(row[ver_col])
    stamp = now()

    # Enforce per-subject resend cooldown and hourly budget.
    recent = conn.execute(
        f"""SELECT created_ts FROM customer_contact_challenge
            WHERE {_SCOPE} AND customer_id=? AND destination_type=? AND created_ts>?
            ORDER BY created_ts DESC""",
        (org, branch, customer_id, body.destination_type, stamp - 3600),
    ).fetchall()
    if (
        recent
        and stamp - int(recent[0]["created_ts"]) < CHALLENGE_RESEND_COOLDOWN_SECONDS
    ):
        raise Refusal(429, "rate_limited")
    if len(recent) >= CHALLENGE_MAX_PER_HOUR:
        raise Refusal(429, "rate_limited")

    # Supersede earlier open challenges for this subject and destination type.
    conn.execute(
        f"""UPDATE customer_contact_challenge
            SET status='superseded', updated_ts=?
            WHERE {_SCOPE} AND customer_id=? AND destination_type=? AND status='pending'""",
        (stamp, org, branch, customer_id, body.destination_type),
    )

    suppressions = _active_suppressions_for_dest(
        conn, cipher, org, branch, body.destination_type, dest_val
    )
    provider_blocked = any(
        bool(sup["provider_managed"]) and sup["channel"] in ("all", body.channel)
        for sup in suppressions
    )

    challenge_id = secrets.token_hex(16)
    code = f"{secrets.randbelow(1_000_000):06d}"
    key_id, dest_hmac = cipher.mac_hex(
        verification_mac_input(
            org, branch, customer_id, body.destination_type, dest_version, dest_val
        ),
        purpose=PURPOSE_VERIFICATION,
    )
    _, code_hmac = cipher.mac_hex(
        _code_mac_input(
            challenge_id,
            org,
            branch,
            customer_id,
            body.destination_type,
            dest_version,
            code,
        ),
        purpose=PURPOSE_VERIFICATION,
        key_id=key_id,
    )
    expires_ts = stamp + CHALLENGE_TTL_SECONDS
    if provider_blocked:
        dispatch_state = "suppressed"
    elif sender_configured:
        dispatch_state = "pending"
    else:
        dispatch_state = "unconfigured"

    conn.execute(
        """INSERT INTO customer_contact_challenge (
               id, organization_id, branch_id, customer_id,
               destination_type, destination_version, delivery_channel,
               key_id, dest_hmac, code_hmac, session_hash,
               status, dispatch_state, attempts,
               created_ts, expires_ts, updated_ts
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, 0, ?, ?, ?)""",
        (
            challenge_id,
            org,
            branch,
            customer_id,
            body.destination_type,
            dest_version,
            body.channel,
            key_id,
            dest_hmac,
            code_hmac,
            session_hash,
            dispatch_state,
            stamp,
            expires_ts,
            stamp,
        ),
    )
    _log_contact_event(
        conn,
        org,
        branch,
        customer_id,
        stamp,
        destination_type=body.destination_type,
        destination_version=dest_version,
        channel=body.channel,
        action="verify_requested",
        actor_kind="titular",
        actor_id=None,
        reason="provider_suppressed" if provider_blocked else "self_service",
    )

    lang_row = conn.execute(
        f"SELECT language FROM customer WHERE {_SCOPE} AND id=?",
        (org, branch, customer_id),
    ).fetchone()
    language = str(lang_row["language"]) if lang_row else "es-UY"

    delivery: VerificationDelivery | None = None
    if not provider_blocked and sender_configured:
        delivery = VerificationDelivery(
            challenge_id=challenge_id,
            organization_id=org,
            branch_id=branch,
            destination_type=body.destination_type,
            delivery_channel=body.channel,
            destination=dest_val,
            code=code,
            language=language,
            expires_ts=expires_ts,
        )

    # Neutral response shape: never returns code, destination, or cross-account state.
    response: Row = {
        "accepted": True,
        "challenge_id": challenge_id,
        "destination_type": body.destination_type,
        "destination_version": dest_version,
        "channel": body.channel,
        "expires_ts": expires_ts,
    }
    return response, delivery


def record_challenge_dispatch_result(
    conn: sqlite3.Connection,
    challenge_id: str,
    *,
    succeeded: bool,
) -> None:
    """Update out-of-transaction dispatch status for a freshly created challenge."""
    state = "dispatched" if succeeded else "failed"
    conn.execute(
        """UPDATE customer_contact_challenge
           SET dispatch_state=?, updated_ts=?
           WHERE id=? AND dispatch_state='pending'""",
        (state, now(), challenge_id),
    )


def confirm_verification_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    session_hash: str,
    body: PortalContactVerifyConfirm,
    *,
    frozen: bool,
) -> tuple[Row | None, Refusal | None]:
    """Validate a single-use challenge code, committing failed attempt counts durably."""
    if not settings.private_profiles:
        return None, Refusal(403, "forbidden")
    if frozen:
        return None, Refusal(503, "unavailable")

    stamp = now()
    challenge = conn.execute(
        f"""SELECT id, destination_type, destination_version, delivery_channel,
                   key_id, dest_hmac, code_hmac, session_hash,
                   status, dispatch_state, attempts, expires_ts
            FROM customer_contact_challenge
            WHERE id=? AND {_SCOPE} AND customer_id=?""",
        (body.challenge_id, org, branch, customer_id),
    ).fetchone()
    if challenge is None:
        return None, Refusal(409, "verification_failed")
    if (
        str(challenge["status"]) != "pending"
        or str(challenge["session_hash"]) != session_hash
        or str(challenge["dispatch_state"]) != "dispatched"
    ):
        return None, Refusal(409, "verification_failed")

    dest_type: DestinationType = str(challenge["destination_type"])  # type: ignore[assignment]
    dest_version = int(challenge["destination_version"])
    delivery_channel = str(challenge["delivery_channel"])

    if stamp >= int(challenge["expires_ts"]):
        conn.execute(
            "UPDATE customer_contact_challenge SET status='expired', updated_ts=? WHERE id=?",
            (stamp, body.challenge_id),
        )
        _log_contact_event(
            conn,
            org,
            branch,
            customer_id,
            stamp,
            destination_type=dest_type,
            destination_version=dest_version,
            channel=delivery_channel,
            action="verify_failed",
            actor_kind="titular",
            actor_id=None,
            reason="expired",
        )
        return None, Refusal(409, "verification_failed")

    profile = _profile_row(conn, org, branch, customer_id)
    ver_col = "phone_version" if dest_type == "phone" else "email_version"
    has_col = "has_phone" if dest_type == "phone" else "has_email"
    if (
        profile is None
        or profile["revalidation_required"]
        or profile["assisted_pending"]
        or not profile[has_col]
        or int(profile[ver_col]) != dest_version
    ):
        conn.execute(
            "UPDATE customer_contact_challenge SET status='cancelled', updated_ts=? WHERE id=?",
            (stamp, body.challenge_id),
        )
        return None, Refusal(409, "verification_failed")

    try:
        cipher = resolve_cipher(settings)
        payload = _decrypt_profile(cipher, profile)
        dest_val = payload.get(dest_type)
        if not isinstance(dest_val, str):
            conn.execute(
                "UPDATE customer_contact_challenge SET status='cancelled', updated_ts=? WHERE id=?",
                (stamp, body.challenge_id),
            )
            return None, Refusal(409, "verification_failed")
        key_id = str(challenge["key_id"])
        dest_ok = cipher.verify_mac(
            verification_mac_input(
                org, branch, customer_id, dest_type, dest_version, dest_val
            ),
            str(challenge["dest_hmac"]),
            purpose=PURPOSE_VERIFICATION,
            key_id=key_id,
        )
        if not dest_ok:
            conn.execute(
                "UPDATE customer_contact_challenge SET status='cancelled', updated_ts=? WHERE id=?",
                (stamp, body.challenge_id),
            )
            return None, Refusal(409, "verification_failed")
        code_ok = cipher.verify_mac(
            _code_mac_input(
                body.challenge_id,
                org,
                branch,
                customer_id,
                dest_type,
                dest_version,
                body.code,
            ),
            str(challenge["code_hmac"]),
            purpose=PURPOSE_VERIFICATION,
            key_id=key_id,
        )
    except KeyUnavailableError:
        return None, Refusal(503, "encryption_key_unavailable")
    except DecryptionError:
        return None, Refusal(503, "private_data_corrupt")

    if not code_ok:
        attempts = int(challenge["attempts"]) + 1
        next_status = "locked" if attempts >= CHALLENGE_MAX_ATTEMPTS else "pending"
        conn.execute(
            """UPDATE customer_contact_challenge
               SET attempts=?, status=?, updated_ts=?
               WHERE id=?""",
            (attempts, next_status, stamp, body.challenge_id),
        )
        _log_contact_event(
            conn,
            org,
            branch,
            customer_id,
            stamp,
            destination_type=dest_type,
            destination_version=dest_version,
            channel=delivery_channel,
            action="verify_locked" if next_status == "locked" else "verify_failed",
            actor_kind="titular",
            actor_id=None,
            reason="max_attempts" if next_status == "locked" else "code_mismatch",
        )
        return None, Refusal(409, "verification_failed")

    # Single-use consumption + active-key MAC binding.
    active_key_id, fresh_dest_hmac = cipher.mac_hex(
        verification_mac_input(
            org, branch, customer_id, dest_type, dest_version, dest_val
        ),
        purpose=PURPOSE_VERIFICATION,
    )
    conn.execute(
        """UPDATE customer_contact_challenge
           SET status='verified', updated_ts=?
           WHERE id=? AND status='pending'""",
        (stamp, body.challenge_id),
    )
    conn.execute(
        """INSERT INTO customer_contact_verification (
               organization_id, branch_id, customer_id, destination_type,
               destination_version, key_id, dest_hmac, method,
               verified_ts, revalidation_required, revoked_ts, revoked_reason, updated_ts
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, ?)
           ON CONFLICT(customer_id, destination_type) DO UPDATE SET
               organization_id=excluded.organization_id,
               branch_id=excluded.branch_id,
               destination_version=excluded.destination_version,
               key_id=excluded.key_id,
               dest_hmac=excluded.dest_hmac,
               method=excluded.method,
               verified_ts=excluded.verified_ts,
               revalidation_required=0,
               revoked_ts=NULL,
               revoked_reason=NULL,
               updated_ts=excluded.updated_ts""",
        (
            org,
            branch,
            customer_id,
            dest_type,
            dest_version,
            active_key_id,
            fresh_dest_hmac,
            delivery_channel,
            stamp,
            stamp,
        ),
    )
    _log_contact_event(
        conn,
        org,
        branch,
        customer_id,
        stamp,
        destination_type=dest_type,
        destination_version=dest_version,
        channel=delivery_channel,
        action="verify_confirmed",
        actor_kind="titular",
        actor_id=None,
        reason="self_service",
    )
    return (
        {
            "verified": True,
            "destination_type": dest_type,
            "destination_version": dest_version,
            "method": delivery_channel,
            "verified_ts": stamp,
        },
        None,
    )


def set_consents_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    body: PortalContactConsentSet,
    *,
    frozen: bool,
) -> Row:
    """Apply explicit per-(purpose, channel) consent updates for the authenticated titular."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    if frozen:
        raise Refusal(503, "unavailable")

    stamp = now()
    for item in body.decisions:
        if item.purpose == "promotional" and item.granted:
            raise Refusal(403, "promotional_disabled")

    profile = _profile_row(conn, org, branch, customer_id)
    cipher: PrivateCipher | None = None
    payload: dict[str, object] | None = None
    need_suppression_check = any(
        item.granted and item.channel in _CHANNEL_TO_DEST for item in body.decisions
    )
    if need_suppression_check and profile is not None:
        try:
            cipher = resolve_cipher(settings)
            payload = _decrypt_profile(cipher, profile)
        except KeyUnavailableError:
            raise Refusal(503, "encryption_key_unavailable") from None
        except DecryptionError:
            raise Refusal(503, "private_data_corrupt") from None

    updated: list[Row] = []
    for item in body.decisions:
        existing = conn.execute(
            f"""SELECT granted, version FROM customer_contact_consent
                WHERE {_SCOPE} AND customer_id=? AND purpose=? AND channel=?""",
            (org, branch, customer_id, item.purpose, item.channel),
        ).fetchone()
        current_version = int(existing["version"]) if existing is not None else 0
        if current_version != item.expected_version:
            raise Refusal(409, "stale_version")

        if item.granted and item.channel in _CHANNEL_TO_DEST:
            dest_type = _CHANNEL_TO_DEST[item.channel]
            dest_val = payload.get(dest_type) if payload is not None else None
            if cipher is not None and isinstance(dest_val, str):
                active_sups = _active_suppressions_for_dest(
                    conn, cipher, org, branch, dest_type, dest_val
                )
                matching = [
                    sup
                    for sup in active_sups
                    if sup["channel"] in ("all", item.channel)
                ]
                if any(bool(sup["provider_managed"]) for sup in matching):
                    raise Refusal(409, "provider_suppressed")
                if matching:
                    if not body.lift_self_opt_out:
                        raise Refusal(409, "opt_out_active")
                    _lift_self_suppressions_in_tx(
                        conn,
                        cipher,
                        org,
                        branch,
                        customer_id,
                        destination_type=dest_type,
                        normalized_destination=dest_val,
                        channel=item.channel,  # type: ignore[arg-type]
                        ts=stamp,
                    )

        next_version = current_version + 1
        if existing is None:
            conn.execute(
                """INSERT INTO customer_contact_consent (
                       organization_id, branch_id, customer_id, purpose, channel,
                       granted, notice_version, version, revalidation_required,
                       source, updated_ts
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 'portal', ?)""",
                (
                    org,
                    branch,
                    customer_id,
                    item.purpose,
                    item.channel,
                    int(item.granted),
                    item.notice_version,
                    next_version,
                    stamp,
                ),
            )
        else:
            conn.execute(
                f"""UPDATE customer_contact_consent
                    SET granted=?, notice_version=?, version=?,
                        revalidation_required=0, source='portal', updated_ts=?
                    WHERE {_SCOPE} AND customer_id=? AND purpose=? AND channel=? AND version=?""",
                (
                    int(item.granted),
                    item.notice_version,
                    next_version,
                    stamp,
                    org,
                    branch,
                    customer_id,
                    item.purpose,
                    item.channel,
                    current_version,
                ),
            )
        _log_consent_event(
            conn,
            org,
            branch,
            customer_id,
            stamp,
            purpose=item.purpose,
            channel=item.channel,
            notice_version=item.notice_version,
            consent_version=next_version,
            action="grant" if item.granted else "revoke",
            decision=int(item.granted),
            actor_kind="titular",
            actor_id=None,
            source="portal",
            reason="self_service" if item.granted else "user_unsubscribe",
        )
        if (
            not item.granted
            and item.channel != "portal"
            and item.purpose != "promotional"
        ):
            reward_notice_ops.cancel_for_customer_in_tx(
                conn,
                org,
                branch,
                customer_id,
                channels=(item.channel,),
                purposes=(item.purpose,),
                reason="consent_revoked",
                actor_kind="titular",
                actor_id=None,
                ts=stamp,
            )
        updated.append(
            {
                "purpose": item.purpose,
                "channel": item.channel,
                "granted": item.granted,
                "version": next_version,
                "notice_version": item.notice_version,
            }
        )

    return {"updated": updated}


def opt_out_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    body: PortalContactOptOut,
) -> Row:
    """Revoke matching consents and record a self-service suppression even if frozen or keyless."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    stamp = now()
    revoked = _revoke_all_consents_in_tx(
        conn,
        org,
        branch,
        customer_id,
        actor_kind="titular",
        actor_id=None,
        source="portal",
        reason="user_unsubscribe",
        channel_filter=body.channel,
        action="opt_out",
        ts=stamp,
    )
    # Record explicit opt-out on portal award_available if channel is 'all' or 'portal'.
    if body.channel in ("all", "portal"):
        existing_portal = conn.execute(
            f"""SELECT version FROM customer_contact_consent
                WHERE {_SCOPE} AND customer_id=? AND purpose='award_available' AND channel='portal'""",
            (org, branch, customer_id),
        ).fetchone()
        if existing_portal is None:
            conn.execute(
                """INSERT INTO customer_contact_consent (
                       organization_id, branch_id, customer_id, purpose, channel,
                       granted, notice_version, version, revalidation_required,
                       source, updated_ts
                   ) VALUES (?, ?, ?, 'award_available', 'portal', 0, ?, 1, 0, 'portal', ?)""",
                (org, branch, customer_id, NOTICE_VERSIONS["award_available"], stamp),
            )
            _log_consent_event(
                conn,
                org,
                branch,
                customer_id,
                stamp,
                purpose="award_available",
                channel="portal",
                notice_version=NOTICE_VERSIONS["award_available"],
                consent_version=1,
                action="opt_out",
                decision=0,
                actor_kind="titular",
                actor_id=None,
                source="portal",
                reason="user_unsubscribe",
            )
            revoked += 1

    suppressed_targets = 0
    key_skipped = False
    profile = _profile_row(conn, org, branch, customer_id)
    if profile is not None and body.channel in ("all", "email", "sms", "whatsapp"):
        try:
            cipher = resolve_cipher(settings)
            payload = _decrypt_profile(cipher, profile)
        except (KeyUnavailableError, DecryptionError):
            key_skipped = True
        else:
            phone_val = payload.get("phone")
            if isinstance(phone_val, str) and body.channel in (
                "all",
                "sms",
                "whatsapp",
            ):
                phone_channels: tuple[SuppressionChannel, ...] = (
                    ("sms", "whatsapp") if body.channel == "all" else (body.channel,)
                )
                for phone_channel in phone_channels:
                    _insert_suppression_in_tx(
                        conn,
                        cipher,
                        org,
                        branch,
                        destination_type="phone",
                        normalized_destination=phone_val,
                        channel=phone_channel,
                        source="titular_portal",
                        reason="user_unsubscribe",
                        ts=stamp,
                    )
                    suppressed_targets += 1
            email_val = payload.get("email")
            if isinstance(email_val, str) and body.channel in ("all", "email"):
                _insert_suppression_in_tx(
                    conn,
                    cipher,
                    org,
                    branch,
                    destination_type="email",
                    normalized_destination=email_val,
                    channel="email",
                    source="titular_portal",
                    reason="user_unsubscribe",
                    ts=stamp,
                )
                suppressed_targets += 1

    _log_contact_event(
        conn,
        org,
        branch,
        customer_id,
        stamp,
        channel=body.channel,
        action="opt_out_recorded",
        actor_kind="titular",
        actor_id=None,
        reason="user_unsubscribe",
    )
    if body.channel in ("all", "push"):
        push_subscriptions.revoke_all_for_customer_in_tx(
            conn,
            org,
            branch,
            customer_id,
            action="revoked_opt_out",
            reason="opt_out",
            actor_kind="titular",
            actor_id=None,
            cancel_dispatches=False,
            ts=stamp,
        )
    if body.channel != "portal":
        cancel_channels: tuple[ExternalChannel, ...] | None = (
            None if body.channel == "all" else (body.channel,)
        )
        reward_notice_ops.cancel_for_customer_in_tx(
            conn,
            org,
            branch,
            customer_id,
            channels=cancel_channels,
            reason="user_unsubscribe",
            actor_kind="titular",
            actor_id=None,
            ts=stamp,
        )
    return {
        "opted_out": True,
        "channel": body.channel,
        "revoked_count": revoked,
        "suppressed_targets": suppressed_targets,
        "destination_suppression_skipped": key_skipped,
    }


def record_opt_out_staff_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    actor_id: str,
    body: StaffContactRecordOptOut,
) -> Row:
    """Owner-recorded customer opt-out (strictly restrictive, never grants or lifts)."""
    stamp = now()
    revoked = _revoke_all_consents_in_tx(
        conn,
        org,
        branch,
        customer_id,
        actor_kind="owner",
        actor_id=actor_id,
        source="staff_assisted_opt_out",
        reason="customer_request",
        channel_filter=body.channel,
        action="opt_out",
        evidence_ref=body.request_evidence,
        ts=stamp,
    )
    suppressed_targets = 0
    profile = _profile_row(conn, org, branch, customer_id)
    if profile is not None and body.channel in ("all", "email", "sms", "whatsapp"):
        try:
            cipher = resolve_cipher(settings)
            payload = _decrypt_profile(cipher, profile)
        except (KeyUnavailableError, DecryptionError):
            pass
        else:
            phone_val = payload.get("phone")
            if isinstance(phone_val, str) and body.channel in (
                "all",
                "sms",
                "whatsapp",
            ):
                phone_channels: tuple[SuppressionChannel, ...] = (
                    ("sms", "whatsapp") if body.channel == "all" else (body.channel,)
                )
                for phone_channel in phone_channels:
                    _insert_suppression_in_tx(
                        conn,
                        cipher,
                        org,
                        branch,
                        destination_type="phone",
                        normalized_destination=phone_val,
                        channel=phone_channel,
                        source="owner_recorded_opt_out",
                        reason="customer_request",
                        ts=stamp,
                    )
                    suppressed_targets += 1
            email_val = payload.get("email")
            if isinstance(email_val, str) and body.channel in ("all", "email"):
                _insert_suppression_in_tx(
                    conn,
                    cipher,
                    org,
                    branch,
                    destination_type="email",
                    normalized_destination=email_val,
                    channel="email",
                    source="owner_recorded_opt_out",
                    reason="customer_request",
                    ts=stamp,
                )
                suppressed_targets += 1

    _log_contact_event(
        conn,
        org,
        branch,
        customer_id,
        stamp,
        channel=body.channel,
        action="opt_out_recorded",
        actor_kind="owner",
        actor_id=actor_id,
        reason="customer_request",
        evidence_ref=body.request_evidence,
    )
    if body.channel in ("all", "push"):
        push_subscriptions.revoke_all_for_customer_in_tx(
            conn,
            org,
            branch,
            customer_id,
            action="revoked_opt_out",
            reason="opt_out",
            actor_kind="owner",
            actor_id=actor_id,
            cancel_dispatches=False,
            ts=stamp,
        )
    if body.channel != "portal":
        staff_cancel_channels: tuple[ExternalChannel, ...] | None = (
            None if body.channel == "all" else (body.channel,)
        )
        reward_notice_ops.cancel_for_customer_in_tx(
            conn,
            org,
            branch,
            customer_id,
            channels=staff_cancel_channels,
            reason="customer_request",
            actor_kind="owner",
            actor_id=actor_id,
            ts=stamp,
        )
    return {
        "opted_out": True,
        "channel": body.channel,
        "revoked_count": revoked,
        "suppressed_targets": suppressed_targets,
    }


def record_provider_suppression_staff_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    actor_id: str,
    body: StaffContactRecordProviderSuppression,
) -> Row:
    """Owner-ingested carrier/provider opt-out or hard bounce for one customer's destination."""
    profile = _profile_row(conn, org, branch, customer_id)
    if profile is None:
        raise Refusal(404, "not_found")
    try:
        cipher = resolve_cipher(settings)
        payload = _decrypt_profile(cipher, profile)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None
    except DecryptionError:
        raise Refusal(503, "private_data_corrupt") from None

    dest_val = payload.get(body.destination_type)
    if not isinstance(dest_val, str):
        raise Refusal(409, "destination_missing")
    stamp = now()
    sup_id = _insert_suppression_in_tx(
        conn,
        cipher,
        org,
        None,
        destination_type=body.destination_type,
        normalized_destination=dest_val,
        channel=body.channel,
        source=body.source,
        reason=body.reason,
        provider_ref=body.provider_ref,
        ts=stamp,
    )
    affected_channels: tuple[ExternalChannel, ...]
    if body.destination_type == "email":
        affected_channels = ("email",)
    elif body.channel == "all":
        affected_channels = ("sms", "whatsapp")
    else:
        affected_channels = (body.channel,)

    revoked = 0
    for ch in affected_channels:
        revoked += _revoke_all_consents_in_tx(
            conn,
            org,
            branch,
            customer_id,
            actor_kind="owner",
            actor_id=actor_id,
            source="provider_webhook",
            reason=body.reason,
            channel_filter=ch,
            action="opt_out",
            evidence_ref=body.provider_ref,
            ts=stamp,
        )
    _log_contact_event(
        conn,
        org,
        branch,
        customer_id,
        stamp,
        destination_type=body.destination_type,
        destination_version=int(
            profile[
                "phone_version" if body.destination_type == "phone" else "email_version"
            ]
        ),
        channel=body.channel,
        action="opt_out_recorded",
        actor_kind="owner",
        actor_id=actor_id,
        reason=body.reason,
        evidence_ref=body.provider_ref,
    )
    reward_notice_ops.cancel_for_customer_in_tx(
        conn,
        org,
        branch,
        customer_id,
        channels=affected_channels,
        reason="provider_suppressed",
        actor_kind="owner",
        actor_id=actor_id,
        ts=stamp,
    )
    return {
        "suppression_id": sup_id,
        "destination_type": body.destination_type,
        "channel": body.channel,
        "source": body.source,
        "reason": body.reason,
        "revoked_count": revoked,
    }
