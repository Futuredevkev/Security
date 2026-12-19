"""Verified installation counts and durable correction history."""

import sqlite3
import time
from typing import Literal

from pydantic import Field

from ..models import Identifier, Input
from ..store import Row

Scope = tuple[str, str]


class Anchor(Input):
    """A manual verification replaces the prior estimate."""

    installation_id: Identifier
    people: int = Field(ge=0, le=1000000)
    version: int = Field(ge=0, lt=2**63 - 1)
    reason: Literal["opening", "correction", "recovery"]


def reconcile(conn: sqlite3.Connection, actor: Row, body: Anchor) -> bool:
    """Reject concurrent manual changes and retain the previous count."""
    key = (actor["organization_id"], body.installation_id)
    row = conn.execute(
        "SELECT * FROM occupancy WHERE organization_id=? AND installation_id=?", key
    ).fetchone()
    if (row["version"] if row else 0) != body.version:
        return False
    ts = time.time()
    conn.execute(
        """INSERT INTO reconciliation VALUES(?,?,?,?,?,?,?,?)""",
        (
            *key,
            body.version + 1,
            row["people"] if row else None,
            body.people,
            body.reason,
            ts,
            actor["id"],
        ),
    )
    conn.execute(
        """INSERT INTO occupancy VALUES(?,?,?,?,1,?)
        ON CONFLICT DO UPDATE SET anchor=excluded.anchor,people=excluded.people,valid=1,version=excluded.version""",
        (*key, ts, body.people, body.version + 1),
    )
    return True


def adjust(
    conn: sqlite3.Connection, key: Scope, ts: float, direction: int, uncertain: bool
) -> None:
    """Never extrapolate across known gaps or silently clamp negative drift."""
    conn.execute(
        """UPDATE occupancy SET people=people+?,valid=(valid AND people+?>=0 AND NOT ?)
        WHERE organization_id=? AND installation_id=? AND anchor<?""",
        (direction, direction, uncertain, *key, ts),
    )
