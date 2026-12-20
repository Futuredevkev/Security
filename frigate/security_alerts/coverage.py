"""Local checks on authorized samples and calibrated zone projections."""

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class View:
    """Reference identity changes with camera, position, lighting or layout."""

    camera: str
    position: str
    light: str
    revision: int


class ImageCheck:
    """Compare small grayscale samples only while the calibrated view is valid."""

    def __init__(self, view: View, reference: np.ndarray):
        self.view = view
        self.reference = self._sample(reference)
        self.frozen = False
        self.last: float | None = None

    @staticmethod
    def _sample(frame: np.ndarray) -> np.ndarray:
        if frame.dtype != np.uint8 or frame.ndim != 2 or not 0 < frame.size <= 16000000:
            raise ValueError("Expected a grayscale crop")
        return cv2.resize(frame, (128, 128), interpolation=cv2.INTER_AREA)

    def inspect(
        self,
        view: View,
        frame: np.ndarray | None,
        stamp: float,
        *,
        maintenance: bool = False,
    ) -> str:
        """Return an observation requiring verification, never a sabotage verdict."""
        if maintenance or view != self.view or not np.isfinite(stamp):
            status = "uncalibrated"
        elif frame is None:
            status = "lost"
        elif self.last is not None and stamp <= self.last:
            status = "stalled"
        else:
            self.last = stamp
            ref = self.reference
            sample = self._sample(frame)

            def contrast(image: np.ndarray) -> np.ndarray:
                return image.reshape(4, 32, 4, 32).std(axis=(1, 3))

            textured = contrast(ref) > 12
            blocked = int(np.count_nonzero((contrast(sample) < 4) & textured))
            if textured.sum() < 8:
                status = "uncalibrated"
            elif blocked == textured.sum():
                status = "obscured"
            elif blocked >= 2:
                status = "partial"
            else:
                shift, confidence = cv2.phaseCorrelate(
                    ref.astype(np.float32), sample.astype(np.float32)
                )
                if confidence > 0.4 and max(map(abs, shift)) >= 5:
                    status = "shifted"
                elif (
                    cv2.Laplacian(sample, cv2.CV_32F).var()
                    < 0.2 * cv2.Laplacian(ref, cv2.CV_32F).var()
                ):
                    status = "blurred"
                elif confidence < 0.4:
                    status = "uncalibrated"
                else:
                    status = "stable"
        self.frozen |= status != "stable"
        return status


def placement(
    shape: tuple[int, int],
    zone: np.ndarray,
    excluded: list[np.ndarray],
    existing: list[np.ndarray],
    proposal: np.ndarray,
    required: int = 1,
    allowed_mask: np.ndarray | None = None,
) -> tuple[int, int, int]:
    """Count eligible, currently covered and proposed pixels in one verified plane.

    Footprints must already reflect range, obstructions and mounting limits.
    Results are hypothetical. Never mix unregistered camera planes.
    """
    if (
        not 1 <= required <= 8
        or len(existing) > 32
        or len(excluded) > 32
        or len(shape) != 2
        or not all(1 <= n <= 2048 for n in shape)
    ):
        raise ValueError("Invalid projection limits")

    def mask(poly: np.ndarray) -> np.ndarray:
        if (
            poly.ndim != 2
            or poly.shape[1] != 2
            or not 3 <= len(poly) <= 256
            or not np.issubdtype(poly.dtype, np.integer)
            or np.any(poly < 0)
            or np.any(poly >= shape[::-1])
        ):
            raise ValueError("Invalid calibrated polygon")
        return cv2.fillPoly(np.zeros(shape, np.uint8), [poly.astype(np.int32)], 1)

    allowed = mask(zone)
    if allowed_mask is not None:
        if allowed_mask.shape != shape:
            raise ValueError("Invalid mask dimensions")
        allowed[allowed_mask == 0] = 0
    for private in excluded:
        allowed[mask(private) > 0] = 0
    if not allowed.any():
        raise ValueError("No eligible area")
    depth = np.zeros(shape, np.uint8)
    for footprint in existing:
        depth += mask(footprint)

    def count() -> int:
        return int(np.count_nonzero((depth >= required) & (allowed == 1)))

    before = count()
    depth += mask(proposal)
    return int(allowed.sum()), before, count()
