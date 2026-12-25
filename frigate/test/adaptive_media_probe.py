"""Supplemental Linux CPU replay without a daemon, camera or production NVR."""

import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import psutil

from frigate.test.adaptive_replay import response

MODES = ("off", "security", "staff", "both", "training", "recovery")
FPS = 10
SEGMENT = 100


def _stop(process: subprocess.Popen[str]) -> None:
    if process.stdin:
        process.stdin.close()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise


def _record(root: Path, start: float, segment: int) -> float:
    """Encode two distinct streams against one wall clock with no catch-up drops."""
    late = 0.0
    with ExitStack() as stack:
        outputs = []
        for camera in range(2):
            path = root / f"{camera}-{segment:02}.mp4"
            container = stack.enter_context(av.open(str(path), "w"))
            stream = container.add_stream("libx264", rate=FPS)
            stream.width, stream.height = 640, 480
            stream.pix_fmt = "yuv420p"
            stream.thread_count = 1
            stream.options = {"preset": "ultrafast", "tune": "zerolatency"}
            outputs.append((container, stream))
        for offset in range(SEGMENT):
            number = segment * SEGMENT + offset
            deadline = start + number / FPS
            time.sleep(max(0, deadline - time.monotonic()))
            for camera, (container, stream) in enumerate(outputs):
                image = np.full((480, 640, 3), 96 + camera * 32, np.uint8)
                x = (number * (3 + camera)) % 544
                image[160:304, x : x + 96, camera] = 240
                frame = av.VideoFrame.from_ndarray(image, format="rgb24")
                frame.pts = number
                frame.time_base = Fraction(1, FPS)
                container.mux(stream.encode(frame))
            late = max(late, time.monotonic() - deadline)
        for container, stream in outputs:
            container.mux(stream.encode())
    return late


def _verify(root: Path, count: int) -> None:
    for camera in range(2):
        frames = size = 0
        maximum = 0.0
        for segment in range(count):
            path = root / f"{camera}-{segment:02}.mp4"
            size += path.stat().st_size
            with av.open(str(path)) as source:
                for frame in source.decode(video=0):
                    maximum = max(maximum, abs(frame.time - frames / FPS))
                    frames += 1
            if frames != (segment + 1) * SEGMENT or maximum > 0.001:
                raise RuntimeError(f"Discontinuity at {camera}/{segment}")
        print("camera", camera, "frames", frames, "bytes", size, "max offset", maximum)


def main() -> None:
    """Run the established ASGI workloads alongside temporary H.264 encoders."""
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        begin = time.monotonic()
        worker = stack.enter_context(
            subprocess.Popen(
                [sys.executable, "-u", "-m", "frigate.test.learning_load"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
        )
        stack.callback(_stop, worker)
        response(worker, "ready", 120)
        print("cold", time.monotonic() - begin)
        start = time.monotonic()
        worst = 0.0
        for window, mode in enumerate(MODES):
            print("window", mode, flush=True)
            secure = mode in ("security", "both", "training")
            if secure:
                assert worker.stdin
                worker.stdin.write("training\n" if mode == "training" else "security\n")
                worker.stdin.flush()
            with ExitStack() as tasks:
                staff = None
                if mode in ("staff", "both", "training"):
                    staff = tasks.enter_context(
                        subprocess.Popen(
                            [
                                sys.executable,
                                "-u",
                                "-m",
                                "commercial.tests.adaptive_load",
                            ],
                            text=True,
                        )
                    )
                    tasks.callback(_stop, staff)
                cpu = time.process_time()
                lag = max(_record(root, start, window * 5 + i) for i in range(5))
                worst = max(worst, lag)
                print(
                    "encoder CPU seconds",
                    time.process_time() - cpu,
                    "RSS",
                    psutil.Process().memory_info().rss,
                    "max lag",
                    lag,
                )
                if staff and staff.wait(timeout=5):
                    raise RuntimeError("Staff workload failed")
                if secure:
                    print(
                        response(
                            worker, "training" if mode == "training" else "security", 5
                        )
                    )
        _verify(root, 5 * len(MODES))
        if worst > 1 / FPS:
            raise RuntimeError("Encoder exceeded one frame period")


if __name__ == "__main__":
    main()
