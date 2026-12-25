"""Paired synthetic video continuity and sensor cost probe for Windows."""

import json
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import psutil

from .simulator import Fixture


def probe(enabled: bool) -> dict[str, Any]:
    """Measure 30 seconds at 10 Hz, including durable commit latency."""
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        process = psutil.Process()
        before = process.io_counters().write_bytes
        f = Fixture(root / "lab") if enabled else None
        delay = []
        rss = []
        lag = []
        cpu = process.cpu_times()
        with subprocess.Popen(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-re",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=640x360:r=10",
                "-frames:v",
                "300",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-preset",
                "ultrafast",
                "-g",
                "50",
                "-bf",
                "0",
                "-f",
                "segment",
                "-segment_time",
                "5",
                str(root / "%03d.mkv"),
            ]
        ) as video:
            start = time.perf_counter()
            try:
                for n in range(300):
                    time.sleep(max(0, start + n / 10 - time.perf_counter()))
                    t = time.perf_counter()
                    if f:
                        f.now += 0.1
                        f.send(state="open" if n % 30 == 0 else "closed")
                        f.lab.tick(available=True)
                    delay.append((time.perf_counter() - t) * 1000)
                    if n % 10 == 0:
                        rss.append(process.memory_info().rss)
                        if f:
                            lag.append(f.lab.status(f.op)["lag"])
                if video.wait(timeout=20):
                    raise RuntimeError("Encoding failed")
            finally:
                if f:
                    f.lab.close()
                if video.poll() is None:
                    video.terminate()
        duration = time.perf_counter() - start
        after = process.cpu_times()
        written = process.io_counters().write_bytes - before
        pts: list[float] = []
        counts = []
        for path in sorted(root.glob("*.mkv")):
            frames = json.loads(
                subprocess.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_frames",
                        "-show_entries",
                        "frame=best_effort_timestamp_time",
                        "-of",
                        "json",
                        str(path),
                    ]
                )
            )["frames"]
            counts.append(len(frames))
            pts.extend(float(x["best_effort_timestamp_time"]) for x in frames)
        delay.sort()
        return dict(
            enabled=enabled,
            seconds=duration,
            cores=(after.user + after.system - cpu.user - cpu.system) / duration,
            rss_mib=[round(x / 1048576, 2) for x in (rss[0], max(rss), rss[-1])],
            write_bytes=written,
            ms=[delay[i] for i in (149, 284, 296)],
            queue_lag=max(lag, default=0),
            counts=counts,
            pts_errors=sum(abs(b - a - 0.1) > 0.001 for a, b in zip(pts, pts[1:])),
            fps=len(pts) / duration,
        )


if __name__ == "__main__":
    if len(sys.argv) == 1:
        for mode in ("off", "on"):
            subprocess.run(
                [sys.executable, "-m", "sensors.benchmark", mode], check=True
            )
    else:
        print(json.dumps(probe(sys.argv[1] == "on")), flush=True)
