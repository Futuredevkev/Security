"""Reward notice inbox, transactional outbox, state machine, and audit controls."""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Literal, Protocol
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, model_validator

from . import contact_preferences, push_subscriptions
from .campaign_rules import DeliveryStrategy, NoticeMode, Rules
from .contact_preferences import (
    ContactPurpose,
    ExternalChannel,
    ProviderSuppressionReason,
    ProviderSuppressionSource,
)
from .models import ChannelMaturity as ChannelMaturity
from .models import Identifier, Input, Settings, Version
from .private_crypto import (
    PURPOSE_PROFILE,
    CipherEnvelope,
    DecryptionError,
    KeyUnavailableError,
    resolve_cipher,
)
from .reward_notice_ops import (
    NoticeState as NoticeState,
)
from .reward_notice_ops import (
    cancel_for_award_in_tx as cancel_for_award_in_tx,
)
from .reward_notice_ops import (
    cancel_for_customer_in_tx as cancel_for_customer_in_tx,
)
from .reward_notice_ops import (
    customer_notices_for_export as customer_notices_for_export,
)
from .reward_notice_ops import (
    log_notice_event as _log_event,
)
from .reward_notice_ops import (
    recompute_notice_state_in_tx as recompute_notice_state_in_tx,
)
from .reward_notice_ops import (
    sanitize_reason as _sanitize_reason,
)
from .service import Refusal, Service, Session
from .store import Row, Store

logger = logging.getLogger(__name__)

NoticePurpose = Literal["award_available", "award_reminder", "final_rank_no_prize"]
DispatchState = Literal[
    "pending_review",
    "queued",
    "sending",
    "provider_accepted",
    "delivery_confirmed",
    "transient_failed",
    "permanent_rejected",
    "unknown_outcome",
    "suppressed",
    "cancelled",
    "expired",
]
TransportOutcome = Literal[
    "provider_accepted",
    "delivery_confirmed",
    "transient_failed",
    "permanent_rejected",
    "unknown_outcome",
]
QuietExpiryPolicy = Literal[
    "suppress_if_expired", "send_before_expiry_window", "defer_to_manual"
]
ManualContactChannel = Literal["in_person", "phone_call", "external_app"]
ManualContactOutcome = Literal[
    "reached",
    "left_message",
    "no_answer",
    "wrong_contact",
    "declined",
    "delivered_guidance",
]
ManualContactNextStep = Literal[
    "await_pickup",
    "retry_later",
    "verify_in_person",
    "record_opt_out",
    "closed",
]

EXTERNAL_PRIORITY: tuple[ExternalChannel, ...] = (
    "whatsapp",
    "push",
    "sms",
    "email",
)
LEASE_SECONDS = 60
DEFAULT_MAX_ATTEMPTS = 5
MAX_BATCH_SIZE = 25
MAX_RESENDS = 2
RESEND_COOLDOWN_SECONDS = 300
CALLBACK_REPLAY_WINDOW_SECONDS = 86400
# Carriers stop trying to deliver an SMS within three days
ACCEPTED_POLL_SECONDS = 3 * 86400
_SCOPE = "organization_id=? AND branch_id=?"
_PROVIDER_REF_RE = re.compile(r"^[A-Za-z0-9_.:/+=-]{1,128}$")
_NON_TERMINAL_DISPATCH_STATES = ("pending_review", "queued", "transient_failed")
_ACTIVE_NOTICE_STATES = ("portal_only", "pending_review", "queued", "transient_failed")

_CUSTOMER_BLOCK_PRIORITY: tuple[str, ...] = (
    "provider_suppressed",
    "titular_suppressed",
    "consent_revoked",
    "revalidation_required",
    "assisted_pending",
    "encryption_key_unavailable",
    "destination_unverified",
    "consent_missing",
    "whatsapp_unavailable",
    "push_not_subscribed",
    "no_destination",
    "private_profiles_disabled",
    "organization_frozen",
    "customer_inactive",
)


def now() -> int:
    """Return current Unix timestamp in seconds."""
    return int(time.time())


def _sanitize_provider_ref(ref: str | None) -> str | None:
    if ref is None:
        return None
    cleaned = ref.strip()
    if _PROVIDER_REF_RE.fullmatch(cleaned):
        return cleaned
    return None


def _trusted_portal_url(settings: Settings) -> str | None:
    """Return a customer-reachable HTTPS portal origin, never localhost or private LAN."""
    origin = settings.portal_origin
    if not origin:
        return None
    parsed = urlparse(origin)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "ip6-localhost", "ip6-loopback"}:
        return None
    if host.endswith((".local", ".internal", ".lan", ".home", ".arpa")):
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return None
    if "." not in host:
        return None
    return origin


def _render_neutral_message(
    *,
    language: str,
    organization_name: str,
    portal_url: str | None,
) -> tuple[str, str]:
    """Render lock-screen-safe external copy without secrets, proofs, or rankings."""
    org = organization_name.strip() or "store"
    if language == "en":
        subject = f"Update from {org}"
        if portal_url:
            body = (
                f"You have an update from {org}. "
                f"Check your usual portal ({portal_url}) or visit the store."
            )
        else:
            body = (
                f"You have an update from {org}. "
                "Check your usual portal or visit the store."
            )
        return subject, body
    subject = f"Novedad de {org}"
    if portal_url:
        body = (
            f"Tenés una novedad de {org}. "
            f"Consultá tu portal habitual ({portal_url}) o acercate al local."
        )
    else:
        body = (
            f"Tenés una novedad de {org}. "
            "Consultá tu portal habitual o acercate al local."
        )
    return subject, body


@dataclass(frozen=True)
class DispatchMessage:
    """Ephemeral in-memory payload passed to a channel adapter outside SQLite locks."""

    dispatch_id: str
    notice_id: str
    installation_id: str
    organization_id: str
    branch_id: str
    purpose: NoticePurpose
    channel: ExternalChannel
    idempotency_key: str
    destination: str
    destination_version: int
    language: str
    organization_name: str
    branch_name: str
    rehearsal: bool
    subject: str
    body_text: str
    portal_url: str | None


@dataclass(frozen=True)
class TransportResult:
    """Sanitized outcome returned by a channel adapter."""

    outcome: TransportOutcome
    provider_name: str
    reason: str | None = None
    provider_ref: str | None = None
    http_status: int | None = None
    retry_after_seconds: int | None = None
    record_provider_suppression: (
        tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
    ) = None
    expired_push_subscription_ids: tuple[str, ...] = ()
    accepted_push_subscription_ids: tuple[str, ...] = ()


class NoticeTransport(Protocol):
    """Pluggable channel transport interface implemented by adapters."""

    name: str
    maturity: ChannelMaturity

    def send(self, message: DispatchMessage) -> TransportResult:
        """Attempt one delivery strictly outside any SQLite transaction."""
        ...

    def reconcile(
        self,
        *,
        organization_id: str,
        channel: ExternalChannel,
        idempotency_key: str,
        provider_ref: str | None,
    ) -> TransportResult | None:
        """Optionally query outbound provider status for an unknown outcome."""
        ...


class RehearsalTransport:
    """Built-in local dry-run transport that never sends external traffic."""

    name: str = "rehearsal"
    maturity: ChannelMaturity = "locally_tested"

    def send(self, message: DispatchMessage) -> TransportResult:
        """Accept synthetic rehearsal dispatches locally without network I/O."""
        if not message.rehearsal:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="rehearsal_only",
            )
        return TransportResult(
            outcome="provider_accepted",
            provider_name=self.name,
            reason="rehearsal_accepted",
            provider_ref=f"rehearsal:{message.dispatch_id[:16]}",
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
        """Rehearsal transport has no external polling state."""
        return None


DEFAULT_REHEARSAL_TRANSPORT = RehearsalTransport()


@dataclass(frozen=True)
class ClaimedDispatch:
    """In-memory handle for a claimed outbox row while running outside SQLite locks."""

    dispatch_id: str
    notice_id: str
    organization_id: str
    branch_id: str
    customer_id: str | None
    award_id: str | None
    purpose: NoticePurpose
    delivery_strategy: DeliveryStrategy
    channel: ExternalChannel
    attempt_no: int
    destination_version: int
    consent_version: int
    idempotency_key: str
    message: DispatchMessage
    started_ts: int


# ---------------------------------------------------------------------------
# Pydantic command schemas (portal + staff)
# ---------------------------------------------------------------------------


class PortalRewardNoticesList(Input):
    """List the signed-in titular's local reward inbox notices."""

    action: Literal["reward_notices_list"]
    before: Version | None = None


class PortalRewardNoticeRead(Input):
    """Mark one local reward inbox notice as read without consuming the award."""

    action: Literal["reward_notice_read"]
    notice_id: Identifier


class StaffPolicyRead(Input):
    """Read organization reward dispatch policy and channel readiness."""

    action: Literal["policy"]
    branch_id: Identifier


class StaffQueueRead(Input):
    """List paginated branch reward notices without decrypting private profiles."""

    action: Literal["queue"]
    branch_id: Identifier
    campaign_id: Identifier | None = None
    state: NoticeState | None = None
    before: Version | None = None


class StaffNoticeDetailRead(Input):
    """Inspect one reward notice, its dispatches, attempts, events, and manual logs."""

    action: Literal["detail"]
    branch_id: Identifier
    notice_id: Identifier


class StaffMetricsRead(Input):
    """Read aggregated non-PII queue, latency, failure, and health metrics."""

    action: Literal["metrics"]
    branch_id: Identifier


StaffNoticeRead = Annotated[
    StaffPolicyRead | StaffQueueRead | StaffNoticeDetailRead | StaffMetricsRead,
    Field(discriminator="action"),
]


class StaffConfigurePolicy(Input):
    """Update organization dispatch switches, rehearsal allowlist, quiet hours, and caps."""

    action: Literal["configure_policy"]
    branch_id: Identifier
    version: int = Field(ge=0, lt=2**63)
    dispatcher_enabled: bool = False
    paused: bool = True
    rehearsal: bool = True
    rehearsal_customers: list[Identifier] = Field(default_factory=list, max_length=32)
    email_enabled: bool = False
    sms_enabled: bool = False
    whatsapp_enabled: bool = False
    push_enabled: bool = False
    quiet_start_hour: int = Field(default=22, ge=0, le=23)
    quiet_end_hour: int = Field(default=8, ge=0, le=23)
    quiet_expiry_policy: QuietExpiryPolicy = "suppress_if_expired"
    per_customer_daily_cap: int = Field(default=3, ge=1, le=20)
    per_org_hourly_cap: int = Field(default=60, ge=1, le=1000)
    reconnect_ramp_per_tick: int = Field(default=5, ge=1, le=25)
    attempt_retention_days: int = Field(default=90, ge=7, le=365)


class StaffReconcileRestore(Input):
    """Explicitly acknowledge post-restore reconciliation before unpausing dispatch."""

    action: Literal["reconcile_restore"]
    branch_id: Identifier
    version: Version
    confirmed: Literal[True]


class StaffApproveNotice(Input):
    """Approve a pending_review or unconfigured notice to enqueue external dispatch."""

    action: Literal["approve"]
    branch_id: Identifier
    notice_id: Identifier
    version: Version


class StaffDispatchNow(Input):
    """Manually execute one approved notice outside SQLite locks (manual mode)."""

    action: Literal["dispatch_now"]
    branch_id: Identifier
    notice_id: Identifier
    version: Version


class StaffCancelNotice(Input):
    """Cancel pending external dispatches for a notice without altering the award."""

    action: Literal["cancel"]
    branch_id: Identifier
    notice_id: Identifier
    version: Version
    reason: Literal["owner_cancelled", "customer_in_person", "superseded"]
    confirmed: Literal[True]


class StaffResolveUnknown(Input):
    """Resolve an ambiguous unknown_outcome dispatch after manual verification."""

    action: Literal["resolve_unknown"]
    branch_id: Identifier
    dispatch_id: Identifier
    resolution: Literal["confirmed_external", "cancel_no_resend"]
    confirmed: Literal[True]


class StaffResendNotice(Input):
    """Intentionally create a new authorized notice occurrence with strict guardrails."""

    action: Literal["resend"]
    branch_id: Identifier
    award_id: Identifier
    reason: Literal["customer_requested", "destination_updated", "previous_failed"]
    channel: ExternalChannel | None = None
    confirmed: Literal[True]


class StaffScheduleReminder(Input):
    """Opt-in reminder for an available unexpired award when customer consented."""

    action: Literal["schedule_reminder"]
    branch_id: Identifier
    award_id: Identifier
    confirmed: Literal[True]


class StaffLogManualContact(Input):
    """Record an independent owner phone or in-person contact follow-up."""

    action: Literal["log_manual_contact"]
    branch_id: Identifier
    award_id: Identifier
    channel: ManualContactChannel
    outcome: ManualContactOutcome
    next_step: ManualContactNextStep
    external_data_exit_acknowledged: bool = False

    @model_validator(mode="after")
    def validate_external_exit(self) -> StaffLogManualContact:
        """Require explicit data-exit acknowledgment for phone or external app contact."""
        if (
            self.channel in ("phone_call", "external_app")
            and not self.external_data_exit_acknowledged
        ):
            raise ValueError(
                "External contact requires explicit data-exit acknowledgment"
            )
        return self


class StaffPruneAttempts(Input):
    """Prune sanitized technical attempt metadata older than the configured retention."""

    action: Literal["prune_attempts"]
    branch_id: Identifier


StaffNoticeWrite = Annotated[
    StaffConfigurePolicy
    | StaffReconcileRestore
    | StaffApproveNotice
    | StaffDispatchNow
    | StaffCancelNotice
    | StaffResolveUnknown
    | StaffResendNotice
    | StaffScheduleReminder
    | StaffLogManualContact
    | StaffPruneAttempts,
    Field(discriminator="action"),
]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def ensure_installation_id(conn: sqlite3.Connection, ts: int | None = None) -> str:
    """Return the persistent installation identifier, creating it once on first write."""
    row = conn.execute(
        "SELECT installation_id FROM reward_installation WHERE id=1"
    ).fetchone()
    if row is not None:
        return str(row["installation_id"])
    stamp = now() if ts is None else ts
    inst_id = secrets.token_hex(16)
    conn.execute(
        "INSERT OR IGNORE INTO reward_installation(id, installation_id, created_ts) VALUES (1, ?, ?)",
        (inst_id, stamp),
    )
    row = conn.execute(
        "SELECT installation_id FROM reward_installation WHERE id=1"
    ).fetchone()
    assert row is not None
    return str(row["installation_id"])


def read_installation_id(conn: sqlite3.Connection) -> str | None:
    """Read the persistent installation identifier without writing."""
    row = conn.execute(
        "SELECT installation_id FROM reward_installation WHERE id=1"
    ).fetchone()
    return str(row["installation_id"]) if row is not None else None


def _default_policy(org: str) -> Row:
    return {
        "organization_id": org,
        "version": 0,
        "dispatcher_enabled": False,
        "paused": True,
        "restore_frozen": False,
        "rehearsal": True,
        "rehearsal_customers": [],
        "email_enabled": False,
        "sms_enabled": False,
        "whatsapp_enabled": False,
        "push_enabled": False,
        "quiet_start_hour": 22,
        "quiet_end_hour": 8,
        "quiet_expiry_policy": "suppress_if_expired",
        "per_customer_daily_cap": 3,
        "per_org_hourly_cap": 60,
        "reconnect_ramp_per_tick": 5,
        "attempt_retention_days": 90,
        "updated_ts": None,
    }


def load_policy(conn: sqlite3.Connection, org: str) -> Row:
    """Read the effective dispatch policy for an organization without writing."""
    row = conn.execute(
        """SELECT organization_id, version, dispatcher_enabled, paused, restore_frozen,
                  rehearsal, rehearsal_customers,
                  email_enabled, sms_enabled, whatsapp_enabled, push_enabled,
                  quiet_start_hour, quiet_end_hour, quiet_expiry_policy,
                  per_customer_daily_cap, per_org_hourly_cap,
                  reconnect_ramp_per_tick, attempt_retention_days, updated_ts
           FROM reward_dispatch_policy WHERE organization_id=?""",
        (org,),
    ).fetchone()
    if row is None:
        return _default_policy(org)
    try:
        allowlist = json.loads(str(row["rehearsal_customers"]))
        if not isinstance(allowlist, list):
            allowlist = []
    except json.JSONDecodeError:
        allowlist = []
    return {
        "organization_id": str(row["organization_id"]),
        "version": int(row["version"]),
        "dispatcher_enabled": bool(row["dispatcher_enabled"]),
        "paused": bool(row["paused"]),
        "restore_frozen": bool(row["restore_frozen"]),
        "rehearsal": bool(row["rehearsal"]),
        "rehearsal_customers": [str(item) for item in allowlist],
        "email_enabled": bool(row["email_enabled"]),
        "sms_enabled": bool(row["sms_enabled"]),
        "whatsapp_enabled": bool(row["whatsapp_enabled"]),
        "push_enabled": bool(row["push_enabled"]),
        "quiet_start_hour": int(row["quiet_start_hour"]),
        "quiet_end_hour": int(row["quiet_end_hour"]),
        "quiet_expiry_policy": str(row["quiet_expiry_policy"]),
        "per_customer_daily_cap": int(row["per_customer_daily_cap"]),
        "per_org_hourly_cap": int(row["per_org_hourly_cap"]),
        "reconnect_ramp_per_tick": int(row["reconnect_ramp_per_tick"]),
        "attempt_retention_days": int(row["attempt_retention_days"]),
        "updated_ts": int(row["updated_ts"]),
    }


def _policy_channel_enabled(policy: Row, channel: ExternalChannel) -> bool:
    return bool(policy.get(f"{channel}_enabled", False))


def _ordered_external_channels(
    preferred_channel: str | None,
) -> tuple[ExternalChannel, ...]:
    if preferred_channel in EXTERNAL_PRIORITY:
        preferred: ExternalChannel = preferred_channel
        return (preferred, *(ch for ch in EXTERNAL_PRIORITY if ch != preferred))
    return EXTERNAL_PRIORITY


def _idempotency_key(
    installation_id: str,
    subject_key: str,
    purpose: NoticePurpose,
    occurrence: int,
    channel: ExternalChannel,
) -> str:
    return f"{installation_id}:{subject_key}:{purpose}:{occurrence}:{channel}"


def _primary_block_reason(
    summary: Row, purpose: ContactPurpose, preferred_channel: str | None
) -> str:
    elig: dict[str, Row] = summary["eligibility"][purpose]
    if preferred_channel in EXTERNAL_PRIORITY:
        pref_decision = elig.get(str(preferred_channel))
        if pref_decision and not pref_decision["eligible"]:
            return str(pref_decision["reason"])
    reasons = [
        str(elig[ch]["reason"]) for ch in EXTERNAL_PRIORITY if not elig[ch]["eligible"]
    ]
    for candidate in _CUSTOMER_BLOCK_PRIORITY:
        if candidate in reasons:
            return candidate
    return "no_destination"


def _create_dispatch_row_in_tx(
    conn: sqlite3.Connection,
    *,
    notice_id: str,
    installation_id: str,
    subject_key: str,
    purpose: NoticePurpose,
    occurrence: int,
    org: str,
    branch: str,
    channel: ExternalChannel,
    priority: int,
    state: DispatchState,
    destination_version: int,
    consent_version: int,
    rehearsal: bool,
    last_reason: str | None,
    ts: int,
) -> str | None:
    idem = _idempotency_key(installation_id, subject_key, purpose, occurrence, channel)
    existing = conn.execute(
        "SELECT id FROM reward_notice_dispatch WHERE notice_id=? AND channel=?",
        (notice_id, channel),
    ).fetchone()
    if existing is not None:
        return None
    dispatch_id = secrets.token_hex(16)
    conn.execute(
        """INSERT INTO reward_notice_dispatch (
               id, notice_id, organization_id, branch_id, channel, priority,
               idempotency_key, state, destination_version, consent_version,
               attempt_count, max_attempts, next_attempt_ts,
               lease_owner, lease_expires_ts, provider_name, provider_ref,
               rehearsal, last_reason, last_attempt_ts, accepted_ts, confirmed_ts,
               created_ts, updated_ts
           ) VALUES (
               ?, ?, ?, ?, ?, ?,
               ?, ?, ?, ?,
               0, ?, ?,
               NULL, NULL, NULL, NULL,
               ?, ?, NULL, NULL, NULL,
               ?, ?
           )""",
        (
            dispatch_id,
            notice_id,
            org,
            branch,
            channel,
            priority,
            idem,
            state,
            destination_version,
            consent_version,
            DEFAULT_MAX_ATTEMPTS,
            ts if state == "queued" else 0,
            int(rehearsal),
            _sanitize_reason(last_reason),
            ts,
            ts,
        ),
    )
    return dispatch_id


def _select_channels_for_notice(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    *,
    purpose: NoticePurpose,
    notice_mode: NoticeMode,
    delivery_strategy: DeliveryStrategy,
    policy: Row,
    preferred_override: ExternalChannel | None = None,
) -> tuple[list[tuple[ExternalChannel, int, int]], str | None, bool]:
    """Return (selected [(channel, dest_ver, consent_ver)], block_reason, any_enabled)."""
    if notice_mode == "local_only":
        return [], "local_only", False
    if not settings.private_profiles:
        return [], "private_profiles_disabled", False

    profile_row = conn.execute(
        f"""SELECT organization_id, branch_id, customer_id, profile_ref,
                   enc_version, key_id, nonce, ciphertext, version,
                   phone_version, email_version, has_phone, has_email,
                   whatsapp_available, preferred_channel,
                   revalidation_required, assisted_pending
            FROM customer_private_profile
            WHERE {_SCOPE} AND customer_id=?""",
        (org, branch, customer_id),
    ).fetchone()
    preferred = preferred_override or (
        str(profile_row["preferred_channel"])
        if profile_row is not None and profile_row["preferred_channel"] is not None
        else None
    )
    summary = contact_preferences.contact_summary(
        conn,
        settings,
        org,
        branch,
        customer_id,
        profile_row=profile_row,
    )
    elig_map: dict[str, Row] = summary["eligibility"][purpose]
    ordered = _ordered_external_channels(preferred)
    eligible_all: list[tuple[ExternalChannel, int, int]] = []
    for ch in ordered:
        dec = elig_map[ch]
        if dec["eligible"]:
            eligible_all.append(
                (ch, int(dec["destination_version"]), int(dec["consent_version"]))
            )
    if not eligible_all:
        return [], _primary_block_reason(summary, purpose, preferred), False

    enabled_eligible = [
        item for item in eligible_all if _policy_channel_enabled(policy, item[0])
    ]
    if not enabled_eligible:
        if notice_mode == "manual":
            selected = (
                [eligible_all[0]]
                if delivery_strategy == "preferred_with_fallback"
                else eligible_all
            )
            return selected, "provider_not_configured", False
        return [], "provider_not_configured", False

    selected = (
        [enabled_eligible[0]]
        if delivery_strategy == "preferred_with_fallback"
        else enabled_eligible
    )
    return selected, None, True


def on_award_available_in_tx(
    conn: sqlite3.Connection,
    settings: Settings | None,
    org: str,
    branch: str,
    *,
    campaign_id: str,
    award_id: str,
    member_id: str,
    reward_id: str,
    expires_ts: int,
    rules: Rules,
    now_ts: int,
    actor_id: str | None = None,
) -> str | None:
    """Create local portal inbox notice and idempotent logical outbox intent on available."""
    link = conn.execute(
        f"SELECT customer_id FROM loyalty_link WHERE {_SCOPE} AND member_id=?",
        (org, branch, member_id),
    ).fetchone()
    if link is None:
        return None
    customer_id = str(link["customer_id"])
    installation_id = ensure_installation_id(conn, now_ts)
    subject_key = award_id
    purpose: NoticePurpose = "award_available"
    occurrence = 1

    existing = conn.execute(
        """SELECT id FROM reward_notice
           WHERE installation_id=? AND subject_key=? AND purpose=? AND occurrence=?""",
        (installation_id, subject_key, purpose, occurrence),
    ).fetchone()
    if existing is not None:
        return str(existing["id"])

    # 1. Create persistent local portal inbox item whenever a portal account exists
    # and the titular has not explicitly opted out of portal award notices.
    portal_notice_id: str | None = None
    has_portal = (
        conn.execute(
            "SELECT 1 FROM portal_account WHERE customer_id=?", (customer_id,)
        ).fetchone()
        is not None
    )
    if has_portal:
        portal_consent = conn.execute(
            f"""SELECT granted, revalidation_required FROM customer_contact_consent
                WHERE {_SCOPE} AND customer_id=? AND purpose='award_available' AND channel='portal'""",
            (org, branch, customer_id),
        ).fetchone()
        portal_allowed = portal_consent is None or (
            bool(portal_consent["granted"])
            and not bool(portal_consent["revalidation_required"])
        )
        if portal_allowed:
            portal_notice_id = secrets.token_hex(16)
            conn.execute(
                """INSERT OR IGNORE INTO reward_portal_notice (
                       id, organization_id, branch_id, customer_id,
                       campaign_id, award_id, subject_key, purpose, occurrence,
                       reward_id, expires_ts, status, created_ts, read_ts, updated_ts
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, NULL, ?)""",
                (
                    portal_notice_id,
                    org,
                    branch,
                    customer_id,
                    campaign_id,
                    award_id,
                    subject_key,
                    purpose,
                    occurrence,
                    reward_id,
                    expires_ts,
                    now_ts,
                    now_ts,
                ),
            )
            found_pn = conn.execute(
                "SELECT id FROM reward_portal_notice WHERE subject_key=? AND purpose=? AND occurrence=?",
                (subject_key, purpose, occurrence),
            ).fetchone()
            portal_notice_id = str(found_pn["id"]) if found_pn is not None else None

    # 2. Evaluate external channels via the single authoritative eligibility gate.
    policy = load_policy(conn, org)
    selected: list[tuple[ExternalChannel, int, int]] = []
    block_reason: str | None = None
    any_enabled = False
    if settings is not None:
        selected, block_reason, any_enabled = _select_channels_for_notice(
            conn,
            settings,
            org,
            branch,
            customer_id,
            purpose=purpose,
            notice_mode=rules.notice_mode,
            delivery_strategy=rules.delivery_strategy,
            policy=policy,
        )
    else:
        block_reason = (
            "local_only"
            if rules.notice_mode == "local_only"
            else "private_profiles_disabled"
        )

    notice_state: NoticeState
    notice_reason: str | None
    dispatch_state: DispatchState | None = None
    if not selected:
        notice_state = "portal_only"
        notice_reason = block_reason or "no_destination"
    elif rules.notice_mode == "manual":
        notice_state = "pending_review"
        notice_reason = (
            "manual_review_required" if any_enabled else "provider_not_configured"
        )
        dispatch_state = "pending_review"
    else:
        notice_state = "queued"
        notice_reason = (
            "dispatcher_paused"
            if (policy["paused"] or not policy["dispatcher_enabled"])
            else None
        )
        dispatch_state = "queued"

    notice_id = secrets.token_hex(16)
    conn.execute(
        """INSERT INTO reward_notice (
               id, installation_id, organization_id, branch_id,
               campaign_id, award_id, subject_key, member_id, customer_id,
               purpose, occurrence, notice_mode, delivery_strategy,
               state, portal_notice_id, reason, version, expires_ts,
               approved_by, approved_ts, created_ts, updated_ts
           ) VALUES (
               ?, ?, ?, ?,
               ?, ?, ?, ?, ?,
               ?, ?, ?, ?,
               ?, ?, ?, 1, ?,
               NULL, NULL, ?, ?
           )""",
        (
            notice_id,
            installation_id,
            org,
            branch,
            campaign_id,
            award_id,
            subject_key,
            member_id,
            customer_id,
            purpose,
            occurrence,
            rules.notice_mode,
            rules.delivery_strategy,
            notice_state,
            portal_notice_id,
            _sanitize_reason(notice_reason),
            expires_ts,
            now_ts,
            now_ts,
        ),
    )
    if dispatch_state is not None:
        for priority, (ch, dest_ver, consent_ver) in enumerate(selected):
            _create_dispatch_row_in_tx(
                conn,
                notice_id=notice_id,
                installation_id=installation_id,
                subject_key=subject_key,
                purpose=purpose,
                occurrence=occurrence,
                org=org,
                branch=branch,
                channel=ch,
                priority=priority,
                state=dispatch_state,
                destination_version=dest_ver,
                consent_version=consent_ver,
                rehearsal=bool(policy["rehearsal"]),
                last_reason=notice_reason,
                ts=now_ts,
            )
    _log_event(
        conn,
        notice_id=notice_id,
        org=org,
        branch=branch,
        ts=now_ts,
        actor_kind="system",
        actor_id=None,
        action="created",
        channel="portal" if portal_notice_id is not None and not selected else None,
        reason=notice_reason or "award_available",
    )
    return notice_id


# ---------------------------------------------------------------------------
# Projections for campaigns.review, portal inbox, and rights export
# ---------------------------------------------------------------------------


def next_action_for_award(
    *,
    award_state: str,
    notice_state: str | None,
    notice_reason: str | None,
    policy_paused: bool,
    worker_available: bool,
) -> str:
    """Compute a single unambiguous next operator action for a campaign award row."""
    if award_state == "redeemed":
        return "view_receipt"
    if award_state == "expired":
        return "award_expired"
    if award_state == "corrected":
        return "award_corrected"
    if award_state == "earned":
        return "issue_award"
    if notice_state is None:
        return "log_manual_contact"
    if notice_state == "pending_review":
        if notice_reason == "provider_not_configured":
            return "configure_channel"
        return "review_notice"
    if notice_state in ("queued", "sending"):
        if not worker_available:
            return "dispatch_manual"
        if policy_paused:
            return "unpause_dispatcher"
        return "await_dispatch"
    if notice_state == "transient_failed":
        return "retry_pending"
    if notice_state == "unknown_outcome":
        return "reconcile_notice"
    if notice_state in ("provider_accepted", "delivery_confirmed"):
        return "await_pickup"
    if notice_reason == "provider_not_configured":
        return "configure_channel"
    return "log_manual_contact"


def review_awards_projection(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    campaign_id: str,
    now_ts: int,
    *,
    role: str,
    worker_available: bool = False,
) -> list[Row]:
    """Build actor-scoped campaign award rows in one indexed query with zero decryption."""
    policy = load_policy(conn, org)
    policy_paused = (
        bool(policy["paused"])
        or not bool(policy["dispatcher_enabled"])
        or bool(policy["restore_frozen"])
    )
    rows = conn.execute(
        """SELECT a.id, a.slot, a.reward_id,
                  CASE WHEN a.state IN ('earned','available') AND a.expires<=?
                       THEN 'expired' ELSE a.state END AS state,
                  a.expires, a.receipt,
                  c.id AS customer_id,
                  c.name AS alias,
                  EXISTS(SELECT 1 FROM portal_account pa WHERE pa.customer_id=c.id) AS has_portal_account,
                  n.id AS notice_id,
                  n.state AS notice_state,
                  n.reason AS notice_reason,
                  n.notice_mode AS notice_mode,
                  n.delivery_strategy AS delivery_strategy,
                  n.occurrence AS notice_occurrence,
                  n.version AS notice_version,
                  pn.read_ts AS portal_read_ts,
                  (SELECT d.channel FROM reward_notice_dispatch d
                   WHERE d.notice_id=n.id ORDER BY coalesce(d.last_attempt_ts, d.updated_ts) DESC LIMIT 1) AS last_channel,
                  (SELECT max(d.last_attempt_ts) FROM reward_notice_dispatch d
                   WHERE d.notice_id=n.id) AS last_attempt_ts,
                  (SELECT count(*) FROM reward_manual_contact mc
                   WHERE mc.award_id=a.id) AS manual_contacts_count,
                  v.id AS voucher_id,
                  v.expires_ts AS voucher_expires,
                  v.issued_ts AS voucher_issued_ts,
                  v.evidence_ref AS voucher_evidence_ref
           FROM campaign_award a
           LEFT JOIN loyalty_link l
             ON l.organization_id=? AND l.branch_id=? AND l.member_id=a.member
           LEFT JOIN customer c
             ON c.organization_id=? AND c.branch_id=? AND c.id=l.customer_id
           LEFT JOIN reward_notice n
             ON n.id=(
                 SELECT rn.id FROM reward_notice rn
                 WHERE rn.award_id=a.id AND rn.purpose='award_available'
                 ORDER BY rn.occurrence DESC LIMIT 1
             )
           LEFT JOIN reward_portal_notice pn
             ON pn.id=n.portal_notice_id
           LEFT JOIN campaign_award_voucher v
             ON v.award_id=a.id AND v.state='active' AND v.expires_ts>?
           WHERE a.campaign=?
           ORDER BY a.rowid ASC""",
        (now_ts, org, branch, org, branch, now_ts, campaign_id),
    ).fetchall()

    is_owner = role == "owner"
    result: list[Row] = []
    for row in rows:
        voucher_summary: Row | None = (
            {
                "id": str(row["voucher_id"]),
                "expires": int(row["voucher_expires"]),
                "issued_ts": int(row["voucher_issued_ts"]),
                "evidence_ref": str(row["voucher_evidence_ref"]),
            }
            if row["voucher_id"] is not None
            else None
        )
        item: Row = {
            "id": str(row["id"]),
            "slot": int(row["slot"]),
            "reward_id": str(row["reward_id"]),
            "state": str(row["state"]),
            "expires": int(row["expires"]),
            "receipt": row["receipt"],
            "alias": str(row["alias"]) if row["alias"] is not None else None,
            "voucher": voucher_summary,
        }
        if is_owner:
            notice_summary: Row | None = None
            notice_state = (
                str(row["notice_state"]) if row["notice_state"] is not None else None
            )
            notice_reason = (
                str(row["notice_reason"]) if row["notice_reason"] is not None else None
            )
            if row["notice_id"] is not None:
                notice_summary = {
                    "id": str(row["notice_id"]),
                    "version": int(row["notice_version"]),
                    "state": notice_state,
                    "reason": notice_reason,
                    "notice_mode": str(row["notice_mode"]),
                    "delivery_strategy": str(row["delivery_strategy"]),
                    "occurrence": int(row["notice_occurrence"]),
                    "last_channel": row["last_channel"],
                    "last_attempt_ts": row["last_attempt_ts"],
                    "portal_read_ts": row["portal_read_ts"],
                    "manual_contacts_count": int(row["manual_contacts_count"] or 0),
                    "next_action": next_action_for_award(
                        award_state=str(row["state"]),
                        notice_state=notice_state,
                        notice_reason=notice_reason,
                        policy_paused=policy_paused,
                        worker_available=worker_available,
                    ),
                }
            item["customer_id"] = (
                str(row["customer_id"]) if row["customer_id"] is not None else None
            )
            item["has_portal_account"] = bool(row["has_portal_account"])
            item["notice"] = notice_summary
            item["next_action"] = (
                notice_summary["next_action"]
                if notice_summary is not None
                else next_action_for_award(
                    award_state=str(row["state"]),
                    notice_state=None,
                    notice_reason=None,
                    policy_paused=policy_paused,
                    worker_available=worker_available,
                )
            )
        result.append(item)
    return result


def portal_unread_count(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> int:
    """Count unread active local portal reward notices using the inbox index."""
    row = conn.execute(
        f"""SELECT count(*) FROM reward_portal_notice
            WHERE {_SCOPE} AND customer_id=? AND status='active' AND read_ts IS NULL""",
        (org, branch, customer_id),
    ).fetchone()
    return int(row[0]) if row is not None else 0


def portal_list_notices_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    before: int | None = None,
    now_ts: int | None = None,
    held: bool = False,
) -> Row:
    """Return the signed-in titular's local reward inbox without exposing proofs or peers."""
    stamp = now() if now_ts is None else now_ts
    cursor = before or 2**63 - 1
    rows = conn.execute(
        """SELECT pn.rowid AS seq, pn.id, pn.campaign_id, pn.award_id, pn.purpose,
                   pn.occurrence, pn.reward_id, pn.expires_ts, pn.status,
                   pn.created_ts, pn.read_ts,
                   c.rules AS campaign_rules,
                   c.program AS campaign_program,
                   c.host AS campaign_host,
                   a.state AS raw_award_state,
                   a.expires AS live_expires,
                   a.receipt AS award_receipt
            FROM reward_portal_notice pn
            JOIN campaign c ON c.id=pn.campaign_id
            LEFT JOIN campaign_award a ON a.id=pn.award_id
            WHERE pn.organization_id=? AND pn.branch_id=? AND pn.customer_id=? AND pn.rowid<?
            ORDER BY pn.rowid DESC LIMIT 26""",
        (org, branch, customer_id, cursor),
    ).fetchall()

    reward_names_cache: dict[tuple[str, int], dict[str, str]] = {}
    items: list[Row] = []
    for row in rows[:25]:
        try:
            rules_obj = json.loads(str(row["campaign_rules"]))
            campaign_name = str(rules_obj.get("name", ""))
        except json.JSONDecodeError:
            campaign_name = ""
        prog_key = (str(row["campaign_host"]), int(row["campaign_program"]))
        if prog_key not in reward_names_cache:
            prog_row = conn.execute(
                """SELECT config FROM loyalty_program
                   WHERE organization_id=? AND branch_id=? AND version=?""",
                (org, prog_key[0], prog_key[1]),
            ).fetchone()
            names_map: dict[str, str] = {}
            if prog_row is not None:
                try:
                    cfg = json.loads(str(prog_row["config"]))
                    for rew in cfg.get("rewards", []):
                        if isinstance(rew, dict) and "id" in rew and "name" in rew:
                            names_map[str(rew["id"])] = str(rew["name"])
                except json.JSONDecodeError:
                    pass
            reward_names_cache[prog_key] = names_map

        award_state: str | None = None
        expires_ts = int(row["expires_ts"])
        if row["raw_award_state"] is not None:
            raw_state = str(row["raw_award_state"])
            expires_ts = int(row["live_expires"])
            if raw_state in ("earned", "available") and expires_ts <= stamp:
                award_state = "expired"
            else:
                award_state = raw_state
        reward_id = str(row["reward_id"]) if row["reward_id"] is not None else None
        reward_name = (
            reward_names_cache[prog_key].get(reward_id, reward_id)
            if reward_id is not None
            else None
        )
        items.append(
            {
                "seq": int(row["seq"]),
                "id": str(row["id"]),
                "campaign_id": str(row["campaign_id"]),
                "campaign_name": campaign_name,
                "award_id": row["award_id"],
                "purpose": str(row["purpose"]),
                "occurrence": int(row["occurrence"]),
                "reward_id": reward_id,
                "reward_name": reward_name,
                "status": str(row["status"]),
                "award_state": award_state,
                "expires_ts": expires_ts,
                "receipt": row["award_receipt"],
                "has_proof": bool(award_state == "available" and not held),
                "created_ts": int(row["created_ts"]),
                "read_ts": row["read_ts"],
            }
        )
    return {
        "items": items,
        "unread_count": portal_unread_count(conn, org, branch, customer_id),
        "next": items[-1]["seq"] if len(rows) > 25 else None,
    }


def portal_mark_read_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    notice_id: str,
    *,
    now_ts: int | None = None,
) -> Row:
    """Mark one local portal notice read without modifying or consuming the award."""
    stamp = now() if now_ts is None else now_ts
    row = conn.execute(
        f"""SELECT id, read_ts FROM reward_portal_notice
            WHERE id=? AND {_SCOPE} AND customer_id=?""",
        (notice_id, org, branch, customer_id),
    ).fetchone()
    if row is None:
        raise Refusal(404, "not_found")
    if row["read_ts"] is None:
        conn.execute(
            """UPDATE reward_portal_notice
               SET read_ts=?, updated_ts=?
               WHERE id=?""",
            (stamp, stamp, notice_id),
        )
        linked = conn.execute(
            "SELECT id FROM reward_notice WHERE portal_notice_id=?", (notice_id,)
        ).fetchone()
        if linked is not None:
            _log_event(
                conn,
                notice_id=str(linked["id"]),
                org=org,
                branch=branch,
                ts=stamp,
                actor_kind="titular",
                actor_id=None,
                action="portal_read",
                channel="portal",
                reason="self_service",
            )
        read_ts = stamp
    else:
        read_ts = int(row["read_ts"])
    return {"id": notice_id, "read_ts": read_ts}


# ---------------------------------------------------------------------------
# Quiet hours, backoff, and 3-phase claim / execute / record engine
# ---------------------------------------------------------------------------


def _quiet_hours_end_ts(
    now_ts: int, tz_name: str, quiet_start: int, quiet_end: int
) -> int | None:
    """Return local Unix timestamp when quiet hours end if currently quiet, else None."""
    if quiet_start == quiet_end:
        return None
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    local_dt = datetime.fromtimestamp(now_ts, zone)
    hour = local_dt.hour
    if quiet_start > quiet_end:
        in_quiet = hour >= quiet_start or hour < quiet_end
        if not in_quiet:
            return None
        target_date = (
            local_dt.date() + timedelta(days=1)
            if hour >= quiet_start
            else local_dt.date()
        )
    else:
        in_quiet = quiet_start <= hour < quiet_end
        if not in_quiet:
            return None
        target_date = local_dt.date()
    end_dt = datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        quiet_end,
        0,
        0,
        tzinfo=zone,
    )
    return int(end_dt.timestamp())


def _compute_backoff_seconds(attempt_no: int, retry_after_seconds: int | None) -> int:
    """Compute bounded exponential backoff with +/- 20% CSPRNG jitter."""
    base = min(3600, 60 * (2 ** max(0, attempt_no - 1)))
    if retry_after_seconds is not None and retry_after_seconds > base:
        base = min(7200, retry_after_seconds)
    spread = max(1, base // 5)
    jitter = secrets.randbelow(2 * spread + 1) - spread
    return max(30, base + jitter)


def _recover_expired_leases_in_tx(conn: sqlite3.Connection, now_ts: int) -> int:
    """Transition crashed in-flight dispatches with expired leases to unknown_outcome."""
    rows = conn.execute(
        """SELECT id, notice_id, organization_id, branch_id, channel
           FROM reward_notice_dispatch
           WHERE state='sending' AND lease_expires_ts<=?
           LIMIT 50""",
        (now_ts,),
    ).fetchall()
    recovered = 0
    for row in rows:
        did = str(row["id"])
        nid = str(row["notice_id"])
        org = str(row["organization_id"])
        branch = str(row["branch_id"])
        channel = str(row["channel"])
        cur = conn.execute(
            """UPDATE reward_notice_dispatch
               SET state='unknown_outcome', lease_owner=NULL, lease_expires_ts=NULL,
                   last_reason='lease_expired_after_crash', updated_ts=?
               WHERE id=? AND state='sending'""",
            (now_ts, did),
        )
        if cur.rowcount > 0:
            recovered += 1
            _log_event(
                conn,
                notice_id=nid,
                org=org,
                branch=branch,
                ts=now_ts,
                actor_kind="system",
                actor_id=None,
                action="lease_recovered",
                channel=channel,
                reason="lease_expired_after_crash",
            )
            recompute_notice_state_in_tx(
                conn, nid, now_ts, reason_override="lease_expired_after_crash"
            )
    return recovered


def _decrypt_destination_for_dispatch(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    channel: ExternalChannel,
) -> tuple[str | None, str | None, str | None]:
    """Return (destination, customer_timezone, error_reason) in memory only."""
    if channel == "push":
        return push_subscriptions.decrypt_active_subscriptions_for_dispatch(
            conn, settings, org, branch, customer_id
        )
    row = conn.execute(
        f"""SELECT organization_id, branch_id, customer_id,
                   enc_version, key_id, nonce, ciphertext
            FROM customer_private_profile
            WHERE {_SCOPE} AND customer_id=?""",
        (org, branch, customer_id),
    ).fetchone()
    if row is None:
        return None, None, "no_destination"
    try:
        cipher = resolve_cipher(settings)
        payload = cipher.decrypt_json(
            CipherEnvelope(
                enc_version=int(row["enc_version"]),
                key_id=str(row["key_id"]),
                nonce=bytes(row["nonce"]),
                ciphertext=bytes(row["ciphertext"]),
            ),
            org_id=str(row["organization_id"]),
            branch_id=str(row["branch_id"]),
            customer_id=str(row["customer_id"]),
            record_type="profile",
            purpose=PURPOSE_PROFILE,
        )
    except KeyUnavailableError:
        return None, None, "encryption_key_unavailable"
    except DecryptionError:
        return None, None, "private_data_corrupt"
    dest_key = "email" if channel == "email" else "phone"
    dest_val = payload.get(dest_key)
    tz_val = payload.get("timezone")
    if not isinstance(dest_val, str) or not dest_val:
        return None, None, "no_destination"
    return dest_val, (str(tz_val) if isinstance(tz_val, str) else None), None


def _branch_held(conn: sqlite3.Connection, org: str, branch: str) -> bool:
    host_row = conn.execute(
        f"SELECT host_branch_id FROM loyalty_scope WHERE {_SCOPE}", (org, branch)
    ).fetchone()
    host = str(host_row[0]) if host_row is not None else branch
    hold_row = conn.execute(
        f"SELECT enabled FROM loyalty_hold WHERE {_SCOPE} ORDER BY seq DESC LIMIT 1",
        (org, host),
    ).fetchone()
    return bool(hold_row and hold_row[0])


def _claim_dispatches_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    worker_id: str,
    now_ts: int,
    max_batch: int = MAX_BATCH_SIZE,
    only_notice_id: str | None = None,
    only_org: str | None = None,
    allow_paused_manual: bool = False,
) -> list[ClaimedDispatch]:
    """Atomically claim up to max_batch due dispatches after full revalidation."""
    _recover_expired_leases_in_tx(conn, now_ts)
    limit = max(1, min(max_batch, MAX_BATCH_SIZE))
    filters = ["d.state IN ('queued','transient_failed')", "d.next_attempt_ts<=?"]
    params: list[object] = [now_ts]
    if only_notice_id is not None:
        filters.append("d.notice_id=?")
        params.append(only_notice_id)
    if only_org is not None:
        filters.append("d.organization_id=?")
        params.append(only_org)
    params.append(limit * 3)
    candidates = conn.execute(
        f"""SELECT d.id, d.notice_id, d.organization_id, d.branch_id, d.channel,
                   d.idempotency_key, d.state, d.attempt_count, d.max_attempts,
                   n.installation_id, n.campaign_id, n.award_id, n.customer_id,
                   n.purpose, n.delivery_strategy, n.expires_ts
            FROM reward_notice_dispatch d
            JOIN reward_notice n ON n.id=d.notice_id
            WHERE {" AND ".join(filters)}
            ORDER BY d.next_attempt_ts ASC, d.priority ASC, d.created_ts ASC
            LIMIT ?""",
        params,
    ).fetchall()
    if not candidates:
        return []

    policy_cache: dict[str, Row] = {}
    frozen_cache: dict[str, bool] = {}
    org_meta_cache: dict[str, tuple[str, str]] = {}
    branch_name_cache: dict[tuple[str, str], str] = {}
    org_claimed_counts: dict[str, int] = {}
    org_hourly_counts: dict[str, int] = {}
    customer_daily_counts: dict[tuple[str, str, str], int] = {}
    portal_url = _trusted_portal_url(settings)
    claimed: list[ClaimedDispatch] = []

    for row in candidates:
        if len(claimed) >= limit:
            break
        did = str(row["id"])
        nid = str(row["notice_id"])
        org = str(row["organization_id"])
        branch = str(row["branch_id"])
        channel: ExternalChannel = str(row["channel"])  # type: ignore[assignment]
        purpose: NoticePurpose = str(row["purpose"])  # type: ignore[assignment]
        strategy: DeliveryStrategy = str(row["delivery_strategy"])  # type: ignore[assignment]
        award_id = str(row["award_id"]) if row["award_id"] is not None else None
        customer_id = (
            str(row["customer_id"]) if row["customer_id"] is not None else None
        )

        if org not in policy_cache:
            policy_cache[org] = load_policy(conn, org)
        policy = policy_cache[org]
        if org not in frozen_cache:
            frozen_cache[org] = (
                conn.execute(
                    "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
                ).fetchone()
                is not None
            )
        if frozen_cache[org] or policy["restore_frozen"]:
            continue
        if not allow_paused_manual and (
            not policy["dispatcher_enabled"] or policy["paused"]
        ):
            continue
        if org_claimed_counts.get(org, 0) >= int(policy["reconnect_ramp_per_tick"]):
            continue

        # 1. Revalidate award state & expiry before touching private data.
        expires_ts = int(row["expires_ts"])
        if award_id is not None:
            award = conn.execute(
                "SELECT state, expires FROM campaign_award WHERE id=?", (award_id,)
            ).fetchone()
            if award is None:
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "cancelled",
                    "award_missing",
                    now_ts,
                )
                continue
            award_state = str(award["state"])
            expires_ts = int(award["expires"])
            if award_state == "redeemed":
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "cancelled",
                    "award_redeemed",
                    now_ts,
                )
                continue
            if award_state == "corrected":
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "cancelled",
                    "award_corrected",
                    now_ts,
                )
                continue
            if award_state != "available" or expires_ts <= now_ts:
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "expired",
                    "award_expired",
                    now_ts,
                )
                continue
        elif expires_ts <= now_ts:
            _transition_dispatch_terminal_in_tx(
                conn,
                did,
                nid,
                org,
                branch,
                channel,
                "expired",
                "notice_expired",
                now_ts,
            )
            continue

        if customer_id is None:
            _transition_dispatch_terminal_in_tx(
                conn,
                did,
                nid,
                org,
                branch,
                channel,
                "cancelled",
                "customer_erased",
                now_ts,
            )
            continue

        if _branch_held(conn, org, branch):
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET next_attempt_ts=?, last_reason='loyalty_held', updated_ts=?
                   WHERE id=?""",
                (now_ts + 300, now_ts, did),
            )
            continue

        if not _policy_channel_enabled(policy, channel):
            if _enqueue_authorized_fallback_in_tx(
                conn,
                settings,
                notice_id=nid,
                org=org,
                branch=branch,
                now_ts=now_ts,
                cause="channel_disabled",
            ):
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "cancelled",
                    "channel_disabled",
                    now_ts,
                )
                continue
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET next_attempt_ts=?, last_reason='provider_not_configured', updated_ts=?
                   WHERE id=?""",
                (now_ts + 300, now_ts, did),
            )
            continue

        # 2. Enforce rehearsal allowlist when rehearsal mode is active.
        rehearsal = bool(policy["rehearsal"])
        if rehearsal:
            allowlist = policy["rehearsal_customers"]
            if not allowlist:
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "suppressed",
                    "rehearsal_allowlist_empty",
                    now_ts,
                )
                continue
            if customer_id not in allowlist:
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "suppressed",
                    "rehearsal_not_allowlisted",
                    now_ts,
                )
                continue

        # 3. Authoritative eligibility check (consent, verification, suppressions, active, key).
        decision = contact_preferences.channel_eligibility(
            conn,
            settings,
            org,
            branch,
            customer_id,
            purpose,
            channel,
            org_frozen=False,
        )
        if not decision.eligible:
            if decision.reason in ("encryption_key_unavailable", "organization_frozen"):
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET next_attempt_ts=?, last_reason=?, updated_ts=?
                       WHERE id=?""",
                    (now_ts + 300, _sanitize_reason(decision.reason), now_ts, did),
                )
                recompute_notice_state_in_tx(
                    conn, nid, now_ts, reason_override=decision.reason
                )
            else:
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "suppressed",
                    decision.reason,
                    now_ts,
                    record_attempt=True,
                    destination_version=decision.destination_version,
                    consent_version=decision.consent_version,
                    idempotency_key=str(row["idempotency_key"]),
                    rehearsal=rehearsal,
                )
            continue

        # 4. Decrypt current verified destination in memory only.
        destination, cust_tz, dec_err = _decrypt_destination_for_dispatch(
            conn, settings, org, branch, customer_id, channel
        )
        if dec_err is not None or destination is None:
            if dec_err == "encryption_key_unavailable":
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET next_attempt_ts=?, last_reason='encryption_key_unavailable', updated_ts=?
                       WHERE id=?""",
                    (now_ts + 300, now_ts, did),
                )
            else:
                _transition_dispatch_terminal_in_tx(
                    conn,
                    did,
                    nid,
                    org,
                    branch,
                    channel,
                    "suppressed",
                    dec_err or "no_destination",
                    now_ts,
                )
            continue

        # 5. Quiet hours with explicit expiry policy.
        if org not in org_meta_cache:
            org_row = conn.execute(
                "SELECT name, timezone FROM organizations WHERE id=?", (org,)
            ).fetchone()
            org_meta_cache[org] = (
                (str(org_row["name"]), str(org_row["timezone"]))
                if org_row is not None
                else ("Store", "UTC")
            )
        org_name, org_tz = org_meta_cache[org]
        tz_name = cust_tz or org_tz
        quiet_end_ts = _quiet_hours_end_ts(
            now_ts,
            tz_name,
            int(policy["quiet_start_hour"]),
            int(policy["quiet_end_hour"]),
        )
        if quiet_end_ts is not None:
            if expires_ts > quiet_end_ts:
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET next_attempt_ts=?, last_reason='quiet_hours', updated_ts=?
                       WHERE id=?""",
                    (quiet_end_ts, now_ts, did),
                )
                continue
            q_policy = str(policy["quiet_expiry_policy"])
            if q_policy == "suppress_if_expired":
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET next_attempt_ts=?, last_reason='quiet_hours', updated_ts=?
                       WHERE id=?""",
                    (quiet_end_ts, now_ts, did),
                )
                continue
            if q_policy == "defer_to_manual":
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET state='pending_review', next_attempt_ts=0,
                           last_reason='expires_during_quiet_hours', updated_ts=?
                       WHERE id=?""",
                    (now_ts, did),
                )
                recompute_notice_state_in_tx(
                    conn, nid, now_ts, reason_override="expires_during_quiet_hours"
                )
                continue
            # q_policy == "send_before_expiry_window": proceed now before expiry.

        # 6. Anti-fatigue rate caps (organization hourly + customer daily).
        if org not in org_hourly_counts:
            org_hourly_counts[org] = int(
                conn.execute(
                    """SELECT count(*) FROM reward_notice_attempt
                       WHERE organization_id=? AND finished_ts>?
                         AND outcome IN ('provider_accepted','delivery_confirmed','unknown_outcome')""",
                    (org, now_ts - 3600),
                ).fetchone()[0]
            )
        if org_hourly_counts[org] >= int(policy["per_org_hourly_cap"]):
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET next_attempt_ts=?, last_reason='org_rate_limited', updated_ts=?
                   WHERE id=?""",
                (now_ts + 300, now_ts, did),
            )
            continue

        cust_key = (org, branch, customer_id)
        if cust_key not in customer_daily_counts:
            customer_daily_counts[cust_key] = int(
                conn.execute(
                    """SELECT count(*) FROM reward_notice_attempt a
                       JOIN reward_notice n ON n.id=a.notice_id
                       WHERE n.organization_id=? AND n.branch_id=? AND n.customer_id=?
                         AND a.finished_ts>?
                         AND a.outcome IN ('provider_accepted','delivery_confirmed','unknown_outcome')""",
                    (org, branch, customer_id, now_ts - 86400),
                ).fetchone()[0]
            )
        if customer_daily_counts[cust_key] >= int(policy["per_customer_daily_cap"]):
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET next_attempt_ts=?, last_reason='customer_daily_cap', updated_ts=?
                   WHERE id=?""",
                (now_ts + 3600, now_ts, did),
            )
            continue

        # 7. Claim lease atomically.
        next_attempt_no = int(row["attempt_count"]) + 1
        if next_attempt_no > int(row["max_attempts"]):
            _transition_dispatch_terminal_in_tx(
                conn,
                did,
                nid,
                org,
                branch,
                channel,
                "expired",
                "retry_budget_exhausted",
                now_ts,
            )
            _enqueue_authorized_fallback_in_tx(
                conn,
                settings,
                notice_id=nid,
                org=org,
                branch=branch,
                now_ts=now_ts,
                cause="retry_budget_exhausted",
            )
            recompute_notice_state_in_tx(conn, nid, now_ts)
            continue

        cur = conn.execute(
            """UPDATE reward_notice_dispatch
               SET state='sending', lease_owner=?, lease_expires_ts=?,
                   attempt_count=?, destination_version=?, consent_version=?,
                   rehearsal=?, updated_ts=?
               WHERE id=? AND state IN ('queued','transient_failed')""",
            (
                worker_id,
                now_ts + LEASE_SECONDS,
                next_attempt_no,
                decision.destination_version,
                decision.consent_version,
                int(rehearsal),
                now_ts,
                did,
            ),
        )
        if cur.rowcount == 0:
            continue

        _log_event(
            conn,
            notice_id=nid,
            org=org,
            branch=branch,
            ts=now_ts,
            actor_kind="system",
            actor_id=None,
            action="claimed",
            channel=channel,
            reason="rehearsal" if rehearsal else "dispatch",
        )
        recompute_notice_state_in_tx(conn, nid, now_ts)

        lang_row = conn.execute(
            f"SELECT language FROM customer WHERE {_SCOPE} AND id=?",
            (org, branch, customer_id),
        ).fetchone()
        language = str(lang_row["language"]) if lang_row is not None else "es-UY"
        b_key = (org, branch)
        if b_key not in branch_name_cache:
            b_row = conn.execute(
                "SELECT name FROM branches WHERE organization_id=? AND id=?",
                (org, branch),
            ).fetchone()
            branch_name_cache[b_key] = str(b_row["name"]) if b_row is not None else ""
        subject, body_text = _render_neutral_message(
            language=language,
            organization_name=org_name,
            portal_url=portal_url,
        )
        message = DispatchMessage(
            dispatch_id=did,
            notice_id=nid,
            installation_id=str(row["installation_id"]),
            organization_id=org,
            branch_id=branch,
            purpose=purpose,
            channel=channel,
            idempotency_key=str(row["idempotency_key"]),
            destination=destination,
            destination_version=decision.destination_version,
            language=language,
            organization_name=org_name,
            branch_name=branch_name_cache[b_key],
            rehearsal=rehearsal,
            subject=subject,
            body_text=body_text,
            portal_url=portal_url,
        )
        claimed.append(
            ClaimedDispatch(
                dispatch_id=did,
                notice_id=nid,
                organization_id=org,
                branch_id=branch,
                customer_id=customer_id,
                award_id=award_id,
                purpose=purpose,
                delivery_strategy=strategy,
                channel=channel,
                attempt_no=next_attempt_no,
                destination_version=decision.destination_version,
                consent_version=decision.consent_version,
                idempotency_key=str(row["idempotency_key"]),
                message=message,
                started_ts=now_ts,
            )
        )
        org_claimed_counts[org] = org_claimed_counts.get(org, 0) + 1
        org_hourly_counts[org] = org_hourly_counts[org] + 1
        customer_daily_counts[cust_key] = customer_daily_counts[cust_key] + 1

    return claimed


def _transition_dispatch_terminal_in_tx(
    conn: sqlite3.Connection,
    dispatch_id: str,
    notice_id: str,
    org: str,
    branch: str,
    channel: ExternalChannel,
    state: Literal["suppressed", "cancelled", "expired"],
    reason: str,
    ts: int,
    *,
    record_attempt: bool = False,
    destination_version: int = 0,
    consent_version: int = 0,
    idempotency_key: str = "",
    rehearsal: bool = True,
) -> None:
    safe_reason = _sanitize_reason(reason) or state
    row = conn.execute(
        "SELECT attempt_count FROM reward_notice_dispatch WHERE id=?",
        (dispatch_id,),
    ).fetchone()
    if row is None:
        return
    conn.execute(
        """UPDATE reward_notice_dispatch
           SET state=?, last_reason=?, next_attempt_ts=0,
               lease_owner=NULL, lease_expires_ts=NULL, updated_ts=?
           WHERE id=?""",
        (state, safe_reason, ts, dispatch_id),
    )
    if record_attempt and idempotency_key:
        attempt_no = int(row["attempt_count"]) + 1
        conn.execute(
            "UPDATE reward_notice_dispatch SET attempt_count=? WHERE id=?",
            (attempt_no, dispatch_id),
        )
        conn.execute(
            """INSERT INTO reward_notice_attempt (
                   id, dispatch_id, notice_id, organization_id, branch_id,
                   channel, attempt_no, destination_version, consent_version,
                   idempotency_key, provider_name, rehearsal, outcome, reason,
                   provider_ref, http_status, latency_ms, started_ts, finished_ts
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'policy_gate', ?, ?, ?, NULL, NULL, 0, ?, ?)""",
            (
                secrets.token_hex(16),
                dispatch_id,
                notice_id,
                org,
                branch,
                channel,
                attempt_no,
                destination_version,
                consent_version,
                idempotency_key,
                int(rehearsal),
                state,
                safe_reason,
                ts,
                ts,
            ),
        )
    _log_event(
        conn,
        notice_id=notice_id,
        org=org,
        branch=branch,
        ts=ts,
        actor_kind="system",
        actor_id=None,
        action=state,
        channel=channel,
        reason=safe_reason,
    )
    recompute_notice_state_in_tx(conn, notice_id, ts, reason_override=safe_reason)


def _execute_claimed(
    claimed: list[ClaimedDispatch],
    *,
    transports: Mapping[ExternalChannel, NoticeTransport] | None,
    rehearsal_transport: NoticeTransport | None = None,
    now_fn: Callable[[], int] = now,
) -> list[tuple[ClaimedDispatch, TransportResult, int, int]]:
    """Run external or rehearsal sends strictly outside any SQLite transaction."""
    outcomes: list[tuple[ClaimedDispatch, TransportResult, int, int]] = []
    registry = transports or {}
    rehearsal_impl = rehearsal_transport or DEFAULT_REHEARSAL_TRANSPORT
    for item in claimed:
        started_mono = time.monotonic()
        if item.message.rehearsal:
            transport: NoticeTransport | None = rehearsal_impl
        else:
            transport = registry.get(item.channel)
        if transport is None:
            result = TransportResult(
                outcome="transient_failed",
                provider_name="unconfigured",
                reason="provider_not_configured",
            )
        else:
            try:
                result = transport.send(item.message)
            except TimeoutError:
                result = TransportResult(
                    outcome="unknown_outcome",
                    provider_name=transport.name,
                    reason="response_timeout",
                )
            except (ConnectionError, OSError):
                result = TransportResult(
                    outcome="transient_failed",
                    provider_name=transport.name,
                    reason="connection_error",
                )
            except ValueError:
                result = TransportResult(
                    outcome="permanent_rejected",
                    provider_name=transport.name,
                    reason="invalid_provider_request",
                )
        latency_ms = max(0, int((time.monotonic() - started_mono) * 1000))
        finished_ts = now_fn()
        outcomes.append((item, result, latency_ms, finished_ts))
    return outcomes


def _enqueue_authorized_fallback_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    notice_id: str,
    org: str,
    branch: str,
    now_ts: int,
    cause: Literal[
        "permanent_rejected", "retry_budget_exhausted", "channel_disabled"
    ] = "permanent_rejected",
) -> str | None:
    """Queue the next authorized fallback channel under the same logical notice.

    Every cause means that the previous channel certainly delivered nothing. An
    unknown outcome never gets here, because the customer may have the message.
    """
    notice = conn.execute(
        """SELECT installation_id, subject_key, award_id, customer_id,
                  purpose, occurrence, delivery_strategy, expires_ts
           FROM reward_notice WHERE id=?""",
        (notice_id,),
    ).fetchone()
    if notice is None or str(notice["delivery_strategy"]) != "preferred_with_fallback":
        return None
    customer_id = (
        str(notice["customer_id"]) if notice["customer_id"] is not None else None
    )
    if customer_id is None:
        return None
    if int(notice["expires_ts"]) <= now_ts:
        return None
    if notice["award_id"] is not None:
        award = conn.execute(
            "SELECT state, expires FROM campaign_award WHERE id=?",
            (notice["award_id"],),
        ).fetchone()
        if (
            award is None
            or str(award["state"]) != "available"
            or int(award["expires"]) <= now_ts
        ):
            return None

    attempted = {
        str(r["channel"])
        for r in conn.execute(
            "SELECT channel FROM reward_notice_dispatch WHERE notice_id=?",
            (notice_id,),
        ).fetchall()
    }
    policy = load_policy(conn, org)
    profile_row = conn.execute(
        f"""SELECT organization_id, branch_id, customer_id, profile_ref,
                   enc_version, key_id, nonce, ciphertext, version,
                   phone_version, email_version, has_phone, has_email,
                   whatsapp_available, preferred_channel,
                   revalidation_required, assisted_pending
            FROM customer_private_profile
            WHERE {_SCOPE} AND customer_id=?""",
        (org, branch, customer_id),
    ).fetchone()
    preferred = (
        str(profile_row["preferred_channel"])
        if profile_row is not None and profile_row["preferred_channel"] is not None
        else None
    )
    purpose: NoticePurpose = str(notice["purpose"])  # type: ignore[assignment]
    for ch in _ordered_external_channels(preferred):
        if ch in attempted:
            continue
        if not _policy_channel_enabled(policy, ch):
            continue
        decision = contact_preferences.channel_eligibility(
            conn,
            settings,
            org,
            branch,
            customer_id,
            purpose,
            ch,
            profile_row=profile_row,
        )
        if not decision.eligible:
            continue
        next_priority = len(attempted)
        created = _create_dispatch_row_in_tx(
            conn,
            notice_id=notice_id,
            installation_id=str(notice["installation_id"]),
            subject_key=str(notice["subject_key"]),
            purpose=purpose,
            occurrence=int(notice["occurrence"]),
            org=org,
            branch=branch,
            channel=ch,
            priority=next_priority,
            state="queued",
            destination_version=decision.destination_version,
            consent_version=decision.consent_version,
            rehearsal=bool(policy["rehearsal"]),
            last_reason=(
                "fallback_after_permanent_rejection"
                if cause == "permanent_rejected"
                else f"fallback_after_{cause}"
            ),
            ts=now_ts,
        )
        if created is not None:
            _log_event(
                conn,
                notice_id=notice_id,
                org=org,
                branch=branch,
                ts=now_ts,
                actor_kind="system",
                actor_id=None,
                action="fallback_queued",
                channel=ch,
                reason=f"previous_{cause}",
            )
            return created
    return None


def _record_results_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    outcomes: list[tuple[ClaimedDispatch, TransportResult, int, int]],
    *,
    worker_id: str,
) -> int:
    """Persist sanitized attempt outcomes, backoff schedules, suppressions, and fallbacks."""
    recorded = 0
    for item, result, latency_ms, finished_ts in outcomes:
        row = conn.execute(
            """SELECT state, lease_owner, attempt_count, max_attempts
               FROM reward_notice_dispatch WHERE id=?""",
            (item.dispatch_id,),
        ).fetchone()
        if (
            row is None
            or str(row["state"]) != "sending"
            or str(row["lease_owner"]) != worker_id
        ):
            continue

        safe_reason = _sanitize_reason(result.reason)
        safe_ref = _sanitize_provider_ref(result.provider_ref)
        provider_name = _sanitize_reason(result.provider_name) or "provider"

        conn.execute(
            """INSERT INTO reward_notice_attempt (
                   id, dispatch_id, notice_id, organization_id, branch_id,
                   channel, attempt_no, destination_version, consent_version,
                   idempotency_key, provider_name, rehearsal, outcome, reason,
                   provider_ref, http_status, latency_ms, started_ts, finished_ts
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                secrets.token_hex(16),
                item.dispatch_id,
                item.notice_id,
                item.organization_id,
                item.branch_id,
                item.channel,
                item.attempt_no,
                item.destination_version,
                item.consent_version,
                item.idempotency_key,
                provider_name,
                int(item.message.rehearsal),
                result.outcome,
                safe_reason,
                safe_ref,
                result.http_status,
                latency_ms,
                item.started_ts,
                finished_ts,
            ),
        )

        notice_row = conn.execute(
            "SELECT expires_ts FROM reward_notice WHERE id=?", (item.notice_id,)
        ).fetchone()
        expires_ts = int(notice_row["expires_ts"]) if notice_row is not None else 0

        if (
            item.channel == "push"
            and item.customer_id is not None
            and not item.message.rehearsal
        ):
            if result.expired_push_subscription_ids:
                push_subscriptions.mark_expired_subscriptions_in_tx(
                    conn,
                    item.organization_id,
                    item.branch_id,
                    item.customer_id,
                    result.expired_push_subscription_ids,
                    ts=finished_ts,
                )
            if result.accepted_push_subscription_ids:
                push_subscriptions.touch_used_subscriptions_in_tx(
                    conn,
                    item.organization_id,
                    item.branch_id,
                    item.customer_id,
                    result.accepted_push_subscription_ids,
                    ts=finished_ts,
                )

        if result.outcome == "provider_accepted":
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET state='provider_accepted', lease_owner=NULL, lease_expires_ts=NULL,
                       provider_name=?, provider_ref=?, last_reason=?,
                       last_attempt_ts=?, accepted_ts=?, next_attempt_ts=0, updated_ts=?
                   WHERE id=?""",
                (
                    provider_name,
                    safe_ref,
                    safe_reason,
                    finished_ts,
                    finished_ts,
                    finished_ts,
                    item.dispatch_id,
                ),
            )
            _log_event(
                conn,
                notice_id=item.notice_id,
                org=item.organization_id,
                branch=item.branch_id,
                ts=finished_ts,
                actor_kind="provider",
                actor_id=None,
                action="provider_accepted",
                channel=item.channel,
                reason=safe_reason,
            )
        elif result.outcome == "delivery_confirmed":
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET state='delivery_confirmed', lease_owner=NULL, lease_expires_ts=NULL,
                       provider_name=?, provider_ref=?, last_reason=?,
                       last_attempt_ts=?, accepted_ts=coalesce(accepted_ts, ?),
                       confirmed_ts=?, next_attempt_ts=0, updated_ts=?
                   WHERE id=?""",
                (
                    provider_name,
                    safe_ref,
                    safe_reason,
                    finished_ts,
                    finished_ts,
                    finished_ts,
                    finished_ts,
                    item.dispatch_id,
                ),
            )
            _log_event(
                conn,
                notice_id=item.notice_id,
                org=item.organization_id,
                branch=item.branch_id,
                ts=finished_ts,
                actor_kind="provider",
                actor_id=None,
                action="delivery_confirmed",
                channel=item.channel,
                reason=safe_reason,
            )
        elif result.outcome == "transient_failed":
            delay = _compute_backoff_seconds(
                item.attempt_no, result.retry_after_seconds
            )
            next_ts = finished_ts + delay
            if item.attempt_no >= int(row["max_attempts"]) or next_ts >= expires_ts:
                final_reason = (
                    "award_expired"
                    if next_ts >= expires_ts
                    else "retry_budget_exhausted"
                )
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET state='expired', lease_owner=NULL, lease_expires_ts=NULL,
                           provider_name=?, last_reason=?, last_attempt_ts=?,
                           next_attempt_ts=0, updated_ts=?
                       WHERE id=?""",
                    (
                        provider_name,
                        final_reason,
                        finished_ts,
                        finished_ts,
                        item.dispatch_id,
                    ),
                )
                _log_event(
                    conn,
                    notice_id=item.notice_id,
                    org=item.organization_id,
                    branch=item.branch_id,
                    ts=finished_ts,
                    actor_kind="system",
                    actor_id=None,
                    action="expired",
                    channel=item.channel,
                    reason=final_reason,
                )
                if final_reason == "retry_budget_exhausted":
                    _enqueue_authorized_fallback_in_tx(
                        conn,
                        settings,
                        notice_id=item.notice_id,
                        org=item.organization_id,
                        branch=item.branch_id,
                        now_ts=finished_ts,
                        cause="retry_budget_exhausted",
                    )
            else:
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET state='transient_failed', lease_owner=NULL, lease_expires_ts=NULL,
                           provider_name=?, last_reason=?, last_attempt_ts=?,
                           next_attempt_ts=?, updated_ts=?
                       WHERE id=?""",
                    (
                        provider_name,
                        safe_reason or "transient_error",
                        finished_ts,
                        next_ts,
                        finished_ts,
                        item.dispatch_id,
                    ),
                )
                _log_event(
                    conn,
                    notice_id=item.notice_id,
                    org=item.organization_id,
                    branch=item.branch_id,
                    ts=finished_ts,
                    actor_kind="provider",
                    actor_id=None,
                    action="transient_failed",
                    channel=item.channel,
                    reason=safe_reason,
                )
        elif result.outcome == "permanent_rejected":
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET state='permanent_rejected', lease_owner=NULL, lease_expires_ts=NULL,
                       provider_name=?, provider_ref=?, last_reason=?,
                       last_attempt_ts=?, next_attempt_ts=0, updated_ts=?
                   WHERE id=?""",
                (
                    provider_name,
                    safe_ref,
                    safe_reason or "permanent_rejected",
                    finished_ts,
                    finished_ts,
                    item.dispatch_id,
                ),
            )
            _log_event(
                conn,
                notice_id=item.notice_id,
                org=item.organization_id,
                branch=item.branch_id,
                ts=finished_ts,
                actor_kind="provider",
                actor_id=None,
                action="permanent_rejected",
                channel=item.channel,
                reason=safe_reason,
            )
            if (
                result.record_provider_suppression is not None
                and item.channel in ("email", "sms", "whatsapp")
                and not item.message.rehearsal
            ):
                sup_source, sup_reason = result.record_provider_suppression
                dest_type: contact_preferences.DestinationType = (
                    "email" if item.channel == "email" else "phone"
                )
                try:
                    contact_preferences.record_provider_suppression_by_destination(
                        conn,
                        settings,
                        item.organization_id,
                        branch_id=None,
                        destination_type=dest_type,
                        normalized_destination=item.message.destination,
                        channel=item.channel,
                        source=sup_source,
                        reason=sup_reason,
                        provider_ref=safe_ref[:64] if safe_ref else None,
                        ts=finished_ts,
                    )
                except Refusal:
                    logger.warning(
                        "Provider suppression could not be recorded due to unavailable key"
                    )
            if item.delivery_strategy == "preferred_with_fallback":
                _enqueue_authorized_fallback_in_tx(
                    conn,
                    settings,
                    notice_id=item.notice_id,
                    org=item.organization_id,
                    branch=item.branch_id,
                    now_ts=finished_ts,
                )
        else:
            # unknown_outcome: NEVER blind-retry and NEVER blind-fallback.
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET state='unknown_outcome', lease_owner=NULL, lease_expires_ts=NULL,
                       provider_name=?, provider_ref=?, last_reason=?,
                       last_attempt_ts=?, next_attempt_ts=0, updated_ts=?
                   WHERE id=?""",
                (
                    provider_name,
                    safe_ref,
                    safe_reason or "unknown_outcome",
                    finished_ts,
                    finished_ts,
                    item.dispatch_id,
                ),
            )
            _log_event(
                conn,
                notice_id=item.notice_id,
                org=item.organization_id,
                branch=item.branch_id,
                ts=finished_ts,
                actor_kind="provider",
                actor_id=None,
                action="unknown_outcome",
                channel=item.channel,
                reason=safe_reason,
            )

        recompute_notice_state_in_tx(conn, item.notice_id, finished_ts)
        recorded += 1
    return recorded


def dispatch_batch(
    service: Service,
    *,
    transports: Mapping[ExternalChannel, NoticeTransport] | None = None,
    rehearsal_transport: NoticeTransport | None = None,
    now_fn: Callable[[], int] = now,
    worker_id: str | None = None,
    max_batch: int = MAX_BATCH_SIZE,
    only_notice_id: str | None = None,
    only_org: str | None = None,
    allow_paused_manual: bool = False,
) -> int:
    """Execute one bounded 3-phase outbox tick with zero I/O inside SQLite locks."""
    wid = worker_id or f"worker-{secrets.token_hex(6)}"
    now_ts = now_fn()
    if only_notice_id is None and not allow_paused_manual:
        # Fast read-only probe so idle/paused deployments never acquire the writer lock.
        with service.store() as store:
            has_work = store.conn.execute(
                """SELECT 1 FROM reward_notice_dispatch d
                   JOIN reward_dispatch_policy p ON p.organization_id=d.organization_id
                   WHERE (d.state='sending' AND d.lease_expires_ts<=?)
                      OR (p.dispatcher_enabled=1 AND p.paused=0 AND p.restore_frozen=0
                          AND d.state IN ('queued','transient_failed')
                          AND d.next_attempt_ts<=?)
                   LIMIT 1""",
                (now_ts, now_ts),
            ).fetchone()
            if has_work is None:
                return 0

    with service.store(write=True) as store:
        claimed = _claim_dispatches_in_tx(
            store.conn,
            service.settings,
            worker_id=wid,
            now_ts=now_ts,
            max_batch=max_batch,
            only_notice_id=only_notice_id,
            only_org=only_org,
            allow_paused_manual=allow_paused_manual,
        )
    if not claimed:
        return 0

    outcomes = _execute_claimed(
        claimed,
        transports=transports,
        rehearsal_transport=rehearsal_transport,
        now_fn=now_fn,
    )
    with service.store(write=True) as store:
        return _record_results_in_tx(
            store.conn,
            service.settings,
            outcomes,
            worker_id=wid,
        )


def apply_provider_status_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    organization_id: str,
    installation_id: str,
    provider_name: str,
    provider_ref: str,
    outcome: Literal["provider_accepted", "delivery_confirmed", "permanent_rejected"],
    reason: str | None = None,
    callback_ts: int | None = None,
    now_ts: int | None = None,
    record_provider_suppression: (
        tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
    ) = None,
) -> Row:
    """Apply a verified provider callback or polling update with replay and order guards."""
    stamp = now() if now_ts is None else now_ts
    safe_provider = _sanitize_reason(provider_name) or "provider"
    safe_ref = _sanitize_provider_ref(provider_ref)
    if safe_ref is None:
        raise Refusal(422, "invalid_input")
    if (
        callback_ts is not None
        and abs(stamp - callback_ts) > CALLBACK_REPLAY_WINDOW_SECONDS
    ):
        raise Refusal(409, "stale_callback")

    actual_inst = read_installation_id(conn)
    if actual_inst is None or actual_inst != installation_id:
        raise Refusal(403, "installation_mismatch")

    row = conn.execute(
        """SELECT d.id, d.notice_id, d.organization_id, d.branch_id, d.channel,
                  d.state, d.rehearsal, n.customer_id, n.delivery_strategy
           FROM reward_notice_dispatch d
           JOIN reward_notice n ON n.id=d.notice_id
           WHERE d.organization_id=? AND d.provider_name=? AND d.provider_ref=?
             AND n.installation_id=?""",
        (organization_id, safe_provider, safe_ref, installation_id),
    ).fetchone()
    if row is None:
        raise Refusal(404, "not_found")

    did = str(row["id"])
    nid = str(row["notice_id"])
    branch = str(row["branch_id"])
    channel: ExternalChannel = str(row["channel"])  # type: ignore[assignment]
    current = str(row["state"])
    safe_reason = _sanitize_reason(reason)

    # Duplicate or out-of-order transition guard.
    if current == outcome:
        _log_event(
            conn,
            notice_id=nid,
            org=organization_id,
            branch=branch,
            ts=stamp,
            actor_kind="provider",
            actor_id=None,
            action="duplicate_avoided",
            channel=channel,
            reason="duplicate_callback",
        )
        return {"applied": False, "state": current, "reason": "duplicate_callback"}

    allowed_from: dict[str, set[str]] = {
        "provider_accepted": {"unknown_outcome"},
        "delivery_confirmed": {"provider_accepted", "unknown_outcome"},
        "permanent_rejected": {"provider_accepted", "unknown_outcome"},
    }
    if current not in allowed_from[outcome]:
        _log_event(
            conn,
            notice_id=nid,
            org=organization_id,
            branch=branch,
            ts=stamp,
            actor_kind="provider",
            actor_id=None,
            action="callback_ignored",
            channel=channel,
            reason="out_of_order",
        )
        return {"applied": False, "state": current, "reason": "out_of_order"}

    if outcome == "provider_accepted":
        conn.execute(
            """UPDATE reward_notice_dispatch
               SET state='provider_accepted', accepted_ts=coalesce(accepted_ts, ?),
                   last_reason=?, updated_ts=?
               WHERE id=?""",
            (stamp, safe_reason, stamp, did),
        )
    elif outcome == "delivery_confirmed":
        conn.execute(
            """UPDATE reward_notice_dispatch
               SET state='delivery_confirmed',
                   accepted_ts=coalesce(accepted_ts, ?),
                   confirmed_ts=?, last_reason=?, updated_ts=?
               WHERE id=?""",
            (stamp, stamp, safe_reason, stamp, did),
        )
    else:
        conn.execute(
            """UPDATE reward_notice_dispatch
               SET state='permanent_rejected', last_reason=?, updated_ts=?
               WHERE id=?""",
            (safe_reason or "late_bounce", stamp, did),
        )
        if (
            record_provider_suppression is not None
            and not bool(row["rehearsal"])
            and row["customer_id"] is not None
            and channel in ("email", "sms", "whatsapp")
        ):
            dest, _, _ = _decrypt_destination_for_dispatch(
                conn,
                settings,
                organization_id,
                branch,
                str(row["customer_id"]),
                channel,
            )
            if dest is not None:
                sup_source, sup_reason = record_provider_suppression
                dest_type: contact_preferences.DestinationType = (
                    "email" if channel == "email" else "phone"
                )
                try:
                    contact_preferences.record_provider_suppression_by_destination(
                        conn,
                        settings,
                        organization_id,
                        branch_id=None,
                        destination_type=dest_type,
                        normalized_destination=dest,
                        channel=channel,
                        source=sup_source,
                        reason=sup_reason,
                        provider_ref=safe_ref[:64],
                        ts=stamp,
                    )
                except Refusal:
                    pass
        if str(row["delivery_strategy"]) == "preferred_with_fallback":
            _enqueue_authorized_fallback_in_tx(
                conn,
                settings,
                notice_id=nid,
                org=organization_id,
                branch=branch,
                now_ts=stamp,
            )

    _log_event(
        conn,
        notice_id=nid,
        org=organization_id,
        branch=branch,
        ts=stamp,
        actor_kind="provider",
        actor_id=None,
        action="reconciled" if current == "unknown_outcome" else outcome,
        channel=channel,
        reason=safe_reason,
    )
    recompute_notice_state_in_tx(conn, nid, stamp)
    return {"applied": True, "state": outcome}


@dataclass(slots=True)
class PollCursor:
    """Remember where the last poll ended, so every dispatch gets its turn."""

    after: str = ""


def _poll_dispatches(
    service: Service,
    *,
    condition: str,
    params: tuple[object, ...],
    outcomes: frozenset[str],
    transports: Mapping[ExternalChannel, NoticeTransport] | None,
    cursor: PollCursor | None,
    now_fn: Callable[[], int],
    max_batch: int,
) -> int:
    """Ask providers about earlier dispatches without holding DB locks."""
    if not transports:
        return 0
    position = cursor or PollCursor()
    limit = max(1, min(max_batch, MAX_BATCH_SIZE))
    with service.store() as store:
        rows = store.conn.execute(
            f"""SELECT d.id, d.organization_id, d.channel, d.idempotency_key,
                      d.provider_name, d.provider_ref, n.installation_id
               FROM reward_notice_dispatch d
               JOIN reward_notice n ON n.id=d.notice_id
               WHERE {condition} AND d.rehearsal=0
                 AND d.provider_ref IS NOT NULL AND d.id>?
               ORDER BY d.id LIMIT ?""",
            (*params, position.after, limit),
        ).fetchall()
    position.after = str(rows[-1]["id"]) if len(rows) == limit else ""
    updates: list[tuple[sqlite3.Row, TransportResult]] = []
    for row in rows:
        channel: ExternalChannel = str(row["channel"])  # type: ignore[assignment]
        transport = transports.get(channel)
        if transport is None:
            continue
        try:
            polled = transport.reconcile(
                organization_id=str(row["organization_id"]),
                channel=channel,
                idempotency_key=str(row["idempotency_key"]),
                provider_ref=str(row["provider_ref"]),
            )
        except (OSError, TimeoutError, ValueError):
            continue
        if polled is not None and polled.outcome in outcomes:
            updates.append((row, polled))
    if not updates:
        return 0
    applied = 0
    stamp = now_fn()
    with service.store(write=True) as store:
        for row, polled in updates:
            if polled.outcome not in (
                "provider_accepted",
                "delivery_confirmed",
                "permanent_rejected",
            ):
                continue
            try:
                res = apply_provider_status_in_tx(
                    store.conn,
                    service.settings,
                    organization_id=str(row["organization_id"]),
                    installation_id=str(row["installation_id"]),
                    provider_name=str(row["provider_name"] or polled.provider_name),
                    provider_ref=str(row["provider_ref"]),
                    outcome=polled.outcome,
                    reason=polled.reason,
                    now_ts=stamp,
                    record_provider_suppression=polled.record_provider_suppression,
                )
            except Refusal:
                continue
            if res.get("applied"):
                applied += 1
    return applied


def reconcile_unknown_dispatches(
    service: Service,
    *,
    transports: Mapping[ExternalChannel, NoticeTransport] | None,
    now_fn: Callable[[], int] = now,
    max_batch: int = MAX_BATCH_SIZE,
    cursor: PollCursor | None = None,
) -> int:
    """Poll the status of dispatches whose outcome is unknown.

    A dispatch without a provider reference cannot be asked about. It waits for
    the owner to resolve it.
    """
    return _poll_dispatches(
        service,
        condition="d.state='unknown_outcome'",
        params=(),
        outcomes=frozenset(
            {"provider_accepted", "delivery_confirmed", "permanent_rejected"}
        ),
        transports=transports,
        cursor=cursor,
        now_fn=now_fn,
        max_batch=max_batch,
    )


def poll_accepted_dispatches(
    service: Service,
    *,
    transports: Mapping[ExternalChannel, NoticeTransport] | None,
    now_fn: Callable[[], int] = now,
    max_batch: int = MAX_BATCH_SIZE,
    cursor: PollCursor | None = None,
) -> int:
    """Poll the final result of accepted SMS, the only channel that offers it."""
    return _poll_dispatches(
        service,
        condition="d.channel='sms' AND d.state='provider_accepted' AND d.accepted_ts>?",
        params=(now_fn() - ACCEPTED_POLL_SECONDS,),
        outcomes=frozenset({"delivery_confirmed", "permanent_rejected"}),
        transports=transports,
        cursor=cursor,
        now_fn=now_fn,
        max_batch=max_batch,
    )


def prune_old_attempts_in_tx(
    conn: sqlite3.Connection, org: str, *, now_ts: int | None = None
) -> int:
    """Prune sanitized technical attempt records older than configured retention days."""
    stamp = now() if now_ts is None else now_ts
    policy = load_policy(conn, org)
    cutoff = stamp - int(policy["attempt_retention_days"]) * 86400
    cur = conn.execute(
        "DELETE FROM reward_notice_attempt WHERE organization_id=? AND finished_ts<?",
        (org, cutoff),
    )
    return cur.rowcount


# ---------------------------------------------------------------------------
# Staff owner endpoints (read + write)
# ---------------------------------------------------------------------------


def _authorize_owner(
    service: Service,
    store: Store,
    session: Session,
    *,
    branch_id: str,
) -> tuple[Row, bool]:
    if not service.settings.sales or not service.settings.customers:
        raise Refusal(403, "forbidden")
    actor = service.actor(store, session, write=True)
    if actor["role"] != "owner":
        raise Refusal(403, "forbidden")
    org = str(actor["organization_id"])
    if actor["branch_id"] not in (None, branch_id):
        raise Refusal(403, "forbidden")
    if not store.find("branches", org, branch_id):
        raise Refusal(404, "not_found")
    frozen = (
        store.conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone()
        is not None
    )
    return actor, frozen


def _channel_status_matrix(
    policy: Row,
    transports: Mapping[ExternalChannel, NoticeTransport] | None,
) -> dict[str, Row]:
    reg = transports or {}
    matrix: dict[str, Row] = {
        "portal": {
            "enabled": True,
            "configured": True,
            "maturity": "locally_tested",
            "adapter": "local_portal",
        }
    }
    for ch in EXTERNAL_PRIORITY:
        adapter = reg.get(ch)
        matrix[ch] = {
            "enabled": _policy_channel_enabled(policy, ch),
            "configured": adapter is not None,
            "maturity": adapter.maturity if adapter is not None else "implemented",
            "adapter": adapter.name if adapter is not None else None,
        }
    return matrix


def _metrics_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    *,
    now_ts: int,
    worker_running: bool,
    transports: Mapping[ExternalChannel, NoticeTransport] | None,
) -> Row:
    policy = load_policy(conn, org)
    by_notice_state = {
        str(r["state"]): int(r["n"])
        for r in conn.execute(
            f"SELECT state, count(*) AS n FROM reward_notice WHERE {_SCOPE} GROUP BY state",
            (org, branch),
        ).fetchall()
    }
    by_dispatch_state = {
        str(r["state"]): int(r["n"])
        for r in conn.execute(
            f"SELECT state, count(*) AS n FROM reward_notice_dispatch WHERE {_SCOPE} GROUP BY state",
            (org, branch),
        ).fetchall()
    }
    oldest_row = conn.execute(
        f"""SELECT min(created_ts) FROM reward_notice_dispatch
            WHERE {_SCOPE} AND state IN ('queued','transient_failed')""",
        (org, branch),
    ).fetchone()
    oldest_queue_age = (
        max(0, now_ts - int(oldest_row[0]))
        if oldest_row is not None and oldest_row[0] is not None
        else 0
    )
    latencies = sorted(
        int(r[0])
        for r in conn.execute(
            f"""SELECT latency_ms FROM reward_notice_attempt
                WHERE {_SCOPE} AND finished_ts>? ORDER BY finished_ts DESC LIMIT 500""",
            (org, branch, now_ts - 86400),
        ).fetchall()
    )
    avg_latency = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
    p95_latency = (
        latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
        if latencies
        else 0
    )
    attempt_outcomes = {
        str(r["outcome"]): int(r["n"])
        for r in conn.execute(
            f"""SELECT outcome, count(*) AS n FROM reward_notice_attempt
                WHERE {_SCOPE} GROUP BY outcome""",
            (org, branch),
        ).fetchall()
    }
    duplicates_avoided = int(
        conn.execute(
            f"""SELECT count(*) FROM reward_notice_event
                WHERE {_SCOPE} AND action='duplicate_avoided'""",
            (org, branch),
        ).fetchone()[0]
    )
    manual_contacts = int(
        conn.execute(
            f"SELECT count(*) FROM reward_manual_contact WHERE {_SCOPE}",
            (org, branch),
        ).fetchone()[0]
    )
    sales_frozen = (
        conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone()
        is not None
    )
    key_missing = False
    if settings.private_profiles:
        try:
            resolve_cipher(settings)
        except KeyUnavailableError:
            key_missing = True

    alerts: list[str] = []
    if sales_frozen:
        alerts.append("sales_frozen")
    if policy["restore_frozen"]:
        alerts.append("restore_frozen")
    if not settings.reward_dispatcher:
        alerts.append("manual_mode_only_worker_disabled")
    elif not policy["dispatcher_enabled"] or policy["paused"]:
        alerts.append("dispatcher_paused")
    if policy["rehearsal"]:
        alerts.append("rehearsal_mode_active")
    if key_missing:
        alerts.append("encryption_key_unavailable")
    if not any(_policy_channel_enabled(policy, ch) for ch in EXTERNAL_PRIORITY):
        alerts.append("all_external_channels_disabled")
    if by_dispatch_state.get("unknown_outcome", 0) > 0:
        alerts.append("unknown_outcomes_pending_reconciliation")

    return {
        "by_notice_state": by_notice_state,
        "by_dispatch_state": by_dispatch_state,
        "attempt_outcomes": attempt_outcomes,
        "latency_ms": {
            "samples": len(latencies),
            "avg": avg_latency,
            "p95": p95_latency,
        },
        "oldest_queue_age_seconds": oldest_queue_age,
        "failures": attempt_outcomes.get("transient_failed", 0)
        + attempt_outcomes.get("permanent_rejected", 0),
        "suppressions": attempt_outcomes.get("suppressed", 0),
        "duplicates_avoided": duplicates_avoided,
        "manual_contacts": manual_contacts,
        "worker_installed": bool(settings.reward_dispatcher),
        "worker_running": worker_running,
        "automatic_dispatch_available": bool(
            settings.reward_dispatcher
            and worker_running
            and policy["dispatcher_enabled"]
            and not policy["paused"]
            and not policy["restore_frozen"]
            and not sales_frozen
        ),
        "channels": _channel_status_matrix(policy, transports),
        "alerts": alerts,
    }


def _notice_detail_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    notice_id: str,
    *,
    now_ts: int,
    worker_available: bool,
) -> Row:
    row = conn.execute(
        """SELECT n.id, n.campaign_id, n.award_id, n.customer_id, n.purpose,
                   n.occurrence, n.notice_mode, n.delivery_strategy, n.state,
                   n.reason, n.version, n.expires_ts, n.approved_by, n.approved_ts,
                   n.created_ts, n.updated_ts,
                   c.name AS alias,
                   a.reward_id AS reward_id,
                   CASE WHEN a.state IN ('earned','available') AND a.expires<=?
                        THEN 'expired' ELSE a.state END AS award_state,
                   a.receipt AS award_receipt,
                   pn.id AS portal_notice_id,
                   pn.status AS portal_status,
                   pn.read_ts AS portal_read_ts
            FROM reward_notice n
            LEFT JOIN customer c
              ON c.organization_id=n.organization_id AND c.branch_id=n.branch_id AND c.id=n.customer_id
            LEFT JOIN campaign_award a ON a.id=n.award_id
            LEFT JOIN reward_portal_notice pn ON pn.id=n.portal_notice_id
            WHERE n.id=? AND n.organization_id=? AND n.branch_id=?""",
        (now_ts, notice_id, org, branch),
    ).fetchone()
    if row is None:
        raise Refusal(404, "not_found")
    policy = load_policy(conn, org)
    policy_paused = (
        bool(policy["paused"])
        or not bool(policy["dispatcher_enabled"])
        or bool(policy["restore_frozen"])
    )
    dispatches = [
        dict(d)
        for d in conn.execute(
            """SELECT id, channel, priority, state, destination_version, consent_version,
                      attempt_count, max_attempts, next_attempt_ts, provider_name,
                      provider_ref, rehearsal, last_reason, last_attempt_ts,
                      accepted_ts, confirmed_ts, created_ts, updated_ts
               FROM reward_notice_dispatch
               WHERE notice_id=? ORDER BY priority ASC, created_ts ASC""",
            (notice_id,),
        ).fetchall()
    ]
    for d in dispatches:
        d["rehearsal"] = bool(d["rehearsal"])
    attempts = [
        dict(a)
        for a in conn.execute(
            """SELECT id, dispatch_id, channel, attempt_no, destination_version,
                      consent_version, provider_name, rehearsal, outcome, reason,
                      provider_ref, http_status, latency_ms, started_ts, finished_ts
               FROM reward_notice_attempt
               WHERE notice_id=? ORDER BY finished_ts DESC LIMIT 50""",
            (notice_id,),
        ).fetchall()
    ]
    for a in attempts:
        a["rehearsal"] = bool(a["rehearsal"])
    events = [
        dict(e)
        for e in conn.execute(
            """SELECT seq, ts, actor_kind, actor_id, action, channel, reason
               FROM reward_notice_event
               WHERE notice_id=? ORDER BY seq DESC LIMIT 50""",
            (notice_id,),
        ).fetchall()
    ]
    manual_contacts = (
        [
            dict(m)
            for m in conn.execute(
                """SELECT id, actor_id, channel, outcome, next_step,
                          external_data_exit_acknowledged, ts
                   FROM reward_manual_contact
                   WHERE award_id=? ORDER BY ts DESC LIMIT 50""",
                (row["award_id"],),
            ).fetchall()
        ]
        if row["award_id"] is not None
        else []
    )
    for m in manual_contacts:
        m["external_data_exit_acknowledged"] = bool(
            m["external_data_exit_acknowledged"]
        )
    return {
        "id": str(row["id"]),
        "campaign_id": str(row["campaign_id"]),
        "award_id": row["award_id"],
        "customer_id": row["customer_id"],
        "alias": row["alias"],
        "reward_id": row["reward_id"],
        "award_state": row["award_state"],
        "award_receipt": row["award_receipt"],
        "purpose": str(row["purpose"]),
        "occurrence": int(row["occurrence"]),
        "notice_mode": str(row["notice_mode"]),
        "delivery_strategy": str(row["delivery_strategy"]),
        "state": str(row["state"]),
        "reason": row["reason"],
        "version": int(row["version"]),
        "expires_ts": int(row["expires_ts"]),
        "approved_by": row["approved_by"],
        "approved_ts": row["approved_ts"],
        "created_ts": int(row["created_ts"]),
        "updated_ts": int(row["updated_ts"]),
        "portal_notice": (
            {
                "id": str(row["portal_notice_id"]),
                "status": str(row["portal_status"]),
                "read_ts": row["portal_read_ts"],
            }
            if row["portal_notice_id"] is not None
            else None
        ),
        "next_action": next_action_for_award(
            award_state=str(row["award_state"] or "available"),
            notice_state=str(row["state"]),
            notice_reason=row["reason"],
            policy_paused=policy_paused,
            worker_available=worker_available,
        ),
        "dispatches": dispatches,
        "attempts": attempts,
        "events": events,
        "manual_contacts": manual_contacts,
    }


def execute_staff_read(
    service: Service,
    session: Session,
    body: StaffNoticeRead,
    *,
    worker_running: bool = False,
    transports: Mapping[ExternalChannel, NoticeTransport] | None = None,
) -> Row:
    """Execute one owner-only reward notice read without exposing private PII."""
    with service.store() as store:
        actor, _ = _authorize_owner(service, store, session, branch_id=body.branch_id)
        org = str(actor["organization_id"])
        branch = body.branch_id
        conn = store.conn
        stamp = now()
        worker_available = bool(service.settings.reward_dispatcher and worker_running)

        if isinstance(body, StaffPolicyRead):
            policy = load_policy(conn, org)
            return {
                "policy": policy,
                "worker_installed": bool(service.settings.reward_dispatcher),
                "worker_running": worker_running,
                "automatic_dispatch_available": bool(
                    worker_available
                    and policy["dispatcher_enabled"]
                    and not policy["paused"]
                    and not policy["restore_frozen"]
                ),
                "channels": _channel_status_matrix(policy, transports),
            }

        if isinstance(body, StaffMetricsRead):
            return _metrics_in_tx(
                conn,
                service.settings,
                org,
                branch,
                now_ts=stamp,
                worker_running=worker_running,
                transports=transports,
            )

        if isinstance(body, StaffNoticeDetailRead):
            return _notice_detail_in_tx(
                conn,
                org,
                branch,
                body.notice_id,
                now_ts=stamp,
                worker_available=worker_available,
            )

        # StaffQueueRead
        policy = load_policy(conn, org)
        policy_paused = (
            bool(policy["paused"])
            or not bool(policy["dispatcher_enabled"])
            or bool(policy["restore_frozen"])
        )
        filters = ["n.organization_id=?", "n.branch_id=?", "n.rowid<?"]
        params: list[object] = [stamp, org, branch, body.before or 2**63 - 1]
        if body.campaign_id is not None:
            filters.append("n.campaign_id=?")
            params.append(body.campaign_id)
        if body.state is not None:
            filters.append("n.state=?")
            params.append(body.state)
        rows = conn.execute(
            f"""SELECT n.rowid AS seq, n.id, n.campaign_id, n.award_id, n.customer_id,
                       n.purpose, n.occurrence, n.notice_mode, n.delivery_strategy,
                       n.state, n.reason, n.version, n.expires_ts, n.created_ts, n.updated_ts,
                       c.name AS alias,
                       a.reward_id AS reward_id,
                       CASE WHEN a.state IN ('earned','available') AND a.expires<=?
                            THEN 'expired' ELSE a.state END AS award_state,
                       pn.read_ts AS portal_read_ts,
                       (SELECT count(*) FROM reward_manual_contact mc
                        WHERE mc.award_id=n.award_id) AS manual_contacts_count
                FROM reward_notice n
                LEFT JOIN customer c
                  ON c.organization_id=n.organization_id AND c.branch_id=n.branch_id AND c.id=n.customer_id
                LEFT JOIN campaign_award a ON a.id=n.award_id
                LEFT JOIN reward_portal_notice pn ON pn.id=n.portal_notice_id
                WHERE {" AND ".join(filters)}
                ORDER BY n.rowid DESC LIMIT 51""",
            params,
        ).fetchall()
        items: list[Row] = []
        for row in rows[:50]:
            items.append(
                {
                    "seq": int(row["seq"]),
                    "id": str(row["id"]),
                    "campaign_id": str(row["campaign_id"]),
                    "award_id": row["award_id"],
                    "customer_id": row["customer_id"],
                    "alias": row["alias"],
                    "reward_id": row["reward_id"],
                    "award_state": row["award_state"],
                    "purpose": str(row["purpose"]),
                    "occurrence": int(row["occurrence"]),
                    "notice_mode": str(row["notice_mode"]),
                    "delivery_strategy": str(row["delivery_strategy"]),
                    "state": str(row["state"]),
                    "reason": row["reason"],
                    "version": int(row["version"]),
                    "expires_ts": int(row["expires_ts"]),
                    "portal_read_ts": row["portal_read_ts"],
                    "manual_contacts_count": int(row["manual_contacts_count"] or 0),
                    "next_action": next_action_for_award(
                        award_state=str(row["award_state"] or "available"),
                        notice_state=str(row["state"]),
                        notice_reason=row["reason"],
                        policy_paused=policy_paused,
                        worker_available=worker_available,
                    ),
                    "created_ts": int(row["created_ts"]),
                    "updated_ts": int(row["updated_ts"]),
                }
            )
        return {
            "items": items,
            "next": items[-1]["seq"] if len(rows) > 50 else None,
        }


def execute_staff_write(
    service: Service,
    session: Session,
    body: StaffNoticeWrite,
    key: str,
    *,
    worker_running: bool = False,
    transports: Mapping[ExternalChannel, NoticeTransport] | None = None,
    rehearsal_transport: NoticeTransport | None = None,
) -> Row:
    """Execute one idempotent, audited owner mutation on reward notices or dispatch policy."""
    fingerprint = service.customer_fingerprint(body)

    if isinstance(body, StaffDispatchNow):
        return _execute_dispatch_now(
            service,
            session,
            body,
            key,
            fingerprint,
            worker_running=worker_running,
            transports=transports,
            rehearsal_transport=rehearsal_transport,
        )

    with service.store(write=True) as store:
        actor, frozen = _authorize_owner(
            service, store, session, branch_id=body.branch_id
        )
        org = str(actor["organization_id"])
        branch = body.branch_id
        actor_id = str(actor["id"])
        conn = store.conn
        stamp = now()

        previous = store.previous(actor, key)
        if previous is not None:
            if previous["fingerprint"] != fingerprint:
                raise Refusal(409, "conflict")
            return dict(json.loads(previous["result"]))

        result: Row
        audit_action: str
        audit_target: str

        if isinstance(body, StaffConfigurePolicy):
            current = load_policy(conn, org)
            if int(current["version"]) != body.version:
                raise Refusal(409, "stale_version")
            if (body.dispatcher_enabled or not body.paused) and (
                frozen or current["restore_frozen"]
            ):
                raise Refusal(
                    409, "restore_frozen" if current["restore_frozen"] else "frozen"
                )
            # Validate every allowlisted synthetic customer belongs to this organization.
            unique_allowlist = list(dict.fromkeys(body.rehearsal_customers))
            for cid in unique_allowlist:
                found = conn.execute(
                    "SELECT 1 FROM customer WHERE organization_id=? AND id=?",
                    (org, cid),
                ).fetchone()
                if found is None:
                    raise Refusal(404, "not_found")
            next_version = body.version + 1
            allow_json = json.dumps(unique_allowlist)
            if current["version"] == 0:
                conn.execute(
                    """INSERT INTO reward_dispatch_policy (
                           organization_id, version, dispatcher_enabled, paused, restore_frozen,
                           rehearsal, rehearsal_customers,
                           email_enabled, sms_enabled, whatsapp_enabled, push_enabled,
                           quiet_start_hour, quiet_end_hour, quiet_expiry_policy,
                           per_customer_daily_cap, per_org_hourly_cap,
                           reconnect_ramp_per_tick, attempt_retention_days,
                           updated_ts, updated_by
                       ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        org,
                        next_version,
                        int(body.dispatcher_enabled),
                        int(body.paused),
                        int(body.rehearsal),
                        allow_json,
                        int(body.email_enabled),
                        int(body.sms_enabled),
                        int(body.whatsapp_enabled),
                        int(body.push_enabled),
                        body.quiet_start_hour,
                        body.quiet_end_hour,
                        body.quiet_expiry_policy,
                        body.per_customer_daily_cap,
                        body.per_org_hourly_cap,
                        body.reconnect_ramp_per_tick,
                        body.attempt_retention_days,
                        stamp,
                        actor_id,
                    ),
                )
            else:
                conn.execute(
                    """UPDATE reward_dispatch_policy
                       SET version=?, dispatcher_enabled=?, paused=?,
                           rehearsal=?, rehearsal_customers=?,
                           email_enabled=?, sms_enabled=?, whatsapp_enabled=?, push_enabled=?,
                           quiet_start_hour=?, quiet_end_hour=?, quiet_expiry_policy=?,
                           per_customer_daily_cap=?, per_org_hourly_cap=?,
                           reconnect_ramp_per_tick=?, attempt_retention_days=?,
                           updated_ts=?, updated_by=?
                       WHERE organization_id=? AND version=?""",
                    (
                        next_version,
                        int(body.dispatcher_enabled),
                        int(body.paused),
                        int(body.rehearsal),
                        allow_json,
                        int(body.email_enabled),
                        int(body.sms_enabled),
                        int(body.whatsapp_enabled),
                        int(body.push_enabled),
                        body.quiet_start_hour,
                        body.quiet_end_hour,
                        body.quiet_expiry_policy,
                        body.per_customer_daily_cap,
                        body.per_org_hourly_cap,
                        body.reconnect_ramp_per_tick,
                        body.attempt_retention_days,
                        stamp,
                        actor_id,
                        org,
                        body.version,
                    ),
                )
            result = {"policy": load_policy(conn, org)}
            audit_action = "reward_notice.configure_policy"
            audit_target = org

        elif isinstance(body, StaffReconcileRestore):
            if frozen:
                raise Refusal(409, "frozen")
            current = load_policy(conn, org)
            if int(current["version"]) != body.version:
                raise Refusal(409, "stale_version")
            if not current["restore_frozen"]:
                raise Refusal(409, "conflict")
            next_version = body.version + 1
            conn.execute(
                """UPDATE reward_dispatch_policy
                   SET restore_frozen=0, paused=1, dispatcher_enabled=0,
                       version=?, updated_ts=?, updated_by=?
                   WHERE organization_id=? AND version=?""",
                (next_version, stamp, actor_id, org, body.version),
            )
            result = {"policy": load_policy(conn, org), "reconciled": True}
            audit_action = "reward_notice.reconcile_restore"
            audit_target = org

        elif isinstance(body, StaffApproveNotice):
            if frozen:
                raise Refusal(409, "frozen")
            policy = load_policy(conn, org)
            if policy["restore_frozen"]:
                raise Refusal(409, "restore_frozen")
            result = _approve_notice_in_tx(
                conn,
                service.settings,
                org,
                branch,
                actor_id,
                body.notice_id,
                expected_version=body.version,
                policy=policy,
                now_ts=stamp,
            )
            audit_action = "reward_notice.approve"
            audit_target = body.notice_id

        elif isinstance(body, StaffCancelNotice):
            row = conn.execute(
                f"SELECT version, state FROM reward_notice WHERE id=? AND {_SCOPE}",
                (body.notice_id, org, branch),
            ).fetchone()
            if row is None:
                raise Refusal(404, "not_found")
            if int(row["version"]) != body.version:
                raise Refusal(409, "stale_version")
            if str(row["state"]) in ("cancelled", "expired", "delivery_confirmed"):
                raise Refusal(409, "conflict")
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET state='cancelled', last_reason=?, next_attempt_ts=0, updated_ts=?
                   WHERE notice_id=? AND state IN ('pending_review','queued','transient_failed')""",
                (body.reason, stamp, body.notice_id),
            )
            new_state = recompute_notice_state_in_tx(
                conn,
                body.notice_id,
                stamp,
                reason_override=body.reason,
                fallback_state="cancelled",
            )
            _log_event(
                conn,
                notice_id=body.notice_id,
                org=org,
                branch=branch,
                ts=stamp,
                actor_kind="owner",
                actor_id=actor_id,
                action="cancelled",
                reason=body.reason,
            )
            result = {"id": body.notice_id, "state": new_state}
            audit_action = "reward_notice.cancel"
            audit_target = body.notice_id

        elif isinstance(body, StaffResolveUnknown):
            row = conn.execute(
                f"""SELECT id, notice_id, channel, state FROM reward_notice_dispatch
                    WHERE id=? AND {_SCOPE}""",
                (body.dispatch_id, org, branch),
            ).fetchone()
            if row is None:
                raise Refusal(404, "not_found")
            if str(row["state"]) != "unknown_outcome":
                raise Refusal(409, "conflict")
            nid = str(row["notice_id"])
            ch = str(row["channel"])
            if body.resolution == "confirmed_external":
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET state='delivery_confirmed',
                           accepted_ts=coalesce(accepted_ts, ?),
                           confirmed_ts=?, last_reason='owner_reconciled', updated_ts=?
                       WHERE id=?""",
                    (stamp, stamp, stamp, body.dispatch_id),
                )
                target_state = "delivery_confirmed"
            else:
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET state='cancelled', last_reason='owner_reconciled_cancel', updated_ts=?
                       WHERE id=?""",
                    (stamp, body.dispatch_id),
                )
                target_state = "cancelled"
            _log_event(
                conn,
                notice_id=nid,
                org=org,
                branch=branch,
                ts=stamp,
                actor_kind="owner",
                actor_id=actor_id,
                action="reconciled",
                channel=ch,
                reason=body.resolution,
            )
            parent_state = recompute_notice_state_in_tx(conn, nid, stamp)
            result = {
                "dispatch_id": body.dispatch_id,
                "notice_id": nid,
                "dispatch_state": target_state,
                "notice_state": parent_state,
            }
            audit_action = "reward_notice.resolve_unknown"
            audit_target = nid

        elif isinstance(body, StaffResendNotice):
            if frozen:
                raise Refusal(409, "frozen")
            policy = load_policy(conn, org)
            if policy["restore_frozen"]:
                raise Refusal(409, "restore_frozen")
            result = _create_resend_in_tx(
                conn,
                service.settings,
                org,
                branch,
                actor_id,
                body,
                policy=policy,
                now_ts=stamp,
            )
            audit_action = "reward_notice.resend"
            audit_target = str(result["id"])

        elif isinstance(body, StaffScheduleReminder):
            if frozen:
                raise Refusal(409, "frozen")
            policy = load_policy(conn, org)
            if policy["restore_frozen"]:
                raise Refusal(409, "restore_frozen")
            result = _create_reminder_in_tx(
                conn,
                service.settings,
                org,
                branch,
                actor_id,
                body.award_id,
                policy=policy,
                now_ts=stamp,
            )
            audit_action = "reward_notice.schedule_reminder"
            audit_target = str(result["id"])

        elif isinstance(body, StaffLogManualContact):
            award = conn.execute(
                """SELECT a.id, a.campaign, a.member, c.org, c.branch
                   FROM campaign_award a JOIN campaign c ON c.id=a.campaign
                   WHERE a.id=? AND c.org=? AND c.branch=?""",
                (body.award_id, org, branch),
            ).fetchone()
            if award is None:
                raise Refusal(404, "not_found")
            link = conn.execute(
                f"SELECT customer_id FROM loyalty_link WHERE {_SCOPE} AND member_id=?",
                (org, branch, str(award["member"])),
            ).fetchone()
            if link is None:
                raise Refusal(409, "conflict")
            customer_id = str(link["customer_id"])
            latest_notice = conn.execute(
                """SELECT id FROM reward_notice
                   WHERE award_id=? AND purpose='award_available'
                   ORDER BY occurrence DESC LIMIT 1""",
                (body.award_id,),
            ).fetchone()
            notice_id = str(latest_notice["id"]) if latest_notice is not None else None
            contact_id = secrets.token_hex(16)
            conn.execute(
                """INSERT INTO reward_manual_contact (
                       id, organization_id, branch_id, customer_id,
                       campaign_id, award_id, notice_id, actor_id,
                       channel, outcome, next_step,
                       external_data_exit_acknowledged, ts
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    contact_id,
                    org,
                    branch,
                    customer_id,
                    str(award["campaign"]),
                    body.award_id,
                    notice_id,
                    actor_id,
                    body.channel,
                    body.outcome,
                    body.next_step,
                    int(body.external_data_exit_acknowledged),
                    stamp,
                ),
            )
            result = {
                "id": contact_id,
                "award_id": body.award_id,
                "notice_id": notice_id,
                "channel": body.channel,
                "outcome": body.outcome,
                "next_step": body.next_step,
                "ts": stamp,
            }
            audit_action = "reward_notice.manual_contact"
            audit_target = body.award_id

        else:
            # StaffPruneAttempts
            pruned = prune_old_attempts_in_tx(conn, org, now_ts=stamp)
            result = {"pruned": pruned}
            audit_action = "reward_notice.prune_attempts"
            audit_target = org

        store.remember(actor, key, fingerprint, json.dumps(result))
        store.audit(actor, audit_action, audit_target, branch)
        return result


def _approve_notice_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    actor_id: str,
    notice_id: str,
    *,
    expected_version: int,
    policy: Row,
    now_ts: int,
) -> Row:
    row = conn.execute(
        f"""SELECT id, installation_id, subject_key, award_id, customer_id,
                   purpose, occurrence, delivery_strategy, state, reason, version, expires_ts
            FROM reward_notice WHERE id=? AND {_SCOPE}""",
        (notice_id, org, branch),
    ).fetchone()
    if row is None:
        raise Refusal(404, "not_found")
    if int(row["version"]) != expected_version:
        raise Refusal(409, "stale_version")
    current_state = str(row["state"])
    if current_state not in ("pending_review", "portal_only"):
        raise Refusal(409, "conflict")
    if (
        current_state == "portal_only"
        and str(row["reason"] or "") != "provider_not_configured"
    ):
        raise Refusal(409, "conflict")
    if row["customer_id"] is None:
        raise Refusal(409, "conflict")
    if row["award_id"] is not None:
        award = conn.execute(
            "SELECT state, expires FROM campaign_award WHERE id=?", (row["award_id"],)
        ).fetchone()
        if (
            award is None
            or str(award["state"]) != "available"
            or int(award["expires"]) <= now_ts
        ):
            raise Refusal(409, "award_unavailable")

    customer_id = str(row["customer_id"])
    purpose: NoticePurpose = str(row["purpose"])  # type: ignore[assignment]
    strategy: DeliveryStrategy = str(row["delivery_strategy"])  # type: ignore[assignment]

    selected, block_reason, any_enabled = _select_channels_for_notice(
        conn,
        settings,
        org,
        branch,
        customer_id,
        purpose=purpose,
        notice_mode="automatic",
        delivery_strategy=strategy,
        policy=policy,
    )
    if not selected or not any_enabled:
        raise Refusal(409, block_reason or "provider_not_configured")

    # Queue existing pending_review dispatches that are still eligible, cancel ineligible ones,
    # and insert newly enabled authorized dispatches.
    selected_map = {ch: (dv, cv) for ch, dv, cv in selected}
    existing = conn.execute(
        "SELECT id, channel, state FROM reward_notice_dispatch WHERE notice_id=?",
        (notice_id,),
    ).fetchall()
    existing_channels: set[str] = set()
    for disp in existing:
        ch = str(disp["channel"])
        existing_channels.add(ch)
        if str(disp["state"]) == "pending_review":
            if ch in selected_map:
                dv, cv = selected_map[ch]
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET state='queued', destination_version=?, consent_version=?,
                           rehearsal=?, next_attempt_ts=?, last_reason='owner_approved',
                           updated_ts=?
                       WHERE id=?""",
                    (dv, cv, int(policy["rehearsal"]), now_ts, now_ts, disp["id"]),
                )
            else:
                conn.execute(
                    """UPDATE reward_notice_dispatch
                       SET state='cancelled', last_reason='channel_ineligible_at_approval',
                           next_attempt_ts=0, updated_ts=?
                       WHERE id=?""",
                    (now_ts, disp["id"]),
                )
    for priority, (ch, dv, cv) in enumerate(selected):
        if ch not in existing_channels:
            _create_dispatch_row_in_tx(
                conn,
                notice_id=notice_id,
                installation_id=str(row["installation_id"]),
                subject_key=str(row["subject_key"]),
                purpose=purpose,
                occurrence=int(row["occurrence"]),
                org=org,
                branch=branch,
                channel=ch,
                priority=priority + len(existing_channels),
                state="queued",
                destination_version=dv,
                consent_version=cv,
                rehearsal=bool(policy["rehearsal"]),
                last_reason="owner_approved",
                ts=now_ts,
            )

    conn.execute(
        """UPDATE reward_notice
           SET state='queued', reason='owner_approved', approved_by=?, approved_ts=?,
               version=version+1, updated_ts=?
           WHERE id=?""",
        (actor_id, now_ts, now_ts, notice_id),
    )
    _log_event(
        conn,
        notice_id=notice_id,
        org=org,
        branch=branch,
        ts=now_ts,
        actor_kind="owner",
        actor_id=actor_id,
        action="approved",
        reason="owner_approved",
    )
    return {
        "id": notice_id,
        "state": "queued",
        "version": expected_version + 1,
        "channels": [ch for ch, _, _ in selected],
    }


def _create_resend_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    actor_id: str,
    body: StaffResendNotice,
    *,
    policy: Row,
    now_ts: int,
) -> Row:
    award = conn.execute(
        """SELECT a.id, a.campaign, a.member, a.reward_id, a.state, a.expires, c.rules
           FROM campaign_award a JOIN campaign c ON c.id=a.campaign
           WHERE a.id=? AND c.org=? AND c.branch=?""",
        (body.award_id, org, branch),
    ).fetchone()
    if award is None:
        raise Refusal(404, "not_found")
    if str(award["state"]) != "available" or int(award["expires"]) <= now_ts:
        raise Refusal(409, "award_unavailable")
    link = conn.execute(
        f"SELECT customer_id FROM loyalty_link WHERE {_SCOPE} AND member_id=?",
        (org, branch, str(award["member"])),
    ).fetchone()
    if link is None:
        raise Refusal(409, "conflict")
    customer_id = str(link["customer_id"])

    prior_rows = conn.execute(
        """SELECT id, occurrence, state, created_ts, portal_notice_id, delivery_strategy
           FROM reward_notice
           WHERE award_id=? AND purpose='award_available'
           ORDER BY occurrence DESC""",
        (body.award_id,),
    ).fetchall()
    if not prior_rows:
        raise Refusal(409, "no_initial_notice")
    latest = prior_rows[0]
    latest_occ = int(latest["occurrence"])
    if latest_occ > MAX_RESENDS:
        raise Refusal(429, "resend_limit_reached")
    if str(latest["state"]) in ("queued", "sending", "unknown_outcome"):
        raise Refusal(409, "dispatch_in_progress")
    if now_ts - int(latest["created_ts"]) < RESEND_COOLDOWN_SECONDS:
        raise Refusal(429, "resend_cooldown")

    rules = Rules.model_validate_json(str(award["rules"]))
    selected, block_reason, any_enabled = _select_channels_for_notice(
        conn,
        settings,
        org,
        branch,
        customer_id,
        purpose="award_available",
        notice_mode="automatic",
        delivery_strategy="preferred_with_fallback"
        if body.channel is not None
        else rules.delivery_strategy,
        policy=policy,
        preferred_override=body.channel,
    )
    if body.channel is not None:
        selected = [item for item in selected if item[0] == body.channel]
    if not selected or not any_enabled:
        raise Refusal(409, block_reason or "channel_ineligible")

    installation_id = ensure_installation_id(conn, now_ts)
    next_occ = latest_occ + 1
    notice_id = secrets.token_hex(16)
    conn.execute(
        """INSERT INTO reward_notice (
               id, installation_id, organization_id, branch_id,
               campaign_id, award_id, subject_key, member_id, customer_id,
               purpose, occurrence, notice_mode, delivery_strategy,
               state, portal_notice_id, reason, version, expires_ts,
               approved_by, approved_ts, created_ts, updated_ts
           ) VALUES (
               ?, ?, ?, ?,
               ?, ?, ?, ?, ?,
               'award_available', ?, ?, ?,
               'queued', ?, ?, 1, ?,
               ?, ?, ?, ?
           )""",
        (
            notice_id,
            installation_id,
            org,
            branch,
            str(award["campaign"]),
            body.award_id,
            body.award_id,
            str(award["member"]),
            customer_id,
            next_occ,
            rules.notice_mode,
            rules.delivery_strategy,
            latest["portal_notice_id"],
            body.reason,
            int(award["expires"]),
            actor_id,
            now_ts,
            now_ts,
            now_ts,
        ),
    )
    for priority, (ch, dv, cv) in enumerate(selected):
        _create_dispatch_row_in_tx(
            conn,
            notice_id=notice_id,
            installation_id=installation_id,
            subject_key=body.award_id,
            purpose="award_available",
            occurrence=next_occ,
            org=org,
            branch=branch,
            channel=ch,
            priority=priority,
            state="queued",
            destination_version=dv,
            consent_version=cv,
            rehearsal=bool(policy["rehearsal"]),
            last_reason=body.reason,
            ts=now_ts,
        )
    _log_event(
        conn,
        notice_id=notice_id,
        org=org,
        branch=branch,
        ts=now_ts,
        actor_kind="owner",
        actor_id=actor_id,
        action="resend_requested",
        channel=selected[0][0],
        reason=body.reason,
    )
    return {
        "id": notice_id,
        "award_id": body.award_id,
        "occurrence": next_occ,
        "state": "queued",
        "channels": [ch for ch, _, _ in selected],
    }


def _create_reminder_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    actor_id: str,
    award_id: str,
    *,
    policy: Row,
    now_ts: int,
) -> Row:
    award = conn.execute(
        """SELECT a.id, a.campaign, a.member, a.reward_id, a.state, a.expires, c.rules
           FROM campaign_award a JOIN campaign c ON c.id=a.campaign
           WHERE a.id=? AND c.org=? AND c.branch=?""",
        (award_id, org, branch),
    ).fetchone()
    if award is None:
        raise Refusal(404, "not_found")
    if str(award["state"]) != "available" or int(award["expires"]) <= now_ts:
        raise Refusal(409, "award_unavailable")
    link = conn.execute(
        f"SELECT customer_id FROM loyalty_link WHERE {_SCOPE} AND member_id=?",
        (org, branch, str(award["member"])),
    ).fetchone()
    if link is None:
        raise Refusal(409, "conflict")
    customer_id = str(link["customer_id"])
    existing_rem = conn.execute(
        "SELECT id FROM reward_notice WHERE award_id=? AND purpose='award_reminder' LIMIT 1",
        (award_id,),
    ).fetchone()
    if existing_rem is not None:
        raise Refusal(409, "reminder_already_scheduled")

    rules = Rules.model_validate_json(str(award["rules"]))
    portal_decision = contact_preferences.channel_eligibility(
        conn,
        settings,
        org,
        branch,
        customer_id,
        "award_reminder",
        "portal",
    )
    selected, block_reason, any_enabled = _select_channels_for_notice(
        conn,
        settings,
        org,
        branch,
        customer_id,
        purpose="award_reminder",
        notice_mode=rules.notice_mode,
        delivery_strategy=rules.delivery_strategy,
        policy=policy,
    )
    if not portal_decision.eligible and not (selected and any_enabled):
        raise Refusal(409, block_reason or portal_decision.reason)

    installation_id = ensure_installation_id(conn, now_ts)
    portal_notice_id: str | None = None
    if portal_decision.eligible:
        portal_notice_id = secrets.token_hex(16)
        conn.execute(
            """INSERT INTO reward_portal_notice (
                   id, organization_id, branch_id, customer_id,
                   campaign_id, award_id, subject_key, purpose, occurrence,
                   reward_id, expires_ts, status, created_ts, read_ts, updated_ts
               ) VALUES (?, ?, ?, ?, ?, ?, ?, 'award_reminder', 1, ?, ?, 'active', ?, NULL, ?)""",
            (
                portal_notice_id,
                org,
                branch,
                customer_id,
                str(award["campaign"]),
                award_id,
                award_id,
                str(award["reward_id"]),
                int(award["expires"]),
                now_ts,
                now_ts,
            ),
        )
    notice_state: NoticeState = (
        "queued" if (selected and any_enabled) else "portal_only"
    )
    notice_id = secrets.token_hex(16)
    conn.execute(
        """INSERT INTO reward_notice (
               id, installation_id, organization_id, branch_id,
               campaign_id, award_id, subject_key, member_id, customer_id,
               purpose, occurrence, notice_mode, delivery_strategy,
               state, portal_notice_id, reason, version, expires_ts,
               approved_by, approved_ts, created_ts, updated_ts
           ) VALUES (
               ?, ?, ?, ?,
               ?, ?, ?, ?, ?,
               'award_reminder', 1, ?, ?,
               ?, ?, 'reminder_scheduled', 1, ?,
               ?, ?, ?, ?
           )""",
        (
            notice_id,
            installation_id,
            org,
            branch,
            str(award["campaign"]),
            award_id,
            award_id,
            str(award["member"]),
            customer_id,
            rules.notice_mode,
            rules.delivery_strategy,
            notice_state,
            portal_notice_id,
            int(award["expires"]),
            actor_id,
            now_ts,
            now_ts,
            now_ts,
        ),
    )
    if selected and any_enabled:
        for priority, (ch, dv, cv) in enumerate(selected):
            _create_dispatch_row_in_tx(
                conn,
                notice_id=notice_id,
                installation_id=installation_id,
                subject_key=award_id,
                purpose="award_reminder",
                occurrence=1,
                org=org,
                branch=branch,
                channel=ch,
                priority=priority,
                state="queued",
                destination_version=dv,
                consent_version=cv,
                rehearsal=bool(policy["rehearsal"]),
                last_reason="reminder_scheduled",
                ts=now_ts,
            )
    _log_event(
        conn,
        notice_id=notice_id,
        org=org,
        branch=branch,
        ts=now_ts,
        actor_kind="owner",
        actor_id=actor_id,
        action="created",
        reason="reminder_scheduled",
    )
    return {
        "id": notice_id,
        "award_id": award_id,
        "purpose": "award_reminder",
        "state": notice_state,
        "channels": [ch for ch, _, _ in selected] if any_enabled else [],
    }


def _execute_dispatch_now(
    service: Service,
    session: Session,
    body: StaffDispatchNow,
    key: str,
    fingerprint: str,
    *,
    worker_running: bool,
    transports: Mapping[ExternalChannel, NoticeTransport] | None,
    rehearsal_transport: NoticeTransport | None,
) -> Row:
    """Execute one owner-triggered manual dispatch strictly outside SQLite locks."""
    stamp = now()
    wid = f"manual-{secrets.token_hex(6)}"
    with service.store(write=True) as store:
        actor, frozen = _authorize_owner(
            service, store, session, branch_id=body.branch_id
        )
        org = str(actor["organization_id"])
        branch = body.branch_id
        actor_id = str(actor["id"])
        conn = store.conn

        previous = store.previous(actor, key)
        if previous is not None:
            if previous["fingerprint"] != fingerprint:
                raise Refusal(409, "conflict")
            return dict(json.loads(previous["result"]))

        if frozen:
            raise Refusal(409, "frozen")
        policy = load_policy(conn, org)
        if policy["restore_frozen"]:
            raise Refusal(409, "restore_frozen")

        row = conn.execute(
            f"SELECT state, version FROM reward_notice WHERE id=? AND {_SCOPE}",
            (body.notice_id, org, branch),
        ).fetchone()
        if row is None:
            raise Refusal(404, "not_found")
        if int(row["version"]) != body.version:
            raise Refusal(409, "stale_version")
        if str(row["state"]) in ("pending_review", "portal_only"):
            _approve_notice_in_tx(
                conn,
                service.settings,
                org,
                branch,
                actor_id,
                body.notice_id,
                expected_version=body.version,
                policy=policy,
                now_ts=stamp,
            )
        elif str(row["state"]) not in ("queued", "transient_failed"):
            raise Refusal(409, "conflict")
        else:
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET next_attempt_ts=?
                   WHERE notice_id=? AND state IN ('queued','transient_failed')""",
                (stamp, body.notice_id),
            )

        claimed = _claim_dispatches_in_tx(
            conn,
            service.settings,
            worker_id=wid,
            now_ts=stamp,
            max_batch=MAX_BATCH_SIZE,
            only_notice_id=body.notice_id,
            only_org=org,
            allow_paused_manual=True,
        )

    # Phase B: outside SQLite lock!
    if claimed:
        outcomes = _execute_claimed(
            claimed,
            transports=transports,
            rehearsal_transport=rehearsal_transport,
        )
    else:
        outcomes = []

    # Phase C: record results + idempotency receipt + audit.
    with service.store(write=True) as store:
        actor, _ = _authorize_owner(service, store, session, branch_id=body.branch_id)
        if outcomes:
            _record_results_in_tx(store.conn, service.settings, outcomes, worker_id=wid)
        detail = _notice_detail_in_tx(
            store.conn,
            str(actor["organization_id"]),
            body.branch_id,
            body.notice_id,
            now_ts=now(),
            worker_available=bool(
                service.settings.reward_dispatcher and worker_running
            ),
        )
        receipt: Row = {
            "id": detail["id"],
            "state": detail["state"],
            "reason": detail["reason"],
            "version": detail["version"],
            "dispatched": len(outcomes),
            "next_action": detail["next_action"],
        }
        store.remember(actor, key, fingerprint, json.dumps(receipt))
        store.audit(actor, "reward_notice.dispatch_now", body.notice_id, body.branch_id)
        return receipt
