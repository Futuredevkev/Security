"""Secure stdlib HTTPS TLS SMS adapter for reward notices and OTP verification.

Uses Python standard library modules only (http.client, ssl, urllib.parse,
hmac, hashlib, base64, json) with mandatory TLS 1.2+ certificate verification,
zero automatic redirects, live-reloadable external secret files, exact
GSM-7/UCS-2 segment and cost guardrails, configurable provider contracts
(Twilio Programmable Messaging REST API v2010 and generic HTTPS gateway),
outbound status reconciliation, and signed webhook/STOP verification helpers.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import os
import re
import sqlite3
import ssl
import tempfile
import time
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable
from urllib.parse import urlencode, urlparse

from pydantic import ValidationError

from . import contact_preferences, reward_notices
from .contact_preferences import (
    CHALLENGE_TTL_SECONDS,
    ExternalChannel,
    ProviderSuppressionReason,
    ProviderSuppressionSource,
    VerificationDelivery,
    VerifyChannel,
)
from .models import (
    ChannelMaturity,
    Settings,
    SmsCredentials,
    SmsSettings,
    validate_e164_phone,
)
from .reward_notices import (
    MAX_BATCH_SIZE,
    DispatchMessage,
    TransportResult,
)
from .service import Refusal, Service
from .store import Row

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 65_536
MAX_CALLBACK_BYTES = 65_536
DEFAULT_CALLBACK_SKEW_SECONDS = 300
TWILIO_API_VERSION = "2010-04-01"

# 3GPP TS 23.038 (GSM 03.38) Basic Character Set (1 septet per character).
_GSM7_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ "
    "!\"#¤%&'()*+,-./0123456789:;<=>?¡"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
    "abcdefghijklmnopqrstuvwxyzäöñüà"
)
# 3GPP TS 23.038 Basic Character Set Extension (ESC + char = 2 septets).
_GSM7_EXT = frozenset("\f^{}\\[~]|€")

_GSM7_TRANSLITERATE_MAP: dict[str, str] = {
    "á": "a",
    "í": "i",
    "ó": "o",
    "ú": "u",
    "Á": "A",
    "Í": "I",
    "Ó": "O",
    "Ú": "U",
    "ý": "y",
    "Ý": "Y",
    "ã": "a",
    "õ": "o",
    "Ã": "A",
    "Õ": "O",
    "â": "a",
    "ê": "e",
    "î": "i",
    "ô": "o",
    "û": "u",
    "Â": "A",
    "Ê": "E",
    "Î": "I",
    "Ô": "O",
    "Û": "U",
    "ç": "c",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u00a0": " ",
}

# Verified Twilio Programmable Messaging REST API v2010 error categories.
_TWILIO_OPT_OUT_CODES = frozenset({21610})
_TWILIO_INVALID_NUMBER_CODES = frozenset({21211, 21614, 30005, 30006})
_TWILIO_TRANSIENT_CODES = frozenset({20429, 30001, 30002, 30003})
_TWILIO_SID_RE = re.compile(r"^(?:SM|MM)[0-9a-fA-F]{32}$")
_GENERIC_REF_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_SAFE_CODE_RE = re.compile(r"^[a-z0-9_.-]{1,40}$")
_HEADER_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f]")
_OTP_CODE_RE = re.compile(r"^[0-9]{6}$")

_STOP_KEYWORDS = frozenset(
    {
        "STOP",
        "STOPALL",
        "UNSUBSCRIBE",
        "CANCEL",
        "END",
        "QUIT",
        "BAJA",
        "ALTO",
        "DETENER",
    }
)
_START_KEYWORDS = frozenset({"START", "YES", "UNSTOP", "ALTA"})

SmsEncoding = Literal["gsm7", "ucs2"]


class SmsCredentialsError(RuntimeError):
    """Raised when external SMS credentials are missing, unreadable, or invalid."""


class SmsSegmentLimitError(ValueError):
    """Raised when an outbound SMS exceeds configured character or segment limits."""


@runtime_checkable
class ChannelAwareVerificationSender(Protocol):
    """Optional channel capability check for runtime verification dispatchers."""

    def supports_channel(self, channel: VerifyChannel) -> bool:
        """Return True only when this sender is configured for the given channel."""
        ...

    def __call__(self, delivery: VerificationDelivery) -> None:
        """Attempt out-of-transaction delivery for one verification challenge."""
        ...


@dataclass(frozen=True)
class SmsSegmentAnalysis:
    """Exact SMS encoding, unit count, segment count, and cost estimate."""

    encoding: SmsEncoding
    units: int
    segments: int
    char_count: int
    non_gsm7_count: int
    estimated_cost_minor: int = 0


@dataclass(frozen=True)
class SmsStatusCallback:
    """Sanitized parsed SMS delivery status callback without recipient PII."""

    provider_ref: str
    outcome: Literal["provider_accepted", "delivery_confirmed", "permanent_rejected"]
    reason: str
    record_provider_suppression: (
        tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
    ) = None


@dataclass(frozen=True)
class SmsOptOutCallback:
    """Parsed SMS opt-out (STOP) or carrier re-opt-in (START) notification."""

    action: Literal["stop", "start"]
    normalized_phone: str
    provider_ref: str | None = None


@dataclass(frozen=True)
class _HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    truncated: bool


def _is_loopback_host(host: str) -> bool:
    normalized = host.rstrip(".").lower()
    if normalized in {"localhost", "ip6-localhost", "ip6-loopback"}:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _is_trusted_https_url(url: str | None) -> bool:
    """Allow only public HTTPS origins without credentials, query, or private hosts."""
    if not url or _HEADER_UNSAFE_RE.search(url) or any(ch.isspace() for ch in url):
        return False
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return False
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "ip6-localhost", "ip6-loopback"}:
        return False
    if host.endswith((".local", ".internal", ".lan", ".home", ".arpa")):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return False
    return "." in host


def transliterate_gsm7_safe(text: str) -> str:
    """Map common Latin diacritics and smart punctuation to GSM-7 equivalents."""
    normalized = unicodedata.normalize("NFC", text)
    out: list[str] = []
    for ch in normalized:
        if ch in _GSM7_BASIC or ch in _GSM7_EXT:
            out.append(ch)
        elif ch in _GSM7_TRANSLITERATE_MAP:
            out.append(_GSM7_TRANSLITERATE_MAP[ch])
        else:
            out.append(ch)
    return "".join(out)


def analyze_sms_segments(
    text: str, *, estimated_segment_cost_minor: int = 0
) -> SmsSegmentAnalysis:
    """Compute exact GSM-7 (160/153) or UCS-2 (70/67) SMS segment boundaries."""
    char_count = len(text)
    if char_count == 0:
        return SmsSegmentAnalysis(
            encoding="gsm7",
            units=0,
            segments=0,
            char_count=0,
            non_gsm7_count=0,
            estimated_cost_minor=0,
        )

    non_gsm7_count = sum(
        1 for ch in text if ch not in _GSM7_BASIC and ch not in _GSM7_EXT
    )
    if non_gsm7_count == 0:
        septet_costs = [2 if ch in _GSM7_EXT else 1 for ch in text]
        total_septets = sum(septet_costs)
        if total_septets <= 160:
            segments = 1
        else:
            # Concatenated GSM-7 uses 153 septets per segment and never splits
            # a 2-septet escape sequence across a UDH boundary.
            segments = 1
            used = 0
            for cost in septet_costs:
                if used + cost > 153:
                    segments += 1
                    used = cost
                else:
                    used += cost
        return SmsSegmentAnalysis(
            encoding="gsm7",
            units=total_septets,
            segments=segments,
            char_count=char_count,
            non_gsm7_count=0,
            estimated_cost_minor=segments * estimated_segment_cost_minor,
        )

    # UCS-2 / UTF-16 code units: non-BMP characters occupy 2 code units (surrogate pair)
    # and cannot be split across a 67-unit concatenated segment boundary.
    unit_costs = [2 if ord(ch) > 0xFFFF else 1 for ch in text]
    total_units = sum(unit_costs)
    if total_units <= 70:
        segments = 1
    else:
        segments = 1
        used = 0
        for cost in unit_costs:
            if used + cost > 67:
                segments += 1
                used = cost
            else:
                used += cost
    return SmsSegmentAnalysis(
        encoding="ucs2",
        units=total_units,
        segments=segments,
        char_count=char_count,
        non_gsm7_count=non_gsm7_count,
        estimated_cost_minor=segments * estimated_segment_cost_minor,
    )


def _build_ssl_context(ca_file: Path | None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(
        cafile=str(ca_file) if ca_file is not None else None
    )
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def load_sms_credentials_file(path: Path) -> SmsCredentials:
    """Read and strictly validate a standalone SMS credentials JSON file."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SmsCredentialsError("SMS credentials file unreadable") from exc
    try:
        return SmsCredentials.model_validate_json(raw)
    except ValidationError as exc:
        raise SmsCredentialsError("SMS credentials file invalid") from exc


def write_sms_credentials_file(
    path: Path,
    auth_secret: str,
    *,
    auth_username: str | None = None,
    webhook_secret: str | None = None,
    credential_id: str = "c1",
) -> str:
    """Write or atomically rotate a 0600 standalone SMS credentials JSON file."""
    payload: dict[str, object] = {
        "credential_id": credential_id,
        "auth_username": auth_username,
        "auth_secret": auth_secret,
        "webhook_secret": webhook_secret,
    }
    validated = SmsCredentials.model_validate(payload)
    out: dict[str, object] = {
        "credential_id": validated.credential_id,
        "auth_username": validated.auth_username,
        "auth_secret": validated.auth_secret.get_secret_value(),
        "webhook_secret": (
            validated.webhook_secret.get_secret_value()
            if validated.webhook_secret is not None
            else None
        ),
    }
    encoded = (json.dumps(out, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".sms-creds-", suffix=".tmp", delete=False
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
    return validated.credential_id


def _resolve_credentials(
    sms: SmsSettings, session_secret: bytes | None
) -> SmsCredentials:
    creds = sms.credentials
    if creds is None:
        if sms.credentials_file is None:
            raise SmsCredentialsError("SMS credentials not configured")
        creds = load_sms_credentials_file(sms.credentials_file)
    if session_secret is not None:
        auth_bytes = creds.auth_secret.get_secret_value().encode("utf-8")
        if hmac.compare_digest(auth_bytes, session_secret):
            raise SmsCredentialsError("SMS auth secret cannot reuse session secret")
        if creds.webhook_secret is not None:
            wh_bytes = creds.webhook_secret.get_secret_value().encode("utf-8")
            if hmac.compare_digest(wh_bytes, session_secret):
                raise SmsCredentialsError(
                    "SMS webhook secret cannot reuse session secret"
                )
    return creds


def _resolve_webhook_secret(sms: SmsSettings, creds: SmsCredentials) -> bytes:
    if creds.webhook_secret is not None:
        return creds.webhook_secret.get_secret_value().encode("utf-8")
    if sms.provider == "twilio_v2010" and (
        creds.auth_username is None or creds.auth_username == sms.account_sid
    ):
        return creds.auth_secret.get_secret_value().encode("utf-8")
    raise SmsCredentialsError("Dedicated SMS webhook secret is not configured")


def _clean_single_line(value: str, *, max_len: int = 96) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_len or _HEADER_UNSAFE_RE.search(cleaned):
        raise ValueError("Invalid SMS text field")
    return cleaned


def render_reward_sms(
    message: DispatchMessage, sms: SmsSettings
) -> tuple[str, SmsSegmentAnalysis]:
    """Render a neutral, lock-screen-safe SMS and enforce char and segment limits."""
    validate_e164_phone(message.destination)
    lang = "en" if message.language == "en" else "es-UY"
    safe_portal_url = (
        message.portal_url if _is_trusted_https_url(message.portal_url) else None
    )
    org_name = _clean_single_line(message.organization_name or "store", max_len=64)
    if safe_portal_url is None and message.portal_url is not None:
        # Defense in depth: never send localhost, private LAN IPs, or untrusted URLs.
        _, body = reward_notices._render_neutral_message(
            language=lang,
            organization_name=org_name,
            portal_url=None,
        )
    else:
        body = message.body_text.strip()
        if not body or _HEADER_UNSAFE_RE.search(body):
            _, body = reward_notices._render_neutral_message(
                language=lang,
                organization_name=org_name,
                portal_url=safe_portal_url,
            )

    if sms.gsm7_cost_optimize:
        body = transliterate_gsm7_safe(body)
    analysis = analyze_sms_segments(
        body, estimated_segment_cost_minor=sms.estimated_segment_cost_minor
    )
    if (
        analysis.segments == 0
        or len(body) > sms.max_chars
        or analysis.segments > sms.max_segments
    ):
        raise SmsSegmentLimitError("SMS exceeds configured character or segment limits")
    return body, analysis


def render_verification_sms(
    delivery: VerificationDelivery, sms: SmsSettings
) -> tuple[str, SmsSegmentAnalysis]:
    """Render a single-use phone OTP SMS without links, login power, or prize codes."""
    validate_e164_phone(delivery.destination)
    if not _OTP_CODE_RE.fullmatch(delivery.code):
        raise ValueError("Invalid verification code")
    lang = "en" if delivery.language == "en" else "es-UY"
    minutes = max(1, CHALLENGE_TTL_SECONDS // 60)
    if lang == "en":
        body = (
            f"Verification code: {delivery.code}. Valid {minutes} min. "
            "Only confirms your phone; cannot sign in or redeem prizes."
        )
    else:
        body = (
            f"Código de verificación: {delivery.code}. Válido {minutes} min. "
            "Solo confirma tu teléfono; no inicia sesión ni retira premios."
        )
    if sms.gsm7_cost_optimize:
        body = transliterate_gsm7_safe(body)
    analysis = analyze_sms_segments(
        body, estimated_segment_cost_minor=sms.estimated_segment_cost_minor
    )
    if (
        analysis.segments == 0
        or len(body) > sms.max_chars
        or analysis.segments > sms.max_segments
    ):
        raise SmsSegmentLimitError(
            "Verification SMS exceeds configured character or segment limits"
        )
    return body, analysis


def _parse_retry_after(headers: Mapping[str, str]) -> int | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.isdigit():
        return max(1, min(3600, int(cleaned)))
    return None


def _basic_auth_header(username: str, secret: str) -> str:
    token = base64.b64encode(f"{username}:{secret}".encode()).decode("ascii")
    return f"Basic {token}"


def _parse_base_url(base_url: str) -> tuple[str, int]:
    parsed = urlparse(base_url)
    assert parsed.hostname is not None
    port = parsed.port if parsed.port is not None else 443
    return parsed.hostname, port


def _https_exchange(
    sms: SmsSettings,
    *,
    method: Literal["GET", "POST"],
    path: str,
    headers: Mapping[str, str],
    body: bytes | None = None,
    ssl_ctx: ssl.SSLContext,
) -> tuple[_HttpResponse | None, str | None, bool]:
    """Perform one strict HTTPS TLS 1.2+ call without redirects.

    Returns ``(response, error_reason, request_sent)`` so callers distinguish
    pre-send transport failures from post-send ambiguous outcomes.
    """
    host, port = _parse_base_url(sms.base_url)
    conn = http.client.HTTPSConnection(
        host=host,
        port=port,
        timeout=sms.timeout_seconds,
        context=ssl_ctx,
    )
    request_sent = False
    try:
        conn.connect()
        conn.putrequest(method, path, skip_accept_encoding=True)
        for key, value in headers.items():
            conn.putheader(key, value)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        # Once endheaders writes the request onto the wire, a POST may have
        # reached the SMS gateway even if the response is lost.
        request_sent = True
        conn.endheaders(body)
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        truncated = len(raw) > MAX_RESPONSE_BYTES
        if truncated:
            raw = raw[:MAX_RESPONSE_BYTES]
        lower_headers = {k.lower(): v for k, v in resp.getheaders()}
        return (
            _HttpResponse(
                status=int(resp.status),
                headers=lower_headers,
                body=raw,
                truncated=truncated,
            ),
            None,
            request_sent,
        )
    except ssl.SSLCertVerificationError:
        logger.warning("SMS TLS certificate verification failed")
        return None, "sms_tls_verification_failed", request_sent
    except ssl.SSLError:
        logger.warning("SMS TLS transport error")
        return None, "sms_tls_error", request_sent
    except TimeoutError:
        return (
            None,
            "sms_response_lost" if request_sent else "sms_connect_timeout",
            request_sent,
        )
    except (http.client.HTTPException, ConnectionError, OSError):
        return (
            None,
            "sms_response_lost" if request_sent else "sms_connection_error",
            request_sent,
        )
    finally:
        try:
            conn.close()
        except OSError:
            pass


def _decode_json_object(raw: bytes) -> dict[str, object] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_int_code(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _classify_twilio_error_code(
    code: int | None,
    *,
    trust_invalid_number: bool,
    provider_name: str,
    provider_ref: str | None = None,
    http_status: int | None = None,
    retry_after: int | None = None,
) -> TransportResult:
    """Map documented Twilio error codes without retaining raw provider text."""
    if code in _TWILIO_OPT_OUT_CODES:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=provider_name,
            reason="sms_recipient_opted_out",
            provider_ref=provider_ref,
            http_status=http_status,
            record_provider_suppression=("provider_opt_out", "sms_stop"),
        )
    if code in _TWILIO_TRANSIENT_CODES:
        return TransportResult(
            outcome="transient_failed",
            provider_name=provider_name,
            reason=f"twilio_{code}",
            provider_ref=provider_ref,
            http_status=http_status,
            retry_after_seconds=retry_after,
        )
    if code in _TWILIO_INVALID_NUMBER_CODES:
        suppression: (
            tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
        ) = ("provider_hard_bounce", "hard_bounce") if trust_invalid_number else None
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=provider_name,
            reason=f"twilio_{code}",
            provider_ref=provider_ref,
            http_status=http_status,
            record_provider_suppression=suppression,
        )
    reason = (
        f"twilio_{code}"
        if code is not None
        else (
            f"twilio_http_{http_status}" if http_status is not None else "twilio_error"
        )
    )
    return TransportResult(
        outcome="permanent_rejected",
        provider_name=provider_name,
        reason=reason[:64],
        provider_ref=provider_ref,
        http_status=http_status,
    )


def _classify_twilio_message_payload(
    payload: dict[str, object],
    *,
    sms: SmsSettings,
    http_status: int | None,
    expected_sid: str | None = None,
) -> TransportResult:
    raw_sid = payload.get("sid")
    sid = str(raw_sid).strip() if isinstance(raw_sid, str) else ""
    if not _TWILIO_SID_RE.fullmatch(sid):
        return TransportResult(
            outcome="unknown_outcome",
            provider_name=sms.provider_name,
            reason="twilio_malformed_response",
            http_status=http_status,
        )
    if expected_sid is not None and sid != expected_sid:
        return TransportResult(
            outcome="unknown_outcome",
            provider_name=sms.provider_name,
            reason="twilio_sid_mismatch",
            http_status=http_status,
        )
    resp_acct = payload.get("account_sid")
    if isinstance(resp_acct, str) and sms.account_sid and resp_acct != sms.account_sid:
        return TransportResult(
            outcome="unknown_outcome",
            provider_name=sms.provider_name,
            reason="twilio_account_mismatch",
            http_status=http_status,
        )

    status_val = str(payload.get("status") or "").strip().lower()
    err_code = _parse_int_code(payload.get("error_code"))
    if status_val in {"queued", "accepted", "sending", "sent", "scheduled"}:
        return TransportResult(
            outcome="provider_accepted",
            provider_name=sms.provider_name,
            reason=f"twilio_{status_val}",
            provider_ref=sid,
            http_status=http_status,
        )
    if status_val == "delivered":
        return TransportResult(
            outcome="delivery_confirmed",
            provider_name=sms.provider_name,
            reason="twilio_delivered",
            provider_ref=sid,
            http_status=http_status,
        )
    if status_val in {"failed", "undelivered", "canceled"}:
        classified = _classify_twilio_error_code(
            err_code,
            trust_invalid_number=sms.trust_provider_invalid_number,
            provider_name=sms.provider_name,
            provider_ref=sid,
            http_status=http_status,
        )
        # On an existing Message resource, failed/undelivered/canceled is terminal
        # for that SID (never suppress on transient carrier errors such as 30003).
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=sms.provider_name,
            reason=classified.reason or f"twilio_{status_val}",
            provider_ref=sid,
            http_status=http_status,
            record_provider_suppression=classified.record_provider_suppression,
        )
    return TransportResult(
        outcome="unknown_outcome",
        provider_name=sms.provider_name,
        reason="twilio_unknown_status",
        provider_ref=sid,
        http_status=http_status,
    )


def _sanitize_generic_code(raw: object) -> str | None:
    if raw is None:
        return None
    cleaned = str(raw).strip().lower()
    if _SAFE_CODE_RE.fullmatch(cleaned):
        return cleaned
    return None


def _classify_generic_payload(
    payload: dict[str, object],
    *,
    sms: SmsSettings,
    fallback_ref: str,
    http_status: int | None,
) -> TransportResult:
    raw_ref = payload.get("provider_ref")
    ref = (
        str(raw_ref).strip()
        if isinstance(raw_ref, str) and _GENERIC_REF_RE.fullmatch(raw_ref.strip())
        else fallback_ref
    )
    status_val = str(payload.get("status") or "").strip().lower()
    err_code = _sanitize_generic_code(payload.get("error_code"))

    if status_val in {"accepted", "queued", "sending", "sent"}:
        return TransportResult(
            outcome="provider_accepted",
            provider_name=sms.provider_name,
            reason=f"sms_{status_val}",
            provider_ref=ref,
            http_status=http_status,
        )
    if status_val == "delivered":
        return TransportResult(
            outcome="delivery_confirmed",
            provider_name=sms.provider_name,
            reason="sms_delivered",
            provider_ref=ref,
            http_status=http_status,
        )
    if status_val in {"opted_out", "unsubscribed"} or err_code in {
        "opted_out",
        "sms_stop",
        "unsubscribed",
    }:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=sms.provider_name,
            reason="sms_recipient_opted_out",
            provider_ref=ref,
            http_status=http_status,
            record_provider_suppression=("provider_opt_out", "sms_stop"),
        )
    if status_val in {"rejected", "failed", "undelivered", "invalid_number"}:
        is_invalid = status_val == "invalid_number" or err_code in {
            "invalid_number",
            "landline",
            "unreachable_carrier",
        }
        suppression: (
            tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
        ) = (
            ("provider_hard_bounce", "hard_bounce")
            if (sms.trust_provider_invalid_number and is_invalid)
            else None
        )
        reason = f"sms_{err_code}" if err_code else f"sms_{status_val}"
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=sms.provider_name,
            reason=reason[:64],
            provider_ref=ref,
            http_status=http_status,
            record_provider_suppression=suppression,
        )
    return TransportResult(
        outcome="unknown_outcome",
        provider_name=sms.provider_name,
        reason="sms_unknown_status",
        provider_ref=ref,
        http_status=http_status,
    )


def _check_maturity_and_host(sms: SmsSettings) -> TransportResult | None:
    if sms.maturity == "implemented":
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=sms.provider_name,
            reason="channel_not_tested",
        )
    host, _ = _parse_base_url(sms.base_url)
    if sms.maturity == "locally_tested" and not _is_loopback_host(host):
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=sms.provider_name,
            reason="live_egress_not_certified",
        )
    return None


def _deliver_via_sms(
    sms: SmsSettings,
    *,
    recipient: str,
    body_text: str,
    language: str,
    idempotency_key: str,
    analysis: SmsSegmentAnalysis,
    session_secret: bytes | None,
) -> TransportResult:
    """Execute one TLS-verified HTTPS SMS API request with exact outcome mapping."""
    gate_err = _check_maturity_and_host(sms)
    if gate_err is not None:
        return gate_err

    try:
        creds = _resolve_credentials(sms, session_secret)
    except SmsCredentialsError:
        logger.warning("SMS dispatch skipped (sms_credentials_unavailable)")
        return TransportResult(
            outcome="transient_failed",
            provider_name=sms.provider_name,
            reason="sms_credentials_unavailable",
        )

    try:
        ssl_ctx = _build_ssl_context(sms.ca_file)
    except (OSError, ssl.SSLError):
        logger.warning("SMS dispatch skipped (sms_tls_ca_error)")
        return TransportResult(
            outcome="transient_failed",
            provider_name=sms.provider_name,
            reason="sms_tls_ca_error",
        )

    if sms.provider == "twilio_v2010":
        assert sms.account_sid is not None
        path = f"/{TWILIO_API_VERSION}/Accounts/{sms.account_sid}/Messages.json"
        form_fields: dict[str, str] = {
            "To": recipient,
            "Body": body_text,
        }
        if sms.messaging_service_sid is not None:
            form_fields["MessagingServiceSid"] = sms.messaging_service_sid
        elif sms.from_number is not None:
            form_fields["From"] = sms.from_number
        if sms.status_callback_url is not None:
            form_fields["StatusCallback"] = sms.status_callback_url
        payload_bytes = urlencode(form_fields).encode("utf-8")
        auth_user = creds.auth_username or sms.account_sid
        req_headers = {
            "Authorization": _basic_auth_header(
                auth_user, creds.auth_secret.get_secret_value()
            ),
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": "commercial-reward-sms/1.0",
        }
        resp, err_reason, request_sent = _https_exchange(
            sms,
            method="POST",
            path=path,
            headers=req_headers,
            body=payload_bytes,
            ssl_ctx=ssl_ctx,
        )
        if resp is None:
            if request_sent:
                return TransportResult(
                    outcome="unknown_outcome",
                    provider_name=sms.provider_name,
                    reason="sms_response_lost",
                )
            return TransportResult(
                outcome="transient_failed",
                provider_name=sms.provider_name,
                reason=err_reason or "sms_connection_error",
            )
        retry_after = _parse_retry_after(resp.headers)
        if 200 <= resp.status < 300:
            if resp.truncated:
                return TransportResult(
                    outcome="unknown_outcome",
                    provider_name=sms.provider_name,
                    reason="twilio_response_too_large",
                    http_status=resp.status,
                )
            data = _decode_json_object(resp.body)
            if data is None:
                return TransportResult(
                    outcome="unknown_outcome",
                    provider_name=sms.provider_name,
                    reason="twilio_malformed_response",
                    http_status=resp.status,
                )
            return _classify_twilio_message_payload(
                data, sms=sms, http_status=resp.status
            )
        if resp.status in (401, 403):
            return TransportResult(
                outcome="transient_failed",
                provider_name=sms.provider_name,
                reason="twilio_auth_failed",
                http_status=resp.status,
            )
        if resp.status == 429:
            return TransportResult(
                outcome="transient_failed",
                provider_name=sms.provider_name,
                reason="twilio_rate_limited",
                http_status=resp.status,
                retry_after_seconds=retry_after,
            )
        if resp.status == 408 or resp.status >= 500:
            return TransportResult(
                outcome="transient_failed",
                provider_name=sms.provider_name,
                reason=f"twilio_http_{resp.status}",
                http_status=resp.status,
                retry_after_seconds=retry_after,
            )
        if 300 <= resp.status < 400:
            return TransportResult(
                outcome="transient_failed",
                provider_name=sms.provider_name,
                reason="sms_redirect_rejected",
                http_status=resp.status,
            )
        err_data = _decode_json_object(resp.body) or {}
        err_code = _parse_int_code(err_data.get("code"))
        return _classify_twilio_error_code(
            err_code,
            trust_invalid_number=sms.trust_provider_invalid_number,
            provider_name=sms.provider_name,
            http_status=resp.status,
            retry_after=retry_after,
        )

    # Generic HTTPS SMS gateway contract.
    assert sms.send_path is not None
    client_ref = f"sms:{idempotency_key[:32]}"
    json_payload: dict[str, object] = {
        "to": recipient,
        "body": body_text,
        "language": language,
        "idempotency_key": idempotency_key,
        "client_ref": client_ref,
        "encoding": analysis.encoding,
        "segments": analysis.segments,
    }
    if sms.from_number is not None:
        json_payload["from"] = sms.from_number
    if sms.status_callback_url is not None:
        json_payload["status_callback_url"] = sms.status_callback_url
    payload_bytes = json.dumps(
        json_payload, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    auth_header = (
        _basic_auth_header(creds.auth_username, creds.auth_secret.get_secret_value())
        if creds.auth_username is not None
        else f"Bearer {creds.auth_secret.get_secret_value()}"
    )
    req_headers = {
        "Authorization": auth_header,
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "Idempotency-Key": idempotency_key,
        "User-Agent": "commercial-reward-sms/1.0",
    }
    resp, err_reason, request_sent = _https_exchange(
        sms,
        method="POST",
        path=sms.send_path,
        headers=req_headers,
        body=payload_bytes,
        ssl_ctx=ssl_ctx,
    )
    if resp is None:
        if request_sent:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=sms.provider_name,
                reason="sms_response_lost",
                provider_ref=client_ref,
            )
        return TransportResult(
            outcome="transient_failed",
            provider_name=sms.provider_name,
            reason=err_reason or "sms_connection_error",
        )
    retry_after = _parse_retry_after(resp.headers)
    if 200 <= resp.status < 300:
        if resp.truncated:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=sms.provider_name,
                reason="sms_response_too_large",
                provider_ref=client_ref,
                http_status=resp.status,
            )
        data = _decode_json_object(resp.body)
        if data is None:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=sms.provider_name,
                reason="sms_malformed_response",
                provider_ref=client_ref,
                http_status=resp.status,
            )
        return _classify_generic_payload(
            data, sms=sms, fallback_ref=client_ref, http_status=resp.status
        )
    if resp.status in (401, 403):
        return TransportResult(
            outcome="transient_failed",
            provider_name=sms.provider_name,
            reason="sms_auth_failed",
            http_status=resp.status,
        )
    if resp.status == 429:
        return TransportResult(
            outcome="transient_failed",
            provider_name=sms.provider_name,
            reason="sms_rate_limited",
            http_status=resp.status,
            retry_after_seconds=retry_after,
        )
    if resp.status == 408 or resp.status >= 500:
        return TransportResult(
            outcome="transient_failed",
            provider_name=sms.provider_name,
            reason=f"sms_http_{resp.status}",
            http_status=resp.status,
            retry_after_seconds=retry_after,
        )
    if 300 <= resp.status < 400:
        return TransportResult(
            outcome="transient_failed",
            provider_name=sms.provider_name,
            reason="sms_redirect_rejected",
            http_status=resp.status,
        )
    err_data = _decode_json_object(resp.body) or {}
    generic_err_code = _sanitize_generic_code(err_data.get("error_code"))
    if generic_err_code in {"opted_out", "sms_stop", "unsubscribed"}:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=sms.provider_name,
            reason="sms_recipient_opted_out",
            http_status=resp.status,
            record_provider_suppression=("provider_opt_out", "sms_stop"),
        )
    if generic_err_code in {"invalid_number", "landline", "unreachable_carrier"}:
        suppression: (
            tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
        ) = (
            ("provider_hard_bounce", "hard_bounce")
            if sms.trust_provider_invalid_number
            else None
        )
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=sms.provider_name,
            reason=f"sms_{generic_err_code}"[:64],
            http_status=resp.status,
            record_provider_suppression=suppression,
        )
    return TransportResult(
        outcome="permanent_rejected",
        provider_name=sms.provider_name,
        reason=(
            f"sms_{generic_err_code}" if generic_err_code else f"sms_http_{resp.status}"
        )[:64],
        http_status=resp.status,
    )


class SmsNoticeTransport:
    """NoticeTransport implementation backed by stdlib HTTPS TLS SMS APIs."""

    def __init__(
        self,
        sms: SmsSettings,
        *,
        session_secret: bytes | None = None,
    ) -> None:
        self._sms = sms
        self._session_secret = session_secret
        self.name: str = sms.provider_name
        self.maturity: ChannelMaturity = sms.maturity

    def send(self, message: DispatchMessage) -> TransportResult:
        """Send one authorized non-rehearsal reward SMS strictly outside SQLite locks."""
        if message.channel != "sms":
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
        try:
            recipient = validate_e164_phone(message.destination)
        except ValueError:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="invalid_recipient",
            )
        try:
            body_text, analysis = render_reward_sms(message, self._sms)
        except SmsSegmentLimitError:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="sms_segment_limit_exceeded",
            )
        except ValueError:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="invalid_provider_request",
            )
        lang = "en" if message.language == "en" else "es-UY"
        return _deliver_via_sms(
            self._sms,
            recipient=recipient,
            body_text=body_text,
            language=lang,
            idempotency_key=message.idempotency_key,
            analysis=analysis,
            session_secret=self._session_secret,
        )

    def reconcile(
        self,
        *,
        organization_id: str,
        channel: ExternalChannel,
        idempotency_key: str,
        provider_ref: str | None,
    ) -> TransportResult | None:
        """Poll outbound provider status without opening inbound ports."""
        del organization_id
        if channel != "sms":
            return None
        if _check_maturity_and_host(self._sms) is not None:
            return None
        try:
            creds = _resolve_credentials(self._sms, self._session_secret)
            ssl_ctx = _build_ssl_context(self._sms.ca_file)
        except (SmsCredentialsError, OSError, ssl.SSLError):
            return None

        if self._sms.provider == "twilio_v2010":
            assert self._sms.account_sid is not None
            if not provider_ref or not _TWILIO_SID_RE.fullmatch(provider_ref):
                return None
            path = (
                f"/{TWILIO_API_VERSION}/Accounts/{self._sms.account_sid}"
                f"/Messages/{provider_ref}.json"
            )
            auth_user = creds.auth_username or self._sms.account_sid
            headers = {
                "Authorization": _basic_auth_header(
                    auth_user, creds.auth_secret.get_secret_value()
                ),
                "Accept": "application/json",
                "User-Agent": "commercial-reward-sms/1.0",
            }
            resp, _, _ = _https_exchange(
                self._sms,
                method="GET",
                path=path,
                headers=headers,
                ssl_ctx=ssl_ctx,
            )
            if resp is None or resp.truncated or resp.status != 200:
                return None
            data = _decode_json_object(resp.body)
            if data is None:
                return None
            result = _classify_twilio_message_payload(
                data,
                sms=self._sms,
                http_status=resp.status,
                expected_sid=provider_ref,
            )
            if result.outcome in (
                "provider_accepted",
                "delivery_confirmed",
                "permanent_rejected",
            ):
                return result
            return None

        # Generic HTTPS outbound polling.
        if self._sms.status_path is None:
            return None
        query: dict[str, str] = {"idempotency_key": idempotency_key}
        if provider_ref and _GENERIC_REF_RE.fullmatch(provider_ref):
            query["provider_ref"] = provider_ref
        path = f"{self._sms.status_path}?{urlencode(query)}"
        auth_header = (
            _basic_auth_header(
                creds.auth_username, creds.auth_secret.get_secret_value()
            )
            if creds.auth_username is not None
            else f"Bearer {creds.auth_secret.get_secret_value()}"
        )
        headers = {
            "Authorization": auth_header,
            "Accept": "application/json",
            "User-Agent": "commercial-reward-sms/1.0",
        }
        resp, _, _ = _https_exchange(
            self._sms,
            method="GET",
            path=path,
            headers=headers,
            ssl_ctx=ssl_ctx,
        )
        if resp is None or resp.truncated or resp.status != 200:
            return None
        data = _decode_json_object(resp.body)
        if data is None:
            return None
        fallback_ref = provider_ref or f"sms:{idempotency_key[:32]}"
        result = _classify_generic_payload(
            data, sms=self._sms, fallback_ref=fallback_ref, http_status=resp.status
        )
        if result.outcome in (
            "provider_accepted",
            "delivery_confirmed",
            "permanent_rejected",
        ):
            return result
        return None


class SmsVerificationSender:
    """Channel-aware VerificationSender for portal SMS OTP challenges."""

    def __init__(
        self,
        sms: SmsSettings,
        *,
        session_secret: bytes | None = None,
    ) -> None:
        self._sms = sms
        self._session_secret = session_secret

    def supports_channel(self, channel: VerifyChannel) -> bool:
        """Only advertise SMS OTP delivery when SMS is configured."""
        return channel == "sms"

    def __call__(self, delivery: VerificationDelivery) -> None:
        """Send one phone verification OTP via SMS outside SQLite locks or raise."""
        if delivery.delivery_channel != "sms":
            raise ValueError("Unsupported verification channel")
        recipient = validate_e164_phone(delivery.destination)
        body_text, analysis = render_verification_sms(delivery, self._sms)
        lang = "en" if delivery.language == "en" else "es-UY"
        result = _deliver_via_sms(
            self._sms,
            recipient=recipient,
            body_text=body_text,
            language=lang,
            idempotency_key=f"vc-{delivery.challenge_id}",
            analysis=analysis,
            session_secret=self._session_secret,
        )
        if result.outcome not in ("provider_accepted", "delivery_confirmed"):
            reason = result.reason or "sms_verification_failed"
            logger.warning("SMS verification failed (%s)", reason)
            raise RuntimeError(reason)


def sms_transport_from_settings(settings: Settings) -> SmsNoticeTransport | None:
    """Construct the SMS notice transport when configured in host settings."""
    if settings.sms is None:
        return None
    return SmsNoticeTransport(
        settings.sms,
        session_secret=settings.secret.get_secret_value().encode("utf-8"),
    )


def sms_verification_sender_from_settings(
    settings: Settings,
) -> SmsVerificationSender | None:
    """Construct the SMS OTP sender when configured in host settings."""
    if settings.sms is None:
        return None
    return SmsVerificationSender(
        settings.sms,
        session_secret=settings.secret.get_secret_value().encode("utf-8"),
    )


def poll_accepted_sms_dispatches(
    service: Service,
    *,
    transport: SmsNoticeTransport | None = None,
    now_ts: int | None = None,
    max_batch: int = MAX_BATCH_SIZE,
) -> int:
    """Poll outbound provider status for accepted SMS dispatches without inbound ports."""
    active = transport or sms_transport_from_settings(service.settings)
    if active is None:
        return 0
    with service.store() as store:
        rows = store.conn.execute(
            """SELECT d.id, d.organization_id, d.idempotency_key,
                      d.provider_name, d.provider_ref, n.installation_id
               FROM reward_notice_dispatch d
               JOIN reward_notice n ON n.id=d.notice_id
               WHERE d.channel='sms' AND d.state='provider_accepted'
                 AND d.rehearsal=0 AND d.provider_ref IS NOT NULL
               ORDER BY d.updated_ts ASC LIMIT ?""",
            (max(1, min(max_batch, MAX_BATCH_SIZE)),),
        ).fetchall()
    if not rows:
        return 0
    updates: list[tuple[sqlite3.Row, TransportResult]] = []
    for row in rows:
        polled = active.reconcile(
            organization_id=str(row["organization_id"]),
            channel="sms",
            idempotency_key=str(row["idempotency_key"]),
            provider_ref=str(row["provider_ref"]),
        )
        if polled is not None and polled.outcome in (
            "delivery_confirmed",
            "permanent_rejected",
        ):
            updates.append((row, polled))
    if not updates:
        return 0
    stamp = reward_notices.now() if now_ts is None else now_ts
    applied = 0
    with service.store(write=True) as store:
        for row, polled in updates:
            if polled.outcome not in ("delivery_confirmed", "permanent_rejected"):
                continue
            try:
                res = reward_notices.apply_provider_status_in_tx(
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


def validate_sms_config(settings: Settings) -> Row:
    """Validate SMS configuration, CA bundle, and secret file locally without network I/O."""
    sms = settings.sms
    if sms is None:
        raise ValueError("SMS is not configured")
    creds = _resolve_credentials(
        sms, settings.secret.get_secret_value().encode("utf-8")
    )
    _build_ssl_context(sms.ca_file)
    host, port = _parse_base_url(sms.base_url)
    sender_mode = (
        "messaging_service"
        if sms.messaging_service_sid is not None
        else (
            "e164"
            if sms.from_number and sms.from_number.startswith("+")
            else ("alphanumeric" if sms.from_number else "provider_default")
        )
    )
    return {
        "provider": sms.provider,
        "provider_name": sms.provider_name,
        "maturity": sms.maturity,
        "host": host,
        "port": port,
        "loopback_only": _is_loopback_host(host),
        "sender_mode": sender_mode,
        "credential_id": creds.credential_id,
        "webhook_secret_configured": creds.webhook_secret is not None,
        "status_callback_configured": sms.status_callback_url is not None,
        "outbound_reconcile_supported": (
            sms.provider == "twilio_v2010" or sms.status_path is not None
        ),
        "max_segments": sms.max_segments,
        "max_chars": sms.max_chars,
        "gsm7_cost_optimize": sms.gsm7_cost_optimize,
        "estimated_segment_cost_minor": sms.estimated_segment_cost_minor,
        "cost_currency": sms.cost_currency,
        "trust_provider_invalid_number": sms.trust_provider_invalid_number,
        "timeout_seconds": sms.timeout_seconds,
    }


# ---------------------------------------------------------------------------
# Authenticated optional callback & opt-out helpers (no inbound port opened)
# ---------------------------------------------------------------------------


def verify_twilio_signature(
    url: str,
    params: Mapping[str, str],
    signature: str,
    auth_token: bytes,
) -> bool:
    """Verify Twilio X-Twilio-Signature HMAC-SHA1 in constant time."""
    if not url or not signature or not auth_token:
        return False
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.digest(auth_token, data.encode("utf-8"), hashlib.sha1)
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(
        expected.encode("ascii"), signature.strip().encode("ascii")
    )


def verify_generic_sms_signature(
    timestamp: int,
    raw_body: bytes,
    signature: str,
    webhook_secret: bytes,
    *,
    now_ts: int | None = None,
    max_skew_seconds: int = DEFAULT_CALLBACK_SKEW_SECONDS,
) -> bool:
    """Verify HMAC-SHA256 generic gateway webhook signature with replay window."""
    if not signature or not webhook_secret or len(raw_body) > MAX_CALLBACK_BYTES:
        return False
    stamp = int(time.time()) if now_ts is None else now_ts
    if abs(stamp - timestamp) > max_skew_seconds:
        return False
    cleaned = signature.strip().lower()
    if cleaned.startswith("sha256="):
        cleaned = cleaned[7:]
    signed_payload = f"{timestamp}.".encode("ascii") + raw_body
    expected = hmac.digest(webhook_secret, signed_payload, hashlib.sha256).hex()
    return hmac.compare_digest(expected.encode("ascii"), cleaned.encode("ascii"))


def parse_twilio_status_callback(
    params: Mapping[str, str],
    *,
    expected_account_sid: str,
    trust_invalid_number: bool = False,
) -> SmsStatusCallback:
    """Parse a Twilio status callback without retaining recipient phone numbers."""
    account_sid = (params.get("AccountSid") or "").strip()
    if account_sid != expected_account_sid:
        raise Refusal(403, "account_mismatch")
    sid = (params.get("MessageSid") or params.get("SmsSid") or "").strip()
    if not _TWILIO_SID_RE.fullmatch(sid):
        raise Refusal(422, "invalid_callback")
    status_val = (
        (params.get("MessageStatus") or params.get("SmsStatus") or "").strip().lower()
    )
    err_code = _parse_int_code(params.get("ErrorCode"))

    if status_val in {"queued", "accepted", "sending", "sent"}:
        return SmsStatusCallback(
            provider_ref=sid,
            outcome="provider_accepted",
            reason=f"twilio_{status_val}",
        )
    if status_val == "delivered":
        return SmsStatusCallback(
            provider_ref=sid,
            outcome="delivery_confirmed",
            reason="twilio_delivered",
        )
    if status_val in {"failed", "undelivered", "canceled"}:
        classified = _classify_twilio_error_code(
            err_code,
            trust_invalid_number=trust_invalid_number,
            provider_name="sms",
            provider_ref=sid,
        )
        return SmsStatusCallback(
            provider_ref=sid,
            outcome="permanent_rejected",
            reason=classified.reason or f"twilio_{status_val}",
            record_provider_suppression=classified.record_provider_suppression,
        )
    raise Refusal(422, "invalid_callback")


def parse_twilio_inbound_opt_out(
    params: Mapping[str, str],
    *,
    expected_account_sid: str,
) -> SmsOptOutCallback:
    """Parse a Twilio Advanced Opt-Out or STOP/START inbound SMS webhook."""
    account_sid = (params.get("AccountSid") or "").strip()
    if account_sid != expected_account_sid:
        raise Refusal(403, "account_mismatch")
    raw_from = (params.get("From") or "").strip()
    try:
        normalized_phone = validate_e164_phone(raw_from)
    except ValueError:
        raise Refusal(422, "invalid_callback") from None
    raw_sid = (params.get("MessageSid") or params.get("SmsSid") or "").strip()
    provider_ref = raw_sid if _TWILIO_SID_RE.fullmatch(raw_sid) else None

    opt_out_type = (params.get("OptOutType") or "").strip().upper()
    if opt_out_type == "STOP":
        return SmsOptOutCallback(
            action="stop",
            normalized_phone=normalized_phone,
            provider_ref=provider_ref,
        )
    if opt_out_type == "START":
        return SmsOptOutCallback(
            action="start",
            normalized_phone=normalized_phone,
            provider_ref=provider_ref,
        )
    body_token = (params.get("Body") or "").strip().upper()
    if body_token in _STOP_KEYWORDS:
        return SmsOptOutCallback(
            action="stop",
            normalized_phone=normalized_phone,
            provider_ref=provider_ref,
        )
    if body_token in _START_KEYWORDS:
        return SmsOptOutCallback(
            action="start",
            normalized_phone=normalized_phone,
            provider_ref=provider_ref,
        )
    raise Refusal(422, "unsupported_inbound_message")


def parse_generic_status_callback(
    raw_body: bytes,
    *,
    trust_invalid_number: bool = False,
) -> SmsStatusCallback:
    """Parse a generic HTTPS gateway JSON delivery status callback."""
    if not raw_body or len(raw_body) > MAX_CALLBACK_BYTES:
        raise Refusal(422, "invalid_callback")
    data = _decode_json_object(raw_body)
    if data is None:
        raise Refusal(422, "invalid_callback")
    raw_ref = data.get("provider_ref")
    if not isinstance(raw_ref, str) or not _GENERIC_REF_RE.fullmatch(raw_ref.strip()):
        raise Refusal(422, "invalid_callback")
    ref = raw_ref.strip()
    status_val = str(data.get("status") or "").strip().lower()
    err_code = _sanitize_generic_code(data.get("error_code"))
    if status_val in {"accepted", "queued", "sending", "sent"}:
        return SmsStatusCallback(
            provider_ref=ref, outcome="provider_accepted", reason=f"sms_{status_val}"
        )
    if status_val == "delivered":
        return SmsStatusCallback(
            provider_ref=ref, outcome="delivery_confirmed", reason="sms_delivered"
        )
    if status_val in {"opted_out", "unsubscribed"} or err_code in {
        "opted_out",
        "sms_stop",
        "unsubscribed",
    }:
        return SmsStatusCallback(
            provider_ref=ref,
            outcome="permanent_rejected",
            reason="sms_recipient_opted_out",
            record_provider_suppression=("provider_opt_out", "sms_stop"),
        )
    if status_val in {"rejected", "failed", "undelivered", "invalid_number"}:
        is_invalid = status_val == "invalid_number" or err_code in {
            "invalid_number",
            "landline",
            "unreachable_carrier",
        }
        suppression: (
            tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
        ) = (
            ("provider_hard_bounce", "hard_bounce")
            if (trust_invalid_number and is_invalid)
            else None
        )
        return SmsStatusCallback(
            provider_ref=ref,
            outcome="permanent_rejected",
            reason=(f"sms_{err_code}" if err_code else f"sms_{status_val}")[:64],
            record_provider_suppression=suppression,
        )
    raise Refusal(422, "invalid_callback")


def parse_generic_opt_out_callback(raw_body: bytes) -> SmsOptOutCallback:
    """Parse a generic HTTPS gateway JSON STOP/START opt-out callback."""
    if not raw_body or len(raw_body) > MAX_CALLBACK_BYTES:
        raise Refusal(422, "invalid_callback")
    data = _decode_json_object(raw_body)
    if data is None:
        raise Refusal(422, "invalid_callback")
    raw_phone = data.get("from")
    if not isinstance(raw_phone, str):
        raise Refusal(422, "invalid_callback")
    try:
        normalized_phone = validate_e164_phone(raw_phone)
    except ValueError:
        raise Refusal(422, "invalid_callback") from None
    raw_ref = data.get("provider_ref")
    provider_ref = (
        raw_ref.strip()[:64]
        if isinstance(raw_ref, str) and _GENERIC_REF_RE.fullmatch(raw_ref.strip())
        else None
    )
    action_raw = str(data.get("action") or "").strip().lower()
    if action_raw in {"stop", "opt_out", "unsubscribe"}:
        return SmsOptOutCallback(
            action="stop", normalized_phone=normalized_phone, provider_ref=provider_ref
        )
    if action_raw in {"start", "opt_in", "resubscribe"}:
        return SmsOptOutCallback(
            action="start", normalized_phone=normalized_phone, provider_ref=provider_ref
        )
    raise Refusal(422, "invalid_callback")


def apply_verified_sms_status_callback_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    organization_id: str,
    installation_id: str,
    signature: str,
    callback_ts: int,
    now_ts: int | None = None,
    url: str | None = None,
    form_params: Mapping[str, str] | None = None,
    raw_body: bytes | None = None,
) -> Row:
    """Verify authenticity and replay window, then apply an SMS status callback."""
    sms = settings.sms
    if sms is None:
        raise Refusal(409, "provider_not_configured")
    stamp = reward_notices.now() if now_ts is None else now_ts
    try:
        creds = _resolve_credentials(
            sms, settings.secret.get_secret_value().encode("utf-8")
        )
        webhook_secret = _resolve_webhook_secret(sms, creds)
    except SmsCredentialsError:
        raise Refusal(503, "sms_credentials_unavailable") from None

    if sms.provider == "twilio_v2010":
        assert sms.account_sid is not None
        if url is None or form_params is None:
            raise Refusal(422, "invalid_callback")
        if abs(stamp - callback_ts) > DEFAULT_CALLBACK_SKEW_SECONDS:
            raise Refusal(409, "stale_callback")
        if not verify_twilio_signature(url, form_params, signature, webhook_secret):
            raise Refusal(403, "invalid_signature")
        parsed = parse_twilio_status_callback(
            form_params,
            expected_account_sid=sms.account_sid,
            trust_invalid_number=sms.trust_provider_invalid_number,
        )
    else:
        if raw_body is None:
            raise Refusal(422, "invalid_callback")
        if abs(stamp - callback_ts) > DEFAULT_CALLBACK_SKEW_SECONDS:
            raise Refusal(409, "stale_callback")
        if not verify_generic_sms_signature(
            callback_ts,
            raw_body,
            signature,
            webhook_secret,
            now_ts=stamp,
            max_skew_seconds=DEFAULT_CALLBACK_SKEW_SECONDS,
        ):
            raise Refusal(403, "invalid_signature")
        parsed = parse_generic_status_callback(
            raw_body,
            trust_invalid_number=sms.trust_provider_invalid_number,
        )

    return reward_notices.apply_provider_status_in_tx(
        conn,
        settings,
        organization_id=organization_id,
        installation_id=installation_id,
        provider_name=sms.provider_name,
        provider_ref=parsed.provider_ref,
        outcome=parsed.outcome,
        reason=parsed.reason,
        callback_ts=callback_ts,
        now_ts=stamp,
        record_provider_suppression=parsed.record_provider_suppression,
    )


def apply_verified_sms_opt_out_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    organization_id: str,
    installation_id: str,
    signature: str,
    callback_ts: int,
    now_ts: int | None = None,
    url: str | None = None,
    form_params: Mapping[str, str] | None = None,
    raw_body: bytes | None = None,
) -> Row:
    """Verify and apply a carrier SMS STOP opt-out or START suppression lift."""
    sms = settings.sms
    if sms is None:
        raise Refusal(409, "provider_not_configured")
    stamp = reward_notices.now() if now_ts is None else now_ts
    actual_inst = reward_notices.read_installation_id(conn)
    if actual_inst is None or actual_inst != installation_id:
        raise Refusal(403, "installation_mismatch")
    try:
        creds = _resolve_credentials(
            sms, settings.secret.get_secret_value().encode("utf-8")
        )
        webhook_secret = _resolve_webhook_secret(sms, creds)
    except SmsCredentialsError:
        raise Refusal(503, "sms_credentials_unavailable") from None

    if sms.provider == "twilio_v2010":
        assert sms.account_sid is not None
        if url is None or form_params is None:
            raise Refusal(422, "invalid_callback")
        if abs(stamp - callback_ts) > DEFAULT_CALLBACK_SKEW_SECONDS:
            raise Refusal(409, "stale_callback")
        if not verify_twilio_signature(url, form_params, signature, webhook_secret):
            raise Refusal(403, "invalid_signature")
        parsed = parse_twilio_inbound_opt_out(
            form_params, expected_account_sid=sms.account_sid
        )
    else:
        if raw_body is None:
            raise Refusal(422, "invalid_callback")
        if abs(stamp - callback_ts) > DEFAULT_CALLBACK_SKEW_SECONDS:
            raise Refusal(409, "stale_callback")
        if not verify_generic_sms_signature(
            callback_ts,
            raw_body,
            signature,
            webhook_secret,
            now_ts=stamp,
            max_skew_seconds=DEFAULT_CALLBACK_SKEW_SECONDS,
        ):
            raise Refusal(403, "invalid_signature")
        parsed = parse_generic_opt_out_callback(raw_body)

    if parsed.action == "stop":
        result = contact_preferences.apply_provider_opt_out_by_destination_in_tx(
            conn,
            settings,
            organization_id,
            destination_type="phone",
            normalized_destination=parsed.normalized_phone,
            channel="sms",
            reason="sms_stop",
            provider_ref=parsed.provider_ref,
            ts=stamp,
        )
        return {"action": "stop", **result}

    # Carrier START lifts only prior provider suppression; it NEVER auto-grants consent.
    lifted = contact_preferences.lift_provider_suppression(
        conn,
        settings,
        organization_id,
        destination_type="phone",
        normalized_destination=parsed.normalized_phone,
        channel="sms",
        ts=stamp,
    )
    return {
        "action": "start",
        "channel": "sms",
        "lifted_suppressions": lifted,
        "consent_auto_granted": False,
    }
