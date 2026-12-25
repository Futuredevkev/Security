"""Silence, recovery, authenticity and restart behavior of the receiver."""

import hashlib
import hmac
import http.client
import json
import tempfile
import threading
from pathlib import Path
from unittest import TestCase

from .receiver import SIGNATURE, ConfigError, Json, Monitor, Server, load

SECRET = "example-secret-with-32-characters"


class TestReceiver(TestCase):
    def setUp(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.now = 1_700_000_000.0
        self.told: list[str] = []
        self.config: Json = {
            "language": "en",
            "state_file": str(Path(folder) / "state.json"),
            "sites": {"shop": SECRET},
        }
        self.monitor = self.create()

    def create(self, **changes: object) -> Monitor:
        return Monitor({**self.config, **changes}, [self.told.append], lambda: self.now)

    def beat(
        self, sent: float | None = None, secret: str = SECRET
    ) -> tuple[bytes, str]:
        body = json.dumps({"site": "shop", "sent": sent or self.now}).encode()
        return body, hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    def test_silence_and_recovery_are_told_once(self) -> None:
        self.assertTrue(self.monitor.accept(*self.beat()))
        self.now += 300
        self.monitor.check()
        self.assertEqual(self.told, [])
        self.now += 1
        for _ in range(3):
            self.monitor.check()
        self.assertEqual(len(self.told), 1)
        self.assertIn("No signal from shop", self.told[0])
        self.assertTrue(self.monitor.accept(*self.beat()))
        for _ in range(3):
            self.monitor.check()
        self.assertEqual(self.told[1:], ["shop is reporting again."])

    def test_a_site_that_never_reported_is_silent(self) -> None:
        self.now += 301
        self.monitor.check()
        self.assertEqual(len(self.told), 1)

    def test_failed_notice_is_retried(self) -> None:
        def broken(text: str) -> None:
            raise OSError

        self.monitor.notify = [broken]
        self.now += 301
        self.monitor.check()
        self.monitor.notify = [broken, self.told.append]
        self.monitor.check()
        self.monitor.check()
        self.assertEqual(len(self.told), 1)

    def test_restart_keeps_state_and_starts_a_new_wait(self) -> None:
        self.monitor.accept(*self.beat())
        self.now += 301
        self.monitor.check()
        self.assertEqual(len(self.told), 1)
        monitor = self.create()
        self.now += 301
        monitor.check()
        self.assertEqual(len(self.told), 1)
        monitor.accept(*self.beat())
        self.now += 5000
        monitor = self.create()
        monitor.check()
        self.assertEqual(self.told[1:], ["shop is reporting again."])

    def test_rejects_forged_repeated_and_badly_timed_signals(self) -> None:
        body, signature = self.beat()
        for forged in (
            (body, ""),
            (body, "ñ"),
            (body + b" ", signature),
            self.beat(secret="x" * 32),
            self.beat(sent=self.now - 301),
            self.beat(sent=self.now + 301),
            self.beat(sent=float("nan")),
            (b"[]", signature),
            (b"{", signature),
            (b'{"site":[],"sent":1}', signature),
            (b'{"site":"other","sent":1}', signature),
        ):
            self.assertFalse(self.monitor.accept(*forged), forged)
        self.assertTrue(self.monitor.accept(body, signature))
        self.assertFalse(self.monitor.accept(body, signature))

    def test_server_accepts_only_signed_posts(self) -> None:
        server = Server(0, self.monitor)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        body, signature = self.beat()

        def post(path: str, data: bytes, value: str) -> int:
            conn = http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=5
            )
            try:
                conn.request("POST", path, data, {SIGNATURE: value})
                return conn.getresponse().status
            finally:
                conn.close()

        self.assertEqual(post("/other", body, signature), 403)
        self.assertEqual(post("/heartbeat", b"x" * 600, signature), 403)
        self.assertEqual(post("/heartbeat", body, "0"), 403)
        self.assertEqual(post("/heartbeat", body, signature), 204)

    def test_configuration_is_checked(self) -> None:
        cases: tuple[Json, ...] = (
            {"sites": {}},
            {"sites": {"shop": "short"}},
            {"sites": {"a b": SECRET}},
            {"silent_after_seconds": 30},
        )
        for bad in cases:
            with self.assertRaises(ConfigError):
                self.create(**bad)
        path = Path(self.config["state_file"]).with_name("config.json")
        path.write_text(json.dumps(self.config), "utf-8")
        with self.assertRaises(ConfigError):
            load(path)
