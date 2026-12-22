"""Bounded calendar rollups over five-minute evidence, never raw observations."""

import hashlib
import sqlite3
from datetime import date, datetime, timedelta
from operator import add
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from ..models import Identifier
from ..service import Refusal
from ..store import Row


class Window(BaseModel):
    """Inclusive final business date and an equal preceding comparison."""

    model_config = ConfigDict(extra="forbid")
    installation_id: Identifier
    end: date | None = None
    days: int = Field(default=7, ge=1, le=366)
    period: Literal["hour", "day", "week", "month"] = "day"
    calibration: bool = False
    access_id: Identifier | None = None
    limit: int = Field(default=50, ge=1, le=100)
    access_offset: int = Field(default=0, ge=0, le=1000000)
    offset: int = Field(default=0, ge=0, le=10000)


def label(local: datetime, day: date, period: str) -> str:
    """Distinguish repeated civil hours by offset."""
    if period == "hour":
        return local.isoformat(timespec="hours")
    if period == "month":
        return day.strftime("%Y-%m")
    if period == "week":
        return (day - timedelta(days=day.weekday())).isoformat()
    return day.isoformat()


class Totals:
    """Accumulate counts and duration numerators without retaining history rows."""

    fields = (
        "entries",
        "exits",
        "visits",
        "samples",
        "late",
        "gaps",
        "incomplete",
        "ambiguous",
        "visit_seconds",
        "dwell_seconds",
    )

    def __init__(self) -> None:
        self.values = [0.0] * len(self.fields)

    def add(self, values: tuple[float, ...]) -> None:
        """Accumulate the numeric projection in query order."""
        self.values = list(map(add, self.values, values))

    def result(self) -> Row:
        """Return weighted means only where sufficient evidence exists."""
        values = dict(zip(self.fields, self.values, strict=True))
        totals: Row = {k: int(v) for k, v in values.items()}
        for field, count in (("visit_seconds", "visits"), ("dwell_seconds", "samples")):
            totals[field] = (
                round(values[field] / totals[count], 2) if totals[count] else None
            )
        if not totals["entries"] and not totals["exits"]:
            totals["entries"] = totals["exits"] = totals["visits"] = None
        return totals


def _comparison(current: Row, prior: Row, minutes: int) -> Row:
    """Describe matched differences without treating dwell as a wait measurement."""
    delta = round(60 * (current["entries"] - prior["entries"]) / minutes, 2)
    previous = prior["dwell_seconds"] if prior["samples"] >= 5 else None
    dwell = current["dwell_seconds"] if current["samples"] >= 5 else None
    change = (
        round(dwell - previous, 2)
        if dwell is not None and previous is not None
        else None
    )
    hypothesis = None
    if change is not None:
        if delta > 0 and change > 0:
            hypothesis = "checkCongestion"
        elif delta < 0 and change < 0:
            hypothesis = "checkUse"
    return dict(
        previousRate=round(60 * prior["entries"] / minutes, 2),
        previousDwell=previous,
        rateDelta=delta,
        dwellDelta=change,
        hypothesis=hypothesis,
    )


def history(
    conn: sqlite3.Connection,
    org: str,
    w: Window,
    timezone: str,
    hour: int,
    export: int = 0,
    *,
    rates: bool = True,
) -> Row:
    """Compare only matched local evidence slots with unchanged access revisions."""
    zone = ZoneInfo(timezone)
    shift = timedelta(hours=hour)
    end = w.end or (datetime.now(zone) - shift).date()
    if not 1972 <= end.year <= 9997:
        raise Refusal(422, "invalid_input")
    stop = end + timedelta(days=1)
    start = stop - timedelta(days=w.days)
    prior = start - timedelta(days=w.days)

    def epoch(d: date) -> float:
        return datetime(d.year, d.month, d.day, hour, tzinfo=zone).timestamp()

    metrics = ",".join(f"f.{field}" for field in Totals.fields)
    query = f"""SELECT f.ts,f.access_id,f.version,{metrics} FROM flow_bucket f JOIN access_revision a USING(organization_id,installation_id,access_id,version)
        WHERE f.organization_id=? AND f.installation_id=? AND ts>=? AND ts<? AND a.calibration=?
        AND (? IS NULL OR f.access_id=?) ORDER BY ts,f.access_id,f.version LIMIT 220001"""
    groups: dict[str, Totals] = {}
    heat: dict[str, int] = {}
    cells: dict[str, Totals] = {}
    baseline: dict[str, Totals] = {}
    minutes: dict[str, int] = {}
    revisions: set[int] = set()
    totals = [Totals(), Totals()]
    signatures = [hashlib.sha256(), hashlib.sha256()]
    last = None
    slots = 0
    clean = True
    # Avoid repeated sqlite3.Row name scans in both accumulators.
    cursor = conn.cursor()
    cursor.row_factory = None
    for i, row in enumerate(
        cursor.execute(
            query,
            (
                org,
                w.installation_id,
                epoch(prior),
                epoch(stop),
                w.calibration,
                w.access_id,
                w.access_id,
            ),
        )
    ):
        if i >= 220000:
            raise Refusal(422, "invalid_input")
        ts, access, version = row[:3]
        values = row[3:]
        local = datetime.fromtimestamp(ts, zone)
        day = (local - shift).date()
        current = int(day >= start)
        totals[current].add(values)
        entries, exits, _, _, late, gaps, incomplete, ambiguous, _, _ = values
        clean = clean and not (gaps or late or ambiguous or incomplete)
        # An empty prior window or any quality defect precludes comparison.
        if current and not i:
            clean = False
        if clean:
            signature = (
                (day - (start if current else prior)).days,
                local.hour,
                local.minute,
                local.fold,
                # A dwell sample cannot stand in for a crossing in a matched slot.
                bool(entries or exits),
                access,
                version,
            )
            signatures[current].update(repr(signature).encode())
        if (
            rates
            and not current
            and w.access_id
            and not w.calibration
            and w.days % 7 == 0
        ):
            cell = f"{local.weekday()}-{local.hour}"
            if cell not in baseline:
                baseline[cell] = Totals()
            baseline[cell].add(values)
        if current:
            key = label(local, day, w.period)
            if key not in groups:
                groups[key] = Totals()
            groups[key].add(values)
            if ts != last:
                slots += 1
                last = ts
            if rates and w.access_id and not w.calibration:
                revisions.add(version)
                cell = f"{local.weekday()}-{local.hour}"
                if cell not in cells:
                    cells[cell] = Totals()
                cells[cell].add(values)
                # Keep quality flags and dwell statistics from all buckets.
                # Only crossing records contribute to the sampled rate.
                minutes[cell] = minutes.get(cell, 0) + (5 if entries or exits else 0)
            if entries or exits:
                key = f"{local.weekday()}-{local.hour}"
                heat[key] = heat.get(key, 0) + entries
    if export and len(groups) > export:
        raise Refusal(422, "invalid_input")
    offset = 0 if export else w.offset
    keys = list(reversed(groups))[offset : offset + (export or w.limit)]
    matched = slots and clean and signatures[0].digest() == signatures[1].digest()
    return dict(
        start=start.isoformat(),
        end=end.isoformat(),
        previous_start=prior.isoformat(),
        timezone=timezone,
        business_hour=hour,
        total=len(groups),
        items=[dict(period=k, **groups[k].result()) for k in keys],
        summary=totals[1].result() if slots else None,
        previous=totals[0].result() if matched else None,
        heat=heat,
        access_rates={
            key: dict(
                minutes=minutes[key],
                entriesPerHour=round(60 * values["entries"] / minutes[key], 2),
                dwell=values["dwell_seconds"] if values["samples"] >= 5 else None,
                **(
                    _comparison(values, old, minutes[key])
                    if matched
                    and key in baseline
                    and (old := baseline[key].result())["entries"] is not None
                    and old["entries"] >= 5
                    else {}
                ),
            )
            for key, cell in cells.items()
            if len(revisions) == 1
            and minutes[key] >= 60
            and (values := cell.result())["entries"] is not None
            and values["entries"] >= 5
            and not any(values[k] for k in ("late", "gaps", "incomplete", "ambiguous"))
        },
        coverage="unknown",
        evidence_slots=slots,
    )
