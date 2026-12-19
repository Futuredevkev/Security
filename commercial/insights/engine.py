"""Atomic flow projection driven exclusively by the adapter consumer."""

import logging
import sqlite3
import time
from collections.abc import Callable, Sequence

from ..db import DatabaseBusy, InvalidDatabase
from ..mqtt import Observation
from ..service import Service
from .flow import Effect, Track
from .intake import Buffer, Pending, Stamp, claim, digest, stamp
from .occupancy import adjust
from .retention import prune

logger = logging.getLogger(__name__)
Revision = tuple[str, str, str, int]
Key = tuple[Revision, str]


def record(
    conn: sqlite3.Connection,
    revision: Revision,
    ts: float,
    effect: Effect,
    calibration: bool,
) -> None:
    """Increment the affected UTC bucket only, including quality-only events."""
    if effect == Effect():
        return
    q = effect.quality
    conn.execute(
        """INSERT INTO flow_bucket VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT DO UPDATE SET entries=entries+excluded.entries,exits=exits+excluded.exits,
        incomplete=incomplete+excluded.incomplete,ambiguous=ambiguous+excluded.ambiguous,
        late=late+excluded.late,gaps=gaps+excluded.gaps,visits=visits+excluded.visits,
        visit_seconds=visit_seconds+excluded.visit_seconds,samples=samples+excluded.samples,
        dwell_seconds=dwell_seconds+excluded.dwell_seconds""",
        (
            *revision,
            int(ts) // 300 * 300,
            effect.direction == 1,
            effect.direction == -1,
            q == "incomplete",
            q == "ambiguous",
            q == "late",
            q == "gaps",
            effect.visit is not None,
            effect.visit or 0,
            effect.dwell is not None,
            effect.dwell or 0,
        ),
    )
    if not calibration:
        adjust(
            conn,
            (revision[0], revision[1]),
            ts,
            effect.direction,
            q in ("ambiguous", "late", "gaps"),
        )


class Engine:
    """Single consumer. Reset transient evidence on faults or lost coverage."""

    def __init__(self, service: Service, space: Callable[[], bool]):
        self.service = service
        self.space = space
        limits = service.settings.insights
        source = service.settings.mqtt
        assert limits and source
        self.source = source
        self.scope = (source.organization_id, source.installation_id)
        self.limits = limits
        self.buffer = Buffer(limits)
        self.tracks: dict[Key, Track] = {}
        self.gap = True
        self.last_flush = 0.0
        self.next_cleanup = 0.0
        self.failures = 0
        self.last_success: float | None = None
        self.watermark = 0.0

    def tick(self, event: Observation | None, loss: bool = False) -> None:
        """Run outside the broker callback and quarantine failed batches."""
        now = time.time()
        if loss:
            self.gap = True
            self.buffer.discard()
        if event and not self.buffer.offer(event):
            self.gap = True
            self.buffer.discard()
        if (
            now - self.last_flush < self.limits.wait_ms / 1000
            and len(self.buffer.heap) < self.limits.batch
        ):
            return
        self.last_flush = now
        batch = self.buffer.take(now)
        if not batch and not self.gap and now < self.next_cleanup:
            return
        try:
            if not self.space():
                raise OSError
            self.process(batch, now)
        except (DatabaseBusy, InvalidDatabase, sqlite3.Error, OSError):
            self.tracks.clear()
            self.gap = True
            self.failures += 1
            if self.failures == 1:
                logger.error("Insights batch unavailable")
        else:
            self.last_success = now

    def process(self, batch: Sequence[Observation | Pending], now: float) -> None:
        """Revalidate source permission inside each bounded writer transaction."""
        if len(batch) > self.limits.batch:
            raise ValueError("Oversized batch")
        with self.service.store(write=True) as store:
            if not store.enabled(*self.scope, self.service.source_id):
                self.tracks.clear()
                self.gap = True
                return
            conn = store.conn
            mappings = {
                r["camera"]: r
                for r in conn.execute(
                    """SELECT * FROM access_revision
                WHERE organization_id=? AND installation_id=? AND current=1 AND enabled=1 AND source=?""",
                    (*self.scope, self.service.source_id),
                )
            }
            active = {
                (*self.scope, r["access_id"], r["version"]): bool(r["calibration"])
                for r in mappings.values()
            }
            if self.gap:
                self.tracks.clear()
                for rev, cal in active.items():
                    record(conn, rev, now, Effect(quality="gaps"), cal)
            for key, track in list(self.tracks.items()):
                revision = key[0]
                if (
                    revision not in active
                    or now - track.last > self.limits.expiry + self.limits.ordering
                ):
                    if track.lost() and revision in active:
                        record(
                            conn,
                            revision,
                            track.last,
                            Effect(quality="incomplete"),
                            active[revision],
                        )
                    del self.tracks[key]
            # Quarantine conflicting simultaneous evidence before applying either side.
            observations: dict[Stamp, Pending] = {}
            for i, item in enumerate(batch):
                frame = (
                    item
                    if isinstance(item, Pending)
                    else Pending(item.frame_time, i, item)
                )
                event = frame.event
                key_stamp = stamp(event)
                if key_stamp in observations:
                    observations[key_stamp].merge(event)
                    observations[key_stamp].conflict |= frame.conflict
                else:
                    observations[key_stamp] = frame
            for frame in sorted(observations.values()):
                event = frame.event
                mapping = mappings.get(event.camera)
                if not (
                    mapping
                    and (event.organization_id, event.installation_id) == self.scope
                    and event.mapping_revision == self.source.mapping_revision
                    and event.label == "person"
                    and event.version == 1
                    and event.frame_time >= mapping["effective"]
                    and event.frame_time >= now - self.limits.retention_days * 86400
                    and claim(conn, event)
                ):
                    continue
                if frame.conflict:
                    rev = (*self.scope, mapping["access_id"], mapping["version"])
                    self.tracks.pop((rev, digest(event.camera, event.track_id)), None)
                    record(
                        conn,
                        rev,
                        event.frame_time,
                        Effect(quality="ambiguous"),
                        bool(mapping["calibration"]),
                    )
                else:
                    self._event(conn, mapping, event, now)
            if now >= self.next_cleanup:
                removed = prune(
                    conn, now, self.limits.retention_days, self.limits.batch
                )
                self.next_cleanup = now + (1 if removed >= self.limits.batch else 10)
        self.gap = False

    def _event(
        self,
        conn: sqlite3.Connection,
        mapping: sqlite3.Row,
        event: Observation,
        now: float,
    ) -> None:
        revision = (*self.scope, mapping["access_id"], mapping["version"])
        calibration = bool(mapping["calibration"])
        track_id = digest(event.camera, event.track_id)
        key = (revision, track_id)
        ts = event.frame_time
        if (
            ts < self.watermark
            or now - ts > self.limits.expiry
            or event.received_at - ts > self.limits.ordering
        ):
            record(conn, revision, ts, Effect(quality="late"), calibration)
            self.tracks.pop(key, None)
            return
        self.watermark = ts
        if event.false_positive:
            if self.tracks.pop(key, None):
                record(conn, revision, ts, Effect(quality="ambiguous"), calibration)
            return
        if key not in self.tracks and len(self.tracks) >= self.limits.tracks:
            record(conn, revision, ts, Effect(quality="gaps"), calibration)
            return
        if key not in self.tracks:
            # Resume numbering only. A fresh side observation must rearm the track.
            sequence = conn.execute(
                """SELECT coalesce(max(sequence),0) FROM crossing
                WHERE organization_id=? AND installation_id=? AND access_id=? AND version=? AND track=?""",
                (*revision, track_id),
            ).fetchone()[0]
            self.tracks[key] = Track(-1, sequence=sequence)
        track = self.tracks[key]
        effect = track.advance(
            ts,
            mapping["outside"] in event.current_zones,
            mapping["inside"] in event.current_zones,
            event.event_type == "end",
        )
        if effect.direction:
            if not conn.execute(
                "INSERT OR IGNORE INTO crossing VALUES(?,?,?,?,?,?,?,?)",
                (*revision, track_id, track.sequence, effect.direction, ts),
            ).rowcount:
                effect = Effect(quality="ambiguous")
        record(conn, revision, ts, effect, calibration)
