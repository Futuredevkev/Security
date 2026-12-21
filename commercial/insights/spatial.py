"""Offline projection of calibrated, anonymous hourly zone counters."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..models import Identifier


class Scope(BaseModel):
    """Bind a single disjoint calibration to one authorized source and UTC hour."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    organization: Identifier
    installation: Identifier
    source: Identifier
    plan: Identifier
    hour: int = Field(ge=0, multiple_of=3600)


class Counter(BaseModel):
    """Count crossings only within independently certified minutes."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    minutes: int = Field(ge=0, le=60)
    crossings: int = Field(ge=0, le=1000000)


Cell = Annotated[int, Field(ge=0, le=255)]


class Frame(BaseModel):
    """One counter per cell, indexed in row-major order on a 16 by 16 grid."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    scope: Scope
    counters: dict[Cell, Counter] = Field(max_length=256)


class Reading(BaseModel):
    """Expose a rate only for sufficiently observed, authorized cells."""

    cell: int
    state: Literal["uncovered", "insufficient", "measured"]
    minutes: int
    hourly_rate: float | None = None


def project(frame: Frame, expected: Scope, allowed: frozenset[int]) -> list[Reading]:
    """Apply the trusted plan mask before projection. Never combine sources."""
    if frame.scope != expected or not allowed or not allowed <= frozenset(range(256)):
        raise ValueError("Invalid calibration or scope")
    rows = []
    for cell in sorted(allowed):
        counter = frame.counters.get(cell)
        if not counter or not counter.minutes:
            rows.append(Reading(cell=cell, state="uncovered", minutes=0))
        elif counter.minutes < 30 or 0 < counter.crossings < 5:
            rows.append(
                Reading(cell=cell, state="insufficient", minutes=counter.minutes)
            )
        else:
            rows.append(
                Reading(
                    cell=cell,
                    state="measured",
                    minutes=counter.minutes,
                    hourly_rate=round(60 * counter.crossings / counter.minutes, 2),
                )
            )
    return rows
