"""Validated local configuration and administrative inputs."""

import re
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


class Forecast(Input):
    """Branch calendar for the optional weekly comparison."""

    hour: int | None = Field(default=None, ge=0, le=23)
    minimum: int = Field(default=4, ge=4, le=10)
    horizon: int = Field(default=1, ge=1, le=6)
    excluded: list[str] = Field(default_factory=list, max_length=90)

    @field_validator("excluded")
    @classmethod
    def calendar(cls, values: list[str]) -> list[str]:
        """Accept canonical local dates only."""
        from datetime import date

        if any(date.fromisoformat(v).isoformat() != v for v in values):
            raise ValueError("Invalid local date")
        return values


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
    sales: bool = False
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
