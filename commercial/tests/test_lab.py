"""Check the local video benchmark with synthetic rate samples."""

import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from commercial.deployment.lab.measure import check_rates, wait_for_recordings
from commercial.deployment.lab.webcam import measure


class LabChecks(unittest.TestCase):
    def test_single_channel_is_explicit(self) -> None:
        """Keep the two-channel gate strict when only one channel is available."""
        only = {"a": [5.0, 5.0, 5.0, 0.0, 0.0]}
        self.assertEqual(check_rates([only], 5, ("a",)), [])
        with self.assertRaises(KeyError):
            check_rates([only], 5)

    def test_warmup_requires_both_cameras(self) -> None:
        """One active camera cannot satisfy the recording warmup."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "lab.db"
            for count in (5, 6):
                with sqlite3.connect(path) as db:
                    db.execute("CREATE TABLE IF NOT EXISTS recordings (camera TEXT)")
                    db.execute("DELETE FROM recordings")
                    db.executemany(
                        "INSERT INTO recordings VALUES (?)",
                        [(name,) for name in "a" * 7 + "b" * count],
                    )
                db.close()
                with patch("commercial.deployment.lab.measure.time") as clock:
                    clock.monotonic.side_effect = [0, 0, 6]
                    if count == 5:
                        with self.assertRaises(TimeoutError):
                            wait_for_recordings(5, path)
                    else:
                        wait_for_recordings(5, path)

    def test_usb_camera(self) -> None:
        """Select a video-only USB source and reject combined input names."""
        with patch("commercial.deployment.lab.webcam.subprocess.run") as run:
            with self.assertRaises(ValueError):
                measure("ffmpeg", "usb15", 30, "USB Camera:audio=Mic")
            run.assert_not_called()
            run.return_value.returncode = 0
            run.return_value.stderr = b"frame= 450"
            with patch("builtins.print"):
                measure("ffmpeg", "usb15", 30, "USB Camera")
            args = run.call_args.args[0]
            self.assertEqual(args[args.index("-i") + 1], "video=USB Camera")
            self.assertEqual(args[args.index("-framerate") + 1], "15")
            self.assertIn("-an", args)
            self.assertEqual(args[-3:], ["-f", "null", "-"])

    def test_rates_per_camera(self) -> None:
        """Reject a transient skip, a stalled channel or absent inference."""
        normal = {"a": [5.0, 5.0, 6.0, 0.0, 0.0], "b": [5.0, 4.5, 1.0, 0.0, 0.0]}
        self.assertEqual(check_rates([normal], 5), [])
        for index in range(5):
            with self.subTest(index=index):
                failed = normal["a"].copy()
                failed[index] = 0.0 if index < 3 else 0.1
                sample = {**normal, "a": failed}
                failures = check_rates([sample] if index == 2 else [normal, sample], 5)
                self.assertEqual(len(failures), 1)
                self.assertTrue(failures[0].startswith("a "))

    def test_video_only_null_sink(self) -> None:
        """Keep the physical probe bounded and independent from NVR storage."""
        with patch("commercial.deployment.lab.webcam.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stderr = b"frame= 100"
            with patch("builtins.print"):
                measure("ffmpeg", "hd10", 10)
            args = run.call_args.args[0]
            self.assertIn("-an", args)
            self.assertEqual(args[args.index("-i") + 1], "video=HD WebCam")
            self.assertEqual(args[-3:], ["-f", "null", "-"])
            self.assertGreater(run.call_args.kwargs["timeout"], 10)
            run.return_value.returncode = 1
            with self.assertRaises(RuntimeError):
                measure("ffmpeg", "hd10", 10)
