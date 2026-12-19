"""Bounded deletion of expired commercial measurements."""

import sqlite3


def prune(conn: sqlite3.Connection, now: float, days: int, batch: int) -> int:
    """Remove one page per table using the same completed bucket cutoff."""
    cutoff = int(now - days * 86400) // 300 * 300
    removed = 0
    for table in ("observation_receipt", "crossing", "flow_bucket"):
        removed += conn.execute(
            f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE ts < ? ORDER BY ts LIMIT ?)",
            (cutoff, batch),
        ).rowcount
    return removed
