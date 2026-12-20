"""Run the six synthetic workloads from the repository root with cached images."""

import os
import pathlib
import subprocess as sp
import sys
import time
import uuid
from typing import Any


def main() -> None:
    """Isolate the temporary project and remove it after the probes."""
    root = pathlib.Path.cwd()
    lab = root / "commercial/deployment/lab"
    project = "adaptive07" + uuid.uuid4().hex[:7]
    opts = [
        "docker",
        "compose",
        "-p",
        project,
        "-f",
        str(lab / "compose.yaml"),
        "-f",
        str(root / "frigate/test/adaptive_isolation.yaml"),
    ]
    if not (lab / "measure.py").is_file():
        raise ValueError("Run from the repository root")
    os.environ["LAB_PROFILE"] = "openvino"

    def compose(args: list[str], **kwargs: Any) -> sp.CompletedProcess[bytes]:
        """Run the existing lab without exposing the broker."""
        return sp.run(opts + args, **kwargs)

    worker: sp.Popen[str] | None = None
    now = time.monotonic()
    try:
        print(project, flush=True)
        compose(
            [
                "up",
                "-d",
                "--no-build",
                "--pull",
                "never",
                "--wait",
                "--wait-timeout",
                "240",
            ],
            check=True,
        )
        print("healthy", time.monotonic() - now, flush=True)
        worker = sp.Popen(
            [
                "docker",
                "run",
                "--rm",
                "--name",
                project + "-worker",
                "--pull=never",
                "--no-healthcheck",
                "-i",
                "--network",
                "none",
                "--cpus",
                "1",
                "--memory",
                "1g",
                "-v",
                str(root) + ":/src:ro",
                "-w",
                "/tmp",
                "-e",
                "PYTHONPATH=/tmp:/src",
                "-e",
                "PYTHONDONTWRITEBYTECODE=1",
                "--entrypoint",
                "sh",
                "security-local-frigate:latest",
                "-c",
                "mkdir frigate && cp /src/frigate/*.py frigate/ && for x in /src/frigate/*/; do ln -s $x frigate/; done && ln -s /src/sensors . && cp /opt/frigate/frigate/version.py frigate/ && python3 -u -m frigate.test.learning_load",
            ],
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            text=True,
        )
        assert worker.stdout and worker.stdin
        assert worker.stdout.readline().strip() == "ready"
        time.sleep(55)
        failed = False
        for mode in ["off", "security", "staff", "both", "training", "recovery"]:
            print("WINDOW", mode, flush=True)
            sp.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv"])
            security = mode in ("security", "both", "training")
            if security:
                worker.stdin.write(
                    ("training" if mode == "training" else "security") + "\n"
                )
                worker.stdin.flush()
            staff = (
                sp.Popen([sys.executable, "-m", "commercial.tests.adaptive_load"])
                if mode in ("staff", "both", "training")
                else None
            )
            time.sleep(2)
            r = compose(
                [
                    "exec",
                    "-T",
                    "nvr",
                    "python3",
                    "-",
                    "--seconds",
                    "30",
                    "--check-fps",
                    "5",
                ],
                input=(lab / "measure.py").read_bytes(),
                timeout=360,
            )
            print("probe", r.returncode, flush=True)
            failed |= r.returncode != 0
            if staff:
                failed |= staff.wait(timeout=60) != 0
            if security:
                line = worker.stdout.readline()
                print(line, flush=True)
                assert line
        if failed:
            raise SystemExit("At least one workload or probe failed")
    finally:
        try:
            if worker and worker.stdin:
                worker.stdin.close()
                try:
                    worker.wait(timeout=70)
                except sp.TimeoutExpired:
                    sp.run(
                        ["docker", "stop", "--time", "5", project + "-worker"],
                        check=True,
                        timeout=60,
                    )
                    worker.wait(timeout=20)
                    raise
        finally:
            compose(["down", "-v"], check=True)


if __name__ == "__main__":
    main()
