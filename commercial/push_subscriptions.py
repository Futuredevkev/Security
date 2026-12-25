"""Encrypted Web Push device subscriptions, shared-device revocation, and eligibility.

Kept free of imports from contact_preferences, private_profile, portal_service,
and reward_notices so the commercial module dependency graph stays acyclic.
"""

from __future__ import annotations

import ipaddress
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Sequence
from typing import Literal
from urllib.parse import urlparse

from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import Field, ValidationError, field_validator

from . import reward_notice_ops
from .models import (
    Identifier,
    Input,
    Password,
    PushCredentials,
    PushSettings,
    Settings,
    decode_base64url,
    encode_base64url,
)
from .private_crypto import (
    PURPOSE_PROFILE,
    PURPOSE_PUSH,
    CipherEnvelope,
    DecryptionError,
    KeyUnavailableError,
    PrivateCipher,
    push_endpoint_mac_input,
    resolve_cipher,
)
from .service import Refusal
from .store import Row

MAX_PUSH_SUBSCRIPTIONS_PER_CUSTOMER = 5
MAX_ENDPOINT_LENGTH = 2048
MAX_CREDENTIALS_BYTES = 8192

_SCOPE = "organization_id=? AND branch_id=?"
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_PRIVATE_TLDS = (".local", ".internal", ".lan", ".home", ".arpa")

PushRevokeReason = Literal[
    "user_unlinked",
    "logout",
    "session_rotated",
    "shared_device_reassigned",
    "endpoint_expired",
    "opt_out",
    "profile_cleared",
    "closure",
    "recovery",
    "account_recovery",
]
PushEventAction = Literal[
    "subscribed",
    "relinked",
    "unlinked",
    "revoked_logout",
    "revoked_shared_device",
    "revoked_session",
    "expired_provider",
    "revoked_opt_out",
    "purge_clear",
    "purge_close",
    "restore_revoked",
    "key_rotate",
]


def now() -> int:
    """Return current Unix timestamp in seconds."""
    return int(time.time())


def is_loopback_host(host: str) -> bool:
    """Return True if host refers to loopback (localhost, 127.0.0.0/8, ::1)."""
    normalized = host.rstrip(".").lower()
    if normalized in {"localhost", "ip6-localhost", "ip6-loopback"}:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def validate_push_endpoint(endpoint: str, *, push_settings: PushSettings | None) -> str:
    """Validate a browser PushSubscription endpoint against SSRF and allowlist rules."""
    cleaned = endpoint.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_ENDPOINT_LENGTH
        or not cleaned.isascii()
        or _CONTROL_CHAR_RE.search(cleaned)
        or any(ch.isspace() for ch in cleaned)
    ):
        raise ValueError("Invalid push endpoint URL")
    parsed = urlparse(cleaned)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or not parsed.path
        or parsed.path == "/"
    ):
        raise ValueError("Push endpoint must be an HTTPS URL with a subscription path")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid port in push endpoint") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Invalid port in push endpoint")

    host = parsed.hostname.rstrip(".").lower()
    if is_loopback_host(host):
        if push_settings is None or push_settings.maturity != "locally_tested":
            raise ValueError(
                "Loopback push endpoints are only permitted in locally_tested mode"
            )
        return cleaned

    if port is not None and port != 443:
        raise ValueError("External push endpoints must use port 443")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("Raw IP push endpoints are not permitted")
    if "." not in host or host.endswith(_PRIVATE_TLDS):
        raise ValueError("Private or single-label push endpoints are not permitted")
    if push_settings is not None:
        allowed = push_settings.allowed_endpoint_hosts
        if not any(host == suffix or host.endswith("." + suffix) for suffix in allowed):
            raise ValueError("Push endpoint host is not in allowed_endpoint_hosts")
    return cleaned


def validate_p256dh_key(raw: str) -> str:
    """Validate and canonicalize a 65-byte uncompressed P-256 subscriber public key."""
    decoded = decode_base64url(raw.strip(), max_len=128)
    if len(decoded) != 65 or decoded[0] != 0x04:
        raise ValueError("p256dh must be a 65-byte uncompressed P-256 public key")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decoded)
    except ValueError as exc:
        raise ValueError("Invalid P-256 subscriber public key") from exc
    return encode_base64url(decoded)


def validate_auth_secret(raw: str) -> str:
    """Validate and canonicalize a 16-byte Web Push authentication secret."""
    decoded = decode_base64url(raw.strip(), max_len=64)
    if len(decoded) != 16:
        raise ValueError("Push auth secret must be exactly 16 bytes")
    return encode_base64url(decoded)


def read_vapid_public_key(settings: Settings) -> tuple[bool, str | None]:
    """Read only the public VAPID key from the external file without exposing private key."""
    push_cfg = settings.push
    if push_cfg is None or not push_cfg.enabled:
        return False, None
    try:
        raw = push_cfg.credentials_file.read_bytes()
    except OSError:
        return False, None
    if not raw or len(raw) > MAX_CREDENTIALS_BYTES:
        return False, None
    try:
        creds = PushCredentials.model_validate_json(raw)
    except ValidationError:
        return False, None
    return True, creds.public_key


def _sanitize_device_label(raw: str | None) -> str:
    cleaned = " ".join((raw or "").split()).strip()
    if not cleaned:
        return "Browser device"
    if _CONTROL_CHAR_RE.search(cleaned):
        raise ValueError("Invalid device label")
    return cleaned[:64]


# ---------------------------------------------------------------------------
# Portal Pydantic commands
# ---------------------------------------------------------------------------


class PortalPushConfig(Input):
    """Read VAPID public key availability and the signed-in titular's linked devices."""

    action: Literal["push_config"]


class PortalPushSubscribe(Input):
    """Bind one compatible browser PushSubscription to the authenticated titular."""

    action: Literal["push_subscribe"]
    password: Password
    endpoint: str = Field(min_length=12, max_length=MAX_ENDPOINT_LENGTH)
    p256dh: str = Field(min_length=80, max_length=128)
    auth: str = Field(min_length=20, max_length=64)
    device_label: str | None = Field(default=None, max_length=64)

    @field_validator("p256dh")
    @classmethod
    def check_p256dh(cls, value: str) -> str:
        """Validate uncompressed P-256 curve point."""
        return validate_p256dh_key(value)

    @field_validator("auth")
    @classmethod
    def check_auth(cls, value: str) -> str:
        """Validate 16-byte Web Push auth secret."""
        return validate_auth_secret(value)

    @field_validator("device_label")
    @classmethod
    def check_label(cls, value: str | None) -> str | None:
        """Reject control characters in device label."""
        if value is not None and _CONTROL_CHAR_RE.search(value):
            raise ValueError("Invalid device label")
        return value


class PortalPushUnsubscribe(Input):
    """Revoke one linked device or all linked push devices for the current titular."""

    action: Literal["push_unsubscribe"]
    subscription_id: Identifier | None = None
    all_devices: bool = False
    confirmed: Literal[True]

    @field_validator("all_devices")
    @classmethod
    def check_target(cls, value: bool) -> bool:
        """Validation completed in model context."""
        return value


class PortalPushSyncDevice(Input):
    """Verify whether the current browser endpoint belongs to the signed-in titular."""

    action: Literal["push_sync_device"]
    endpoint: str = Field(min_length=12, max_length=MAX_ENDPOINT_LENGTH)


PortalPushCommand = (
    PortalPushConfig
    | PortalPushSubscribe
    | PortalPushUnsubscribe
    | PortalPushSyncDevice
)


# ---------------------------------------------------------------------------
# Audit & lifecycle SQL helpers
# ---------------------------------------------------------------------------


def _log_push_event(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    subscription_id: str,
    ts: int,
    *,
    action: PushEventAction,
    actor_kind: Literal["titular", "owner", "staff", "provider", "system"],
    actor_id: str | None = None,
    reason: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO customer_push_event (
               organization_id, branch_id, customer_id, subscription_id, ts,
               action, actor_kind, actor_id, reason
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            org,
            branch,
            customer_id,
            subscription_id,
            ts,
            action,
            actor_kind,
            actor_id,
            reason,
        ),
    )


def _active_count(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> int:
    row = conn.execute(
        f"""SELECT count(*) FROM customer_push_subscription
            WHERE {_SCOPE} AND customer_id=? AND state='active' AND revalidation_required=0""",
        (org, branch, customer_id),
    ).fetchone()
    return int(row[0]) if row is not None else 0


def _lookup_active_by_endpoint(
    conn: sqlite3.Connection,
    cipher: PrivateCipher,
    org: str,
    endpoint: str,
) -> list[sqlite3.Row]:
    mac_data = push_endpoint_mac_input(org, endpoint)
    digests = [
        cipher.mac_hex(mac_data, purpose=PURPOSE_PUSH, key_id=kid)[1]
        for kid in cipher.key_ids()
    ]
    if not digests:
        return []
    marks = ",".join("?" for _ in digests)
    return list(
        conn.execute(
            f"""SELECT id, organization_id, branch_id, customer_id, session_hash,
                       device_label, key_id
                FROM customer_push_subscription
                WHERE organization_id=? AND state='active' AND endpoint_hmac IN ({marks})""",
            (org, *digests),
        ).fetchall()
    )


def _revoke_shared_device_rows(
    conn: sqlite3.Connection,
    rows: list[sqlite3.Row],
    *,
    current_org: str,
    current_branch: str,
    current_customer: str,
    ts: int,
) -> int:
    revoked_other = 0
    touched_customers: set[tuple[str, str]] = set()
    for row in rows:
        row_branch = str(row["branch_id"])
        row_customer = str(row["customer_id"])
        if row_branch == current_branch and row_customer == current_customer:
            continue
        sub_id = str(row["id"])
        cur = conn.execute(
            """UPDATE customer_push_subscription
               SET state='revoked', revoked_ts=?, revoked_reason='shared_device_reassigned',
                   updated_ts=?
               WHERE id=? AND state='active'""",
            (ts, ts, sub_id),
        )
        if cur.rowcount > 0:
            revoked_other += 1
            touched_customers.add((row_branch, row_customer))
            _log_push_event(
                conn,
                current_org,
                row_branch,
                row_customer,
                sub_id,
                ts,
                action="revoked_shared_device",
                actor_kind="system",
                reason="shared_device_reassigned",
            )
    for row_branch, row_customer in touched_customers:
        if _active_count(conn, current_org, row_branch, row_customer) == 0:
            reward_notice_ops.cancel_for_customer_in_tx(
                conn,
                current_org,
                row_branch,
                row_customer,
                channels=("push",),
                reason="shared_device_reassigned",
                actor_kind="system",
                actor_id=None,
                ts=ts,
            )
    return revoked_other


def _list_active_summaries(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    session_hash: str | None = None,
) -> list[Row]:
    rows = conn.execute(
        f"""SELECT id, device_label, session_hash, created_ts, updated_ts, last_used_ts
            FROM customer_push_subscription
            WHERE {_SCOPE} AND customer_id=? AND state='active' AND revalidation_required=0
            ORDER BY updated_ts DESC""",
        (org, branch, customer_id),
    ).fetchall()
    items: list[Row] = []
    for row in rows:
        item: Row = {
            "id": str(row["id"]),
            "device_label": str(row["device_label"]),
            "created_ts": int(row["created_ts"]),
            "updated_ts": int(row["updated_ts"]),
            "last_used_ts": (
                int(row["last_used_ts"]) if row["last_used_ts"] is not None else None
            ),
        }
        if session_hash is not None:
            item["current_session"] = bool(
                session_hash and str(row["session_hash"]) == session_hash
            )
        items.append(item)
    return items


def push_config_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    session_hash: str,
    *,
    frozen: bool,
) -> Row:
    """Return VAPID public key availability and sanitized linked device summaries."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    if frozen:
        raise Refusal(503, "unavailable")
    configured, pub_key = read_vapid_public_key(settings)
    push_cfg = settings.push
    subs = _list_active_summaries(
        conn, org, branch, customer_id, session_hash=session_hash
    )
    return {
        "enabled": bool(push_cfg is not None and push_cfg.enabled),
        "configured": configured,
        "maturity": push_cfg.maturity if push_cfg is not None else "implemented",
        "vapid_public_key": pub_key if configured else None,
        "max_devices": MAX_PUSH_SUBSCRIPTIONS_PER_CUSTOMER,
        "subscriptions": subs,
    }


def subscribe_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    session_hash: str,
    body: PortalPushSubscribe,
    *,
    frozen: bool,
) -> Row:
    """Encrypt and bind a browser PushSubscription to the current titular and session."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    if frozen:
        raise Refusal(503, "unavailable")
    push_cfg = settings.push
    if push_cfg is None or not push_cfg.enabled:
        raise Refusal(403, "push_disabled")
    configured, _ = read_vapid_public_key(settings)
    if not configured:
        raise Refusal(503, "push_unconfigured")
    try:
        endpoint = validate_push_endpoint(body.endpoint, push_settings=push_cfg)
        device_label = _sanitize_device_label(body.device_label)
    except ValueError:
        raise Refusal(422, "invalid_input") from None
    try:
        cipher = resolve_cipher(settings)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None

    stamp = now()
    matching = _lookup_active_by_endpoint(conn, cipher, org, endpoint)
    _revoke_shared_device_rows(
        conn,
        matching,
        current_org=org,
        current_branch=branch,
        current_customer=customer_id,
        ts=stamp,
    )

    own_existing = next(
        (
            r
            for r in matching
            if str(r["branch_id"]) == branch and str(r["customer_id"]) == customer_id
        ),
        None,
    )
    mac_data = push_endpoint_mac_input(org, endpoint)
    key_id, endpoint_hmac = cipher.mac_hex(mac_data, purpose=PURPOSE_PUSH)
    payload: dict[str, object] = {
        "endpoint": endpoint,
        "p256dh": body.p256dh,
        "auth": body.auth,
    }

    if own_existing is not None:
        sub_id = str(own_existing["id"])
        envelope = cipher.encrypt_json(
            payload,
            org_id=org,
            branch_id=branch,
            customer_id=customer_id,
            record_type=f"push:{sub_id}",
            purpose=PURPOSE_PUSH,
            key_id=key_id,
        )
        conn.execute(
            """UPDATE customer_push_subscription
               SET session_hash=?, enc_version=?, key_id=?, endpoint_hmac=?,
                   nonce=?, ciphertext=?, device_label=?, revalidation_required=0,
                   updated_ts=?
               WHERE id=? AND state='active'""",
            (
                session_hash,
                envelope.enc_version,
                envelope.key_id,
                endpoint_hmac,
                envelope.nonce,
                envelope.ciphertext,
                device_label,
                stamp,
                sub_id,
            ),
        )
        _log_push_event(
            conn,
            org,
            branch,
            customer_id,
            sub_id,
            stamp,
            action="relinked",
            actor_kind="titular",
            reason="self_service",
        )
        relinked = True
    else:
        if (
            _active_count(conn, org, branch, customer_id)
            >= MAX_PUSH_SUBSCRIPTIONS_PER_CUSTOMER
        ):
            raise Refusal(409, "push_device_limit")
        sub_id = secrets.token_hex(16)
        envelope = cipher.encrypt_json(
            payload,
            org_id=org,
            branch_id=branch,
            customer_id=customer_id,
            record_type=f"push:{sub_id}",
            purpose=PURPOSE_PUSH,
            key_id=key_id,
        )
        conn.execute(
            """INSERT INTO customer_push_subscription (
                   id, organization_id, branch_id, customer_id, session_hash,
                   enc_version, key_id, endpoint_hmac, nonce, ciphertext,
                   device_label, state, revalidation_required,
                   created_ts, updated_ts, last_used_ts, revoked_ts, revoked_reason
               ) VALUES (
                   ?, ?, ?, ?, ?,
                   ?, ?, ?, ?, ?,
                   ?, 'active', 0,
                   ?, ?, NULL, NULL, NULL
               )""",
            (
                sub_id,
                org,
                branch,
                customer_id,
                session_hash,
                envelope.enc_version,
                envelope.key_id,
                endpoint_hmac,
                envelope.nonce,
                envelope.ciphertext,
                device_label,
                stamp,
                stamp,
            ),
        )
        _log_push_event(
            conn,
            org,
            branch,
            customer_id,
            sub_id,
            stamp,
            action="subscribed",
            actor_kind="titular",
            reason="self_service",
        )
        relinked = False

    return {
        "subscription_id": sub_id,
        "device_label": device_label,
        "relinked": relinked,
        "active_count": _active_count(conn, org, branch, customer_id),
    }


def unsubscribe_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    body: PortalPushUnsubscribe,
) -> Row:
    """Revoke one or all linked push devices for the titular (works even if frozen/keyless)."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    if not body.all_devices and body.subscription_id is None:
        raise Refusal(422, "invalid_input")
    stamp = now()
    if body.all_devices:
        rows = conn.execute(
            f"""SELECT id FROM customer_push_subscription
                WHERE {_SCOPE} AND customer_id=? AND state='active'""",
            (org, branch, customer_id),
        ).fetchall()
    else:
        rows = conn.execute(
            f"""SELECT id FROM customer_push_subscription
                WHERE {_SCOPE} AND customer_id=? AND id=? AND state='active'""",
            (org, branch, customer_id, body.subscription_id),
        ).fetchall()
        if not rows:
            raise Refusal(404, "not_found")
    revoked = 0
    for row in rows:
        sub_id = str(row["id"])
        cur = conn.execute(
            """UPDATE customer_push_subscription
               SET state='revoked', revoked_ts=?, revoked_reason='user_unlinked',
                   updated_ts=?
               WHERE id=? AND state='active'""",
            (stamp, stamp, sub_id),
        )
        if cur.rowcount > 0:
            revoked += 1
            _log_push_event(
                conn,
                org,
                branch,
                customer_id,
                sub_id,
                stamp,
                action="unlinked",
                actor_kind="titular",
                reason="user_unlinked",
            )
    remaining = _active_count(conn, org, branch, customer_id)
    if remaining == 0 and revoked > 0:
        reward_notice_ops.cancel_for_customer_in_tx(
            conn,
            org,
            branch,
            customer_id,
            channels=("push",),
            reason="push_unsubscribed",
            actor_kind="titular",
            actor_id=None,
            ts=stamp,
        )
    return {"revoked_count": revoked, "active_count": remaining}


def sync_device_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    session_hash: str,
    body: PortalPushSyncDevice,
) -> Row:
    """Reconcile a browser's existing PushSubscription endpoint on shared devices."""
    if not settings.private_profiles:
        return {"linked": False, "subscription_id": None}
    endpoint = body.endpoint.strip()
    if (
        not endpoint
        or len(endpoint) > MAX_ENDPOINT_LENGTH
        or _CONTROL_CHAR_RE.search(endpoint)
    ):
        raise Refusal(422, "invalid_input")
    try:
        cipher = resolve_cipher(settings)
    except KeyUnavailableError:
        return {"linked": False, "subscription_id": None}

    stamp = now()
    matching = _lookup_active_by_endpoint(conn, cipher, org, endpoint)
    # Never disclose whether another titular previously owned this shared device.
    _revoke_shared_device_rows(
        conn,
        matching,
        current_org=org,
        current_branch=branch,
        current_customer=customer_id,
        ts=stamp,
    )
    own = next(
        (
            r
            for r in matching
            if str(r["branch_id"]) == branch and str(r["customer_id"]) == customer_id
        ),
        None,
    )
    if own is None:
        return {"linked": False, "subscription_id": None}
    sub_id = str(own["id"])
    if str(own["session_hash"]) != session_hash:
        conn.execute(
            """UPDATE customer_push_subscription
               SET session_hash=?, updated_ts=?
               WHERE id=? AND state='active'""",
            (session_hash, stamp, sub_id),
        )
    return {"linked": True, "subscription_id": sub_id}


def revoke_for_session_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    session_hash: str,
    *,
    ts: int | None = None,
) -> int:
    """Revoke active push subscriptions tied to the session being logged out."""
    if not session_hash:
        return 0
    stamp = now() if ts is None else ts
    rows = conn.execute(
        f"""SELECT id FROM customer_push_subscription
            WHERE {_SCOPE} AND customer_id=? AND session_hash=? AND state='active'""",
        (org, branch, customer_id, session_hash),
    ).fetchall()
    revoked = 0
    for row in rows:
        sub_id = str(row["id"])
        cur = conn.execute(
            """UPDATE customer_push_subscription
               SET state='revoked', revoked_ts=?, revoked_reason='logout', updated_ts=?
               WHERE id=? AND state='active'""",
            (stamp, stamp, sub_id),
        )
        if cur.rowcount > 0:
            revoked += 1
            _log_push_event(
                conn,
                org,
                branch,
                customer_id,
                sub_id,
                stamp,
                action="revoked_logout",
                actor_kind="titular",
                reason="logout",
            )
    if revoked > 0 and _active_count(conn, org, branch, customer_id) == 0:
        reward_notice_ops.cancel_for_customer_in_tx(
            conn,
            org,
            branch,
            customer_id,
            channels=("push",),
            reason="logout",
            actor_kind="titular",
            actor_id=None,
            ts=stamp,
        )
    return revoked


def revoke_all_for_customer_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    action: PushEventAction,
    reason: PushRevokeReason,
    actor_kind: Literal["titular", "owner", "staff", "provider", "system"],
    actor_id: str | None = None,
    cancel_dispatches: bool = True,
    ts: int | None = None,
) -> int:
    """Revoke all active push subscriptions for one customer and cancel pending push work."""
    stamp = now() if ts is None else ts
    return reward_notice_ops.revoke_push_subscriptions_in_tx(
        conn,
        org,
        branch,
        customer_id,
        action=action,
        reason=reason,
        actor_kind=actor_kind,
        actor_id=actor_id,
        cancel_dispatches=cancel_dispatches,
        ts=stamp,
    )


def mark_expired_subscriptions_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    subscription_ids: Sequence[str],
    *,
    ts: int | None = None,
) -> int:
    """Mark push subscriptions that returned 404/410 as expired."""
    if not subscription_ids:
        return 0
    stamp = now() if ts is None else ts
    expired = 0
    for sub_id in subscription_ids:
        cur = conn.execute(
            f"""UPDATE customer_push_subscription
                SET state='expired', revoked_ts=?, revoked_reason='endpoint_expired',
                    updated_ts=?
                WHERE {_SCOPE} AND customer_id=? AND id=? AND state='active'""",
            (stamp, stamp, org, branch, customer_id, sub_id),
        )
        if cur.rowcount > 0:
            expired += 1
            _log_push_event(
                conn,
                org,
                branch,
                customer_id,
                sub_id,
                stamp,
                action="expired_provider",
                actor_kind="provider",
                reason="endpoint_expired",
            )
    return expired


def touch_used_subscriptions_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    subscription_ids: Sequence[str],
    *,
    ts: int | None = None,
) -> None:
    """Record last_used_ts for subscriptions accepted by a push service."""
    if not subscription_ids:
        return
    stamp = now() if ts is None else ts
    for sub_id in subscription_ids:
        conn.execute(
            f"""UPDATE customer_push_subscription
                SET last_used_ts=?
                WHERE {_SCOPE} AND customer_id=? AND id=? AND state='active'""",
            (stamp, org, branch, customer_id, sub_id),
        )


def push_readiness_for_customer(
    conn: sqlite3.Connection,
    cipher: PrivateCipher | None,
    org: str,
    branch: str,
    customer_id: str,
) -> tuple[bool, int, bool, bool]:
    """Return (has_active_usable, push_version, revalidation_required, key_unavailable)."""
    rows = conn.execute(
        f"""SELECT rowid, key_id, revalidation_required
            FROM customer_push_subscription
            WHERE {_SCOPE} AND customer_id=? AND state='active'
            ORDER BY rowid DESC""",
        (org, branch, customer_id),
    ).fetchall()
    if not rows:
        return False, 0, False, False
    revalidation_only = all(bool(r["revalidation_required"]) for r in rows)
    if revalidation_only:
        return False, int(rows[0]["rowid"]), True, False
    usable_rows = [r for r in rows if not bool(r["revalidation_required"])]
    push_version = int(usable_rows[0]["rowid"])
    if cipher is None:
        return False, push_version, False, True
    known_keys = set(cipher.key_ids())
    if not any(str(r["key_id"]) in known_keys for r in usable_rows):
        return False, push_version, False, True
    return True, push_version, False, False


def decrypt_active_subscriptions_for_dispatch(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
) -> tuple[str | None, str | None, str | None]:
    """Decrypt active push targets in memory only for an out-of-lock dispatch batch."""
    rows = conn.execute(
        f"""SELECT id, organization_id, branch_id, customer_id,
                   enc_version, key_id, nonce, ciphertext
            FROM customer_push_subscription
            WHERE {_SCOPE} AND customer_id=? AND state='active' AND revalidation_required=0
            ORDER BY updated_ts DESC LIMIT ?""",
        (org, branch, customer_id, MAX_PUSH_SUBSCRIPTIONS_PER_CUSTOMER),
    ).fetchall()
    if not rows:
        return None, None, "push_not_subscribed"
    try:
        cipher = resolve_cipher(settings)
    except KeyUnavailableError:
        return None, None, "encryption_key_unavailable"

    targets: list[dict[str, str]] = []
    for row in rows:
        sub_id = str(row["id"])
        try:
            decoded = cipher.decrypt_json(
                CipherEnvelope(
                    enc_version=int(row["enc_version"]),
                    key_id=str(row["key_id"]),
                    nonce=bytes(row["nonce"]),
                    ciphertext=bytes(row["ciphertext"]),
                ),
                org_id=str(row["organization_id"]),
                branch_id=str(row["branch_id"]),
                customer_id=str(row["customer_id"]),
                record_type=f"push:{sub_id}",
                purpose=PURPOSE_PUSH,
            )
        except KeyUnavailableError:
            return None, None, "encryption_key_unavailable"
        except DecryptionError:
            return None, None, "private_data_corrupt"
        endpoint = decoded.get("endpoint")
        p256dh = decoded.get("p256dh")
        auth = decoded.get("auth")
        if (
            isinstance(endpoint, str)
            and isinstance(p256dh, str)
            and isinstance(auth, str)
        ):
            targets.append(
                {
                    "id": sub_id,
                    "endpoint": endpoint,
                    "p256dh": p256dh,
                    "auth": auth,
                }
            )
    if not targets:
        return None, None, "push_not_subscribed"

    # Optionally read customer timezone if a private profile exists (never mandatory).
    customer_tz: str | None = None
    prof_row = conn.execute(
        f"""SELECT organization_id, branch_id, customer_id,
                   enc_version, key_id, nonce, ciphertext
            FROM customer_private_profile
            WHERE {_SCOPE} AND customer_id=?""",
        (org, branch, customer_id),
    ).fetchone()
    if prof_row is not None:
        try:
            prof_payload = cipher.decrypt_json(
                CipherEnvelope(
                    enc_version=int(prof_row["enc_version"]),
                    key_id=str(prof_row["key_id"]),
                    nonce=bytes(prof_row["nonce"]),
                    ciphertext=bytes(prof_row["ciphertext"]),
                ),
                org_id=str(prof_row["organization_id"]),
                branch_id=str(prof_row["branch_id"]),
                customer_id=str(prof_row["customer_id"]),
                record_type="profile",
                purpose=PURPOSE_PROFILE,
            )
            tz_val = prof_payload.get("timezone")
            if isinstance(tz_val, str) and tz_val:
                customer_tz = tz_val
        except (KeyUnavailableError, DecryptionError):
            customer_tz = None

    return (
        json.dumps(targets, separators=(",", ":"), ensure_ascii=True),
        customer_tz,
        None,
    )


def push_subscriptions_summary_for_export(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> list[Row]:
    """Return sanitized device metadata for rights export (never endpoints or push keys)."""
    rows = conn.execute(
        f"""SELECT id, device_label, state, revalidation_required,
                   created_ts, updated_ts, last_used_ts, revoked_ts, revoked_reason
            FROM customer_push_subscription
            WHERE {_SCOPE} AND customer_id=?
            ORDER BY created_ts DESC LIMIT 50""",
        (org, branch, customer_id),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "device_label": str(row["device_label"]),
            "state": str(row["state"]),
            "revalidation_required": bool(row["revalidation_required"]),
            "created_ts": int(row["created_ts"]),
            "updated_ts": int(row["updated_ts"]),
            "last_used_ts": row["last_used_ts"],
            "revoked_ts": row["revoked_ts"],
            "revoked_reason": row["revoked_reason"],
        }
        for row in rows
    ]
