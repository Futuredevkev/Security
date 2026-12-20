"""Exercise the Frigate sensor boundary without live equipment."""

import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from frigate.api.auth import require_admin_by_default
from frigate.api.sensor_console import router
from frigate.security_alerts.config import SecurityAlertsConfig
from frigate.security_alerts.service import SecurityService
from sensors.storage import restore


class TestSensorConsole(unittest.TestCase):
    def setUp(self) -> None:
        """Build two separate stores and a named test client."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        lab = json.loads(Path("sensors/example.json").read_text())[0]
        monitor = deepcopy(lab)
        monitor["mode"] = "monitor"
        monitor["site"].update(organization="other", installation="west")
        monitor["users"] = {"alex": "operator", "panel": "gateway"}
        monitor["cameras"] = {"front": "view"}
        monitor["devices"]["view"]["gateway"] = "nvr"
        self.file = self.root / "sensors.json"
        self.file.write_text(json.dumps([lab, monitor]))
        self.now = 1700000000.0
        self.app = FastAPI(dependencies=[Depends(require_admin_by_default())])
        self.app.include_router(router)
        self.app.frigate_config = SimpleNamespace(
            auth=SimpleNamespace(
                enabled=True, roles={"staff": [], "limited": ["rear"]}
            ),
            cameras={"front": None, "rear": None},
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.client.headers.update({"remote-user": "alex", "remote-role": "staff"})
        self.edge = dict(device="entrance", capability="contact", state="open")
        self.frame = dict(
            **self.edge,
            version=1,
            event="open1",
            epoch=1,
            sequence=1,
            utc=self.now,
            quality="synced",
        )
        self.base = "/sensor-console/"
        self.start()

    def start(self, enabled: bool = True) -> None:
        """Initialize the real communicator with no background threads."""
        with patch.dict(os.environ, FRIGATE_SENSOR_BRIDGE="1" if enabled else "0"):
            self.svc = SecurityService(
                SecurityAlertsConfig(enabled=True),
                {},
                {"front": None, "rear": None},
                path=str(self.root / "alerts.db"),
                clock=lambda: self.now,
            )
        self.app.dispatcher = SimpleNamespace(comms=[self.svc])

    def tearDown(self) -> None:
        """Close the current communicator."""
        self.svc.stop()

    def test_acl(self) -> None:
        """Deny missing identities and filter installations by camera access."""
        for user in ["anonymous", "viewer", "unknown"]:
            self.assertEqual(
                self.client.get(
                    self.base + "sites",
                    headers={"remote-user": user, "remote-role": "admin"},
                ).json(),
                [],
            )
        response = self.client.get(
            self.base + "sites", headers={"remote-role": "limited"}
        )
        self.assertEqual([s["id"] for s in response.json()], ["lab"])
        self.assertIn("no-store", response.headers["cache-control"])
        self.assertEqual(
            self.client.get(
                self.base + "west/status", headers={"remote-role": "limited"}
            ).status_code,
            404,
        )
        self.app.frigate_config.auth.enabled = False
        self.assertEqual(self.client.get(self.base + "sites").json(), [])

    def test_monitor(self) -> None:
        """Correlate real dispatcher format and reject exercises or replays."""
        url = self.base + "west/"
        self.assertEqual(
            self.client.post(url + "simulate", json=self.edge).status_code, 403
        )
        self.assertEqual(
            self.client.post(url + "readings", json=self.frame).status_code, 403
        )
        self.svc.publish("front/motion", "ON", True)
        self.svc.publish("rear/motion", "ON")
        self.assertEqual(self.svc.sensors.queue.qsize(), 0)
        self.svc.publish("front/motion", "ON")
        self.svc.sensors.work()
        gw = {"remote-user": "panel"}
        for verdict in ["live", "duplicate"]:
            self.assertEqual(
                self.client.post(url + "readings", headers=gw, json=self.frame).json(),
                verdict,
            )
        self.assertEqual(
            self.client.post(
                url + "readings",
                headers=gw,
                json={
                    **self.frame,
                    "device": "view",
                    "capability": "video",
                    "state": "active",
                },
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get(url + "status", headers=gw).status_code, 403)
        data = self.client.get(url + "status").json()
        self.assertEqual(len(data["cases"]), 1)
        self.assertEqual(len(data["timeline"]), 2)
        self.assertEqual(data["cases"][0]["video"], 1)
        self.assertEqual(self.svc.repo.rows("SELECT * FROM incidents"), [])
        self.assertEqual(
            self.client.get(self.base + "lab/status").json()["timeline"], []
        )

    def test_decisions(self) -> None:
        """Check assignment, closure, separation, export and restart."""
        url = self.base + "lab/"
        self.assertEqual(
            self.client.post(url + "simulate", json=self.edge).json(), "live"
        )
        case = self.client.get(url + "status").json()["cases"][0]["id"]
        path = "incidents/" + case
        self.assertEqual(self.client.get(self.base + "west/" + path).status_code, 404)
        for action, detail, status in [
            ("assign", "panel", 403),
            ("assign", "sam", 200),
            ("escalated", None, 200),
            ("acknowledged", None, 200),
            ("resolved", None, 409),
            ("resolved", "inspected", 200),
            ("resolved", "inspected", 409),
        ]:
            self.assertEqual(
                self.client.post(
                    url + path, json=dict(action=action, detail=detail)
                ).status_code,
                status,
            )
        self.svc.stop()
        self.start()
        self.assertEqual(
            self.client.get(url + path).json()["history"][0]["action"], "resolved"
        )
        self.assertEqual(self.client.post(url + "export").status_code, 403)
        auditor = {"remote-user": "pat"}
        self.assertEqual(
            len(self.client.post(url + "export", headers=auditor).json()), 1
        )
        self.assertEqual(
            self.client.post(url + path + "/evidence", headers=auditor).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                url + "simulate", headers=auditor, json=self.edge
            ).status_code,
            403,
        )

    def test_restore_and_binding(self) -> None:
        """Hold restored work and disallow camera rebinding."""
        url = self.base + "lab/"
        self.client.post(url + "simulate", json=self.edge)
        station = self.svc.sensors.stations["lab"]
        snapshot = self.root / "backup.db"
        station.lab.backup(station.token("backup", "owner"), snapshot)
        site = station.config.site
        self.svc.stop()
        path = self.root / "simulation-lab.db"
        path.rename(self.root / "original.db")
        restore(snapshot, path, site)
        self.start()
        data = self.client.get(url + "status").json()
        self.assertEqual(data["frozen"], 1)
        self.assertEqual(data["cases"], [])
        self.assertEqual(data["depth"], 0)
        case = data["timeline"][0]["incident"]
        self.assertEqual(
            self.client.post(
                url + "incidents/" + case, json={"action": "acknowledged"}
            ).status_code,
            403,
        )
        self.svc.stop()
        manifest = json.loads(self.file.read_text())
        manifest[1]["cameras"] = {"rear": "view"}
        self.file.write_text(json.dumps(manifest))
        self.start()
        self.assertIsNone(self.svc.sensors)

    def test_source_limits(self) -> None:
        """Reject invalid envelopes and measure motion overflow without blocking."""
        url = self.base + "west/readings"
        gw = {"remote-user": "panel"}
        self.assertEqual(
            self.client.post(
                url, headers=gw, json={**self.frame, "site": "lab"}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                url + "?retained=true", headers=gw, json=self.frame
            ).json(),
            "retained",
        )
        for _ in range(257):
            self.svc.publish("front/motion", "OFF")
        self.assertEqual(self.svc.sensors.queue.qsize(), 256)
        data = self.client.get(self.base + "west/status").json()
        self.assertEqual(data["loss"]["motion_queue"], 1)
        self.assertEqual(data["cases"], [])
        self.assertEqual(
            self.client.post(
                self.base + "lab/simulate",
                json=dict(device="entrance", capability="battery", state="alarm"),
            ).json(),
            "live",
        )
        data = self.client.get(self.base + "lab/status").json()
        self.assertEqual(data["cases"][0]["cause"], "battery")

    def test_isolation(self) -> None:
        """Keep camera alert processing available on disabled or invalid setup."""
        self.svc.stop()
        self.file.write_text("invalid")
        for enabled in [False, True]:
            self.start(enabled)
            self.assertIsNone(self.svc.sensors)
            self.svc.publish("front/motion", "ON")
            self.svc.consume()
            self.assertIn("front", self.svc.policy.motion)
            if not enabled:
                self.svc.stop()
