"""Bounded deletion of expired commercial measurements."""

import argparse
import sqlite3
import time
from pathlib import Path

from ..db import Database
from ..models import Settings

_TABLES = ("observation_receipt", "crossing", "flow_bucket")


def prune(conn: sqlite3.Connection, now: float, days: int, batch: int) -> int:
    """Remove one page per table using the same completed bucket cutoff."""
    cutoff = int(now - days * 86400) // 300 * 300
    removed = 0
    for table in _TABLES:
        removed += conn.execute(
            f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE ts < ? ORDER BY ts LIMIT ?)",
            (cutoff, batch),
        ).rowcount
    return removed


def maintain(settings: Settings, apply: bool = False) -> dict[str, int]:
    """Check expired counts offline or remove one bounded page per table."""
    limits = settings.insights
    if not limits:
        raise ValueError("Insights settings required")
    now = time.time()
    cutoff = int(now - limits.retention_days * 86400) // 300 * 300
    with Database(settings.database).transaction(write=apply) as conn:
        if apply:
            prune(conn, now, limits.retention_days, limits.batch)
        return {
            table: conn.execute(
                f"SELECT count(*) FROM {table} WHERE ts<?", (cutoff,)
            ).fetchone()[0]
            for table in _TABLES
        }


def main() -> None:
    """Read the private commercial policy without starting the observer."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        settings = Settings.model_validate_json(args.settings.read_bytes())
        remaining = maintain(settings, args.apply)
    except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
        parser.exit(1, f"Retention check failed ({type(exc).__name__})\n")
    print("Expired rows remaining", remaining)


if __name__ == "__main__":
    main()
