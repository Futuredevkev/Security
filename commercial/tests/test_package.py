"""Validate local rehearsal packaging without a checkout or browser build."""

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from commercial.deployment.package import collect, package


class PackageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.web = self.root / "commercial/web"
        for base in (self.web, self.web / "portal"):
            dist = base / "dist"
            (dist / "assets").mkdir(parents=True)
            (dist / "index.html").write_text('<script src="/assets/main.js"></script>')
            (dist / "assets/main.js").write_bytes(b"script")
        (self.web / "dist/qr-license.txt").write_bytes(b"notice")
        (self.web / "public").mkdir()
        (self.web / "public/qr-license.txt").write_bytes(b"notice")
        (self.web / "portal/public").mkdir(parents=True)
        (self.web / "portal/public/sw.js").write_bytes(
            b"self.addEventListener('push',()=>{});"
        )
        (self.web / "portal/dist/sw.js").write_bytes(
            b"self.addEventListener('push',()=>{});"
        )
        for folder in ("public", "dist"):
            (self.web / "portal" / folder / "icon-192.png").write_bytes(b"icon")
        (self.web / "package-lock.json").write_bytes(b"lock")
        tree = io.BytesIO()
        with zipfile.ZipFile(tree, "w") as source:
            source.writestr("LICENSE", b"license")
            source.writestr("commercial/web/public/qr-license.txt", b"notice")
            source.writestr(
                "commercial/web/portal/public/sw.js",
                b"self.addEventListener('push',()=>{});",
            )
            source.writestr("commercial/web/portal/public/icon-192.png", b"icon")
            source.writestr("commercial/web/package-lock.json", b"lock")
            source.writestr("commercial/api.py", b"runtime")
            source.writestr("commercial/benchmark.py", b"fixture")
            source.writestr("commercial/private.json", b"excluded")
            source.writestr("commercial/tests/test_api.py", b"fixture")
        self.enterContext(
            patch(
                "commercial.deployment.package.subprocess.check_output",
                side_effect=[b"revision", tree.getvalue()] * 10,
            )
        )

    def test_repeatable_and_exclusive(self) -> None:
        """Keep private files out and preserve a prior archive."""
        first, second = self.root / "one.zip", self.root / "two.zip"
        with patch("builtins.print"):
            package(self.root, first)
            package(self.root, second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with self.assertRaises(FileExistsError):
            package(self.root, first)
        with zipfile.ZipFile(first) as archive:
            self.assertEqual(len(archive.namelist()), 10)
            self.assertEqual(archive.read("LICENSE"), b"license")
            self.assertEqual(archive.read("commercial/api.py"), b"runtime")
            self.assertIn("commercial/web/portal/dist/sw.js", archive.namelist())

    def test_chunks_and_notices(self) -> None:
        """Reject missing lazy assets, orphaned scripts and substituted notices."""
        assets = self.web / "dist/assets"
        (assets / "main.js").write_bytes(b'import("./late-001.js")')
        with self.assertRaisesRegex(ValueError, "Missing"):
            collect(self.root)
        (assets / "late-001.js").write_bytes(b"lazy")
        (assets / "stale.js").write_bytes(b"old")
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            collect(self.root)
        (assets / "stale.js").unlink()
        (self.web / "dist/qr-license.txt").write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "notice"):
            collect(self.root)
        (self.web / "dist/qr-license.txt").write_bytes(b"notice")
        (self.web / "portal/dist/sw.js").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "Changed portal public file"):
            collect(self.root)
        (self.web / "portal/dist/sw.js").unlink()
        with self.assertRaisesRegex(ValueError, "Missing portal public file"):
            collect(self.root)
        (self.web / "portal/dist/sw.js").write_bytes(
            b"self.addEventListener('push',()=>{});"
        )
        (self.web / "dist/sw.js").write_bytes(b"staff-should-not-have-sw")
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            collect(self.root)
        (self.web / "dist/sw.js").unlink()
        # Regression: real Vite portal bundle registers root "/sw.js" inside assets/*.js.
        (self.web / "portal/dist/assets/main.js").write_bytes(
            b'navigator.serviceWorker.register("/sw.js")'
        )
        self.assertIn("commercial/web/portal/dist/sw.js", collect(self.root))
        # Staff bundle referencing "/sw.js" must still fail closed.
        (self.web / "dist/assets/main.js").write_bytes(
            b'navigator.serviceWorker.register("/sw.js")'
        )
        with self.assertRaisesRegex(ValueError, "Missing entry or lazy asset"):
            collect(self.root)
        (self.web / "dist/assets/main.js").write_bytes(b"script")

    def test_reject_incomplete_or_unexpected_files(self) -> None:
        """Fail closed on stale inputs, missing chunks and extra state."""
        extra = self.web / "dist/store.db"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            collect(self.root)
        extra.unlink()
        (self.web / "portal/dist/assets/main.js").unlink()
        with self.assertRaisesRegex(ValueError, "Missing entry"):
            collect(self.root)
        (self.web / "package-lock.json").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Build inputs"):
            collect(self.root)
