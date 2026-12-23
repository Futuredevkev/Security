"""Validated local configuration and administrative inputs."""

import base64
import binascii
import hmac
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal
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
SmtpSecurity = Literal["smtps", "starttls"]
_LOCAL_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$")
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_TLD_RE = re.compile(r"^[a-z]{2,63}$")
_FORBIDDEN_DISPLAY_CHARS = frozenset('<>\\"')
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
    smtp: SmtpSettings | None = None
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
