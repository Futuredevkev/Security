"""Secure stdlib SMTP email adapter for reward notices and OTP verification.

Uses Python standard library modules only (smtplib, ssl, email) with mandatory
TLS (implicit SMTPS or STARTTLS), certificate verification, live-reloadable
external secret files, tracking-free accessible multipart rendering, strict
SMTP status mapping, and RFC 3464 DSN bounce correlation.
"""

from __future__ import annotations

import email.parser
import email.policy
import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import tempfile
from dataclasses import dataclass
from email.message import EmailMessage, Message
from email.utils import formataddr, formatdate
from pathlib import Path
from typing import Protocol, runtime_checkable
from urllib.parse import urlparse

from pydantic import ValidationError

from . import reward_notices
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
    SmtpCredentials,
    SmtpSettings,
    validate_email_address,
)
from .reward_notices import DispatchMessage, TransportOutcome, TransportResult
from .service import Refusal
from .store import Row

logger = logging.getLogger(__name__)

MAX_DSN_BYTES = 262_144
_HARD_BOUNCE_ENHANCED = frozenset({"5.1.1", "5.1.2", "5.1.3", "5.1.6"})
_RCPT_HARD_BOUNCE_CODES = frozenset({550, 551, 553})
_ENHANCED_STATUS_RE = re.compile(rb"\b([45]\.\d{1,3}\.\d{1,3})\b")
_ENHANCED_STR_RE = re.compile(r"\b([45]\.\d{1,3}\.\d{1,3})\b")
_MESSAGE_ID_REF_RE = re.compile(r"<rn\.([0-9a-f]{16}\.[0-9a-f]{12})@[A-Za-z0-9.-]+>")
_HEADER_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f]")
_OTP_CODE_RE = re.compile(r"^[0-9]{6}$")
_CRLF_NORM_RE = re.compile(rb"(?:\r\n|\n|\r(?!\n))")
_DOT_STUFF_RE = re.compile(rb"(?m)^\.")


class SmtpCredentialsError(RuntimeError):
    """Raised when external SMTP credentials are missing, unreadable, or invalid."""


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
class DsnBounceReport:
    """Sanitized RFC 3464 hard-bounce correlation without recipient PII or bodies."""

    provider_ref: str
    enhanced_status: str
    is_hard_bounce: bool


def _is_loopback_host(host: str) -> bool:
    normalized = host.rstrip(".").lower()
    if normalized in {"localhost", "ip6-localhost", "ip6-loopback"}:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _is_trusted_https_url(url: str | None) -> bool:
    """Allow only public HTTPS origins without userinfo, query parameters, or fragments."""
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


def _sanitize_single_line(value: str, *, max_len: int = 200) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_len or _HEADER_UNSAFE_RE.search(cleaned):
        raise ValueError("Invalid single-line email header value")
    return cleaned


def _extract_enhanced_status(raw_resp: bytes | str | None) -> str | None:
    """Extract only an RFC 3463 enhanced status token (never raw provider text)."""
    if raw_resp is None:
        return None
    if isinstance(raw_resp, bytes):
        match = _ENHANCED_STATUS_RE.search(raw_resp)
        return match.group(1).decode("ascii") if match else None
    match_str = _ENHANCED_STR_RE.search(raw_resp)
    return match_str.group(1) if match_str else None


def _format_smtp_reason(stage: str, code: int, enhanced: str | None) -> str:
    if enhanced:
        return f"smtp_{stage}_{code}_{enhanced}"[:64]
    return f"smtp_{stage}_{code}"[:64]


def _prepare_smtp_data(raw: bytes) -> bytes:
    """Normalize line endings to CRLF and apply RFC 5321 section 4.5.2 dot-stuffing."""
    crlf = _CRLF_NORM_RE.sub(b"\r\n", raw)
    stuffed = _DOT_STUFF_RE.sub(b"..", crlf)
    if not stuffed.endswith(b"\r\n"):
        stuffed += b"\r\n"
    return stuffed + b".\r\n"


def _build_ssl_context(ca_file: Path | None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(
        cafile=str(ca_file) if ca_file is not None else None
    )
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def load_smtp_credentials_file(path: Path) -> SmtpCredentials:
    """Read and strictly validate a standalone SMTP credentials JSON file."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SmtpCredentialsError("SMTP credentials file unreadable") from exc
    try:
        return SmtpCredentials.model_validate_json(raw)
    except ValidationError as exc:
        raise SmtpCredentialsError("SMTP credentials file invalid") from exc


def write_smtp_credentials_file(
    path: Path,
    username: str,
    password: str,
    *,
    credential_id: str = "c1",
) -> str:
    """Write or atomically rotate a 0600 standalone SMTP credentials JSON file."""
    payload: dict[str, object] = {
        "credential_id": credential_id,
        "username": username,
        "password": password,
    }
    validated = SmtpCredentials.model_validate(payload)
    encoded = (
        json.dumps(
            {
                "credential_id": validated.credential_id,
                "username": validated.username,
                "password": validated.password.get_secret_value(),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".smtp-creds-", suffix=".tmp", delete=False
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
    smtp: SmtpSettings, session_secret: bytes | None
) -> SmtpCredentials | None:
    if not smtp.auth_required:
        return None
    creds = smtp.credentials
    if creds is None:
        if smtp.credentials_file is None:
            raise SmtpCredentialsError("SMTP credentials not configured")
        creds = load_smtp_credentials_file(smtp.credentials_file)
    if session_secret is not None:
        pwd_bytes = creds.password.get_secret_value().encode("utf-8")
        if hmac.compare_digest(pwd_bytes, session_secret):
            raise SmtpCredentialsError("SMTP password cannot reuse session secret")
    return creds


def _from_header(smtp: SmtpSettings) -> str:
    if smtp.from_name:
        return formataddr((smtp.from_name, smtp.from_address))
    return smtp.from_address


def _sender_domain(smtp: SmtpSettings) -> str:
    return smtp.from_address.split("@", 1)[1]


def _render_accessible_html(
    *,
    lang: str,
    title: str,
    paragraphs: list[str],
    portal_url: str | None = None,
    portal_link_label: str | None = None,
    footer: str,
) -> str:
    """Build minimal semantic accessible HTML with zero images, scripts, or tracking."""
    safe_lang = html.escape(lang, quote=True)
    safe_title = html.escape(title, quote=True)
    body_blocks = [
        f'<p style="margin:0 0 14px 0;font-size:16px;line-height:1.5;color:#111827;">'
        f"{html.escape(text, quote=True)}</p>"
        for text in paragraphs
    ]
    if portal_url and portal_link_label:
        safe_url = html.escape(portal_url, quote=True)
        safe_label = html.escape(portal_link_label, quote=True)
        body_blocks.append(
            '<p style="margin:18px 0 14px 0;font-size:16px;line-height:1.5;">'
            f'<a href="{safe_url}" style="color:#1d4ed8;text-decoration:underline;'
            f'font-weight:600;">{safe_label}</a></p>'
        )
    safe_footer = html.escape(footer, quote=True)
    content = "".join(body_blocks)
    return (
        "<!DOCTYPE html>"
        f'<html lang="{safe_lang}">'
        "<head>"
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{safe_title}</title>"
        "</head>"
        '<body style="margin:0;padding:24px;background-color:#ffffff;color:#111827;'
        'font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;">'
        '<main role="main" style="max-width:560px;margin:0 auto;padding:20px;'
        'border:1px solid #d1d5db;border-radius:8px;background-color:#ffffff;">'
        f'<h1 style="margin:0 0 16px 0;font-size:20px;line-height:1.3;color:#111827;">'
        f"{safe_title}</h1>"
        f"{content}"
        '<hr style="border:none;border-top:1px solid #e5e7eb;margin:20px 0;">'
        f'<p style="margin:0;font-size:13px;line-height:1.5;color:#374151;">'
        f"{safe_footer}</p>"
        "</main>"
        "</body>"
        "</html>"
    )


def render_reward_email(
    message: DispatchMessage,
    smtp: SmtpSettings,
    *,
    message_id: str,
) -> EmailMessage:
    """Render a neutral, tracking-free plain-text and accessible HTML reward notice."""
    recipient = validate_email_address(message.destination)
    subject = _sanitize_single_line(message.subject)
    lang = "en" if message.language == "en" else "es-UY"
    safe_portal_url = (
        message.portal_url if _is_trusted_https_url(message.portal_url) else None
    )
    org_name = _sanitize_single_line(message.organization_name or "store", max_len=96)
    if safe_portal_url is None and message.portal_url is not None:
        # Defense in depth: never let an untrusted URL remain in rendered text.
        _, body_main = reward_notices._render_neutral_message(
            language=lang,
            organization_name=org_name,
            portal_url=None,
        )
    else:
        body_main = message.body_text.strip()
        if not body_main or "\x00" in body_main:
            _, body_main = reward_notices._render_neutral_message(
                language=lang,
                organization_name=org_name,
                portal_url=safe_portal_url,
            )

    if lang == "en":
        footer = (
            "This automated notice contains no redemption codes or private details. "
            "You can change or disable notices in your usual portal or by asking at the store."
        )
        link_label = "Open your customer portal"
    else:
        footer = (
            "Este aviso automático no incluye códigos de retiro ni datos privados. "
            "Podés cambiar o desactivar tus avisos desde tu portal habitual o pidiéndolo en el local."
        )
        link_label = "Abrir tu portal habitual"

    plain_body = f"{body_main}\n\n{footer}\n"
    html_body = _render_accessible_html(
        lang=lang,
        title=subject,
        paragraphs=[body_main],
        portal_url=safe_portal_url,
        portal_link_label=link_label if safe_portal_url else None,
        footer=footer,
    )

    msg = EmailMessage(policy=email.policy.SMTP)
    msg["From"] = _from_header(smtp)
    msg["To"] = recipient
    if smtp.reply_to:
        msg["Reply-To"] = smtp.reply_to
    msg["Subject"] = subject
    msg["Date"] = formatdate(usegmt=True)
    msg["Message-ID"] = message_id
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(plain_body, subtype="plain", charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")
    msg["Content-Language"] = lang
    return msg


def render_verification_email(
    delivery: VerificationDelivery,
    smtp: SmtpSettings,
    *,
    message_id: str,
) -> EmailMessage:
    """Render a single-use email OTP verification message without links or tracking."""
    recipient = validate_email_address(delivery.destination)
    if not _OTP_CODE_RE.fullmatch(delivery.code):
        raise ValueError("Invalid verification code")
    lang = "en" if delivery.language == "en" else "es-UY"
    minutes = max(1, CHALLENGE_TTL_SECONDS // 60)

    if lang == "en":
        subject = "Email verification code"
        p1 = f"Your one-time verification code is: {delivery.code}"
        p2 = (
            f"Enter this code in your active customer portal session within {minutes} minutes. "
            "This code only confirms your email address and cannot redeem prizes or sign in."
        )
        footer = "If you did not request this verification, you can safely ignore this email."
    else:
        subject = "Código de verificación de correo"
        p1 = f"Tu código de verificación de un solo uso es: {delivery.code}"
        p2 = (
            f"Ingresá este código en tu sesión activa del portal dentro de {minutes} minutos. "
            "Este código solo verifica tu correo y no sirve para iniciar sesión ni retirar premios."
        )
        footer = "Si no solicitaste esta verificación, podés ignorar este correo."

    plain_body = f"{p1}\n\n{p2}\n\n{footer}\n"
    html_body = _render_accessible_html(
        lang=lang,
        title=subject,
        paragraphs=[p1, p2],
        footer=footer,
    )

    msg = EmailMessage(policy=email.policy.SMTP)
    msg["From"] = _from_header(smtp)
    msg["To"] = recipient
    if smtp.reply_to:
        msg["Reply-To"] = smtp.reply_to
    msg["Subject"] = subject
    msg["Date"] = formatdate(usegmt=True)
    msg["Message-ID"] = message_id
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(plain_body, subtype="plain", charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")
    msg["Content-Language"] = lang
    return msg


def _deliver_via_smtp(
    smtp: SmtpSettings,
    *,
    recipient: str,
    envelope_from: str,
    msg_bytes: bytes,
    provider_ref: str,
    session_secret: bytes | None,
) -> TransportResult:
    """Execute one TLS-verified SMTP transaction with phase-exact outcome mapping."""
    if smtp.maturity == "implemented":
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=smtp.provider_name,
            reason="channel_not_tested",
        )
    if smtp.maturity == "locally_tested" and not _is_loopback_host(smtp.host):
        return TransportResult(
            outcome="permanent_rejected",
            provider_name=smtp.provider_name,
            reason="live_egress_not_certified",
        )

    try:
        creds = _resolve_credentials(smtp, session_secret)
    except SmtpCredentialsError:
        logger.warning("SMTP dispatch skipped (smtp_credentials_unavailable)")
        return TransportResult(
            outcome="transient_failed",
            provider_name=smtp.provider_name,
            reason="smtp_credentials_unavailable",
        )

    try:
        ssl_ctx = _build_ssl_context(smtp.ca_file)
    except (OSError, ssl.SSLError):
        logger.warning("SMTP dispatch skipped (smtp_tls_ca_error)")
        return TransportResult(
            outcome="transient_failed",
            provider_name=smtp.provider_name,
            reason="smtp_tls_ca_error",
        )

    ehlo_host = smtp.local_hostname or _sender_domain(smtp)
    client: smtplib.SMTP | None = None
    data_sent = False

    try:
        if smtp.security == "smtps":
            client = smtplib.SMTP_SSL(
                host=smtp.host,
                port=smtp.port,
                local_hostname=ehlo_host,
                timeout=smtp.timeout_seconds,
                context=ssl_ctx,
            )
            ehlo_code, ehlo_resp = client.ehlo()
            if not (200 <= ehlo_code < 300):
                enh = _extract_enhanced_status(ehlo_resp)
                return TransportResult(
                    outcome="transient_failed",
                    provider_name=smtp.provider_name,
                    reason=_format_smtp_reason("ehlo", ehlo_code, enh),
                    http_status=ehlo_code,
                )
        else:
            client = smtplib.SMTP(
                host=smtp.host,
                port=smtp.port,
                local_hostname=ehlo_host,
                timeout=smtp.timeout_seconds,
            )
            ehlo_code, ehlo_resp = client.ehlo()
            if not (200 <= ehlo_code < 300):
                enh = _extract_enhanced_status(ehlo_resp)
                return TransportResult(
                    outcome="transient_failed",
                    provider_name=smtp.provider_name,
                    reason=_format_smtp_reason("ehlo", ehlo_code, enh),
                    http_status=ehlo_code,
                )
            if not client.has_extn("starttls"):
                return TransportResult(
                    outcome="transient_failed",
                    provider_name=smtp.provider_name,
                    reason="smtp_tls_unsupported",
                )
            client.starttls(context=ssl_ctx)
            ehlo_code, ehlo_resp = client.ehlo()
            if not (200 <= ehlo_code < 300):
                enh = _extract_enhanced_status(ehlo_resp)
                return TransportResult(
                    outcome="transient_failed",
                    provider_name=smtp.provider_name,
                    reason=_format_smtp_reason("ehlo", ehlo_code, enh),
                    http_status=ehlo_code,
                )

        if creds is not None:
            try:
                client.login(creds.username, creds.password.get_secret_value())
            except smtplib.SMTPAuthenticationError as exc:
                return TransportResult(
                    outcome="transient_failed",
                    provider_name=smtp.provider_name,
                    reason="smtp_auth_failed",
                    http_status=exc.smtp_code,
                )
            except smtplib.SMTPNotSupportedError:
                return TransportResult(
                    outcome="transient_failed",
                    provider_name=smtp.provider_name,
                    reason="smtp_auth_unsupported",
                )

        mail_code, mail_resp = client.mail(envelope_from)
        if not (200 <= mail_code < 300):
            enh = _extract_enhanced_status(mail_resp)
            mail_outcome: TransportOutcome = (
                "transient_failed"
                if (
                    400 <= mail_code < 500
                    or mail_code in (530, 535)
                    or (enh is not None and enh.startswith("4."))
                )
                else "permanent_rejected"
            )
            return TransportResult(
                outcome=mail_outcome,
                provider_name=smtp.provider_name,
                reason=_format_smtp_reason("sender", mail_code, enh),
                http_status=mail_code,
            )

        rcpt_code, rcpt_resp = client.rcpt(recipient)
        if not (200 <= rcpt_code < 300):
            enh = _extract_enhanced_status(rcpt_resp)
            if 400 <= rcpt_code < 500 or (enh is not None and enh.startswith("4.")):
                return TransportResult(
                    outcome="transient_failed",
                    provider_name=smtp.provider_name,
                    reason=_format_smtp_reason("rcpt", rcpt_code, enh),
                    http_status=rcpt_code,
                )
            is_hard_bounce = (enh in _HARD_BOUNCE_ENHANCED) or (
                enh is None and rcpt_code in _RCPT_HARD_BOUNCE_CODES
            )
            suppression: (
                tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None
            ) = (
                ("provider_hard_bounce", "hard_bounce")
                if (smtp.trust_smtp_hard_bounce and is_hard_bounce)
                else None
            )
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=smtp.provider_name,
                reason=_format_smtp_reason("rcpt", rcpt_code, enh),
                http_status=rcpt_code,
                record_provider_suppression=suppression,
            )

        # Send DATA command and confirm 354 before transmitting body bytes.
        client.putcmd("data")
        init_code, init_resp = client.getreply()
        if init_code != 354:
            enh = _extract_enhanced_status(init_resp)
            init_outcome: TransportOutcome = (
                "transient_failed"
                if (
                    400 <= init_code < 500 or (enh is not None and enh.startswith("4."))
                )
                else "permanent_rejected"
            )
            return TransportResult(
                outcome=init_outcome,
                provider_name=smtp.provider_name,
                reason=_format_smtp_reason("data", init_code, enh),
                http_status=init_code,
            )

        # From this point forward the message body enters the relay wire. Any
        # transport failure before receiving the final reply is ambiguous and
        # MUST map to unknown_outcome (never blind retry or blind fallback).
        data_sent = True
        client.send(_prepare_smtp_data(msg_bytes))
        final_code, final_resp = client.getreply()

        if 200 <= final_code < 300:
            try:
                client.quit()
            except (smtplib.SMTPException, OSError):
                pass
            return TransportResult(
                outcome="provider_accepted",
                provider_name=smtp.provider_name,
                reason="smtp_accepted",
                provider_ref=provider_ref,
                http_status=final_code,
            )

        enh = _extract_enhanced_status(final_resp)
        if 400 <= final_code < 500 or (enh is not None and enh.startswith("4.")):
            return TransportResult(
                outcome="transient_failed",
                provider_name=smtp.provider_name,
                reason=_format_smtp_reason("data", final_code, enh),
                http_status=final_code,
            )
        if 500 <= final_code < 600:
            suppression = (
                ("provider_hard_bounce", "hard_bounce")
                if (smtp.trust_smtp_hard_bounce and enh in _HARD_BOUNCE_ENHANCED)
                else None
            )
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=smtp.provider_name,
                reason=_format_smtp_reason("data", final_code, enh),
                http_status=final_code,
                record_provider_suppression=suppression,
            )
        return TransportResult(
            outcome="unknown_outcome",
            provider_name=smtp.provider_name,
            reason="smtp_unexpected_reply",
            provider_ref=provider_ref,
            http_status=final_code,
        )

    except ssl.SSLCertVerificationError:
        logger.warning("SMTP TLS certificate verification failed")
        if data_sent:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=smtp.provider_name,
                reason="smtp_data_response_lost",
                provider_ref=provider_ref,
            )
        return TransportResult(
            outcome="transient_failed",
            provider_name=smtp.provider_name,
            reason="smtp_tls_verification_failed",
        )
    except ssl.SSLError:
        logger.warning("SMTP TLS transport error")
        if data_sent:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=smtp.provider_name,
                reason="smtp_data_response_lost",
                provider_ref=provider_ref,
            )
        return TransportResult(
            outcome="transient_failed",
            provider_name=smtp.provider_name,
            reason="smtp_tls_error",
        )
    except TimeoutError:
        if data_sent:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=smtp.provider_name,
                reason="smtp_data_response_lost",
                provider_ref=provider_ref,
            )
        return TransportResult(
            outcome="transient_failed",
            provider_name=smtp.provider_name,
            reason="smtp_connect_timeout",
        )
    except smtplib.SMTPNotSupportedError:
        return TransportResult(
            outcome="transient_failed",
            provider_name=smtp.provider_name,
            reason="smtp_tls_unsupported",
        )
    except smtplib.SMTPResponseException as exc:
        enh = _extract_enhanced_status(exc.smtp_error)
        resp_outcome: TransportOutcome = (
            "transient_failed"
            if (400 <= exc.smtp_code < 500 or exc.smtp_code in (530, 535))
            else "permanent_rejected"
        )
        return TransportResult(
            outcome=resp_outcome,
            provider_name=smtp.provider_name,
            reason=_format_smtp_reason("proto", exc.smtp_code, enh),
            http_status=exc.smtp_code,
        )
    except (smtplib.SMTPServerDisconnected, ConnectionError, OSError):
        if data_sent:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=smtp.provider_name,
                reason="smtp_data_response_lost",
                provider_ref=provider_ref,
            )
        return TransportResult(
            outcome="transient_failed",
            provider_name=smtp.provider_name,
            reason="smtp_connection_error",
        )
    except smtplib.SMTPException:
        if data_sent:
            return TransportResult(
                outcome="unknown_outcome",
                provider_name=smtp.provider_name,
                reason="smtp_data_response_lost",
                provider_ref=provider_ref,
            )
        return TransportResult(
            outcome="transient_failed",
            provider_name=smtp.provider_name,
            reason="smtp_protocol_error",
        )
    finally:
        if client is not None:
            try:
                client.close()
            except OSError:
                pass


class SmtpNoticeTransport:
    """NoticeTransport implementation backed by stdlib TLS/STARTTLS SMTP."""

    def __init__(
        self,
        smtp: SmtpSettings,
        *,
        session_secret: bytes | None = None,
    ) -> None:
        self._smtp = smtp
        self._session_secret = session_secret
        self.name: str = smtp.provider_name
        self.maturity: ChannelMaturity = smtp.maturity

    def send(self, message: DispatchMessage) -> TransportResult:
        """Send one authorized non-rehearsal reward email outside SQLite locks."""
        if message.channel != "email":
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
            recipient = validate_email_address(message.destination)
        except ValueError:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="invalid_recipient",
            )

        ref_token = f"{message.dispatch_id[:16]}.{secrets.token_hex(6)}"
        provider_ref = f"smtp:{ref_token}"
        message_id = f"<rn.{ref_token}@{_sender_domain(self._smtp)}>"
        try:
            email_msg = render_reward_email(message, self._smtp, message_id=message_id)
        except ValueError:
            return TransportResult(
                outcome="permanent_rejected",
                provider_name=self.name,
                reason="invalid_provider_request",
            )

        envelope_from = self._smtp.envelope_from or self._smtp.from_address
        return _deliver_via_smtp(
            self._smtp,
            recipient=recipient,
            envelope_from=envelope_from,
            msg_bytes=email_msg.as_bytes(policy=email.policy.SMTP),
            provider_ref=provider_ref,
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
        """Plain SMTP offers no outbound status polling API."""
        return None


class SmtpVerificationSender:
    """Channel-aware VerificationSender for portal email OTP challenges."""

    def __init__(
        self,
        smtp: SmtpSettings,
        *,
        session_secret: bytes | None = None,
    ) -> None:
        self._smtp = smtp
        self._session_secret = session_secret

    def supports_channel(self, channel: VerifyChannel) -> bool:
        """Only advertise email OTP delivery when SMTP is configured."""
        return channel == "email"

    def __call__(self, delivery: VerificationDelivery) -> None:
        """Send one email verification OTP outside SQLite locks or raise on failure."""
        if delivery.delivery_channel != "email":
            raise ValueError("Unsupported verification channel")
        recipient = validate_email_address(delivery.destination)
        ref_token = f"{delivery.challenge_id[:16]}.{secrets.token_hex(6)}"
        message_id = f"<vc.{ref_token}@{_sender_domain(self._smtp)}>"
        email_msg = render_verification_email(
            delivery, self._smtp, message_id=message_id
        )
        envelope_from = self._smtp.envelope_from or self._smtp.from_address
        result = _deliver_via_smtp(
            self._smtp,
            recipient=recipient,
            envelope_from=envelope_from,
            msg_bytes=email_msg.as_bytes(policy=email.policy.SMTP),
            provider_ref=f"smtp-vc:{ref_token}",
            session_secret=self._session_secret,
        )
        if result.outcome != "provider_accepted":
            reason = result.reason or "smtp_verification_failed"
            logger.warning("SMTP verification email failed (%s)", reason)
            raise RuntimeError(reason)


def email_transport_from_settings(settings: Settings) -> SmtpNoticeTransport | None:
    """Construct the SMTP notice transport when configured in host settings."""
    if settings.smtp is None:
        return None
    return SmtpNoticeTransport(
        settings.smtp,
        session_secret=settings.secret.get_secret_value().encode("utf-8"),
    )


def email_verification_sender_from_settings(
    settings: Settings,
) -> SmtpVerificationSender | None:
    """Construct the SMTP email OTP sender when configured in host settings."""
    if settings.smtp is None:
        return None
    return SmtpVerificationSender(
        settings.smtp,
        session_secret=settings.secret.get_secret_value().encode("utf-8"),
    )


def validate_smtp_config(settings: Settings) -> Row:
    """Validate SMTP configuration, CA file, and secret file locally without network I/O."""
    smtp = settings.smtp
    if smtp is None:
        raise ValueError("SMTP is not configured")
    creds = _resolve_credentials(
        smtp, settings.secret.get_secret_value().encode("utf-8")
    )
    _build_ssl_context(smtp.ca_file)
    return {
        "provider_name": smtp.provider_name,
        "maturity": smtp.maturity,
        "security": smtp.security,
        "port": smtp.port,
        "loopback_only": _is_loopback_host(smtp.host),
        "from_address": smtp.from_address,
        "auth_required": smtp.auth_required,
        "credential_id": creds.credential_id if creds is not None else None,
        "trust_smtp_hard_bounce": smtp.trust_smtp_hard_bounce,
        "timeout_seconds": smtp.timeout_seconds,
    }


def _extract_provider_ref_from_part(part: Message) -> str | None:
    for header in ("Original-Message-ID", "Message-ID"):
        raw_val = part.get(header)
        if raw_val:
            match = _MESSAGE_ID_REF_RE.search(str(raw_val))
            if match:
                return f"smtp:{match.group(1)}"
    payload = part.get_payload()
    if isinstance(payload, list):
        for child in payload:
            if isinstance(child, Message):
                found = _extract_provider_ref_from_part(child)
                if found:
                    return found
    elif isinstance(payload, str):
        match = _MESSAGE_ID_REF_RE.search(payload)
        if match:
            return f"smtp:{match.group(1)}"
    return None


def parse_dsn_bounce(raw_message: bytes) -> DsnBounceReport | None:
    """Parse an RFC 3464 delivery-status failure report for one of our notices."""
    if not raw_message or len(raw_message) > MAX_DSN_BYTES:
        return None
    parsed = email.parser.BytesParser(policy=email.policy.default).parsebytes(
        raw_message
    )
    if parsed.get_content_type().lower() != "multipart/report":
        return None
    report_type = str(parsed.get_param("report-type") or "").strip().lower()
    if report_type != "delivery-status":
        return None

    enhanced_status: str | None = None
    action_failed = False
    provider_ref: str | None = None

    for part in parsed.walk():
        ctype = part.get_content_type().lower()
        if ctype == "message/delivery-status":
            subparts = part.get_payload()
            blocks = subparts if isinstance(subparts, list) else [part]
            for block in blocks:
                if not isinstance(block, Message):
                    continue
                action = str(block.get("Action") or "").strip().lower()
                status_raw = str(block.get("Status") or "")
                enh = _extract_enhanced_status(status_raw)
                if action == "failed" and enh is not None and enh.startswith("5."):
                    action_failed = True
                    enhanced_status = enh
                if provider_ref is None:
                    provider_ref = _extract_provider_ref_from_part(block)
        elif ctype in ("message/rfc822", "text/rfc822-headers"):
            if provider_ref is None:
                provider_ref = _extract_provider_ref_from_part(part)

    if not action_failed or enhanced_status is None or provider_ref is None:
        return None
    return DsnBounceReport(
        provider_ref=provider_ref,
        enhanced_status=enhanced_status,
        is_hard_bounce=enhanced_status in _HARD_BOUNCE_ENHANCED,
    )


def apply_trusted_dsn_bounce_in_tx(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    organization_id: str,
    installation_id: str,
    raw_dsn: bytes,
    callback_ts: int | None = None,
    now_ts: int | None = None,
) -> Row:
    """Apply a verified RFC 3464 DSN hard bounce to an existing SMTP dispatch."""
    smtp = settings.smtp
    if smtp is None:
        raise Refusal(409, "provider_not_configured")
    report = parse_dsn_bounce(raw_dsn)
    if report is None:
        raise Refusal(422, "invalid_dsn_report")
    suppression: tuple[ProviderSuppressionSource, ProviderSuppressionReason] | None = (
        ("provider_hard_bounce", "hard_bounce")
        if (smtp.trust_smtp_hard_bounce and report.is_hard_bounce)
        else None
    )
    return reward_notices.apply_provider_status_in_tx(
        conn,
        settings,
        organization_id=organization_id,
        installation_id=installation_id,
        provider_name=smtp.provider_name,
        provider_ref=report.provider_ref,
        outcome="permanent_rejected",
        reason=f"dsn_{report.enhanced_status}",
        callback_ts=callback_ts,
        now_ts=now_ts,
        record_provider_suppression=suppression,
    )
