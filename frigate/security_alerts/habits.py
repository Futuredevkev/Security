"""Bounded weekly references over reviewed local hourly observations."""

import re
from datetime import datetime
from math import isfinite
from statistics import median
from zoneinfo import ZoneInfo

from .store import IncidentRepository, Record


class WeeklyReference:
    """Keep one latest revision per covered hour, segregated by calibrated view."""

    def __init__(
        self,
        repo: IncidentRepository,
        camera: str,
        zone: str,
        source: str,
        revision: int,
        minimum: int = 4,
    ):
        if (
            source not in {"activity", "opening", "alarm", "traffic", "telemetry"}
            or not 4 <= minimum <= 10
            or revision < 1
            or not all(re.fullmatch("[A-Za-z0-9_-]{1,64}", s) for s in (camera, zone))
        ):
            raise ValueError("Invalid reference")
        self.repo = repo
        self.tz = ZoneInfo(repo.config.timezone)
        self.key = f"habit/1/{camera}/{zone}/{source}/{revision}/{self.tz}"
        self.minimum = minimum

    def _window(self, stamp: int) -> tuple[str, str]:
        local = datetime.fromtimestamp(stamp, self.tz)
        if (
            local.minute
            or local.second
            or local.microsecond
            or local.replace(fold=1).utcoffset() != local.replace(fold=0).utcoffset()
        ):
            raise ValueError("Need an unambiguous local hour")
        return f"{self.key}/{local.weekday()}/{local.hour}", local.date().isoformat()

    def update(
        self,
        stamp: int,
        version: int,
        value: float | None,
        *,
        reviewed: bool,
        covered: int,
        excluded: bool = False,
    ) -> None:
        """Apply a late correction or tombstone without letting stale rows return."""
        now = self.repo.clock()
        if (
            not 3600 <= now - stamp <= 84 * 86400
            or version < 1
            or not 0 <= covered <= 3600
            or value is not None
            and (not isfinite(value) or abs(value) > 10**12)
        ):
            raise ValueError("Invalid observation")
        key, day = self._window(stamp)
        valid = (
            reviewed
            and covered == 3600
            and not excluded
            and datetime.fromisoformat(day).date() not in self.repo.config.holidays
        )
        with self.repo.transaction():
            state = self.repo.load(key, dict(rows={}, watermark=0))
            rows = state["rows"]
            if version <= rows.get(day, {}).get("version", 0):
                return
            rows[day] = dict(
                stamp=stamp, version=version, value=value if valid else None
            )
            state["watermark"] = max(stamp, state["watermark"])
            state["rows"] = {
                d: r for d, r in rows.items() if now - r["stamp"] <= 84 * 86400
            }
            self.repo.save(key, state)

    def exception(self, stamp: int, until: int, reason: str, actor: str) -> None:
        """Annotate this slot temporarily without changing alarm policy."""
        if (
            not re.fullmatch(r"admin/[^/]{1,64}", actor)
            or not reason.strip()
            or len(reason) > 120
            or not 0 < until - self.repo.clock() <= 86400
        ):
            raise ValueError("Invalid exception")
        key, _ = self._window(stamp)
        with self.repo.transaction():
            state = self.repo.load(key, dict(rows={}, watermark=0))
            state["until"] = until
            self.repo.save(key, state)
            self.repo.audit(
                "", "habit_exception", actor, slot=key, reason=reason, until=until
            )

    def compare(self, stamp: int, observed: float | None) -> Record:
        """Compare against prior complete weeks without feedback from this result."""
        key, _ = self._window(stamp)
        state = self.repo.load(key, dict(rows={}, watermark=0))
        return self.evaluate(stamp, observed, state)

    def evaluate(self, stamp: int, observed: float | None, state: Record) -> Record:
        """Score a bounded reviewed snapshot with the same local calendar."""
        _, day = self._window(stamp)
        now = self.repo.clock()
        history = [
            r["value"]
            for d, r in sorted(state["rows"].items())
            if d < day
            and now - r["stamp"] <= 84 * 86400
            and r["value"] is not None
            and datetime.fromisoformat(d).date() not in self.repo.config.holidays
        ]
        result: Record = dict(
            source=self.key,
            stamp=stamp,
            samples=len(history),
            watermark=state["watermark"],
            observed=observed,
            status="learning",
        )
        if (
            observed is None
            or not isfinite(observed)
            or not 0 <= now - stamp <= 86400
            or datetime.fromisoformat(day).date() in self.repo.config.holidays
        ):
            result.update(status="unknown", observed=None)
        elif len(history) >= self.minimum:
            expected = median(history)
            width = max(1.0, 3 * 1.4826 * median(abs(v - expected) for v in history))
            intensity = abs(observed - expected) / width
            result.update(
                expected=expected,
                lower=expected - width,
                upper=expected + width,
                intensity=intensity,
                status="exception"
                if state.get("until", 0) > now
                else "anomaly"
                if intensity > 1
                else "usual",
            )
        return result
