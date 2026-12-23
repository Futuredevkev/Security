"""Authenticated encryption and key rotation for isolated private customer data."""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import ValidationError

from .db import Database
from .models import PrivateKeyring, Settings, decode_private_key

ENVELOPE_VERSION = 1
NONCE_BYTES = 12
PURPOSE_PROFILE = b"commercial-private-profile-v1"
PURPOSE_PHOTO = b"commercial-private-photo-v1"
PURPOSE_VERIFICATION = b"commercial-private-verify-v1"
PURPOSE_PUSH = b"commercial-private-push-v1"
_PURPOSES = frozenset(
    {PURPOSE_PROFILE, PURPOSE_PHOTO, PURPOSE_VERIFICATION, PURPOSE_PUSH}
)
_PHOTO_ID_RE = re.compile(r"^[0-9a-f]{32}$")
logger = logging.getLogger(__name__)


class CryptoError(RuntimeError):
    """Base error for private encryption failures."""


class KeyUnavailableError(CryptoError):
    """Raised when no key or the required key_id is available."""


class DecryptionError(CryptoError):
    """Raised when ciphertext authentication or payload decoding fails."""


@dataclass(frozen=True)
class CipherEnvelope:
    """Typed ciphertext envelope stored in SQLite STRICT columns."""

    enc_version: int
    key_id: str
    nonce: bytes
    ciphertext: bytes


def generate_key() -> str:
    """Return a fresh 256-bit urlsafe-base64 key suitable for PrivateKeyring."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def build_aad(
    org_id: str,
    branch_id: str,
    customer_id: str,
    record_type: str,
    key_id: str,
    enc_version: int = ENVELOPE_VERSION,
) -> bytes:
    """Bind ciphertext to its exact tenant, branch, subject, record type, and key."""
    return json.dumps(
        [enc_version, org_id, branch_id, customer_id, record_type, key_id],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


class PrivateCipher:
    """Derive purpose-bound AES-256-GCM subkeys via HKDF-SHA256."""

    def __init__(self, active_key_id: str, keys: dict[str, bytes]) -> None:
        if active_key_id not in keys:
            raise KeyUnavailableError("Active encryption key missing")
        self.active_key_id = active_key_id
        self._keys = dict(keys)

    @classmethod
    def from_keyring(cls, keyring: PrivateKeyring) -> "PrivateCipher":
        """Construct a cipher from a validated PrivateKeyring model."""
        decoded = {
            key_id: decode_private_key(secret.get_secret_value())
            for key_id, secret in keyring.keys.items()
        }
        return cls(keyring.active_key_id, decoded)

    def _subkey(self, key_id: str, purpose: bytes) -> bytes:
        if purpose not in _PURPOSES:
            raise ValueError("Unsupported key derivation purpose")
        master = self._keys.get(key_id)
        if master is None:
            raise KeyUnavailableError("Requested encryption key unavailable")
        info = purpose + b":" + key_id.encode("ascii")
        return HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=None,
            info=info,
        ).derive(master)

    def key_ids(self) -> tuple[str, ...]:
        """Return all configured key identifiers in deterministic order."""
        return tuple(self._keys)

    def mac_hex(
        self,
        data: bytes,
        *,
        purpose: bytes,
        key_id: str | None = None,
    ) -> tuple[str, str]:
        """Compute a keyed HMAC-SHA256 hex digest using a purpose-bound subkey."""
        selected = key_id or self.active_key_id
        subkey = self._subkey(selected, purpose)
        return selected, hmac.digest(subkey, data, "sha256").hex()

    def verify_mac(
        self,
        data: bytes,
        expected_hex: str,
        *,
        purpose: bytes,
        key_id: str,
    ) -> bool:
        """Verify a hex HMAC-SHA256 digest in constant time under a specific key."""
        _, actual = self.mac_hex(data, purpose=purpose, key_id=key_id)
        return hmac.compare_digest(actual.encode("ascii"), expected_hex.encode("ascii"))

    def encrypt_bytes(
        self,
        plaintext: bytes,
        *,
        org_id: str,
        branch_id: str,
        customer_id: str,
        record_type: str,
        purpose: bytes,
        key_id: str | None = None,
    ) -> CipherEnvelope:
        """Encrypt raw bytes with a fresh 96-bit nonce and scope-bound AAD."""
        selected = key_id or self.active_key_id
        subkey = self._subkey(selected, purpose)
        nonce = os.urandom(NONCE_BYTES)
        aad = build_aad(
            org_id, branch_id, customer_id, record_type, selected, ENVELOPE_VERSION
        )
        ciphertext = AESGCM(subkey).encrypt(nonce, plaintext, aad)
        return CipherEnvelope(
            enc_version=ENVELOPE_VERSION,
            key_id=selected,
            nonce=nonce,
            ciphertext=ciphertext,
        )

    def decrypt_bytes(
        self,
        envelope: CipherEnvelope,
        *,
        org_id: str,
        branch_id: str,
        customer_id: str,
        record_type: str,
        purpose: bytes,
    ) -> bytes:
        """Authenticate and decrypt a CipherEnvelope against its expected scope."""
        if envelope.enc_version != ENVELOPE_VERSION:
            raise DecryptionError("Unsupported envelope version")
        if len(envelope.nonce) != NONCE_BYTES or len(envelope.ciphertext) < 16:
            raise DecryptionError("Malformed ciphertext envelope")
        subkey = self._subkey(envelope.key_id, purpose)
        aad = build_aad(
            org_id,
            branch_id,
            customer_id,
            record_type,
            envelope.key_id,
            envelope.enc_version,
        )
        try:
            return AESGCM(subkey).decrypt(envelope.nonce, envelope.ciphertext, aad)
        except InvalidTag:
            raise DecryptionError("Ciphertext authentication failed") from None

    def encrypt_json(
        self,
        payload: dict[str, object],
        *,
        org_id: str,
        branch_id: str,
        customer_id: str,
        record_type: str,
        purpose: bytes = PURPOSE_PROFILE,
        key_id: str | None = None,
    ) -> CipherEnvelope:
        """Serialize JSON canonically and encrypt it."""
        raw = json.dumps(
            payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False
        ).encode("utf-8")
        return self.encrypt_bytes(
            raw,
            org_id=org_id,
            branch_id=branch_id,
            customer_id=customer_id,
            record_type=record_type,
            purpose=purpose,
            key_id=key_id,
        )

    def decrypt_json(
        self,
        envelope: CipherEnvelope,
        *,
        org_id: str,
        branch_id: str,
        customer_id: str,
        record_type: str,
        purpose: bytes = PURPOSE_PROFILE,
    ) -> dict[str, object]:
        """Decrypt and decode a JSON dictionary envelope."""
        raw = self.decrypt_bytes(
            envelope,
            org_id=org_id,
            branch_id=branch_id,
            customer_id=customer_id,
            record_type=record_type,
            purpose=purpose,
        )
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DecryptionError("Corrupt encrypted payload") from exc
        if not isinstance(parsed, dict):
            raise DecryptionError("Corrupt encrypted payload")
        return parsed


def load_keyring_file(path: Path) -> PrivateKeyring:
    """Read and strictly validate a standalone private keyring JSON file."""
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise KeyUnavailableError("Private keyring file unreadable") from exc
    try:
        return PrivateKeyring.model_validate_json(content)
    except ValidationError as exc:
        raise KeyUnavailableError("Private keyring file invalid") from exc


def resolve_cipher(settings: Settings) -> PrivateCipher:
    """Load the active private cipher from settings or fail closed."""
    keyring: PrivateKeyring | None = settings.private_keyring
    if keyring is None and settings.private_keyring_file is not None:
        keyring = load_keyring_file(settings.private_keyring_file)
    if keyring is None:
        raise KeyUnavailableError("Private keyring is not configured")
    session_secret = settings.secret.get_secret_value().encode("utf-8")
    for secret in keyring.keys.values():
        if hmac.compare_digest(
            secret.get_secret_value().encode("utf-8"), session_secret
        ):
            raise KeyUnavailableError("Private keyring cannot reuse the session secret")
    return PrivateCipher.from_keyring(keyring)


def _atomic_write_json(
    path: Path, payload: dict[str, object], *, exclusive: bool
) -> None:
    """Persist keyring JSON with restricted permissions and atomic replacement."""
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if exclusive:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".keyring-", suffix=".tmp", delete=False
    ) as tmp:
        tmp_path = Path(tmp.name)
    try:
        os.chmod(tmp_path, 0o600)
        with tmp_path.open("wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def init_keyring_file(destination: Path, key_id: str = "k1") -> str:
    """Create a new private keyring file with one 256-bit key."""
    payload: dict[str, object] = {
        "active_key_id": key_id,
        "keys": {key_id: generate_key()},
    }
    PrivateKeyring.model_validate(payload)
    _atomic_write_json(destination, payload, exclusive=True)
    return key_id


def add_key_to_file(path: Path, key_id: str, *, activate: bool = False) -> str:
    """Add a fresh 256-bit key to an existing keyring file atomically."""
    current = load_keyring_file(path)
    if key_id in current.keys:
        raise ValueError("Key identifier already exists")
    keys = {k: v.get_secret_value() for k, v in current.keys.items()}
    keys[key_id] = generate_key()
    payload: dict[str, object] = {
        "active_key_id": key_id if activate else current.active_key_id,
        "keys": keys,
    }
    PrivateKeyring.model_validate(payload)
    _atomic_write_json(path, payload, exclusive=False)
    return str(payload["active_key_id"])


def photo_blob_path(photos_dir: Path, photo_id: str) -> Path:
    """Return the canonical shard path for one opaque encrypted photo identifier."""
    if not _PHOTO_ID_RE.fullmatch(photo_id):
        raise ValueError("Invalid photo identifier")
    return photos_dir / photo_id[:2] / f"{photo_id}.enc"


def write_encrypted_blob(photos_dir: Path, photo_id: str, ciphertext: bytes) -> Path:
    """Persist an encrypted photo blob with 0600 permissions and atomic replacement."""
    target = photo_blob_path(photos_dir, photo_id)
    photos_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=target.parent, prefix=".photo-", suffix=".tmp", delete=False
    ) as tmp:
        tmp_path = Path(tmp.name)
    try:
        os.chmod(tmp_path, 0o600)
        with tmp_path.open("wb") as handle:
            handle.write(ciphertext)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def unlink_encrypted_blob(photos_dir: Path | None, photo_id: str | None) -> None:
    """Remove an encrypted photo blob after DB deletion without exposing identifiers."""
    if photos_dir is None or photo_id is None or not _PHOTO_ID_RE.fullmatch(photo_id):
        return
    target = photo_blob_path(photos_dir, photo_id)
    try:
        target.unlink(missing_ok=True)
    except OSError:
        logger.warning("Private photo file cleanup skipped")
        return
    try:
        target.parent.rmdir()
    except OSError:
        pass


def suppression_mac_input(
    org_id: str, destination_type: str, normalized_destination: str
) -> bytes:
    """Build canonical HMAC input for an organization-scoped destination index."""
    return json.dumps(
        ["dest-v1", org_id, destination_type, normalized_destination],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def push_endpoint_mac_input(org_id: str, endpoint: str) -> bytes:
    """Build canonical HMAC input for an organization-scoped push endpoint index."""
    return json.dumps(
        ["push-endpoint-v1", org_id, endpoint],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def verification_mac_input(
    org_id: str,
    branch_id: str,
    customer_id: str,
    destination_type: str,
    destination_version: int,
    normalized_destination: str,
) -> bytes:
    """Build canonical HMAC input binding verification to subject and version."""
    return json.dumps(
        [
            "verify-dest-v1",
            org_id,
            branch_id,
            customer_id,
            destination_type,
            destination_version,
            normalized_destination,
        ],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def rotate_database_keys(
    database: Path, keyring_path: Path, photos_dir: Path | None = None
) -> dict[str, int]:
    """Re-encrypt all private profiles, photos, verifications, and suppressions."""
    keyring = load_keyring_file(keyring_path)
    cipher = PrivateCipher.from_keyring(keyring)
    target = cipher.active_key_id
    now = int(time.time())
    rotated = 0
    already_current = 0
    photos_rotated = 0
    photos_already_current = 0
    verifications_rotated = 0
    suppressions_rotated = 0
    push_subscriptions_rotated = 0
    created_photo_ids: list[str] = []
    retired_photo_ids: list[str] = []
    profile_destinations: dict[tuple[str, str, str], dict[str, tuple[int, str]]] = {}
    try:
        with Database(database).transaction(write=True) as conn:
            rows = conn.execute(
                """SELECT organization_id, branch_id, customer_id, profile_ref,
                          enc_version, key_id, nonce, ciphertext,
                          phone_version, email_version
                   FROM customer_private_profile"""
            ).fetchall()
            for row in rows:
                org_id = str(row["organization_id"])
                branch_id = str(row["branch_id"])
                customer_id = str(row["customer_id"])
                envelope = CipherEnvelope(
                    enc_version=int(row["enc_version"]),
                    key_id=str(row["key_id"]),
                    nonce=bytes(row["nonce"]),
                    ciphertext=bytes(row["ciphertext"]),
                )
                plaintext = cipher.decrypt_bytes(
                    envelope,
                    org_id=org_id,
                    branch_id=branch_id,
                    customer_id=customer_id,
                    record_type="profile",
                    purpose=PURPOSE_PROFILE,
                )
                try:
                    decoded = json.loads(plaintext.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise DecryptionError("Corrupt encrypted payload") from exc
                if isinstance(decoded, dict):
                    dests: dict[str, tuple[int, str]] = {}
                    phone_val = decoded.get("phone")
                    email_val = decoded.get("email")
                    if isinstance(phone_val, str):
                        dests["phone"] = (int(row["phone_version"]), phone_val)
                    if isinstance(email_val, str):
                        dests["email"] = (int(row["email_version"]), email_val)
                    profile_destinations[(org_id, branch_id, customer_id)] = dests
                if row["key_id"] == target:
                    already_current += 1
                    continue
                fresh = cipher.encrypt_bytes(
                    plaintext,
                    org_id=org_id,
                    branch_id=branch_id,
                    customer_id=customer_id,
                    record_type="profile",
                    purpose=PURPOSE_PROFILE,
                    key_id=target,
                )
                conn.execute(
                    """UPDATE customer_private_profile
                       SET enc_version=?, key_id=?, nonce=?, ciphertext=?, updated_ts=?
                       WHERE organization_id=? AND branch_id=? AND customer_id=?""",
                    (
                        fresh.enc_version,
                        fresh.key_id,
                        fresh.nonce,
                        fresh.ciphertext,
                        now,
                        org_id,
                        branch_id,
                        customer_id,
                    ),
                )
                conn.execute(
                    """INSERT INTO customer_private_event
                       (organization_id, branch_id, customer_id, profile_ref, ts,
                        actor_kind, actor_id, action, purpose, evidence_ref, fields_mask)
                       VALUES (?, ?, ?, ?, ?, 'system', NULL, 'key_rotate', 'maintenance', ?, NULL)""",
                    (
                        org_id,
                        branch_id,
                        customer_id,
                        row["profile_ref"],
                        now,
                        target,
                    ),
                )
                rotated += 1

            photo_rows = conn.execute(
                """SELECT organization_id, branch_id, customer_id, photo_id,
                          enc_version, key_id, nonce, sha256
                   FROM customer_private_photo"""
            ).fetchall()
            for row in photo_rows:
                if row["key_id"] == target:
                    photos_already_current += 1
                    continue
                if photos_dir is None:
                    raise ValueError(
                        "Photos directory required to rotate stored private photos"
                    )
                old_id = str(row["photo_id"])
                blob_file = photo_blob_path(photos_dir, old_id)
                try:
                    raw_ciphertext = blob_file.read_bytes()
                except OSError as exc:
                    raise DecryptionError("Stored photo ciphertext unreadable") from exc
                if hashlib.sha256(raw_ciphertext).hexdigest() != str(row["sha256"]):
                    raise DecryptionError("Stored photo digest mismatch")
                envelope = CipherEnvelope(
                    enc_version=int(row["enc_version"]),
                    key_id=str(row["key_id"]),
                    nonce=bytes(row["nonce"]),
                    ciphertext=raw_ciphertext,
                )
                plaintext = cipher.decrypt_bytes(
                    envelope,
                    org_id=str(row["organization_id"]),
                    branch_id=str(row["branch_id"]),
                    customer_id=str(row["customer_id"]),
                    record_type=f"photo:{old_id}",
                    purpose=PURPOSE_PHOTO,
                )
                new_id = secrets.token_hex(16)
                fresh = cipher.encrypt_bytes(
                    plaintext,
                    org_id=str(row["organization_id"]),
                    branch_id=str(row["branch_id"]),
                    customer_id=str(row["customer_id"]),
                    record_type=f"photo:{new_id}",
                    purpose=PURPOSE_PHOTO,
                    key_id=target,
                )
                write_encrypted_blob(photos_dir, new_id, fresh.ciphertext)
                created_photo_ids.append(new_id)
                digest = hashlib.sha256(fresh.ciphertext).hexdigest()
                conn.execute(
                    """UPDATE customer_private_photo
                       SET photo_id=?, enc_version=?, key_id=?, nonce=?,
                           byte_size=?, sha256=?, updated_ts=?
                       WHERE organization_id=? AND branch_id=? AND customer_id=?""",
                    (
                        new_id,
                        fresh.enc_version,
                        fresh.key_id,
                        fresh.nonce,
                        len(fresh.ciphertext),
                        digest,
                        now,
                        row["organization_id"],
                        row["branch_id"],
                        row["customer_id"],
                    ),
                )
                conn.execute(
                    """INSERT INTO customer_private_photo_event
                       (organization_id, branch_id, customer_id, photo_id, ts,
                        actor_kind, actor_id, action, purpose, evidence_ref)
                       VALUES (?, ?, ?, ?, ?, 'system', NULL, 'key_rotate', 'maintenance', ?)""",
                    (
                        row["organization_id"],
                        row["branch_id"],
                        row["customer_id"],
                        new_id,
                        now,
                        target,
                    ),
                )
                retired_photo_ids.append(old_id)
                photos_rotated += 1

            # Re-key active destination verifications and clear stale/revoked ones.
            ver_rows = conn.execute(
                """SELECT organization_id, branch_id, customer_id,
                          destination_type, destination_version, key_id,
                          dest_hmac, revoked_ts
                   FROM customer_contact_verification"""
            ).fetchall()
            for row in ver_rows:
                if row["key_id"] == target:
                    continue
                org_id = str(row["organization_id"])
                branch_id = str(row["branch_id"])
                customer_id = str(row["customer_id"])
                dest_type = str(row["destination_type"])
                dest_version = int(row["destination_version"])
                current = profile_destinations.get(
                    (org_id, branch_id, customer_id), {}
                ).get(dest_type)
                if (
                    row["revoked_ts"] is not None
                    or current is None
                    or current[0] != dest_version
                ):
                    conn.execute(
                        """DELETE FROM customer_contact_verification
                           WHERE customer_id=? AND destination_type=?""",
                        (customer_id, dest_type),
                    )
                    continue
                mac_data = verification_mac_input(
                    org_id, branch_id, customer_id, dest_type, dest_version, current[1]
                )
                if not cipher.verify_mac(
                    mac_data,
                    str(row["dest_hmac"]),
                    purpose=PURPOSE_VERIFICATION,
                    key_id=str(row["key_id"]),
                ):
                    raise DecryptionError("Stored verification MAC mismatch")
                _, new_hmac = cipher.mac_hex(
                    mac_data, purpose=PURPOSE_VERIFICATION, key_id=target
                )
                conn.execute(
                    """UPDATE customer_contact_verification
                       SET key_id=?, dest_hmac=?, updated_ts=?
                       WHERE customer_id=? AND destination_type=?""",
                    (target, new_hmac, now, customer_id, dest_type),
                )
                conn.execute(
                    """INSERT INTO customer_contact_event
                       (organization_id, branch_id, customer_id, ts,
                        destination_type, destination_version, channel,
                        action, actor_kind, actor_id, reason, evidence_ref)
                       VALUES (?, ?, ?, ?, ?, ?, NULL, 'key_rotate', 'system', NULL, 'maintenance', ?)""",
                    (
                        org_id,
                        branch_id,
                        customer_id,
                        now,
                        dest_type,
                        dest_version,
                        target,
                    ),
                )
                verifications_rotated += 1

            # Ephemeral verification challenges under retired keys are invalidated offline.
            conn.execute(
                "DELETE FROM customer_contact_challenge WHERE key_id != ?",
                (target,),
            )

            # Re-key encrypted suppression blind indexes and ciphertext envelopes.
            sup_rows = conn.execute(
                """SELECT id, organization_id, branch_id, destination_type,
                          enc_version, key_id, dest_hmac, nonce, ciphertext
                   FROM customer_contact_suppression"""
            ).fetchall()
            for row in sup_rows:
                if row["key_id"] == target:
                    continue
                sup_id = str(row["id"])
                org_id = str(row["organization_id"])
                branch_scope = str(row["branch_id"]) if row["branch_id"] else ""
                dest_type = str(row["destination_type"])
                envelope = CipherEnvelope(
                    enc_version=int(row["enc_version"]),
                    key_id=str(row["key_id"]),
                    nonce=bytes(row["nonce"]),
                    ciphertext=bytes(row["ciphertext"]),
                )
                decoded = cipher.decrypt_json(
                    envelope,
                    org_id=org_id,
                    branch_id=branch_scope,
                    customer_id=sup_id,
                    record_type="suppression",
                    purpose=PURPOSE_VERIFICATION,
                )
                dest_value = decoded.get("destination")
                if not isinstance(dest_value, str):
                    raise DecryptionError("Corrupt encrypted suppression payload")
                mac_data = suppression_mac_input(org_id, dest_type, dest_value)
                if not cipher.verify_mac(
                    mac_data,
                    str(row["dest_hmac"]),
                    purpose=PURPOSE_VERIFICATION,
                    key_id=str(row["key_id"]),
                ):
                    raise DecryptionError("Stored suppression MAC mismatch")
                _, new_hmac = cipher.mac_hex(
                    mac_data, purpose=PURPOSE_VERIFICATION, key_id=target
                )
                fresh = cipher.encrypt_json(
                    {"destination": dest_value},
                    org_id=org_id,
                    branch_id=branch_scope,
                    customer_id=sup_id,
                    record_type="suppression",
                    purpose=PURPOSE_VERIFICATION,
                    key_id=target,
                )
                conn.execute(
                    """UPDATE customer_contact_suppression
                       SET enc_version=?, key_id=?, dest_hmac=?, nonce=?,
                           ciphertext=?, updated_ts=?
                       WHERE id=?""",
                    (
                        fresh.enc_version,
                        fresh.key_id,
                        new_hmac,
                        fresh.nonce,
                        fresh.ciphertext,
                        now,
                        sup_id,
                    ),
                )
                suppressions_rotated += 1

            # Re-key encrypted Web Push subscriptions and their endpoint HMAC indexes.
            push_rows = conn.execute(
                """SELECT id, organization_id, branch_id, customer_id,
                          enc_version, key_id, endpoint_hmac, nonce, ciphertext
                   FROM customer_push_subscription"""
            ).fetchall()
            for row in push_rows:
                if row["key_id"] == target:
                    continue
                sub_id = str(row["id"])
                org_id = str(row["organization_id"])
                branch_id = str(row["branch_id"])
                customer_id = str(row["customer_id"])
                envelope = CipherEnvelope(
                    enc_version=int(row["enc_version"]),
                    key_id=str(row["key_id"]),
                    nonce=bytes(row["nonce"]),
                    ciphertext=bytes(row["ciphertext"]),
                )
                decoded = cipher.decrypt_json(
                    envelope,
                    org_id=org_id,
                    branch_id=branch_id,
                    customer_id=customer_id,
                    record_type=f"push:{sub_id}",
                    purpose=PURPOSE_PUSH,
                )
                endpoint_val = decoded.get("endpoint")
                if not isinstance(endpoint_val, str) or not endpoint_val:
                    raise DecryptionError("Corrupt encrypted push subscription payload")
                mac_data = push_endpoint_mac_input(org_id, endpoint_val)
                if not cipher.verify_mac(
                    mac_data,
                    str(row["endpoint_hmac"]),
                    purpose=PURPOSE_PUSH,
                    key_id=str(row["key_id"]),
                ):
                    raise DecryptionError("Stored push endpoint MAC mismatch")
                _, new_hmac = cipher.mac_hex(
                    mac_data, purpose=PURPOSE_PUSH, key_id=target
                )
                fresh = cipher.encrypt_json(
                    decoded,
                    org_id=org_id,
                    branch_id=branch_id,
                    customer_id=customer_id,
                    record_type=f"push:{sub_id}",
                    purpose=PURPOSE_PUSH,
                    key_id=target,
                )
                conn.execute(
                    """UPDATE customer_push_subscription
                       SET enc_version=?, key_id=?, endpoint_hmac=?, nonce=?,
                           ciphertext=?, updated_ts=?
                       WHERE id=?""",
                    (
                        fresh.enc_version,
                        fresh.key_id,
                        new_hmac,
                        fresh.nonce,
                        fresh.ciphertext,
                        now,
                        sub_id,
                    ),
                )
                conn.execute(
                    """INSERT INTO customer_push_event
                       (organization_id, branch_id, customer_id, subscription_id, ts,
                        action, actor_kind, actor_id, reason)
                       VALUES (?, ?, ?, ?, ?, 'key_rotate', 'system', NULL, ?)""",
                    (org_id, branch_id, customer_id, sub_id, now, target),
                )
                push_subscriptions_rotated += 1
    except Exception:
        for created_id in created_photo_ids:
            unlink_encrypted_blob(photos_dir, created_id)
        raise

    for old_id in retired_photo_ids:
        unlink_encrypted_blob(photos_dir, old_id)

    return {
        "rotated": rotated,
        "already_current": already_current,
        "total": rotated + already_current,
        "photos_rotated": photos_rotated,
        "photos_already_current": photos_already_current,
        "photos_total": photos_rotated + photos_already_current,
        "verifications_rotated": verifications_rotated,
        "suppressions_rotated": suppressions_rotated,
        "push_subscriptions_rotated": push_subscriptions_rotated,
    }


def retire_key_from_file(keyring_path: Path, database: Path, key_id: str) -> None:
    """Remove a retired key only when inactive and unreferenced in storage."""
    current = load_keyring_file(keyring_path)
    if key_id not in current.keys:
        raise ValueError("Unknown key identifier")
    if key_id == current.active_key_id:
        raise ValueError("Cannot retire the active key")
    with Database(database).transaction() as conn:
        for table in (
            "customer_private_profile",
            "customer_private_photo",
            "customer_contact_verification",
            "customer_contact_challenge",
            "customer_contact_suppression",
            "customer_push_subscription",
        ):
            if conn.execute(
                f"SELECT 1 FROM {table} WHERE key_id=? LIMIT 1",
                (key_id,),
            ).fetchone():
                raise ValueError("Key is still referenced by stored private data")
    keys = {k: v.get_secret_value() for k, v in current.keys.items() if k != key_id}
    payload: dict[str, object] = {
        "active_key_id": current.active_key_id,
        "keys": keys,
    }
    PrivateKeyring.model_validate(payload)
    _atomic_write_json(keyring_path, payload, exclusive=False)
