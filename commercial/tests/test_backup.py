"""Scheduled copies: verification, the second disk, pruning and owner notices."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from commercial import backup, staff_notices
from commercial.db import Database
from commercial.models import BackupSettings
from commercial.service import Service
from commercial.store import Row
from commercial.tests.test_api import ROOT, AdministrationFixture

NOW = 1_800_000_000


class TestBackup(AdministrationFixture):
    def setUp(self) -> None:
        super().setUp()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "copies"
        self.disk = self.root / "disk"
        self.disk.mkdir()
        self.photos = self.root / "photos"
        self.photos.mkdir()
        (self.photos / "one.bin").write_bytes(b"encrypted")

    def run_copy(self, now: int = NOW, keep: int = 14, same_disk: bool = False) -> Row:
        jobs = [
            ("commercial", self.settings.database, backup._copy_commercial),
            ("photos", self.photos, backup._copy_photos),
        ]

        def device(path: Path) -> int:
            return 2 if path == self.disk and not same_disk else 1

        with patch.object(backup, "_device", device):
            return backup.run(
                jobs,
                folder=self.folder,
                copy_to=self.disk,
                keep=keep,
                reserve_mb=1,
                now=now,
            )

    def test_copy_can_be_restored_from_the_other_disk(self) -> None:
        """Both destinations hold the same verified files and no leftovers."""
        status = self.run_copy()
        self.assertEqual((status["success"], status["error"]), (NOW, None))
        names = sorted(p.name for p in self.disk.iterdir())
        self.assertEqual(
            names,
            ["commercial-20270115T080000Z.db", "photos-20270115T080000Z.zip"],
        )
        self.assertEqual(
            sorted(p.name for p in self.folder.iterdir()), [*names, "status.json"]
        )
        recovered = self.root / "recovered.db"
        Database(self.disk / names[0]).restore(recovered)
        with Database(recovered).transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT id FROM organizations").fetchone()[0], self.org
            )
        with zipfile.ZipFile(self.disk / names[1]) as archive:
            self.assertEqual(archive.read("one.bin"), b"encrypted")

    def test_keeps_the_newest_and_foreign_files(self) -> None:
        """Pruning only touches files that this job named."""
        self.run_copy()
        foreign = self.disk / "commercial-old.db"
        foreign.touch()
        for day in range(1, 4):
            self.run_copy(NOW + day * 86400, keep=2)
        for folder in (self.folder, self.disk):
            self.assertEqual(len(list(folder.glob("commercial-2*.db"))), 2)
            self.assertEqual(len(list(folder.glob("photos-*.zip"))), 2)
        self.assertTrue(foreign.exists())

    def test_missing_disk_keeps_the_local_copy_and_the_last_success(self) -> None:
        """An unmounted disk is an empty folder on the main one."""
        self.run_copy()
        status = self.run_copy(NOW + 60, same_disk=True)
        self.assertEqual(status["error"], "external_missing")
        self.assertEqual(status["success"], NOW)
        self.assertEqual(len(list(self.folder.glob("commercial-*.db"))), 2)
        self.assertEqual(len(list(self.disk.glob("commercial-*.db"))), 1)

    def test_damage_and_full_disks_are_reported(self) -> None:
        """No failure leaves a partial file that looks like a copy."""
        with patch.object(backup, "_digest", side_effect=["a", "b"]):
            self.assertEqual(self.run_copy()["error"], "external_damaged")
        self.assertEqual(list(self.disk.iterdir()), [])
        with patch("commercial.backup.shutil.disk_usage") as usage:
            usage.return_value.free = 10
            self.assertEqual(self.run_copy(NOW + 1)["error"], "space")
        broken = self.root / "events.db"
        broken.write_bytes(b"not a database, and long enough to be read as one" * 100)
        status = backup.run(
            [("events", broken, backup._copy_sqlite)],
            folder=self.root / "video",
            copy_to=None,
            keep=2,
            reserve_mb=1,
            now=NOW,
        )
        self.assertEqual(status["error"], "failed")
        self.assertEqual(
            [p.name for p in (self.root / "video").iterdir()], ["status.json"]
        )

    def test_command_copies_a_database_in_use(self) -> None:
        """The recorder keeps writing while its file is copied."""
        source = self.root / "frigate.db"
        with closing(sqlite3.connect(source)) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("CREATE TABLE event(id TEXT)")
            conn.execute("INSERT INTO event VALUES('a')")
            conn.commit()
            conn.execute("INSERT INTO event VALUES('unfinished')")
            result = subprocess.run(
                [sys.executable, "-m", "commercial.backup"]
                + ["--sqlite", str(source), "--to", str(self.folder)],
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        (copy,) = self.folder.glob("frigate-*.db")
        with closing(sqlite3.connect(copy)) as conn:
            self.assertEqual(conn.execute("SELECT id FROM event").fetchall(), [("a",)])

    def test_health_and_one_notice_per_missing_copy(self) -> None:
        """The owner sees the reason, and hears about each gap once."""
        self.assertEqual(
            self.client.get(ROOT + "health").json()["backup"], {"configured": False}
        )
        video = self.root / "video"
        video.mkdir()
        settings = self.settings.model_copy(
            update={
                "backup": BackupSettings(folder=self.folder, video_folder=video),
            }
        )
        service = Service(settings)
        shop = self.change("businesses", name="Shop")
        self.change("branches", business_id=shop["id"], name="Center")

        def told() -> list[tuple[str, str]]:
            with service.store() as store:
                return [
                    (row["subject"].partition(":")[2], row["reason"])
                    for row in store.conn.execute(
                        "SELECT subject,reason FROM staff_notice ORDER BY ts,subject"
                    )
                ]

        self.run_copy()
        (video / "status.json").write_text(
            json.dumps({"attempt": NOW, "success": NOW, "error": None})
        )
        staff_notices.collect_backups(service, NOW + 3600)
        self.assertEqual(told(), [])
        self.run_copy(NOW + 7200, same_disk=True)
        for _ in range(2):
            staff_notices.collect_backups(service, NOW + 7300)
        self.assertEqual(told(), [("commercial", "external_missing")])
        staff_notices.collect_backups(service, NOW + 31 * 3600)
        self.assertEqual(told()[1:], [("video", "late")])
        report = backup.health(settings.backup, NOW + 7300)
        self.assertEqual(report["commercial"]["state"], "failed")
        self.assertEqual(report["video"]["state"], "ok")
        self.assertNotIn(str(self.root.name), json.dumps(report))

    def test_folders_are_absolute_and_distinct(self) -> None:
        """A copy next to itself protects nothing."""
        with self.assertRaises(ValidationError):
            BackupSettings(folder=Path("relative"))
        with self.assertRaises(ValidationError):
            BackupSettings(folder=self.folder, copy_to=self.folder)
