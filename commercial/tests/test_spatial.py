"""Synthetic hourly evidence with a trusted plan mask."""

from unittest import TestCase

from pydantic import ValidationError

from commercial.insights.spatial import Counter, Frame, Scope, project, project_zones


class SpatialTest(TestCase):
    def setUp(self) -> None:
        self.scope = Scope(
            organization="a" * 32,
            installation="b" * 32,
            source="c" * 32,
            plan="d" * 32,
            hour=3600,
        )
        self.frame = Frame(
            scope=self.scope,
            counters={
                1: Counter(minutes=30, crossings=0),
                2: Counter(minutes=29, crossings=10),
                3: Counter(minutes=60, crossings=4),
                4: Counter(minutes=30, crossings=5),
                5: Counter(minutes=60, crossings=10),
                6: Counter(minutes=60, crossings=500),
            },
        )

    def test_mask_and_denominator(self) -> None:
        rows = project(self.frame, self.scope, frozenset(range(6)))
        self.assertEqual([r.cell for r in rows], list(range(6)))
        self.assertEqual(
            [r.state for r in rows],
            [
                "uncovered",
                "measured",
                "insufficient",
                "insufficient",
                "measured",
                "measured",
            ],
        )
        self.assertEqual([r.hourly_rate for r in rows], [None, 0, None, None, 10, 10])

    def test_no_cross_plan_or_source_merge(self) -> None:
        for key in ("organization", "installation", "source", "plan", "hour"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                project(
                    self.frame,
                    self.scope.model_copy(
                        update={key: 7200 if key == "hour" else "e" * 32}
                    ),
                    frozenset({1}),
                )
        with self.assertRaises(ValueError):
            project(self.frame, self.scope, frozenset())
        with self.assertRaises(ValidationError):
            Counter.model_validate({"samples": 10, "crossings": 0})

    def test_calibrated_zones_and_exclusions(self) -> None:
        """Apply exclusions before returning any cell, including uncovered cells."""
        zones = (frozenset({0, 1, 2}), frozenset({4, 5, 6}))
        rows = project_zones(self.frame, self.scope, zones, frozenset({0, 6}))
        self.assertEqual([row.cell for row in rows], [1, 2, 4, 5])
        self.assertEqual([row.hourly_rate for row in rows], [0, None, 10, 10])
        with self.assertRaises(ValueError):
            project_zones(self.frame, self.scope, zones, frozenset(range(256)))
        with self.assertRaises(ValueError):
            project_zones(
                self.frame,
                self.scope.model_copy(update={"plan": "f" * 32}),
                zones,
                frozenset(),
            )

    def test_reject_ambiguous_geometry(self) -> None:
        """Reject overlapping zones, invalid masks and ambiguous cell indices."""
        for zones in [
            (frozenset({1, 2}), frozenset({2, 3})),
            (frozenset(), frozenset({2})),
            (frozenset({256}),),
            (frozenset({True}),),
        ]:
            with self.subTest(zones=zones), self.assertRaises(ValueError):
                project_zones(self.frame, self.scope, zones, frozenset())
        with self.assertRaises(ValueError):
            project_zones(self.frame, self.scope, (frozenset({1}),), frozenset({-1}))
        with self.assertRaises(ValueError):
            project(self.frame, self.scope, frozenset({True}))

    def test_reject_unsupported_counter_and_personal_fields(self) -> None:
        """No crossings without verified time or individual movement data."""
        with self.assertRaises(ValidationError):
            Counter(minutes=0, crossings=1)
        with self.assertRaises(ValidationError):
            Frame.model_validate(
                {"scope": self.scope, "counters": {}, "trajectory": [1, 2]}
            )
        empty = Frame(scope=self.scope, counters={1: Counter(minutes=0, crossings=0)})
        self.assertEqual(
            project(empty, self.scope, frozenset({1}))[0].state, "uncovered"
        )
