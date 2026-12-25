"""Generated crops and floor plan with known excluded and redundant areas."""

from unittest import TestCase

import cv2
import numpy as np

from frigate.security_alerts.coverage import ImageCheck, Placement, View, placement


class TestCoverage(TestCase):
    def test_release_view(self) -> None:
        """Reserve a new texture and compare a vertically split plane by hand."""
        image = np.random.default_rng(9137).integers(0, 256, (128, 128), dtype=np.uint8)
        view = View("rear", "right", "dusk", 7)
        check = ImageCheck(view, image)
        self.assertEqual(check.inspect(view, image, 1), "stable")
        cropped = image.copy()
        cropped[:, 64:] = 0
        self.assertEqual(check.inspect(view, cropped, 2), "partial")
        self.assertEqual(check.inspect(view, None, 3), "lost")
        self.assertTrue(check.frozen)

        def strip(top: int, bottom: int) -> np.ndarray:
            return np.array([[0, top], [11, top], [11, bottom], [0, bottom]])

        plan = placement(
            (12, 12), strip(0, 11), [strip(0, 1)], [strip(0, 6)], strip(5, 11)
        )
        self.assertEqual(
            (plan.eligible, plan.before, plan.after, plan.single_loss),
            (120, 60, 120, 60),
        )

    def test_calibrated_samples(self) -> None:
        """Distinguish timestamps, signal loss and known image perturbations."""
        image = np.random.default_rng(7).integers(0, 256, (128, 128), dtype=np.uint8)
        view = View("gate", "home", "day", 1)
        guard = ImageCheck(view, image)
        self.assertEqual(guard.inspect(view, image, 1), "stable")
        self.assertEqual(guard.inspect(view, image, 2), "stable")
        self.assertFalse(guard.frozen)
        self.assertEqual(guard.inspect(view, image, 2), "stalled")
        self.assertEqual(guard.inspect(view, None, 3), "lost")
        self.assertEqual(guard.inspect(view, np.roll(image, 10, axis=1), 4), "shifted")
        self.assertEqual(
            guard.inspect(view, cv2.GaussianBlur(image, (5, 5), 1), 5), "blurred"
        )
        partial = image.copy()
        partial[:64] = 0
        self.assertEqual(guard.inspect(view, partial, 6), "partial")
        self.assertEqual(guard.inspect(view, image * 0, 7), "obscured")
        self.assertEqual(
            guard.inspect(View("gate", "home", "night", 1), image, 8), "uncalibrated"
        )
        self.assertEqual(guard.inspect(view, image, 9), "stable")
        self.assertTrue(guard.frozen)

    def test_weather_and_maintenance(self) -> None:
        """Keep light rain distinct from a changed position or an IR transition."""
        rng = np.random.default_rng(151)
        image = rng.integers(30, 210, (128, 128), dtype=np.uint8)
        view = View("gate", "fixed", "day", 1)
        guard = ImageCheck(view, image)
        for stamp in range(1, 21):
            wet = image.copy()
            for x, y in rng.integers(0, 120, (30, 2)):
                cv2.line(wet, (int(x), int(y)), (int(x) + 2, int(y) + 7), 215)
            self.assertEqual(guard.inspect(view, wet, stamp), "stable")
        self.assertFalse(guard.frozen)
        for changed in (
            View("gate", "fixed", "infrared", 1),
            View("gate", "pan", "day", 1),
        ):
            self.assertEqual(guard.inspect(changed, image, 21), "uncalibrated")
        self.assertEqual(
            guard.inspect(view, image, 22, maintenance=True), "uncalibrated"
        )
        self.assertTrue(guard.frozen)

    def test_frame_budget(self) -> None:
        """Replay stationary texture, highlights and simulated partial obstruction."""
        from time import perf_counter

        rng = np.random.default_rng(13)
        image = rng.integers(30, 210, (128, 128), dtype=np.uint8)
        view = View("gate", "fixed", "day", 2)
        guard = ImageCheck(view, image)
        false = missed = 0
        start = perf_counter()
        for tick in range(120):
            sample = image.copy()
            if tick % 3 == 0:
                sample[:12, :12] = 250
            elif tick % 3 == 1:
                sample += 15
            if tick >= 100:
                sample[:64] = 0
            status = guard.inspect(view, sample, tick * 5)
            false += int(tick < 100 and status != "stable")
            missed += int(tick >= 100 and status != "partial")
        print(
            "Image ms/sample",
            round(1000 * (perf_counter() - start) / 120, 3),
            "false",
            false,
            "missed",
            missed,
        )
        self.assertEqual((false, missed), (0, 0))
        self.assertTrue(guard.frozen)
        self.assertEqual(ImageCheck(view, image).inspect(view, image, 605), "stable")

    def test_plan(self) -> None:
        """Compare two footprints with a private strip and a lost source."""

        def rect(left: int, right: int) -> np.ndarray:
            return np.array([[left, 0], [right, 0], [right, 9], [left, 9]])

        args = ((10, 10), rect(0, 9), [rect(8, 9)])
        self.assertEqual(
            placement(*args, [rect(0, 4)], rect(3, 9)), Placement(80, 50, 80, 50, 56)
        )
        self.assertEqual(
            placement(*args, [rect(0, 4)], rect(3, 9), 2), Placement(80, 0, 20, 0, 0)
        )
        self.assertEqual(placement(*args, [], rect(3, 9), 2), Placement(80, 0, 0, 0, 0))
        with self.assertRaises(ValueError):
            placement(*args, [], rect(3, 10))
        with self.assertRaises(ValueError):
            placement(*args, [], rect(4, 4))
