"""Exercise the independent customer portal with real SQLite and staff actions."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial import portal_access as access
from commercial.db import Database
from commercial.portal import create_app
from commercial.service import Refusal
from commercial.store import Row
from commercial.tests.test_api import ORIGIN, PASSWORD, ROOT, AdministrationFixture

PORTAL = "https://club.test"
LOGIN = dict(number="A1" * 8, password=PASSWORD)
PROFILE = dict(name="Synthetic", language="es-UY")
CATALOG = dict(
    expiry_days=30,
    tiers=[dict(name="Gold", min_spend=100000)],
    rewards=[dict(id="tea", name="Tea", kind="coupon", cost=2, stock=5)],
)


class PortalFixture(AdministrationFixture):
    def setUp(self) -> None:
        """Create a synthetic store with a separate customer hostname."""
        super().setUp()
        self.branch_id = self.branch()
        self.register = self.change("registers", name="Main", branch_id=self.branch_id)[
            "id"
        ]
        self.config = self.settings.model_copy(
            update=dict(customers=True, sales=True, portal_origin=PORTAL)
        )
        self.staff = self.login(settings=self.config)
        self.portal = self.enterContext(
            TestClient(
                create_app(self.config), base_url=PORTAL, headers={"Origin": PORTAL}
            )
        )
        self.invitation = self.staff_action("invite")["code"]

    def staff_action(self, action: str, status: int = 200, **values: Any) -> Row:
        """Send one authorized staff command or read."""
        read = action in ("account", "closures", "rights", "preview")
        response = self.staff.post(
            ROOT + "sales/" + ("read" if read else "write"),
            json=dict(
                action=action,
                branch_id=self.branch_id,
                register_id=self.register,
                **values,
            ),
            headers={} if read else {"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, status, response.text)
        return dict(response.json())

    def enroll(self) -> str:
        """Redeem an invitation and establish an isolated browser session."""
        response = self.portal.post(
            ROOT + "register",
            json=dict(
                **LOGIN,
                code=self.invitation,
                consent=True,
                profile=PROFILE,
                visits=False,
            ),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.portal.headers["X-CSRF-Token"] = response.json()["csrf"]
        with self.db.transaction() as conn:
            return str(
                conn.execute(
                    "SELECT customer_id FROM portal_account WHERE number=?",
                    (LOGIN["number"],),
                ).fetchone()[0]
            )

    def call(self, action: str, status: int = 200, **values: Any) -> Row:
        """Check cache boundaries, status and the safe error contract."""
        response = self.portal.post(
            ROOT + "account", json=dict(action=action, **values)
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
        return dict(response.json())

    def prepare(self) -> None:
        """Publish a program and authorize a dedicated register session."""
        self.staff_action("publish", version=0, config=CATALOG)
        self.staff_action("assign", enabled=True, target=self.identity["id"])
        self.staff_action("open", opening=0)


class TestPortal(PortalFixture):
    def test_authentication_and_scope(self) -> None:
        """Reject staff credentials, private routes and untrusted writes."""
        with self.assertRaises(ValueError):
            create_app(self.settings)
        self.call("view", 401)
        self.assertEqual(self.portal.get(ROOT + "users").status_code, 404)
        self.assertEqual(
            self.portal.get(
                ROOT + "session", headers={"host": "wrong.test"}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.portal.post(
                ROOT + "login", json=LOGIN, headers={"Origin": ORIGIN}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.portal.post(ROOT + "login", content="bad").status_code, 415
        )
        self.assertEqual(
            self.portal.post(ROOT + "login", json={"body": "x" * 4100}).status_code, 413
        )
        self.assertEqual(self.portal.post(ROOT + "login", json=LOGIN).status_code, 401)
        customer = self.enroll()
        self.assertEqual(
            self.portal.post(
                ROOT + "register",
                json=dict(
                    **LOGIN,
                    code=self.invitation,
                    consent=True,
                    profile=PROFILE,
                    visits=False,
                ),
            ).status_code,
            401,
        )
        self.call("view", 422, customer_id=customer)
        self.assertEqual(
            self.portal.post(
                ROOT + "account",
                json=dict(action="view"),
                headers={"X-CSRF-Token": "bad"},
            ).status_code,
            403,
        )
        token = self.portal.cookies["__Host-customer"]
        self.assertEqual(
            self.client.get(
                ROOT + "me", headers={"Cookie": f"__Host-commercial={token}"}
            ).status_code,
            401,
        )
        self.assertIsNone(self.call("view")["program"])
        self.assertEqual(self.portal.post(ROOT + "logout", json={}).status_code, 200)
        self.call("view", 401)
        self.assertEqual(self.portal.post(ROOT + "login", json=LOGIN).status_code, 200)
        self.call("view", 403)
        self.portal.headers["X-CSRF-Token"] = self.portal.get(ROOT + "session").json()[
            "csrf"
        ]
        self.assertEqual(self.call("view")["profile"]["name"], PROFILE["name"])

    def test_recovery_and_replay(self) -> None:
        """Rotation invalidates old credentials before the new account is claimed."""
        customer = self.enroll()
        code = self.call("present")["code"]
        recovery = self.staff_action("activate", customer_id=customer)["code"]
        self.call("view", 401)
        self.assertEqual(self.portal.post(ROOT + "login", json=LOGIN).status_code, 401)
        with self.db.transaction() as conn:
            self.assertIsNone(access.resolve(conn, self.org, self.branch_id, code))
        for status in (200, 401):
            response = self.portal.post(
                ROOT + "register",
                json=dict(
                    number="C" * 16, password=PASSWORD, consent=True, code=recovery
                ),
            )
            self.assertEqual(response.status_code, status, response.text)
        self.portal.headers["X-CSRF-Token"] = self.portal.get(ROOT + "session").json()[
            "csrf"
        ]
        self.assertEqual(self.call("view")["profile"]["name"], PROFILE["name"])

    def test_permissions_and_closure(self) -> None:
        """Update independent permissions then suspend both web and counter activity."""
        self.prepare()
        customer = self.enroll()
        self.call("join", 409, version=2, confirmed=True, segmentation=False)
        self.call("join", version=1, confirmed=True, segmentation=False)
        view = self.call("view")
        self.assertNotIn("member_id", view["account"])
        changes = dict(
            language="en",
            visits=True,
            segmentation=True,
            version=1,
            member_version=view["account"]["version"],
            birthday_month=11,
        )
        self.call("preferences", **changes)
        self.call("preferences", 409, **changes)
        view = self.call("view")
        self.assertEqual(view["account"]["birthday_month"], 11)
        self.assertTrue(view["account"]["segmentation"])
        self.assertTrue(view["profile"]["visits"])
        self.call("close", 401, confirmed=True, password="wrong password")
        self.call("close", confirmed=True, password=PASSWORD)
        self.call("view", 401)
        self.assertEqual(
            self.staff_action("closures")["items"][0]["customer_id"], customer
        )
        self.staff_action("activate", 404, customer_id=customer)
        with self.db.transaction() as conn:
            self.assertEqual(
                tuple(
                    conn.execute(
                        "SELECT visits,birthday_month,segmentation FROM customer JOIN loyalty_link ON customer.id=customer_id"
                    ).fetchone()
                ),
                (0, None, 0),
            )
            self.assertEqual(
                access.history(conn, self.org, self.branch_id, customer)["items"][0][
                    "action"
                ],
                "close",
            )

    def test_purchase_redemption_coupon(self) -> None:
        """Counter and portal agree on points, proof scope, coupons and replay."""
        self.prepare()
        self.enroll()
        self.call("join", version=1, confirmed=True, segmentation=False)
        code = self.call("present")["code"]
        preview = self.staff_action("preview", amount=60000, code=code)
        self.staff_action(
            "purchase",
            amount=60000,
            expected_points=6,
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": 60000},
        )
        view = self.call("view")["account"]
        self.assertEqual(view["available"], 6)
        self.assertEqual(view["next_expiry"]["points"], 6)
        self.assertEqual(view["next_tier"]["remaining"], 40000)
        self.assertEqual(view["purchases"]["items"][0]["amount"], 60000)
        approval = dict(
            version=1,
            reward_id="tea",
            member_version=view["version"],
            cost=2,
            password=PASSWORD,
            register_id=self.register,
            confirmed=True,
        )
        self.call("authorize", 409, **{**approval, "cost": 1})
        proof = self.call("authorize", **approval)["code"]
        redeem = dict(
            program_version=1, reward_id="tea", code=code, version=view["version"]
        )
        self.staff_action("redeem", 403, **redeem, authorization=code)
        self.staff_action("redeem", **redeem, authorization=proof)
        account = self.call("view")["account"]
        self.assertEqual(account["available"], 4)
        self.staff_action(
            "redeem",
            403,
            **{**redeem, "version": account["version"]},
            authorization=proof,
        )
        self.call("authorize", 409, **approval)
        approval["member_version"] = account["version"]
        coupon = account["coupons"][0]["id"]
        proof = self.call("authorize", **{**approval, "reward_id": coupon, "cost": 0})[
            "code"
        ]
        self.staff_action("use", code=code, coupon_id=coupon, authorization=proof)
        self.assertEqual(self.call("view")["account"]["coupons"], [])
        self.assertNotIn("seq", view["purchases"]["items"][0])
        self.call("view", 409, purchases="f" * 32)
        # A new program cannot reuse approval for a reward with the same id and price.
        proof = self.call("authorize", **approval)["code"]
        self.staff_action("publish", version=1, config=CATALOG)
        self.staff_action(
            "redeem",
            403,
            program_version=2,
            reward_id="tea",
            code=code,
            version=account["version"],
            authorization=proof,
        )
        self.assertEqual(self.call("view")["account"]["available"], 4)

    def test_expiry_and_revocation(self) -> None:
        """Session expiry, manual cancellation and recovery invalidate independent proofs."""
        self.enroll()
        code = self.call("present")["code"]
        self.call("cancel")
        with self.db.transaction() as conn:
            self.assertIsNone(access.resolve(conn, self.org, self.branch_id, code))
        code = self.call("present")["code"]
        with self.db.transaction(write=True) as conn:
            conn.execute("UPDATE portal_code SET created=1,expires=2")
            self.assertIsNone(access.resolve(conn, self.org, self.branch_id, code))
            conn.execute("UPDATE portal_account SET expires=0")
        self.call("view", 401)

    def test_concurrent_credentials_and_restore(self) -> None:
        """Two consumers race for one physical proof, then all credentials are revoked."""
        customer = self.enroll()
        code = self.call("present")["code"]
        other = self.branch("South")
        proof = self.staff_action("physical", customer_id=customer)["code"]

        def spend(_: int) -> bool:
            try:
                with self.db.transaction(write=True) as conn:
                    access.consume(
                        conn,
                        self.org,
                        self.branch_id,
                        customer,
                        "tea",
                        2,
                        self.register,
                        proof,
                    )
            except Refusal:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sum(workers.map(spend, range(2))), 1)
        with self.db.transaction() as conn:
            self.assertIsNone(access.resolve(conn, self.org, other, code))
            self.assertEqual(
                access.resolve(conn, self.org, self.branch_id, code), customer
            )
            dump = "".join(conn.iterdump())
            for secret in (
                code,
                proof,
                self.invitation,
                PASSWORD,
                self.portal.cookies["__Host-customer"],
            ):
                self.assertNotIn(secret, dump)
        copy = self.settings.database.with_name("copy.db")
        self.db.restore(copy)
        with Database(copy).transaction() as conn:
            for table in ("portal_account", "portal_code"):
                self.assertFalse(conn.execute(f"SELECT 1 FROM {table}").fetchone())
