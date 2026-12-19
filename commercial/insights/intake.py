"""Bounded event-time buffer for the commercial adapter consumer thread."""

import hashlib
import heapq
import sqlite3
from dataclasses import dataclass, field

from ..mqtt import Observation
from .limits import Limits


@dataclass(order=True, slots=True)
class Pending:
    """Break equal timestamp ties without comparing observations."""

    ts: float
    order: int
    event: Observation = field(compare=False)


class Buffer:
    """A wall-clock watermark also releases the last event of a quiet stream."""

    def __init__(self, limits: Limits):
        self.limits = limits
        self.heap: list[Pending] = []
        self.serial = 0
        self.dropped = 0

    def offer(self, event: Observation) -> bool:
        """Bound future clock skew and pending observations."""
        if (
            len(self.heap) >= self.limits.queue
            or event.frame_time > event.received_at + self.limits.ordering
        ):
            self.dropped += 1
            return False
        self.serial += 1
        heapq.heappush(self.heap, Pending(event.frame_time, self.serial, event))
        return True

    def take(self, now: float) -> list[Observation]:
        """Drain a single ordered batch."""
        batch: list[Observation] = []
        while (
            self.heap
            and self.heap[0].ts <= now - self.limits.ordering
            and len(batch) < self.limits.batch
        ):
            batch.append(heapq.heappop(self.heap).event)
        return batch


def digest(*values: object) -> str:
    """Avoid persisting raw track identifiers and observation payloads."""
    return hashlib.sha256(repr(values).encode()).hexdigest()


def claim(conn: sqlite3.Connection, event: Observation) -> bool:
    """Deduplicate inside the same transaction as all derived effects."""
    fingerprint = digest(
        event.camera,
        event.track_id,
        event.frame_time,
        event.event_type,
        event.false_positive,
        event.current_zones,
    )
    return bool(
        conn.execute(
            "INSERT OR IGNORE INTO observation_receipt VALUES(?,?,?,?)",
            (
                event.organization_id,
                event.installation_id,
                fingerprint,
                event.frame_time,
            ),
        ).rowcount
    )
