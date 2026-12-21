"""Validate projection and run the real Paho loop against an isolated MQTT peer."""

import json
import socket
import time
import unittest
from dataclasses import asdict
from unittest.mock import Mock

import paho.mqtt.client as mqtt
from pydantic import ValidationError

from commercial.mqtt import Adapter, MqttSettings, project


def _settings(**changes: object) -> MqttSettings:
    return MqttSettings.model_validate(
        {
            "organization_id": "a" * 32,
            "installation_id": "b" * 32,
            "host": "127.0.0.1",
            "tls": False,
            "username": "reader",
            "password": "fake-secret",
            "topic_prefix": "test",
            "cameras": ["entry"],
            **changes,
        }
    )


def _event(**changes: object) -> bytes:
    frame = {
        "camera": "entry",
        "id": "1000-abcdef",
        "label": "person",
        "frame_time": 1000.2,
        "false_positive": False,
        "current_zones": ["outside"],
        "sub_label": "private",
        "path_data": [[1, 2]],
        "recognized_license_plate": "private",
    }
    return json.dumps(
        {"type": "update", "before": frame, "after": frame, **changes}
    ).encode()


def _packet(conn: socket.socket) -> tuple[int, bytes]:
    """Read a complete MQTT control packet including variable-length framing."""

    def read(n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = conn.recv(n - len(data))
            if not chunk:
                raise EOFError("Connection closed")
            data += chunk
        return data

    command = read(1)[0]
    size = 0
    for shift in range(0, 28, 7):
        digit = read(1)[0]
        size += (digit & 127) << shift
        if digit < 128:
            return command, read(size)
    raise AssertionError("Invalid MQTT size")


def _publish(payload: bytes, retain: bool = False) -> bytes:
    body = b"\x00\x0btest/events\x00" + payload
    size = len(body)
    header = bytearray([0x31 if retain else 0x30])
    while size > 127:
        header.append((size & 127) | 128)
        size >>= 7
    header.append(size)
    return bytes(header) + body


class TestProjection(unittest.TestCase):
    def test_settings_reject_unsafe_sources(self) -> None:
        unsafe: tuple[dict[str, object], ...] = (
            {"host": "broker.invalid"},
            {"topic_prefix": "test/+"},
            {"topic_prefix": "#"},
            {"cameras": []},
            {"cameras": ["x", "x"]},
            {"queue_size": 0},
            {"payload_bytes": 2**25},
            {"organization_id": ""},
            {"password": ""},
            {"mapping_revision": True},
        )
        for changes in unsafe:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                _settings(**changes)
        settings = _settings()
        self.assertNotIn("fake-secret", repr(settings) + settings.model_dump_json())
        adapter = Adapter(settings)
        self.assertEqual(adapter.status()["state"], "stopped")
        self.assertNotIn("reader", json.dumps(adapter.status()))

    def test_projection_trusts_only_configured_scope(self) -> None:
        settings = _settings(mapping_revision=4)
        for kind in ("new", "update", "end"):
            obs = project(
                _event(type=kind, organization_id="spoof", mapping_revision=12),
                settings,
                1001,
            )
            assert obs is not None
            self.assertEqual(
                asdict(obs),
                {
                    "organization_id": "a" * 32,
                    "installation_id": "b" * 32,
                    "camera": "entry",
                    "track_id": "1000-abcdef",
                    "label": "person",
                    "mapping_revision": 4,
                    "frame_time": 1000.2,
                    "current_zones": ("outside",),
                    "false_positive": False,
                    "received_at": 1001,
                    "version": 1,
                    "event_type": kind,
                },
            )
        self.assertIsNone(project(_event(), _settings(cameras=["back"]), 1001))
        self.assertIsNone(project(_event().replace(b"person", b"car"), settings, 1001))

    def test_strict_input_and_bounded_projection(self) -> None:
        for payload in (
            b"\xff",
            b"{}",
            b"[" * 1500,
            b" " * 65536 + _event(),
            _event(version=2),
            _event(version=True),
            _event(type="unknown"),
            _event(before=None),
            _event().replace(b"entry", b"other", 1),
            _event().replace(b"false,", b"0,"),
            _event().replace(b"1000.2", b"NaN"),
            _event().replace(b'"entry"', b'"entry","camera":"outside"'),
        ):
            with (
                self.subTest(size=len(payload)),
                self.assertRaises((ValueError, RecursionError)),
            ):
                project(payload, _settings(), 1001)

    def test_queue_overflow_is_visible_and_never_stores_raw_messages(self) -> None:
        adapter = Adapter(_settings(queue_size=1))
        message = mqtt.MQTTMessage(topic=b"test/events")
        message.payload = _event()
        for _ in range(2):
            adapter._message(Mock(), None, message)
        self.assertEqual(adapter.status()["queue_depth"], 1)
        self.assertEqual(adapter.status()["dropped"], 1)
        self.assertIsNotNone(adapter.status()["last_loss_at"])
        self.assertNotIn("private", repr(adapter._inbox.get_nowait()))

    def test_pending_work_ramp(self) -> None:
        """Verify bounded pending work, invalidation and fresh admission."""
        for size in (1, 16, 256, 1024):
            adapter = Adapter(_settings(queue_size=size))
            adapter._transition("online")
            sink = Mock()
            adapter.sink = sink
            message = mqtt.MQTTMessage(topic=b"test/events")
            message.payload = _event()
            client = Mock()
            start = time.perf_counter()
            for _ in range(size + 1):
                adapter._message(client, None, message)
            self.assertEqual(adapter.status()["queue_depth"], size)
            self.assertEqual(adapter.status()["dropped"], 1)
            adapter._stop.set()
            adapter._consume()
            self.assertEqual(adapter.status()["queue_depth"], 0)
            self.assertEqual(adapter.status()["dropped"], size + 1)
            self.assertEqual(
                [call.args for call in sink.call_args_list],
                [(None, True)] + [(None, False)] * (size - 1),
            )
            adapter._stop.clear()
            adapter._message(client, None, message)
            adapter._stop.set()
            adapter._consume()
            self.assertEqual(sink.call_args.args[0].current_zones, ("outside",))
            print("Queue ramp ms", size, round((time.perf_counter() - start) * 1000, 2))

    def test_old_queue_cannot_rearm_after_loss(self) -> None:
        for reason in ("disconnected", "rejected", "overflow"):
            with self.subTest(reason=reason):
                adapter = Adapter(
                    _settings(queue_size=1 if reason == "overflow" else 2)
                )
                adapter._transition("online")
                sink = Mock()
                adapter.sink = sink
                message = mqtt.MQTTMessage(topic=b"test/events")
                message.payload = _event()
                adapter._message(Mock(), None, message)
                if reason == "disconnected":
                    adapter._transition("disconnected")
                    adapter._transition("online")
                elif reason == "rejected":
                    adapter._record("rejected")
                message.payload = _event().replace(b"outside", b"inside")
                adapter._message(Mock(), None, message)
                self.assertTrue(adapter.status()["loss_pending"])
                adapter._stop.set()
                adapter._consume()
                self.assertFalse(adapter.status()["loss_pending"])
                self.assertEqual(sink.call_args_list[0].args, (None, True))
                delivered = [
                    call.args[0].current_zones
                    for call in sink.call_args_list
                    if call.args[0]
                ]
                self.assertEqual(
                    delivered, [] if reason == "overflow" else [("inside",)]
                )


class TestBroker(unittest.TestCase):
    """Exercise subscription, disconnect and retry over actual loopback sockets."""

    def setUp(self) -> None:
        self.server = socket.socket()
        self.addCleanup(self.server.close)
        self.server.bind(("127.0.0.1", 0))
        self.server.settimeout(6)
        self.server.listen()
        self.adapter = Adapter(
            _settings(port=self.server.getsockname()[1], dedup_size=1)
        )
        self.addCleanup(self.adapter.stop)
        self.adapter.start()

    def _await(self, **expected: object) -> None:
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            state = self.adapter.status()
            if all(state[key] == value for key, value in expected.items()):
                return
            time.sleep(0.01)
        self.fail(f"Expected {expected}, got {self.adapter.status()}")

    def _accept(self, granted: bool = True) -> socket.socket:
        conn, _ = self.server.accept()
        self.addCleanup(conn.close)
        conn.settimeout(3)
        command, body = _packet(conn)
        self.assertEqual(command, 0x10)
        self.assertTrue(body.startswith(b"\x00\x04MQTT\x05"))
        self.assertIn(b"\x27" + (65536 + 2048).to_bytes(4, "big"), body)
        conn.sendall(b"\x20\x03\x00\x00\x00")
        command, body = _packet(conn)
        self.assertEqual(command, 0x82)
        self.assertEqual(body[2:], b"\x00\x00\x0btest/events\x01")
        self._await(state="subscribing")
        conn.sendall(b"\x90\x04" + body[:2] + (b"\x00\x01" if granted else b"\x00\x87"))
        self._await(state="online" if granted else "denied")
        return conn

    def test_reconnect_replays_and_filters(self) -> None:
        with self._accept() as conn:
            conn.sendall(
                _publish(_event())
                + _publish(b"bad")
                + _publish(_event(), retain=True)
                + _publish(_event().replace(b"entry", b"other"))
            )
            self._await(projected=1, rejected=2, filtered=1)
        self._await(outages=1)
        self.assertIsNotNone(self.adapter.status()["gap_since"])
        with self._accept() as conn:
            self.assertIsNotNone(self.adapter.status()["last_gap_end"])
            conn.sendall(
                _publish(_event()) + _publish(_event(type="end")) + _publish(_event())
            )
            self._await(projected=3, duplicates=1, gap_since=None)
            self.adapter.stop()
            self.assertEqual(_packet(conn)[0], 0xE0)
            self.assertEqual(self.adapter.status()["state"], "stopped")
            self.assertFalse(any(t.is_alive() for t in self.adapter._threads))

    def test_denied_subscription_is_not_online(self) -> None:
        with self._accept(granted=False):
            self._await(failures=1)
            self.assertIsNotNone(self.adapter.status()["gap_since"])

    def test_broker_outage_does_not_block_shutdown(self) -> None:
        self.server.close()
        self._await(failures=1)
        self.adapter.stop()
        self.assertFalse(any(t.is_alive() for t in self.adapter._threads))
