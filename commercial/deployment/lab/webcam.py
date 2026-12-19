"""Measure DirectShow video throughput without retaining or displaying frames."""

import argparse
import re
import subprocess
import time


def measure(ffmpeg: str, mode: str, seconds: int) -> None:
    """Decode a fixed video-only source to a null sink with a wall time limit."""
    formats = {
        "hd": ["-vcodec", "mjpeg", "-video_size", "1280x720", "-framerate", "30"],
        "sd": ["-vcodec", "mjpeg", "-video_size", "640x360", "-framerate", "30"],
        "raw": [
            "-pixel_format",
            "yuyv422",
            "-video_size",
            "640x360",
            "-framerate",
            "30",
        ],
        "hd10": [
            "-pixel_format",
            "yuyv422",
            "-video_size",
            "1280x720",
            "-framerate",
            "10",
        ],
    }
    start = time.monotonic()
    result = subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-rtbufsize",
            "64M",
            "-f",
            "dshow",
            *formats[mode],
            "-i",
            "video=HD WebCam",
            "-an",
            "-t",
            str(seconds),
            "-fps_mode",
            "passthrough",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        timeout=seconds * 2 + 15,
    )
    elapsed = time.monotonic() - start
    log = result.stderr.decode(errors="replace")
    frames = re.search(r"frame=\s*(\d+)", log)
    if result.returncode or not frames:
        raise RuntimeError("DirectShow capture failed or no frame count was reported")
    print(
        mode,
        "frames",
        frames[1],
        "elapsed",
        round(elapsed, 2),
        "drop warnings",
        log.count("frame dropped"),
        flush=True,
    )
    for line in log.splitlines():
        if "frame=" in line or "Stream #0:0: Video:" in line:
            print(line.strip(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ffmpeg")
    parser.add_argument("mode", choices=["hd", "sd", "raw", "hd10"])
    parser.add_argument("--seconds", type=int, choices=[10, 30], default=10)
    args = parser.parse_args()
    measure(args.ffmpeg, args.mode, args.seconds)
