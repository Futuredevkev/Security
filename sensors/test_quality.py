"""Compare independent synthetic routing modes on the same observation windows."""

from unittest import TestCase

from .quality import score


class TestQuality(TestCase):
    def test_order(self) -> None:
        """Reversing paired arrivals must not duplicate or hide an incident."""
        for mode in ("video", "sensor", "fusion"):
            result = score(mode)
            self.assertEqual(result, score(mode, video_first=True))
            self.assertAlmostEqual(result["coverage"], 11 / 12)
            self.assertAlmostEqual(
                result["false_per_covered_hour"], result["false_per_hour"] * 12 / 11
            )
