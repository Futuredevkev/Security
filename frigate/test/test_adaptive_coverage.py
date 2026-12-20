"""Generated crops and floor plan with known excluded and redundant areas."""

from unittest import TestCase

import cv2
import numpy as np

from frigate.security_alerts.coverage import ImageCheck, View, placement


class TestCoverage(TestCase):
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

    def test_plan(self) -> None:
        """Compare two footprints with a private strip and a lost source."""

        def rect(left: int, right: int) -> np.ndarray:
            return np.array([[left, 0], [right, 0], [right, 9], [left, 9]])

        args = ((10, 10), rect(0, 9), [rect(8, 9)])
        self.assertEqual(placement(*args, [rect(0, 4)], rect(3, 9)), (80, 50, 80))
        self.assertEqual(placement(*args, [rect(0, 4)], rect(3, 9), 2), (80, 0, 20))
        self.assertEqual(placement(*args, [], rect(3, 9), 2), (80, 0, 0))
        with self.assertRaises(ValueError):
            placement(*args, [], rect(3, 10))
