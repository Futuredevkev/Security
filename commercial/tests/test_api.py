"""End-to-end HTTP contracts with real SQLite transactions and isolated sessions."""

import json
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from commercial.admin import initialize, reset_owner
from commercial.api import create_app
from commercial.db import Database
from commercial.models import Settings
from commercial.mqtt import MqttSettings
from commercial.store import Row, Store

ROOT = "/api/v1/"
ORIGIN = "https://store.test"
PASSWORD = "a test credential only"


class AdministrationFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.token = secrets.token_urlsafe()
        self.settings = Settings.model_validate_json(
            json.dumps(
                {
                    "database": str(Path(self.directory) / "store.db"),
                    "origin": ORIGIN,
                    "secret": secrets.token_urlsafe(),
                    "setup_token": self.token,
                }
            )
        )
        self.db = Database(self.settings.database)
        self.client = self.connect(self.settings)
        self.owner = dict(
            token=self.token, name="Local", username="Owner", password=PASSWORD
        )
        self.assertTrue(self.client.get(ROOT + "status").json()["setup_required"])
        setup = self.client.post(ROOT + "setup", json=self.owner)
        self.assertEqual(setup.status_code, 200, setup.text)
        self.identity = setup.json()
        self.org = self.identity["organization_id"]
        self.client.headers["X-CSRF-Token"] = self.identity["csrf"]

    def connect(self, settings: Settings) -> TestClient:
        """Create a browser session with the correct origin and lifespan."""
        return self.enterContext(
            TestClient(
                create_app(settings), base_url=ORIGIN, headers={"Origin": ORIGIN}
            )
        )

    def login(
        self,
        username: str = "owner",
        org: str | None = None,
        settings: Settings | None = None,
    ) -> TestClient:
        """Sign in through a separate cookie jar."""
        client = self.connect(settings or self.settings)
        response = client.post(
            ROOT + "login",
            json={
                "organization_id": org or self.org,
                "username": username,
                "password": PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        client.headers["X-CSRF-Token"] = response.json()["csrf"]
        return client

    def change(
        self,
        path: str,
        status: int = 200,
        client: TestClient | None = None,
        key: str | None = None,
        **fields: Any,
    ) -> Row:
        """Submit one administrative command and check the transport result."""
        method = "PATCH" if "/" in path or path == "organization" else "POST"
        response = (client or self.client).request(
            method,
            ROOT + path,
            json=fields,
            headers={"Idempotency-Key": key or str(uuid4())},
        )
        self.assertEqual(response.status_code, status, response.text)
        return dict(response.json())

    def branch(self, name: str = "North") -> str:
        """Create an independent business and branch."""
        company = self.change("businesses", name=name)
        return str(self.change("branches", name=name, business_id=company["id"])["id"])


class Administration(AdministrationFixture):
    def test_setup_and_session_safety(self) -> None:
        self.assertFalse(self.client.get(ROOT + "status").json()["setup_required"])
        self.assertEqual(self.identity["organization"]["currency"], "UYU")
        self.assertEqual(
            self.client.post(ROOT + "setup", json=self.owner).status_code, 409
        )
        self.assertEqual(
            self.client.post(
                ROOT + "setup", json={**self.owner, "token": "wrong"}
            ).status_code,
            403,
        )
        self.assertNotIn(PASSWORD, str(self.identity))
        self.assertEqual(
            self.client.post(
                ROOT + "businesses", json={}, headers={"origin": "https://other.test"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                ROOT + "logout", json={}, headers={"X-CSRF-Token": "wrong"}
            ).status_code,
            403,
        )
        old = self.client.cookies.get("__Host-commercial")
        self.assertEqual(self.client.post(ROOT + "logout", json={}).status_code, 204)
        self.assertEqual(
            self.client.get(
                ROOT + "me", headers={"Cookie": f"__Host-commercial={old}"}
            ).status_code,
            401,
        )

    def test_idempotency_versioning_validation_and_audit(self) -> None:
        key = str(uuid4())

        def command(_: int) -> Row:
            return self.change("businesses", name="West", key=key)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(command, range(4)))
        self.assertEqual(len({r["id"] for r in results}), 1)
        self.change("businesses", 409, key=key, name="New")
        row = self.change("businesses/" + results[0]["id"], name="Updated", version=1)
        self.assertEqual(row["version"], 2)
        self.change("businesses/" + row["id"], 409, name="Stale", version=1)
        self.change("businesses", 422, name="Bad", organization_id=self.org)
        self.change("users", 422, name="Bad")
        self.change("branches", 409, business_id=uuid4().hex, name="Missing")
        self.change(
            "organization",
            422,
            name="Store",
            currency="UYU",
            timezone="Bad/Zone",
            version=1,
        )
        self.change(
            "organization",
            name="Store",
            currency="USD",
            timezone="America/Montevideo",
            version=1,
        )
        audit = self.client.get(ROOT + "audit").json()["items"]
        self.assertEqual(
            [r["action"] for r in audit],
            ["organization.update", "businesses.update", "businesses.create", "setup"],
        )
        self.assertNotIn(PASSWORD, str(audit))
        self.assertNotIn(self.token, str(audit))

    def test_two_organizations_same_username_and_local_names(self) -> None:
        local = self.branch()
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            other = store.provision("Local", "owner", owner["password_hash"])
        second = self.login(org=other)
        company = self.change("businesses", client=second, name="North")
        foreign = self.change(
            "branches", client=second, name="North", business_id=company["id"]
        )
        self.change("installations", 409, branch_id=foreign["id"], name="Camera")
        self.change("branches/" + foreign["id"], 404, name="Changed", version=1)
        self.change(
            "users",
            409,
            username="test",
            role="cashier",
            branch_id=foreign["id"],
            password=PASSWORD,
        )
        self.assertEqual(
            [r["id"] for r in self.client.get(ROOT + "branches").json()["items"]],
            [local],
        )
        self.assertEqual(second.get(ROOT + "audit").json()["items"][0]["seq"], 3)
        self.assertNotIn(local, second.get(ROOT + "audit").text)
        self.assertNotIn(foreign["id"], self.client.get(ROOT + "audit").text)

    def test_scoped_roles_and_revocation(self) -> None:
        branch = self.branch()
        other = self.branch("South")
        for scope in (branch, other):
            self.change("registers", branch_id=scope, name="Checkout")
            self.change("installations", branch_id=scope, name="Source")
        for role in ("cashier", "manager", "admin"):
            user = self.change(
                "users",
                username=role,
                password=PASSWORD,
                role=role,
                branch_id=None if role == "admin" else branch,
            )
            self.assertNotIn("password", str(user))
            client = self.login(role)
            if role == "admin":
                self.change(
                    "users",
                    403,
                    client=client,
                    username="other",
                    password=PASSWORD,
                    role="admin",
                )
                self.assertEqual(len(client.get(ROOT + "users").json()["items"]), 2)
                self.change(
                    "organization",
                    403,
                    client=client,
                    name="new",
                    version=1,
                    currency="USD",
                    timezone="UTC",
                )
                continue
            for path in ["businesses", "branches", "registers"]:
                result = client.get(ROOT + path).json()["items"]
                self.assertEqual(len(result), 1)
                self.assertNotIn(other, str(result))
            for path in ("users", "health"):
                self.assertEqual(client.get(ROOT + path).status_code, 403)
            for path in ("audit", "installations"):
                response = client.get(ROOT + path)
                self.assertEqual(
                    response.status_code, 403 if role == "cashier" else 200
                )
                self.assertNotIn(other, response.text)
            self.change("businesses", 403, client=client, name="Forbidden")
            self.change(
                "users/" + user["id"],
                version=1,
                active=False,
                branch_id=branch,
                role=role,
            )
            self.assertEqual(client.get(ROOT + "me").status_code, 401)

    def test_pagination_and_limits(self) -> None:
        for n in range(4):
            self.change("businesses", name=str(n))
        for table, count in [("businesses", 4), ("audit", 5)]:
            cursor = ""
            ids: set[Any] = set()
            while True:
                page = self.client.get(ROOT + table + "?limit=2" + cursor).json()
                ids.update(row.get("id", row.get("seq")) for row in page["items"])
                if not page["next_cursor"]:
                    break
                cursor = "&cursor=" + page["next_cursor"]
            self.assertEqual(len(ids), count)
            for invalid in ("limit=101", "limit=0", "cursor=-1", "cursor=bad"):
                self.assertEqual(
                    self.client.get(ROOT + table + "?" + invalid).status_code, 422
                )
        self.change("businesses", 413, name="X" * 9000)
        with patch("commercial.runtime.Runtime.space_available", return_value=False):
            self.change("businesses", 503, name="No room")
            self.assertFalse(self.client.get(ROOT + "health").json()["ready"])

    def test_integration_authorization_is_bound_to_source(self) -> None:
        branch = self.branch()
        target = self.change("installations", name="Door", branch_id=branch)
        mqtt = MqttSettings.model_validate(
            {
                "organization_id": self.org,
                "installation_id": target["id"],
                "host": "broker.test",
                "topic_prefix": "authorized",
                "cameras": ["door"],
                "username": "reader",
                "password": self.token,
            }
        )
        settings = self.settings.model_copy(update={"mqtt": mqtt})
        self.assertFalse(self.client.get(ROOT + "health").json()["mqtt"]["configured"])
        with patch("commercial.runtime.Adapter") as adapter:
            adapter.return_value.status.return_value = {"state": "connecting"}
            owner = self.login(settings=settings)
            adapter.assert_not_called()
            info = self.change("integration", client=owner, enabled=True)
            self.assertTrue(info["mqtt"]["enabled"])
            self.assertNotIn(self.token, str(info))
            adapter.return_value.start.assert_called_once()
            changed = self.login(
                settings=settings.model_copy(
                    update={"mqtt": mqtt.model_copy(update={"topic_prefix": "other"})}
                )
            )
            self.assertFalse(changed.get(ROOT + "health").json()["mqtt"]["enabled"])
            with patch(
                "commercial.runtime.Runtime.space_available", return_value=False
            ):
                self.change("integration", client=owner, enabled=False)
                self.change("integration", 503, client=owner, enabled=True)
            adapter.return_value.stop.assert_called_once()
            self.change("integration", client=owner, enabled=True)
            with patch.object(Store, "enabled", side_effect=OSError):
                self.change("integration", 503, client=owner, enabled=False)
            self.assertEqual(adapter.return_value.stop.call_count, 2)
            self.assertFalse(owner.get(ROOT + "health").json()["mqtt"]["enabled"])

    def test_local_recovery(self) -> None:
        config = Path(self.directory) / "private.json"
        initialize(config, config.with_suffix(".db"), ORIGIN)
        self.assertTrue(Settings.model_validate_json(config.read_bytes()).setup_token)
        with self.assertRaises(FileExistsError):
            initialize(config, config.with_suffix(".db"), ORIGIN)
        reset_owner(self.settings.database, self.org, "owner", "replacement password")
        self.assertEqual(self.client.get(ROOT + "me").status_code, 401)
        login = self.client.post(
            ROOT + "login",
            json={
                "organization_id": self.org,
                "username": "owner",
                "password": "replacement password",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertIn("owner.console_reset", self.client.get(ROOT + "audit").text)

    def test_reopen_revoke_and_disk_failure(self) -> None:
        business = self.change("businesses", name="Persistent")
        reopened = self.login()
        self.assertIn(business["id"], reopened.get(ROOT + "businesses").text)
        health = reopened.get(ROOT + "health").json()
        self.assertGreater(health["storage"]["database_mb"], 0)
        with patch(
            "commercial.runtime.shutil.disk_usage", side_effect=OSError("private")
        ):
            self.assertEqual(
                self.change("businesses", 503, name="Unavailable"),
                {"detail": "unavailable"},
            )
        rotated = self.connect(
            self.settings.model_copy(update={"secret": self.settings.setup_token})
        )
        rotated.cookies.update(reopened.cookies)
        self.assertEqual(rotated.get(ROOT + "me").status_code, 401)
        self.assertEqual(reopened.get(ROOT + "me").status_code, 200)

    def test_settings_and_login_limits(self) -> None:
        with self.assertRaises(ValidationError):
            Settings.model_validate_json(
                '{"origin":"http://test","database":"bad","secret":"short"}'
            )
        client = self.connect(self.settings.model_copy(update={"auth_per_minute": 2}))
        for expected in (401, 401, 429):
            response = client.post(
                ROOT + "login",
                json={
                    "username": "owner",
                    "organization_id": self.org,
                    "password": "wrong password",
                },
            )
            self.assertEqual(response.status_code, expected)
            self.assertNotIn("wrong password", response.text)
