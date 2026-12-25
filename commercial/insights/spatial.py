"""Offline projection of calibrated, anonymous hourly zone counters."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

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

    @model_validator(mode="after")
    def require_observation_time(self) -> Self:
        """Reject contradictory counts instead of reporting a quiet interval."""
        if self.crossings and not self.minutes:
            raise ValueError("Crossings require verified observation time")
        return self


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


def _valid_cells(cells: frozenset[int]) -> bool:
    # Python set membership alone treats True and 1 as the same cell.
    return isinstance(cells, frozenset) and all(
        type(cell) is int and 0 <= cell < 256 for cell in cells
    )


def project_zones(
    frame: Frame,
    expected: Scope,
    zones: tuple[frozenset[int], ...],
    excluded: frozenset[int],
) -> list[Reading]:
    """Project one trusted plan without merging overlapping zone counts.

    The caller supplies the authorized geometry and exclusions separately
    from counters. Overlap invalidates the plan even in a hidden area.
    """
    if not _valid_cells(excluded):
        raise ValueError("Invalid privacy mask")
    visible: set[int] = set()
    for zone in zones:
        if not zone or not _valid_cells(zone) or not visible.isdisjoint(zone):
            raise ValueError("Expected disjoint calibrated zones")
        visible.update(zone)
    return project(frame, expected, frozenset(visible.difference(excluded)))


def project(frame: Frame, expected: Scope, allowed: frozenset[int]) -> list[Reading]:
    """Apply the trusted plan mask before projection. Never combine sources."""
    if frame.scope != expected or not allowed or not _valid_cells(allowed):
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
