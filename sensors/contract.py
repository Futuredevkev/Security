"""Strict, vendor-independent read-only profiles for synthetic telemetry."""

from typing import Literal, Protocol, Self

from pydantic import ConfigDict, Field, model_validator

from frigate.security_alerts.config import Name, SecurityAlertsConfig, Settings

CRITICAL = frozenset("panic duress smoke gas fire flood emergency".split())
STATES: dict[str, frozenset[str]] = {}
for names, values in [
    ("contact shutter gate barrier", "open closed held_open"),
    ("vibration glass beam pir dual presence motion video digital", "active clear"),
    ("partition", "armed disarmed"),
    ("zone", "alarm restored bypass"),
    ("wire", "short cut"),
    ("mains ups network backup camera recording", "up down"),
    ("obstruction", "blocked clear"),
    ("intercom", "ring idle"),
    ("access", "accepted denied forced"),
    ("lock", "locked unlocked"),
    ("siren light relay", "on off"),
    ("heartbeat segment", "valid"),
    (" ".join(CRITICAL), "alarm restored"),
]:
    for name in names.split():
        STATES[name] = frozenset(values.split())
# Unit, valid bounds and default alarm thresholds (inclusive).
METRICS = {
    "battery": ("percent", 0, 100, 20, None),
    "link": ("percent", 0, 100, 15, None),
    "temperature": ("C", -80, 180, None, 55),
    "storage": ("percent_free", 0, 100, 10, None),
    "retention": ("hours", 0, 100000, 24, None),
    "backlog": ("items", 0, 10000000, None, 100),
    "clock": ("seconds", -86400, 86400, -5, 5),
}
HEALTH = frozenset(
    "unknown normal alarm fault tamper out_of_service offline inhibited maintenance".split()
)
TRIGGERS = frozenset(
    "alarm fault tamper offline inhibited out_of_service open held_open active bypass short cut down blocked denied forced".split()
)


class Strict(Settings):
    model_config = ConfigDict(strict=True, frozen=True)


class Profile(Strict):
    protocol: Name
    vendor: Name
    model: Name
    firmware: Name
    capabilities: frozenset[Name] = Field(min_length=1)

    @model_validator(mode="after")
    def _known(self) -> Self:
        if self.capabilities - STATES.keys() - METRICS.keys():
            raise ValueError("Unknown capability")
        return self


class Device(Strict):
    gateway: Name
    partition: Name
    zone: Name
    profile: Profile


class Site(Strict):
    organization: Name
    location: Name
    installation: Name

    @property
    def key(self) -> str:
        """Return the immutable storage namespace."""
        return f"{self.organization}/{self.location}/{self.installation}"


class Rulebook(Strict):
    version: Name
    zones: dict[Name, Literal["low", "medium", "high"]] = Field(
        default_factory=dict, max_length=256
    )
    window: int = Field(default=10, ge=1, le=60)
    supervision: int = Field(default=60, ge=5, le=3600)
    schedule: SecurityAlertsConfig = Field(
        default_factory=lambda: SecurityAlertsConfig(
            base_mode="armed_away", timezone="America/Montevideo"
        )
    )

    @model_validator(mode="after")
    def _offline(self) -> Self:
        s = self.schedule
        if (
            s.enabled
            or not s.dry_run
            or any(
                (
                    s.voice,
                    s.relay,
                    s.telegram,
                    s.email,
                    s.webhook,
                    s.public_url,
                    s.wan_url,
                    s.rules,
                    s.authorized_faces,
                )
            )
        ):
            raise ValueError("Only offline schedules are supported")
        return self


class Signal(Strict):
    version: int = Field(ge=1, le=1)
    device: Name
    event: Name
    capability: Name
    epoch: int = Field(ge=0, le=2**31 - 1)
    sequence: int = Field(ge=0, le=2**53 - 1)
    utc: float = Field(ge=0, le=4102444800)
    quality: Literal["synced", "uncertain"]
    state: Name | None = None
    value: float | None = None
    unit: Name | None = None

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if self.capability not in STATES and self.capability not in METRICS:
            raise ValueError("Unknown capability")
        if self.state is not None:
            if (
                self.value is not None
                or self.unit is not None
                or self.state not in HEALTH | STATES.get(self.capability, frozenset())
            ):
                raise ValueError("Invalid state")
        else:
            if self.capability not in METRICS:
                raise ValueError("Missing state")
            unit, low, high, _, _ = METRICS[self.capability]
            if self.unit != unit or self.value is None or not low <= self.value <= high:
                raise ValueError("Invalid measurement")
        return self

    def abnormal(self) -> bool:
        """Apply capability-specific thresholds."""
        if self.value is None:
            return self.state in TRIGGERS
        _, _, _, low, high = METRICS[self.capability]
        return (low is not None and self.value <= low) or (
            high is not None and self.value >= high
        )


class Adapter(Protocol):
    def decode(self, payload: bytes) -> Signal:
        """Convert one bounded frame to validated telemetry."""
        ...


class JsonPanel:
    def decode(self, payload: bytes) -> Signal:
        """Parse the synthetic panel v1 wire format."""
        return Signal.model_validate_json(payload)
