"""Standards-compliant Web Push adapter (RFC 8291 aes128gcm, RFC 8292 VAPID, RFC 8030).

Uses cryptography (already installed for private profile encryption) and Python
standard library networking (http.client, ssl, socket, json, struct, urllib.parse)
with zero added third-party dependencies. Enforces TLS 1.2+ certificate verification,
pinned-IP anti-SSRF / anti-DNS-rebinding dialing, zero redirects, live-reloadable
VAPID key files, lock-screen-safe neutral payloads, and strict 404/410 subscription
expiration handling.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import os
import re
import socket
import ssl
import struct
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import ValidationError

from .contact_preferences import ExternalChannel
from .models import (
    ChannelMaturity,
    PushCredentials,
    PushSettings,
    Settings,
    decode_base64url,
    decode_vapid_private_key,
    decode_vapid_public_key,
    encode_base64url,
)
from .push_subscriptions import (
    MAX_CREDENTIALS_BYTES,
    is_loopback_host,
    validate_p256dh_key,
    validate_push_endpoint,
)
from .reward_notices import (
    DispatchMessage,
    TransportResult,
)

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 16_384
MAX_WEBPUSH_BODY_BYTES = 4096
DEFAULT_RECORD_SIZE = 4096
RFC8292_MAX_EXP_SECONDS = 86_400

_HEADER_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f]")
_TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_RETRY_AFTER_INT_RE = re.compile(r"^[0-9]{1,5}$")


class PushCredentialsError(RuntimeError):
    """Raised when external VAPID credentials are missing, unreadable, or invalid."""


class PushCryptoError(ValueError):
    """Raised when RFC 8291 encryption/decryption or RFC 8292 VAPID signing fails."""


@dataclass(frozen=True)
class _HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    truncated: bool


@dataclass(frozen=True)
class _PushTarget:
    subscription_id: str
    endpoint: str
    p256dh: str
    auth: str


def now() -> int:
    """Return current Unix timestamp in seconds."""
    return int(time.time())


# ---------------------------------------------------------------------------
# VAPID keypair custody (0600 atomic files, zero restart rotation)
# ---------------------------------------------------------------------------


def generate_vapid_keypair() -> tuple[str, str]:
    """Generate a fresh SECP256R1 VAPID keypair as unpadded base64url (d, pub)."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    d_bytes = private_key.private_numbers().private_value.to_bytes(32, "big")
    pub_bytes = private_key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return encode_base64url(d_bytes), encode_base64url(pub_bytes)


def write_push_credentials_file(
    path: Path,
    *,
    credential_id: str = "v1",
    private_key_d: str | None = None,
    public_key: str | None = None,
    force: bool = False,
) -> tuple[str, str]:
    """Atomically persist a validated VAPID keypair JSON file with 0600 permissions."""
    if not force and path.exists():
        raise FileExistsError("Push credentials file already exists")
    if private_key_d is None and public_key is None:
        private_key_d, public_key = generate_vapid_keypair()
    elif private_key_d is not None and public_key is None:
        priv = decode_vapid_private_key(private_key_d)
        pub_bytes = priv.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        public_key = encode_base64url(pub_bytes)
    elif private_key_d is None:
        raise ValueError("private_key_d is required when public_key is supplied")

    assert private_key_d is not None and public_key is not None
    creds = PushCredentials.model_validate(
        {
            "credential_id": credential_id,
            "private_key_d": private_key_d,
            "public_key": public_key,
        }
    )
    payload = {
        "credential_id": creds.credential_id,
        "private_key_d": creds.private_key_d.get_secret_value(),
        "public_key": creds.public_key,
    }
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not force:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return creds.credential_id, creds.public_key

    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".vapid-", suffix=".tmp", delete=False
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
    return creds.credential_id, creds.public_key


def load_push_credentials_file(
    path: Path, *, session_secret: bytes | None = None
) -> PushCredentials:
    """Load and validate an external VAPID credentials file on demand."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise PushCredentialsError("Push credentials file unreadable") from exc
    if not raw or len(raw) > MAX_CREDENTIALS_BYTES:
        raise PushCredentialsError("Push credentials file size invalid")
    try:
        creds = PushCredentials.model_validate_json(raw)
    except ValidationError as exc:
        raise PushCredentialsError("Push credentials file invalid") from exc
    if session_secret is not None and hmac.compare_digest(
        creds.private_key_d.get_secret_value().encode("utf-8"),
        session_secret,
    ):
        raise PushCredentialsError("Push VAPID key cannot reuse session secret")
    return creds


def validate_push_config(settings: Settings) -> dict[str, object]:
    """Validate Settings.push and external VAPID credentials offline without network I/O."""
    push_cfg = settings.push
    if push_cfg is None:
        return {
            "configured": False,
            "enabled": False,
            "maturity": "implemented",
        }
    session_secret = settings.secret.get_secret_value().encode("utf-8")
    creds = load_push_credentials_file(
        push_cfg.credentials_file, session_secret=session_secret
    )
    pub_bytes = decode_vapid_public_key(creds.public_key)
    fingerprint = hashlib.sha256(pub_bytes).hexdigest()[:16]
    return {
        "configured": True,
        "enabled": push_cfg.enabled,
        "maturity": push_cfg.maturity,
        "provider_name": push_cfg.provider_name,
        "subject": push_cfg.subject,
        "credential_id": creds.credential_id,
        "public_key_sha256_prefix": fingerprint,
        "default_ttl_seconds": push_cfg.default_ttl_seconds,
        "vapid_ttl_seconds": push_cfg.vapid_ttl_seconds,
        "urgency": push_cfg.urgency,
        "allowed_endpoint_hosts": list(push_cfg.allowed_endpoint_hosts),
        "ca_file_configured": push_cfg.ca_file is not None,
    }


# ---------------------------------------------------------------------------
# RFC 8291 Message Encryption (aes128gcm)
# ---------------------------------------------------------------------------


def encrypt_webpush_aes128gcm(
    plaintext: bytes,
    *,
    ua_public_bytes: bytes,
    auth_secret: bytes,
    as_private_key: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
    record_size: int = DEFAULT_RECORD_SIZE,
) -> bytes:
    """Encrypt a Web Push payload strictly according to RFC 8291 (aes128gcm)."""
    if len(ua_public_bytes) != 65 or ua_public_bytes[0] != 0x04:
        raise PushCryptoError(
            "Subscriber public key must be 65-byte uncompressed P-256"
        )
    if len(auth_secret) != 16:
        raise PushCryptoError("Subscriber auth secret must be 16 bytes")
    if record_size < 18:
        raise PushCryptoError("Record size too small for aes128gcm")
    try:
        ua_public_key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), ua_public_bytes
        )
    except ValueError as exc:
        raise PushCryptoError("Invalid subscriber P-256 public key") from exc

    ephemeral = (
        as_private_key
        if as_private_key is not None
        else ec.generate_private_key(ec.SECP256R1())
    )
    as_public_bytes = ephemeral.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    ecdh_secret = ephemeral.exchange(ec.ECDH(), ua_public_key)

    key_info = b"WebPush: info\x00" + ua_public_bytes + as_public_bytes
    ikm = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=auth_secret,
        info=key_info,
    ).derive(ecdh_secret)

    salt_bytes = salt if salt is not None else os.urandom(16)
    if len(salt_bytes) != 16:
        raise PushCryptoError("Salt must be 16 bytes")

    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=salt_bytes,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(ikm)
    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=salt_bytes,
        info=b"Content-Encoding: nonce\x00",
    ).derive(ikm)

    padded_record = plaintext + b"\x02"
    if len(padded_record) + 16 > record_size:
        raise PushCryptoError("Plaintext exceeds single aes128gcm record capacity")

    ciphertext = AESGCM(cek).encrypt(nonce, padded_record, b"")
    header = (
        salt_bytes
        + struct.pack("!IB", record_size, len(as_public_bytes))
        + as_public_bytes
    )
    body = header + ciphertext
    if len(body) > MAX_WEBPUSH_BODY_BYTES:
        raise PushCryptoError(
            "Encrypted Web Push body exceeds 4096-byte RFC 8030 floor"
        )
    return body


def decrypt_webpush_aes128gcm(
    body: bytes,
    *,
    ua_private_key: ec.EllipticCurvePrivateKey,
    auth_secret: bytes,
) -> bytes:
    """Decrypt a single-record RFC 8291 aes128gcm payload (for contract verification)."""
    if len(auth_secret) != 16:
        raise PushCryptoError("Subscriber auth secret must be 16 bytes")
    if len(body) < 21:
        raise PushCryptoError("Truncated aes128gcm header")
    salt = body[:16]
    record_size, key_id_len = struct.unpack("!IB", body[16:21])
    if key_id_len != 65 or len(body) < 21 + key_id_len + 17:
        raise PushCryptoError("Invalid aes128gcm keyid header")
    as_public_bytes = body[21 : 21 + key_id_len]
    ciphertext = body[21 + key_id_len :]
    if len(ciphertext) > record_size:
        raise PushCryptoError("Ciphertext record exceeds declared record size")
    try:
        as_public_key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), as_public_bytes
        )
    except ValueError as exc:
        raise PushCryptoError("Invalid sender ephemeral P-256 key") from exc
    ua_public_bytes = ua_private_key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    ecdh_secret = ua_private_key.exchange(ec.ECDH(), as_public_key)
    key_info = b"WebPush: info\x00" + ua_public_bytes + as_public_bytes
    ikm = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=auth_secret,
        info=key_info,
    ).derive(ecdh_secret)
    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(ikm)
    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(ikm)
    try:
        padded = AESGCM(cek).decrypt(nonce, ciphertext, b"")
    except InvalidTag as exc:
        raise PushCryptoError("aes128gcm authentication tag invalid") from exc
    idx = len(padded) - 1
    while idx >= 0 and padded[idx] == 0x00:
        idx -= 1
    if idx < 0 or padded[idx] != 0x02:
        raise PushCryptoError("Invalid aes128gcm final record padding delimiter")
    return padded[:idx]


# ---------------------------------------------------------------------------
# RFC 8292 VAPID ES256 JWT Authentication
# ---------------------------------------------------------------------------


def _endpoint_audience(endpoint: str) -> str:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.hostname:
        raise PushCryptoError("Invalid push endpoint for VAPID audience")
    host = parsed.hostname.rstrip(".").lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = parsed.port
    if port is not None and port != 443:
        return f"https://{host}:{port}"
    return f"https://{host}"


def build_vapid_authorization_header(
    *,
    audience: str,
    subject: str,
    credentials: PushCredentials,
    now_ts: int | None = None,
    ttl_seconds: int = 43200,
) -> str:
    """Construct an RFC 8292 'vapid t=<JWT>, k=<pub>' ES256 Authorization header."""
    if not (60 <= ttl_seconds < RFC8292_MAX_EXP_SECONDS):
        raise PushCryptoError("VAPID JWT lifetime must be less than 24 hours")
    stamp = now() if now_ts is None else now_ts
    header_json = json.dumps(
        {"typ": "JWT", "alg": "ES256"}, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")
    claims_json = json.dumps(
        {"aud": audience, "exp": stamp + ttl_seconds, "sub": subject},
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    h_b64 = encode_base64url(header_json)
    p_b64 = encode_base64url(claims_json)
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    private_key = decode_vapid_private_key(credentials.private_key_d.get_secret_value())
    der_sig = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r_val, s_val = utils.decode_dss_signature(der_sig)
    raw_sig = r_val.to_bytes(32, "big") + s_val.to_bytes(32, "big")
    sig_b64 = encode_base64url(raw_sig)
    return f"vapid t={h_b64}.{p_b64}.{sig_b64}, k={credentials.public_key}"


def verify_vapid_authorization_header(
    header_value: str,
    *,
    expected_audience: str,
    expected_public_key: str | None = None,
    now_ts: int | None = None,
) -> dict[str, object]:
    """Verify an RFC 8292 Authorization: vapid t=..., k=... header and return claims."""
    if not header_value.startswith("vapid "):
        raise PushCryptoError("Missing vapid auth scheme")
    params: dict[str, str] = {}
    for part in header_value[6:].split(","):
        piece = part.strip()
        if "=" not in piece:
            raise PushCryptoError("Malformed vapid auth parameter")
        k, v = piece.split("=", 1)
        params[k.strip()] = v.strip()
    token = params.get("t", "")
    pub_b64 = params.get("k", "")
    if not token or not pub_b64:
        raise PushCryptoError("Missing vapid t or k parameter")
    if expected_public_key is not None and not hmac.compare_digest(
        pub_b64, expected_public_key
    ):
        raise PushCryptoError("VAPID public key mismatch")
    pub_bytes = decode_vapid_public_key(pub_b64)
    pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub_bytes)
    parts = token.split(".")
    if len(parts) != 3:
        raise PushCryptoError("Malformed VAPID JWT")
    h_b64, p_b64, sig_b64 = parts
    try:
        header = json.loads(decode_base64url(h_b64, max_len=256).decode("utf-8"))
        claims = json.loads(decode_base64url(p_b64, max_len=1024).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PushCryptoError("Invalid VAPID JWT encoding") from exc
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise PushCryptoError("Invalid VAPID JWT structure")
    if header.get("alg") != "ES256" or header.get("typ") != "JWT":
        raise PushCryptoError("Unsupported VAPID JWT header")
    raw_sig = decode_base64url(sig_b64, max_len=128)
    if len(raw_sig) != 64:
        raise PushCryptoError("Invalid ES256 signature length")
    r_val = int.from_bytes(raw_sig[:32], "big")
    s_val = int.from_bytes(raw_sig[32:], "big")
    der_sig = utils.encode_dss_signature(r_val, s_val)
    try:
        pub_key.verify(
            der_sig, f"{h_b64}.{p_b64}".encode("ascii"), ec.ECDSA(hashes.SHA256())
        )
    except InvalidSignature as exc:
        raise PushCryptoError("Invalid VAPID ES256 signature") from exc

    stamp = now() if now_ts is None else now_ts
    aud = claims.get("aud")
    exp = claims.get("exp")
    sub = claims.get("sub")
    if aud != expected_audience:
        raise PushCryptoError("VAPID aud mismatch")
    if (
        not isinstance(exp, int)
        or exp <= stamp
        or exp > stamp + RFC8292_MAX_EXP_SECONDS
    ):
        raise PushCryptoError("VAPID exp invalid or exceeds 24 hours")
    if not isinstance(sub, str) or not (
        sub.startswith("mailto:") or sub.startswith("https://")
    ):
        raise PushCryptoError("Invalid VAPID sub claim")
    return claims


# ---------------------------------------------------------------------------
# Lock-screen-safe payload & SSRF-hardened pinned-IP HTTPS sender
# ---------------------------------------------------------------------------


def build_push_payload(message: DispatchMessage) -> bytes:
    """Build a minimal, lock-screen-safe JSON payload with zero prize/PII/code details."""
    org = (
        " ".join(_HEADER_UNSAFE_RE.sub(" ", message.organization_name).split()).strip()
        or "store"
    )
    if message.language == "en":
        title = f"Update from {org}"
        body = f"You have an update from {org}. Open your portal or visit the store."
    else:
        title = f"Novedad de {org}"
        body = (
            f"Tenés una novedad de {org}. "
            "Consultá tu portal habitual o acercate al local."
        )
    tag = f"reward-{message.notice_id[:16]}"
    payload = {
        "version": 1,
        "title": title[:120],
        "body": body[:240],
        "tag": tag,
        "url": "/",
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def _build_ssl_context(ca_file: Path | None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(
        cafile=str(ca_file) if ca_file is not None else None
    )
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def _is_public_unicast_ip(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _resolve_pinned_address(
    host: str, port: int, *, allow_loopback: bool
) -> tuple[str, int]:
    """Resolve host and verify every returned IP obeys SSRF boundaries before dialing."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise OSError("Push endpoint DNS returned no addresses")
    chosen_ip: str | None = None
    for family, _socktype, _proto, _canonname, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        if allow_loopback:
            try:
                if not ipaddress.ip_address(ip_str).is_loopback:
                    raise ValueError("Non-loopback IP rejected in locally_tested mode")
            except ValueError as exc:
                raise ValueError("Invalid loopback resolution") from exc
        else:
            if not _is_public_unicast_ip(ip_str):
                raise ValueError("Resolved non-public IP rejected for SSRF protection")
        if chosen_ip is None:
            chosen_ip = ip_str
    if chosen_ip is None:
        raise OSError("No usable IP address resolved for push endpoint")
    return chosen_ip, port


class _PinnedHttpsConnection(http.client.HTTPSConnection):
    """Dial a pre-validated IP address while preserving strict TLS SNI/hostname verification."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        pinned_ip: str,
        timeout: int,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host=host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip
        self._ssl_context = context

    def connect(self) -> None:
        raw_sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        try:
            self.sock = self._ssl_context.wrap_socket(
                raw_sock, server_hostname=self.host
            )
        except Exception:
            raw_sock.close()
            raise


def _parse_retry_after(raw: str | None) -> int | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if _RETRY_AFTER_INT_RE.fullmatch(cleaned):
        return max(30, min(7200, int(cleaned)))
    return None


def _extract_provider_ref(
    headers: dict[str, str], endpoint: str, notice_id: str
) -> str:
    location = headers.get("location", "").strip()
    if location:
        parsed = urlparse(location)
        tail = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        if _SAFE_REF_RE.fullmatch(tail):
            return f"push:{tail[:96]}"
    digest = hashlib.sha256(f"{notice_id}:{endpoint}".encode()).hexdigest()[:24]
    return f"push:{digest}"


def _send_single_push(
    push_cfg: PushSettings,
    *,
    target: _PushTarget,
    payload_bytes: bytes,
    notice_id: str,
    credentials: PushCredentials,
    now_ts: int,
) -> tuple[
    Literal[
        "provider_accepted",
        "transient_failed",
        "permanent_rejected",
        "unknown_outcome",
    ],
    str,
    str | None,
    int | None,
    int | None,
    bool,
]:
    """Send one encrypted RFC 8291 + VAPID RFC 8292 push request over pinned TLS 1.2+.

    Returns (outcome, reason, provider_ref, http_status, retry_after, subscription_expired).
    """
    try:
        endpoint = validate_push_endpoint(target.endpoint, push_settings=push_cfg)
    except ValueError:
        return (
            "permanent_rejected",
            "push_endpoint_rejected",
            None,
            None,
            None,
            False,
        )

    parsed = urlparse(endpoint)
    assert parsed.hostname is not None
    host = parsed.hostname.rstrip(".").lower()
    port = parsed.port or 443
    loopback = is_loopback_host(host)
    if push_cfg.maturity == "implemented":
        return ("permanent_rejected", "channel_not_tested", None, None, None, False)
    if push_cfg.maturity == "locally_tested" and not loopback:
        return (
            "permanent_rejected",
            "live_egress_not_certified",
            None,
            None,
            None,
            False,
        )
    if push_cfg.maturity in ("provider_tested", "live_enabled") and loopback:
        return (
            "permanent_rejected",
            "push_loopback_disallowed",
            None,
            None,
            None,
            False,
        )

    try:
        ua_pub = decode_base64url(validate_p256dh_key(target.p256dh), max_len=128)
        auth_secret = decode_base64url(target.auth, max_len=64)
        encrypted_body = encrypt_webpush_aes128gcm(
            payload_bytes,
            ua_public_bytes=ua_pub,
            auth_secret=auth_secret,
        )
        audience = _endpoint_audience(endpoint)
        auth_header = build_vapid_authorization_header(
            audience=audience,
            subject=push_cfg.subject,
            credentials=credentials,
            now_ts=now_ts,
            ttl_seconds=push_cfg.vapid_ttl_seconds,
        )
    except (ValueError, PushCryptoError):
        return (
            "permanent_rejected",
            "push_subscription_key_invalid",
            None,
            None,
            None,
            True,
        )

    try:
        pinned_ip, pinned_port = _resolve_pinned_address(
            host,
            port,
            allow_loopback=(push_cfg.maturity == "locally_tested" and loopback),
        )
    except ValueError:
        return (
            "permanent_rejected",
            "push_ssrf_blocked",
            None,
            None,
            None,
            False,
        )
    except OSError:
        return (
            "transient_failed",
            "push_dns_error",
            None,
            None,
            None,
            False,
        )

    request_path = parsed.path or "/"
    if parsed.query:
        request_path = f"{request_path}?{parsed.query}"
    topic = notice_id[:32]
    headers: dict[str, str] = {
        "Content-Type": "application/octet-stream",
        "Content-Encoding": "aes128gcm",
        "Content-Length": str(len(encrypted_body)),
        "TTL": str(push_cfg.default_ttl_seconds),
        "Urgency": push_cfg.urgency,
        "Authorization": auth_header,
        "User-Agent": "commercial-webpush/1.0",
    }
    if _TOPIC_RE.fullmatch(topic):
        headers["Topic"] = topic

    try:
        ssl_ctx = _build_ssl_context(push_cfg.ca_file)
    except (OSError, ssl.SSLError):
        return (
            "transient_failed",
            "push_tls_config_error",
            None,
            None,
            None,
            False,
        )

    conn = _PinnedHttpsConnection(
        host=host,
        port=pinned_port,
        pinned_ip=pinned_ip,
        timeout=push_cfg.timeout_seconds,
        context=ssl_ctx,
    )
    body_sent = False
    try:
        conn.connect()
        conn.putrequest("POST", request_path)
        for h_name, h_val in headers.items():
            conn.putheader(h_name, h_val)
        conn.endheaders()
        conn.send(encrypted_body)
        body_sent = True
        raw_resp = conn.getresponse()
        resp_headers = {k.lower(): v for k, v in raw_resp.getheaders()}
        raw_body = raw_resp.read(MAX_RESPONSE_BYTES + 1)
        truncated = len(raw_body) > MAX_RESPONSE_BYTES
        resp = _HttpResponse(
            status=int(raw_resp.status),
            headers=resp_headers,
            body=raw_body[:MAX_RESPONSE_BYTES],
            truncated=truncated,
        )
    except ssl.SSLError:
        return (
            "transient_failed",
            "push_tls_error",
            None,
            None,
            None,
            False,
        )
    except (TimeoutError, http.client.HTTPException, OSError):
        if body_sent:
            return (
                "unknown_outcome",
                "push_response_ambiguous",
                None,
                None,
                None,
                False,
            )
        return (
            "transient_failed",
            "push_connection_error",
            None,
            None,
            None,
            False,
        )
    finally:
        try:
            conn.close()
        except OSError:
            pass

    if 300 <= resp.status < 400:
        return (
            "transient_failed",
            "push_redirect_rejected",
            None,
            resp.status,
            None,
            False,
        )
    if 200 <= resp.status < 300:
        ref = _extract_provider_ref(resp.headers, endpoint, notice_id)
        return (
            "provider_accepted",
            "push_accepted",
            ref,
            resp.status,
            None,
            False,
        )
    if resp.status in (404, 410):
        return (
            "permanent_rejected",
            "push_subscription_expired",
            None,
            resp.status,
            None,
            True,
        )
    retry_after = _parse_retry_after(resp.headers.get("retry-after"))
    if resp.status == 429:
        return (
            "transient_failed",
            "push_rate_limited",
            None,
            resp.status,
            retry_after,
            False,
        )
    if resp.status in (401, 403):
        return (
            "transient_failed",
            "push_vapid_rejected",
            None,
            resp.status,
            None,
            False,
        )
    if resp.status == 413:
        return (
            "permanent_rejected",
            "push_payload_too_large",
            None,
            resp.status,
            None,
            False,
        )
    if resp.status == 408 or resp.status >= 500:
        return (
            "transient_failed",
            f"push_http_{resp.status}",
            None,
            resp.status,
            retry_after,
            False,
        )
    return (
        "permanent_rejected",
        f"push_http_{resp.status}",
        None,
        resp.status,
        None,
        False,
    )


def _parse_targets(destination: str) -> list[_PushTarget]:
    try:
        parsed = json.loads(destination)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    targets: list[_PushTarget] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        sub_id = entry.get("id")
        endpoint = entry.get("endpoint")
        p256dh = entry.get("p256dh")
        auth = entry.get("auth")
        if (
            isinstance(sub_id, str)
            and len(sub_id) == 32
            and isinstance(endpoint, str)
            and isinstance(p256dh, str)
            and isinstance(auth, str)
        ):
            targets.append(
                _PushTarget(
                    subscription_id=sub_id,
                    endpoint=endpoint,
                    p256dh=p256dh,
                    auth=auth,
                )
            )
    return targets


class PushNoticeTransport:
    """Standards-compliant Web Push NoticeTransport for reward notices."""

    def __init__(
        self,
        push_settings: PushSettings,
        *,
        session_secret: bytes | None = None,
    ) -> None:
        self._push = push_settings
        self._session_secret = session_secret
        self.name: str = push_settings.provider_name
        self.maturity: ChannelMaturity = push_settings.maturity

    def send(self, message: DispatchMessage) -> TransportResult:
        """Deliver one encrypted neutral Web Push notification to linked devices."""
        if message.channel != "push":
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="channel_mismatch",
            )
        if message.rehearsal:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="rehearsal_guard",
            )
        if self._push.maturity == "implemented":
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="channel_not_tested",
            )
        targets = _parse_targets(message.destination)
        if not targets:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="push_not_subscribed",
            )
        try:
            credentials = load_push_credentials_file(
                self._push.credentials_file,
                session_secret=self._session_secret,
            )
        except PushCredentialsError:
            logger.warning(
                "Web Push send blocked because VAPID credentials are unavailable"
            )
            return TransportResult(
                outcome="transient_failed",
                provider_name=self.name,
                reason="push_credentials_unavailable",
            )

        payload_bytes = build_push_payload(message)
        stamp = now()
        accepted_ids: list[str] = []
        expired_ids: list[str] = []
        first_accepted_ref: str | None = None
        first_accepted_status: int | None = None
        unknown_reason: str | None = None
        transient_reason: str | None = None
        transient_status: int | None = None
        transient_retry_after: int | None = None
        permanent_reason: str | None = None
        permanent_status: int | None = None

        for target in targets:
            outcome, reason, ref, http_status, retry_after, is_expired = (
                _send_single_push(
                    self._push,
                    target=target,
                    payload_bytes=payload_bytes,
                    notice_id=message.notice_id,
                    credentials=credentials,
                    now_ts=stamp,
                )
            )
            if is_expired:
                expired_ids.append(target.subscription_id)
            if outcome == "provider_accepted":
                accepted_ids.append(target.subscription_id)
                if first_accepted_ref is None:
                    first_accepted_ref = ref
                    first_accepted_status = http_status
            elif outcome == "unknown_outcome" and unknown_reason is None:
                unknown_reason = reason
            elif outcome == "transient_failed":
                if transient_reason is None:
                    transient_reason = reason
                    transient_status = http_status
                if retry_after is not None and (
                    transient_retry_after is None or retry_after > transient_retry_after
                ):
                    transient_retry_after = retry_after
            elif outcome == "permanent_rejected" and permanent_reason is None:
                permanent_reason = reason
                permanent_status = http_status

        if accepted_ids:
            return TransportResult(
                outcome="provider_accepted",
                provider_name=self.name,
                reason="push_accepted",
                provider_ref=first_accepted_ref,
                http_status=first_accepted_status,
                expired_push_subscription_ids=tuple(expired_ids),
                accepted_push_subscription_ids=tuple(accepted_ids),
            )
        if unknown_reason is not None:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=self.name,
                reason=unknown_reason,
                expired_push_subscription_ids=tuple(expired_ids),
            )
        if transient_reason is not None:
            return TransportResult(
                outcome="transient_failed",
                provider_name=self.name,
                reason=transient_reason,
                http_status=transient_status,
                retry_after_seconds=transient_retry_after,
                expired_push_subscription_ids=tuple(expired_ids),
            )
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=self.name,
            reason=permanent_reason or "push_subscription_expired",
            http_status=permanent_status,
            expired_push_subscription_ids=tuple(expired_ids),
        )

    def reconcile(
        self,
        *,
        organization_id: str,
        channel: ExternalChannel,
        idempotency_key: str,
        provider_ref: str | None,
    ) -> TransportResult | None:
        """RFC 8030 Web Push has no outbound delivery-status polling endpoint."""
        return None


def push_transport_from_settings(settings: Settings) -> PushNoticeTransport | None:
    """Build a PushNoticeTransport when Settings.push is configured and enabled."""
    if settings.push is None or not settings.push.enabled:
        return None
    return PushNoticeTransport(
        settings.push,
        session_secret=settings.secret.get_secret_value().encode("utf-8"),
    )
