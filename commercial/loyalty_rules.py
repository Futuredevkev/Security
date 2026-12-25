"""Closed, deterministic loyalty policy evaluated in integer units."""

from datetime import datetime
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import Field, StringConstraints, model_validator

from .models import Input, Name
from .store import Row

Slug = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,32}$")]
Points = Annotated[int, Field(ge=0, le=1000000)]
Amount = Annotated[int, Field(ge=0, le=10**12)]
Multiplier = Annotated[int, Field(ge=10000, le=100000)]
Days = Annotated[int, Field(ge=0, le=3650)]


class Tier(Input):
    """An independently evaluated rolling spend threshold."""

    name: Name
    min_spend: Amount
    multiplier: Multiplier = 10000
    days: Days = 0
    grace_days: Days = 0


class Promotion(Input):
    """UTC half-open eligibility with local ISO weekdays."""

    id: Slug
    name: Name
    start: int = Field(ge=0, le=253402214400)
    end: int = Field(ge=1, le=253402214400)
    weekdays: list[Annotated[int, Field(ge=1, le=7)]] = Field(
        default_factory=lambda: list(range(1, 8)), min_length=1, max_length=7
    )
    priority: int = Field(default=0, ge=0, le=999)
    exclusive: bool = False
    birthday: bool = False
    inactivity_days: Days = 0
    sku: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_.-]{1,48}$")
    multiplier: Multiplier = 10000
    bonus: Points = 0
    min_spend: Amount = 0
    tier: Name | None = None
    branch_id: Annotated[str, StringConstraints(pattern="^[0-9a-f]{32}$")] | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> Self:
        """Reject invalid activation windows."""
        if self.start >= self.end or len(set(self.weekdays)) != len(self.weekdays):
            raise ValueError("Invalid promotion schedule")
        return self


class Reward(Input):
    """Lifetime stock ceiling for a stable reward reference."""

    id: Slug
    name: Name
    kind: Literal["coupon", "product", "discount", "benefit"]
    cost: int = Field(ge=1, le=1000000)
    stock: int = Field(ge=0, le=10**9)
    days: int = Field(default=30, ge=1, le=3650)
    tier: Name | None = None


class Program(Input):
    """A bounded price and eligibility table, never executable input."""

    name: Name = "Club"
    unit: int = Field(default=10000, ge=1, le=10**12)
    points: Points = 1
    rounding: Literal["floor", "half_up"] = "floor"
    expiry_days: Days = 0
    visit_points: Points = 0
    referral_points: Points = 0
    limit: int = Field(default=1000000, ge=1, le=1000000)
    frequency: int = Field(default=0, ge=0, le=10000)
    frequency_points: Points = 0
    daily_limit: Points = 0
    monthly_limit: Points = 0
    tiers: list[Tier] = Field(default_factory=list, max_length=10)
    promotions: list[Promotion] = Field(default_factory=list, max_length=32)
    rewards: list[Reward] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def validate_catalog(self) -> Self:
        """Reject ambiguous references and inconsistent frequency incentives."""
        names = {t.name for t in self.tiers}
        if (
            len(names) != len(self.tiers)
            or len({t.min_spend for t in self.tiers}) != len(self.tiers)
            or len({p.id for p in self.promotions}) != len(self.promotions)
            or len({r.id for r in self.rewards}) != len(self.rewards)
            or any(
                item.tier is not None and item.tier not in names
                for item in self.promotions
            )
            or any(
                item.tier is not None and item.tier not in names
                for item in self.rewards
            )
            or bool(self.frequency) != bool(self.frequency_points)
        ):
            raise ValueError("Inconsistent program")
        return self


def evaluate(
    config: Program,
    amount: int,
    ts: int,
    timezone: str,
    branch_id: str,
    tier: str | None,
    ordinal: int,
    *,
    birthday: bool = False,
    inactive_days: int = 0,
    skus: list[str] | None = None,
    permitted: list[str] | None = None,
    cap: int = 1000000,
) -> Row:
    """Compute a reproducible award using pre-sale tier and purchase ordinal."""
    weekday = datetime.fromtimestamp(ts, ZoneInfo(timezone)).isoweekday()
    rate = next((t.multiplier for t in config.tiers if t.name == tier), 10000)
    bonus = (
        config.frequency_points
        if config.frequency and ordinal % config.frequency == 0
        else 0
    )
    if permitted is None:
        permitted = [
            p.id
            for p in config.promotions
            if (not p.birthday or birthday)
            and p.inactivity_days <= inactive_days
            and (not p.sku or p.sku in (skus or []))
        ]
    applied: list[str] = []
    for p in sorted(config.promotions, key=lambda x: (-x.priority, x.id)):
        if not (
            p.id in permitted
            and p.start <= ts < p.end
            and weekday in p.weekdays
            and amount >= p.min_spend
            and p.tier in (None, tier)
            and p.branch_id in (None, branch_id)
        ):
            continue
        if p.exclusive and applied:
            continue
        applied.append(p.id)
        rate += p.multiplier - 10000
        bonus += p.bonus
        if p.exclusive:
            break
    denominator = config.unit * 10000
    numerator = amount * config.points * rate
    rounded = (
        numerator + (denominator // 2 if config.rounding == "half_up" else 0)
    ) // denominator
    return dict(
        points=min(config.limit, cap, rounded + bonus) if amount else 0,
        detail=dict(
            amount=amount,
            tier=tier,
            ordinal=ordinal,
            weekday=weekday,
            promotions=applied,
            permitted=permitted,
            cap=cap,
            rate=rate,
            bonus=bonus,
            rounding=config.rounding,
            limit=config.limit,
        ),
    )
