"""Authenticated encryption and key rotation for isolated private customer data."""

import base64
import hmac
import json
import os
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
_PURPOSES = frozenset({PURPOSE_PROFILE, PURPOSE_PHOTO, PURPOSE_VERIFICATION})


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


def rotate_database_keys(database: Path, keyring_path: Path) -> dict[str, int]:
    """Re-encrypt all private profile rows to the keyring active_key_id."""
    keyring = load_keyring_file(keyring_path)
    cipher = PrivateCipher.from_keyring(keyring)
    target = cipher.active_key_id
    now = int(time.time())
    rotated = 0
    already_current = 0
    with Database(database).transaction(write=True) as conn:
        rows = conn.execute(
            """SELECT organization_id, branch_id, customer_id, profile_ref,
                      enc_version, key_id, nonce, ciphertext
               FROM customer_private_profile"""
        ).fetchall()
        for row in rows:
            if row["key_id"] == target:
                already_current += 1
                continue
            envelope = CipherEnvelope(
                enc_version=int(row["enc_version"]),
                key_id=str(row["key_id"]),
                nonce=bytes(row["nonce"]),
                ciphertext=bytes(row["ciphertext"]),
            )
            plaintext = cipher.decrypt_bytes(
                envelope,
                org_id=str(row["organization_id"]),
                branch_id=str(row["branch_id"]),
                customer_id=str(row["customer_id"]),
                record_type="profile",
                purpose=PURPOSE_PROFILE,
            )
            fresh = cipher.encrypt_bytes(
                plaintext,
                org_id=str(row["organization_id"]),
                branch_id=str(row["branch_id"]),
                customer_id=str(row["customer_id"]),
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
                    row["organization_id"],
                    row["branch_id"],
                    row["customer_id"],
                ),
            )
            conn.execute(
                """INSERT INTO customer_private_event
                   (organization_id, branch_id, customer_id, profile_ref, ts,
                    actor_kind, actor_id, action, purpose, evidence_ref, fields_mask)
                   VALUES (?, ?, ?, ?, ?, 'system', NULL, 'key_rotate', 'maintenance', ?, NULL)""",
                (
                    row["organization_id"],
                    row["branch_id"],
                    row["customer_id"],
                    row["profile_ref"],
                    now,
                    target,
                ),
            )
            rotated += 1
    return {
        "rotated": rotated,
        "already_current": already_current,
        "total": rotated + already_current,
    }


def retire_key_from_file(keyring_path: Path, database: Path, key_id: str) -> None:
    """Remove a retired key only when inactive and unreferenced in storage."""
    current = load_keyring_file(keyring_path)
    if key_id not in current.keys:
        raise ValueError("Unknown key identifier")
    if key_id == current.active_key_id:
        raise ValueError("Cannot retire the active key")
    with Database(database).transaction() as conn:
        in_use = conn.execute(
            "SELECT 1 FROM customer_private_profile WHERE key_id=? LIMIT 1",
            (key_id,),
        ).fetchone()
    if in_use:
        raise ValueError("Key is still referenced by stored private profiles")
    keys = {k: v.get_secret_value() for k, v in current.keys.items() if k != key_id}
    payload: dict[str, object] = {
        "active_key_id": current.active_key_id,
        "keys": keys,
    }
    PrivateKeyring.model_validate(payload)
    _atomic_write_json(keyring_path, payload, exclusive=False)
