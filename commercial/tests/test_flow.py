"""Independent, labeled synthetic sequences."""

import unittest

from commercial.insights.flow import Track


class TestDirection(unittest.TestCase):
    def test_sequences(self) -> None:
        for path, expected in [
            ("AB", [1]),
            ("BA", [-1]),
            ("AXA", []),
            ("A*B", []),
            ("ABA", [1]),
            ("ABBAAB", [1, -1, 1]),
        ]:
            with self.subTest(path=path):
                track = Track(-1)
                effects = [
                    track.advance(i, v in "A*", v in "B*", i == len(path) - 1)
                    for i, v in enumerate(path)
                ]
                self.assertEqual(
                    [e.direction for e in effects if e.direction], expected
                )
                if path == "ABBAAB":
                    self.assertEqual(effects[3].visit, 2)
                    self.assertEqual(effects[3].dwell, 1)
