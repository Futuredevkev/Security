"""Bounded event-time buffer for the commercial adapter consumer thread."""

import hashlib
import heapq
import sqlite3
from dataclasses import dataclass, field

from ..mqtt import Observation
from .limits import Limits

Stamp = tuple[str, str, int, str, str, float]


def stamp(event: Observation) -> Stamp:
    """Identify a single source frame within its configured scope."""
    return (
        event.organization_id,
        event.installation_id,
        event.mapping_revision,
        event.camera,
        event.track_id,
        event.frame_time,
    )


@dataclass(order=True, slots=True)
class Pending:
    """Break equal timestamp ties without comparing observations."""

    ts: float
    order: int
    event: Observation = field(compare=False)
    conflict: bool = field(default=False, compare=False)

    def merge(self, event: Observation) -> None:
        """Resolve a frame before it can be split across write batches."""
        if (
            self.event.current_zones != event.current_zones
            or self.event.false_positive != event.false_positive
        ):
            self.conflict = True
        elif event.event_type == "end":
            self.event = event


class Buffer:
    """A wall-clock watermark also releases the last event of a quiet stream."""

    def __init__(self, limits: Limits):
        self.limits = limits
        self.heap: list[Pending] = []
        self.frames: dict[Stamp, Pending] = {}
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
        key = stamp(event)
        if key in self.frames:
            self.frames[key].merge(event)
            return True
        self.serial += 1
        item = Pending(event.frame_time, self.serial, event)
        self.frames[key] = item
        heapq.heappush(self.heap, item)
        return True

    def discard(self) -> None:
        """Invalidate pending evidence after loss."""
        self.dropped += len(self.heap)
        self.heap.clear()
        self.frames.clear()

    def take(self, now: float) -> list[Pending]:
        """Drain a single ordered batch."""
        batch: list[Pending] = []
        while (
            self.heap
            and self.heap[0].ts <= now - self.limits.ordering
            and len(batch) < self.limits.batch
        ):
            item = heapq.heappop(self.heap)
            del self.frames[stamp(item.event)]
            batch.append(item)
        return batch


def digest(*values: object) -> str:
    """Avoid persisting raw track identifiers and observation payloads."""
    return hashlib.sha256(repr(values).encode()).hexdigest()


def claim(conn: sqlite3.Connection, event: Observation) -> bool:
    """Deduplicate inside the same transaction as all derived effects."""
    # Honor receipts written before frame-level consolidation.
    legacy = digest(
        event.camera,
        event.track_id,
        event.frame_time,
        event.event_type,
        event.false_positive,
        event.current_zones,
    )
    if conn.execute(
        "SELECT 1 FROM observation_receipt WHERE organization_id=? AND installation_id=? AND fingerprint=?",
        (event.organization_id, event.installation_id, legacy),
    ).fetchone():
        return False
    fingerprint = digest(event.camera, event.track_id, event.frame_time)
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
