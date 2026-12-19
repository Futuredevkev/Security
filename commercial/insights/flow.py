"""Conservative directional state for one anonymous track and access revision."""

from dataclasses import dataclass
from typing import Literal

Quality = Literal["ambiguous", "incomplete", "late", "gaps"]


@dataclass(slots=True)
class Effect:
    """A measurement may be incomplete without implying a crossing."""

    direction: int = 0
    quality: Quality | None = None
    dwell: float | None = None
    visit: float | None = None


@dataclass(slots=True)
class Track:
    """Require fresh destination evidence before a repeat transition."""

    last: float
    side: int = 0
    armed: bool = False
    sequence: int = 0
    crossed: bool = False
    closed: bool = False
    entered: float | None = None
    inside_since: float | None = None
    inside_last: float | None = None

    def lost(self) -> bool:
        """Identify unfinished evidence at expiry or termination."""
        return not self.closed and (not self.crossed or self.entered is not None)

    def advance(self, ts: float, outside: bool, inside: bool, end: bool) -> Effect:
        """Exclude overlaps, stale frames and reversals without rearming."""
        if ts < self.last:
            return Effect(quality="late")
        result = Effect()
        side = int(inside) - int(outside)
        if (
            self.closed
            or ts == self.last
            or (outside and inside)
            or (side and self.side == -side and not self.armed)
        ):
            self.side = 0
            self.entered = self.inside_since = self.inside_last = None
            result.quality = "ambiguous"
        else:
            if side:
                if self.side == -side:
                    result.direction = side
                    self.sequence += 1
                    self.crossed = True
                    self.armed = False
                    if inside:
                        self.entered = ts
                    elif self.entered is not None:
                        result.visit = ts - self.entered
                        self.entered = None
                else:
                    self.armed = True
                self.side = side
            if inside:
                if self.inside_since is None:
                    self.inside_since = ts
                self.inside_last = ts
            if not inside or end:
                if (
                    self.inside_since is not None
                    and self.inside_last is not None
                    and self.inside_last > self.inside_since
                ):
                    result.dwell = self.inside_last - self.inside_since
                self.inside_since = self.inside_last = None
            if end and self.lost():
                result.quality = "incomplete"
        self.closed |= end
        self.last = ts
        return result
