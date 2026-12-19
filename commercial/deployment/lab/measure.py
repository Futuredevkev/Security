"""Measure the disposable NVR from inside its Linux container."""

import json
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path
from urllib.request import urlopen


def sample() -> tuple[float, int]:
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
    print(
        memory,
        {
            name: [camera[key] for key in fields]
            for name, camera in stats["cameras"].items()
        },
        next(iter(stats["detectors"].values()))["inference_speed"],
        flush=True,
    )
    return time.monotonic(), int((root / "cpu.stat").read_text().split()[1])


def main() -> None:
    """Check completed recordings independently of detection throughput."""
    start, cpu = sample()
    for _ in range(6):
        time.sleep(5)
        end, used = sample()
    print("CPU cores", (used - cpu) / 1e6 / (end - start))
    with closing(sqlite3.connect("file:/config/frigate.db?mode=ro", uri=True)) as db:
        for camera in ("a", "b"):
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
                sum(abs(n - round((b - a) * 10)) for n, (a, b, _) in zip(counts, rows)),
            )


if __name__ == "__main__":
    main()
