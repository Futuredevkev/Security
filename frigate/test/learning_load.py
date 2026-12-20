"""Replay offline review and security reads against disposable fixture stores."""

import logging
import sys
import tempfile
import time
from statistics import quantiles

from frigate.api.auth import create_encoded_jwt
from frigate.test.test_learning import TestStateLab
from frigate.test.test_security_chat import SecurityChat


def run() -> None:
    """Accept a mode per line after warming the isolated ASGI stack."""
    logging.disable(logging.INFO)
    # Use local container storage for disposable SQLite stores.
    tempfile.tempdir = "/tmp"
    chat = SecurityChat()
    try:
        chat.setUp()
        print("ready", flush=True)
        for line in sys.stdin:
            mode = line.strip()
            if mode not in ("security", "training"):
                raise ValueError("Unknown mode")
            chat.client.headers["authorization"] = "Bearer " + create_encoded_jwt(
                "alex", "admin", int(time.time()) + 300, chat.app.jwt_token
            )
            samples = []
            training = []
            start = time.monotonic()
            cpu = time.process_time()
            while time.monotonic() - start < 42:
                before = time.monotonic()
                result = chat.ask("Zone coverage")
                assert len(result["coverage"]) == 3
                samples.append((time.monotonic() - before) * 1000)
                if mode == "training" and len(samples) % 20 == 1:
                    case = TestStateLab()
                    try:
                        case.setUp()
                        for base in (1000, 2000, 3000):
                            case.batch(base)
                        before = time.monotonic()
                        version = case.lab.train(1500, 2500)
                        training.append((time.monotonic() - before) * 1000)
                        assert (
                            case.lab.snapshot()["models"][version]["score"]["correct"]
                            == 6
                        )
                    finally:
                        case.doCleanups()
                time.sleep(0.15)
            q = quantiles(samples[1:], n=100, method="inclusive")
            print(
                mode,
                len(samples),
                samples[0],
                q[49],
                q[94],
                q[98],
                "cpu",
                time.process_time() - cpu,
                "training",
                len(training),
                max(training, default=0),
                flush=True,
            )
    finally:
        chat.doCleanups()


if __name__ == "__main__":
    run()
