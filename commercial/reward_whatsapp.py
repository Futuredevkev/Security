"""Official Meta WhatsApp Business Cloud API adapter for reward notices and OTPs.

Uses Python standard library modules only (http.client, ssl, hmac, hashlib,
json, urllib.parse) with mandatory TLS 1.2+ certificate verification, zero
automatic redirects, live-reloadable external secret files, strict approved
message templates (never free-form messages or browser automation), verified
Meta Graph API response/error mapping, and X-Hub-Signature-256 webhook
verification for status updates and STOP/START opt-out handling.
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
import sqlite3
import ssl
import tempfile
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable
from urllib.parse import urlparse

from pydantic import ValidationError

from . import contact_preferences, reward_notice_ops, reward_notices
from .contact_preferences import (
    ExternalChannel,
    ProviderSuppressionReason,
    ProviderSuppressionSource,
    VerificationDelivery,
    VerifyChannel,
)
from .models import (
    ChannelMaturity,
    Settings,
    WhatsAppAuthTemplateSpec,
    WhatsAppCredentials,
    WhatsAppNoticePurpose,
    WhatsAppSettings,
    WhatsAppTemplateSpec,
    validate_e164_phone,
)
from .reward_notices import (
    DispatchMessage,
    NoticePurpose,
    TransportResult,
)
from .service import Refusal
from .store import Row

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 65_536
MAX_CALLBACK_BYTES = 65_536
MAX_CREDENTIALS_BYTES = 16_384
DEFAULT_CALLBACK_SKEW_SECONDS = 300

_HEADER_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f]")
_OTP_CODE_RE = re.compile(r"^[0-9]{6}$")
_WAMID_RE = re.compile(r"^wamid\.[A-Za-z0-9_.:/+=-]{8,122}$")
_DIGITS_RE = re.compile(r"^[1-9][0-9]{6,14}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_STATUS_VALUES = frozenset({"sent", "delivered", "read", "failed"})

# Verified Meta WhatsApp Business Cloud API error categories.
_WA_RATE_LIMIT_CODES = frozenset({4, 17, 32, 613, 80007, 130429, 131056})
_WA_AUTH_CODES = frozenset({190, 131005})
_WA_ACCOUNT_TRANSIENT_CODES = frozenset({131031, 131042})
_WA_SERVICE_TRANSIENT_CODES = frozenset({2, 131000, 131016})
_WA_TEMPLATE_PERMANENT_CODES = frozenset(
    {132005, 132007, 132012, 132018, 131008, 131009, 131047, 131051, 131052}
)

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
        "NO MAS",
        "NO MÁS",
        "OPT_OUT",
        "OPTOUT",
        "STOP_PROMOTIONS",
        "STOP_NOTICES",
    }
)
_START_KEYWORDS = frozenset({"START", "UNSTOP", "ALTA", "RESUME", "OPT_IN", "OPTIN"})

WhatsAppWebhookStatus = Literal["sent", "delivered", "read", "failed"]


class WhatsAppCredentialsError(RuntimeError):
    """Raised when external WhatsApp credentials are missing, unreadable, or invalid."""


class WhatsAppTemplateError(ValueError):
    """Raised when an approved WhatsApp template or required parameter is unavailable."""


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
class WhatsAppStatusEvent:
    """Sanitized parsed Meta webhook status update without recipient PII."""

    provider_ref: str
    status: WhatsAppWebhookStatus
    outcome: Literal["provider_accepted", "delivery_confirmed", "permanent_rejected"]
    reason: str
    callback_ts: int
    record_provider_suppression: (
        tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
    ) = None


@dataclass(frozen=True)
class WhatsAppOptOutEvent:
    """Parsed Meta webhook inbound STOP opt-out or START suppression lift."""

    action: Literal["stop", "start"]
    normalized_phone: str
    callback_ts: int
    provider_ref: str | None = None


@dataclass(frozen=True)
class WhatsAppWebhookBatch:
    """Validated batch of status updates and opt-out commands from one Meta webhook."""

    statuses: tuple[WhatsAppStatusEvent, ...]
    opt_outs: tuple[WhatsAppOptOutEvent, ...]
    ignored_messages: int = 0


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


def _sanitize_template_param(raw: str, *, max_len: int = 96) -> str:
    """Normalize text for Meta template parameters (no newlines, tabs, or >4 spaces)."""
    normalized = unicodedata.normalize("NFC", raw)
    cleaned = _HEADER_UNSAFE_RE.sub(" ", normalized)
    collapsed = re.sub(r"\s+", " ", cleaned).strip()
    if not collapsed:
        return "store"
    return collapsed[:max_len]


def _normalize_keyword(raw: str) -> str:
    cleaned = unicodedata.normalize("NFC", raw).strip()
    collapsed = re.sub(r"\s+", " ", cleaned)
    return collapsed.upper()


def _parse_retry_after(raw: str | None) -> int | None:
    if not raw:
        return None
    stripped = raw.strip()
    if not stripped.isdigit():
        return None
    return max(1, min(int(stripped), 3600))


def _locale_candidates(language: str) -> tuple[str, ...]:
    cleaned = language.strip().replace("_", "-")
    candidates: list[str] = []
    if cleaned:
        candidates.append(cleaned)
        if "-" in cleaned:
            base = cleaned.split("-", 1)[0].lower()
            if base and base not in candidates:
                candidates.append(base)
        else:
            lowered = cleaned.lower()
            if lowered not in candidates:
                candidates.append(lowered)
    if "default" not in candidates:
        candidates.append("default")
    return tuple(candidates)


def resolve_reward_template(
    wa: WhatsAppSettings, purpose: NoticePurpose, language: str
) -> WhatsAppTemplateSpec | None:
    """Resolve an explicitly configured Meta reward template by purpose and locale."""
    purpose_key: WhatsAppNoticePurpose = purpose
    locale_map = wa.reward_templates.get(purpose_key)
    if not locale_map:
        return None
    for candidate in _locale_candidates(language):
        spec = locale_map.get(candidate)
        if spec is not None:
            return spec
    return None


def resolve_auth_template(
    wa: WhatsAppSettings, language: str
) -> WhatsAppAuthTemplateSpec | None:
    """Resolve an explicitly configured Meta authentication template by locale."""
    if not wa.auth_templates:
        return None
    for candidate in _locale_candidates(language):
        spec = wa.auth_templates.get(candidate)
        if spec is not None:
            return spec
    return None


def build_reward_template_payload(
    message: DispatchMessage, wa: WhatsAppSettings
) -> tuple[dict[str, object], WhatsAppTemplateSpec]:
    """Build a strict Meta Cloud API template payload without prize secrets or peer PII."""
    recipient = validate_e164_phone(message.destination)
    spec = resolve_reward_template(wa, message.purpose, message.language)
    if spec is None:
        raise WhatsAppTemplateError("whatsapp_template_not_configured")

    org_param = _sanitize_template_param(message.organization_name, max_len=96)
    body_params: list[dict[str, str]] = [{"type": "text", "text": org_param}]
    if spec.include_portal_url_param:
        if not _is_trusted_https_url(message.portal_url):
            raise WhatsAppTemplateError("whatsapp_portal_url_required")
        assert message.portal_url is not None
        body_params.append({"type": "text", "text": message.portal_url})

    payload: dict[str, object] = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient.lstrip("+"),
        "type": "template",
        "template": {
            "name": spec.name,
            "language": {"code": spec.language_code},
            "components": [
                {
                    "type": "body",
                    "parameters": body_params,
                }
            ],
        },
    }
    return payload, spec


def build_auth_template_payload(
    delivery: VerificationDelivery, wa: WhatsAppSettings
) -> tuple[dict[str, object], WhatsAppAuthTemplateSpec]:
    """Build a strict Meta Authentication OTP template payload for phone verification."""
    if delivery.delivery_channel != "whatsapp":
        raise ValueError("Unsupported verification channel")
    if not _OTP_CODE_RE.fullmatch(delivery.code):
        raise ValueError("Invalid verification code format")
    recipient = validate_e164_phone(delivery.destination)
    spec = resolve_auth_template(wa, delivery.language)
    if spec is None:
        raise WhatsAppTemplateError("whatsapp_auth_template_not_configured")

    components: list[dict[str, object]] = [
        {
            "type": "body",
            "parameters": [{"type": "text", "text": delivery.code}],
        }
    ]
    if spec.include_copy_code_button:
        components.append(
            {
                "type": "button",
                "sub_type": "url",
                "index": "0",
                "parameters": [{"type": "text", "text": delivery.code}],
            }
        )

    payload: dict[str, object] = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient.lstrip("+"),
        "type": "template",
        "template": {
            "name": spec.name,
            "language": {"code": spec.language_code},
            "components": components,
        },
    }
    return payload, spec


def write_whatsapp_credentials_file(
    path: Path,
    access_token: str,
    *,
    app_secret: str | None = None,
    credential_id: str = "c1",
) -> str:
    """Atomically write validated WhatsApp Cloud API credentials with 0600 permissions."""
    resolved = path.resolve()
    raw_payload: dict[str, object] = {
        "credential_id": credential_id,
        "access_token": access_token,
        "app_secret": app_secret,
    }
    try:
        creds = WhatsAppCredentials.model_validate(raw_payload)
    except ValidationError as exc:
        raise WhatsAppCredentialsError("Invalid WhatsApp credentials") from exc

    serialized = (
        json.dumps(
            {
                "credential_id": creds.credential_id,
                "access_token": creds.access_token.get_secret_value(),
                "app_secret": (
                    creds.app_secret.get_secret_value()
                    if creds.app_secret is not None
                    else None
                ),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")

    resolved.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(resolved.parent), prefix=".wa-creds-", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        fchmod = getattr(os, "fchmod", None)
        if os.name == "posix" and fchmod is not None:
            fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, resolved)
        if os.name == "posix":
            os.chmod(resolved, 0o600)
    except OSError as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise WhatsAppCredentialsError(
            "Unable to write WhatsApp credentials file"
        ) from exc
    return creds.credential_id


def load_whatsapp_credentials_file(
    path: Path, *, session_secret: bytes | None = None
) -> WhatsAppCredentials:
    """Load and validate an external WhatsApp credentials file cleanly on demand."""
    try:
        stat = path.stat()
        if stat.st_size <= 0 or stat.st_size > MAX_CREDENTIALS_BYTES:
            raise WhatsAppCredentialsError("Invalid WhatsApp credentials file size")
        raw = path.read_bytes()
    except OSError as exc:
        raise WhatsAppCredentialsError("WhatsApp credentials unavailable") from exc
    try:
        creds = WhatsAppCredentials.model_validate_json(raw)
    except ValidationError as exc:
        raise WhatsAppCredentialsError("Invalid WhatsApp credentials file") from exc
    if session_secret is not None:
        token_bytes = creds.access_token.get_secret_value().encode("utf-8")
        if hmac.compare_digest(token_bytes, session_secret):
            raise WhatsAppCredentialsError(
                "WhatsApp access token must differ from session secret"
            )
        if creds.app_secret is not None:
            secret_bytes = creds.app_secret.get_secret_value().encode("utf-8")
            if hmac.compare_digest(secret_bytes, session_secret):
                raise WhatsAppCredentialsError(
                    "WhatsApp app secret must differ from session secret"
                )
    return creds


def _resolve_credentials(
    wa: WhatsAppSettings, session_secret: bytes | None = None
) -> WhatsAppCredentials:
    if wa.credentials_file is not None:
        return load_whatsapp_credentials_file(
            wa.credentials_file, session_secret=session_secret
        )
    if wa.credentials is not None:
        if session_secret is not None:
            token_bytes = wa.credentials.access_token.get_secret_value().encode("utf-8")
            if hmac.compare_digest(token_bytes, session_secret):
                raise WhatsAppCredentialsError(
                    "WhatsApp access token must differ from session secret"
                )
            if wa.credentials.app_secret is not None:
                secret_bytes = wa.credentials.app_secret.get_secret_value().encode(
                    "utf-8"
                )
                if hmac.compare_digest(secret_bytes, session_secret):
                    raise WhatsAppCredentialsError(
                        "WhatsApp app secret must differ from session secret"
                    )
        return wa.credentials
    raise WhatsAppCredentialsError("WhatsApp credentials not configured")


def _build_ssl_context(ca_file: Path | None) -> ssl.SSLContext:
    """Create a strict TLS 1.2+ client context with full certificate and host verification."""
    if ca_file is not None:
        ctx = ssl.create_default_context(cafile=str(ca_file))
    else:
        ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def _check_maturity_and_host(wa: WhatsAppSettings) -> str | None:
    """Enforce maturity graduation gates before any external network call."""
    if wa.maturity == "implemented":
        return "channel_not_tested"
    parsed = urlparse(wa.api_base_url)
    host = parsed.hostname or ""
    if wa.maturity == "locally_tested" and not _is_loopback_host(host):
        return "live_egress_not_certified"
    return None


def _https_post_json(
    wa: WhatsAppSettings,
    *,
    path: str,
    access_token: str,
    payload: dict[str, object],
    ssl_ctx: ssl.SSLContext,
) -> tuple[_HttpResponse | None, str | None, bool]:
    """Perform one TLS 1.2+ JSON POST without following redirects.

    Returns (response, error_reason, transmitted_request_body).
    When transmitted_request_body is True and the response is lost, callers MUST
    classify the send as unknown_outcome rather than blind-retrying.
    """
    parsed = urlparse(wa.api_base_url)
    assert parsed.hostname is not None
    host = parsed.hostname
    port = parsed.port or 443
    body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": "commercial-reward-whatsapp/1.0",
    }

    conn = http.client.HTTPSConnection(
        host,
        port,
        timeout=wa.timeout_seconds,
        context=ssl_ctx,
    )
    sent = False
    try:
        conn.connect()
        conn.putrequest("POST", path, skip_accept_encoding=False)
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.putheader("Content-Length", str(len(body_bytes)))
        conn.endheaders(body_bytes)
        sent = True
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        truncated = len(raw) > MAX_RESPONSE_BYTES
        if truncated:
            raw = raw[:MAX_RESPONSE_BYTES]
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return (
            _HttpResponse(
                status=int(resp.status),
                headers=resp_headers,
                body=raw,
                truncated=truncated,
            ),
            None,
            True,
        )
    except ssl.SSLCertVerificationError:
        return None, "whatsapp_tls_cert_failed", False
    except ssl.SSLError:
        return None, "whatsapp_tls_failed", sent
    except TimeoutError:
        return (
            None,
            "whatsapp_response_lost" if sent else "whatsapp_connect_timeout",
            sent,
        )
    except (http.client.HTTPException, ConnectionError, OSError):
        return (
            None,
            "whatsapp_response_lost" if sent else "whatsapp_connect_failed",
            sent,
        )
    finally:
        try:
            conn.close()
        except OSError:
            pass


def _decode_json_object(raw: bytes) -> dict[str, object] | None:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_graph_error_code(data: dict[str, object] | None) -> int | None:
    if data is None:
        return None
    err = data.get("error")
    if not isinstance(err, dict):
        return None
    code = err.get("code")
    if isinstance(code, int) and not isinstance(code, bool):
        return code
    if isinstance(code, str) and code.isdigit():
        return int(code)
    return None


def _classify_error_code(
    code: int | None,
    *,
    http_status: int,
    retry_after: int | None,
    wa: WhatsAppSettings,
) -> TransportResult:
    """Map Meta Graph API numeric codes to exact sanitized outcomes without echoing PII."""
    if code == 131050:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason="whatsapp_recipient_opted_out",
            http_status=http_status,
            record_provider_suppression=("provider_opt_out", "whatsapp_stop"),
        )
    if code == 131026:
        suppression: (
            tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
        ) = (
            ("provider_hard_bounce", "hard_bounce")
            if wa.trust_provider_undeliverable
            else None
        )
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason="whatsapp_undeliverable",
            http_status=http_status,
            record_provider_suppression=suppression,
        )
    if code == 131021:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason="whatsapp_recipient_is_sender",
            http_status=http_status,
        )
    if code == 131030:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason="whatsapp_test_allowlist",
            http_status=http_status,
        )
    if code == 132000:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason="wa_template_param_mismatch",
            http_status=http_status,
        )
    if code == 132001:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason="wa_template_not_found",
            http_status=http_status,
        )
    if code == 132016:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason="wa_template_disabled",
            http_status=http_status,
        )
    if code in _WA_TEMPLATE_PERMANENT_CODES:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason=f"wa_{code}",
            http_status=http_status,
        )
    if code == 131049:
        # Per-user marketing ecosystem cap: honor extended backoff per Meta policy.
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason="wa_ecosystem_limit",
            http_status=http_status,
            retry_after_seconds=max(retry_after or 0, 3600),
        )
    if code == 131048:
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason="wa_spam_rate_limit",
            http_status=http_status,
            retry_after_seconds=max(retry_after or 0, 1800),
        )
    if code == 132015:
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason="wa_template_paused",
            http_status=http_status,
            retry_after_seconds=max(retry_after or 0, 3600),
        )
    if code in _WA_RATE_LIMIT_CODES or http_status == 429:
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason=f"wa_rate_limit_{code}" if code is not None else "wa_rate_limited",
            http_status=http_status,
            retry_after_seconds=retry_after,
        )
    if code in _WA_AUTH_CODES or http_status in (401, 403):
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason="whatsapp_auth_failed",
            http_status=http_status,
        )
    if code in _WA_ACCOUNT_TRANSIENT_CODES:
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason=f"wa_account_{code}",
            http_status=http_status,
        )
    if code in _WA_SERVICE_TRANSIENT_CODES or http_status == 408 or http_status >= 500:
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason=f"wa_{code}" if code is not None else f"whatsapp_http_{http_status}",
            http_status=http_status,
            retry_after_seconds=retry_after,
        )
    return TransportResult(
        outcome="permanent_rejected",
        provider_name=wa.provider_name,
        reason=f"wa_{code}" if code is not None else f"whatsapp_http_{http_status}",
        http_status=http_status,
    )


def _classify_graph_api_response(
    resp: _HttpResponse, *, wa: WhatsAppSettings
) -> TransportResult:
    """Classify a Meta Graph API POST /{version}/{phone_number_id}/messages response."""
    if 300 <= resp.status < 400:
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason="whatsapp_redirect_rejected",
            http_status=resp.status,
        )

    retry_after = _parse_retry_after(resp.headers.get("retry-after"))
    data = None if resp.truncated else _decode_json_object(resp.body)

    if 200 <= resp.status < 300:
        if data is None:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=wa.provider_name,
                reason="whatsapp_invalid_response",
                http_status=resp.status,
            )
        messages = data.get("messages")
        if (
            not isinstance(messages, list)
            or not messages
            or not isinstance(messages[0], dict)
        ):
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=wa.provider_name,
                reason="whatsapp_missing_message_id",
                http_status=resp.status,
            )
        first = messages[0]
        raw_id = first.get("id")
        if not isinstance(raw_id, str) or not _WAMID_RE.fullmatch(raw_id.strip()):
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=wa.provider_name,
                reason="whatsapp_invalid_message_id",
                http_status=resp.status,
            )
        wamid = raw_id.strip()
        msg_status = str(first.get("message_status") or "accepted").strip().lower()
        reason = (
            "whatsapp_held_for_quality"
            if msg_status == "held_for_quality_assessment"
            else "whatsapp_accepted"
        )
        # HTTP 200 from Meta Cloud API indicates gateway acceptance only,
        # NEVER handset delivery_confirmed.
        return TransportResult(
            outcome="provider_accepted",
            provider_name=wa.provider_name,
            reason=reason,
            provider_ref=wamid,
            http_status=resp.status,
        )

    code = _extract_graph_error_code(data)
    return _classify_error_code(
        code,
        http_status=resp.status,
        retry_after=retry_after,
        wa=wa,
    )


def _deliver_template_via_cloud_api(
    wa: WhatsAppSettings,
    *,
    payload: dict[str, object],
    session_secret: bytes | None = None,
) -> TransportResult:
    gate_reason = _check_maturity_and_host(wa)
    if gate_reason is not None:
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=wa.provider_name,
            reason=gate_reason,
        )
    try:
        creds = _resolve_credentials(wa, session_secret)
    except WhatsAppCredentialsError:
        logger.warning("WhatsApp send blocked because credentials are unavailable")
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason="whatsapp_credentials_unavailable",
        )
    try:
        ssl_ctx = _build_ssl_context(wa.ca_file)
    except (OSError, ssl.SSLError):
        logger.warning("WhatsApp TLS configuration could not be loaded")
        return TransportResult(
            outcome="transient_failed",
            provider_name=wa.provider_name,
            reason="whatsapp_tls_config_error",
        )

    path = f"/{wa.api_version}/{wa.phone_number_id}/messages"
    resp, err_reason, sent = _https_post_json(
        wa,
        path=path,
        access_token=creds.access_token.get_secret_value(),
        payload=payload,
        ssl_ctx=ssl_ctx,
    )
    if resp is None:
        outcome: Literal["transient_failed", "unknown_outcome"] = (
            "unknown_outcome" if sent else "transient_failed"
        )
        logger.warning(
            "WhatsApp HTTPS exchange failed (%s, transmitted=%s)",
            err_reason,
            sent,
        )
        return TransportResult(
            outcome=outcome,
            provider_name=wa.provider_name,
            reason=err_reason or "whatsapp_transport_failed",
        )
    return _classify_graph_api_response(resp, wa=wa)


class WhatsAppNoticeTransport:
    """Official Meta WhatsApp Business Cloud API transport implementing NoticeTransport."""

    def __init__(
        self,
        whatsapp: WhatsAppSettings,
        *,
        session_secret: bytes | None = None,
    ) -> None:
        self._wa = whatsapp
        self._session_secret = session_secret
        self.name: str = whatsapp.provider_name
        self.maturity: ChannelMaturity = whatsapp.maturity

    def send(self, message: DispatchMessage) -> TransportResult:
        """Send one approved reward notice template via Meta Cloud API outside SQLite locks."""
        if message.channel != "whatsapp":
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self._wa.provider_name,
                reason="channel_mismatch",
            )
        if message.rehearsal:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self._wa.provider_name,
                reason="rehearsal_guard",
            )
        try:
            payload, _ = build_reward_template_payload(message, self._wa)
        except WhatsAppTemplateError as exc:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self._wa.provider_name,
                reason=str(exc),
            )
        except ValueError:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self._wa.provider_name,
                reason="invalid_destination",
            )
        return _deliver_template_via_cloud_api(
            self._wa,
            payload=payload,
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
        """Meta Cloud API exposes no outbound status GET endpoint; rely on webhooks or review."""
        return None


class WhatsAppVerificationSender:
    """Channel-aware VerificationSender for portal WhatsApp Authentication OTPs."""

    def __init__(
        self,
        whatsapp: WhatsAppSettings,
        *,
        session_secret: bytes | None = None,
    ) -> None:
        self._wa = whatsapp
        self._session_secret = session_secret

    def supports_channel(self, channel: VerifyChannel) -> bool:
        """Advertise WhatsApp OTP only when approved auth templates are configured."""
        return channel == "whatsapp" and bool(self._wa.auth_templates)

    def __call__(self, delivery: VerificationDelivery) -> None:
        """Send one phone verification OTP via Meta Authentication template or raise."""
        payload, _ = build_auth_template_payload(delivery, self._wa)
        result = _deliver_template_via_cloud_api(
            self._wa,
            payload=payload,
            session_secret=self._session_secret,
        )
        if result.outcome not in ("provider_accepted", "delivery_confirmed"):
            reason = result.reason or result.outcome
            raise RuntimeError(f"whatsapp_verification_failed:{reason}")


def whatsapp_transport_from_settings(
    settings: Settings,
) -> WhatsAppNoticeTransport | None:
    """Build a WhatsAppNoticeTransport when Settings.whatsapp is configured."""
    if settings.whatsapp is None:
        return None
    return WhatsAppNoticeTransport(
        settings.whatsapp,
        session_secret=settings.secret.get_secret_value().encode("utf-8"),
    )


def whatsapp_verification_sender_from_settings(
    settings: Settings,
) -> WhatsAppVerificationSender | None:
    """Build a WhatsAppVerificationSender when Settings.whatsapp is configured."""
    if settings.whatsapp is None or not settings.whatsapp.auth_templates:
        return None
    return WhatsAppVerificationSender(
        settings.whatsapp,
        session_secret=settings.secret.get_secret_value().encode("utf-8"),
    )


def validate_whatsapp_config(settings: Settings) -> Row:
    """Validate WhatsApp configuration and credentials offline without sending network traffic."""
    wa = settings.whatsapp
    if wa is None:
        return {
            "configured": False,
            "status": "disabled",
            "warnings": ["whatsapp_not_configured"],
        }

    parsed = urlparse(wa.api_base_url)
    host = parsed.hostname or ""
    loopback = _is_loopback_host(host)
    warnings: list[str] = []
    creds_readable = False
    cred_id: str | None = None
    app_secret_configured = False
    try:
        creds = _resolve_credentials(
            wa, settings.secret.get_secret_value().encode("utf-8")
        )
        creds_readable = True
        cred_id = creds.credential_id
        app_secret_configured = creds.app_secret is not None
    except WhatsAppCredentialsError:
        warnings.append("whatsapp_credentials_unavailable")

    if wa.ca_file is not None:
        try:
            _build_ssl_context(wa.ca_file)
        except (OSError, ssl.SSLError):
            warnings.append("whatsapp_ca_file_invalid")

    if wa.maturity == "implemented":
        warnings.append("maturity_implemented_blocks_all_sends")
    elif wa.maturity == "locally_tested" and not loopback:
        warnings.append("maturity_locally_tested_blocks_non_loopback")
    if not app_secret_configured:
        warnings.append("app_secret_missing_webhook_verification_disabled")
    if not wa.reward_templates:
        warnings.append("no_reward_templates_configured")
    if not wa.auth_templates:
        warnings.append("no_auth_templates_configured")

    portal_trusted = _is_trusted_https_url(settings.portal_origin)
    for purpose_key, locale_map in wa.reward_templates.items():
        for locale_key, spec in locale_map.items():
            if spec.include_portal_url_param and not portal_trusted:
                warnings.append(
                    f"template_requires_public_portal_origin:{purpose_key}:{locale_key}"
                )

    gate_reason = _check_maturity_and_host(wa)
    status = (
        "ready"
        if creds_readable
        and "whatsapp_ca_file_invalid" not in warnings
        and gate_reason is None
        else "blocked"
    )
    return {
        "configured": True,
        "status": status,
        "provider": "meta_cloud_api",
        "provider_name": wa.provider_name,
        "maturity": wa.maturity,
        "api_base_url": wa.api_base_url,
        "api_version": wa.api_version,
        "host": host,
        "loopback_host": loopback,
        "phone_number_id": wa.phone_number_id,
        "business_account_id": wa.business_account_id,
        "credentials_source": "file" if wa.credentials_file is not None else "inline",
        "credentials_readable": creds_readable,
        "credential_id": cred_id,
        "app_secret_configured": app_secret_configured,
        "ca_file_configured": wa.ca_file is not None,
        "trust_provider_undeliverable": wa.trust_provider_undeliverable,
        "reward_templates": {
            purpose_key: {
                locale_key: {
                    "name": spec.name,
                    "language_code": spec.language_code,
                    "include_portal_url_param": spec.include_portal_url_param,
                }
                for locale_key, spec in sorted(locale_map.items())
            }
            for purpose_key, locale_map in sorted(wa.reward_templates.items())
        },
        "auth_templates": {
            locale_key: {
                "name": spec.name,
                "language_code": spec.language_code,
                "include_copy_code_button": spec.include_copy_code_button,
            }
            for locale_key, spec in sorted(wa.auth_templates.items())
        },
        "live_egress_allowed": gate_reason is None,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Authenticated Meta Cloud API webhook verification and ingestion helpers
# ---------------------------------------------------------------------------


def verify_whatsapp_webhook_signature(
    raw_body: bytes,
    signature_header: str,
    app_secret: str,
) -> bool:
    """Verify Meta X-Hub-Signature-256 (sha256=<hex>) over exact raw request bytes."""
    if not app_secret or not signature_header or len(raw_body) > MAX_CALLBACK_BYTES:
        return False
    prefix = "sha256="
    if not signature_header.startswith(prefix):
        return False
    provided_hex = signature_header[len(prefix) :].strip().lower()
    if not _HEX64_RE.fullmatch(provided_hex):
        return False
    expected_hex = hmac.new(
        app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(provided_hex, expected_hex)


def _parse_unix_timestamp(raw: object) -> int:
    if isinstance(raw, int) and not isinstance(raw, bool):
        ts = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        ts = int(raw.strip())
    else:
        raise Refusal(422, "invalid_callback")
    if ts <= 0 or ts >= 2**40:
        raise Refusal(422, "invalid_callback")
    return ts


def _normalize_wa_digits_to_e164(raw: object) -> str:
    if not isinstance(raw, str):
        raise Refusal(422, "invalid_callback")
    cleaned = raw.strip()
    if cleaned.startswith("+"):
        digits = cleaned[1:]
    else:
        digits = cleaned
    if not _DIGITS_RE.fullmatch(digits):
        raise Refusal(422, "invalid_callback")
    try:
        return validate_e164_phone(f"+{digits}")
    except ValueError:
        raise Refusal(422, "invalid_callback") from None


def _classify_webhook_failed_status(
    item: Mapping[str, object], *, trust_undeliverable: bool
) -> tuple[str, tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None]:
    code: int | None = None
    errors = item.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        raw_code = errors[0].get("code")
        if isinstance(raw_code, int) and not isinstance(raw_code, bool):
            code = raw_code
        elif isinstance(raw_code, str) and raw_code.isdigit():
            code = int(raw_code)
    if code == 131050:
        return "whatsapp_recipient_opted_out", ("provider_opt_out", "whatsapp_stop")
    if code == 131026:
        suppression: (
            tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
        ) = ("provider_hard_bounce", "hard_bounce") if trust_undeliverable else None
        return "whatsapp_undeliverable", suppression
    if code is not None:
        return f"wa_{code}", None
    return "whatsapp_failed", None


def _extract_inbound_opt_out_action(
    msg: Mapping[str, object],
) -> Literal["stop", "start"] | None:
    msg_type = str(msg.get("type") or "").strip().lower()
    candidates: list[str] = []
    if msg_type == "text":
        text_obj = msg.get("text")
        if isinstance(text_obj, dict) and isinstance(text_obj.get("body"), str):
            candidates.append(str(text_obj["body"]))
    elif msg_type == "button":
        btn_obj = msg.get("button")
        if isinstance(btn_obj, dict):
            if isinstance(btn_obj.get("payload"), str):
                candidates.append(str(btn_obj["payload"]))
            if isinstance(btn_obj.get("text"), str):
                candidates.append(str(btn_obj["text"]))
    elif msg_type == "interactive":
        inter_obj = msg.get("interactive")
        if isinstance(inter_obj, dict) and inter_obj.get("type") == "button_reply":
            reply = inter_obj.get("button_reply")
            if isinstance(reply, dict):
                if isinstance(reply.get("id"), str):
                    candidates.append(str(reply["id"]))
                if isinstance(reply.get("title"), str):
                    candidates.append(str(reply["title"]))

    for candidate in candidates:
        token = _normalize_keyword(candidate)
        if token in _STOP_KEYWORDS:
            return "stop"
        if token in _START_KEYWORDS:
            return "start"
    return None


def parse_whatsapp_webhook_events(
    raw_body: bytes,
    *,
    expected_waba_id: str,
    expected_phone_number_id: str,
    trust_undeliverable: bool = False,
) -> WhatsAppWebhookBatch:
    """Parse and strictly validate Meta WhatsApp Cloud API status and opt-out events."""
    if len(raw_body) > MAX_CALLBACK_BYTES:
        raise Refusal(422, "invalid_callback")
    payload = _decode_json_object(raw_body)
    if payload is None or payload.get("object") != "whatsapp_business_account":
        raise Refusal(422, "invalid_callback")
    entries = payload.get("entry")
    if not isinstance(entries, list) or not entries or len(entries) > 50:
        raise Refusal(422, "invalid_callback")

    statuses: list[WhatsAppStatusEvent] = []
    opt_outs: list[WhatsAppOptOutEvent] = []
    ignored_messages = 0

    for entry in entries:
        if not isinstance(entry, dict):
            raise Refusal(422, "invalid_callback")
        entry_id = str(entry.get("id") or "").strip()
        if not entry_id or not hmac.compare_digest(entry_id, expected_waba_id):
            raise Refusal(403, "account_mismatch")
        changes = entry.get("changes")
        if not isinstance(changes, list) or len(changes) > 50:
            raise Refusal(422, "invalid_callback")
        for change in changes:
            if not isinstance(change, dict):
                raise Refusal(422, "invalid_callback")
            if change.get("field") != "messages":
                continue
            value = change.get("value")
            if not isinstance(value, dict):
                raise Refusal(422, "invalid_callback")
            if value.get("messaging_product") != "whatsapp":
                raise Refusal(422, "invalid_callback")
            metadata = value.get("metadata")
            if not isinstance(metadata, dict):
                raise Refusal(422, "invalid_callback")
            phone_id = str(metadata.get("phone_number_id") or "").strip()
            if not phone_id or not hmac.compare_digest(
                phone_id, expected_phone_number_id
            ):
                raise Refusal(403, "account_mismatch")

            raw_statuses = value.get("statuses")
            if raw_statuses is not None:
                if not isinstance(raw_statuses, list) or len(raw_statuses) > 100:
                    raise Refusal(422, "invalid_callback")
                for item in raw_statuses:
                    if not isinstance(item, dict):
                        raise Refusal(422, "invalid_callback")
                    wamid = str(item.get("id") or "").strip()
                    if not _WAMID_RE.fullmatch(wamid):
                        raise Refusal(422, "invalid_callback")
                    raw_status = str(item.get("status") or "").strip().lower()
                    if raw_status not in _SAFE_STATUS_VALUES:
                        raise Refusal(422, "invalid_callback")
                    ts = _parse_unix_timestamp(item.get("timestamp"))
                    if raw_status == "sent":
                        statuses.append(
                            WhatsAppStatusEvent(
                                provider_ref=wamid,
                                status="sent",
                                outcome="provider_accepted",
                                reason="whatsapp_sent",
                                callback_ts=ts,
                            )
                        )
                    elif raw_status == "delivered":
                        statuses.append(
                            WhatsAppStatusEvent(
                                provider_ref=wamid,
                                status="delivered",
                                outcome="delivery_confirmed",
                                reason="whatsapp_delivered",
                                callback_ts=ts,
                            )
                        )
                    elif raw_status == "read":
                        statuses.append(
                            WhatsAppStatusEvent(
                                provider_ref=wamid,
                                status="read",
                                outcome="delivery_confirmed",
                                reason="whatsapp_read",
                                callback_ts=ts,
                            )
                        )
                    else:
                        fail_reason, suppression = _classify_webhook_failed_status(
                            item, trust_undeliverable=trust_undeliverable
                        )
                        statuses.append(
                            WhatsAppStatusEvent(
                                provider_ref=wamid,
                                status="failed",
                                outcome="permanent_rejected",
                                reason=fail_reason,
                                callback_ts=ts,
                                record_provider_suppression=suppression,
                            )
                        )

            raw_messages = value.get("messages")
            if raw_messages is not None:
                if not isinstance(raw_messages, list) or len(raw_messages) > 100:
                    raise Refusal(422, "invalid_callback")
                for msg in raw_messages:
                    if not isinstance(msg, dict):
                        raise Refusal(422, "invalid_callback")
                    ts = _parse_unix_timestamp(msg.get("timestamp"))
                    action = _extract_inbound_opt_out_action(msg)
                    if action is None:
                        ignored_messages += 1
                        continue
                    normalized_phone = _normalize_wa_digits_to_e164(msg.get("from"))
                    msg_id = str(msg.get("id") or "").strip()
                    safe_ref = msg_id[:64] if _WAMID_RE.fullmatch(msg_id) else None
                    opt_outs.append(
                        WhatsAppOptOutEvent(
                            action=action,
                            normalized_phone=normalized_phone,
                            callback_ts=ts,
                            provider_ref=safe_ref,
                        )
                    )

    return WhatsAppWebhookBatch(
        statuses=tuple(statuses),
        opt_outs=tuple(opt_outs),
        ignored_messages=ignored_messages,
    )


def _apply_whatsapp_read_event_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    organization_id: str,
    installation_id: str,
    provider_name: str,
    event: WhatsAppStatusEvent,
    stamp: int,
) -> Row:
    """Apply a verified Meta read receipt idempotently without downgrading delivery state."""
    row = conn.execute(
        """SELECT d.id, d.notice_id, d.branch_id, d.state
           FROM reward_notice_dispatch d
           JOIN reward_notice n ON n.id=d.notice_id
           WHERE d.organization_id=? AND d.provider_name=? AND d.provider_ref=?
             AND n.installation_id=?""",
        (organization_id, provider_name, event.provider_ref, installation_id),
    ).fetchone()
    if row is None:
        raise Refusal(404, "not_found")
    nid = str(row["notice_id"])
    branch = str(row["branch_id"])
    current = str(row["state"])

    if current in ("provider_accepted", "unknown_outcome"):
        applied = reward_notices.apply_provider_status_in_tx(
            conn,
            settings,
            organization_id=organization_id,
            installation_id=installation_id,
            provider_name=provider_name,
            provider_ref=event.provider_ref,
            outcome="delivery_confirmed",
            reason="whatsapp_read",
            callback_ts=event.callback_ts,
            now_ts=stamp,
        )
        return {**applied, "read_recorded": bool(applied.get("applied"))}

    if current == "delivery_confirmed":
        already_read = conn.execute(
            """SELECT 1 FROM reward_notice_event
               WHERE notice_id=? AND channel='whatsapp'
                 AND action='delivery_confirmed' AND reason='whatsapp_read'
               LIMIT 1""",
            (nid,),
        ).fetchone()
        if already_read is not None:
            reward_notice_ops.log_notice_event(
                conn,
                notice_id=nid,
                org=organization_id,
                branch=branch,
                ts=stamp,
                actor_kind="provider",
                actor_id=None,
                action="duplicate_avoided",
                channel="whatsapp",
                reason="duplicate_callback",
            )
            return {
                "applied": False,
                "state": current,
                "reason": "duplicate_callback",
                "read_recorded": False,
            }
        conn.execute(
            """UPDATE reward_notice_dispatch
               SET last_reason='whatsapp_read', updated_ts=?
               WHERE id=?""",
            (stamp, str(row["id"])),
        )
        reward_notice_ops.log_notice_event(
            conn,
            notice_id=nid,
            org=organization_id,
            branch=branch,
            ts=stamp,
            actor_kind="provider",
            actor_id=None,
            action="delivery_confirmed",
            channel="whatsapp",
            reason="whatsapp_read",
        )
        return {
            "applied": True,
            "state": current,
            "reason": "whatsapp_read",
            "read_recorded": True,
        }

    reward_notice_ops.log_notice_event(
        conn,
        notice_id=nid,
        org=organization_id,
        branch=branch,
        ts=stamp,
        actor_kind="provider",
        actor_id=None,
        action="callback_ignored",
        channel="whatsapp",
        reason="out_of_order",
    )
    return {
        "applied": False,
        "state": current,
        "reason": "out_of_order",
        "read_recorded": False,
    }


def apply_verified_whatsapp_webhook_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    organization_id: str,
    installation_id: str,
    raw_body: bytes,
    signature_header: str,
    now_ts: int | None = None,
    max_skew_seconds: int = DEFAULT_CALLBACK_SKEW_SECONDS,
) -> Row:
    """Verify X-Hub-Signature-256 and apply Meta Cloud API status and opt-out webhooks."""
    wa = settings.whatsapp
    if wa is None:
        raise Refusal(409, "provider_not_configured")
    stamp = reward_notices.now() if now_ts is None else now_ts
    actual_inst = reward_notices.read_installation_id(conn)
    if actual_inst is None or actual_inst != installation_id:
        raise Refusal(403, "installation_mismatch")

    try:
        creds = _resolve_credentials(
            wa, settings.secret.get_secret_value().encode("utf-8")
        )
    except WhatsAppCredentialsError:
        raise Refusal(503, "whatsapp_credentials_unavailable") from None
    if creds.app_secret is None:
        raise Refusal(503, "whatsapp_credentials_unavailable")

    if not verify_whatsapp_webhook_signature(
        raw_body, signature_header, creds.app_secret.get_secret_value()
    ):
        raise Refusal(403, "invalid_signature")

    batch = parse_whatsapp_webhook_events(
        raw_body,
        expected_waba_id=wa.business_account_id,
        expected_phone_number_id=wa.phone_number_id,
        trust_undeliverable=wa.trust_provider_undeliverable,
    )

    status_results: list[Row] = []
    for event in batch.statuses:
        if abs(stamp - event.callback_ts) > max_skew_seconds:
            raise Refusal(409, "stale_callback")
        if event.status == "read":
            res = _apply_whatsapp_read_event_in_tx(
                conn,
                settings,
                organization_id=organization_id,
                installation_id=installation_id,
                provider_name=wa.provider_name,
                event=event,
                stamp=stamp,
            )
        else:
            res = reward_notices.apply_provider_status_in_tx(
                conn,
                settings,
                organization_id=organization_id,
                installation_id=installation_id,
                provider_name=wa.provider_name,
                provider_ref=event.provider_ref,
                outcome=event.outcome,
                reason=event.reason,
                callback_ts=event.callback_ts,
                now_ts=stamp,
                record_provider_suppression=event.record_provider_suppression,
            )
        status_results.append(
            {
                "provider_ref": event.provider_ref,
                "status": event.status,
                **res,
            }
        )

    opt_out_results: list[Row] = []
    for opt in batch.opt_outs:
        if abs(stamp - opt.callback_ts) > max_skew_seconds:
            raise Refusal(409, "stale_callback")
        if opt.action == "stop":
            applied_opt = (
                contact_preferences.apply_provider_opt_out_by_destination_in_tx(
                    conn,
                    settings,
                    organization_id,
                    destination_type="phone",
                    normalized_destination=opt.normalized_phone,
                    channel="whatsapp",
                    reason="whatsapp_stop",
                    provider_ref=opt.provider_ref,
                    ts=stamp,
                )
            )
            opt_out_results.append({"action": "stop", **applied_opt})
        else:
            # START lifts only prior WhatsApp provider suppression and NEVER auto-grants consent.
            lifted = contact_preferences.lift_provider_suppression(
                conn,
                settings,
                organization_id,
                destination_type="phone",
                normalized_destination=opt.normalized_phone,
                channel="whatsapp",
                ts=stamp,
            )
            opt_out_results.append(
                {
                    "action": "start",
                    "channel": "whatsapp",
                    "lifted_suppressions": lifted,
                    "consent_auto_granted": False,
                }
            )

    return {
        "statuses": status_results,
        "opt_outs": opt_out_results,
        "ignored_messages": batch.ignored_messages,
    }
