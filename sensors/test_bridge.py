"""Portable integration checks for the optional sensor worker."""

import json
import tempfile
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
