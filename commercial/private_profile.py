"""Encrypted private customer profiles with strict owner and titular authorization."""

import json
import re
import secrets
import sqlite3
import time
import unicodedata
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from . import (
    contact_preferences,
    private_photo,
    push_subscriptions,
    reward_notice_ops,
)
from .contact_preferences import (
    StaffContactHistory,
    StaffContactRecordOptOut,
    StaffContactRecordProviderSuppression,
)
from .models import Identifier, Input, Password, Settings, Version
from .private_crypto import (
    PURPOSE_PROFILE,
    CipherEnvelope,
    DecryptionError,
    KeyUnavailableError,
    resolve_cipher,
    unlink_encrypted_blob,
)
from .private_photo import (
    StaffPhotoDelete,
    StaffPhotoHistory,
    StaffPhotoRevalidate,
)
from .service import Refusal, Service, Session
from .store import Row, Store

Channel = Literal["portal", "email", "sms", "whatsapp", "push", "in_person"]
ReadPurpose = Literal["award_contact", "customer_request"]
ExportPurpose = Literal["rights_export"]
ClearPurpose = Literal["customer_request", "closure"]
RevealField = Literal["phone", "email"]
RequestEvidence = Literal[
    "in_person_verified", "written_request", "portal_support_ticket"
]

_COUNTRY_DIAL: dict[str, str] = {
    "AR": "+54",
    "BR": "+55",
    "CL": "+56",
    "ES": "+34",
    "MX": "+52",
    "PY": "+595",
    "US": "+1",
    "UY": "+598",
}
_KNOWN_PREFIXES = tuple(
    sorted(
        {
            "+1",
            "+34",
            "+44",
            "+52",
            "+54",
            "+55",
            "+56",
            "+57",
            "+58",
            "+591",
            "+593",
            "+595",
            "+598",
        },
        key=len,
        reverse=True,
    )
)
_LOCAL_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$")
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_TLD_RE = re.compile(r"^[a-z]{2,63}$")
_E164_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
_DIAL_RE = re.compile(r"^\+[1-9][0-9]{0,2}$")
_FORMAT_STRIP_RE = re.compile(r"[\s().\-\u00a0]+")
_SCOPE = "organization_id=? AND branch_id=?"


def now() -> int:
    """Return current Unix timestamp in seconds."""
    return int(time.time())


def _clean_text(value: str | None, *, max_len: int = 64) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped or len(stripped) > max_len:
        raise ValueError("Invalid text length")
    if not stripped.isprintable() or any(
        unicodedata.category(ch) in {"Cc", "Cf", "Cs"} for ch in stripped
    ):
        raise ValueError("Printable text required")
    return unicodedata.normalize("NFC", stripped)


def _resolve_dial_code(country: str) -> str:
    cleaned = country.strip().upper()
    if cleaned in _COUNTRY_DIAL:
        return _COUNTRY_DIAL[cleaned]
    if _DIAL_RE.fullmatch(cleaned):
        return cleaned
    raise ValueError("Invalid country calling code")


def normalize_phone(raw: str, country_code: str | None = None) -> str:
    """Normalize an international phone number to strict E.164 with explicit country."""
    if not raw or not raw.isascii():
        raise ValueError("Invalid phone characters")
    compact = _FORMAT_STRIP_RE.sub("", raw)
    if not compact:
        raise ValueError("Phone number cannot be empty")
    if compact.startswith("+"):
        if not _E164_RE.fullmatch(compact):
            raise ValueError("Invalid E.164 phone number")
        if country_code is not None:
            dial = _resolve_dial_code(country_code)
            if not compact.startswith(dial):
                raise ValueError("Phone number does not match country code")
        if compact.startswith("+598") and (len(compact) != 12 or compact[4] == "0"):
            raise ValueError("Invalid +598 E.164 subscriber length")
        return compact
    if country_code is None:
        raise ValueError("Explicit country code required for non-E.164 phone")
    dial = _resolve_dial_code(country_code)
    if not compact.isdigit():
        raise ValueError("National phone number must contain digits only")
    national = compact
    if dial == "+598" and national.startswith("0"):
        national = national[1:]
    combined = dial + national
    if not _E164_RE.fullmatch(combined):
        raise ValueError("Invalid normalized E.164 phone number")
    if dial == "+598" and (len(combined) != 12 or combined[4] == "0"):
        raise ValueError("Invalid +598 subscriber length")
    return combined


def format_phone_local(e164: str) -> str:
    """Format an E.164 number for readable local and international display."""
    if e164.startswith("+598") and len(e164) == 12:
        subscriber = e164[4:]
        if subscriber.startswith("9"):
            return f"+598 {subscriber[:2]} {subscriber[2:5]} {subscriber[5:]}"
        return f"+598 {subscriber[:4]} {subscriber[4:]}"
    for prefix in _KNOWN_PREFIXES:
        if e164.startswith(prefix):
            rest = e164[len(prefix) :]
            groups = [rest[i : i + 3] for i in range(0, len(rest), 3)]
            return f"{prefix} {' '.join(groups)}"
    rest = e164[1:]
    groups = [rest[i : i + 3] for i in range(0, len(rest), 3)]
    return f"+{' '.join(groups)}"


def mask_phone(e164: str) -> str:
    """Mask an E.164 number keeping only country code prefix and last two digits."""
    tail = e164[-2:]
    for prefix in _KNOWN_PREFIXES:
        if e164.startswith(prefix):
            hidden = max(2, len(e164) - len(prefix) - 2)
            return f"{prefix} {'*' * hidden}{tail}"
    return f"+{'*' * max(4, len(e164) - 3)}{tail}"


def normalize_email(raw: str) -> str:
    """Validate an email without collapsing distinct local parts into one."""
    value = raw.strip()
    if (
        not value
        or len(value) > 254
        or not value.isascii()
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
        or value.count("@") != 1
    ):
        raise ValueError("Invalid email address")
    local, domain = value.split("@", 1)
    if (
        not _LOCAL_EMAIL_RE.fullmatch(local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
    ):
        raise ValueError("Invalid email local part")
    domain_lower = domain.lower()
    if len(domain_lower) > 253 or "." not in domain_lower:
        raise ValueError("Invalid email domain")
    labels = domain_lower.split(".")
    if any(not _DOMAIN_LABEL_RE.fullmatch(label) for label in labels):
        raise ValueError("Invalid email domain label")
    if not _TLD_RE.fullmatch(labels[-1]):
        raise ValueError("Invalid email top-level domain")
    return f"{local}@{domain_lower}"


def mask_email(email: str) -> str:
    """Mask an email address keeping only the initial character and domain."""
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        return f"*@{domain}"
    return f"{local[0]}***@{domain}"


class ProfileFields(Input):
    """Strict optional private profile fields excluding prohibited sensitive data."""

    greeting_name: str | None = Field(default=None, max_length=64)
    given_name: str | None = Field(default=None, max_length=64)
    family_name: str | None = Field(default=None, max_length=64)
    phone: str | None = Field(default=None, max_length=32)
    phone_country: str | None = Field(default=None, max_length=8)
    whatsapp_available: bool = False
    email: str | None = Field(default=None, max_length=254)
    timezone: str | None = Field(default=None, max_length=64)
    preferred_channel: Channel | None = None

    @field_validator("greeting_name", "given_name", "family_name")
    @classmethod
    def check_names(cls, value: str | None) -> str | None:
        """Require clean printable Unicode without directional overrides."""
        return _clean_text(value, max_len=64)

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, value: str | None) -> str | None:
        """Accept installed IANA time zones only."""
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown time zone") from exc
        return value

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str | None) -> str | None:
        """Validate email while preserving distinct local parts verbatim."""
        if value is None:
            return None
        return normalize_email(value)

    @model_validator(mode="after")
    def check_phone_and_channel(self) -> "ProfileFields":
        """Normalize phone with explicit country and prevent WhatsApp without phone."""
        if self.phone is None:
            if self.phone_country is not None:
                raise ValueError("Country code provided without phone number")
            if self.whatsapp_available:
                raise ValueError("WhatsApp availability requires a phone number")
        else:
            self.phone = normalize_phone(self.phone, self.phone_country)
            self.phone_country = None
        return self


class StaffScope(Input):
    """Identify one customer within a single organization branch."""

    branch_id: Identifier
    customer_id: Identifier


class StaffSummary(StaffScope):
    """Load masked private profile summary on demand for a permitted purpose."""

    action: Literal["summary"]
    purpose: ReadPurpose


class StaffReveal(StaffScope):
    """Explicitly reveal unmasked phone or email for an authorized action."""

    action: Literal["reveal"]
    purpose: ReadPurpose
    fields: list[RevealField] = Field(min_length=1, max_length=2)
    confirmed: Literal[True]

    @field_validator("fields")
    @classmethod
    def unique_fields(cls, values: list[RevealField]) -> list[RevealField]:
        """Deduplicate requested contact fields preserving order."""
        return list(dict.fromkeys(values))


class StaffExport(StaffScope):
    """Export one subject's private profile, event log, and branch awards."""

    action: Literal["export"]
    purpose: ExportPurpose = "rights_export"


class StaffHistory(StaffScope):
    """Page through sanitized private profile access and mutation events."""

    action: Literal["history"]
    purpose: ReadPurpose | ExportPurpose = "customer_request"
    before: Version | None = None


class StaffAssistedUpsert(ProfileFields, StaffScope):
    """Owner-assisted create or correction with verifiable customer request evidence."""

    action: Literal["assisted_upsert"]
    version: int = Field(ge=0, lt=2**63)
    request_evidence: RequestEvidence
    titular_verified_in_person: Literal[True]


class StaffLogCopy(StaffScope):
    """Record an explicit owner copy action on a revealed contact field."""

    action: Literal["log_copy"]
    purpose: ReadPurpose
    field: RevealField


class StaffClear(StaffScope):
    """Purge a customer's private contact fields without erasing economic records."""

    action: Literal["clear"]
    version: Version
    purpose: ClearPurpose
    confirmed: Literal[True]


class StaffRevalidate(StaffScope):
    """Clear post-restore revalidation flag after independent titular verification."""

    action: Literal["revalidate"]
    version: Version
    request_evidence: RequestEvidence
    titular_verified_in_person: Literal[True]


StaffRead = Annotated[
    StaffSummary
    | StaffReveal
    | StaffExport
    | StaffHistory
    | StaffPhotoHistory
    | StaffContactHistory,
    Field(discriminator="action"),
]
StaffWrite = Annotated[
    StaffAssistedUpsert
    | StaffLogCopy
    | StaffClear
    | StaffRevalidate
    | StaffPhotoDelete
    | StaffPhotoRevalidate
    | StaffContactRecordOptOut
    | StaffContactRecordProviderSuppression,
    Field(discriminator="action"),
]


class PortalPrivateView(Input):
    """Read the signed-in titular's own private profile."""

    action: Literal["private_view"]


class PortalPrivateUpdate(ProfileFields):
    """Create or update the signed-in titular's own private profile after re-auth."""

    action: Literal["private_update"]
    password: Password
    version: int = Field(ge=0, lt=2**63)


class PortalPrivateClear(Input):
    """Delete the signed-in titular's own private profile after re-auth."""

    action: Literal["private_clear"]
    password: Password
    version: Version
    confirmed: Literal[True]


class PortalPrivateExport(Input):
    """Export the signed-in titular's own private data and awards after re-auth."""

    action: Literal["private_export"]
    password: Password


class PortalPrivateConfirm(Input):
    """Confirm an owner-assisted profile update after password re-auth."""

    action: Literal["private_confirm"]
    password: Password
    version: Version
    confirmed: Literal[True]


PortalPrivateCommand = (
    PortalPrivateView
    | PortalPrivateUpdate
    | PortalPrivateClear
    | PortalPrivateExport
    | PortalPrivateConfirm
)


def customer_awards(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> list[Row]:
    """Return branch-scoped campaign awards for rights export without exposing proofs."""
    members = [
        str(row[0])
        for row in conn.execute(
            """SELECT DISTINCT member_id FROM (
                SELECT member_id FROM loyalty_link
                WHERE organization_id=? AND branch_id=? AND customer_id=?
                UNION
                SELECT l.member_id FROM sales_subject s
                JOIN loyalty_consent l ON l.seq=s.consent
                WHERE s.customer_id=? AND l.organization_id=? AND l.branch_id=?
            )""",
            (org, branch, customer_id, customer_id, org, branch),
        ).fetchall()
    ]
    if not members:
        return []
    marks = ",".join("?" for _ in members)
    rows = conn.execute(
        f"""SELECT a.id, a.campaign, a.slot, a.reward_id,
                   CASE WHEN a.state IN ('earned','available') AND a.expires<=unixepoch()
                        THEN 'expired' ELSE a.state END AS state,
                   a.expires, a.receipt
            FROM campaign_award a
            JOIN campaign c ON c.id=a.campaign
            WHERE c.org=? AND c.branch=? AND a.member IN ({marks})
            ORDER BY a.rowid DESC LIMIT 100""",
        (org, branch, *members),
    ).fetchall()
    return [dict(row) for row in rows]


def _log_event(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    profile_ref: str | None,
    ts: int,
    *,
    actor_kind: Literal["titular", "owner", "staff", "system"],
    actor_id: str | None,
    action: str,
    purpose: str,
    evidence_ref: str | None = None,
    fields_mask: list[str] | None = None,
) -> None:
    mask = ",".join(sorted(set(fields_mask))) if fields_mask else None
    conn.execute(
        """INSERT INTO customer_private_event
           (organization_id, branch_id, customer_id, profile_ref, ts,
            actor_kind, actor_id, action, purpose, evidence_ref, fields_mask)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            org,
            branch,
            customer_id,
            profile_ref,
            ts,
            actor_kind,
            actor_id,
            action,
            purpose,
            evidence_ref,
            mask,
        ),
    )


def purge_on_close(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    actor_kind: Literal["titular", "owner", "staff"],
    actor_id: str | None,
) -> bool:
    """Immediately delete private contact ciphertext when a customer closes."""
    row = conn.execute(
        f"SELECT profile_ref FROM customer_private_profile WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    ).fetchone()
    if not row:
        return False
    conn.execute(
        f"DELETE FROM customer_private_profile WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    )
    _log_event(
        conn,
        org,
        branch,
        customer_id,
        str(row["profile_ref"]),
        now(),
        actor_kind=actor_kind,
        actor_id=actor_id,
        action="purge_close",
        purpose="closure",
    )
    return True


def _decrypt_row(settings: Settings, row: sqlite3.Row) -> dict[str, object]:
    try:
        cipher = resolve_cipher(settings)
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
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None
    except DecryptionError:
        raise Refusal(503, "private_data_corrupt") from None


def _encrypt_payload(
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    payload: dict[str, object],
) -> CipherEnvelope:
    try:
        cipher = resolve_cipher(settings)
        return cipher.encrypt_json(
            payload,
            org_id=org,
            branch_id=branch,
            customer_id=customer_id,
            record_type="profile",
            purpose=PURPOSE_PROFILE,
        )
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None


def _profile_row(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> sqlite3.Row | None:
    row = conn.execute(
        f"""SELECT organization_id, branch_id, customer_id, profile_ref,
                   enc_version, key_id, nonce, ciphertext, version,
                   phone_version, email_version, has_phone, has_email,
                   whatsapp_available, preferred_channel,
                   revalidation_required, assisted_pending,
                   created_ts, updated_ts
            FROM customer_private_profile
            WHERE {_SCOPE} AND customer_id=?""",
        (org, branch, customer_id),
    ).fetchone()
    return row if isinstance(row, sqlite3.Row) else None


def _events_page(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    before: int | None = None,
    include_actor_id: bool = False,
) -> Row:
    rows = conn.execute(
        f"""SELECT seq, ts, actor_kind, actor_id, action, purpose, evidence_ref, fields_mask
            FROM customer_private_event
            WHERE {_SCOPE} AND customer_id=? AND seq<?
            ORDER BY seq DESC LIMIT 51""",
        (org, branch, customer_id, before or 2**63 - 1),
    ).fetchall()
    items: list[Row] = []
    for row in rows[:50]:
        entry: Row = {
            "seq": row["seq"],
            "ts": row["ts"],
            "actor_kind": row["actor_kind"],
            "action": row["action"],
            "purpose": row["purpose"],
            "evidence_ref": row["evidence_ref"],
            "fields": row["fields_mask"].split(",") if row["fields_mask"] else [],
        }
        if include_actor_id:
            entry["actor_id"] = row["actor_id"]
        items.append(entry)
    return {
        "items": items,
        "next": items[-1]["seq"] if len(rows) > 50 else None,
    }


def _upsert(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    body: ProfileFields,
    *,
    expected_version: int,
    actor_kind: Literal["titular", "owner"],
    actor_id: str | None,
    purpose: str,
    evidence_ref: str | None = None,
) -> Row:
    existing = _profile_row(conn, org, branch, customer_id)
    ts = now()
    if existing is None:
        if expected_version != 0:
            raise Refusal(409, "stale_version")
        old_payload: dict[str, object] = {}
        profile_ref = secrets.token_hex(16)
        next_version = 1
        phone_changed = False
        email_changed = False
        phone_version = 1 if body.phone is not None else 0
        email_version = 1 if body.email is not None else 0
    else:
        if int(existing["version"]) != expected_version:
            raise Refusal(409, "stale_version")
        old_payload = _decrypt_row(settings, existing)
        profile_ref = str(existing["profile_ref"])
        next_version = expected_version + 1
        old_phone = old_payload.get("phone")
        old_email = old_payload.get("email")
        phone_changed = body.phone != old_phone
        email_changed = body.email != old_email
        phone_version = int(existing["phone_version"]) + int(phone_changed)
        email_version = int(existing["email_version"]) + int(email_changed)

    whatsapp_flag = bool(body.whatsapp_available and body.phone is not None)
    payload: dict[str, object] = {
        "greeting_name": body.greeting_name,
        "given_name": body.given_name,
        "family_name": body.family_name,
        "phone": body.phone,
        "phone_version": phone_version,
        "whatsapp_available": whatsapp_flag,
        "email": body.email,
        "email_version": email_version,
        "timezone": body.timezone,
        "preferred_channel": body.preferred_channel,
    }
    changed_fields = [
        field
        for field in (
            "greeting_name",
            "given_name",
            "family_name",
            "phone",
            "whatsapp_available",
            "email",
            "timezone",
            "preferred_channel",
        )
        if existing is None or old_payload.get(field) != payload.get(field)
    ]
    envelope = _encrypt_payload(settings, org, branch, customer_id, payload)
    assisted_pending = 1 if actor_kind == "owner" else 0
    revalidation_required = 0

    if existing is None:
        conn.execute(
            """INSERT INTO customer_private_profile (
                   organization_id, branch_id, customer_id, profile_ref,
                   enc_version, key_id, nonce, ciphertext,
                   version, phone_version, email_version,
                   has_phone, has_email, whatsapp_available, preferred_channel,
                   revalidation_required, assisted_pending,
                   created_ts, updated_ts, created_by, updated_by
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                org,
                branch,
                customer_id,
                profile_ref,
                envelope.enc_version,
                envelope.key_id,
                envelope.nonce,
                envelope.ciphertext,
                next_version,
                phone_version,
                email_version,
                int(body.phone is not None),
                int(body.email is not None),
                int(whatsapp_flag),
                body.preferred_channel,
                revalidation_required,
                assisted_pending,
                ts,
                ts,
                actor_id,
                actor_id,
            ),
        )
        action = "assisted_create" if actor_kind == "owner" else "create"
    else:
        conn.execute(
            """UPDATE customer_private_profile
               SET enc_version=?, key_id=?, nonce=?, ciphertext=?,
                   version=?, phone_version=?, email_version=?,
                   has_phone=?, has_email=?, whatsapp_available=?, preferred_channel=?,
                   revalidation_required=?, assisted_pending=?,
                   updated_ts=?, updated_by=?
               WHERE organization_id=? AND branch_id=? AND customer_id=? AND version=?""",
            (
                envelope.enc_version,
                envelope.key_id,
                envelope.nonce,
                envelope.ciphertext,
                next_version,
                phone_version,
                email_version,
                int(body.phone is not None),
                int(body.email is not None),
                int(whatsapp_flag),
                body.preferred_channel,
                revalidation_required,
                assisted_pending,
                ts,
                actor_id,
                org,
                branch,
                customer_id,
                expected_version,
            ),
        )
        action = "assisted_update" if actor_kind == "owner" else "update"

    _log_event(
        conn,
        org,
        branch,
        customer_id,
        profile_ref,
        ts,
        actor_kind=actor_kind,
        actor_id=actor_id,
        action=action,
        purpose=purpose,
        evidence_ref=evidence_ref,
        fields_mask=changed_fields,
    )
    if phone_changed:
        contact_preferences.invalidate_destination_in_tx(
            conn,
            org,
            branch,
            customer_id,
            destination_type="phone",
            destination_version=phone_version,
            actor_kind=actor_kind,
            actor_id=actor_id,
            ts=ts,
        )
    if email_changed:
        contact_preferences.invalidate_destination_in_tx(
            conn,
            org,
            branch,
            customer_id,
            destination_type="email",
            destination_version=email_version,
            actor_kind=actor_kind,
            actor_id=actor_id,
            ts=ts,
        )
    if (
        not phone_changed
        and existing is not None
        and bool(existing["whatsapp_available"])
        and not whatsapp_flag
    ):
        reward_notice_ops.cancel_for_customer_in_tx(
            conn,
            org,
            branch,
            customer_id,
            channels=("whatsapp",),
            reason="whatsapp_unavailable",
            actor_kind=actor_kind,
            actor_id=actor_id,
            ts=ts,
        )
    return {
        "profile_ref": profile_ref,
        "version": next_version,
        "phone_version": phone_version,
        "email_version": email_version,
        "has_phone": body.phone is not None,
        "has_email": body.email is not None,
        "whatsapp_available": bool(payload["whatsapp_available"]),
        "preferred_channel": body.preferred_channel,
        "assisted_pending": bool(assisted_pending),
        "revalidation_required": False,
    }


def _decrypted_view(row: sqlite3.Row, payload: dict[str, object], language: str) -> Row:
    phone = payload.get("phone")
    email = payload.get("email")
    return {
        "exists": True,
        "profile_ref": str(row["profile_ref"]),
        "version": int(row["version"]),
        "language": language,
        "greeting_name": payload.get("greeting_name"),
        "given_name": payload.get("given_name"),
        "family_name": payload.get("family_name"),
        "phone": phone,
        "phone_local": format_phone_local(phone) if isinstance(phone, str) else None,
        "phone_version": int(row["phone_version"]),
        "whatsapp_available": bool(row["whatsapp_available"]),
        "email": email,
        "email_version": int(row["email_version"]),
        "timezone": payload.get("timezone"),
        "preferred_channel": row["preferred_channel"],
        "revalidation_required": bool(row["revalidation_required"]),
        "assisted_pending": bool(row["assisted_pending"]),
        "updated_ts": int(row["updated_ts"]),
    }


def _masked_summary(
    row: sqlite3.Row, payload: dict[str, object], language: str, active: bool
) -> Row:
    phone = payload.get("phone")
    email = payload.get("email")
    return {
        "exists": True,
        "profile_ref": str(row["profile_ref"]),
        "version": int(row["version"]),
        "active": active,
        "language": language,
        "greeting_name": payload.get("greeting_name"),
        "given_name": payload.get("given_name"),
        "family_name": payload.get("family_name"),
        "has_phone": bool(row["has_phone"]),
        "phone_masked": mask_phone(phone) if isinstance(phone, str) else None,
        "phone_version": int(row["phone_version"]),
        "whatsapp_available": bool(row["whatsapp_available"]),
        "has_email": bool(row["has_email"]),
        "email_masked": mask_email(email) if isinstance(email, str) else None,
        "email_version": int(row["email_version"]),
        "timezone": payload.get("timezone"),
        "preferred_channel": row["preferred_channel"],
        "revalidation_required": bool(row["revalidation_required"]),
        "assisted_pending": bool(row["assisted_pending"]),
        "updated_ts": int(row["updated_ts"]),
    }


def _authorize_owner(
    service: Service,
    store: Store,
    session: Session,
    *,
    branch_id: str,
    customer_id: str,
) -> tuple[Row, sqlite3.Row, bool]:
    if not service.settings.customers or not service.settings.private_profiles:
        raise Refusal(403, "forbidden")
    actor = service.actor(store, session, write=True)
    if actor["role"] != "owner":
        raise Refusal(403, "forbidden")
    org = str(actor["organization_id"])
    branch = branch_id
    if actor["branch_id"] not in (None, branch):
        raise Refusal(403, "forbidden")
    if not store.find("branches", org, branch):
        raise Refusal(404, "not_found")
    customer = store.conn.execute(
        f"""SELECT id, name, language, active,
                   EXISTS(SELECT 1 FROM portal_request WHERE customer_id=customer.id) AS pending_close
            FROM customer
            WHERE {_SCOPE} AND id=?""",
        (org, branch, customer_id),
    ).fetchone()
    if not customer:
        raise Refusal(404, "not_found")
    frozen = bool(
        store.conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone()
    )
    return actor, customer, frozen


def execute_staff(
    service: Service,
    session: Session,
    body: StaffRead | StaffWrite,
    key: str | None = None,
) -> Row:
    """Execute one owner-authorized private profile read or audited write."""
    unlinked_photo: str | None = None
    with service.store(write=True) as store:
        actor, customer, frozen = _authorize_owner(
            service,
            store,
            session,
            branch_id=body.branch_id,
            customer_id=body.customer_id,
        )
        org = str(actor["organization_id"])
        branch = body.branch_id
        customer_id = body.customer_id
        conn = store.conn
        active = bool(customer["active"]) and not bool(customer["pending_close"])

        if isinstance(body, StaffSummary):
            photo_meta = private_photo.photo_summary(conn, org, branch, customer_id)
            row = _profile_row(conn, org, branch, customer_id)
            if row is None:
                contact_meta = contact_preferences.contact_summary(
                    conn,
                    service.settings,
                    org,
                    branch,
                    customer_id,
                    profile_row=None,
                    payload=None,
                    customer_active=active,
                    org_frozen=frozen,
                )
                _log_event(
                    conn,
                    org,
                    branch,
                    customer_id,
                    None,
                    now(),
                    actor_kind="owner",
                    actor_id=str(actor["id"]),
                    action="read",
                    purpose=body.purpose,
                )
                store.audit(actor, "private_profile.read", branch, branch)
                return {
                    "exists": False,
                    "profile_ref": None,
                    "version": 0,
                    "active": active,
                    "language": str(customer["language"]),
                    "greeting_name": None,
                    "given_name": None,
                    "family_name": None,
                    "has_phone": False,
                    "phone_masked": None,
                    "phone_version": 0,
                    "whatsapp_available": False,
                    "has_email": False,
                    "email_masked": None,
                    "email_version": 0,
                    "timezone": None,
                    "preferred_channel": None,
                    "revalidation_required": False,
                    "assisted_pending": False,
                    "updated_ts": None,
                    **photo_meta,
                    "contact": contact_meta,
                }
            payload = _decrypt_row(service.settings, row)
            contact_meta = contact_preferences.contact_summary(
                conn,
                service.settings,
                org,
                branch,
                customer_id,
                profile_row=row,
                payload=payload,
                customer_active=active,
                org_frozen=frozen,
            )
            ref = str(row["profile_ref"])
            _log_event(
                conn,
                org,
                branch,
                customer_id,
                ref,
                now(),
                actor_kind="owner",
                actor_id=str(actor["id"]),
                action="read",
                purpose=body.purpose,
            )
            store.audit(actor, "private_profile.read", ref, branch)
            return {
                **_masked_summary(row, payload, str(customer["language"]), active),
                **photo_meta,
                "contact": contact_meta,
            }

        if isinstance(body, StaffReveal):
            if frozen:
                raise Refusal(409, "frozen")
            if not active:
                raise Refusal(409, "conflict")
            row = _profile_row(conn, org, branch, customer_id)
            if row is None:
                raise Refusal(404, "not_found")
            if row["revalidation_required"]:
                raise Refusal(409, "revalidation_required")
            payload = _decrypt_row(service.settings, row)
            ref = str(row["profile_ref"])
            revealed: Row = {
                "profile_ref": ref,
                "version": int(row["version"]),
            }
            if "phone" in body.fields:
                phone = payload.get("phone")
                revealed["phone"] = phone
                revealed["phone_local"] = (
                    format_phone_local(phone) if isinstance(phone, str) else None
                )
                revealed["phone_version"] = int(row["phone_version"])
            if "email" in body.fields:
                revealed["email"] = payload.get("email")
                revealed["email_version"] = int(row["email_version"])
            _log_event(
                conn,
                org,
                branch,
                customer_id,
                ref,
                now(),
                actor_kind="owner",
                actor_id=str(actor["id"]),
                action="reveal_contact",
                purpose=body.purpose,
                fields_mask=list(body.fields),
            )
            store.audit(actor, "private_profile.reveal", ref, branch)
            return revealed

        if isinstance(body, StaffHistory):
            row = _profile_row(conn, org, branch, customer_id)
            ref = str(row["profile_ref"]) if row else branch
            store.audit(actor, "private_profile.history", ref, branch)
            return _events_page(
                conn,
                org,
                branch,
                customer_id,
                before=body.before,
                include_actor_id=True,
            )

        if isinstance(body, StaffPhotoHistory):
            photo_id = private_photo.lookup_photo_id(conn, org, branch, customer_id)
            store.audit(actor, "private_photo.history", photo_id or branch, branch)
            return private_photo.photo_events_page(
                conn,
                org,
                branch,
                customer_id,
                before=body.before,
                include_actor_id=True,
            )

        if isinstance(body, StaffContactHistory):
            row = _profile_row(conn, org, branch, customer_id)
            ref = str(row["profile_ref"]) if row else branch
            store.audit(actor, "private_contact.history", ref, branch)
            return contact_preferences.contact_events_page(
                conn,
                org,
                branch,
                customer_id,
                before=body.before,
                include_actor_id=True,
            )

        if isinstance(body, StaffExport):
            row = _profile_row(conn, org, branch, customer_id)
            profile_data: Row | None = None
            export_ref: str | None = None
            export_payload: dict[str, object] | None = None
            if row is not None:
                export_payload = _decrypt_row(service.settings, row)
                export_ref = str(row["profile_ref"])
                profile_data = _decrypted_view(
                    row, export_payload, str(customer["language"])
                )
            contact_meta = contact_preferences.contact_summary(
                conn,
                service.settings,
                org,
                branch,
                customer_id,
                profile_row=row,
                payload=export_payload,
                customer_active=active,
                org_frozen=frozen,
            )
            contact_history = contact_preferences.contact_events_page(
                conn, org, branch, customer_id, include_actor_id=False
            )
            _log_event(
                conn,
                org,
                branch,
                customer_id,
                export_ref,
                now(),
                actor_kind="owner",
                actor_id=str(actor["id"]),
                action="export",
                purpose=body.purpose,
            )
            store.audit(actor, "private_profile.export", export_ref or branch, branch)
            return {
                "customer": {
                    "name": str(customer["name"]),
                    "language": str(customer["language"]),
                    "active": active,
                },
                "private_profile": profile_data,
                "private_photo": private_photo.photo_summary(
                    conn, org, branch, customer_id
                ),
                "private_events": _events_page(
                    conn, org, branch, customer_id, include_actor_id=False
                )["items"],
                "private_photo_events": private_photo.photo_events_page(
                    conn, org, branch, customer_id, include_actor_id=False
                )["items"],
                "contact_verification": contact_meta["verification"],
                "contact_consents": contact_meta["consents"],
                "contact_suppressions": contact_meta["suppressions"],
                "contact_consent_events": contact_history["consent_events"],
                "contact_events": contact_history["contact_events"],
                "awards": customer_awards(conn, org, branch, customer_id),
                "push_subscriptions": (
                    push_subscriptions.push_subscriptions_summary_for_export(
                        conn, org, branch, customer_id
                    )
                ),
                "reward_notices": reward_notice_ops.customer_notices_for_export(
                    conn, org, branch, customer_id
                ),
            }

        # All mutating commands require an Idempotency-Key.
        if not key:
            raise Refusal(422, "invalid_input")
        fingerprint = service.customer_fingerprint(body)
        previous = store.previous(actor, key)
        if previous:
            if previous["fingerprint"] != fingerprint:
                raise Refusal(409, "conflict")
            return dict(json.loads(previous["result"]))

        if isinstance(body, StaffAssistedUpsert):
            if frozen:
                raise Refusal(409, "frozen")
            if not active:
                raise Refusal(409, "conflict")
            result = _upsert(
                conn,
                service.settings,
                org,
                branch,
                customer_id,
                body,
                expected_version=body.version,
                actor_kind="owner",
                actor_id=str(actor["id"]),
                purpose="customer_request",
                evidence_ref=body.request_evidence,
            )
            audit_action = "private_profile.assisted_upsert"
            audit_target = str(result["profile_ref"])
        elif isinstance(body, StaffLogCopy):
            if frozen:
                raise Refusal(409, "frozen")
            if not active:
                raise Refusal(409, "conflict")
            row = _profile_row(conn, org, branch, customer_id)
            if row is None:
                raise Refusal(404, "not_found")
            if row["revalidation_required"]:
                raise Refusal(409, "revalidation_required")
            ref = str(row["profile_ref"])
            _log_event(
                conn,
                org,
                branch,
                customer_id,
                ref,
                now(),
                actor_kind="owner",
                actor_id=str(actor["id"]),
                action="copy_contact",
                purpose=body.purpose,
                fields_mask=[body.field],
            )
            result = {"profile_ref": ref, "logged": True}
            audit_action = "private_profile.copy"
            audit_target = ref
        elif isinstance(body, StaffClear):
            row = _profile_row(conn, org, branch, customer_id)
            if row is None:
                raise Refusal(404, "not_found")
            if int(row["version"]) != body.version:
                raise Refusal(409, "stale_version")
            ref = str(row["profile_ref"])
            conn.execute(
                f"DELETE FROM customer_private_profile WHERE {_SCOPE} AND customer_id=?",
                (org, branch, customer_id),
            )
            _log_event(
                conn,
                org,
                branch,
                customer_id,
                ref,
                now(),
                actor_kind="owner",
                actor_id=str(actor["id"]),
                action="clear",
                purpose=body.purpose,
            )
            unlinked_photo = private_photo.purge_on_clear(
                conn,
                org,
                branch,
                customer_id,
                actor_kind="owner",
                actor_id=str(actor["id"]),
                purpose=body.purpose,
            )
            contact_preferences.purge_on_clear(
                conn,
                org,
                branch,
                customer_id,
                actor_kind="owner",
                actor_id=str(actor["id"]),
            )
            result = {"profile_ref": ref, "cleared": True}
            audit_action = "private_profile.clear"
            audit_target = ref
        elif isinstance(body, StaffPhotoDelete):
            result, unlinked_photo = private_photo.delete_staff_in_tx(
                conn, org, branch, customer_id, str(actor["id"]), body
            )
            audit_action = "private_photo.delete"
            audit_target = str(result["photo_id"])
        elif isinstance(body, StaffPhotoRevalidate):
            if frozen:
                raise Refusal(409, "frozen")
            if not active:
                raise Refusal(409, "conflict")
            result = private_photo.revalidate_staff_in_tx(
                conn, org, branch, customer_id, str(actor["id"]), body
            )
            audit_action = "private_photo.revalidate"
            audit_target = str(result["photo_id"])
        elif isinstance(body, StaffContactRecordOptOut):
            row = _profile_row(conn, org, branch, customer_id)
            result = contact_preferences.record_opt_out_staff_in_tx(
                conn,
                service.settings,
                org,
                branch,
                customer_id,
                str(actor["id"]),
                body,
            )
            audit_action = "private_contact.record_opt_out"
            audit_target = str(row["profile_ref"]) if row else branch
        elif isinstance(body, StaffContactRecordProviderSuppression):
            result = contact_preferences.record_provider_suppression_staff_in_tx(
                conn,
                service.settings,
                org,
                branch,
                customer_id,
                str(actor["id"]),
                body,
            )
            audit_action = "private_contact.provider_suppression"
            audit_target = str(result["suppression_id"])
        else:
            # StaffRevalidate
            if frozen:
                raise Refusal(409, "frozen")
            if not active:
                raise Refusal(409, "conflict")
            row = _profile_row(conn, org, branch, customer_id)
            if row is None:
                raise Refusal(404, "not_found")
            if int(row["version"]) != body.version:
                raise Refusal(409, "stale_version")
            if not row["revalidation_required"]:
                raise Refusal(409, "conflict")
            ref = str(row["profile_ref"])
            next_version = body.version + 1
            ts = now()
            conn.execute(
                f"""UPDATE customer_private_profile
                    SET revalidation_required=0, version=?, updated_ts=?, updated_by=?
                    WHERE {_SCOPE} AND customer_id=? AND version=?""",
                (
                    next_version,
                    ts,
                    str(actor["id"]),
                    org,
                    branch,
                    customer_id,
                    body.version,
                ),
            )
            _log_event(
                conn,
                org,
                branch,
                customer_id,
                ref,
                ts,
                actor_kind="owner",
                actor_id=str(actor["id"]),
                action="revalidate",
                purpose="recovery",
                evidence_ref=body.request_evidence,
            )
            result = {
                "profile_ref": ref,
                "version": next_version,
                "revalidation_required": False,
            }
            audit_action = "private_profile.revalidate"
            audit_target = ref

        # Remember only sanitized non-PII metadata in idempotency receipts.
        store.remember(actor, key, fingerprint, json.dumps(result))
        store.audit(actor, audit_action, audit_target, branch)

    if unlinked_photo:
        unlink_encrypted_blob(service.settings.private_photos_dir, unlinked_photo)
    return result


def execute_portal(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    body: PortalPrivateCommand,
    *,
    frozen: bool,
    unlink_photos: list[str] | None = None,
) -> Row:
    """Execute one self-service private profile command for the authenticated titular."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    customer = conn.execute(
        f"SELECT name, language, visits, version, count, last FROM customer WHERE {_SCOPE} AND id=?",
        (org, branch, customer_id),
    ).fetchone()
    if not customer:
        raise Refusal(404, "not_found")

    if isinstance(body, PortalPrivateExport):
        row = _profile_row(conn, org, branch, customer_id)
        profile_data: Row | None = None
        ref: str | None = None
        export_payload: dict[str, object] | None = None
        if row is not None:
            export_payload = _decrypt_row(settings, row)
            ref = str(row["profile_ref"])
            profile_data = _decrypted_view(
                row, export_payload, str(customer["language"])
            )
        contact_meta = contact_preferences.contact_summary(
            conn,
            settings,
            org,
            branch,
            customer_id,
            profile_row=row,
            payload=export_payload,
            customer_active=True,
            org_frozen=frozen,
        )
        contact_history = contact_preferences.contact_events_page(
            conn, org, branch, customer_id, include_actor_id=False
        )
        _log_event(
            conn,
            org,
            branch,
            customer_id,
            ref,
            now(),
            actor_kind="titular",
            actor_id=None,
            action="export",
            purpose="rights_export",
        )
        return {
            "customer": {
                "name": str(customer["name"]),
                "language": str(customer["language"]),
                "visits": bool(customer["visits"]),
                "version": int(customer["version"]),
                "count": int(customer["count"]),
                "last": customer["last"],
            },
            "private_profile": profile_data,
            "private_photo": private_photo.photo_summary(
                conn, org, branch, customer_id
            ),
            "private_events": _events_page(
                conn, org, branch, customer_id, include_actor_id=False
            )["items"],
            "private_photo_events": private_photo.photo_events_page(
                conn, org, branch, customer_id, include_actor_id=False
            )["items"],
            "contact_verification": contact_meta["verification"],
            "contact_consents": contact_meta["consents"],
            "contact_suppressions": contact_meta["suppressions"],
            "contact_consent_events": contact_history["consent_events"],
            "contact_events": contact_history["contact_events"],
            "awards": customer_awards(conn, org, branch, customer_id),
            "push_subscriptions": (
                push_subscriptions.push_subscriptions_summary_for_export(
                    conn, org, branch, customer_id
                )
            ),
            "reward_notices": reward_notice_ops.customer_notices_for_export(
                conn, org, branch, customer_id
            ),
        }

    if isinstance(body, PortalPrivateClear):
        row = _profile_row(conn, org, branch, customer_id)
        if row is None:
            raise Refusal(404, "not_found")
        if int(row["version"]) != body.version:
            raise Refusal(409, "stale_version")
        ref = str(row["profile_ref"])
        conn.execute(
            f"DELETE FROM customer_private_profile WHERE {_SCOPE} AND customer_id=?",
            (org, branch, customer_id),
        )
        _log_event(
            conn,
            org,
            branch,
            customer_id,
            ref,
            now(),
            actor_kind="titular",
            actor_id=None,
            action="clear",
            purpose="self_service",
        )
        purged_photo = private_photo.purge_on_clear(
            conn,
            org,
            branch,
            customer_id,
            actor_kind="titular",
            actor_id=None,
            purpose="self_service",
        )
        contact_preferences.purge_on_clear(
            conn,
            org,
            branch,
            customer_id,
            actor_kind="titular",
            actor_id=None,
        )
        if purged_photo and unlink_photos is not None:
            unlink_photos.append(purged_photo)
        return {"cleared": True}

    if frozen:
        raise Refusal(503, "unavailable")

    if isinstance(body, PortalPrivateView):
        photo_meta = private_photo.photo_summary(conn, org, branch, customer_id)
        row = _profile_row(conn, org, branch, customer_id)
        if row is None:
            contact_meta = contact_preferences.contact_summary(
                conn,
                settings,
                org,
                branch,
                customer_id,
                profile_row=None,
                payload=None,
                customer_active=True,
                org_frozen=frozen,
                include_pending_challenge=True,
            )
            return {
                "exists": False,
                "profile_ref": None,
                "version": 0,
                "language": str(customer["language"]),
                "greeting_name": None,
                "given_name": None,
                "family_name": None,
                "phone": None,
                "phone_local": None,
                "phone_version": 0,
                "whatsapp_available": False,
                "email": None,
                "email_version": 0,
                "timezone": None,
                "preferred_channel": None,
                "revalidation_required": False,
                "assisted_pending": False,
                "updated_ts": None,
                **photo_meta,
                "contact": contact_meta,
            }
        payload = _decrypt_row(settings, row)
        contact_meta = contact_preferences.contact_summary(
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
        return {
            **_decrypted_view(row, payload, str(customer["language"])),
            **photo_meta,
            "contact": contact_meta,
        }

    if isinstance(body, PortalPrivateConfirm):
        row = _profile_row(conn, org, branch, customer_id)
        if row is None:
            raise Refusal(404, "not_found")
        if int(row["version"]) != body.version:
            raise Refusal(409, "stale_version")
        next_version = body.version + 1
        ts = now()
        conn.execute(
            f"""UPDATE customer_private_profile
                SET assisted_pending=0, revalidation_required=0, version=?, updated_ts=?, updated_by=NULL
                WHERE {_SCOPE} AND customer_id=? AND version=?""",
            (next_version, ts, org, branch, customer_id, body.version),
        )
        _log_event(
            conn,
            org,
            branch,
            customer_id,
            str(row["profile_ref"]),
            ts,
            actor_kind="titular",
            actor_id=None,
            action="revalidate",
            purpose="self_service",
        )
        return {
            "version": next_version,
            "assisted_pending": False,
            "revalidation_required": False,
        }

    # PortalPrivateUpdate
    return _upsert(
        conn,
        settings,
        org,
        branch,
        customer_id,
        body,
        expected_version=body.version,
        actor_kind="titular",
        actor_id=None,
        purpose="self_service",
    )
