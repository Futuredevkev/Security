"""Install, update and undo a release on a DISPOSABLE Linux machine with systemd.

It creates accounts, services and data, so never run it on a store computer.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).parent
CONFIG = Path("/etc/commerce")
DATA = Path("/var/lib/commerce")
VIDEO = Path("/srv/rehearsal-video")
RELEASE = Path()
DISK = Path()

# Writes a newer data version and stops, like a release with a faulty migration
BROKEN = b"""import sqlite3
conn = sqlite3.connect("/var/lib/commerce/store.db")
conn.execute("DELETE FROM organizations")
conn.execute("PRAGMA user_version = 999")
conn.commit()
raise SystemExit(1)
"""


def install(release: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    digest = hashlib.sha256(release.read_bytes()).hexdigest()
    return subprocess.run(
        [sys.executable, str(HERE / "install.py"), str(release), "--sha256", digest]
        + ["--language", "en", *extra],
        capture_output=True,
        text=True,
        timeout=900,
    )


def active(unit: str) -> bool:
    return subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0


class InstallRehearsal(unittest.TestCase):
    def test_1_install(self) -> None:
        """Both pages answer and the first copies reach the second disk."""
        VIDEO.mkdir()
        with closing(sqlite3.connect(VIDEO / "frigate.db")) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("CREATE TABLE event(id TEXT)")
            conn.commit()
        result = install(
            RELEASE,
            *("--origin", "https://admin.example.test"),
            *("--portal-origin", "https://club.example.test"),
            *("--copy-to", str(DISK), "--video-config", str(VIDEO)),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for unit in (
            "commercial.service",
            "commercial-portal.service",
            "commercial-backup.timer",
            "video-backup.timer",
        ):
            self.assertTrue(active(unit), unit)
        self.assertEqual((CONFIG / "private.json").stat().st_mode & 0o777, 0o640)
        for name in ("commercial", "frigate"):
            self.assertEqual(len(list(DISK.glob(name + "-*.db"))), 1, name)
        for folder in (DATA / "copies", Path("/var/backups/commerce-video")):
            status = json.loads((folder / "status.json").read_text())
            self.assertIsNone(status["error"])
            # The staff app has to read it to warn the owner
            subprocess.run(
                ["runuser", "-u", "commerce", "--", "cat", folder / "status.json"],
                check=True,
                capture_output=True,
            )
        # Secrets belong in the private file alone
        secret = json.loads((CONFIG / "private.json").read_text())["secret"]
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_2_failed_update_returns_with_its_data(self) -> None:
        """A release that damages the data is replaced along with that data."""
        with closing(sqlite3.connect(DATA / "store.db")) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            conn.execute("INSERT INTO organizations(id,name) VALUES('a','Rehearsal')")
            conn.commit()
        before = Path("/opt/commerce/current").resolve()
        broken = RELEASE.with_name("broken.zip")
        with zipfile.ZipFile(RELEASE) as old, zipfile.ZipFile(broken, "w") as new:
            for info in old.infolist():
                data = old.read(info)
                if info.filename == "REVISION":
                    data = b"f" * 40 + b"\n"
                elif info.filename == "commercial/__main__.py":
                    data = BROKEN
                new.writestr(info, data)
        result = install(broken)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("previous release is running again", result.stdout)
        self.assertEqual(Path("/opt/commerce/current").resolve(), before)
        self.assertTrue(active("commercial.service"))
        self.assertTrue(active("commercial-portal.service"))
        with closing(sqlite3.connect(DATA / "store.db")) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], version)
            self.assertEqual(
                conn.execute("SELECT name FROM organizations").fetchall(),
                [("Rehearsal",)],
            )
        self.assertEqual(len(list((DATA / "updates").glob("*/failed/store.db"))), 1)

    def test_3_repeating_keeps_settings(self) -> None:
        """Running it again repairs the services and changes no setting."""
        settings = (CONFIG / "private.json").read_bytes()
        subprocess.run(["systemctl", "disable", "--now", "commercial.service"])
        result = install(RELEASE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((CONFIG / "private.json").read_bytes(), settings)
        time.sleep(1)
        self.assertTrue(active("commercial.service"))

    def test_4_missing_disk_is_reported(self) -> None:
        """The local copy still happens and the status names the disk."""
        subprocess.run(["umount", DISK], check=True)
        job = subprocess.run(["systemctl", "start", "commercial-backup.service"])
        self.assertNotEqual(job.returncode, 0)
        status = json.loads((DATA / "copies/status.json").read_text())
        self.assertEqual(status["error"], "external_missing")
        self.assertEqual(list(DISK.iterdir()), [])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("disk", type=Path, help="mounted folder on another disk")
    args = parser.parse_args()
    if os.environ.get("DISPOSABLE_MACHINE") != "yes":
        parser.error("Set DISPOSABLE_MACHINE=yes on a machine you can throw away")
    if CONFIG.exists() or DATA.exists():
        parser.error("This machine already has an installation")
    RELEASE, DISK = args.release.absolute(), args.disk.absolute()
    unittest.main(argv=[sys.argv[0]], verbosity=2)
