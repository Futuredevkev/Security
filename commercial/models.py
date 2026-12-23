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
SmsProviderKind = Literal["twilio_v2010", "generic_https"]
_E164_PHONE_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
_ALPHANUMERIC_SENDER_RE = re.compile(r"^(?=.*[A-Za-z])[A-Za-z0-9][A-Za-z0-9 ]{0,10}$")
_SMS_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%-]{1,255}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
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
    sms: SmsSettings | None = None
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
