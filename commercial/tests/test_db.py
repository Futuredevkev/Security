"""Storage invariants using synthetic, isolated SQLite files."""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from commercial import db
from commercial.db import Database, DatabaseBusy, InvalidDatabase


class TestCommercialStorage(unittest.TestCase):
    def setUp(self) -> None:
        """Prepare two organizations with identical local names."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = Database(self.root / "local.sqlite")
        self.database.migrate()
        with self.database.transaction(write=True) as conn:
            for org in ("a", "b"):
                conn.execute(
                    "INSERT INTO organizations(id, name) VALUES (?, 'Example')", (org,)
                )
                conn.execute(
                    "INSERT INTO businesses(id, organization_id, name) VALUES (?, ?, 'Main')",
                    (org, org),
                )
                conn.execute(
                    "INSERT INTO branches(id, organization_id, business_id, name) VALUES (?, ?, ?, 'City')",
                    (org, org, org),
                )
                conn.execute(
                    "INSERT INTO installations(id, organization_id, branch_id, name) VALUES (?, ?, ?, 'Source')",
                    (org, org, org),
                )
                conn.execute(
                    "INSERT INTO users(id, organization_id, username, password_hash, role) VALUES (?, ?, 'Local', 'fixture', 'owner')",
                    (org, org),
                )

    def test_compare_does_not_promote_or_disclose(self) -> None:
        """Flag same-size changes and reject self-comparison without exposing rows."""
        snapshot = self.root / "old.db"
        self.database.backup(snapshot)
        previous = Database(snapshot)
        self.assertEqual(previous.differences(self.database.path), {})
        with self.assertRaises(InvalidDatabase):
            previous.differences(snapshot)
        with self.database.transaction(write=True) as conn:
            conn.execute("UPDATE branches SET name='Private' WHERE id='a'")
        self.assertEqual(previous.differences(self.database.path), {"branches": (2, 2)})
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "commercial.db",
                "compare",
                snapshot,
                self.database.path,
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("branches", result.stdout)
        self.assertNotIn("Private", result.stdout + result.stderr)

    def test_upgrade_and_restore_each_prior_revision(self) -> None:
        """Preserve tenant data through repeat upgrades and isolated recovery."""
        for revision in range(1, len(db._MIGRATIONS)):
            with self.subTest(revision=revision):
                source = Database(self.root / f"old-{revision}.db")
                with patch.object(db, "_MIGRATIONS", db._MIGRATIONS[:revision]):
                    source.migrate()
                    with source.transaction(write=True) as conn:
                        conn.execute(
                            "INSERT INTO organizations(id,name) VALUES('a','Example')"
                        )
                source.migrate()
                source.migrate()
                snapshot = Database(self.root / f"snapshot-{revision}.db")
                restored = Database(self.root / f"restore-{revision}.db")
                source.backup(snapshot.path)
                snapshot.restore(restored.path)
                with restored.transaction() as conn:
                    db._validate(conn, full=True)
                    self.assertEqual(
                        conn.execute(
                            "SELECT name FROM organizations WHERE id='a'"
                        ).fetchone()[0],
                        "Example",
                    )

    def test_upgrade_from_phase_one(self) -> None:
        original = Database(self.root / "previous.db")
        with patch.object(db, "_MIGRATIONS", db._MIGRATIONS[:1]):
            original.migrate()
            with original.transaction(write=True) as conn:
                conn.execute("INSERT INTO organizations(id,name) VALUES('a','Example')")
        original.migrate()
        with original.transaction() as conn:
            self.assertEqual(
                conn.execute("PRAGMA user_version").fetchone()[0], len(db._MIGRATIONS)
            )
            self.assertEqual(
                conn.execute("SELECT name FROM organizations").fetchone()[0], "Example"
            )
            self.assertIsNone(conn.execute("SELECT * FROM crossing").fetchone())

    def test_reopen_and_defaults(self) -> None:
        with self.database.transaction(write=True) as conn:
            conn.execute("ANALYZE")
        self.database.migrate()
        with self.database.transaction() as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            row = conn.execute("SELECT * FROM organizations WHERE id='a'").fetchone()
            self.assertEqual(row["currency"], "UYU")
            self.assertEqual(row["timezone"], "America/Montevideo")
            self.assertEqual(row["version"], 1)
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("UPDATE organizations SET name='Changed'")

    def test_database_rejects_invalid_ownership_and_roles(self) -> None:
        invalid = [
            "INSERT INTO branches VALUES ('x', 'a', 'b', 'Other', 1)",
            "INSERT INTO installations VALUES ('x', 'b', 'a', 'Other', 1)",
            "INSERT INTO registers VALUES ('x', 'a', 'b', 'Other', 1)",
            "INSERT INTO integration(organization_id,installation_id,enabled) VALUES ('b', 'a', 1)",
            "INSERT INTO integration(organization_id,installation_id,enabled) VALUES ('a', 'a', 2)",
            "INSERT INTO users(id,organization_id,username,password_hash,role,branch_id,active,version) VALUES ('x','a','other','hash','cashier','b',1,1)",
            "INSERT INTO users(id,organization_id,username,password_hash,role,branch_id,active,version) VALUES ('x','a','other','hash','manager',NULL,1,1)",
            "INSERT INTO users(id,organization_id,username,password_hash,role,branch_id,active,version) VALUES ('x','a','other','hash','admin','a',1,1)",
            "INSERT INTO users(id,organization_id,username,password_hash,role,branch_id,active,version) VALUES ('x','a','other','hash','unknown',NULL,1,1)",
            "INSERT INTO sessions VALUES ('hash','a','b',100)",
            "INSERT INTO commands VALUES ('a','b','key','hash','{}',100)",
            "INSERT INTO audit VALUES (1,1,'a','b','a','test','item',100,'request')",
            "INSERT INTO audit VALUES (1,1,'a','a','b','test','item',100,'request')",
        ]
        with self.database.transaction(write=True) as conn:
            for statement in invalid:
                with (
                    self.subTest(statement=statement),
                    self.assertRaises(sqlite3.IntegrityError),
                ):
                    conn.execute(statement)

    def test_local_uniqueness(self) -> None:
        with self.database.transaction(write=True) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO businesses VALUES ('x', 'a', 'MAIN', 1)")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO users(id,organization_id,username,password_hash,role,branch_id,active,version) VALUES ('x','a','local','hash','admin',NULL,1,1)"
                )
            for org in ("a", "b"):
                conn.execute(
                    "INSERT INTO commands VALUES (?,?,'key','hash','{}',100)",
                    (org, org),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO commands VALUES ('a','a','key','hash','{}',100)"
                )

    def test_audit_rejects_replace_update_and_delete(self) -> None:
        with self.database.transaction(write=True) as conn:
            conn.execute(
                "INSERT INTO audit VALUES (1,1,'a','a','a','change','a',100,'request')"
            )
            for statement in (
                "UPDATE audit SET ts=101",
                "DELETE FROM audit",
                "REPLACE INTO audit VALUES (1,1,'a','a','a','changed','a',101,'other')",
            ):
                with (
                    self.subTest(statement=statement),
                    self.assertRaises(sqlite3.IntegrityError),
                ):
                    conn.execute(statement)

    def test_failed_write_rolls_back(self) -> None:
        with (
            self.assertRaises(sqlite3.IntegrityError),
            self.database.transaction(write=True) as conn,
        ):
            conn.execute("UPDATE organizations SET name='Changed'")
            conn.execute(
                "INSERT INTO integration(organization_id,installation_id,enabled) VALUES ('a','b',1)"
            )
        with self.database.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM organizations WHERE name='Example'"
                ).fetchone()[0],
                2,
            )

    def test_idle_wal_allows_checkpoint_and_shared_writer_timeout(self) -> None:
        """An idle staff handle must neither pin history nor accept writes."""
        other = Database(self.database.path)
        with closing(self.database.open_wal()) as idle:
            self.assertFalse(idle.in_transaction)
            with self.assertRaises(sqlite3.OperationalError):
                idle.execute("UPDATE organizations SET name='Unexpected'")
            with self.database.transaction(write=True) as writer:
                writer.execute("UPDATE organizations SET name='Committed'")
                with (
                    patch.object(db, "_BUSY_SECONDS", 0.02),
                    self.assertRaisesRegex(DatabaseBusy, "writer saturated"),
                ):
                    with other.transaction(write=True):
                        self.fail("Second application bypassed writer admission")
            with other.transaction(write=True) as writer:
                self.assertEqual(
                    writer.execute("SELECT name FROM organizations LIMIT 1").fetchone()[
                        0
                    ],
                    "Committed",
                )
            with closing(sqlite3.connect(self.database.path)) as conn:
                self.assertEqual(
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone(),
                    (0, 0, 0),
                )

    def test_busy_writer_is_bounded_while_readers_see_committed_data(self) -> None:
        with self.database.transaction(write=True) as writer:
            writer.execute("UPDATE organizations SET name='Changed'")
            with self.database.transaction() as reader:
                self.assertEqual(
                    reader.execute("SELECT name FROM organizations LIMIT 1").fetchone()[
                        0
                    ],
                    "Example",
                )
            with (
                patch.object(db, "_BUSY_SECONDS", 0.02),
                self.assertRaises(DatabaseBusy),
            ):
                with self.database.transaction(write=True):
                    self.fail("Concurrent writer entered a reserved transaction")
        with self.database.transaction(write=True) as writer:
            self.assertEqual(
                writer.execute("SELECT name FROM organizations LIMIT 1").fetchone()[0],
                "Changed",
            )

    def test_interrupted_migration_rolls_back_ddl_and_keeps_version(self) -> None:
        migration = self.root / "broken.sql"
        migration.write_text(
            "CREATE TABLE partial (id TEXT);\nINSERT INTO missing VALUES (1);",
            encoding="utf-8",
        )
        with patch.object(db, "_MIGRATIONS", (*db._MIGRATIONS, migration)):
            with self.assertRaises(sqlite3.OperationalError):
                self.database.migrate()
        with self.database.transaction() as conn:
            self.assertEqual(
                conn.execute("PRAGMA user_version").fetchone()[0], len(db._MIGRATIONS)
            )
            self.assertIsNone(
                conn.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='partial'"
                ).fetchone()
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM organizations").fetchone()[0], 2
            )

    def test_abrupt_process_exit_invalidates_uncommitted_migration(self) -> None:
        migration = self.root / "upgrade.sql"
        migration.write_text(
            "CREATE TABLE transient (id TEXT);\nUPDATE organizations SET name='Pending';",
            encoding="utf-8",
        )
        # Exit after DDL, DML, and the version change, bypassing Python cleanup.
        child = """
import os
import sys
from pathlib import Path
from commercial import db
db._MIGRATIONS += (Path(sys.argv[2]),)
db._validate = lambda *args, **kwargs: os._exit(37)
db.Database(Path(sys.argv[1])).migrate()
"""
        process = subprocess.run(
            [sys.executable, "-c", child, self.database.path, migration], timeout=15
        )
        self.assertEqual(process.returncode, 37)
        self.database.migrate()
        with self.database.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM organizations WHERE name='Example'"
                ).fetchone()[0],
                2,
            )
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_unrelated_database_is_untouched(self) -> None:
        path = self.root / "unrelated.sqlite"
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE separate (id TEXT)")
        original = path.read_bytes()
        with self.assertRaises(InvalidDatabase):
            Database(path).migrate()
        self.assertEqual(path.read_bytes(), original)

    def test_incompatible_versions_or_missing_indexes_rejected(self) -> None:
        for index, statement in enumerate(
            (
                "PRAGMA application_id = 42",
                "PRAGMA user_version = 2147483647",
                "DROP INDEX audit_org",
            )
        ):
            with self.subTest(statement=statement):
                path = self.root / f"invalid-{index}.sqlite"
                self.database.backup(path)
                with closing(sqlite3.connect(path)) as conn:
                    conn.execute(statement)
                with self.assertRaises(InvalidDatabase):
                    Database(path).migrate()

    def test_snapshot_includes_committed_wal_and_excludes_later_writes(self) -> None:
        snapshot = self.root / "backup.sqlite"
        with self.database.transaction():
            with self.database.transaction(write=True) as conn:
                conn.execute("INSERT INTO sessions VALUES ('token','a','a',100)")
                conn.execute("INSERT INTO integration VALUES ('a','a',1,'fixture')")
                conn.execute(
                    "INSERT INTO commands VALUES ('a','a','id','hash','{}',100)"
                )
            self.assertGreater(Path(f"{self.database.path}-wal").stat().st_size, 0)
            with self.database.transaction(write=True) as writer:
                writer.execute("UPDATE organizations SET name='Uncommitted'")
                self.database.backup(snapshot)
        recovered = Database(self.root / "recovered.sqlite")
        Database(snapshot).restore(recovered.path)
        recovered.migrate()
        with recovered.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM sessions").fetchone()[0], 0
            )
            self.assertEqual(
                conn.execute("SELECT name FROM organizations LIMIT 1").fetchone()[0],
                "Example",
            )
            self.assertEqual(
                conn.execute("SELECT enabled FROM integration").fetchone()[0], 0
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM commands").fetchone()[0], 1
            )
        with Database(snapshot).transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT enabled FROM integration").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM sessions").fetchone()[0], 1
            )

    def test_restore_rejects_inconsistent_snapshot(self) -> None:
        path = self.root / "invalid.sqlite"
        self.database.backup(path)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute(
                "INSERT INTO integration(organization_id,installation_id,enabled) VALUES ('a','b',1)"
            )
        destination = self.root / "restored.sqlite"
        with self.assertRaises(InvalidDatabase):
            Database(path).restore(destination)
        self.assertFalse(destination.exists())

    def test_timeout_and_existing_sidecars_do_not_publish_output(self) -> None:
        destination = self.root / "snapshot.sqlite"
        with patch.object(db, "_COPY_SECONDS", 0), self.assertRaises(TimeoutError):
            self.database.backup(destination)
        Path(f"{destination}-wal").touch()
        with self.assertRaises(FileExistsError):
            self.database.restore(destination)
        self.assertFalse(destination.exists())

    def test_cli_round_trip_and_refusal_to_overwrite(self) -> None:
        snapshot = self.root / "snapshot.sqlite"
        destination = self.root / "recovered.sqlite"
        args = [sys.executable, "-m", "commercial.db"]
        subprocess.run(
            [*args, "backup", self.database.path, snapshot], check=True, timeout=15
        )
        subprocess.run(
            [*args, "restore", snapshot, destination], check=True, timeout=15
        )
        before = destination.read_bytes()
        failed = subprocess.run(
            [*args, "restore", snapshot, destination], capture_output=True, timeout=15
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(before, destination.read_bytes())
