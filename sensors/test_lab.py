"""Offline contract, isolation, failure and operator rehearsals."""

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from frigate.security_alerts.config import SecurityAlertsConfig

from .contract import CRITICAL, METRICS, STATES, Device, Profile, Rulebook, Signal
from .lab import Lab
from .simulator import SITE, Fixture
from .storage import restore


class TestLab(TestCase):
    def setUp(self) -> None:
        """Create an installation with an injected UTC clock."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "site"
        self.f = f = Fixture(self.path)
        self.lab = f.lab
        self.addCleanup(self.lab.close)

    def test_profiles_and_counter_adapter(self) -> None:
        """Exercise every categorical value and measurement."""
        f = self.f
        for cap, states in STATES.items():
            for state in sorted(states):
                f.now += 1
                self.assertEqual(f.send("door", cap, state), "live")
        for cap, (unit, low, high, _, _) in METRICS.items():
            for value in (low, high):
                f.now += 1
                f.send("door", cap, None, value=value, unit=unit)
            with self.assertRaises(ValueError):
                f.send("door", cap, None, value=high + 1, unit=unit)
        profile = Profile(
            protocol="counter",
            vendor="fiction",
            model="demo",
            firmware="one",
            capabilities=frozenset({"contact"}),
        )
        self.lab.register(
            f.install,
            "new",
            Device(gateway="panel", partition="main", zone="entry", profile=profile),
            confirm=True,
        )
        body = json.loads(f.frame("new"))
        body["counter"] = body.pop("sequence")
        self.assertEqual(
            self.lab.receive(f.gateway, "lab/panel/new", json.dumps(body).encode()),
            "live",
        )
        with self.assertRaises(ValueError):
            self.lab.receive(f.gateway, "lab/panel/new", f.frame("new"))

    def test_video_only_two_views_and_two_doors(self) -> None:
        """Share evidence and preserve independent openings."""
        f = self.f
        f.send("camera", "video", "active")
        f.send("other", "video", "active")
        self.assertEqual(self.lab.status(f.op)["depth"], 1)
        f.send()
        f.send("second")
        items = self.lab.timeline(f.op)
        self.assertNotEqual(items[0]["incident"], items[1]["incident"])
        self.assertEqual(items[1]["incident"], items[2]["incident"])
        for row in items[:2]:
            self.assertEqual(len(self.lab.evidence(f.op, row["incident"])), 2)

    def test_sensor_first_and_zone(self) -> None:
        """Reject mismatched zones and stale video."""
        f = self.f
        f.send()
        f.send("yard", "video", "active")
        self.assertFalse(self.lab.timeline(f.op, "main/entry")[0]["video"])
        f.send("camera", "video", "active")
        self.assertTrue(self.lab.timeline(f.op, "main/entry")[-1]["video"])
        f.now += 11
        f.send("second")
        self.assertFalse(self.lab.timeline(f.op)[0]["video"])

    def test_order_replay_disconnect_and_clock(self) -> None:
        """Keep the last state on retained replay and silence."""
        f = self.f
        message = f.frame()
        for result in ("live", "duplicate"):
            self.assertEqual(
                self.lab.receive(f.gateway, "lab/panel/door", message), result
            )
        self.assertEqual(f.send(state="closed", sequence=0), "late")
        self.assertEqual(f.send(state="closed", retained=True), "retained")
        f.broker.connected = False
        with self.assertRaises(BufferError):
            f.send()
        f.now += 61
        row = next(
            d
            for d in self.lab.status(f.op)["devices"]
            if d["device"] == "door" and d["capability"] == "contact"
        )
        self.assertEqual((row["availability"], row["state"]), ("offline", "open"))
        f.broker.connected = True
        self.assertEqual(f.send(state="closed", epoch=1, sequence=0, utc=0), "clock")
        self.assertEqual(self.lab.status(f.op)["depth"], 1)

    def test_maintenance_critical_and_retirement(self) -> None:
        """Never suppress emergency telemetry for missing video or maintenance."""
        f = self.f
        self.lab.service(f.install, "door", minutes=1, confirm=True)
        self.assertEqual(f.send(), "maintenance")
        for cap in CRITICAL:
            f.send("door", cap, "alarm")
            self.assertEqual(self.lab.timeline(f.op)[0]["priority"], "critical")
        f.now += 60
        self.assertEqual(f.send(), "live")
        self.lab.service(f.install, "door", confirm=True)
        with self.assertRaises(PermissionError):
            f.send()

    def test_scope_rotation_and_export(self) -> None:
        """Repeat all local names under another organization and installation."""
        f = self.f
        f.send()
        for org, location in (("beta", "shop"), ("alpha", "branch")):
            site = SITE.model_copy(update={"organization": org, "location": location})
            other = Fixture(self.path.with_name(org), site)
            self.addCleanup(other.lab.close)
            other.send()
            with self.assertRaises(PermissionError):
                other.lab.timeline(f.op)
            with self.assertRaises(KeyError):
                self.lab.history(f.op, other.lab.timeline(other.op)[0]["incident"])
            with self.assertRaises(ValueError):
                Lab(self.path, site)
        with self.assertRaises(PermissionError):
            self.lab.timeline(f.op, export=True)
        self.assertEqual(len(self.lab.timeline(f.owner, export=True)), 1)
        f.broker.publish(f.gateway, "lab/panel/door", f.frame())
        token = self.lab.grant(f.owner, "panel", "gateway", confirm=True, ttl=1)
        with self.assertRaises(PermissionError):
            f.broker.step()
        f.now += 1
        with self.assertRaises(PermissionError):
            self.lab.receive(token, "lab/panel/door", f.frame())
        self.lab.revoke(f.owner, "desk", confirm=True)
        with self.assertRaises(PermissionError):
            self.lab.evidence(f.op, "any")

    def test_validation(self) -> None:
        """Reject forged scope, topic, arbitrary fields and bogus units."""
        f = self.f
        for extra in (
            {"site": "other"},
            {"pin": "unused"},
            {"value": 1},
            {"version": 2},
            {"sequence": -1},
        ):
            with self.assertRaises(ValueError):
                Signal.model_validate_json(f.frame(**extra))
        with self.assertRaises(ValueError):
            self.lab.receive(f.gateway, "lab/other/door", f.frame())
        with self.assertRaises(PermissionError):
            self.lab.receive(f.gateway, "lab/panel/second", f.frame())
        with self.assertRaises(PermissionError):
            self.lab.receive(f.op, "lab/panel/door", f.frame())

    def test_delivery_and_operator(self) -> None:
        """Separate transport, human handoff, acknowledgment and closure."""
        f = self.f
        f.send()
        i = self.lab.timeline(f.op)[0]["incident"]
        self.assertEqual(self.lab.tick(available=False), "pending")
        f.now += 4
        self.assertEqual(self.lab.tick(available=True), "sent")
        self.assertEqual(self.lab.tick(available=True), "idle")
        f.now += 60
        self.assertEqual(self.lab.tick(available=True), "sent")
        self.assertEqual(self.lab.timeline(f.op)[0]["state"], "escalated")
        self.lab.decide(f.op, i, "assign", "lead")
        self.lab.decide(f.supervisor, i, "acknowledged")
        with self.assertRaises(ValueError):
            self.lab.decide(f.op, i, "resolved")
        self.lab.decide(f.supervisor, i, "resolved", "inspected")
        self.assertEqual(self.lab.history(f.op, i)[0]["action"], "resolved")
        with self.assertRaises(PermissionError):
            self.lab.decide(f.install, i, "acknowledged")

    def test_expiry(self) -> None:
        """Drop an expired preview without claiming successful delivery."""
        self.f.send()
        self.f.now += 121
        self.assertEqual(self.lab.tick(available=True), "idle")
        self.assertEqual(self.lab.status(self.f.op)["depth"], 0)

    def test_schedule_revision_rollback(self) -> None:
        """Apply a local holiday and restore the initial version."""
        f = self.f
        schedule = SecurityAlertsConfig.model_validate(
            {
                "timezone": "America/Montevideo",
                "base_mode": "armed_away",
                "holidays": {"2024-12-31": "disarmed"},
            }
        )
        self.lab.configure(
            f.supervisor, Rulebook(version="holiday", schedule=schedule), confirm=True
        )
        f.send()
        self.assertEqual(self.lab.timeline(f.op)[0]["priority"], "medium")
        self.lab.configure(f.supervisor, Rulebook(version="initial"), confirm=True)
        f.send()
        self.assertEqual(self.lab.timeline(f.op)[0]["priority"], "high")

    def test_restart_after_detection(self) -> None:
        """Interrupt between committing detection and preview."""
        f = self.f
        with patch.object(
            self.lab.repo, "notify", side_effect=sqlite3.OperationalError
        ):
            with self.assertRaises(sqlite3.OperationalError):
                f.send()
        self.lab.close()
        restarted = Lab(self.path, SITE, lambda: f.now)
        self.addCleanup(restarted.close)
        restarted.drain()
        self.assertEqual(restarted.status(f.op)["depth"], 1)
        self.assertEqual(restarted.tick(available=True), "sent")
        self.assertEqual(restarted.tick(available=True), "idle")

    def test_old_backup_and_uncertain_work(self) -> None:
        """Freeze old incidents and reject stale credentials after restore."""
        f = self.f
        f.send()
        backup = self.path.with_name("backup")
        self.lab.backup(f.owner, backup)
        f.send("second")
        target = self.path.with_name("restore")
        restore(backup, target, SITE)
        recovered = Lab(target, SITE, lambda: f.now + 90)
        self.addCleanup(recovered.close)
        with self.assertRaises(PermissionError):
            recovered.timeline(f.op)
        self.assertEqual(len(recovered.timeline(recovered.bootstrap())), 1)
        self.assertEqual(recovered.tick(available=True), "idle")

    def test_bounded_overload_and_disk_full(self) -> None:
        """Exercise SQLite page exhaustion and broker backpressure."""
        f = self.f
        for _ in range(32):
            f.broker.publish(f.gateway, "lab/panel/door", f.frame())
        with self.assertRaises(BufferError):
            f.send()
        for _ in range(64):
            f.send(state="closed") if not f.broker.queue else f.broker.step()
        with self.assertRaises(OverflowError):
            f.send()
        pages = self.lab.db.execute("PRAGMA page_count").fetchone()[0]
        self.lab.db.execute(f"PRAGMA max_page_count={pages}")
        with self.assertRaises(sqlite3.OperationalError) as caught:
            for _ in range(200):
                f.now += 1
                f.send(state="closed")
        self.assertEqual(caught.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.assertTrue(self.lab.loss["storage"])
        self.assertEqual(
            self.lab.db.execute("PRAGMA integrity_check").fetchone()[0], "ok"
        )

    def test_crash_in_write(self) -> None:
        """Exit a child during an uncommitted transaction and reopen the WAL."""
        child = self.path.with_name("crash")
        code = """
import os,sys
from pathlib import Path
from sensors.simulator import Fixture
f=Fixture(Path(sys.argv[1]))
f.send("door","mains","down")
with f.lab.repo.transaction():
    f.lab.db.execute("DELETE FROM readings")
    os._exit(41)
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", code, str(child)], check=False, timeout=30
        )
        self.assertEqual(result.returncode, 41)
        lab = Lab(child, SITE, lambda: self.f.now)
        self.addCleanup(lab.close)
        self.assertEqual(
            lab.repo.rows("SELECT capability FROM readings"), [{"capability": "mains"}]
        )
        self.assertEqual(lab.tick(available=True), "sent")
        self.assertEqual(lab.tick(available=True), "idle")

    def test_delivery_saturation(self) -> None:
        """Protect durable incidents when the preview queue fills."""
        f = self.f
        for n in range(257):
            if n % 50 == 0:
                f.now += 1
            f.send("door", "panic", "alarm")
        self.assertEqual(self.lab.status(f.op)["depth"], 256)
        self.assertEqual(self.lab.diagnostics(f.op)["loss"]["queue"], 1)
        self.assertEqual(
            self.lab.repo.rows("SELECT count(*) n FROM incidents")[0]["n"], 257
        )
        f.now += 61
        self.lab.tick(available=False)
        self.assertLessEqual(self.lab.status(f.op)["depth"], 256)

    def test_supervision_and_low_battery(self) -> None:
        """Report the age of the last valid segment separately from heartbeat."""
        f = self.f
        f.send("camera", "segment", "valid")
        f.now += 61
        f.send("camera", "heartbeat", "valid")
        f.send("door", "battery", None, value=12, unit="percent")
        f.send("second", "contact", "fault")
        health = {
            d["capability"]: d["availability"]
            for d in self.lab.status(f.op)["devices"]
            if d["device"] == "camera"
        }
        self.assertEqual(
            (health["segment"], health["heartbeat"]), ("offline", "online")
        )
        self.assertEqual(self.lab.status(f.op)["depth"], 2)
        self.assertEqual(self.lab.diagnostics(f.op)["pending_routing"], 0)

    def test_interrupted_preview(self) -> None:
        """Quarantine an uncertain claim after a process restart."""
        f = self.f
        f.send()
        self.assertTrue(self.lab.repo.claim("preview"))
        self.lab.close()
        lab = Lab(self.path, SITE, lambda: f.now)
        self.addCleanup(lab.close)
        self.assertEqual(lab.tick(available=True), "idle")
        self.assertEqual(lab.diagnostics(f.op)["jobs"][0]["status"], "uncertain")

    def test_zone_override_and_anchored_window(self) -> None:
        """Prevent a chain of video reports from extending one case forever."""
        f = self.f
        self.lab.configure(
            f.supervisor,
            Rulebook(version="entry", zones={"entry": "low"}),
            confirm=True,
        )
        for _ in range(3):
            f.send("camera", "video", "active")
            f.now += 9
        recent, middle, first = self.lab.timeline(f.op)
        self.assertEqual(recent["priority"], "low")
        self.assertEqual(first["incident"], middle["incident"])
        self.assertNotEqual(recent["incident"], first["incident"])
        f.send("door", "fire", "alarm")
        self.assertEqual(self.lab.timeline(f.op)[0]["priority"], "critical")
