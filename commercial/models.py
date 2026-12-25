"""Validated local configuration and administrative inputs."""

import base64
import binascii
import hmac
import ipaddress
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

from .insights.limits import Limits
from .insights.service_capacity import QueueSample
from .mqtt import MqttSettings

Identifier = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
KeyId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")]
ChannelMaturity = Literal[
    "implemented", "locally_tested", "provider_tested", "live_enabled"
]
PushUrgency = Literal["very-low", "low", "normal", "high"]
SmtpSecurity = Literal["smtps", "starttls"]
SmsProviderKind = Literal["twilio_v2010", "generic_https"]
WhatsAppNoticePurpose = Literal[
    "award_available", "award_reminder", "final_rank_no_prize"
]
DEFAULT_PUSH_ENDPOINT_HOSTS: tuple[str, ...] = (
    "fcm.googleapis.com",
    "push.services.mozilla.com",
    "web.push.apple.com",
    "notify.windows.com",
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_PUBLIC_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_MAILTO_LOCAL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$")
_PRIVATE_TLDS = (".local", ".internal", ".lan", ".home", ".arpa")
_LOCAL_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$")
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_TLD_RE = re.compile(r"^[a-z]{2,63}$")
_FORBIDDEN_DISPLAY_CHARS = frozenset('<>\\"')
_E164_PHONE_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
_ALPHANUMERIC_SENDER_RE = re.compile(r"^(?=.*[A-Za-z])[A-Za-z0-9][A-Za-z0-9 ]{0,10}$")
_SMS_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%-]{1,255}$")
_WA_API_VERSION_RE = re.compile(r"^v(?:19|2[0-9])\.[0-9]$")
_WA_NUMERIC_ID_RE = re.compile(r"^[0-9]{5,32}$")
_WA_TEMPLATE_NAME_RE = re.compile(r"^[a-z0-9_]{1,512}$")
_WA_LANGUAGE_CODE_RE = re.compile(r"^[a-z]{2}(?:_[A-Z]{2})?$")
_WA_LOCALE_KEY_RE = re.compile(r"^(?:default|[a-z]{2}(?:-[A-Z]{2})?)$")
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=96,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]
Username = Annotated[
    str, StringConstraints(pattern=r"^[a-zA-Z0-9_.-]{3,64}$", to_lower=True)
]
Password = Annotated[SecretStr, Field(min_length=12, max_length=128)]
Version = Annotated[int, Field(gt=0, lt=2**63)]
Resource = Literal["businesses", "branches", "installations", "registers", "users"]
Collection = Literal[
    "businesses", "branches", "installations", "registers", "users", "audit"
]


class Input(BaseModel):
    """Reject unknown fields and implicit coercion from untrusted clients."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


def decode_private_key(raw: str) -> bytes:
    """Decode a strict 256-bit base64 or urlsafe-base64 key."""
    if not raw or len(raw) > 64 or not raw.isascii():
        raise ValueError("Invalid key encoding")
    normalized = raw.replace("-", "+").replace("_", "/")
    if len(normalized) % 4 == 1:
        raise ValueError("Invalid key encoding")
    normalized += "=" * ((4 - len(normalized) % 4) % 4)
    try:
        decoded = base64.b64decode(normalized, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid key encoding") from exc
    if len(decoded) != 32:
        raise ValueError("Private encryption key must be 32 bytes")
    return decoded


def decode_base64url(raw: str, *, max_len: int = 256) -> bytes:
    """Decode strict ASCII base64url bytes with optional standard padding."""
    if not raw or len(raw) > max_len or not raw.isascii():
        raise ValueError("Invalid base64url encoding")
    if any(ch in raw for ch in "+/\r\n\t "):
        raise ValueError("Invalid base64url characters")
    if len(raw) % 4 == 1:
        raise ValueError("Invalid base64url length")
    padded = raw + "=" * ((4 - len(raw) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid base64url encoding") from exc


def encode_base64url(data: bytes) -> str:
    """Encode raw bytes as unpadded ASCII base64url (RFC 7515 / RFC 8292)."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def decode_vapid_private_key(raw: str) -> ec.EllipticCurvePrivateKey:
    """Decode a 32-byte base64url P-256 VAPID private scalar."""
    secret_bytes = decode_base64url(raw, max_len=64)
    if len(secret_bytes) != 32:
        raise ValueError("VAPID private key must be 32 bytes")
    scalar = int.from_bytes(secret_bytes, "big")
    if scalar <= 0:
        raise ValueError("Invalid VAPID private scalar")
    try:
        return ec.derive_private_key(scalar, ec.SECP256R1())
    except ValueError as exc:
        raise ValueError("Invalid VAPID P-256 private scalar") from exc


def decode_vapid_public_key(raw: str) -> bytes:
    """Decode and validate an uncompressed 65-byte P-256 VAPID public key."""
    pub_bytes = decode_base64url(raw, max_len=128)
    if len(pub_bytes) != 65 or pub_bytes[0] != 0x04:
        raise ValueError("VAPID public key must be a 65-byte uncompressed P-256 point")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub_bytes)
    except ValueError as exc:
        raise ValueError("Invalid VAPID P-256 public point") from exc
    return pub_bytes


def _is_public_domain(host: str) -> bool:
    normalized = host.rstrip(".").lower()
    if not normalized or len(normalized) > 253:
        return False
    if normalized in {"localhost", "ip6-localhost", "ip6-loopback"}:
        return False
    if normalized.endswith(_PRIVATE_TLDS):
        return False
    try:
        ipaddress.ip_address(normalized)
    except ValueError:
        pass
    else:
        return False
    return bool(_PUBLIC_DOMAIN_RE.fullmatch(normalized))


def validate_push_subject(raw: str) -> str:
    """Validate an RFC 8292 VAPID sub claim (mailto: or public https:// URI)."""
    value = raw.strip()
    if (
        len(value) < 8
        or len(value) > 255
        or not value.isascii()
        or _CONTROL_CHAR_RE.search(value)
        or any(ch.isspace() for ch in value)
    ):
        raise ValueError("Invalid VAPID subject URI")
    if value.startswith("mailto:"):
        addr = value[7:]
        if addr.count("@") != 1:
            raise ValueError("Invalid mailto VAPID subject")
        local, domain = addr.split("@", 1)
        if (
            not _MAILTO_LOCAL_RE.fullmatch(local)
            or local.startswith(".")
            or local.endswith(".")
            or ".." in local
            or not _is_public_domain(domain)
        ):
            raise ValueError("Invalid mailto VAPID subject")
        return f"mailto:{local}@{domain.lower()}"
    if value.startswith("https://"):
        parsed = urlparse(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not _is_public_domain(parsed.hostname)
        ):
            raise ValueError("Invalid https VAPID subject")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Invalid port in VAPID subject") from exc
        if port is not None and port != 443:
            raise ValueError("HTTPS VAPID subject must use port 443")
        return value
    raise ValueError("VAPID subject must use mailto: or public https:// URI")


class PushCredentials(Input):
    """External VAPID P-256 keypair stored in an isolated 0600 JSON file."""

    credential_id: KeyId = "v1"
    private_key_d: SecretStr = Field(
        min_length=40, max_length=64, exclude=True, repr=False
    )
    public_key: str = Field(min_length=80, max_length=96)

    @model_validator(mode="after")
    def validate_keypair(self) -> "PushCredentials":
        """Ensure private_key_d and public_key form a matching SECP256R1 keypair."""
        private_key = decode_vapid_private_key(self.private_key_d.get_secret_value())
        expected_pub = private_key.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        supplied_pub = decode_vapid_public_key(self.public_key)
        if not hmac.compare_digest(expected_pub, supplied_pub):
            raise ValueError("VAPID public key does not match private key")
        self.public_key = encode_base64url(expected_pub)
        return self


class PushSettings(Input):
    """Per-installation optional Web Push (RFC 8291/8292/8030) adapter settings."""

    enabled: bool = False
    maturity: ChannelMaturity = "locally_tested"
    provider_name: str = Field(default="webpush", pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    subject: str = Field(min_length=8, max_length=255)
    credentials_file: Path
    ca_file: Path | None = None
    timeout_seconds: int = Field(default=10, ge=2, le=30)
    default_ttl_seconds: int = Field(default=86400, ge=60, le=604800)
    vapid_ttl_seconds: int = Field(default=43200, ge=300, le=82800)
    urgency: PushUrgency = "normal"
    allowed_endpoint_hosts: list[str] = Field(
        default_factory=lambda: list(DEFAULT_PUSH_ENDPOINT_HOSTS),
        min_length=1,
        max_length=16,
    )

    @field_validator("subject")
    @classmethod
    def valid_subject(cls, value: str) -> str:
        """Require a valid RFC 8292 mailto: or public https:// VAPID subject."""
        return validate_push_subject(value)

    @field_validator("credentials_file")
    @classmethod
    def absolute_credentials(cls, value: Path) -> Path:
        """Require an absolute path for VAPID credentials."""
        if not value.is_absolute():
            raise ValueError("Absolute push credentials path required")
        return value

    @field_validator("ca_file")
    @classmethod
    def absolute_ca(cls, value: Path | None) -> Path | None:
        """Require an absolute path for any custom CA bundle."""
        if value is not None and not value.is_absolute():
            raise ValueError("Absolute push CA file path required")
        return value

    @field_validator("allowed_endpoint_hosts")
    @classmethod
    def valid_hosts(cls, values: list[str]) -> list[str]:
        """Accept only valid public domain suffixes for external push endpoints."""
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in values:
            host = raw.strip().rstrip(".").lower()
            if not _is_public_domain(host):
                raise ValueError("Allowed push endpoint host must be a public domain")
            if host not in seen:
                seen.add(host)
                cleaned.append(host)
        if not cleaned:
            raise ValueError("At least one allowed push endpoint host is required")
        return cleaned


def validate_email_address(raw: str) -> str:
    """Validate an ASCII email address without folding distinct local parts."""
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


class SmtpCredentials(Input):
    """SMTP authentication secret material stored outside the SQLite database."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )

    credential_id: KeyId = "c1"
    username: str = Field(min_length=1, max_length=256, pattern=r"^[^\x00-\x1f\x7f]+$")
    password: SecretStr = Field(min_length=1, max_length=512, exclude=True, repr=False)


class SmtpSettings(Input):
    """Private SMTP email transport configuration for a single local installation."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )

    provider_name: str = Field(
        default="smtp",
        min_length=1,
        max_length=32,
        pattern=r"^[a-z0-9][a-z0-9_.-]{0,31}$",
    )
    maturity: ChannelMaturity = "locally_tested"
    host: str = Field(
        min_length=1, max_length=253, pattern=r"^[A-Za-z0-9][A-Za-z0-9.:-]*$"
    )
    port: int = Field(default=465, ge=1, le=65535)
    security: SmtpSecurity = "smtps"
    ca_file: Path | None = None
    local_hostname: str | None = Field(
        default=None,
        min_length=1,
        max_length=253,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]*$",
    )
    from_address: str = Field(min_length=3, max_length=254)
    from_name: Name | None = None
    reply_to: str | None = Field(default=None, min_length=3, max_length=254)
    envelope_from: str | None = Field(default=None, min_length=3, max_length=254)
    auth_required: bool = True
    credentials: SmtpCredentials | None = Field(default=None, exclude=True, repr=False)
    credentials_file: Path | None = None
    timeout_seconds: int = Field(default=15, ge=2, le=60)
    trust_smtp_hard_bounce: bool = False

    @field_validator("from_address")
    @classmethod
    def check_from_address(cls, value: str) -> str:
        """Require a valid sender email address without header control characters."""
        return validate_email_address(value)

    @field_validator("reply_to", "envelope_from")
    @classmethod
    def check_optional_email(cls, value: str | None) -> str | None:
        """Require valid optional Reply-To and envelope sender email addresses."""
        if value is None:
            return None
        return validate_email_address(value)

    @field_validator("from_name")
    @classmethod
    def check_from_name(cls, value: str | None) -> str | None:
        """Disallow header-breaking angle brackets or quotes in sender display names."""
        if value is None:
            return None
        if any(ch in _FORBIDDEN_DISPLAY_CHARS for ch in value):
            raise ValueError("Invalid characters in sender display name")
        return value

    @field_validator("ca_file", "credentials_file")
    @classmethod
    def check_absolute_path(cls, value: Path | None) -> Path | None:
        """Require absolute file paths for TLS CA bundles and SMTP credentials."""
        if value is not None and not value.is_absolute():
            raise ValueError("Absolute SMTP path required")
        return value

    @model_validator(mode="after")
    def check_auth_and_paths(self) -> "SmtpSettings":
        """Enforce unambiguous SMTP authentication secret custody."""
        if self.credentials is not None and self.credentials_file is not None:
            raise ValueError(
                "Configure either smtp credentials or credentials_file, not both"
            )
        if self.auth_required and (
            self.credentials is None and self.credentials_file is None
        ):
            raise ValueError(
                "SMTP authentication requires credentials or credentials_file"
            )
        if not self.auth_required and (
            self.credentials is not None or self.credentials_file is not None
        ):
            raise ValueError(
                "Do not supply SMTP credentials when auth_required is false"
            )
        return self


def validate_e164_phone(raw: str) -> str:
    """Validate a strict E.164 international phone number without formatting noise."""
    value = raw.strip()
    if not value or not value.isascii() or not _E164_PHONE_RE.fullmatch(value):
        raise ValueError("Invalid E.164 phone number")
    if value.startswith("+598") and (len(value) != 12 or value[4] == "0"):
        raise ValueError("Invalid +598 E.164 subscriber length")
    return value


def validate_https_base_url(raw: str) -> str:
    """Require an HTTPS host[:port] base URL with no path, query, fragment, or userinfo."""
    value = raw.strip()
    if (
        not value
        or len(value) > 255
        or not value.isascii()
        or _CONTROL_CHAR_RE.search(value)
        or any(ch.isspace() for ch in value)
    ):
        raise ValueError("Invalid HTTPS base URL")
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "HTTPS base URL must contain only scheme, host, and optional port"
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid port in HTTPS base URL") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Invalid port in HTTPS base URL")
    host = parsed.hostname.rstrip(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", host):
            raise ValueError("Invalid hostname in HTTPS base URL") from None
    return value.rstrip("/")


def _is_public_https_url(raw: str) -> bool:
    """Allow only public HTTPS callback URLs without credentials, query, or private hosts."""
    if (
        not raw
        or len(raw) > 256
        or not raw.isascii()
        or _CONTROL_CHAR_RE.search(raw)
        or any(ch.isspace() for ch in raw)
    ):
        return False
    parsed = urlparse(raw)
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


class SmsCredentials(Input):
    """External SMS gateway secrets kept out of SQLite and frontend bundles."""

    credential_id: KeyId = "c1"
    auth_username: str | None = Field(default=None, min_length=1, max_length=128)
    auth_secret: SecretStr = Field(
        min_length=8, max_length=256, exclude=True, repr=False
    )
    webhook_secret: SecretStr | None = Field(
        default=None, min_length=8, max_length=256, exclude=True, repr=False
    )

    @field_validator("auth_username")
    @classmethod
    def clean_username(cls, value: str | None) -> str | None:
        """Reject control characters in HTTP authentication usernames."""
        if value is None:
            return None
        if not value.isascii() or _CONTROL_CHAR_RE.search(value) or ":" in value:
            raise ValueError("Invalid SMS auth username")
        return value

    @field_validator("auth_secret", "webhook_secret")
    @classmethod
    def clean_secrets(cls, value: SecretStr | None) -> SecretStr | None:
        """Reject control characters in SMS provider secrets."""
        if value is None:
            return None
        raw = value.get_secret_value()
        if not raw or _CONTROL_CHAR_RE.search(raw):
            raise ValueError("Invalid SMS secret")
        return value


class BackupSettings(Input):
    """Where the scheduled copies go and when a missing one is worth a notice."""

    folder: Path
    copy_to: Path | None = None
    video_folder: Path | None = None
    keep: int = Field(default=14, ge=1, le=365)
    max_age_hours: int = Field(default=30, ge=2, le=720)

    @model_validator(mode="after")
    def check_folders(self) -> "BackupSettings":
        """Keep the three folders absolute and distinct."""
        paths = [p for p in (self.folder, self.copy_to, self.video_folder) if p]
        if not all(path.is_absolute() for path in paths):
            raise ValueError("Absolute backup folders required")
        if len({path.resolve() for path in paths}) != len(paths):
            raise ValueError("Backup folders must differ")
        return self


class OwnerSummary(Input):
    """When owners find the summary of the previous day, in local time."""

    hour: int = Field(default=8, ge=0, le=23)


class TelegramSettings(Input):
    """One Telegram chat per branch, reserved for its staff."""

    token_file: Path
    chats: dict[
        Identifier, Annotated[str, StringConstraints(pattern=r"^-?[0-9]{1,20}$")]
    ] = Field(min_length=1, max_length=200)
    owner_chat: Annotated[str, StringConstraints(pattern=r"^-?[0-9]{1,20}$")] | None = (
        None
    )
    language: Literal["es", "en"] = "es"
    maturity: ChannelMaturity = "locally_tested"
    api_base_url: str = "https://api.telegram.org"
    ca_file: Path | None = None
    timeout_seconds: int = Field(default=10, ge=2, le=30)

    @field_validator("api_base_url")
    @classmethod
    def check_base_url(cls, value: str) -> str:
        """Require an HTTPS address without a path or credentials."""
        return validate_https_base_url(value)

    @field_validator("token_file", "ca_file")
    @classmethod
    def check_file(cls, value: Path | None) -> Path | None:
        """Keep secret files independent of the working directory."""
        if value is not None and not value.is_absolute():
            raise ValueError("Absolute Telegram file path required")
        return value

    @model_validator(mode="after")
    def check_owner_chat(self) -> "TelegramSettings":
        """Keep the figures of the owner out of the chats of the staff."""
        if self.owner_chat in self.chats.values():
            raise ValueError("The owner chat cannot be a store chat")
        return self


class SmsSettings(Input):
    """Configurable HTTPS TLS SMS provider settings with cost and maturity gates."""

    provider: SmsProviderKind = "twilio_v2010"
    provider_name: str = Field(
        default="sms",
        min_length=1,
        max_length=32,
        pattern=r"^[a-z0-9][a-z0-9_.-]{0,31}$",
    )
    maturity: ChannelMaturity = "locally_tested"
    base_url: str = Field(min_length=9, max_length=255)
    ca_file: Path | None = None
    account_sid: str | None = Field(default=None, pattern=r"^AC[0-9a-fA-F]{32}$")
    from_number: str | None = Field(default=None, min_length=1, max_length=16)
    messaging_service_sid: str | None = Field(
        default=None, pattern=r"^MG[0-9a-fA-F]{32}$"
    )
    send_path: str | None = Field(default=None, max_length=256)
    status_path: str | None = Field(default=None, max_length=256)
    status_callback_url: str | None = Field(default=None, max_length=256)
    credentials: SmsCredentials | None = Field(default=None, exclude=True)
    credentials_file: Path | None = None
    timeout_seconds: int = Field(default=15, ge=2, le=60)
    max_segments: int = Field(default=2, ge=1, le=4)
    max_chars: int = Field(default=320, ge=70, le=640)
    gsm7_cost_optimize: bool = False
    trust_provider_invalid_number: bool = False
    estimated_segment_cost_minor: int = Field(default=0, ge=0, le=100_000)
    cost_currency: Literal["UYU", "USD", "BRL", "ARS", "EUR"] = "USD"

    @field_validator("base_url")
    @classmethod
    def check_base_url(cls, value: str) -> str:
        """Require TLS-only HTTPS base URL without embedded path or credentials."""
        return validate_https_base_url(value)

    @field_validator("from_number")
    @classmethod
    def check_sender(cls, value: str | None) -> str | None:
        """Accept either a strict E.164 number or a valid GSM alphanumeric sender ID."""
        if value is None:
            return None
        cleaned = value.strip()
        if cleaned.startswith("+"):
            return validate_e164_phone(cleaned)
        if not cleaned.isascii() or cleaned.endswith(" "):
            raise ValueError("Invalid SMS sender identifier")
        if not _ALPHANUMERIC_SENDER_RE.fullmatch(cleaned):
            raise ValueError("Invalid SMS sender identifier")
        return cleaned

    @field_validator("send_path", "status_path")
    @classmethod
    def check_path(cls, value: str | None) -> str | None:
        """Require normalized absolute API paths without traversal segments."""
        if value is None:
            return None
        if (
            not _SMS_PATH_RE.fullmatch(value)
            or ".." in value.split("/")
            or "//" in value
        ):
            raise ValueError("Invalid SMS API path")
        return value

    @field_validator("status_callback_url")
    @classmethod
    def check_callback_url(cls, value: str | None) -> str | None:
        """Allow only explicitly configured public HTTPS status callback URLs."""
        if value is None:
            return None
        if not _is_public_https_url(value):
            raise ValueError("Status callback URL must be a public HTTPS endpoint")
        return value

    @model_validator(mode="after")
    def validate_provider_contract(self) -> "SmsSettings":
        """Enforce provider-specific required fields and secret isolation."""
        if self.credentials is not None and self.credentials_file is not None:
            raise ValueError(
                "Configure either sms.credentials or sms.credentials_file, not both"
            )
        if self.credentials is None and self.credentials_file is None:
            raise ValueError("SMS credentials or credentials_file must be configured")
        if (
            self.credentials_file is not None
            and not self.credentials_file.is_absolute()
        ):
            raise ValueError("Absolute SMS credentials path required")
        if self.ca_file is not None and not self.ca_file.is_absolute():
            raise ValueError("Absolute SMS CA file path required")
        if self.provider == "twilio_v2010":
            if self.account_sid is None:
                raise ValueError("Twilio provider requires account_sid")
            if self.from_number is None and self.messaging_service_sid is None:
                raise ValueError(
                    "Twilio provider requires from_number or messaging_service_sid"
                )
            if self.from_number is not None and self.messaging_service_sid is not None:
                raise ValueError(
                    "Configure either from_number or messaging_service_sid, not both"
                )
            if self.send_path is not None or self.status_path is not None:
                raise ValueError(
                    "Twilio provider uses canonical v2010 endpoints; omit send_path/status_path"
                )
        else:
            if self.send_path is None:
                raise ValueError("Generic HTTPS SMS provider requires send_path")
            if self.account_sid is not None or self.messaging_service_sid is not None:
                raise ValueError(
                    "account_sid and messaging_service_sid apply only to twilio_v2010"
                )
        return self


class WhatsAppTemplateSpec(Input):
    """Approved Meta WhatsApp Business Cloud API template metadata for reward notices."""

    name: str = Field(min_length=1, max_length=512)
    language_code: str = Field(min_length=2, max_length=5)
    include_portal_url_param: bool = False

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        """Enforce Meta template naming rules (lowercase alphanumeric and underscore)."""
        if not value.isascii() or not _WA_TEMPLATE_NAME_RE.fullmatch(value):
            raise ValueError("Invalid WhatsApp template name")
        return value

    @field_validator("language_code")
    @classmethod
    def valid_language_code(cls, value: str) -> str:
        """Enforce Meta template language codes such as es, es_AR, en, or en_US."""
        if not value.isascii() or not _WA_LANGUAGE_CODE_RE.fullmatch(value):
            raise ValueError("Invalid WhatsApp template language code")
        return value


class WhatsAppAuthTemplateSpec(Input):
    """Approved Meta Authentication template metadata for single-use OTP delivery."""

    name: str = Field(min_length=1, max_length=512)
    language_code: str = Field(min_length=2, max_length=5)
    include_copy_code_button: bool = True

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        """Enforce Meta template naming rules (lowercase alphanumeric and underscore)."""
        if not value.isascii() or not _WA_TEMPLATE_NAME_RE.fullmatch(value):
            raise ValueError("Invalid WhatsApp authentication template name")
        return value

    @field_validator("language_code")
    @classmethod
    def valid_language_code(cls, value: str) -> str:
        """Enforce Meta template language codes such as es, es_AR, en, or en_US."""
        if not value.isascii() or not _WA_LANGUAGE_CODE_RE.fullmatch(value):
            raise ValueError("Invalid WhatsApp authentication template language code")
        return value


class WhatsAppCredentials(Input):
    """Official Meta WhatsApp Cloud API secrets kept out of SQLite and frontend bundles."""

    credential_id: KeyId = "c1"
    access_token: SecretStr = Field(
        min_length=20, max_length=512, exclude=True, repr=False
    )
    app_secret: SecretStr | None = Field(
        default=None, min_length=16, max_length=256, exclude=True, repr=False
    )

    @model_validator(mode="after")
    def validate_secrets(self) -> "WhatsAppCredentials":
        """Reject whitespace/control characters and reuse of access token as app secret."""
        token = self.access_token.get_secret_value()
        if (
            not token.isascii()
            or _CONTROL_CHAR_RE.search(token)
            or any(ch.isspace() for ch in token)
        ):
            raise ValueError("Invalid WhatsApp access token")
        if self.app_secret is not None:
            secret = self.app_secret.get_secret_value()
            if (
                not secret.isascii()
                or _CONTROL_CHAR_RE.search(secret)
                or any(ch.isspace() for ch in secret)
            ):
                raise ValueError("Invalid WhatsApp app secret")
            if hmac.compare_digest(token.encode("utf-8"), secret.encode("utf-8")):
                raise ValueError(
                    "WhatsApp app secret must differ from Cloud API access token"
                )
        return self


class WhatsAppSettings(Input):
    """Optional per-installation official Meta WhatsApp Business Cloud API settings."""

    provider_name: Annotated[
        str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]{0,31}$")
    ] = "whatsapp"
    maturity: ChannelMaturity = "locally_tested"
    api_base_url: str = "https://graph.facebook.com"
    api_version: str = "v23.0"
    phone_number_id: str = Field(min_length=5, max_length=32)
    business_account_id: str = Field(min_length=5, max_length=32)
    reward_templates: dict[WhatsAppNoticePurpose, dict[str, WhatsAppTemplateSpec]] = (
        Field(default_factory=dict)
    )
    auth_templates: dict[str, WhatsAppAuthTemplateSpec] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=10, ge=2, le=30)
    trust_provider_undeliverable: bool = False
    ca_file: Path | None = None
    credentials: WhatsAppCredentials | None = Field(default=None, exclude=True)
    credentials_file: Path | None = None

    @field_validator("api_base_url")
    @classmethod
    def valid_base_url(cls, value: str) -> str:
        """Require HTTPS host[:port] without plaintext HTTP, paths, or credentials."""
        return validate_https_base_url(value)

    @field_validator("api_version")
    @classmethod
    def valid_api_version(cls, value: str) -> str:
        """Require a supported Meta Graph API version (v19.0 through v29.9)."""
        cleaned = value.strip()
        if not cleaned.isascii() or not _WA_API_VERSION_RE.fullmatch(cleaned):
            raise ValueError("Invalid Meta Graph API version")
        return cleaned

    @field_validator("phone_number_id", "business_account_id")
    @classmethod
    def valid_numeric_id(cls, value: str) -> str:
        """Require numeric Meta WhatsApp Phone Number ID and WABA ID."""
        cleaned = value.strip()
        if not cleaned.isascii() or not _WA_NUMERIC_ID_RE.fullmatch(cleaned):
            raise ValueError("Invalid Meta numeric identifier")
        return cleaned

    @field_validator("ca_file", "credentials_file")
    @classmethod
    def absolute_paths(cls, value: Path | None) -> Path | None:
        """Require absolute filesystem paths for CA bundles and secret files."""
        if value is not None and not value.is_absolute():
            raise ValueError("Absolute path required for WhatsApp files")
        return value

    @model_validator(mode="after")
    def validate_whatsapp(self) -> "WhatsAppSettings":
        """Enforce single secret source and approved template declarations."""
        if (self.credentials is None) == (self.credentials_file is None):
            raise ValueError(
                "Configure either whatsapp.credentials or whatsapp.credentials_file"
            )
        if not self.reward_templates and not self.auth_templates:
            raise ValueError(
                "Configure at least one approved WhatsApp reward or auth template"
            )
        for purpose_map in self.reward_templates.values():
            if not purpose_map or len(purpose_map) > 16:
                raise ValueError(
                    "Each WhatsApp reward purpose must define 1 to 16 locale templates"
                )
            for locale_key in purpose_map:
                if not locale_key.isascii() or not _WA_LOCALE_KEY_RE.fullmatch(
                    locale_key
                ):
                    raise ValueError("Invalid WhatsApp locale key")
        if len(self.auth_templates) > 16:
            raise ValueError("At most 16 WhatsApp auth locale templates are allowed")
        for locale_key in self.auth_templates:
            if not locale_key.isascii() or not _WA_LOCALE_KEY_RE.fullmatch(locale_key):
                raise ValueError("Invalid WhatsApp auth locale key")
        return self


class PrivateKeyring(Input):
    """External key material for encrypted private customer records."""

    active_key_id: KeyId
    keys: dict[KeyId, SecretStr] = Field(min_length=1, max_length=16, exclude=True)

    @model_validator(mode="after")
    def validate_keys(self) -> "PrivateKeyring":
        """Require active key presence and valid 256-bit key material."""
        if self.active_key_id not in self.keys:
            raise ValueError("Active key identifier missing from keyring")
        for secret in self.keys.values():
            decode_private_key(secret.get_secret_value())
        return self


class CampaignComparison(Input):
    """Reviewed totals for a matched, concurrent and independently selected group."""

    organization: Identifier
    branch: Identifier
    version: int = Field(ge=1, le=10**9)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    first: int = Field(gt=0, lt=2**40)
    stop: int = Field(gt=0, lt=2**40)
    cutoff: int = Field(gt=0, lt=2**40)
    eligible: int = Field(ge=5, le=10**7)
    exposed: int = Field(ge=5, le=10**7)
    buyers: int = Field(ge=5, le=10**7)
    tickets: int = Field(ge=5, le=10**9)
    net: int = Field(ge=0, le=10**12)
    redeemed: int = Field(ge=0, le=10**7)
    control_eligible: int = Field(ge=5, le=10**7)
    control_buyers: int = Field(ge=5, le=10**7)
    control_net: int = Field(ge=0, le=10**12)
    # Same weekday mix, equal duration, oldest first. Denominators stay fixed.
    prior_net: list[int] = Field(min_length=4, max_length=12)
    prior_control_net: list[int] = Field(min_length=4, max_length=12)
    contribution_bps: int | None = Field(default=None, ge=0, le=10000)
    reward_cost: int | None = Field(default=None, ge=0, le=10**12)
    other_cost: int | None = Field(default=None, ge=0, le=10**12)
    matched: bool = False

    @model_validator(mode="after")
    def validate_totals(self) -> "CampaignComparison":
        """Reject inconsistent denominators, extrapolation and calendar windows."""
        if (
            not self.first < self.stop <= self.cutoff
            or self.exposed > self.eligible
            or self.buyers > min(self.eligible, self.tickets)
            or self.control_buyers > self.control_eligible
            # scores() retains only purchases with a positive net amount.
            or self.net < self.tickets
            or self.control_net < self.control_buyers
            or not self.eligible <= 2 * self.control_eligible <= 4 * self.eligible
            or len(self.prior_net) != len(self.prior_control_net)
            or any(
                not 0 <= n <= 10**12 for n in self.prior_net + self.prior_control_net
            )
        ):
            raise ValueError("Invalid comparison")
        return self


class CalendarDates(Input):
    """Local dates excluded from weekly comparisons."""

    excluded: list[str] = Field(default_factory=list, max_length=90)

    @field_validator("excluded")
    @classmethod
    def calendar(cls, values: list[str]) -> list[str]:
        """Accept canonical local dates only."""
        if any(date.fromisoformat(v).isoformat() != v for v in values):
            raise ValueError("Invalid local date")
        return values


class CalendarSnapshot(CalendarDates):
    """Calendar known at the beginning of the stated local day."""

    issued: str
    schedule: int = Field(ge=1, le=10**9)

    @field_validator("issued")
    @classmethod
    def issue_date(cls, value: str) -> str:
        """Require a sortable ISO local date."""
        return cls.calendar([value])[0]


class Forecast(CalendarDates):
    """Branch calendar for the optional weekly comparison."""

    hour: int | None = Field(default=None, ge=0, le=23)
    minimum: int = Field(default=4, ge=4, le=10)
    horizon: int = Field(default=1, ge=1, le=6)
    snapshots: list[CalendarSnapshot] = Field(default_factory=list, max_length=90)

    @model_validator(mode="after")
    def timeline(self) -> "Forecast":
        """Reject ambiguous revisions and mixing historical and static dates."""
        if (self.excluded and self.snapshots) or any(
            a.issued >= b.issued or a.schedule > b.schedule
            for a, b in zip(self.snapshots, self.snapshots[1:])
        ):
            raise ValueError("Invalid calendar timeline")
        return self

    def as_of(self, target: date) -> CalendarSnapshot | None:
        """Use only calendar information available before the prediction horizon."""
        cutoff = (target - timedelta(days=self.horizon)).isoformat()
        return next((s for s in reversed(self.snapshots) if s.issued <= cutoff), None)


class Settings(Input):
    """Private deployment configuration for a single local process."""

    database: Path
    origin: str
    secret: SecretStr = Field(min_length=32, exclude=True)
    setup_token: SecretStr | None = Field(
        default=None, min_length=32, max_length=256, exclude=True
    )
    session_seconds: int = Field(default=28800, ge=300, le=86400)
    auth_per_minute: int = Field(default=30, ge=2, le=300)
    min_free_mb: int = Field(default=256, ge=1, le=1048576)
    customers: bool = False
    private_profiles: bool = False
    private_keyring: PrivateKeyring | None = Field(default=None, exclude=True)
    private_keyring_file: Path | None = None
    private_photos_dir: Path | None = None
    private_photo_quota_mb: int = Field(default=64, ge=1, le=4096)
    reward_dispatcher: bool = False
    push: PushSettings | None = None
    smtp: SmtpSettings | None = None
    sms: SmsSettings | None = None
    whatsapp: WhatsAppSettings | None = None
    sales: bool = False
    campaign_comparisons: dict[Identifier, CampaignComparison] = Field(
        default_factory=dict, max_length=128
    )
    campaign_outcomes: list[Identifier] = Field(default_factory=list, max_length=128)
    queues: dict[Identifier, QueueSample] = Field(default_factory=dict, max_length=128)
    forecasts: dict[Identifier, Forecast] = Field(default_factory=dict, max_length=128)
    synthetic_assistance: bool = False
    team: bool = False
    portal_origin: str | None = None
    callback_origin: str | None = None
    telegram: TelegramSettings | None = None
    backup: BackupSettings | None = None
    owner_summary: OwnerSummary | None = None

    @model_validator(mode="after")
    def boundaries(self) -> "Settings":
        """Isolate browser credentials and require enabled customer operations."""
        if self.portal_origin is not None:
            self.validate_origin(self.portal_origin)
            if (
                not self.sales
                or not self.customers
                or self.portal_origin.split(":")[1].rstrip(".")
                == self.origin.split(":")[1].rstrip(".")
            ):
                raise ValueError(
                    "A separate portal hostname and enabled sales and customers are required"
                )
        if self.callback_origin is not None:
            self.validate_origin(self.callback_origin)
            if self.callback_origin in (self.origin, self.portal_origin):
                raise ValueError("A separate callback hostname is required")
        if self.backup is not None:
            folder = self.backup.folder.resolve()
            web_root = (Path(__file__).resolve().parent / "web").resolve()
            photos = self.private_photos_dir
            if folder.is_relative_to(web_root) or (
                photos is not None and folder.is_relative_to(photos.resolve())
            ):
                raise ValueError("Backup folder must stay outside photos and web roots")
        if self.private_profiles and not self.customers:
            raise ValueError("Enabled customers are required for private profiles")
        if self.private_keyring is not None and self.private_keyring_file is not None:
            raise ValueError(
                "Configure either private_keyring or private_keyring_file, not both"
            )
        if self.private_keyring_file is not None:
            if not self.private_keyring_file.is_absolute():
                raise ValueError("Absolute private keyring path required")
            if self.private_keyring_file.resolve() == self.database.resolve():
                raise ValueError("Private keyring must be separate from database")
        if self.private_photos_dir is not None:
            if not self.private_photos_dir.is_absolute():
                raise ValueError("Absolute private photos directory required")
            photos_resolved = self.private_photos_dir.resolve()
            db_resolved = self.database.resolve()
            if photos_resolved == db_resolved or db_resolved.is_relative_to(
                photos_resolved
            ):
                raise ValueError(
                    "Private photos directory must stay separate from database"
                )
            if self.private_keyring_file is not None:
                keyring_resolved = self.private_keyring_file.resolve()
                if (
                    photos_resolved == keyring_resolved
                    or keyring_resolved.is_relative_to(photos_resolved)
                    or photos_resolved.is_relative_to(keyring_resolved)
                ):
                    raise ValueError(
                        "Private photos directory must stay separate from keyring"
                    )
            web_root = (Path(__file__).resolve().parent / "web").resolve()
            if photos_resolved.is_relative_to(web_root):
                raise ValueError(
                    "Private photos directory must stay outside public web roots"
                )
        if self.private_keyring is not None:
            session_secret = self.secret.get_secret_value().encode("utf-8")
            for key_secret in self.private_keyring.keys.values():
                raw = key_secret.get_secret_value().encode("utf-8")
                if hmac.compare_digest(raw, session_secret):
                    raise ValueError(
                        "Private encryption keys must differ from session secret"
                    )
        if self.push is not None:
            db_resolved = self.database.resolve()
            web_root = (Path(__file__).resolve().parent / "web").resolve()
            creds_resolved = self.push.credentials_file.resolve()
            if creds_resolved == db_resolved:
                raise ValueError("Push credentials must be separate from database")
            if creds_resolved.is_relative_to(web_root):
                raise ValueError("Push credentials must stay outside public web roots")
            if self.private_keyring_file is not None and (
                creds_resolved == self.private_keyring_file.resolve()
            ):
                raise ValueError(
                    "Push credentials must be separate from private keyring"
                )
            if self.private_photos_dir is not None:
                photos_resolved = self.private_photos_dir.resolve()
                if creds_resolved == photos_resolved or creds_resolved.is_relative_to(
                    photos_resolved
                ):
                    raise ValueError(
                        "Push credentials must stay outside private photos directory"
                    )
            if self.push.ca_file is not None:
                ca_resolved = self.push.ca_file.resolve()
                if ca_resolved in (db_resolved, creds_resolved):
                    raise ValueError(
                        "Push CA bundle must be separate from database and credentials"
                    )
                if ca_resolved.is_relative_to(web_root):
                    raise ValueError(
                        "Push CA bundle must stay outside public web roots"
                    )
                if self.private_keyring_file is not None and (
                    ca_resolved == self.private_keyring_file.resolve()
                ):
                    raise ValueError(
                        "Push CA bundle must be separate from private keyring"
                    )
                if self.private_photos_dir is not None:
                    photos_resolved = self.private_photos_dir.resolve()
                    if ca_resolved == photos_resolved or ca_resolved.is_relative_to(
                        photos_resolved
                    ):
                        raise ValueError(
                            "Push CA bundle must stay outside private photos directory"
                        )
        if self.smtp is not None:
            db_resolved = self.database.resolve()
            web_root = (Path(__file__).resolve().parent / "web").resolve()
            if self.smtp.credentials_file is not None:
                creds_resolved = self.smtp.credentials_file.resolve()
                if creds_resolved == db_resolved:
                    raise ValueError(
                        "SMTP credentials file must stay separate from database"
                    )
                if creds_resolved.is_relative_to(web_root):
                    raise ValueError(
                        "SMTP credentials file must stay outside public web roots"
                    )
                if (
                    self.private_keyring_file is not None
                    and creds_resolved == self.private_keyring_file.resolve()
                ):
                    raise ValueError(
                        "SMTP credentials file must stay separate from private keyring"
                    )
                if self.private_photos_dir is not None:
                    photos_resolved = self.private_photos_dir.resolve()
                    if (
                        creds_resolved == photos_resolved
                        or creds_resolved.is_relative_to(photos_resolved)
                    ):
                        raise ValueError(
                            "SMTP credentials file must stay separate from private photos"
                        )
            if self.smtp.ca_file is not None:
                ca_resolved = self.smtp.ca_file.resolve()
                if ca_resolved == db_resolved:
                    raise ValueError("SMTP CA file must stay separate from database")
                if (
                    self.private_keyring_file is not None
                    and ca_resolved == self.private_keyring_file.resolve()
                ):
                    raise ValueError(
                        "SMTP CA file must stay separate from private keyring"
                    )
                if (
                    self.smtp.credentials_file is not None
                    and ca_resolved == self.smtp.credentials_file.resolve()
                ):
                    raise ValueError(
                        "SMTP CA file must stay separate from SMTP credentials"
                    )
            if self.smtp.credentials is not None:
                session_secret = self.secret.get_secret_value().encode("utf-8")
                smtp_secret = self.smtp.credentials.password.get_secret_value().encode(
                    "utf-8"
                )
                if hmac.compare_digest(smtp_secret, session_secret):
                    raise ValueError("SMTP password must differ from session secret")
        if self.sms is not None:
            db_resolved = self.database.resolve()
            web_root = (Path(__file__).resolve().parent / "web").resolve()
            if self.sms.credentials_file is not None:
                creds_resolved = self.sms.credentials_file.resolve()
                if creds_resolved == db_resolved:
                    raise ValueError("SMS credentials must stay separate from database")
                if (
                    self.private_keyring_file is not None
                    and creds_resolved == self.private_keyring_file.resolve()
                ):
                    raise ValueError(
                        "SMS credentials must stay separate from private keyring"
                    )
                if (
                    self.private_photos_dir is not None
                    and creds_resolved.is_relative_to(self.private_photos_dir.resolve())
                ):
                    raise ValueError(
                        "SMS credentials must stay separate from private photos"
                    )
                if creds_resolved.is_relative_to(web_root):
                    raise ValueError(
                        "SMS credentials must stay outside public web roots"
                    )
            if self.sms.ca_file is not None:
                ca_resolved = self.sms.ca_file.resolve()
                if (
                    self.sms.credentials_file is not None
                    and ca_resolved == self.sms.credentials_file.resolve()
                ):
                    raise ValueError(
                        "SMS CA file must stay separate from SMS credentials"
                    )
            if self.sms.credentials is not None:
                session_secret = self.secret.get_secret_value().encode("utf-8")
                auth_secret = (
                    self.sms.credentials.auth_secret.get_secret_value().encode("utf-8")
                )
                if hmac.compare_digest(auth_secret, session_secret):
                    raise ValueError("SMS auth secret must differ from session secret")
                if self.sms.credentials.webhook_secret is not None:
                    wh_secret = (
                        self.sms.credentials.webhook_secret.get_secret_value().encode(
                            "utf-8"
                        )
                    )
                    if hmac.compare_digest(wh_secret, session_secret):
                        raise ValueError(
                            "SMS webhook secret must differ from session secret"
                        )
        if self.whatsapp is not None:
            db_resolved = self.database.resolve()
            if self.whatsapp.credentials_file is not None:
                wa_creds_resolved = self.whatsapp.credentials_file.resolve()
                if wa_creds_resolved == db_resolved:
                    raise ValueError(
                        "WhatsApp credentials must stay separate from database"
                    )
                if (
                    self.private_keyring_file is not None
                    and wa_creds_resolved == self.private_keyring_file.resolve()
                ):
                    raise ValueError(
                        "WhatsApp credentials must stay separate from private keyring"
                    )
                if self.private_photos_dir is not None:
                    photos_resolved = self.private_photos_dir.resolve()
                    if (
                        wa_creds_resolved == photos_resolved
                        or wa_creds_resolved.is_relative_to(photos_resolved)
                    ):
                        raise ValueError(
                            "WhatsApp credentials must stay separate from private photos"
                        )
                web_root = (Path(__file__).resolve().parent / "web").resolve()
                if wa_creds_resolved.is_relative_to(web_root):
                    raise ValueError(
                        "WhatsApp credentials must stay outside public web roots"
                    )
            if self.whatsapp.ca_file is not None:
                ca_resolved = self.whatsapp.ca_file.resolve()
                if (
                    self.whatsapp.credentials_file is not None
                    and ca_resolved == self.whatsapp.credentials_file.resolve()
                ):
                    raise ValueError(
                        "WhatsApp CA file must stay separate from WhatsApp credentials"
                    )
            if self.whatsapp.credentials is not None:
                session_secret = self.secret.get_secret_value().encode("utf-8")
                wa_token = (
                    self.whatsapp.credentials.access_token.get_secret_value().encode(
                        "utf-8"
                    )
                )
                if hmac.compare_digest(wa_token, session_secret):
                    raise ValueError(
                        "WhatsApp access token must differ from session secret"
                    )
                if self.whatsapp.credentials.app_secret is not None:
                    wa_app_secret = (
                        self.whatsapp.credentials.app_secret.get_secret_value().encode(
                            "utf-8"
                        )
                    )
                    if hmac.compare_digest(wa_app_secret, session_secret):
                        raise ValueError(
                            "WhatsApp app secret must differ from session secret"
                        )
        return self

    insights: Limits | None = None
    mqtt: MqttSettings | None = None

    @field_validator("origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        """Require a fixed HTTPS origin with no path or credentials."""
        if not re.fullmatch(r"https://[a-z0-9][a-z0-9.-]*(?::[1-9][0-9]{0,4})?", value):
            raise ValueError("Invalid HTTPS origin")
        return value

    @field_validator("database")
    @classmethod
    def absolute(cls, value: Path) -> Path:
        """Avoid creating a new database after an accidental directory change."""
        if not value.is_absolute():
            raise ValueError("Absolute database path required")
        return value


class Setup(Input):
    """One-time provisioning input."""

    token: SecretStr = Field(max_length=256)
    name: Name
    username: Username
    password: Password


class Login(Input):
    """Organization-scoped staff credentials."""

    organization_id: Identifier
    username: Username
    password: Password


class OrganizationUpdate(Input):
    """Organization defaults for future business operations."""

    name: Name
    version: Version
    currency: Literal["UYU", "USD", "BRL", "ARS", "EUR"]
    timezone: str = Field(max_length=64)

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        """Accept installed time zones only."""
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown time zone") from exc
        return value


class Business(Input):
    """Top-level business creation."""

    name: Name


class Branch(Business):
    """Scope a branch to an existing business."""

    business_id: Identifier


class Device(Business):
    """Scope an installation or register to a branch."""

    branch_id: Identifier


class Rename(Business):
    """Keep parent ownership fixed when renaming a resource."""

    version: Version


class Grant(Input):
    """Branch roles require an explicit single branch."""

    role: Literal["admin", "manager", "cashier", "seller"]
    branch_id: Identifier | None = None

    @model_validator(mode="after")
    def check_branch(self) -> "Grant":
        """Reject grants with ambiguous scope."""
        if (self.role == "admin") != (self.branch_id is None):
            raise ValueError("Invalid branch assignment")
        return self


class NewUser(Grant):
    """Initial local account."""

    username: Username
    password: Password


class EditUser(Grant):
    """Authority or credential change invalidates all target sessions."""

    active: bool
    version: Version
    password: Password | None = None


class Integration(Input):
    """Owner approval for the configured source."""

    enabled: bool
