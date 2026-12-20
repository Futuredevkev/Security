"""Score synthetic signal routing against a separate scripted reference."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .simulator import Fixture

# Twelve five-minute slots. Deliberately include misses and nuisance reports.
REFERENCE = {0, 2, 4, 6, 8, 10}
CONTACT = {0, 2, 3, 6, 8}
VIDEO = {0, 1, 2, 4, 8}
OUTAGE = {10}


def score(mode: str, *, video_first: bool = False) -> dict[str, float]:
    """Measure incident creation on fixed fixtures, without running inference."""
    if mode not in ("sensor", "video", "fusion"):
        raise ValueError
    observed = set()
    with TemporaryDirectory() as tmp:
        f = Fixture(Path(tmp) / mode)
        try:
            for slot in range(12):
                instant = f.now
                if slot in OUTAGE:
                    f.broker.connected = False
                else:
                    f.broker.connected = True
                    video = mode != "sensor" and slot in VIDEO
                    if video and video_first:
                        f.send("camera", "video", "active")
                    if mode != "video" and slot in CONTACT:
                        f.send()
                    if video and not video_first:
                        f.send("camera", "video", "active")
                cases = {
                    row["incident"]
                    for row in f.lab.timeline(f.op)
                    if row["received"] == instant and row["incident"]
                }
                if len(cases) > 1:
                    raise AssertionError("Repeated incident")
                if cases:
                    observed.add(slot)
                f.now += 300
        finally:
            f.lab.close()
    hits = len(observed & REFERENCE)
    return dict(
        precision=hits / len(observed),
        sensitivity=hits / len(REFERENCE),
        false_per_hour=len(observed - REFERENCE),
        false_per_covered_hour=len(observed - REFERENCE) * 12 / (12 - len(OUTAGE)),
        coverage=(12 - len(OUTAGE)) / 12,
        misses=len(REFERENCE - observed),
        missing_seconds=300 * len(OUTAGE),
    )


if __name__ == "__main__":
    for name in ("video", "sensor", "fusion"):
        print(name, score(name))
