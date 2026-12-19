"""Check the local video benchmark with synthetic rate samples."""

import unittest
from unittest.mock import patch

from commercial.deployment.lab.measure import check_rates
from commercial.deployment.lab.webcam import measure


class LabChecks(unittest.TestCase):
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
