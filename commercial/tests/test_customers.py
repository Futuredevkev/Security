"""Synthetic customer workflows across real staff sessions and SQLite transactions."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial import db
from commercial.db import Database
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT, AdministrationFixture

CUSTOMERS = ROOT + "customers/"
ENROLL: Row = dict(name="Ámbar Test", language="es-UY", consent=True, visits=True)


class Customers(AdministrationFixture):
    def setUp(self) -> None:
        """Keep one default installation and one enabled client on the same fixture."""
        super().setUp()
        self.scope = self.branch()
        self.config = self.settings.model_copy(update={"customers": True})
        self.owner_client = self.login(settings=self.config)

    def request_customer(
        self,
        action: str,
        status: int = 200,
        *,
        client: TestClient | None = None,
        key: str | None = None,
        **fields: Any,
    ) -> Row:
        """Check the HTTP boundary and prohibit caching or echoing private inputs."""
        read = action in {"lookup", "history", "export", "search"}
        response = (client or self.owner_client).post(
            CUSTOMERS + ("read" if read else "write"),
            headers={} if read else {"Idempotency-Key": key or str(uuid4())},
            json={"action": action, "branch_id": self.scope, **fields},
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
            self.assertNotIn(ENROLL["name"], response.text)
        return dict(response.json())

    def test_default_off_and_validation(self) -> None:
        self.assertFalse(self.identity["customers"])
        self.assertTrue(self.owner_client.get(ROOT + "me").json()["customers"])
        self.request_customer("search", 403, client=self.client)
        self.request_customer("enroll", 403, client=self.client, **ENROLL)
        requests: list[tuple[str, Row]] = [
            ("read", {"action": "search"}),
            ("write", {"action": "enroll", **ENROLL}),
        ]
        for path, body in requests:
            response = self.owner_client.post(
                CUSTOMERS + path,
                json={"branch_id": self.scope, **body},
                headers={"X-CSRF-Token": "bad", "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 403)
        for change in (
            {"consent": False},
            {"consent": 1},
            {"visits": "yes"},
            {"name": "  "},
            {"name": "A\u202eB"},
            {"name": "A" * 1000},
            {"organization_id": self.org},
            {"track_id": "synthetic"},
        ):
            self.request_customer("enroll", 422, **{**ENROLL, **change})
        self.assertEqual(self.request_customer("search")["items"], [])

    def test_rights_and_minimal_storage(self) -> None:
        call = self.request_customer
        enrolled = call("enroll", **ENROLL)
        target = enrolled["id"]
        original = enrolled["code"]
        call("erase", 409, id=target, version=1)
        call("edit", id=target, version=1, language="en", name="Private alias")
        call("issue", 409, id=target, version=1)
        key = str(uuid4())
        new = call("issue", id=target, version=2, key=key)["code"]
        self.assertNotIn("code", call("issue", id=target, version=2, key=key))
        call("lookup", 404, code=original)
        self.assertEqual(call("lookup", code=new.lower())["name"], "Private alias")
        self.assertEqual(
            set(call("search")["items"][0]), {"id", "name", "active", "created"}
        )
        call("revoke", id=target, version=3)
        call("lookup", 404, code=new)
        code = call("issue", id=target, version=4)["code"]
        call("close", id=target, version=5)
        call("lookup", 404, code=code)
        call("issue", 409, id=target, version=6)
        archive = call("export", id=target)
        self.assertFalse(archive["profile"]["active"])
        self.assertFalse(archive["profile"]["credential"])
        self.assertFalse(archive["profile"]["visits"])
        self.assertEqual(archive["profile"]["language"], "en")
        self.assertEqual(archive["profile"]["name"], "Private alias")
        for event in archive["items"]:
            self.assertNotIn("actor_id", event)
            self.assertNotIn("register_id", event)
        decisions = [
            (e["notice"], e["decision"]) for e in archive["items"] if e["notice"]
        ]
        self.assertCountEqual(
            decisions,
            [
                (notice, value)
                for notice in ("registry-v1", "visits-v1")
                for value in (True, False)
            ],
        )
        with self.db.transaction() as conn:
            snapshot = "".join(conn.iterdump())
        for secret in (original, new, code):
            self.assertNotIn(secret, snapshot)
            self.assertNotIn(secret, str(archive))
        call("erase", id=target, version=6)
        call("history", 404, id=target)
        self.assertEqual(call("search")["items"], [])
        with self.db.transaction() as conn:
            snapshot = "".join(conn.iterdump())
        audit = self.owner_client.get(ROOT + "audit").json()["items"]
        self.assertNotIn(target, str(audit))
        for alias in (ENROLL["name"], "Private alias"):
            self.assertNotIn(alias, snapshot)

    def test_scope_and_roles(self) -> None:
        call = self.request_customer
        south = self.branch("South")
        register = self.change("registers", branch_id=self.scope, name="Checkout")["id"]
        other = self.change("registers", branch_id=south, name="Checkout")["id"]
        for role in ("cashier", "manager", "admin"):
            user = self.change(
                "users",
                username=role,
                role=role,
                password=PASSWORD,
                branch_id=None if role == "admin" else self.scope,
            )
            if role == "cashier":
                cashier_id = user["id"]
        cashier = self.login("cashier", settings=self.config)
        manager = self.login("manager", settings=self.config)
        admin = self.login("admin", settings=self.config)
        call("enroll", 403, client=cashier, **ENROLL)
        call("enroll", 403, client=cashier, register_id=other, **ENROLL)
        record = call("enroll", client=cashier, register_id=register, **ENROLL)
        target, code = record["id"], record["code"]
        call("lookup", 403, client=cashier, code=code)
        lookup = call("lookup", client=cashier, register_id=register, code=code)
        self.assertEqual(
            lookup, dict(id=target, version=1, name=ENROLL["name"], visits=True)
        )
        call(
            "visit",
            client=cashier,
            register_id=register,
            code=code,
            confirmed=True,
            version=1,
        )
        call("search", 403, client=cashier)
        call("history", 403, client=cashier, id=target)
        call("revoke", 403, client=cashier, id=target, version=2)
        call("search", 403, client=manager, branch_id=south)
        for client in (admin, manager):
            history = call("history", client=client, id=target)
            self.assertEqual(history["items"][0]["register_id"], register)
            self.assertEqual(history["profile"]["count"], 1)
            call("export", 403, client=client, id=target)
            call("erase", 403, client=client, id=target, version=2)
        self.change(
            "users/" + cashier_id,
            role="cashier",
            branch_id=self.scope,
            version=1,
            active=False,
        )
        call("lookup", 401, client=cashier, register_id=register, code=code)
        call("lookup", 404, branch_id=south, code=code)
        call("history", 404, branch_id=south, id=target)
        call("close", 404, branch_id=south, id=target, version=2)
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            org = store.provision("Second", "owner", owner["password_hash"])
        foreign = self.login(org=org, settings=self.config)
        call("search", 404, client=foreign)
        call("export", 404, client=foreign, id=target)
        call("revoke", 404, client=foreign, id=target, version=2)
        self.assertEqual(call("lookup", code=code)["id"], target)
        call("close", id=target, version=2)
        for client in (manager, admin):
            self.assertEqual(call("search", client=client)["items"], [])
            call("search", 409, client=client, cursor=target)
            call("history", 404, client=client, id=target)

    def test_concurrent_receipts_and_rollback(self) -> None:
        call = self.request_customer
        key = str(uuid4())
        with patch.object(
            Store, "remember", side_effect=sqlite3.OperationalError("injected")
        ):
            call("enroll", 503, key=key, **ENROLL)
        self.assertEqual(call("search")["items"], [])
        audit = self.owner_client.get(ROOT + "audit").json()["items"]
        self.assertNotIn("customer.enroll", [row["action"] for row in audit])
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(
                pool.map(lambda _: call("enroll", key=key, **ENROLL), range(4))
            )
        self.assertEqual(len({r["id"] for r in results}), 1)
        codes = [r["code"] for r in results if "code" in r]
        self.assertEqual(len(codes), 1)
        call("enroll", 409, key=key, **{**ENROLL, "name": "Changed"})
        visit = dict(code=codes[0], confirmed=True, version=1)

        def check_in(_: int) -> int:
            return self.owner_client.post(
                CUSTOMERS + "write",
                json=dict(action="visit", branch_id=self.scope, **visit),
                headers={"Idempotency-Key": str(uuid4())},
            ).status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertCountEqual(pool.map(check_in, range(4)), [200, 409, 409, 409])
        history = call("history", id=results[0]["id"])
        self.assertEqual(history["profile"]["count"], 1)
        self.assertEqual(sum(e["action"] == "visit" for e in history["items"]), 1)

    def test_phase_two_upgrade_and_restore(self) -> None:
        directory = Path(self.directory)
        source = Database(directory / "old.db")
        with patch.object(db, "_MIGRATIONS", db._MIGRATIONS[:2]):
            source.migrate()
            with source.transaction(write=True) as conn:
                conn.execute(
                    "INSERT INTO organizations(id,name) VALUES ('first','Example')"
                )
        source.migrate()
        with source.transaction() as conn:
            self.assertEqual(
                conn.execute("PRAGMA user_version").fetchone()[0], len(db._MIGRATIONS)
            )
            self.assertEqual(
                conn.execute("SELECT name FROM organizations").fetchone()[0], "Example"
            )
        record = self.request_customer("enroll", **ENROLL)
        snapshot, restored = directory / "snapshot.db", directory / "restored.db"
        self.db.backup(snapshot)
        self.request_customer("revoke", id=record["id"], version=1)
        Database(snapshot).restore(restored)
        client = self.login(
            settings=self.config.model_copy(update={"database": restored})
        )
        self.request_customer("lookup", 404, client=client, code=record["code"])
        profile = self.request_customer("history", client=client, id=record["id"])[
            "profile"
        ]
        self.assertFalse(profile["active"])
        self.assertFalse(profile["credential"])
        self.assertFalse(profile["visits"])
        self.assertEqual(profile["version"], 2)

    def test_explicit_visits_and_withdrawal(self) -> None:
        call = self.request_customer
        record = call("enroll", **{**ENROLL, "visits": False})
        target = record["id"]
        code = record["code"]
        self.assertFalse(call("lookup", code=code)["visits"])
        call("visit", 409, code=code, version=1, confirmed=True)
        call("consent", id=target, version=1, visits=True)
        call("visit", 422, code=code, version=2, confirmed=False)
        started = int(time.time())
        key = str(uuid4())
        with patch("commercial.customers.now", return_value=started) as clock:
            first = call("visit", code=code, version=2, confirmed=True, key=key)
            clock.return_value = started + 299
            call("visit", 409, code=code, version=3, confirmed=True)
            clock.return_value = started + 300
            second = call("visit", code=code, version=3, confirmed=True)
            call("consent", id=target, version=second["version"], visits=False)
            clock.return_value = started + 600
            call("visit", 409, code=code, version=5, confirmed=True)
            self.assertEqual(
                first, call("visit", code=code, version=2, confirmed=True, key=key)
            )
        data = call("history", id=target)
        self.assertEqual(data["profile"]["count"], 2)
        self.assertEqual(data["profile"]["last"], started + 300)
        self.assertFalse(data["profile"]["visits"])
        self.assertEqual(
            [e["ts"] for e in data["items"] if e["action"] == "visit"],
            [started + 300, started],
        )
        self.assertFalse(call("lookup", code=code)["visits"])

    def test_search_ties_and_history_pagination(self) -> None:
        call = self.request_customer
        ids = {call("enroll", **ENROLL)["id"] for _ in range(26)}
        call("enroll", **{**ENROLL, "name": "Different"})
        first = call("search", prefix="ÁM")
        self.assertEqual(len(first["items"]), 25)
        second = call("search", prefix="ÁM", cursor=first["next"])
        self.assertIsNone(second["next"])
        self.assertEqual(len(second["items"]), 1)
        self.assertEqual({item["id"] for item in first["items"] + second["items"]}, ids)
        target = first["items"][0]["id"]
        for version in range(1, 100):
            call("consent", id=target, version=version, visits=version % 2 == 0)
        archive = call("export", id=target)
        self.assertEqual(len(archive["items"]), 100)
        tail = call("export", id=target, before=archive["next"])
        self.assertIsNone(tail["next"])
        seq = [e["seq"] for e in archive["items"] + tail["items"]]
        self.assertEqual(len(seq), 101)
        self.assertEqual(seq, sorted(set(seq), reverse=True))
