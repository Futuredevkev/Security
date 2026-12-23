"""Encrypted voluntary private profile photos with strict validation and access control."""

import hashlib
import io
import json
import logging
import re
import secrets
import shutil
import sqlite3
import threading
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PIL import Image, ImageOps, UnidentifiedImageError, features
from pydantic import Field

from .db import Database
from .models import Identifier, Input, Password, Settings, Version
from .portal_auth import Auth
from .private_crypto import (
    PURPOSE_PHOTO,
    CipherEnvelope,
    DecryptionError,
    KeyUnavailableError,
    photo_blob_path,
    resolve_cipher,
    unlink_encrypted_blob,
    write_encrypted_blob,
)
from .service import Refusal, Service, Session
from .store import Row, Store

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_STORED_BYTES = 128 * 1024
MAX_PLAINTEXT_BYTES = MAX_STORED_BYTES - 16
MIN_SOURCE_DIMENSION = 32
MAX_SOURCE_DIMENSION = 4096
MAX_SOURCE_PIXELS = 16_000_000
MAX_ASPECT_RATIO = 8
THUMBNAIL_MAX_SIDE = 320
MIN_THUMBNAIL_SIDE = 16
GRANT_TTL_SECONDS = 120
MAX_UPLOADS_PER_HOUR = 5
RATE_WINDOW_SECONDS = 3600

ALLOWED_INPUT_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_MIME_TO_FORMAT: dict[str, str] = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}
_ACTIVE_PREFIXES = (
    b"<svg",
    b"<?xml",
    b"<!doctype",
    b"<html",
    b"<script",
    b"javascript:",
    b"data:",
)
_PHOTO_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_TOKEN_RE = re.compile(r"^[0-9a-f]{64}$")
_SHARD_RE = re.compile(r"^[0-9a-f]{2}$")
_SCOPE = "organization_id=? AND branch_id=?"
_DECODE_GATE = threading.BoundedSemaphore(2)

ReadPurpose = Literal["award_contact", "customer_request"]
ExportPurpose = Literal["rights_export"]
ClearPurpose = Literal["customer_request", "closure"]
RequestEvidence = Literal[
    "in_person_verified", "written_request", "portal_support_ticket"
]


@dataclass(frozen=True)
class ProcessedPhoto:
    """Sanitized, EXIF-free thumbnail ready for authenticated encryption."""

    data: bytes
    content_type: Literal["image/webp", "image/jpeg"]
    width: int
    height: int


class StaffPhotoPrepare(Input):
    """Owner-assisted photo upload grant requiring explicit titular authorization."""

    branch_id: Identifier
    customer_id: Identifier
    version: int = Field(ge=0, lt=2**63)
    request_evidence: RequestEvidence
    titular_verified_in_person: Literal[True]
    photo_authorized: Literal[True]


class StaffPhotoDelete(Input):
    """Delete a customer's private photo without touching economic records."""

    action: Literal["photo_delete"]
    branch_id: Identifier
    customer_id: Identifier
    version: Version
    purpose: ClearPurpose
    confirmed: Literal[True]


class StaffPhotoRevalidate(Input):
    """Clear post-restore revalidation hold on a photo after independent verification."""

    action: Literal["photo_revalidate"]
    branch_id: Identifier
    customer_id: Identifier
    version: Version
    request_evidence: RequestEvidence
    titular_verified_in_person: Literal[True]


class StaffPhotoHistory(Input):
    """Page through sanitized photo lifecycle events for one customer."""

    action: Literal["photo_history"]
    branch_id: Identifier
    customer_id: Identifier
    purpose: ReadPurpose | ExportPurpose = "customer_request"
    before: Version | None = None


class PortalPhotoPrepare(Input):
    """Issue a short-lived upload token for the signed-in titular after re-auth."""

    action: Literal["private_photo_prepare"]
    password: Password
    version: int = Field(ge=0, lt=2**63)
    confirmed: Literal[True]


class PortalPhotoDelete(Input):
    """Delete the signed-in titular's own private photo after re-auth."""

    action: Literal["private_photo_delete"]
    password: Password
    version: Version
    confirmed: Literal[True]


class PortalPhotoConfirm(Input):
    """Confirm an owner-assisted photo or post-restore photo after re-auth."""

    action: Literal["private_photo_confirm"]
    password: Password
    version: Version
    confirmed: Literal[True]


def now() -> int:
    """Return current Unix timestamp in seconds."""
    return int(time.time())


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("ascii")).hexdigest()


def _existing_ancestor(path: Path) -> Path:
    current = path
    while not current.exists():
        parent = current.parent
        if parent == current:
            break
        current = parent
    return current


def storage_space_available(settings: Settings) -> bool:
    """Verify disk reserve on the private photo storage mount."""
    photos_dir = settings.private_photos_dir
    if photos_dir is None:
        return False
    try:
        anchor = _existing_ancestor(photos_dir)
        free_mb = shutil.disk_usage(anchor).free // (1024 * 1024)
    except OSError:
        return False
    return free_mb >= settings.min_free_mb


def _require_photos_dir(settings: Settings) -> Path:
    photos_dir = settings.private_photos_dir
    if photos_dir is None:
        raise Refusal(503, "photo_storage_unconfigured")
    return photos_dir


def _log_photo_event(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    photo_id: str | None,
    ts: int,
    *,
    actor_kind: Literal["titular", "owner", "staff", "system"],
    actor_id: str | None,
    action: str,
    purpose: str,
    evidence_ref: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO customer_private_photo_event
           (organization_id, branch_id, customer_id, photo_id, ts,
            actor_kind, actor_id, action, purpose, evidence_ref)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            org,
            branch,
            customer_id,
            photo_id,
            ts,
            actor_kind,
            actor_id,
            action,
            purpose,
            evidence_ref,
        ),
    )


def _photo_row(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> sqlite3.Row | None:
    row = conn.execute(
        f"""SELECT organization_id, branch_id, customer_id, photo_id,
                   enc_version, key_id, nonce, content_type,
                   width, height, byte_size, sha256, version,
                   revalidation_required, assisted_pending,
                   created_ts, updated_ts
            FROM customer_private_photo
            WHERE {_SCOPE} AND customer_id=?""",
        (org, branch, customer_id),
    ).fetchone()
    return row if isinstance(row, sqlite3.Row) else None


def photo_summary(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> Row:
    """Return non-binary photo status metadata suitable for profile views and exports."""
    row = _photo_row(conn, org, branch, customer_id)
    if row is None:
        return {
            "has_photo": False,
            "photo_id": None,
            "photo_version": 0,
            "photo_content_type": None,
            "photo_width": None,
            "photo_height": None,
            "photo_updated_ts": None,
            "photo_assisted_pending": False,
            "photo_revalidation_required": False,
        }
    revalidation = bool(row["revalidation_required"])
    return {
        "has_photo": True,
        "photo_id": None if revalidation else str(row["photo_id"]),
        "photo_version": int(row["version"]),
        "photo_content_type": str(row["content_type"]),
        "photo_width": int(row["width"]),
        "photo_height": int(row["height"]),
        "photo_updated_ts": int(row["updated_ts"]),
        "photo_assisted_pending": bool(row["assisted_pending"]),
        "photo_revalidation_required": revalidation,
    }


def photo_events_page(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    before: int | None = None,
    include_actor_id: bool = False,
) -> Row:
    """Return paginated sanitized photo lifecycle events for one customer."""
    rows = conn.execute(
        f"""SELECT seq, ts, actor_kind, actor_id, action, purpose, evidence_ref, photo_id
            FROM customer_private_photo_event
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
            "photo_id": row["photo_id"],
        }
        if include_actor_id:
            entry["actor_id"] = row["actor_id"]
        items.append(entry)
    return {
        "items": items,
        "next": items[-1]["seq"] if len(rows) > 50 else None,
    }


def lookup_photo_id(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> str | None:
    """Fetch the current opaque photo identifier for post-commit file cleanup."""
    row = conn.execute(
        f"SELECT photo_id FROM customer_private_photo WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    ).fetchone()
    return str(row["photo_id"]) if row else None


def purge_on_close(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    actor_kind: Literal["titular", "owner", "staff"],
    actor_id: str | None,
) -> str | None:
    """Delete private photo metadata and active upload grants when a customer closes."""
    conn.execute(
        f"DELETE FROM customer_private_photo_grant WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    )
    row = conn.execute(
        f"SELECT photo_id FROM customer_private_photo WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    ).fetchone()
    if not row:
        return None
    old_id = str(row["photo_id"])
    conn.execute(
        f"DELETE FROM customer_private_photo WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    )
    _log_photo_event(
        conn,
        org,
        branch,
        customer_id,
        old_id,
        now(),
        actor_kind=actor_kind,
        actor_id=actor_id,
        action="purge_close",
        purpose="closure",
    )
    return old_id


def purge_on_clear(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    actor_kind: Literal["titular", "owner"],
    actor_id: str | None,
    purpose: str,
) -> str | None:
    """Delete any stored photo when the entire private profile is cleared."""
    conn.execute(
        f"DELETE FROM customer_private_photo_grant WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    )
    row = conn.execute(
        f"SELECT photo_id FROM customer_private_photo WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    ).fetchone()
    if not row:
        return None
    old_id = str(row["photo_id"])
    conn.execute(
        f"DELETE FROM customer_private_photo WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    )
    _log_photo_event(
        conn,
        org,
        branch,
        customer_id,
        old_id,
        now(),
        actor_kind=actor_kind,
        actor_id=actor_id,
        action="delete",
        purpose=purpose,
    )
    return old_id


def sanitize_image(raw: bytes, declared_content_type: str) -> ProcessedPhoto:
    """Verify, orient, resize, and re-encode a safe raster image stripping all EXIF/GPS."""
    expected_format = _MIME_TO_FORMAT.get(declared_content_type)
    if expected_format is None:
        raise Refusal(415, "invalid_input")
    if not raw:
        raise Refusal(422, "invalid_image")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise Refusal(413, "invalid_input")
    head = raw[:64].lstrip().lower()
    if any(head.startswith(prefix) for prefix in _ACTIVE_PREFIXES):
        raise Refusal(422, "invalid_image")

    if not _DECODE_GATE.acquire(blocking=False):
        raise Refusal(429, "rate_limited")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(
                    io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")
                ) as opened:
                    if opened.format != expected_format:
                        raise Refusal(422, "invalid_image")
                    if (
                        getattr(opened, "is_animated", False)
                        or getattr(opened, "n_frames", 1) != 1
                    ):
                        raise Refusal(422, "invalid_image")
                    src_w, src_h = opened.size
                    if (
                        src_w < MIN_SOURCE_DIMENSION
                        or src_h < MIN_SOURCE_DIMENSION
                        or src_w > MAX_SOURCE_DIMENSION
                        or src_h > MAX_SOURCE_DIMENSION
                        or src_w * src_h > MAX_SOURCE_PIXELS
                        or max(src_w, src_h) > min(src_w, src_h) * MAX_ASPECT_RATIO
                    ):
                        raise Refusal(422, "invalid_image")
                    opened.load()
                    oriented = ImageOps.exif_transpose(opened)
            except Refusal:
                raise
            except (
                UnidentifiedImageError,
                Image.DecompressionBombError,
                Image.DecompressionBombWarning,
                OSError,
                SyntaxError,
                ValueError,
            ):
                raise Refusal(422, "invalid_image") from None

        try:
            rot_w, rot_h = oriented.size
            if (
                rot_w < MIN_SOURCE_DIMENSION
                or rot_h < MIN_SOURCE_DIMENSION
                or rot_w > MAX_SOURCE_DIMENSION
                or rot_h > MAX_SOURCE_DIMENSION
                or rot_w * rot_h > MAX_SOURCE_PIXELS
                or max(rot_w, rot_h) > min(rot_w, rot_h) * MAX_ASPECT_RATIO
            ):
                raise Refusal(422, "invalid_image")

            has_alpha = (
                oriented.mode in {"RGBA", "LA", "PA"} or "transparency" in oriented.info
            )
            if has_alpha:
                rgba = oriented.convert("RGBA")
                clean = Image.new("RGB", rgba.size, (255, 255, 255))
                clean.paste(rgba, mask=rgba.split()[3])
                rgba.close()
            else:
                rgb = oriented.convert("RGB")
                clean = Image.new("RGB", rgb.size)
                clean.paste(rgb)
                if rgb is not oriented:
                    rgb.close()
        finally:
            oriented.close()

        try:
            clean.thumbnail(
                (THUMBNAIL_MAX_SIDE, THUMBNAIL_MAX_SIDE), Image.Resampling.LANCZOS
            )
            out_w, out_h = clean.size
            if (
                out_w < MIN_THUMBNAIL_SIDE
                or out_h < MIN_THUMBNAIL_SIDE
                or out_w > THUMBNAIL_MAX_SIDE
                or out_h > THUMBNAIL_MAX_SIDE
            ):
                raise Refusal(422, "invalid_image")

            use_webp = bool(features.check("webp"))
            fmt = "WEBP" if use_webp else "JPEG"
            out_mime: Literal["image/webp", "image/jpeg"] = (
                "image/webp" if use_webp else "image/jpeg"
            )
            encoded: bytes | None = None
            for quality in (82, 68, 55):
                buffer = io.BytesIO()
                if use_webp:
                    clean.save(
                        buffer,
                        format=fmt,
                        quality=quality,
                        method=4,
                        exact=False,
                    )
                else:
                    clean.save(buffer, format=fmt, quality=quality, optimize=True)
                candidate = buffer.getvalue()
                if len(candidate) <= MAX_PLAINTEXT_BYTES:
                    encoded = candidate
                    break
            if encoded is None:
                raise Refusal(422, "invalid_image")
            return ProcessedPhoto(
                data=encoded, content_type=out_mime, width=out_w, height=out_h
            )
        finally:
            clean.close()
    finally:
        _DECODE_GATE.release()


def _check_rate_limit(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str, ts: int
) -> None:
    recent = int(
        conn.execute(
            f"""SELECT count(*) FROM customer_private_photo_event
                WHERE {_SCOPE} AND customer_id=?
                  AND action IN ('upload','replace','assisted_upload','assisted_replace')
                  AND ts >= ?""",
            (org, branch, customer_id, ts - RATE_WINDOW_SECONDS),
        ).fetchone()[0]
    )
    if recent >= MAX_UPLOADS_PER_HOUR:
        raise Refusal(429, "rate_limited")


def _check_org_quota(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    *,
    existing_bytes: int,
    new_bytes: int,
) -> None:
    current = int(
        conn.execute(
            "SELECT COALESCE(SUM(byte_size), 0) FROM customer_private_photo WHERE organization_id=?",
            (org,),
        ).fetchone()[0]
    )
    limit = settings.private_photo_quota_mb * 1024 * 1024
    if current - existing_bytes + new_bytes > limit:
        raise Refusal(507, "photo_quota_exceeded")


def _check_cipher_ready(settings: Settings) -> None:
    try:
        resolve_cipher(settings)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None


def _issue_grant(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    org: str,
    branch: str,
    customer_id: str,
    actor_kind: Literal["titular", "owner"],
    actor_id: str | None,
    session_hash: str,
    expected_version: int,
    evidence_ref: str | None,
) -> Row:
    _require_photos_dir(settings)
    _check_cipher_ready(settings)
    if not storage_space_available(settings):
        raise Refusal(503, "unavailable")
    ts = now()
    _check_rate_limit(conn, org, branch, customer_id, ts)
    existing = _photo_row(conn, org, branch, customer_id)
    current_version = int(existing["version"]) if existing else 0
    if current_version != expected_version:
        raise Refusal(409, "stale_version")
    conn.execute(
        "DELETE FROM customer_private_photo_grant WHERE expires_ts <= ?", (ts,)
    )
    conn.execute(
        f"""DELETE FROM customer_private_photo_grant
            WHERE {_SCOPE} AND customer_id=? AND actor_kind=?""",
        (org, branch, customer_id, actor_kind),
    )
    raw_token = secrets.token_hex(32)
    expires = ts + GRANT_TTL_SECONDS
    conn.execute(
        """INSERT INTO customer_private_photo_grant
           (token_hash, organization_id, branch_id, customer_id,
            actor_kind, actor_id, session_hash, expected_version,
            evidence_ref, created_ts, expires_ts)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            _token_hash(raw_token),
            org,
            branch,
            customer_id,
            actor_kind,
            actor_id,
            session_hash,
            expected_version,
            evidence_ref,
            ts,
            expires,
        ),
    )
    return {
        "upload_token": raw_token,
        "expires": expires,
        "max_bytes": MAX_UPLOAD_BYTES,
        "allowed_types": sorted(ALLOWED_INPUT_CONTENT_TYPES),
    }


def _authorize_owner_scope(
    service: Service,
    store: Store,
    session: Session,
    *,
    branch_id: str,
    customer_id: str,
    write: bool = True,
) -> tuple[Row, sqlite3.Row, bool]:
    if not service.settings.customers or not service.settings.private_profiles:
        raise Refusal(403, "forbidden")
    actor = service.actor(store, session, write=write)
    if actor["role"] != "owner":
        raise Refusal(403, "forbidden")
    org = str(actor["organization_id"])
    if actor["branch_id"] not in (None, branch_id):
        raise Refusal(403, "forbidden")
    if not store.find("branches", org, branch_id):
        raise Refusal(404, "not_found")
    customer = store.conn.execute(
        f"""SELECT id, active,
                   EXISTS(SELECT 1 FROM portal_request WHERE customer_id=customer.id) AS pending_close
            FROM customer WHERE {_SCOPE} AND id=?""",
        (org, branch_id, customer_id),
    ).fetchone()
    if not customer:
        raise Refusal(404, "not_found")
    frozen = bool(
        store.conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone()
    )
    return actor, customer, frozen


def prepare_staff(service: Service, session: Session, body: StaffPhotoPrepare) -> Row:
    """Issue a short-lived upload grant for an authorized owner with customer evidence."""
    session_hash = service.session_hash(session.token)
    with service.store(write=True) as store:
        actor, customer, frozen = _authorize_owner_scope(
            service,
            store,
            session,
            branch_id=body.branch_id,
            customer_id=body.customer_id,
            write=True,
        )
        if frozen:
            raise Refusal(409, "frozen")
        if not bool(customer["active"]) or bool(customer["pending_close"]):
            raise Refusal(409, "conflict")
        return _issue_grant(
            store.conn,
            service.settings,
            org=str(actor["organization_id"]),
            branch=body.branch_id,
            customer_id=body.customer_id,
            actor_kind="owner",
            actor_id=str(actor["id"]),
            session_hash=session_hash,
            expected_version=body.version,
            evidence_ref=body.request_evidence,
        )


def prepare_portal(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    session_hash: str,
    body: PortalPhotoPrepare,
    *,
    frozen: bool,
) -> Row:
    """Issue a short-lived upload grant for the signed-in titular after password recheck."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    if frozen:
        raise Refusal(503, "unavailable")
    return _issue_grant(
        conn,
        settings,
        org=org,
        branch=branch,
        customer_id=customer_id,
        actor_kind="titular",
        actor_id=None,
        session_hash=session_hash,
        expected_version=body.version,
        evidence_ref=None,
    )


def _upload_fingerprint(service: Service, token_hash: str, raw_bytes: bytes) -> str:
    payload_hash = hashlib.sha256(raw_bytes).hexdigest()
    return service.photo_fingerprint(token_hash, payload_hash)


def upload_staff(
    service: Service,
    session: Session,
    *,
    upload_token: str,
    content_type: str,
    raw_bytes: bytes,
    key: str,
) -> Row:
    """Validate, strip metadata, encrypt, and atomically store a staff-assisted photo."""
    if not service.settings.customers or not service.settings.private_profiles:
        raise Refusal(403, "forbidden")
    if not _TOKEN_RE.fullmatch(upload_token):
        raise Refusal(403, "invalid_upload_token")
    photos_dir = _require_photos_dir(service.settings)
    if not storage_space_available(service.settings):
        raise Refusal(503, "unavailable")

    token_digest = _token_hash(upload_token)
    session_digest = service.session_hash(session.token)
    fingerprint = _upload_fingerprint(service, token_digest, raw_bytes)

    # Pre-check auth, idempotency replay, and grant validity before decoding pixels.
    with service.store() as store:
        actor = service.actor(store, session, write=True)
        if actor["role"] != "owner":
            raise Refusal(403, "forbidden")
        previous = store.previous(actor, key)
        if previous:
            if previous["fingerprint"] != fingerprint:
                raise Refusal(409, "conflict")
            return dict(json.loads(previous["result"]))
        grant = store.conn.execute(
            """SELECT organization_id, branch_id, customer_id, actor_id,
                      expected_version, evidence_ref, expires_ts
               FROM customer_private_photo_grant
               WHERE token_hash=? AND actor_kind='owner' AND session_hash=?""",
            (token_digest, session_digest),
        ).fetchone()
        if (
            not grant
            or str(grant["actor_id"]) != str(actor["id"])
            or str(grant["organization_id"]) != str(actor["organization_id"])
            or int(grant["expires_ts"]) <= now()
        ):
            raise Refusal(403, "invalid_upload_token")
        org = str(grant["organization_id"])
        branch = str(grant["branch_id"])
        customer_id = str(grant["customer_id"])
        if store.conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone():
            raise Refusal(409, "frozen")

    try:
        cipher = resolve_cipher(service.settings)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None

    processed = sanitize_image(raw_bytes, content_type)
    new_photo_id = secrets.token_hex(16)
    envelope = cipher.encrypt_bytes(
        processed.data,
        org_id=org,
        branch_id=branch,
        customer_id=customer_id,
        record_type=f"photo:{new_photo_id}",
        purpose=PURPOSE_PHOTO,
    )
    ciphertext_digest = hashlib.sha256(envelope.ciphertext).hexdigest()
    write_encrypted_blob(photos_dir, new_photo_id, envelope.ciphertext)

    old_photo_id: str | None = None
    committed = False
    try:
        with service.store(write=True) as store:
            actor = service.actor(store, session, write=True)
            if actor["role"] != "owner":
                raise Refusal(403, "forbidden")
            previous = store.previous(actor, key)
            if previous:
                if previous["fingerprint"] != fingerprint:
                    raise Refusal(409, "conflict")
                return dict(json.loads(previous["result"]))
            ts = now()
            consumed = store.conn.execute(
                """DELETE FROM customer_private_photo_grant
                   WHERE token_hash=? AND actor_kind='owner'
                     AND actor_id=? AND session_hash=? AND expires_ts > ?
                   RETURNING organization_id, branch_id, customer_id,
                             expected_version, evidence_ref""",
                (token_digest, str(actor["id"]), session_digest, ts),
            ).fetchone()
            if not consumed or str(consumed["organization_id"]) != str(
                actor["organization_id"]
            ):
                raise Refusal(403, "invalid_upload_token")
            c_org = str(consumed["organization_id"])
            c_branch = str(consumed["branch_id"])
            c_customer = str(consumed["customer_id"])
            expected_version = int(consumed["expected_version"])
            evidence_ref = str(consumed["evidence_ref"])
            if (c_org, c_branch, c_customer) != (org, branch, customer_id):
                raise Refusal(403, "invalid_upload_token")
            if store.conn.execute(
                "SELECT 1 FROM sales_freeze WHERE organization_id=?", (c_org,)
            ).fetchone():
                raise Refusal(409, "frozen")
            cust = store.conn.execute(
                f"""SELECT active,
                           EXISTS(SELECT 1 FROM portal_request WHERE customer_id=customer.id) AS pending_close
                    FROM customer WHERE {_SCOPE} AND id=?""",
                (c_org, c_branch, c_customer),
            ).fetchone()
            if not cust or not bool(cust["active"]) or bool(cust["pending_close"]):
                raise Refusal(409, "conflict")

            _check_rate_limit(store.conn, c_org, c_branch, c_customer, ts)
            existing = _photo_row(store.conn, c_org, c_branch, c_customer)
            current_version = int(existing["version"]) if existing else 0
            if current_version != expected_version:
                raise Refusal(409, "stale_version")
            existing_bytes = int(existing["byte_size"]) if existing else 0
            _check_org_quota(
                store.conn,
                service.settings,
                c_org,
                existing_bytes=existing_bytes,
                new_bytes=len(envelope.ciphertext),
            )
            next_version = expected_version + 1
            if existing is None:
                store.conn.execute(
                    """INSERT INTO customer_private_photo (
                           organization_id, branch_id, customer_id, photo_id,
                           enc_version, key_id, nonce, content_type,
                           width, height, byte_size, sha256, version,
                           revalidation_required, assisted_pending,
                           created_ts, updated_ts, created_by, updated_by
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?, ?, ?)""",
                    (
                        c_org,
                        c_branch,
                        c_customer,
                        new_photo_id,
                        envelope.enc_version,
                        envelope.key_id,
                        envelope.nonce,
                        processed.content_type,
                        processed.width,
                        processed.height,
                        len(envelope.ciphertext),
                        ciphertext_digest,
                        next_version,
                        ts,
                        ts,
                        str(actor["id"]),
                        str(actor["id"]),
                    ),
                )
                action = "assisted_upload"
            else:
                old_photo_id = str(existing["photo_id"])
                store.conn.execute(
                    """UPDATE customer_private_photo
                       SET photo_id=?, enc_version=?, key_id=?, nonce=?,
                           content_type=?, width=?, height=?, byte_size=?, sha256=?,
                           version=?, revalidation_required=0, assisted_pending=1,
                           updated_ts=?, updated_by=?
                       WHERE organization_id=? AND branch_id=? AND customer_id=? AND version=?""",
                    (
                        new_photo_id,
                        envelope.enc_version,
                        envelope.key_id,
                        envelope.nonce,
                        processed.content_type,
                        processed.width,
                        processed.height,
                        len(envelope.ciphertext),
                        ciphertext_digest,
                        next_version,
                        ts,
                        str(actor["id"]),
                        c_org,
                        c_branch,
                        c_customer,
                        expected_version,
                    ),
                )
                action = "assisted_replace"

            _log_photo_event(
                store.conn,
                c_org,
                c_branch,
                c_customer,
                new_photo_id,
                ts,
                actor_kind="owner",
                actor_id=str(actor["id"]),
                action=action,
                purpose="customer_request",
                evidence_ref=evidence_ref,
            )
            result: Row = {
                "photo_id": new_photo_id,
                "version": next_version,
                "content_type": processed.content_type,
                "width": processed.width,
                "height": processed.height,
                "byte_size": len(envelope.ciphertext),
                "assisted_pending": True,
                "revalidation_required": False,
            }
            store.remember(actor, key, fingerprint, json.dumps(result))
            store.audit(actor, f"private_photo.{action}", new_photo_id, c_branch)
            committed = True
    finally:
        if not committed:
            unlink_encrypted_blob(photos_dir, new_photo_id)

    if old_photo_id:
        unlink_encrypted_blob(photos_dir, old_photo_id)
    return result


def upload_portal(
    auth: Auth,
    session: Session,
    *,
    upload_token: str,
    content_type: str,
    raw_bytes: bytes,
) -> Row:
    """Validate, strip metadata, encrypt, and atomically store a titular's own photo."""
    if not auth.settings.private_profiles:
        raise Refusal(403, "forbidden")
    if not _TOKEN_RE.fullmatch(upload_token):
        raise Refusal(403, "invalid_upload_token")
    photos_dir = _require_photos_dir(auth.settings)
    if not storage_space_available(auth.settings):
        raise Refusal(503, "unavailable")

    token_digest = _token_hash(upload_token)
    session_digest = auth.session_hash(session.token)

    with auth.db.transaction() as conn:
        subject = auth.subject(conn, session, write=True)
        if conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (subject.org,)
        ).fetchone():
            raise Refusal(503, "unavailable")
        grant = conn.execute(
            """SELECT organization_id, branch_id, customer_id, expected_version, expires_ts
               FROM customer_private_photo_grant
               WHERE token_hash=? AND actor_kind='titular' AND session_hash=?""",
            (token_digest, session_digest),
        ).fetchone()
        if (
            not grant
            or str(grant["organization_id"]) != subject.org
            or str(grant["branch_id"]) != subject.branch
            or str(grant["customer_id"]) != subject.customer
            or int(grant["expires_ts"]) <= now()
        ):
            raise Refusal(403, "invalid_upload_token")

    try:
        cipher = resolve_cipher(auth.settings)
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None

    processed = sanitize_image(raw_bytes, content_type)
    new_photo_id = secrets.token_hex(16)
    envelope = cipher.encrypt_bytes(
        processed.data,
        org_id=subject.org,
        branch_id=subject.branch,
        customer_id=subject.customer,
        record_type=f"photo:{new_photo_id}",
        purpose=PURPOSE_PHOTO,
    )
    ciphertext_digest = hashlib.sha256(envelope.ciphertext).hexdigest()
    write_encrypted_blob(photos_dir, new_photo_id, envelope.ciphertext)

    old_photo_id: str | None = None
    committed = False
    try:
        with auth.db.transaction(write=True) as conn:
            subject = auth.subject(conn, session, write=True)
            if conn.execute(
                "SELECT 1 FROM sales_freeze WHERE organization_id=?", (subject.org,)
            ).fetchone():
                raise Refusal(503, "unavailable")
            ts = now()
            consumed = conn.execute(
                """DELETE FROM customer_private_photo_grant
                   WHERE token_hash=? AND actor_kind='titular'
                     AND organization_id=? AND branch_id=? AND customer_id=?
                     AND session_hash=? AND expires_ts > ?
                   RETURNING expected_version""",
                (
                    token_digest,
                    subject.org,
                    subject.branch,
                    subject.customer,
                    session_digest,
                    ts,
                ),
            ).fetchone()
            if not consumed:
                raise Refusal(403, "invalid_upload_token")
            expected_version = int(consumed["expected_version"])
            _check_rate_limit(conn, subject.org, subject.branch, subject.customer, ts)
            existing = _photo_row(conn, subject.org, subject.branch, subject.customer)
            current_version = int(existing["version"]) if existing else 0
            if current_version != expected_version:
                raise Refusal(409, "stale_version")
            existing_bytes = int(existing["byte_size"]) if existing else 0
            _check_org_quota(
                conn,
                auth.settings,
                subject.org,
                existing_bytes=existing_bytes,
                new_bytes=len(envelope.ciphertext),
            )
            next_version = expected_version + 1
            if existing is None:
                conn.execute(
                    """INSERT INTO customer_private_photo (
                           organization_id, branch_id, customer_id, photo_id,
                           enc_version, key_id, nonce, content_type,
                           width, height, byte_size, sha256, version,
                           revalidation_required, assisted_pending,
                           created_ts, updated_ts, created_by, updated_by
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, NULL, NULL)""",
                    (
                        subject.org,
                        subject.branch,
                        subject.customer,
                        new_photo_id,
                        envelope.enc_version,
                        envelope.key_id,
                        envelope.nonce,
                        processed.content_type,
                        processed.width,
                        processed.height,
                        len(envelope.ciphertext),
                        ciphertext_digest,
                        next_version,
                        ts,
                        ts,
                    ),
                )
                action = "upload"
            else:
                old_photo_id = str(existing["photo_id"])
                conn.execute(
                    """UPDATE customer_private_photo
                       SET photo_id=?, enc_version=?, key_id=?, nonce=?,
                           content_type=?, width=?, height=?, byte_size=?, sha256=?,
                           version=?, revalidation_required=0, assisted_pending=0,
                           updated_ts=?, updated_by=NULL
                       WHERE organization_id=? AND branch_id=? AND customer_id=? AND version=?""",
                    (
                        new_photo_id,
                        envelope.enc_version,
                        envelope.key_id,
                        envelope.nonce,
                        processed.content_type,
                        processed.width,
                        processed.height,
                        len(envelope.ciphertext),
                        ciphertext_digest,
                        next_version,
                        ts,
                        subject.org,
                        subject.branch,
                        subject.customer,
                        expected_version,
                    ),
                )
                action = "replace"
            _log_photo_event(
                conn,
                subject.org,
                subject.branch,
                subject.customer,
                new_photo_id,
                ts,
                actor_kind="titular",
                actor_id=None,
                action=action,
                purpose="self_service",
            )
            result: Row = {
                "photo_id": new_photo_id,
                "version": next_version,
                "content_type": processed.content_type,
                "width": processed.width,
                "height": processed.height,
                "byte_size": len(envelope.ciphertext),
                "assisted_pending": False,
                "revalidation_required": False,
            }
            committed = True
    finally:
        if not committed:
            unlink_encrypted_blob(photos_dir, new_photo_id)

    if old_photo_id:
        unlink_encrypted_blob(photos_dir, old_photo_id)
    return result


def _decrypt_photo_blob(settings: Settings, row: sqlite3.Row) -> tuple[bytes, str]:
    photos_dir = _require_photos_dir(settings)
    photo_id = str(row["photo_id"])
    blob_file = photo_blob_path(photos_dir, photo_id)
    try:
        ciphertext = blob_file.read_bytes()
    except FileNotFoundError:
        raise Refusal(503, "photo_unavailable") from None
    except OSError:
        raise Refusal(503, "photo_unavailable") from None
    if hashlib.sha256(ciphertext).hexdigest() != str(row["sha256"]):
        raise Refusal(503, "private_data_corrupt")
    try:
        cipher = resolve_cipher(settings)
        envelope = CipherEnvelope(
            enc_version=int(row["enc_version"]),
            key_id=str(row["key_id"]),
            nonce=bytes(row["nonce"]),
            ciphertext=ciphertext,
        )
        plaintext = cipher.decrypt_bytes(
            envelope,
            org_id=str(row["organization_id"]),
            branch_id=str(row["branch_id"]),
            customer_id=str(row["customer_id"]),
            record_type=f"photo:{photo_id}",
            purpose=PURPOSE_PHOTO,
        )
    except KeyUnavailableError:
        raise Refusal(503, "encryption_key_unavailable") from None
    except DecryptionError:
        raise Refusal(503, "private_data_corrupt") from None
    return plaintext, str(row["content_type"])


def read_staff(
    service: Service,
    session: Session,
    photo_id: str,
    *,
    purpose: ReadPurpose = "award_contact",
) -> tuple[bytes, str]:
    """Authenticate an owner, verify scope, decrypt thumbnail, and audit the read."""
    if not service.settings.customers or not service.settings.private_profiles:
        raise Refusal(403, "forbidden")
    if not _PHOTO_ID_RE.fullmatch(photo_id):
        raise Refusal(404, "not_found")
    with service.store() as store:
        actor = service.actor(store, session, write=False)
        if actor["role"] != "owner":
            raise Refusal(403, "forbidden")
        _require_photos_dir(service.settings)
        org = str(actor["organization_id"])
        row = store.conn.execute(
            """SELECT p.organization_id, p.branch_id, p.customer_id, p.photo_id,
                      p.enc_version, p.key_id, p.nonce, p.content_type, p.sha256,
                      p.revalidation_required, c.active,
                      EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id) AS pending_close
               FROM customer_private_photo p
               JOIN customer c ON c.organization_id=p.organization_id
                              AND c.branch_id=p.branch_id AND c.id=p.customer_id
               WHERE p.organization_id=? AND p.photo_id=?""",
            (org, photo_id),
        ).fetchone()
        if not row:
            raise Refusal(404, "not_found")
        if actor["branch_id"] not in (None, row["branch_id"]):
            raise Refusal(403, "forbidden")
        if store.conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone():
            raise Refusal(409, "frozen")
        if not bool(row["active"]) or bool(row["pending_close"]):
            raise Refusal(404, "not_found")
        if row["revalidation_required"]:
            raise Refusal(409, "revalidation_required")

    plaintext, content_type = _decrypt_photo_blob(service.settings, row)

    with service.store(write=True) as store:
        actor = service.actor(store, session, write=False)
        if actor["role"] != "owner":
            raise Refusal(403, "forbidden")
        still = store.conn.execute(
            """SELECT 1 FROM customer_private_photo
               WHERE organization_id=? AND branch_id=? AND customer_id=? AND photo_id=?""",
            (
                str(row["organization_id"]),
                str(row["branch_id"]),
                str(row["customer_id"]),
                photo_id,
            ),
        ).fetchone()
        if not still:
            raise Refusal(404, "not_found")
        _log_photo_event(
            store.conn,
            str(row["organization_id"]),
            str(row["branch_id"]),
            str(row["customer_id"]),
            photo_id,
            now(),
            actor_kind="owner",
            actor_id=str(actor["id"]),
            action="read",
            purpose=purpose,
        )
        store.audit(actor, "private_photo.read", photo_id, str(row["branch_id"]))
    return plaintext, content_type


def read_portal(auth: Auth, session: Session, photo_id: str) -> tuple[bytes, str]:
    """Authenticate the titular session and return only that titular's current photo."""
    if not auth.settings.private_profiles:
        raise Refusal(403, "forbidden")
    if not _PHOTO_ID_RE.fullmatch(photo_id):
        raise Refusal(404, "not_found")
    with auth.db.transaction() as conn:
        subject = auth.subject(conn, session, write=False)
        _require_photos_dir(auth.settings)
        if conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (subject.org,)
        ).fetchone():
            raise Refusal(503, "unavailable")
        row = conn.execute(
            f"""SELECT organization_id, branch_id, customer_id, photo_id,
                       enc_version, key_id, nonce, content_type, sha256,
                       revalidation_required
                FROM customer_private_photo
                WHERE {_SCOPE} AND customer_id=? AND photo_id=?""",
            (subject.org, subject.branch, subject.customer, photo_id),
        ).fetchone()
        if not row:
            raise Refusal(404, "not_found")
        if row["revalidation_required"]:
            raise Refusal(409, "revalidation_required")
    return _decrypt_photo_blob(auth.settings, row)


def delete_staff_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    actor_id: str,
    body: StaffPhotoDelete,
) -> tuple[Row, str]:
    """Delete photo metadata inside a write transaction and return old photo_id."""
    row = _photo_row(conn, org, branch, customer_id)
    if row is None:
        raise Refusal(404, "not_found")
    if int(row["version"]) != body.version:
        raise Refusal(409, "stale_version")
    old_id = str(row["photo_id"])
    conn.execute(
        f"DELETE FROM customer_private_photo_grant WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    )
    conn.execute(
        f"DELETE FROM customer_private_photo WHERE {_SCOPE} AND customer_id=? AND version=?",
        (org, branch, customer_id, body.version),
    )
    _log_photo_event(
        conn,
        org,
        branch,
        customer_id,
        old_id,
        now(),
        actor_kind="owner",
        actor_id=actor_id,
        action="delete",
        purpose=body.purpose,
    )
    return {"photo_id": old_id, "deleted": True}, old_id


def revalidate_staff_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    actor_id: str,
    body: StaffPhotoRevalidate,
) -> Row:
    """Clear post-restore revalidation hold on a customer's photo."""
    row = _photo_row(conn, org, branch, customer_id)
    if row is None:
        raise Refusal(404, "not_found")
    if int(row["version"]) != body.version:
        raise Refusal(409, "stale_version")
    if not row["revalidation_required"]:
        raise Refusal(409, "conflict")
    photo_id = str(row["photo_id"])
    next_version = body.version + 1
    ts = now()
    conn.execute(
        f"""UPDATE customer_private_photo
            SET revalidation_required=0, version=?, updated_ts=?, updated_by=?
            WHERE {_SCOPE} AND customer_id=? AND version=?""",
        (next_version, ts, actor_id, org, branch, customer_id, body.version),
    )
    _log_photo_event(
        conn,
        org,
        branch,
        customer_id,
        photo_id,
        ts,
        actor_kind="owner",
        actor_id=actor_id,
        action="revalidate",
        purpose="recovery",
        evidence_ref=body.request_evidence,
    )
    return {
        "photo_id": photo_id,
        "version": next_version,
        "revalidation_required": False,
    }


def delete_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    body: PortalPhotoDelete,
) -> tuple[Row, str]:
    """Delete the titular's own photo metadata inside a write transaction."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    row = _photo_row(conn, org, branch, customer_id)
    if row is None:
        raise Refusal(404, "not_found")
    if int(row["version"]) != body.version:
        raise Refusal(409, "stale_version")
    old_id = str(row["photo_id"])
    conn.execute(
        f"DELETE FROM customer_private_photo_grant WHERE {_SCOPE} AND customer_id=?",
        (org, branch, customer_id),
    )
    conn.execute(
        f"DELETE FROM customer_private_photo WHERE {_SCOPE} AND customer_id=? AND version=?",
        (org, branch, customer_id, body.version),
    )
    _log_photo_event(
        conn,
        org,
        branch,
        customer_id,
        old_id,
        now(),
        actor_kind="titular",
        actor_id=None,
        action="delete",
        purpose="self_service",
    )
    return {"deleted": True}, old_id


def confirm_portal_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    org: str,
    branch: str,
    customer_id: str,
    body: PortalPhotoConfirm,
    *,
    frozen: bool,
) -> Row:
    """Confirm an owner-assisted or restored photo as the signed-in titular."""
    if not settings.private_profiles:
        raise Refusal(403, "forbidden")
    if frozen:
        raise Refusal(503, "unavailable")
    row = _photo_row(conn, org, branch, customer_id)
    if row is None:
        raise Refusal(404, "not_found")
    if int(row["version"]) != body.version:
        raise Refusal(409, "stale_version")
    photo_id = str(row["photo_id"])
    next_version = body.version + 1
    ts = now()
    conn.execute(
        f"""UPDATE customer_private_photo
            SET assisted_pending=0, revalidation_required=0,
                version=?, updated_ts=?, updated_by=NULL
            WHERE {_SCOPE} AND customer_id=? AND version=?""",
        (next_version, ts, org, branch, customer_id, body.version),
    )
    _log_photo_event(
        conn,
        org,
        branch,
        customer_id,
        photo_id,
        ts,
        actor_kind="titular",
        actor_id=None,
        action="revalidate",
        purpose="self_service",
    )
    return {
        "photo_id": photo_id,
        "version": next_version,
        "assisted_pending": False,
        "revalidation_required": False,
    }


def prune_photo_orphans(
    database: Path,
    photos_dir: Path,
    *,
    max_tmp_age_seconds: int = 300,
) -> dict[str, int]:
    """Remove unreferenced encrypted photo blobs and stale temp files, reporting missing files."""
    with Database(database).transaction() as conn:
        active_ids = {
            str(row[0])
            for row in conn.execute("SELECT photo_id FROM customer_private_photo")
        }
    removed_orphans = 0
    removed_tmp = 0
    missing_files = 0
    cutoff = time.time() - max_tmp_age_seconds

    if photos_dir.is_dir():
        for entry in list(photos_dir.iterdir()):
            if entry.is_symlink():
                continue
            if entry.is_file():
                if entry.suffix == ".tmp":
                    if max_tmp_age_seconds <= 0 or entry.stat().st_mtime <= cutoff:
                        entry.unlink(missing_ok=True)
                        removed_tmp += 1
                elif entry.suffix == ".enc" and entry.stem not in active_ids:
                    entry.unlink(missing_ok=True)
                    removed_orphans += 1
                continue
            if not entry.is_dir() or not _SHARD_RE.fullmatch(entry.name):
                continue
            for item in list(entry.iterdir()):
                if item.is_symlink() or not item.is_file():
                    continue
                if item.suffix == ".tmp":
                    if max_tmp_age_seconds <= 0 or item.stat().st_mtime <= cutoff:
                        item.unlink(missing_ok=True)
                        removed_tmp += 1
                elif item.suffix == ".enc":
                    stem = item.stem
                    expected_shard = stem[:2] if _PHOTO_ID_RE.fullmatch(stem) else ""
                    if stem not in active_ids or expected_shard != entry.name:
                        item.unlink(missing_ok=True)
                        removed_orphans += 1
            try:
                entry.rmdir()
            except OSError:
                pass

    for active_id in active_ids:
        if not photo_blob_path(photos_dir, active_id).is_file():
            missing_files += 1

    return {
        "active": len(active_ids),
        "removed_orphans": removed_orphans,
        "removed_tmp": removed_tmp,
        "missing_files": missing_files,
    }
