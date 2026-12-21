"""Measure the disposable NVR from inside its Linux container."""

import argparse
import json
import os
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path
from urllib.request import urlopen


def sample(
    expected: tuple[str, ...] = ("a", "b"),
) -> tuple[float, int, dict[str, list[float]]]:
    """Read elapsed time and cumulative Linux cgroup v2 CPU usage."""
    root = Path("/sys/fs/cgroup")
    memory = int((root / "memory.current").read_text())
    with urlopen("http://127.0.0.1:5000/api/stats", timeout=5) as response:
        stats = json.load(response)
    fields = (
        "camera_fps",
        "process_fps",
        "detection_fps",
        "skipped_fps",
        "dropped_fps",
    )
    cameras = {
        name: [camera[key] for key in fields]
        for name, camera in stats["cameras"].items()
    }
    if set(cameras) != set(expected):
        raise RuntimeError("Unexpected lab camera set")
    print(
        memory,
        cameras,
        next(iter(stats["detectors"].values()))["inference_speed"],
        flush=True,
    )
    usage = dict(line.split() for line in (root / "cpu.stat").read_text().splitlines())
    return time.monotonic(), int(usage["usage_usec"]), cameras


def check_rates(
    samples: list[dict[str, list[float]]],
    target: int,
    expected: tuple[str, ...] = ("a", "b"),
) -> list[str]:
    """Flag shortfalls in cached samples without treating them as frame totals."""
    failures = []
    for camera in expected:
        rows = [sample[camera] for sample in samples]
        if any(min(row[:2]) < target * 0.9 for row in rows):
            failures.append(f"{camera} below 90% of target capture or processing rate")
        if not any(row[2] > 0 for row in rows):
            failures.append(f"{camera} no inference activity")
        if any(row[3] or row[4] for row in rows):
            failures.append(f"{camera} skipped or dropped frames")
    return failures


def wait_for_recordings(
    timeout: int,
    path: Path = Path("/config/frigate.db"),
    expected: tuple[str, ...] = ("a", "b"),
) -> None:
    """Keep cold starts out of the sample window on busy Docker hosts."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recordings'"
                ).fetchone():
                    ready = db.execute(
                        "SELECT camera FROM recordings WHERE camera IN ('a','b') "
                        "GROUP BY camera HAVING COUNT(*) >= 6"
                    ).fetchall()
                    if {row[0] for row in ready} == set(expected):
                        return
        time.sleep(5)
    raise TimeoutError("Every requested camera needs six finalized segments")


def main() -> None:
    """Check completed recordings independently of detection throughput."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, choices=[30, 60, 120, 300], default=30)
    parser.add_argument("--check-fps", type=int, choices=[2, 5])
    parser.add_argument("--cameras", type=int, choices=[1, 2], default=2)
    args = parser.parse_args()
    # Keep the observer and its decoder children behind the recorder.
    if hasattr(os, "nice"):
        os.nice(10)
    expected = ("a", "b")[: args.cameras]
    wait_for_recordings(300, expected=expected)
    start, cpu, first = sample(expected)
    samples = [first]
    end, used = start, cpu
    for _ in range(args.seconds // 5):
        time.sleep(5)
        end, used, cameras = sample(expected)
        samples.append(cameras)
    print("CPU cores", (used - cpu) / 1e6 / (end - start))
    failures = check_rates(samples, args.check_fps, expected) if args.check_fps else []
    with closing(sqlite3.connect("file:/config/frigate.db?mode=ro", uri=True)) as db:
        for camera in expected:
            rows = db.execute(
                "SELECT start_time,end_time,path FROM recordings WHERE camera=? ORDER BY start_time",
                (camera,),
            ).fetchall()
            if len(rows) < 3:
                raise RuntimeError(
                    "Wait for at least three finalized segments per source"
                )
            gaps = [
                current[0] - previous[1] for previous, current in zip(rows, rows[1:])
            ]
            counts = [
                int(
                    subprocess.check_output(
                        [
                            "/usr/lib/ffmpeg/7.0/bin/ffprobe",
                            "-v",
                            "error",
                            "-select_streams",
                            "v:0",
                            "-count_frames",
                            "-threads",
                            "1",
                            "-show_entries",
                            "stream=nb_read_frames",
                            "-of",
                            "csv=p=0",
                            path,
                        ],
                        timeout=10,
                    )
                )
                for _, _, path in rows
            ]
            discrepancies = sum(
                abs(n - round((b - a) * 10)) for n, (a, b, _) in zip(counts, rows)
            )
            if discrepancies or any(abs(gap) > 0.001 for gap in gaps):
                failures.append(f"{camera} recording discontinuity")
            print(
                camera,
                len(rows),
                sum(counts),
                sum(Path(path).stat().st_size for _, _, path in rows),
                "seconds",
                sum(b - a for a, b, _ in rows),
                "gap range",
                min(gaps),
                max(gaps),
                "frame discrepancies",
                discrepancies,
            )
    if failures:
        raise SystemExit(", ".join(failures))


if __name__ == "__main__":
    main()
