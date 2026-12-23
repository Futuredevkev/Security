"""Run with the packaged commercial directory as the only application import."""

import json
import os
import re
import secrets
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial import api, portal
from commercial.db import Database
from commercial.models import Forecast, Settings


class Rehearsal(unittest.TestCase):
    def test_previous_reader(self) -> None:
        """Round-trip disposable data through an explicitly selected trusted build."""
        if not (location := os.environ.get("COMMERCIAL_PREVIOUS")):
            self.skipTest("Set COMMERCIAL_PREVIOUS to the trusted prior extraction")
        previous = Path(location).resolve()
        self.assertNotEqual(previous, Path.cwd())
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "upgrade.db"
        script = """
import sys
from pathlib import Path
from commercial import db
assert Path(db.__file__).resolve().parent == Path.cwd() / "commercial"
store = db.Database(Path(sys.argv[1]))
store.migrate()
if sys.argv[2] == "seed":
    with store.transaction(write=True) as c:
        c.execute("INSERT INTO organizations(id,name) VALUES('a','Prior')")
else:
    with store.transaction() as c:
        assert [r[0] for r in c.execute("SELECT name FROM organizations ORDER BY id")] == ["Prior", "Later"]
        assert c.execute("SELECT count(*) FROM sales_freeze").fetchone()[0] == 2
"""

        def prior(file: Path, mode: str) -> None:
            subprocess.run(
                [sys.executable, "-B", "-c", script, str(file), mode],
                cwd=previous,
                env={**os.environ, "PYTHONPATH": str(previous), "PYTHONOPTIMIZE": ""},
                check=True,
                timeout=30,
            )

        prior(path, "seed")
        store = Database(path)
        store.migrate()
        store.migrate()
        with store.transaction(write=True) as conn:
            conn.execute("INSERT INTO organizations(id,name) VALUES('b','Later')")
        isolated = root / "compatible.db"
        store.restore(isolated)
        prior(isolated, "read")
        with store.transaction() as conn:
            self.assertFalse(conn.execute("SELECT 1 FROM sales_freeze").fetchone())

    def test_recovery(self) -> None:
        """Exercise both origins and recover a provisioned disposable database."""
        self.assertEqual(Path(api.__file__).resolve().parent, Path.cwd() / "commercial")
        root = Path(self.enterContext(TemporaryDirectory()))
        token = secrets.token_urlsafe()
        settings = Settings.model_validate_json(
            json.dumps(
                dict(
                    database=str(root / "store.db"),
                    origin="https://staff.test",
                    portal_origin="https://portal.test",
                    customers=True,
                    sales=True,
                    secret=secrets.token_urlsafe(),
                    setup_token=token,
                )
            )
        )
        with TestClient(api.create_app(settings), base_url=settings.origin) as staff:
            with TestClient(
                portal.create_app(settings), base_url="https://portal.test"
            ) as customer:
                for client in (staff, customer):
                    page = client.get("/")
                    self.assertEqual(page.status_code, 200)
                    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', page.text)
                    self.assertTrue(assets)
                    for asset in assets:
                        self.assertEqual(client.get(asset).status_code, 200)
                    self.assertEqual(
                        client.get("/", headers={"Host": "other.test"}).status_code, 400
                    )
                    self.assertEqual(
                        client.post("/api/v1/setup", json={}).status_code, 403
                    )
                response = staff.post(
                    "/api/v1/setup",
                    headers={"Origin": settings.origin},
                    json=dict(
                        token=token,
                        name="Rehearsal",
                        username="owner",
                        password=secrets.token_urlsafe(),
                    ),
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(customer.get("/api/v1/health").status_code, 404)
                staff.headers.update(
                    {"Origin": settings.origin, "X-CSRF-Token": response.json()["csrf"]}
                )
                company = staff.post(
                    "/api/v1/businesses",
                    headers={"Idempotency-Key": str(uuid4())},
                    json={"name": "Lab"},
                ).json()
                branch = staff.post(
                    "/api/v1/branches",
                    headers={"Idempotency-Key": str(uuid4())},
                    json={"business_id": company["id"], "name": "North"},
                ).json()
                settings.forecasts[branch["id"]] = Forecast()
                cut = Database(root / "early.db")
                Database(settings.database).backup(cut.path)
                headers = {"Idempotency-Key": str(uuid4())}
                for _ in range(2):
                    paused = staff.post(
                        "/api/v1/sales/analysis",
                        headers=headers,
                        json=dict(
                            branch_id=branch["id"],
                            module="forecast",
                            paused=True,
                            version=0,
                        ),
                    )
                    self.assertEqual(paused.status_code, 200)
                query = dict(
                    question="Sales", conversation=uuid4().hex, branch_id=branch["id"]
                )
                reply = staff.post("/api/v1/sales/ask", json=query)
                self.assertEqual(reply.status_code, 200)
                self.assertEqual(reply.json()["local"], "rules")
                self.assertIsNone(reply.json()["rows"][0]["average"])
                denied = customer.post(
                    "/api/v1/sales/ask",
                    headers={"Origin": "https://portal.test"},
                    json=query,
                )
                self.assertIn(denied.status_code, (404, 405))
        snapshot = root / "backup.db"
        restored = root / "restore.db"
        start = time.monotonic()
        Database(settings.database).backup(snapshot)
        copied = time.monotonic()
        self.assertEqual(cut.differences(snapshot)["analysis_policy"], (0, 1))
        restoring = time.monotonic()
        Database(snapshot).restore(restored)
        print(
            "bytes",
            snapshot.stat().st_size,
            "backup seconds",
            copied - start,
            "restore seconds",
            time.monotonic() - restoring,
        )
        with TestClient(
            api.create_app(settings.model_copy(update={"database": restored})),
            base_url=settings.origin,
            headers=dict(staff.headers),
            cookies=staff.cookies,
        ) as recovered:
            self.assertEqual(
                recovered.post("/api/v1/sales/ask", json=query).status_code, 401
            )
        with self.assertRaises(FileExistsError):
            Database(snapshot).restore(restored)
        with Database(restored).transaction() as db:
            self.assertEqual(
                tuple(
                    db.execute("SELECT paused,version FROM analysis_policy").fetchone()
                ),
                (1, 1),
            )
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 18)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            for table, expected in (
                ("organizations", 1),
                ("sales_freeze", 1),
                ("sessions", 0),
                ("synthetic_template", 0),
                ("incentive_event", 0),
                ("customer_private_profile", 0),
                ("customer_private_photo", 0),
                ("customer_contact_verification", 0),
                ("customer_contact_challenge", 0),
                ("customer_contact_consent", 0),
                ("customer_contact_suppression", 0),
                ("reward_dispatch_policy", 1),
                ("reward_portal_notice", 0),
                ("reward_notice", 0),
                ("reward_notice_dispatch", 0),
                ("reward_notice_attempt", 0),
                ("reward_manual_contact", 0),
            ):
                self.assertEqual(
                    db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], expected
                )


if __name__ == "__main__":
    unittest.main()
