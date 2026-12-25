"""Notice when a camera stops looking at its usual scene.

The comparison only asks for a review. It cannot tell sabotage from a van that
parks in front of the lens, or from someone cleaning it.
"""

import base64
from dataclasses import dataclass
from typing import Any, Literal

import cv2
import numpy as np

Light = Literal["color", "mono"]
Problem = Literal["obscured", "blurred", "moved"]
View = Problem | Literal["ok", "dark", "learning"]

SIZE = 128
TILE = SIZE // 4
# Gray levels that separate a plain surface from a scene, per tile
FLAT = 4.0
TEXTURED = 12.0
MIN_TEXTURED = 6
DARK = 20.0
# Channel difference under which the camera is using infrared light
MONO = 6.0
# Similarity of edges, measured on photographs in test_security_tamper.py
SIMILAR = 0.25
SHIFTED = 5.0
SHIFT_CONFIDENCE = 0.12
SHARPNESS = 0.12
# A reference follows seasons and furniture, slowly
REFRESH_SECONDS = 3600


@dataclass(frozen=True)
class Sample:
    """A small gray copy of one frame and the light it was taken with."""

    gray: np.ndarray
    light: Light

    @classmethod
    def read(cls, jpeg: bytes) -> "Sample | None":
        """Decode one snapshot, or nothing when it is not an image."""
        if not jpeg:
            return None
        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        return None if frame is None else cls.of(frame)

    @classmethod
    def of(cls, frame: np.ndarray) -> "Sample":
        """Reduce a color frame to what the comparison needs."""
        small = cv2.resize(frame, (SIZE, SIZE), interpolation=cv2.INTER_AREA)
        spread = float((small.max(axis=2).astype(int) - small.min(axis=2)).mean())
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        return cls(gray, "mono" if spread < MONO else "color")


def _contrast(gray: np.ndarray) -> np.ndarray:
    return np.asarray(gray.reshape(4, TILE, 4, TILE).std(axis=(1, 3)))


def _edges(gray: np.ndarray) -> np.ndarray:
    """Keep where things are and drop how bright they are."""
    smooth = cv2.GaussianBlur(gray, (3, 3), 0).astype(np.float32)
    x, y = cv2.Sobel(smooth, cv2.CV_32F, 1, 0), cv2.Sobel(smooth, cv2.CV_32F, 0, 1)
    size = cv2.magnitude(x, y)
    # Local scale, so a shadow or a lamp does not outweigh the rest
    local = cv2.GaussianBlur(size, (0, 0), 8)
    return np.asarray(size / (local + 4.0))


def _sharpness(gray: np.ndarray) -> float:
    detail = cv2.Laplacian(gray, cv2.CV_32F).var()
    return float(detail / (gray.astype(np.float32).var() + 25.0))


def usable(sample: Sample) -> bool:
    """Tell whether a view has enough detail to be recognized later."""
    return int((_contrast(sample.gray) > TEXTURED).sum()) >= MIN_TEXTURED


def similarity(reference: np.ndarray, gray: np.ndarray) -> float:
    """Correlate edges at the same place, from about 0 to 1."""
    left, right = _edges(reference), _edges(gray)
    left, right = left - left.mean(), right - right.mean()
    scale = float(np.sqrt((left**2).sum() * (right**2).sum()))
    return float((left * right).sum()) / scale if scale else 0.0


def compare(reference: np.ndarray, gray: np.ndarray) -> Problem | Literal["ok"]:
    """Judge one view against the usual one in the same light."""
    textured = _contrast(reference) > TEXTURED
    plain = (_contrast(gray) < FLAT) & textured
    if plain.sum() >= 0.75 * textured.sum():
        return "obscured"
    # Checked first, because a blurred view also loses its edges
    if _sharpness(gray) < SHARPNESS * _sharpness(reference):
        return "blurred"
    window = cv2.createHanningWindow((SIZE, SIZE), cv2.CV_32F)
    shift, confidence = cv2.phaseCorrelate(_edges(reference), _edges(gray), window)
    if confidence > SHIFT_CONFIDENCE and max(map(abs, shift)) >= SHIFTED:
        return "moved"
    return "ok" if similarity(reference, gray) >= SIMILAR else "moved"


class ViewGuard:
    """Remember the usual view of one camera, by day and with infrared light."""

    def __init__(self, saved: dict[str, Any], confirm: float, night_vision: bool):
        self.confirm = confirm
        self.night_vision = night_vision
        self.references: dict[Light, np.ndarray] = {}
        self.refreshed: dict[Light, float] = {}
        for light in ("color", "mono"):
            if text := saved.get(light):
                data = np.frombuffer(base64.b64decode(text), np.uint8)
                image = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
                if image is not None and image.shape == (SIZE, SIZE):
                    self.references[light] = image
        self.candidate: tuple[Sample, float] | None = None

    def saved(self) -> dict[str, str]:
        """Return the references as small images for the local database."""
        return {
            light: base64.b64encode(cv2.imencode(".png", image)[1].tobytes()).decode()
            for light, image in self.references.items()
        }

    def look(self, sample: Sample, now: float) -> tuple[View, bool]:
        """Judge one sample, and tell whether the references changed."""
        known = self.references
        if known and int((_contrast(sample.gray) >= FLAT).sum()) <= 4:
            # Without light most cameras show nothing, and that is not a problem
            if sample.gray.mean() < DARK and not self.night_vision:
                return "dark", False
            return "obscured", False
        reference = known.get(sample.light)
        if reference is None:
            return self._learn(sample, now)
        self.candidate = None
        result = compare(reference, sample.gray)
        if result != "ok" and sample.gray.mean() < DARK and not self.night_vision:
            return "dark", False
        if (
            result == "ok"
            and usable(sample)
            and now - self.refreshed.get(sample.light, 0) >= REFRESH_SECONDS
        ):
            known[sample.light] = sample.gray
            self.refreshed[sample.light] = now
            return result, True
        return result, False

    def _learn(self, sample: Sample, now: float) -> tuple[View, bool]:
        """Accept a first view only after it stayed the same for a while."""
        if not usable(sample):
            self.candidate = None
            return "learning", False
        if (
            self.candidate is None
            or self.candidate[0].light != sample.light
            or compare(self.candidate[0].gray, sample.gray) != "ok"
        ):
            self.candidate = sample, now
            return "learning", False
        if now - self.candidate[1] < self.confirm:
            return "learning", False
        self.references[sample.light] = sample.gray
        self.refreshed[sample.light] = now
        self.candidate = None
        return "ok", True
