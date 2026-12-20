"""Run with the packaged commercial directory as the only application import."""

import json
import re
import secrets
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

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
