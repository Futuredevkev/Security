"""Installer checks that need no service manager. The rest is rehearsed."""

import argparse
import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from commercial.deployment import install
from commercial.models import Settings

REVISION = b"a" * 40 + b"\n"


class InstallTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("CONFIG", "DATA", "UNITS"):
            folder = self.root / name.lower()
            folder.mkdir()
            self.enterContext(patch.object(install, name, folder))
        self.enterContext(
            patch.object(install, "DATABASE", self.root / "data/store.db")
        )
        self.enterContext(patch("commercial.deployment.install.shutil.chown"))

    def archive(self, **files: bytes) -> tuple[Path, str]:
        path = self.root / "release.zip"
        with zipfile.ZipFile(path, "w") as target:
            for name, data in files.items():
                target.writestr(name, data)
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def test_rejects_altered_or_escaping_archives(self) -> None:
        path, digest = self.archive(REVISION=REVISION, LICENSE=b"x")
        self.assertEqual(
            set(install.read_release(path, digest)), {"REVISION", "LICENSE"}
        )
        with self.assertRaisesRegex(install.InstallError, "sha256"):
            install.read_release(path, "0" * 64)
        for name in ("../outside", "/etc/passwd", "a\\..\\b"):
            path, digest = self.archive(**{"REVISION": REVISION, name: b"x"})
            with self.assertRaisesRegex(install.InstallError, "path"):
                install.read_release(path, digest)
        with self.assertRaisesRegex(install.InstallError, "revision"):
            install.read_release(*self.archive(LICENSE=b"x"))

    def test_generated_settings_are_valid_and_independent(self) -> None:
        video = self.root / "video"
        video.mkdir()
        (video / "frigate.db").touch()
        disk = self.root / "disk"
        with patch.object(install, "VIDEO_COPIES", self.root / "copies"):
            install.configure(
                "https://admin.example.test", "https://club.example.test", disk, video
            )
        texts = [
            (install.CONFIG / name).read_text("utf-8")
            for name in ("private.json", "portal.json")
        ]
        staff, portal = map(Settings.model_validate_json, texts)
        self.assertNotEqual(staff.secret, portal.secret)
        self.assertIsNone(portal.setup_token)
        self.assertEqual(staff.database, portal.database)
        assert staff.backup is not None
        self.assertEqual(staff.backup.copy_to, disk)
        self.assertIn("frigate.db", (install.CONFIG / "video-backup.env").read_text())
        # A second run must not replace the secrets
        with self.assertRaises(FileExistsError):
            install.configure("https://admin.example.test", None, None, None)
        self.assertEqual(
            json.loads(texts[0])["secret"], staff.secret.get_secret_value()
        )

    def test_refuses_answers_that_would_not_work(self) -> None:
        def ask(**answers: object) -> None:
            fields: dict[str, object] = {
                "origin": "https://admin.example.test",
                "portal_origin": None,
                "copy_to": None,
                "video_config": None,
            }
            install.ask(
                argparse.Namespace(**{**fields, **answers}), install.TEXTS["en"]
            )

        ask()
        for answers, reason in (
            ({"origin": "http://admin.example.test"}, "HTTPS"),
            ({"origin": "https://admin.example.test/path"}, "HTTPS"),
            ({"portal_origin": "https://admin.example.test:8443"}, "host name"),
            ({"copy_to": self.root / "missing"}, "does not exist"),
            # A Windows path has characters that systemd would read as escapes
            (
                {"copy_to": self.root},
                "does not exist" if os.name == "nt" else "same disk",
            ),
            ({"video_config": self.root}, "recorder"),
        ):
            with (
                self.subTest(answers),
                self.assertRaisesRegex(install.InstallError, reason),
            ):
                ask(**answers)

    def test_both_languages_say_the_same_things(self) -> None:
        self.assertEqual(install.TEXTS["en"].keys(), install.TEXTS["es"].keys())
