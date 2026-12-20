"""Run with the packaged commercial directory as the only application import."""

import json
import re
import secrets
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial import api, portal
from commercial.db import Database
from commercial.models import Settings


class Rehearsal(unittest.TestCase):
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
        Database(snapshot).restore(restored)
        print(
            "bytes",
            snapshot.stat().st_size,
            "backup seconds",
            copied - start,
            "restore seconds",
            time.monotonic() - copied,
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
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 13)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            for table, expected in (
                ("organizations", 1),
                ("sales_freeze", 1),
                ("sessions", 0),
                ("synthetic_template", 0),
                ("incentive_event", 0),
            ):
                self.assertEqual(
                    db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], expected
                )


if __name__ == "__main__":
    unittest.main()
