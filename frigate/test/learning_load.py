"""Replay offline review and security reads against disposable fixture stores."""

import logging
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from statistics import quantiles
from unittest.mock import patch

from frigate.api import sensor_console
from frigate.api.auth import create_encoded_jwt
from frigate.test.test_learning import TestStateLab
from frigate.test.test_security_chat import SecurityChat


def _stall(chat: SecurityChat) -> int:
    def delayed(*args: object) -> None:
        time.sleep(11)
        raise TimeoutError

    with patch.object(sensor_console, "sensor_status", side_effect=delayed):
        return chat.client.post(chat.path, json={"question": "Sensors"}).status_code


def run() -> None:
    """Accept a mode per line after warming the isolated ASGI stack."""
    logging.disable(logging.INFO)
    # Use local container storage for disposable SQLite stores.
    tempfile.tempdir = "/tmp"
    chat = SecurityChat()
    pool = ThreadPoolExecutor(max_workers=1)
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
            stalled = None
            start = time.monotonic()
            cpu = time.process_time()
            while time.monotonic() - start < 42:
                before = time.monotonic()
                result = chat.ask("Zone coverage")
                assert len(result["coverage"]) == 3
                samples.append((time.monotonic() - before) * 1000)
                if mode == "training" and len(samples) == 21:
                    with (
                        patch.dict(chat.config.cameras),
                        patch.dict(chat.app.user_sessions),
                    ):
                        chat.test_permissions()
                    chat.test_backpressure()
                    stalled = pool.submit(_stall, chat)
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
            if mode == "training":
                assert stalled and stalled.result(timeout=15) == 503
                assert chat.ask("Sensors")["rows"]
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
                "sensor_timeout_recovered",
                stalled is not None,
                flush=True,
            )
    finally:
        pool.shutdown()
        chat.doCleanups()


if __name__ == "__main__":
    run()
