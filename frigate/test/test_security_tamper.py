"""Views that change with the light, and cameras that stop seeing their scene."""

import tempfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from frigate.config import FrigateConfig
from frigate.security_alerts.config import SecurityAlertsConfig
from frigate.security_alerts.service import SecurityService
from frigate.security_alerts.tamper import Sample, compare, usable

PHOTOS = Path(__file__).parents[2] / "docker/rockchip/COCO/subset"
Change = Callable[[np.ndarray], np.ndarray]


def shown(frame: np.ndarray) -> Sample:
    """Reduce a frame after the losses of a real snapshot."""
    noise = np.random.default_rng(1).normal(0, 4, frame.shape)
    noisy = np.clip(frame + noise, 0, 255).astype(np.uint8)
    sample = Sample.read(cv2.imencode(".jpg", noisy)[1].tobytes())
    assert sample
    return sample


def gain(factor: float) -> Change:
    return lambda f: np.clip(f * factor, 0, 255)


def shadow(frame: np.ndarray) -> np.ndarray:
    mask = np.ones(frame.shape[:2], np.float32)
    cv2.fillPoly(mask, [np.array([[0, 0], [400, 0], [200, 359], [0, 359]])], (0.45,))
    return np.asarray(frame * mask[..., None])


def lamp(frame: np.ndarray) -> np.ndarray:
    y, x = np.mgrid[:360, :640]
    glow = np.exp(-((x - 450) ** 2 + (y - 120) ** 2) / (2 * 90**2))
    return np.clip(frame * 0.7 + glow[..., None] * 230, 0, 255)


def van(frame: np.ndarray) -> np.ndarray:
    result = frame.copy()
    result[100:330, 180:460] = (200, 205, 210)
    return result


def move(x: int, y: int, angle: float = 0) -> Change:
    matrix = cv2.getRotationMatrix2D((320, 180), angle, 1)
    matrix[:, 2] += x, y
    return lambda f: np.asarray(
        cv2.warpAffine(f, matrix, (640, 360), borderMode=cv2.BORDER_REFLECT)
    )


def blur(sigma: float) -> Change:
    return lambda f: np.asarray(cv2.GaussianBlur(f, (0, 0), sigma))


ORDINARY: dict[str, Change] = {
    "dim": gain(0.45),
    "bright": gain(1.6),
    "shadow": shadow,
    "lamp": lamp,
    "van": van,
    "vibration": move(6, 4),
}
PROBLEMS: dict[str, tuple[str, Change]] = {
    "tape": ("obscured", lambda f: np.full_like(f, 130)),
    "bag": ("obscured", lambda f: np.full_like(f, 8)),
    "out of focus": ("blurred", blur(6)),
    "turned": ("moved", move(190, 0)),
    "tilted": ("moved", move(0, 180)),
    "rotated": ("moved", move(0, 0, 15)),
}


def photos() -> list[np.ndarray]:
    paths = sorted(PHOTOS.glob("*.jpg"))
    images = [cv2.imread(str(path)) for path in paths]
    return [cv2.resize(image, (640, 360)) for image in images if image is not None]


class TestViews(TestCase):
    def test_light_and_visitors_do_not_look_like_sabotage(self) -> None:
        """Measured on photographs, so a new threshold has to keep both sides."""
        scenes = photos()
        self.assertGreater(len(scenes), 10)
        for scene in scenes:
            usual = shown(scene)
            self.assertTrue(usable(usual))
            for name, change in ORDINARY.items():
                with self.subTest(name):
                    self.assertEqual(
                        compare(usual.gray, shown(change(scene)).gray), "ok"
                    )
            for name, (problem, change) in PROBLEMS.items():
                with self.subTest(name):
                    self.assertEqual(
                        compare(usual.gray, shown(change(scene)).gray), problem
                    )


class TestCameraViews(TestCase):
    def setUp(self) -> None:
        self.now = 1000.0
        self.scene, self.other = photos()[:2]
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = str(Path(folder) / "alerts.db")
        self.svc = self.create()

    def create(self, **tamper: object) -> SecurityService:
        config = SecurityAlertsConfig(
            enabled=True, tamper={"cameras": ["cam"], **tamper}
        )
        cameras = {"cam": SimpleNamespace(enabled=True)}
        svc = SecurityService(
            config, {}, cameras, path=self.path, clock=lambda: self.now
        )
        self.addCleanup(svc.repo.db.close)
        return svc

    def watch(self, frame: np.ndarray, minutes: int = 4) -> None:
        for _ in range(minutes * 2):
            self.now += 30
            self.svc.judge("cam", shown(frame))

    def categories(self) -> list[str]:
        return [
            row["scope"].rpartition("/")[2]
            for row in self.svc.repo.rows("SELECT scope FROM incidents ORDER BY rowid")
        ]

    def test_one_incident_per_problem_and_the_view_returns(self) -> None:
        self.watch(self.scene)
        self.assertEqual(self.categories(), [])
        tape = np.full_like(self.scene, 130)
        # A hand in front of the lens does not last
        self.watch(tape, 1)
        self.watch(self.scene)
        self.assertEqual(self.categories(), [])
        self.watch(tape, 30)
        self.assertEqual(self.categories(), ["camera_obscured"])
        self.assertEqual(self.svc.watch.failed, {"camera_obscured/cam"})
        self.watch(self.scene)
        self.assertEqual(self.svc.watch.failed, set())
        self.assertEqual(self.categories(), ["camera_obscured"])
        self.assertTrue(
            self.svc.repo.rows("SELECT * FROM journal WHERE action='view_restored'")
        )

    def test_closing_the_incident_accepts_the_new_view(self) -> None:
        """Someone moved the camera on purpose and says so."""
        self.watch(self.scene)
        self.watch(self.other, 10)
        self.assertEqual(self.categories(), ["camera_moved"])
        (row,) = self.svc.repo.rows("SELECT id FROM incidents")
        with self.svc.repo.transaction():
            for state in ("notified", "resolved"):
                self.svc.repo.transition(row["id"], state, "admin/owner")
        self.watch(self.other, 10)
        self.assertEqual(self.categories(), ["camera_moved"])
        self.assertEqual(self.svc.watch.failed, set())
        self.watch(self.scene, 10)
        self.assertEqual(self.categories(), ["camera_moved"] * 2)

    def test_a_restart_keeps_the_usual_view_and_the_open_problem(self) -> None:
        self.watch(self.scene)
        self.watch(self.other, 10)
        self.svc.repo.db.close()
        self.svc = self.create()
        self.watch(self.other, 10)
        self.assertEqual(self.categories(), ["camera_moved"])
        self.watch(self.scene)
        self.assertEqual(self.svc.watch.failed, set())
        self.svc.repo.db.close()
        self.svc = self.create()
        self.assertTrue(self.svc.guards["cam"].references)

    def test_darkness_matters_only_with_night_vision(self) -> None:
        dark = np.full_like(self.scene, 8)
        self.watch(self.scene)
        self.watch(dark, 60)
        self.assertEqual(self.categories(), [])
        self.svc.repo.db.close()
        self.svc = self.create(night_vision=["cam"])
        self.watch(dark, 5)
        self.assertEqual(self.categories(), ["camera_obscured"])

    def test_infrared_light_has_its_own_view(self) -> None:
        """The first night only teaches, and the next ones are compared."""
        gray = cv2.cvtColor(self.scene, cv2.COLOR_BGR2GRAY)
        night = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        self.watch(self.scene)
        self.watch(night, 10)
        self.assertEqual(set(self.svc.guards["cam"].references), {"color", "mono"})
        self.watch(self.scene)
        self.assertEqual(self.categories(), [])
        self.watch(night[:, ::-1], 10)
        self.assertEqual(self.categories(), ["camera_moved"])

    def test_a_disconnected_or_disabled_camera_is_not_compared(self) -> None:
        with patch(
            "frigate.security_alerts.service.fetch_image", return_value=b""
        ) as fetch:
            self.svc.look()
            fetch.assert_not_called()
            self.svc.watch.status["camera_offline/cam"] = True
            self.svc.look()
            fetch.assert_called_once()
            self.svc.cameras["cam"].enabled = False
            self.svc.look()
            fetch.assert_called_once()

    def test_configuration_names_fixed_known_cameras(self) -> None:
        for tamper, onvif, message in (
            ({"cameras": ["other"]}, None, "Unknown camera"),
            ({"cameras": ["cam"]}, "192.0.2.1", "turn by itself"),
            ({"cameras": ["cam"], "night_vision": ["x"]}, None, "night vision"),
        ):
            config = SecurityAlertsConfig
            fake = SimpleNamespace(
                cameras={"cam": SimpleNamespace(onvif=SimpleNamespace(host=onvif))}
            )
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                FrigateConfig.check_security_alerts(fake, config(tamper=tamper))

    def test_problems_of_unwatched_cameras_are_forgotten(self) -> None:
        self.watch(self.scene)
        self.watch(self.other, 10)
        self.svc.repo.db.close()
        self.svc = self.create(cameras=["garage"])
        self.assertEqual(self.svc.watch.failed, set())
