"""Synthetic commercial measurements through the real scoped API."""

import sqlite3
import time
from dataclasses import replace
from datetime import UTC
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

    def test_history_repeated_hour_and_weighted_metrics(self) -> None:
        """Keep both civil hours and accumulate distinct numeric fields in order."""
        from datetime import date, datetime

        from commercial.insights.report import Window, history

        with self.db.transaction(write=True) as conn:
            for hour, weight in ((5, 1), (6, 3)):
                ts = datetime(2025, 11, 2, hour, tzinfo=UTC).timestamp()
                conn.execute(
                    """INSERT INTO flow_bucket(organization_id,installation_id,access_id,
                    version,ts,entries,exits,visits,samples,late,gaps,incomplete,
                    ambiguous,visit_seconds,dwell_seconds)
                    VALUES(?,?,?,1,?,2,1,?,2,3,4,5,6,12,8)""",
                    (self.org, self.device, self.access, ts, weight),
                )
            window = Window(
                installation_id=self.device,
                days=1,
                end=date(2025, 11, 2),
                period="hour",
            )
            result = history(conn, self.org, window, "America/New_York", 0)
            self.assertIsNone(result["previous"])
            self.assertEqual(result["evidence_slots"], 2)
            self.assertEqual(
                [item["period"] for item in result["items"]],
                ["2025-11-02T01-05:00", "2025-11-02T01-04:00"],
            )
            self.assertEqual(
                result["summary"],
                dict(
                    entries=4,
                    exits=2,
                    visits=4,
                    samples=4,
                    late=6,
                    gaps=8,
                    incomplete=10,
                    ambiguous=12,
                    visit_seconds=6,
                    dwell_seconds=4,
                ),
            )
            self.assertIs(conn.row_factory, sqlite3.Row)

    def test_dwell_cannot_certify_quiet_hours(self) -> None:
        """Keep unknown coverage separate from observed crossing counts."""
        from datetime import datetime

        query = "&days=1&end=2026-01-03&access_id=" + self.access
        empty = self.read(query)
        self.assertIsNone(empty["summary"])
        self.assertEqual(empty["heat"], {})
        self.assertEqual(empty["coverage"], "unknown")
        start = int(datetime(2026, 1, 3, 15, tzinfo=UTC).timestamp())
        with self.db.transaction(write=True) as conn:
            conn.executemany(
                """INSERT INTO flow_bucket(organization_id,installation_id,
                access_id,version,ts,entries,samples,dwell_seconds)
                VALUES(?,?,?,1,?,0,10,300)""",
                [
                    (self.org, self.device, self.access, start + 300 * i)
                    for i in range(12)
                ],
            )
        dwell = self.read(query)
        self.assertEqual(dwell["summary"]["samples"], 120)
        self.assertEqual(dwell["coverage"], "unknown")
        self.assertEqual(dwell["heat"], {})
        self.assertEqual(dwell["access_rates"], {})

    def test_dwell_only_buckets_cannot_extend_crossing_rates(self) -> None:
        """Require crossing evidence for each sampled slot in both windows."""
        from datetime import datetime

        start = int(datetime(2026, 1, 3, 15, tzinfo=UTC).timestamp())
        query = "&days=7&end=2026-01-03&access_id=" + self.access
        with self.db.transaction(write=True) as conn:
            conn.executemany(
                """INSERT INTO flow_bucket(organization_id,installation_id,
                access_id,version,ts,entries,samples,dwell_seconds)
                VALUES(?,?,?,1,?,?,10,300)""",
                [
                    (
                        self.org,
                        self.device,
                        self.access,
                        base + 300 * i,
                        5 if not i else 0,
                    )
                    for base in (start - 604800, start)
                    for i in range(12)
                ],
            )
        sparse = self.read(query)
        self.assertEqual(sparse["heat"], {"5-12": 5})
        self.assertEqual(sparse["access_rates"], {})

        with self.db.transaction(write=True) as conn:
            conn.execute("UPDATE flow_bucket SET entries=1 WHERE ts>=?", (start,))
        current = self.read(query)["access_rates"]["5-12"]
        self.assertEqual(current["entriesPerHour"], 12)
        self.assertNotIn("previousRate", current)
        self.assertNotIn("hypothesis", current)

    def test_access_rates(self) -> None:
        """Keep sparse, ambiguous and multi-access data out of sampled rates."""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        start = int(
            datetime(2026, 1, 3, 12, tzinfo=ZoneInfo("America/Montevideo")).timestamp()
        )
        with self.db.transaction(write=True) as conn:
            conn.executemany(
                """INSERT INTO flow_bucket(organization_id,installation_id,access_id,version,ts,entries,samples,dwell_seconds) VALUES(?,?,?,1,?,2,1,30)""",
                [
                    (self.org, self.device, self.access, start + 300 * i)
                    for i in range(13)
                ],
            )
        query = "&days=1&end=2026-01-03"
        self.assertFalse(self.read(query)["access_rates"])
        query += "&access_id=" + self.access
        self.assertEqual(
            self.read(query)["access_rates"],
            {"5-12": {"minutes": 60, "entriesPerHour": 24, "dwell": 30}},
        )
        with self.db.transaction(write=True) as conn:
            conn.executemany(
                """INSERT INTO flow_bucket(organization_id,installation_id,access_id,version,ts,entries,samples,dwell_seconds) VALUES(?,?,?,1,?,1,1,45)""",
                [
                    (self.org, self.device, self.access, start - 604800 + 300 * i)
                    for i in range(13)
                ],
            )
        comparison = self.read(query.replace("days=1", "days=7"))["access_rates"][
            "5-12"
        ]
        self.assertEqual(
            (comparison["previousRate"], comparison["previousDwell"]), (12, 45)
        )
        self.assertEqual(
            (
                comparison["rateDelta"],
                comparison["dwellDelta"],
                comparison["hypothesis"],
            ),
            (12, -15, None),
        )
        for entries, dwell, hypothesis in (
            (3, 60, "checkCongestion"),
            (1, 15, "checkUse"),
        ):
            with self.db.transaction(write=True) as conn:
                conn.execute(
                    "UPDATE flow_bucket SET entries=?, dwell_seconds=? WHERE ts>=?",
                    (entries, dwell, start),
                )
                conn.execute("UPDATE flow_bucket SET entries=2 WHERE ts<?", (start,))
            compared = self.read(query.replace("days=1", "days=7"))["access_rates"][
                "5-12"
            ]
            self.assertEqual(compared["hypothesis"], hypothesis)
        with self.db.transaction(write=True) as conn:
            conn.execute("UPDATE flow_bucket SET samples=0 WHERE ts>=?", (start,))
        sparse = self.read(query.replace("days=1", "days=7"))["access_rates"]["5-12"]
        self.assertIsNone(sparse["hypothesis"])
        self.assertIsNone(sparse["dwellDelta"])
        with self.db.transaction(write=True) as conn:
            conn.execute("UPDATE flow_bucket SET late=1 WHERE ts=?", (start,))
        self.assertFalse(self.read(query)["access_rates"])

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

    def test_simultaneous_frames_and_expiry(self) -> None:
        first, second = self.path("AB")
        self.engine.process(
            [first, second, replace(second, current_zones=("A",))], self.now + 2
        )
        result = self.read()
        self.assertEqual(result["summary"]["ambiguous"], 1)
        self.assertIsNone(result["summary"]["entries"])
        self.assertIsNone(result["occupancy"])
        self.now += 3
        self.engine.process(self.path("AB"), self.now + 2)
        self.now += 130
        self.engine.process(self.path("AB"), self.now + 2)
        self.assertEqual(self.read()["summary"]["entries"], 2)

    def test_adapter_loss_and_private_projection(self) -> None:
        import json

        from commercial.mqtt import project

        for event in reversed(self.path("AB")):
            frame = dict(
                camera="a",
                id="anonymous",
                label="person",
                frame_time=event.frame_time,
                current_zones=event.current_zones,
                false_positive=False,
                sub_label="discard-me",
                snapshot="private-field",
            )
            obs = project(
                json.dumps(dict(before=frame, after=frame, type="update")).encode(),
                self.engine.source,
                event.received_at,
            )
            assert obs
            self.adapter.sink(obs, False)
        with patch("commercial.insights.engine.time.time", return_value=self.now + 4):
            self.adapter.sink(None, False)
        self.assertEqual(self.read()["occupancy"], 4)
        with patch("commercial.insights.engine.time.time", return_value=self.now + 6):
            self.adapter.sink(None, True)
        self.assertIsNone(self.read()["occupancy"])
        with self.db.transaction() as conn:
            contents = "".join(conn.iterdump())
            self.assertNotIn("discard-me", contents)
            self.assertNotIn("private-field", contents)

    def test_reference_reconciliation_and_scope(self) -> None:
        # Independent oracle: assign a known number of complete round trips
        # per label and compare every stored direction, bucket and count.
        expected = 0
        for i in range(12):
            size = 1 + i % 4
            events = self.path("ABBA" * size, str(i))
            self.engine.process(events + events, self.now + len(events))
            expected += size
            self.now += 20
        with self.db.transaction() as conn:
            self.assertEqual(
                [
                    tuple(row)
                    for row in conn.execute(
                        "SELECT direction,count(*) FROM crossing GROUP BY direction ORDER BY direction"
                    )
                ],
                [(-1, expected), (1, expected)],
            )
            for bucket in conn.execute("SELECT * FROM flow_bucket"):
                counts = conn.execute(
                    "SELECT sum(direction=1),sum(direction=-1) FROM crossing WHERE ts>=? AND ts<?",
                    (bucket["ts"], bucket["ts"] + 300),
                ).fetchone()
                self.assertEqual(tuple(counts), (bucket["entries"], bucket["exits"]))
        self.assertEqual(self.read()["occupancy"], 3)

    def test_limits_and_false_positives(self) -> None:
        self.engine.limits = Limits(tracks=1, batch=4)
        events = self.path("AB")
        self.engine.process(
            [replace(events[0], false_positive=True), events[1]], self.now + 3
        )
        self.assertIsNone(self.read()["summary"])
        self.now += 4
        self.engine.process(self.path("AB", "excess"), self.now + 3)
        self.assertTrue(self.read()["summary"]["gaps"])
        self.assertIsNone(self.read()["occupancy"])
        with self.assertRaises(ValueError):
            self.engine.process(events * 3, self.now + 4)

    def test_export_grant_and_concurrency(self) -> None:
        from commercial.insights.export import Exports
        from commercial.insights.report import Window
        from commercial.runtime import Runtime
        from commercial.service import Refusal, Session

        endpoint = ROOT + "insights/export?installation_id=" + self.device
        denied = self.login(
            settings=self.config.model_copy(update={"insights": Limits()})
        )
        self.assertEqual(denied.post(endpoint, json={}).status_code, 403)
        exports = Exports()
        exports.active.add(self.device)
        with self.assertRaises(Refusal) as error:
            exports.build(
                Runtime(self.engine.service),
                Session(
                    str(self.owner_client.cookies["__Host-commercial"]),
                    self.owner_client.headers["X-CSRF-Token"],
                ),
                Window(installation_id=self.device),
            )
        self.assertEqual(error.exception.status, 409)

    def test_offline_retention_dry_run_and_cleanup(self) -> None:
        from commercial.insights.retention import maintain

        self.engine.process(self.path("AB"), self.now + 3)
        self.change("integration", client=self.owner_client, enabled=False)
        with patch(
            "commercial.insights.retention.time.time",
            return_value=self.now + 92 * 86400,
        ):
            self.assertEqual(maintain(self.config)["crossing"], 1)
            self.assertEqual(maintain(self.config)["observation_receipt"], 2)
            self.assertFalse(any(maintain(self.config, True).values()))

    def test_revocation_before_export_release(self) -> None:
        from commercial.insights.report import Window
        from commercial.insights.views import report
        from commercial.runtime import Runtime
        from commercial.service import Session

        def revoke(
            runtime: Runtime, session: Session, window: Window, export: bool
        ) -> Row:
            result = report(runtime, session, window, export)
            with self.db.transaction(write=True) as conn:
                conn.execute("DELETE FROM sessions")
            return result

        with patch("commercial.insights.export.report", side_effect=revoke):
            response = self.owner_client.post(
                ROOT + "insights/export?installation_id=" + self.device, json={}
            )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("Content-Disposition", response.headers)

    def test_conflicting_frames_across_single_event_batches(self) -> None:
        queue = Buffer(Limits(batch=1))
        outside, inside = self.path("AB")
        for event in (outside, inside, replace(inside, current_zones=("A",))):
            self.assertTrue(queue.offer(event))
        while batch := queue.take(self.now + 4):
            self.assertEqual(len(batch), 1)
            self.engine.process(batch, self.now + 4)
        summary = self.read()["summary"]
        self.assertIsNone(summary["entries"])
        self.assertEqual(summary["ambiguous"], 1)

    def test_anchor_rejected_during_outage_and_recovery(self) -> None:
        data = dict(installation_id=self.device, version=1, people=5, reason="recovery")
        self.adapter.status.return_value = {"state": "disconnected"}
        self.engine.tick(None, True)
        self.post("anchor", data, 409)
        self.adapter.status.return_value = {"state": "online"}
        self.engine.gap = True
        self.post("anchor", data, 409)
        self.engine.process([], self.now)
        report = self.read()
        self.assertIsNone(report["summary"]["visits"])
        self.assertIsNone(report["occupancy"])
        self.post("anchor", data)
        self.assertEqual(self.read()["occupancy"], 5)

    def test_report_label_is_independent_of_access_page(self) -> None:
        data = self.read("&access_offset=100&access_id=" + self.access)
        self.assertEqual(data["accesses"], [])
        self.assertEqual(data["selected_access"], "Door")
        self.assertEqual(
            self.owner_client.get(self.url + "&access_id=" + "f" * 32).status_code, 404
        )

    def test_anchor_rejected_until_queued_loss_is_processed(self) -> None:
        self.adapter.status.return_value = {"state": "online", "loss_pending": True}
        data = dict(
            installation_id=self.device, version=1, people=4, reason="correction"
        )
        self.post("anchor", data, 409)
        self.assertIsNone(self.read()["occupancy"])
