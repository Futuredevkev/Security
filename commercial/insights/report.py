"""Bounded calendar rollups over five-minute evidence, never raw observations."""

import hashlib
import sqlite3
from datetime import date, datetime, timedelta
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

    def __init__(self) -> None:
        self.values = dict.fromkeys(
            (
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
            ),
            0.0,
        )

    def add(self, row: sqlite3.Row) -> None:
        """Add one revision bucket."""
        for field in self.values:
            self.values[field] += row[field]

    def result(self) -> Row:
        """Return weighted means only where sufficient evidence exists."""
        totals: Row = {k: int(v) for k, v in self.values.items()}
        for field, count in (("visit_seconds", "visits"), ("dwell_seconds", "samples")):
            totals[field] = (
                round(self.values[field] / totals[count], 2) if totals[count] else None
            )
        if not totals["entries"] and not totals["exits"]:
            totals["entries"] = totals["exits"] = totals["visits"] = None
        return totals


def history(
    conn: sqlite3.Connection,
    org: str,
    w: Window,
    timezone: str,
    hour: int,
    export: int = 0,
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

    query = """SELECT f.* FROM flow_bucket f JOIN access_revision a USING(organization_id,installation_id,access_id,version)
        WHERE f.organization_id=? AND f.installation_id=? AND ts>=? AND ts<? AND a.calibration=?
        AND (? IS NULL OR f.access_id=?) ORDER BY ts,f.access_id,f.version LIMIT 220001"""
    groups: dict[str, Totals] = {}
    heat: dict[str, int] = {}
    totals = [Totals(), Totals()]
    signatures = [hashlib.sha256(), hashlib.sha256()]
    last = None
    slots = 0
    clean = True
    for i, row in enumerate(
        conn.execute(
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
        local = datetime.fromtimestamp(row["ts"], zone)
        day = (local - shift).date()
        current = int(day >= start)
        totals[current].add(row)
        clean = clean and not (
            row["gaps"] or row["late"] or row["ambiguous"] or row["incomplete"]
        )
        signature = (
            (day - (start if current else prior)).days,
            local.hour,
            local.minute,
            local.fold,
            row["access_id"],
            row["version"],
        )
        signatures[current].update(repr(signature).encode())
        if current:
            key = label(local, day, w.period)
            if key not in groups:
                groups[key] = Totals()
            groups[key].add(row)
            if row["ts"] != last:
                slots += 1
                last = row["ts"]
            if row["entries"] or row["exits"]:
                key = f"{local.weekday()}-{local.hour}"
                heat[key] = heat.get(key, 0) + row["entries"]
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
        coverage="unknown",
        evidence_slots=slots,
    )
