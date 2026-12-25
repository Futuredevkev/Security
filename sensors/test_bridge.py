"""Portable integration checks for the optional sensor worker."""

import json
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from .bridge import Bridge
from .contract import METRICS, STATES


class TestBridge(TestCase):
    def setUp(self) -> None:
        """Prepare the same manifest consumed by Frigate."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "sensors.json"
        self.config = json.loads(Path(__file__).with_name("example.json").read_text())[
            0
        ]
        self.now = 1700000000.0

    def test_catalog(self) -> None:
        """Exercise every offered simulation state and measurement."""
        caps = set(STATES) | set(METRICS)
        self.config["devices"]["entrance"]["profile"]["capabilities"] = sorted(caps)
        self.file.write_text(json.dumps([self.config]))
        bridge = Bridge(self.root, set(), lambda: self.now)
        self.addCleanup(bridge.close)
        station = bridge.stations["lab"]
        for capability in sorted(caps):
            for state in sorted(STATES.get(capability, {"normal", "alarm"})):
                self.now += 1
                self.assertEqual(
                    station.generate("entrance", capability, state, self.now), "live"
                )
                bridge.work()
        self.assertFalse(station.lab.loss)
        readings = station.lab.timeline(station.token("alex", "operator"))
        self.assertEqual({r["capability"] for r in readings}, caps)
        for row in readings:
            if row["capability"] in METRICS:
                self.assertIsNotNone(row["value"])
                self.assertEqual(row["unit"], METRICS[row["capability"]][0])

    def test_read_limits(self) -> None:
        """Ramp devices and history independently through the authorized bridge."""
        template = self.config["devices"]["entrance"]
        template["profile"]["capabilities"] = ["contact"]
        for count in (1, 16, 64, 65):
            folder = self.root / str(count)
            folder.mkdir()
            self.config["devices"] = {f"d{i}": template for i in range(count)}
            (folder / "sensors.json").write_text(json.dumps([self.config]))
            if count == 65:
                with self.assertRaises(ValueError):
                    Bridge(folder, set(), lambda: self.now)
                self.assertFalse(list(folder.glob("*.db")))
                continue
            bridge = Bridge(folder, set(), lambda: self.now)
            try:
                station = bridge.stations["lab"]
                before = 0
                for size in (1, 100, 250) if count == 1 else (1,):
                    for _ in range(before, size):
                        self.now += 1
                        self.assertEqual(
                            station.generate("d0", "contact", "closed", self.now),
                            "live",
                        )
                    before = size
                    token = station.token("alex", "operator")
                    start = time.perf_counter()
                    for _ in range(20):
                        status = station.lab.status(token)
                        rows = station.lab.timeline(token)
                        self.assertEqual(len(status["devices"]), count)
                        self.assertEqual(len(rows), min(size, 200))
                        self.assertEqual(rows[0]["observed"], self.now)
                    elapsed = (time.perf_counter() - start) * 50
                    print("Sensor reads ms", count, size, round(elapsed, 2))
            finally:
                bridge.close()

    def test_gateway_scope(self) -> None:
        """Reject credential reuse before either installation starts."""
        self.config["mode"] = "monitor"
        self.config["users"]["panel"] = "gateway"
        del self.config["devices"]["view"]
        other = deepcopy(self.config)
        other["site"]["installation"] = "west"
        self.file.write_text(json.dumps([self.config, other]))
        with self.assertRaises(ValueError):
            Bridge(self.root, set(), lambda: self.now)
        self.assertEqual(list(self.root.glob("*.db")), [])
