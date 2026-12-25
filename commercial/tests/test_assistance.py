"""Exercise synthetic assistance through authenticated, in-process staff requests."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial.db import Database
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT, AdministrationFixture
from commercial.tests.test_customers import CUSTOMERS, ENROLL


class Assistance(AdministrationFixture):
    def setUp(self) -> None:
        super().setUp()
        self.scope = self.branch()
        self.config = self.settings.model_copy(
            update={"customers": True, "synthetic_assistance": True}
        )
        self.owner_client = self.login(settings=self.config)
        self.manager = self.staff("manager")
        record = self.customer("enroll", **ENROLL)
        self.subject = dict(branch_id=self.scope, id=record["id"])
        self.grant = dict(
            **self.subject,
            action="simulate_enroll",
            version=1,
            notice="simulation-v1",
            consent=True,
            code=record["code"],
        )
        self.check = dict(
            **self.subject,
            action="simulate_check",
            version=2,
            voluntary=True,
            scenario="clear",
            code=record["code"],
        )
        self.remove = dict(**self.subject, action="simulate_remove", version=2)

    def staff(self, role: str) -> TestClient:
        """Create a fresh branch or administrative identity."""
        self.change(
            "users",
            username=role,
            role=role,
            password=PASSWORD,
            branch_id=None if role == "admin" else self.scope,
        )
        return self.login(role, settings=self.config)

    def customer(self, action: str, **fields: object) -> Row:
        """Use the existing QR and rights workflows."""
        result = self.owner_client.post(
            CUSTOMERS + ("read" if action in ("export", "lookup") else "write"),
            json=dict(action=action, branch_id=self.scope, **fields),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(result.status_code, 200, result.text)
        return dict(result.json())

    def call(
        self,
        body: Row,
        status: int = 200,
        client: TestClient | None = None,
        key: str | None = None,
    ) -> str:
        """Ensure replies never include identifiers, samples or QR data."""
        result = (client or self.manager).post(
            ROOT + "assistance",
            json=body,
            headers={"Idempotency-Key": key or str(uuid4())},
        )
        self.assertEqual(result.status_code, status, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(
            set(result.json()), {"simulation" if status == 200 else "detail"}
        )
        self.assertNotIn(self.grant["code"], result.text)
        return str(result.json().get("simulation"))

    def count(self, db: Database | None = None) -> int:
        """Inspect live records without copying fixtures."""
        with (db or self.db).transaction() as conn:
            return int(
                conn.execute("SELECT count(*) FROM synthetic_template").fetchone()[0]
            )

    def test_permissions_and_strict_consent(self) -> None:
        self.assertFalse(self.identity["synthetic_assistance"])
        self.call(
            self.grant,
            403,
            self.login(
                "manager", settings=self.settings.model_copy(update={"customers": True})
            ),
        )
        self.call(self.grant, 403, self.owner_client)
        self.call(self.grant, 403, self.staff("admin"))
        for extra in (
            {"consent": False},
            {"consent": 1},
            {"notice": "visits-v1"},
            {"image": "test"},
            {"organization_id": self.org},
        ):
            self.call(self.grant | extra, 422)
        self.call(self.check | {"voluntary": False}, 422)
        self.call(self.check | {"scenario": "upload"}, 422)
        self.call(self.grant | {"code": "0" * 32}, 404)
        south = self.branch("South")
        self.call(self.grant | {"branch_id": south}, 403)
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            foreign = store.provision("Second", "owner", owner["password_hash"])
        self.call(self.remove, 403, self.login(org=foreign, settings=self.config))
        cashier = self.staff("cashier")
        self.call(self.grant, 403, cashier)
        self.call(self.check, 403, cashier)
        register = self.change("registers", branch_id=south, name="Other")["id"]
        self.call(self.check | {"register_id": register}, 403, cashier)
        self.assertEqual(self.count(), 0)
        self.call(self.grant)
        register = self.change("registers", branch_id=self.scope, name="Local")["id"]
        self.assertEqual(
            self.call(self.check | {"register_id": register}, client=cashier), "match"
        )
        self.call(self.remove, 403, cashier)

    def test_errors_retry_and_qr(self) -> None:
        self.assertEqual(self.call(self.check | {"version": 1}), "unavailable")
        key = str(uuid4())
        self.assertEqual(self.call(self.grant, key=key), "enrolled")
        self.call(self.grant | {"version": 2}, 409)
        self.call(self.grant, 409)
        second = self.customer("enroll", **ENROLL)
        self.call(self.check | {"code": second["code"]}, 404)
        check_key = str(uuid4())
        self.assertEqual(self.call(self.check, key=check_key), "match")
        self.call(self.check | {"scenario": "other"}, 409, key=check_key)
        for scenario, expected in (
            ("noise", "match"),
            ("occluded", "different"),
            ("other", "different"),
            ("similar", "match"),
            ("missing", "inconclusive"),
        ):
            self.assertEqual(self.call(self.check | {"scenario": scenario}), expected)
        self.assertEqual(self.call(self.remove, client=self.owner_client), "removed")
        self.assertEqual(self.call(self.check, key=check_key), "repeat")
        self.assertEqual(self.call(self.grant, key=key), "repeat")
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.call(self.check | {"version": 3}), "unavailable")
        target = self.subject["id"]
        self.assertEqual(self.customer("lookup", code=self.grant["code"])["id"], target)
        export = self.customer("export", id=target)
        self.assertEqual(export["profile"]["count"], 0)
        self.assertEqual(
            [e["decision"] for e in export["items"] if e["notice"] == "simulation-v1"],
            [False, True],
        )
        audit = str(self.owner_client.get(ROOT + "audit").json())
        self.assertIn("simulation.match", audit)
        self.assertNotIn(target, audit)
        self.assertNotIn(self.grant["code"], audit)

    def test_limits_expiration_and_recovery(self) -> None:
        with ThreadPoolExecutor(max_workers=4) as pool:
            key = str(uuid4())
            results = list(pool.map(lambda _: self.call(self.grant, key=key), range(8)))
            self.assertEqual(results.count("enrolled"), 1)
            outcomes = list(pool.map(lambda _: self.call(self.check), range(16)))
            self.assertEqual(outcomes.count("match"), 10)
            self.assertEqual(outcomes.count("unavailable"), 6)
        self.assertEqual(self.count(), 0)
        self.call(self.grant | {"version": 2})
        backup = Database(self.settings.database.with_name("snapshot.db"))
        restored = Database(self.settings.database.with_name("restored.db"))
        self.db.backup(backup.path)
        backup.restore(restored.path)
        self.assertEqual(self.count(restored), 0)
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE synthetic_template SET enrolled=unixepoch()-900,expires=unixepoch(),attempts=0"
            )
        self.assertEqual(self.call(self.check | {"version": 3}), "unavailable")
        self.assertEqual(self.count(), 0)

    def test_disabled_restart_and_history(self) -> None:
        admin = self.staff("admin")
        self.call(self.grant)
        history = admin.post(
            CUSTOMERS + "read", json=self.subject | {"action": "history"}
        )
        self.assertEqual(history.status_code, 200)
        self.assertNotIn("simulation-v1", history.text)
        self.assertEqual(self.count(), 1)
        self.connect(self.settings)
        self.assertEqual(self.count(), 0)

    def test_scoped_cleanup_and_atomic_audit(self) -> None:
        south = self.branch("South")
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """INSERT INTO customer
                (organization_id,branch_id,id,name,sort_key,language,created,visits)
                VALUES(?,?,'foreign','Test','test','en',0,0)""",
                (self.org, south),
            )
            conn.execute(
                """INSERT INTO synthetic_template VALUES
                (?,?,'foreign',1,0,900,0)""",
                (self.org, south),
            )
        with patch.object(
            Store, "audit", side_effect=sqlite3.OperationalError("injected")
        ):
            self.call(self.grant, 503)
        self.assertEqual(self.count(), 1)
        self.call(self.grant)
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.call(self.check), "match")
        with self.db.transaction() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sales_entry").fetchone())

    def test_invalidation_and_erasure(self) -> None:
        with patch("commercial.runtime.Runtime.space_available", return_value=False):
            self.call(self.grant, 503)
        self.assertEqual(self.count(), 0)
        target = self.subject["id"]
        self.call(self.grant)
        new = self.customer("issue", id=target, version=2)
        self.assertEqual(self.count(), 0)
        self.call(self.grant | {"version": 3, "code": new["code"]})
        self.customer("close", id=target, version=4)
        self.assertEqual(self.count(), 0)
        self.customer("erase", id=target, version=5)
        with self.db.transaction() as conn:
            self.assertIsNone(
                conn.execute(
                    "SELECT 1 FROM customer_event WHERE customer_id=?", (target,)
                ).fetchone()
            )
