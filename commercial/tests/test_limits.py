"""Verify opt-in and hard ceilings."""

import unittest

from commercial.insights.limits import Limits
from commercial.models import Settings


class TestLimits(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertIsNone(Settings.model_fields["insights"].default)
        limits = Limits()
        self.assertFalse(limits.allow_export)
        self.assertEqual((limits.queue, limits.tracks), (1024, 2048))
        with self.assertRaises(ValueError):
            Limits(queue=1025)
