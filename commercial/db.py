"""Versioned local storage and isolated snapshot recovery for commerce."""

import argparse
import os
import sqlite3
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from weakref import WeakValueDictionary

_APPLICATION_ID = 0x434F4D4D  # COMM
_MIGRATIONS = tuple(
    Path(__file__).with_name("migrations") / name
    for name in (
        "001_foundation.sql",
        "002_insights.sql",
        "003_customers.sql",
        "004_loyalty.sql",
        "005_portal.sql",
        "006_sales.sql",
        "007_closed_links.sql",
        "008_imports.sql",
        "009_team.sql",
        "010_assistance.sql",
        "011_orders.sql",
        "012_campaigns.sql",
        "013_incentives.sql",
        "014_analysis.sql",
        "015_private_profile.sql",
        "016_private_photo.sql",
        "017_contact_preferences.sql",
        "018_reward_notices.sql",
        "019_award_vouchers.sql",
        "020_push_subscriptions.sql",
        "021_team_revoke_guard.sql",
        "022_staff_notices.sql",
        "023_readiness.sql",
    )
)
_BUSY_SECONDS = 1.0
_COPY_SECONDS = 300.0
_WRITERS: WeakValueDictionary[Path, threading.Lock] = WeakValueDictionary()
_REGISTRY_LOCK = threading.Lock()


class DatabaseBusy(RuntimeError):
    """The storage lock deadline expired."""


class InvalidDatabase(RuntimeError):
    """Storage belongs to another application or failed validation."""


def _version(conn: sqlite3.Connection, *, initializing: bool = False) -> int:
    application = conn.execute("PRAGMA application_id").fetchone()[0]
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if initializing and application == version == 0:
        if not conn.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
            return 0
    if application != _APPLICATION_ID or not 1 <= version <= len(_MIGRATIONS):
        raise InvalidDatabase("Unsupported database identity or schema version")
    if not initializing and version != len(_MIGRATIONS):
        raise InvalidDatabase("Migration required")
    return version


def _apply(conn: sqlite3.Connection, version: int) -> None:
    # executescript commits an open transaction before running its first statement.
    for index, file in enumerate(_MIGRATIONS[version:], start=version + 1):
        statement = ""
        for line in file.read_text(encoding="utf-8").splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                conn.execute(statement)
                statement = ""
        if statement.strip():
            raise InvalidDatabase("Incomplete migration")
        conn.execute(f"PRAGMA user_version = {index}")
    conn.execute(f"PRAGMA application_id = {_APPLICATION_ID}")


def _validate(conn: sqlite3.Connection, *, full: bool) -> None:
    _version(conn)
    # SQLite maintains internal indexes and statistics independently of migrations.
    query = (
        "SELECT type, name, sql FROM sqlite_schema "
        "WHERE name NOT GLOB 'sqlite_*' ORDER BY type, name"
    )
    with closing(sqlite3.connect(":memory:")) as reference:
        _apply(reference, 0)
        if [tuple(row) for row in conn.execute(query)] != reference.execute(
            query
        ).fetchall():
            raise InvalidDatabase("Unexpected database schema")
    if full:
        if conn.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
            raise InvalidDatabase("Database integrity check failed")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise InvalidDatabase("Database ownership check failed")


class Database:
    """Open a separate, short-lived SQLite connection for each transaction."""

    def __init__(self, path: Path) -> None:
        self.path = path.absolute()
        # Independent application instances can use the same local file.
        with _REGISTRY_LOCK:
            self._writer = _WRITERS.setdefault(self.path, threading.Lock())

    def open_wal(self) -> sqlite3.Connection:
        """Keep the WAL open between staff requests without holding a snapshot."""
        # Startup and shutdown may run on distinct threads. This connection
        # never handles requests and has no active transaction while idle.
        conn = sqlite3.connect(
            f"{self.path.as_uri()}?mode=rw",
            uri=True,
            timeout=_BUSY_SECONDS,
            isolation_level=None,
            check_same_thread=False,
        )
        try:
            conn.execute("PRAGMA trusted_schema = OFF")
            conn.execute("PRAGMA query_only = ON")
            _version(conn)
        except (sqlite3.Error, InvalidDatabase):
            conn.close()
            raise
        return conn

    @contextmanager
    def _connect(self, mode: str) -> Iterator[sqlite3.Connection]:
        try:
            with closing(
                sqlite3.connect(
                    f"{self.path.as_uri()}?mode={mode}",
                    uri=True,
                    timeout=_BUSY_SECONDS,
                    isolation_level=None,
                )
            ) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA trusted_schema = OFF")
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA recursive_triggers = ON")
                conn.execute("PRAGMA synchronous = FULL")
                yield conn
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", 0) & 255 in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                raise DatabaseBusy("Storage busy") from exc
            raise

    def migrate(self) -> None:
        """Initialize a private database or migrate an existing commercial file."""
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self._connect("rw") as conn, conn:
            _version(conn, initializing=True)
            if conn.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
                raise InvalidDatabase("WAL mode required")
            conn.execute("BEGIN IMMEDIATE")
            version = _version(conn, initializing=True)
            changed = version < len(_MIGRATIONS)
            if changed:
                _apply(conn, version)
            _validate(conn, full=changed)

    @contextmanager
    def transaction(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        """Reserve writes up front and roll back on exceptions."""
        # Keep waiting connections open so the last writer need not checkpoint
        # and reopen the WAL between consecutive local commands.
        with self._connect("rw" if write else "ro") as conn:
            if write and not self._writer.acquire(timeout=_BUSY_SECONDS):
                raise DatabaseBusy("Commercial writer saturated")
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    _version(conn)
                    yield conn
            finally:
                if write:
                    self._writer.release()

    def backup(self, destination: Path) -> None:
        """Publish a validated standalone snapshot without replacing any file."""
        self._copy(destination, restore=False)

    def restore(self, destination: Path) -> None:
        """Recover to a new file, revoking sessions and disabling intake."""
        self._copy(destination, restore=True)

    def differences(self, reference: Path) -> dict[str, tuple[int, int]]:
        """Compare two private pre-restore snapshots without releasing row data.

        Row identity is intentionally conservative. A rebuilt table can require
        review even if its logical contents are unchanged. A match cannot prove
        either copy contains all independently recorded operations.
        """
        if self.path.samefile(reference):
            raise InvalidDatabase("Independent copy required")
        changed = {}
        with self.transaction() as left, Database(reference).transaction() as right:
            for conn in (left, right):
                _validate(conn, full=True)
            # Only use table names from the validated migration schema.
            for (table,) in left.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' "
                "AND name NOT GLOB 'sqlite_*' ORDER BY name"
            ):
                query = f'SELECT rowid,* FROM "{table}" ORDER BY rowid'
                counts = f'SELECT count(*) FROM "{table}"'
                a = left.execute(counts).fetchone()[0]
                b = right.execute(counts).fetchone()[0]
                if a != b or any(
                    x != y
                    for x, y in zip(
                        left.execute(query), right.execute(query), strict=True
                    )
                ):
                    changed[table] = (a, b)
        return changed

    def _copy(self, destination: Path, *, restore: bool) -> None:
        target = destination.absolute()
        for suffix in ("", "-wal", "-shm", "-journal"):
            if os.path.lexists(f"{target}{suffix}"):
                raise FileExistsError("Destination or SQLite sidecar already exists")
        deadline = time.monotonic() + _COPY_SECONDS

        def progress(status: int, remaining: int, total: int) -> None:
            if time.monotonic() >= deadline:
                raise TimeoutError("Snapshot copy deadline exceeded")

        with tempfile.TemporaryDirectory(dir=target.parent) as directory:
            temporary = Path(directory) / "snapshot.db"
            temporary.touch(mode=0o600)
            with closing(sqlite3.connect(temporary)) as snapshot:
                snapshot.execute("PRAGMA trusted_schema = OFF")
                with self.transaction() as source:
                    source.backup(snapshot, pages=256, progress=progress)
                snapshot.execute("PRAGMA journal_mode = DELETE")
                _validate(snapshot, full=True)
                if restore:
                    with snapshot:
                        from .portal_access import restore as revoke_portal

                        revoke_portal(snapshot)
                        snapshot.execute("DELETE FROM synthetic_template")
                        snapshot.execute(
                            "INSERT OR IGNORE INTO sales_freeze SELECT id FROM organizations"
                        )
                        snapshot.execute("DELETE FROM sales_assignment")
                        snapshot.execute(
                            "UPDATE mobile_order SET state='expired', token=NULL, version=version+1 WHERE state IN ('sent','taken','draft','returned')"
                        )
                        snapshot.execute("DELETE FROM campaign_alias")
                        snapshot.execute(
                            "UPDATE campaign_award SET proof=lower(hex(randomblob(16))) WHERE state='available'"
                        )
                        snapshot.execute(
                            """UPDATE campaign_award_voucher
                               SET state='revoked', revoked_by=NULL,
                                   revoked_ts=unixepoch(), revoked_reason='restore'
                               WHERE state='active'"""
                        )
                        snapshot.execute("DELETE FROM pos_seller")
                        snapshot.execute(
                            "UPDATE team_goal SET revoked=1 WHERE shift IN (SELECT id FROM sales_shift WHERE closed IS NULL)"
                        )
                        snapshot.execute("DELETE FROM sales_check")
                        snapshot.execute("DELETE FROM sessions")
                        snapshot.execute("UPDATE integration SET enabled = 0")
                        snapshot.execute("UPDATE occupancy SET valid = 0")
                        # A snapshot cannot prove that consent is still current.
                        snapshot.execute(
                            """INSERT INTO customer_event
                            (organization_id,branch_id,customer_id,seq,action,ts)
                            SELECT organization_id,branch_id,id,(version+1)*2,'restore',unixepoch()
                            FROM customer WHERE active=1"""
                        )
                        snapshot.execute(
                            """UPDATE customer SET active=0,visits=0,digest=NULL,
                            version=version+1 WHERE active=1"""
                        )
                        # Mark private profiles for post-restore reconciliation without silent reuse.
                        snapshot.execute(
                            """INSERT INTO customer_private_event
                            (organization_id,branch_id,customer_id,profile_ref,ts,actor_kind,actor_id,action,purpose)
                            SELECT organization_id,branch_id,customer_id,profile_ref,unixepoch(),'system',NULL,'restore_flag','recovery'
                            FROM customer_private_profile WHERE revalidation_required=0"""
                        )
                        snapshot.execute(
                            """UPDATE customer_private_profile
                            SET revalidation_required=1,version=version+1,updated_ts=unixepoch()
                            WHERE revalidation_required=0"""
                        )
                        # Invalidate pending photo upload grants and flag stored photos for reconciliation.
                        snapshot.execute("DELETE FROM customer_private_photo_grant")
                        snapshot.execute(
                            """INSERT INTO customer_private_photo_event
                            (organization_id,branch_id,customer_id,photo_id,ts,actor_kind,actor_id,action,purpose)
                            SELECT organization_id,branch_id,customer_id,photo_id,unixepoch(),'system',NULL,'restore_flag','recovery'
                            FROM customer_private_photo WHERE revalidation_required=0"""
                        )
                        snapshot.execute(
                            """UPDATE customer_private_photo
                            SET revalidation_required=1,version=version+1,updated_ts=unixepoch()
                            WHERE revalidation_required=0"""
                        )
                        # Destroy open verification challenges and require post-restore consent reconciliation.
                        snapshot.execute("DELETE FROM customer_contact_challenge")
                        snapshot.execute(
                            """INSERT INTO customer_contact_consent_event
                            (organization_id,branch_id,customer_id,ts,purpose,channel,
                             notice_version,consent_version,action,decision,actor_kind,
                             actor_id,source,reason)
                            SELECT organization_id,branch_id,customer_id,unixepoch(),
                                   purpose,channel,notice_version,version+1,
                                   'restore_flag',NULL,'system',NULL,'recovery','recovery'
                            FROM customer_contact_consent
                            WHERE granted=1 AND revalidation_required=0"""
                        )
                        snapshot.execute(
                            """UPDATE customer_contact_consent
                            SET revalidation_required=1,version=version+1,updated_ts=unixepoch()
                            WHERE granted=1 AND revalidation_required=0"""
                        )
                        snapshot.execute(
                            """INSERT INTO customer_contact_event
                            (organization_id,branch_id,customer_id,ts,destination_type,
                             destination_version,channel,action,actor_kind,actor_id,reason)
                            SELECT organization_id,branch_id,customer_id,unixepoch(),
                                   destination_type,destination_version,NULL,
                                   'restore_flag','system',NULL,'recovery'
                            FROM customer_contact_verification
                            WHERE revoked_ts IS NULL AND revalidation_required=0"""
                        )
                        snapshot.execute(
                            """UPDATE customer_contact_verification
                            SET revalidation_required=1,updated_ts=unixepoch()
                            WHERE revoked_ts IS NULL AND revalidation_required=0"""
                        )
                        # Revoke all active Web Push subscriptions on restore because
                        # portal accounts are cleared and old devices must never receive
                        # phantom notifications after a rollback.
                        snapshot.execute(
                            """INSERT INTO customer_push_event
                               (organization_id, branch_id, customer_id, subscription_id, ts,
                                action, actor_kind, actor_id, reason)
                               SELECT organization_id, branch_id, customer_id, id, unixepoch(),
                                      'restore_revoked', 'system', NULL, 'recovery'
                               FROM customer_push_subscription
                               WHERE state='active'"""
                        )
                        snapshot.execute(
                            """UPDATE customer_push_subscription
                               SET state='revoked', revalidation_required=1,
                                   revoked_ts=unixepoch(), revoked_reason='recovery',
                                   updated_ts=unixepoch()
                               WHERE state='active'"""
                        )
                        # Freeze outbound reward notice dispatch on restore and require
                        # explicit reconciliation before resuming (never auto-resend).
                        snapshot.execute(
                            """UPDATE reward_dispatch_policy
                               SET dispatcher_enabled=0,
                                   paused=1,
                                   restore_frozen=1,
                                   version=version+1,
                                   updated_ts=unixepoch()"""
                        )
                        snapshot.execute(
                            """INSERT OR IGNORE INTO reward_dispatch_policy (
                                   organization_id, version, dispatcher_enabled, paused,
                                   restore_frozen, rehearsal, updated_ts
                               )
                               SELECT id, 1, 0, 1, 1, 1, unixepoch() FROM organizations"""
                        )
                        snapshot.execute(
                            """INSERT INTO reward_notice_event
                               (notice_id, organization_id, branch_id, ts,
                                actor_kind, actor_id, action, channel, reason)
                               SELECT id, organization_id, branch_id, unixepoch(),
                                      'system', NULL, 'restore_frozen', NULL, 'recovery'
                               FROM reward_notice
                               WHERE state IN ('queued','sending','transient_failed')"""
                        )
                        snapshot.execute(
                            """UPDATE reward_notice_dispatch
                               SET state='unknown_outcome', lease_owner=NULL,
                                   lease_expires_ts=NULL, last_reason='restore_in_flight',
                                   next_attempt_ts=0, updated_ts=unixepoch()
                               WHERE state='sending'"""
                        )
                        snapshot.execute(
                            """UPDATE reward_notice_dispatch
                               SET state='pending_review', last_reason='restore_frozen',
                                   next_attempt_ts=0, updated_ts=unixepoch()
                               WHERE state IN ('queued','transient_failed')"""
                        )
                        snapshot.execute(
                            """UPDATE reward_notice
                               SET state=CASE
                                   WHEN EXISTS(
                                       SELECT 1 FROM reward_notice_dispatch d
                                       WHERE d.notice_id=reward_notice.id
                                         AND d.state='unknown_outcome'
                                   ) THEN 'unknown_outcome'
                                   ELSE 'pending_review'
                               END,
                               reason='restore_frozen',
                               version=version+1,
                               updated_ts=unixepoch()
                               WHERE state IN ('queued','sending','transient_failed')"""
                        )
            # A same-filesystem hard link publishes the finished file atomically
            # and fails if another process created the destination in the meantime.
            os.link(temporary, target)


def main() -> None:
    """Copy to an unused path or compare two existing private snapshots."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore", "compare"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    database = Database(args.source)
    try:
        if args.operation == "compare":
            changes = database.differences(args.destination)
            for table, (before, after) in changes.items():
                print(table, before, after)
            if changes:
                parser.exit(2, "Differences require independent review\n")
            print(
                "Matching snapshots only. Check independent receipts before recovery."
            )
        elif args.operation == "backup":
            database.backup(args.destination)
        else:
            database.restore(args.destination)
    except (OSError, sqlite3.Error, DatabaseBusy, InvalidDatabase, TimeoutError) as exc:
        parser.exit(1, f"{args.operation} failed ({type(exc).__name__})\n")


if __name__ == "__main__":
    main()
