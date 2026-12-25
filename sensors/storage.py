"""Create and recover dedicated lab databases without opening NVR stores."""

import sqlite3
from contextlib import closing
from pathlib import Path

from .contract import Site

SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE owner(site TEXT PRIMARY KEY);
CREATE TABLE readings(
 n INTEGER PRIMARY KEY, identity TEXT UNIQUE, device TEXT, capability TEXT,
 area TEXT, epoch INTEGER, seq INTEGER, received REAL, observed REAL,
 payload TEXT, verdict TEXT, priority TEXT, version TEXT, incident TEXT);
CREATE INDEX linked ON readings(incident);
CREATE INDEX nearby ON readings(area,observed);
CREATE INDEX routing ON readings(n) WHERE incident IS NULL;
CREATE TABLE evidence(incident TEXT,n INTEGER,PRIMARY KEY(incident,n));
CREATE TABLE frozen(id TEXT PRIMARY KEY);
CREATE TABLE current(device TEXT, capability TEXT, n INTEGER,
 PRIMARY KEY(device,capability));
CREATE TABLE devices(id TEXT PRIMARY KEY, profile TEXT, retired INTEGER DEFAULT 0);
CREATE TABLE policies(version TEXT PRIMARY KEY, body TEXT);
CREATE TABLE grants(actor TEXT PRIMARY KEY, role TEXT, digest TEXT UNIQUE, expires REAL);
CREATE TABLE quota(source TEXT PRIMARY KEY, second INTEGER, count INTEGER);
PRAGMA user_version=1;
"""


def initialize(path: Path, site: Site) -> None:
    """Refuse existing files unless the revision and installation match."""
    try:
        path.touch(exist_ok=False)
    except FileExistsError:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA user_version").fetchone() != (1,) or db.execute(
                "SELECT site FROM owner"
            ).fetchall() != [(site.key,)]:
                raise ValueError("Wrong lab database") from None
        return
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO owner VALUES(?)", (site.key,))


def copy_database(source: sqlite3.Connection, target: Path) -> None:
    """Create a new consistent copy and verify its SQLite structure."""
    target.touch(exist_ok=False)
    with closing(sqlite3.connect(target)) as dest:
        source.backup(dest)
        if dest.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Invalid snapshot")


def restore(snapshot: Path, target: Path, site: Site) -> None:
    """Quarantine old work and revoke stale grants on a new offline copy."""
    if not snapshot.is_file():
        raise FileNotFoundError(snapshot)
    initialize(snapshot.resolve(), site)
    with closing(
        sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True)
    ) as source:
        copy_database(source, target)
    with closing(sqlite3.connect(target)) as db, db:
        db.execute("DELETE FROM grants")
        db.execute("INSERT OR IGNORE INTO frozen SELECT id FROM incidents")
        db.execute(
            "UPDATE jobs SET status='uncertain' WHERE status IN ('pending','running')"
        )
        db.execute("UPDATE readings SET incident='' WHERE incident IS NULL")
        db.execute(
            "INSERT INTO journal(ts,incident,action,actor,detail) VALUES(unixepoch(),'','restore_hold','system','{}')"
        )
