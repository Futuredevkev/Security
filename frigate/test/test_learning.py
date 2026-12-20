"""Synthetic-only temporal evaluation of local state candidates."""

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from frigate.security_alerts.config import SecurityAlertsConfig
from frigate.security_alerts.habits import WeeklyReference
from frigate.security_alerts.learning import StateLab, features
from frigate.security_alerts.store import IncidentRepository
from frigate.util.classification_input import resize_classification_image
from local_ai import Health


def crop(value: int) -> np.ndarray:
    """Build a deterministic three-channel gate crop."""
    return np.full((48, 48, 3), value, dtype=np.uint8)


class TestClassificationInput(TestCase):
    def test_review_pixels(self) -> None:
        """Preserve the original training pixels for nonuniform review crops."""
        rng = np.random.default_rng(7)
        for shape in ((29, 51, 3), (317, 251, 3), (224, 224, 3)):
            with self.subTest(shape=shape):
                image = rng.integers(0, 256, shape, dtype=np.uint8)
                expected = cv2.resize(image, (224, 224))
                np.testing.assert_array_equal(
                    resize_classification_image(image), expected
                )
                gray = cv2.cvtColor(expected, cv2.COLOR_BGR2GRAY)
                sample = cv2.resize(gray, (8, 8), interpolation=cv2.INTER_AREA)
                self.assertEqual(features(image), sample.flatten().tolist())


class TestStateLab(TestCase):
    def setUp(self) -> None:
        """Create a disposable installation with no active dispatch."""
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "lab.db"
        self.healthy = True
        self.restart()

    def restart(self) -> None:
        """Reopen only the local incident store."""
        repo = IncidentRepository(str(self.path), SecurityAlertsConfig())
        self.addCleanup(repo.db.close)
        self.lab = StateLab(
            repo,
            "gate",
            "day",
            "admin/reviewer",
            lambda: Health(True, True, self.healthy, True, True),
        )

    def batch(self, base: int, shift: int = 0) -> None:
        """Add two independent examples of each state with an omission."""
        for i, (value, label) in enumerate(
            ((30, "closed"), (190, "open"), (120, "unknown"))
        ):
            for j in range(2):
                stamp = base + i * 10 + j
                self.lab.review(
                    str(stamp),
                    stamp,
                    "omission" if i == 1 else "correct",
                    label,
                    "synthetic",
                    crop(value + shift + j),
                )

    def test_cycle(self) -> None:
        """Reject ties, restore after interrupted activation, invalidate revoked examples."""
        for base in (1000, 2000, 3000):
            self.batch(base)
        self.lab.review("doubt", 3050, "uncertain", "open", "occluded", crop(0))
        self.healthy = False
        with self.assertRaises(InterruptedError):
            self.lab.train(1500, 2500)
        self.healthy = True
        first = self.lab.train(1500, 2500)
        item = self.lab.snapshot()["models"][first]
        self.assertNotIn("doubt", item["manifest"])
        self.assertEqual(item["score"]["correct"], 6)
        self.assertEqual(item["reference"]["correct"], 2)
        with self.assertRaises(ValueError):
            self.lab.change(first, "activate")
        self.lab.change(first, "approve")
        self.lab.change(first, "activate")
        self.batch(4000)
        loser = self.lab.train(2500, 3500)
        with self.assertRaises(ValueError):
            self.lab.change(loser, "approve")
        self.assertEqual(self.lab.snapshot()["active"], first)
        with self.assertRaisesRegex(ValueError, "Fresh holdout"):
            self.lab.train(2600, 3600)
        for base in (5000, 6000, 7000, 8000, 9000, 10000, 11000):
            self.batch(base, 20)
        second = self.lab.train(9500, 10500)
        self.lab.change(second, "approve")
        with (
            patch.object(self.lab.repo, "audit", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self.lab.change(second, "activate")
        self.lab.repo.db.close()
        self.restart()
        self.assertEqual(self.lab.snapshot()["active"], first)
        self.lab.change(second, "activate")
        self.assertEqual(self.lab.predict(crop(210)), "open")
        with self.lab.repo.transaction():
            data = self.lab.snapshot()
            data["models"][second]["artifact"]["format"] = 7
            self.lab.repo.save(self.lab.key, data)
        self.restart()
        self.assertEqual(self.lab.predict(crop(210)), "unknown")
        self.assertEqual(self.lab.predict(crop(190)), "open")
        self.lab.change(first, "rollback")
        self.lab.review("1000", 1000, "revoked", "unknown", "withdrawn")
        self.assertEqual(self.lab.predict(crop(190)), "unknown")
        self.assertFalse(self.lab.repo.rows("SELECT * FROM jobs"))

    def test_quota_reduction(self) -> None:
        """Pause an oversized restored view until authorized purge or expiration."""
        from frigate.security_alerts.review_policy import ReviewPolicy, maintain

        repo = self.lab.repo
        repo.clock = lambda: 4000
        policy = ReviewPolicy(
            generation="lab", views={"gate": "day"}, synthetic=True, days=1
        )
        maintain(repo, policy)
        for base in (1000, 2000, 3000):
            self.batch(base)
        version = self.lab.train(1500, 2500)
        self.lab.change(version, "approve")
        self.lab.change(version, "activate")
        state = self.lab.snapshot()
        for index in range(230):
            state["reviews"][f"fixture_{index}"] = dict(
                state["reviews"]["1000"], model="m" * 64, rule="r" * 64
            )
        repo.save(self.lab.key, state)
        reduced = policy.model_copy(update={"kib": 64})
        self.lab.quota = 64 * 1024
        maintain(repo, reduced)
        paused = self.lab.snapshot()
        self.assertTrue(paused["paused"])
        self.assertIsNone(paused["active"])
        self.assertEqual(paused["models"][version]["status"], "shadow")
        self.assertEqual(len(paused["reviews"]), 248)
        maintain(repo, reduced)
        self.assertEqual(paused, self.lab.snapshot())
        with self.assertRaises(OverflowError):
            self.lab.control("resume")
        repo.clock = lambda: 1000 + 86400
        maintain(repo, reduced)
        self.assertEqual(len(self.lab.snapshot()["reviews"]), 17)
        self.assertFalse(self.lab.snapshot()["models"])
        self.lab.control("purge")
        self.assertFalse(self.lab.snapshot()["reviews"])

    def test_dataset_binding(self) -> None:
        """A changed example cannot silently validate an old approval."""
        for base in (1000, 2000, 3000):
            self.batch(base)
        version = self.lab.train(1500, 2500)
        self.lab.change(version, "approve")
        with self.lab.repo.transaction():
            state = self.lab.snapshot()
            state["reviews"]["1000"]["label"] = "unknown"
            self.lab.repo.save(self.lab.key, state)
        with self.assertRaisesRegex(ValueError, "Incompatible"):
            self.lab.change(version, "activate")
        self.assertIsNone(self.lab.snapshot()["active"])

    def test_monitor_withdrawal(self) -> None:
        """An excluded post-activation review must invalidate its derived score."""
        for base in (1000, 2000, 3000):
            self.batch(base)
        version = self.lab.train(1500, 2500)
        self.lab.change(version, "approve")
        self.lab.change(version, "activate")
        self.batch(4000)
        self.assertEqual(self.lab.monitor()["status"], "stable")
        self.lab.review("4000", 4000, "revoked", "unknown", "withdrawn")
        self.assertNotIn("monitor", self.lab.snapshot()["models"][version])
        self.assertEqual(self.lab.monitor()["status"], "learning")
        self.assertEqual(self.lab.snapshot()["active"], version)

    def test_backup_quarantine(self) -> None:
        """Detect a restored file even if the operator reused the generation."""
        import sqlite3
        from contextlib import closing

        from frigate.security_alerts.review_policy import ReviewPolicy, maintain

        policy = ReviewPolicy(
            generation="original", views={"gate": "day"}, synthetic=True
        )
        repo = self.lab.repo
        repo.clock = lambda: 4000
        maintain(repo, policy)
        for base in (1000, 2000, 3000):
            self.batch(base)
        version = self.lab.train(1500, 2500)
        self.lab.change(version, "approve")
        self.lab.change(version, "activate")
        self.restart()
        self.lab.repo.clock = lambda: 4000
        maintain(self.lab.repo, policy)
        self.assertEqual(self.lab.snapshot()["active"], version)
        self.path = self.path.with_name("restore.db")
        with repo.lock, closing(sqlite3.connect(self.path)) as destination:
            repo.db.backup(destination)
        self.restart()
        self.lab.repo.clock = lambda: 4000
        restored = policy
        maintain(self.lab.repo, restored)
        snapshot = self.lab.snapshot()
        self.assertTrue(snapshot["paused"])
        self.assertIsNone(snapshot["active"])
        self.assertEqual(snapshot["models"][version]["status"], "shadow")
        self.assertEqual(self.lab.predict(crop(190)), "unknown")
        maintain(self.lab.repo, restored)
        self.assertEqual(snapshot, self.lab.snapshot())
        self.assertFalse(self.lab.repo.rows("SELECT * FROM jobs"))
        self.assertEqual(repo.load(self.lab.key)["active"], version)
        self.lab.control("resume")
        restored = policy.model_copy(update={"generation": "restored"})
        maintain(self.lab.repo, restored)
        self.assertTrue(self.lab.snapshot()["paused"])
        self.lab.control("resume")
        self.lab.quota = 10
        with self.assertRaises(OverflowError):
            self.lab.change(version, "approve")
        self.assertEqual(self.lab.snapshot()["models"][version]["status"], "shadow")
        maintain(self.lab.repo, restored.model_copy(update={"synthetic": False}))
        self.assertFalse(self.lab.snapshot()["models"])
        self.assertFalse(self.lab.snapshot()["reviews"])

    def test_weekly(self) -> None:
        """Compare reverse-order incremental corrections with a complete replay."""
        repo = self.lab.repo
        now = 1800000000
        repo.clock = lambda: now
        current = WeeklyReference(repo, "gate", "door", "opening", 1)
        replay = WeeklyReference(repo, "gate", "door", "opening", 2)
        self.assertEqual(current.compare(now, 10)["status"], "learning")
        for week in range(1, 12):
            stamp = now - week * 604800
            current.update(stamp, 1, 500, reviewed=True, covered=3600)
            current.update(
                stamp, 2, 10, reviewed=week != 2, covered=0 if week == 3 else 3600
            )
            current.update(stamp, 1, 500, reviewed=True, covered=3600)
        for week in reversed(range(1, 12)):
            replay.update(
                now - week * 604800,
                2,
                10,
                reviewed=week != 2,
                covered=0 if week == 3 else 3600,
            )
        for value, status in ((10, "usual"), (50, "anomaly"), (None, "unknown")):
            result = current.compare(now, value)
            self.assertEqual((result["samples"], result["status"]), (9, status))
            self.assertEqual(
                result | {"source": ""}, replay.compare(now, value) | {"source": ""}
            )
        current.exception(now, now + 60, "maintenance", "admin/reviewer")
        self.assertEqual(current.compare(now, 50)["status"], "exception")
        now += 3600
        self.assertEqual(current.compare(now - 3600, 50)["status"], "anomaly")
        self.assertFalse(repo.rows("SELECT * FROM jobs"))

    def test_temporal_spikes(self) -> None:
        """Replay changing levels, gaps and excluded spikes over 52 weeks."""
        repo = self.lab.repo
        reference = WeeklyReference(repo, "gate", "door", "activity", 1)
        clock = 1800000000
        repo.clock = lambda: clock
        detected = false = static_false = covered = spikes = 0
        for week in range(52):
            clock += 604800
            value = 10 + week // 8
            spike = week in (16, 26, 36, 46)
            missing = week % 13 == 4
            actual = value + 30 * int(spike)
            result = reference.compare(clock, None if missing else actual)
            if week >= 12 and not missing:
                covered += 1
                spikes += int(spike)
                flagged = result["status"] == "anomaly"
                detected += int(spike and flagged)
                false += int(not spike and flagged)
                static_false += int(not spike and actual > 12)
            clock += 3600
            reference.update(
                clock - 3600,
                1,
                actual,
                reviewed=not spike,
                covered=0 if missing else 3600,
            )
            clock -= 3600
        print(
            "Weekly spikes",
            detected,
            spikes,
            "false",
            false,
            static_false,
            "covered",
            covered,
        )
        self.assertEqual(detected, spikes)
        self.assertLess(false, static_false)

    def test_drift(self) -> None:
        """Use fresh adjudications to withdraw a model that loses coverage."""
        for base in (1000, 2000, 3000):
            self.batch(base)
        version = self.lab.train(1500, 2500)
        self.lab.change(version, "approve")
        self.lab.change(version, "activate")
        self.assertEqual(self.lab.monitor()["status"], "learning")
        self.batch(4000)
        self.assertEqual(self.lab.monitor()["status"], "stable")
        self.batch(5000, 30)
        report = self.lab.monitor()
        self.assertEqual(report["status"], "regressed")
        self.assertAlmostEqual(report["coverage_drop"], 1 / 3)
        self.restart()
        self.assertIsNone(self.lab.snapshot()["active"])
        self.assertEqual(
            self.lab.snapshot()["models"][version]["status"], "quarantined"
        )
        self.assertEqual(self.lab.predict(crop(190)), "unknown")

    def test_boundaries(self) -> None:
        """Prevent cross-view reads and training without evidence."""
        with self.assertRaises(PermissionError):
            StateLab(self.lab.repo, "gate", "day", "viewer", self.lab.health)
        self.batch(1000)
        other = StateLab(
            self.lab.repo, "gate", "night", "admin/reviewer", self.lab.health
        )
        self.assertFalse(other.snapshot()["reviews"])
        with self.assertRaises(ValueError):
            self.lab.train(1500, 2500)
