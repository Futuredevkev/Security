"""Synthetic commercial measurements through the real scoped API."""

import sqlite3
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from commercial.db import Database
from commercial.insights.engine import Engine
from commercial.insights.intake import Buffer
from commercial.insights.limits import Limits
from commercial.insights.retention import prune
from commercial.mqtt import MqttSettings, Observation
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT, AdministrationFixture


class Insights(AdministrationFixture):
    def setUp(self) -> None:
        super().setUp()
        self.branch_id = self.branch()
        self.device = self.change(
            "installations", name="Test", branch_id=self.branch_id
        )["id"]
        self.url = ROOT + "insights?installation_id=" + self.device
        mqtt = MqttSettings.model_validate(
            dict(
                organization_id=self.org,
                installation_id=self.device,
                host="example.test",
                topic_prefix="test",
                cameras=["a", "b"],
                username="test",
                password=self.token,
            )
        )
        self.config = self.settings.model_copy(
            update=dict(mqtt=mqtt, insights=Limits(allow_export=True))
        )
        self.adapter = self.enterContext(
            patch("commercial.runtime.Adapter")
        ).return_value
        self.adapter.status.return_value = {"state": "online"}
        self.owner_client = self.login(settings=self.config)
        self.change("integration", client=self.owner_client, enabled=True)
        self.engine: Engine = self.adapter.sink.__self__
        self.engine.process([], time.time())
        self.mapping = dict(
            installation_id=self.device,
            version=0,
            name="Door",
            camera="a",
            inside="B",
            outside="A",
            enabled=True,
            calibration=False,
        )
        self.access = self.post("access", self.mapping)["id"]
        self.post(
            "anchor",
            dict(installation_id=self.device, version=0, people=3, reason="opening"),
        )
        self.now = time.time() + 1

    def post(self, path: str, fields: Row, status: int = 200) -> Row:
        """Send a scoped command."""
        response = self.owner_client.post(
            ROOT + "insights/" + path,
            json=fields,
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, status, response.text)
        return dict(response.json())

    def path(
        self, zones: str, track: str = "private-track", camera: str = "a"
    ) -> list[Observation]:
        """Build stable, normalized evidence."""
        return [
            Observation(
                self.org,
                self.device,
                1,
                camera,
                track,
                "person",
                self.now + i,
                False,
                tuple("AB" if z == "*" else z),
                "update",
                self.now + i,
            )
            for i, z in enumerate(zones)
        ]

    def read(self, extra: str = "") -> Row:
        """Read the exact requested window."""
        response = self.owner_client.get(self.url + extra)
        self.assertEqual(response.status_code, 200, response.text)
        return dict(response.json())

    def test_atomic_reentry_restore_and_retention(self) -> None:
        batch = self.path("ABBAAB")
        self.engine.process(batch + batch, self.now + 6)
        data = self.read()
        self.assertEqual(data["occupancy"], 4)
        self.assertEqual(
            [
                data["summary"][k]
                for k in (
                    "entries",
                    "exits",
                    "visits",
                    "visit_seconds",
                    "dwell_seconds",
                )
            ],
            [2, 1, 1, 2, 1],
        )
        self.assertNotIn("private-track", str(data))
        restarted = Engine(self.engine.service, lambda: True)
        restarted.process(batch, self.now + 7)
        self.assertIsNone(self.read()["occupancy"])
        self.post(
            "anchor",
            dict(installation_id=self.device, version=1, people=8, reason="correction"),
        )
        self.assertEqual(self.read()["occupancy"], 8)
        backup = Database(Path(self.directory) / "snapshot.db")
        recovered = Database(Path(self.directory) / "restore.db")
        self.db.backup(backup.path)
        backup.restore(recovered.path)
        with recovered.transaction(write=True) as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM crossing").fetchone()[0], 3
            )
            self.assertEqual(
                conn.execute("SELECT sum(entries+exits) FROM flow_bucket").fetchone()[
                    0
                ],
                3,
            )
            self.assertEqual(
                conn.execute("SELECT enabled FROM integration").fetchone()[0], 0
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM reconciliation").fetchone()[0], 2
            )
            self.assertFalse(any("private-track" in line for line in conn.iterdump()))
            self.assertGreater(prune(conn, self.now + 86400 * 2, 1, 100), 9)
            self.assertFalse(conn.execute("SELECT * FROM crossing").fetchall())

    def test_mappings_calibration_and_disable(self) -> None:
        self.post("access", {**self.mapping, "camera": "x"}, 403)
        self.post("access", {**self.mapping, "camera": "b", "calibration": True})
        batch = sorted(
            self.path("AB") + self.path("BA", "other", "b"), key=lambda e: e.frame_time
        )
        self.engine.process(batch, self.now + 2)
        self.assertEqual(self.read()["summary"]["entries"], 1)
        self.assertEqual(self.read("&calibration=true")["summary"]["exits"], 1)
        disabled = {
            **self.mapping,
            "version": 1,
            "enabled": False,
            "access_id": self.access,
        }
        self.post("access", disabled)
        self.post("access", disabled, 409)
        self.engine.process(self.path("AB", "new"), self.now + 3)
        self.assertEqual(self.read()["summary"]["entries"], 1)
        self.change("integration", client=self.owner_client, enabled=False)
        self.engine.process(self.path("AB", "new", "b"), self.now + 4)
        self.assertTrue(self.read()["degraded"])
        self.assertEqual(self.read("&calibration=true")["summary"]["exits"], 1)

    def test_groups_late_loss_and_ambiguity(self) -> None:
        queue = Buffer(Limits(queue=6))
        events = (
            self.path("AB") + self.path("AB", "second") + self.path("A*", "overlap")
        )
        for obs in reversed(events):
            self.assertTrue(queue.offer(obs))
        self.assertFalse(queue.offer(events[0]))
        self.assertEqual(queue.take(self.now + 1), [])
        self.engine.process(queue.take(self.now + 4), self.now + 4)
        self.engine.process(self.path("A", "delayed"), self.now + 5)
        self.engine.process([], self.now + 130)
        summary = self.read()["summary"]
        self.assertEqual(
            [summary[k] for k in ("entries", "ambiguous", "late", "incomplete")],
            [2, 1, 1, 3],
        )
        self.assertIsNone(self.read()["occupancy"])

    def test_failed_batch_and_recovery(self) -> None:
        with patch(
            "commercial.insights.engine.record", side_effect=sqlite3.OperationalError
        ):
            for obs in self.path("AB"):
                self.engine.buffer.offer(replace(obs, received_at=self.now + 1))
            with patch(
                "commercial.insights.engine.time.time", return_value=self.now + 5
            ):
                self.engine.tick(None)
        self.assertEqual(self.engine.failures, 1)
        self.assertIsNone(self.read()["summary"])
        self.engine.process(self.path("AB"), self.now + 6)
        self.assertEqual(self.read()["summary"]["entries"], 1)

    def test_roles_tenants_and_csv(self) -> None:
        self.engine.process(self.path("AB"), self.now + 3)
        url = ROOT + "insights/export?installation_id=" + self.device
        response = self.owner_client.post(url, json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("unknown", response.text)
        self.assertNotIn("private-track", response.text)
        self.assertEqual(
            self.owner_client.post(
                url, json={}, headers={"X-CSRF-Token": "wrong"}
            ).status_code,
            403,
        )
        for name, role, branch, status in [
            ("local", "manager", self.branch_id, 200),
            ("outside", "manager", self.branch("Other"), 403),
            ("till", "cashier", self.branch_id, 403),
        ]:
            self.change(
                "users", username=name, role=role, branch_id=branch, password=PASSWORD
            )
            client = self.login(name, settings=self.config)
            self.assertEqual(client.get(self.url).status_code, status)
            self.assertEqual(client.post(url, json={}).status_code, 403)
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            second = store.provision("Demo", "owner", owner["password_hash"])
        other = self.login(org=second, settings=self.config)
        self.assertEqual(other.get(self.url).status_code, 403)
        self.assertEqual(other.post(url, json={}).status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_business_day_and_matched_windows(self) -> None:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        zone = ZoneInfo("America/Montevideo")
        self.engine.service.settings.insights = Limits(business_hour=4)
        with self.db.transaction(write=True) as conn:
            for day in (2, 3):
                ts = datetime(2026, 1, day, 3, 55, tzinfo=zone).timestamp()
                conn.execute(
                    "INSERT INTO flow_bucket(organization_id,installation_id,access_id,version,ts,entries) VALUES(?,?,?,1,?,1)",
                    (self.org, self.device, self.access, ts),
                )
        for period in ("day", "week", "month", "hour"):
            data = self.read("&days=1&end=2026-01-02&period=" + period)
            self.assertEqual(data["summary"]["entries"], 1)
            self.assertEqual(data["previous"]["entries"], 1)
            self.assertEqual(data["heat"], {"5-3": 1})
        self.assertEqual(
            self.owner_client.get(self.url + "&limit=101").status_code, 422
        )
