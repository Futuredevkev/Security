"""Isolated multi-account staff rehearsal against the commercial ASGI app."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from commercial.db import Database
from commercial.incentive_rules import Rules, calculate
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import edition
from commercial.tests.test_orders import LINES, PURCHASE, RETURN, RULES
from commercial.tests.test_sales import SalesFixture


class Incentives(SalesFixture):
    def setUp(self) -> None:
        """Use a cashier, two sellers, a manager and an independent owner."""
        super().setUp()
        self.config = self.config.model_copy(update={"team": True})
        self.desk = self.login("desk", settings=self.config)
        self.owner_session = self.operator("owner")
        self.ids = [
            self.change(
                "users",
                username=name,
                password=PASSWORD,
                role=role,
                branch_id=self.branch_id,
            )["id"]
            for name, role in (
                ("first", "seller"),
                ("second", "seller"),
                ("lead", "manager"),
            )
        ]
        self.first, self.second, self.lead = [
            self.operator(n) for n in ("first", "second", "lead")
        ]
        self.plan: Row = {}
        self.rules: Row = dict(
            name="Team",
            members=self.ids[:2],
            cycle="daily",
            start=datetime.now(ZoneInfo("America/Montevideo")).date().isoformat(),
            features=[
                "commission",
                "challenge",
                "catalog",
                "group",
                "hours",
                "ranking",
            ],
            rate=200,
            target=20000,
            group_target=75000,
            bonus=101,
            stack=True,
            cap=5000,
            budget=10101,
            catalog=[
                dict(code="tea", kind="product", price=10, stock=1, limit=1, days=10)
            ],
        )
        self.credit(self.owner_session, "configure", rules=dict(attribution=True))

    def credit(self, client: TestClient, action: str, **fields: Any) -> Row:
        """Exercise stage one proposal and acceptance."""
        reply = client.post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(branch_id=self.branch_id, action=action, **fields),
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        return dict(reply.json())

    def send(
        self,
        action: str,
        client: TestClient | None = None,
        status: int = 200,
        **fields: Any,
    ) -> Row:
        """Track the optimistic period revision."""
        if (
            action in ("close", "adjust", "reconcile", "proof", "inspect")
            and "stamp" not in fields
        ):
            fields["stamp"] = self.send("view")["stamp"]
        response = (client or self.owner_session).post(
            ROOT + "team/incentives",
            json={"branch_id": self.branch_id, "action": action, **self.plan, **fields},
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, status, response.text)
        reply = dict(response.json())
        if status == 200 and action not in ("list", "view", "restrict"):
            self.plan = reply
        return reply

    def launch(self) -> None:
        """Publish a manager proposal."""
        self.send("draft", self.lead, rules=self.rules)
        self.send("publish", self.lead, 403)
        self.send("publish")

    def sale(self) -> str:
        """Post the exact 600 plus 400 fixture."""
        a, b = self.ids[:2]
        sale = str(
            self.call(
                "purchase",
                **PURCHASE,
                reference="fixture",
                credit=dict(mode="shared", shares={a: 6000, b: 4000}),
            )["id"]
        )
        for version, client in enumerate((self.first, self.second), 1):
            self.credit(client, "accept", id=sale, version=version)
        return sale

    def refund(self, sale: str) -> None:
        """Post an independently approved partial return."""
        request = self.call("request", target=sale, **RETURN)
        self.manage("approve", target=request["id"])

    def test_shared(self) -> None:
        """Commission is independent of symbolic participation."""
        self.launch()
        a, b = self.ids[:2]
        self.send("decline", self.second)
        self.send("join", self.first)
        self.send("enroll", self.first)
        sale = self.sale()
        view = self.send("view")
        self.assertEqual(view["total"], 100000)
        self.assertEqual([view["people"][i]["individual"] for i in (a, b)], [1200, 800])
        self.assertEqual(view["people"][b]["stars"], 0)
        self.assertNotIn("hourly", view["people"][a])
        self.assertNotIn(b, str(self.send("view", self.first)))
        self.send("view", self.desk, 403)
        self.refund(sale)
        view = self.send("view")
        self.assertEqual(view["total"], 75000)
        self.assertEqual([view["people"][i]["individual"] for i in (a, b)], [900, 600])
        self.assertEqual(view["spent"], 1601)
        self.send("appeal", self.first, reason="opportunity", ref=sale)
        ref = self.send("view")["claims"][0]["ref"]
        for actor in (self.first, self.lead):
            self.send("resolve", actor, 403, ref=ref, reason="verified")
        self.send("resolve", ref=ref, reason="verified")
        self.credit(self.first, "dispute", id=sale, version=3)
        self.assertEqual(self.send("view")["pending"], [sale])
        self.assertIsNone(self.send("view")["people"][a]["lines"][0]["fee"])

    def test_late(self) -> None:
        """Close, restore the application, race reservations and correct without debt."""
        self.launch()
        for client in (self.first, self.second):
            self.send("join", client)
            self.send("enroll", client)
        sale = self.sale()
        end = self.send("view")["end"]
        with patch("commercial.incentives.time") as clock:
            clock.time.return_value = end
            stamp = self.send("view")["stamp"]
            with (
                patch.object(Store, "audit", side_effect=RuntimeError),
                self.assertRaises(RuntimeError),
            ):
                self.send("close", stamp=stamp)
            self.send("close")
            self.owner_session = self.login(settings=self.config)
            self.send("close", status=409)
            self.send("reconcile")
            self.send("proof", ref=uuid4().hex)

            def reserve(client: TestClient) -> int:
                return client.post(
                    ROOT + "team/incentives",
                    json=dict(
                        branch_id=self.branch_id,
                        action="redeem",
                        code="tea",
                        **self.plan,
                    ),
                    headers={"Idempotency-Key": str(uuid4())},
                ).status_code

            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(
                    sorted(pool.map(reserve, [self.first, self.second])), [200, 409]
                )
            view = self.send("view")
            self.plan["version"] = view["version"]
            ref = view["orders"][0]["ref"]
            copy = self.settings.database.with_name("pending.db")
            self.db.restore(copy)
            with Database(copy).transaction() as conn:
                self.assertEqual(
                    conn.execute(
                        "SELECT action FROM incentive_event ORDER BY seq DESC LIMIT 1"
                    ).fetchone()[0],
                    "redeem",
                )
                self.assertTrue(conn.execute("SELECT 1 FROM sales_freeze").fetchone())
            self.send("approve", ref=ref)
            with (
                patch.object(Store, "audit", side_effect=RuntimeError),
                self.assertRaises(RuntimeError),
            ):
                self.send("deliver", ref=ref)
            self.send("deliver", ref=ref)
            self.send("reverse", ref=ref, reason="return")
            self.refund(sale)
            self.assertTrue(self.send("view")["provisional"])
            self.send("adjust", status=409, reason="return", stamp=stamp)
            self.send("adjust", reason="return")
            self.assertEqual(
                [s["spent"] for s in self.send("view")["snapshots"]], [2101, 1601]
            )
            self.assertEqual(self.send("view")["stock"]["tea"], 1)
            request = self.call(
                "request",
                target=sale,
                kind="refund",
                amount=75000,
                payments=dict(cash=30000, card=45000),
                reason="Remaining balance",
            )
            self.manage("approve", target=request["id"])
            self.send("adjust", reason="return")
            self.assertEqual(self.send("view")["spent"], 0)
            self.assertEqual(self.send("view", self.first)["balance"], 10)
            self.assertEqual(self.send("view", self.second)["balance"], 10)

    def test_hours(self) -> None:
        """Reject overlapping hours and require independent revalidation."""
        self.rules["cycle"] = "weekly"
        self.launch()
        start = self.send("view")["start"]
        span = dict(
            start=start, end=start + 120, rest=0, task="sales", opportunity="low"
        )
        with patch("commercial.incentives.time") as clock:
            clock.time.return_value = start + 300
            self.send("record", self.first, span=span)
            self.send("record", self.first, 409, span=span)
            ref = self.send("view")["shifts"][0]["ref"]
            self.send("validate", self.first, 403, ref=ref)
            self.send("validate", ref=ref)
            self.send("record", self.first, ref=ref, span={**span, "rest": 1})
            self.assertEqual(self.send("view")["people"][self.ids[0]]["minutes"], 0)

    def test_limits(self) -> None:
        """Parent denial, an ambiguous SKU refund and a cent remainder."""
        self.send("restrict", level="organization", blocked=["group"])
        self.send("draft", self.lead, 409, rules=self.rules)
        self.send("restrict", level="organization", version=1)
        self.rules["category"] = ["A"]
        self.launch()
        sale = self.sale()
        self.assertEqual(self.send("view")["spent"], 1200)
        self.refund(sale)
        self.assertEqual(self.send("view")["pending"], [sale])
        self.assertEqual(Rules.model_validate(self.rules).fee(25), 1)

    def test_cohorts(self) -> None:
        """Only compare equivalent validated groups."""
        members = [uuid4().hex for _ in range(4)]
        r = Rules.model_validate({**self.rules, "members": members})
        state = dict(
            choices=dict.fromkeys(members, "join"),
            shifts={
                u: dict(
                    worker=u,
                    task="desk",
                    opportunity="low" if u == members[-1] else "high",
                    start=0,
                    end=3600,
                    rest=0,
                    validated=True,
                )
                for u in members
            },
        )
        sales = [
            dict(
                id=uuid4().hex,
                amount=10000,
                actor_id="desk",
                refunded=0,
                day="today",
                ts=60,
                version=2,
                items=[],
                evidence=dict(
                    credit=dict(mode="individual", shares={u: 10000}),
                    responses={u: "accept"},
                ),
            )
            for u in members
            for _ in range(3)
        ]
        people = calculate(r, state, sales)["people"]
        self.assertEqual(people[members[0]]["hourly"], 30000)
        self.assertNotIn("hourly", people[members[-1]])

    def test_combined(self) -> None:
        """One sale, one campaign gift, ten loyalty points and two staff shares."""

        def campaign(action: str, **data: Any) -> Row:
            response = self.owner_session.post(
                ROOT + "sales/campaigns",
                json=dict(branch_id=self.branch_id, action=action, **data),
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 200, response.text)
            return dict(response.json())

        self.credit(self.owner_session, "configure", version=1, rules=RULES)
        member = self.member()
        cid = campaign("draft", rules=edition("gift"))["id"]
        campaign("simulate", id=cid, version=1)
        campaign("approve", id=cid, version=2)
        self.launch()
        self.send("join", self.first)
        self.send("enroll", self.first)
        a, b = self.ids[:2]
        draft = self.credit(
            self.first,
            "save",
            draft=dict(
                items=LINES,
                currency="UYU",
                credit=dict(mode="shared", shares={a: 6000, b: 4000}),
            ),
        )
        sent = self.credit(self.first, "send", id=draft["id"], version=1)
        claimed = self.credit(
            self.desk, "claim", register_id=self.register, token=sent["token"]
        )
        policy = self.credit(self.desk, "list", register_id=self.register)["policy"]
        preview = self.call("preview", code=member["code"], amount=100000, items=LINES)
        body = dict(
            **PURCHASE,
            reference="combined",
            order=dict(
                id=sent["id"], version=claimed["version"], policy=policy["stamp"]
            ),
            code=member["code"],
            expected_points=10,
            version=preview["version"],
            program_version=preview["program_version"],
        )
        key = str(uuid4())
        receipt = self.call("purchase", uid=key, **body)
        self.assertEqual(self.call("purchase", uid=key, **body), receipt)
        self.assertEqual(receipt["points"], 10)
        for version, client in enumerate((self.first, self.second), 1):
            self.credit(client, "accept", id=receipt["id"], version=version)
        view = self.send("view")
        self.assertEqual([view["people"][u]["individual"] for u in (a, b)], [1200, 800])
        self.assertEqual(view["total"], 100000)
        self.assertNotIn(member["code"], str(view))
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = view["end"] + 1
            campaign("close", id=cid, version=3)
        awards = campaign("review", id=cid, version=4)
        self.assertEqual(len(awards["awards"]), 1)
        self.assertEqual(awards["plan"]["remaining"], 90)
        self.refund(receipt["id"])
        self.assertEqual(self.send("view")["spent"], 1601)

    def test_collective(self) -> None:
        """Noncashiers share a collective pool without individual revenue."""
        self.launch()
        self.send("decline", self.first)
        self.send("enroll", self.first)
        self.send("enroll", self.second)
        self.call(
            "purchase", **PURCHASE, credit=dict(mode="collective"), reference="group"
        )
        result = self.send("view")
        self.assertEqual(result["total"], 100000)
        self.assertEqual(
            sorted(p["amount"] for p in result["people"].values()), [50, 51]
        )
        self.assertEqual(sum(p["net"] for p in result["people"].values()), 0)
        self.send("pause")
        self.call(
            "purchase",
            amount=25,
            payments=dict(cash=25),
            credit=dict(mode="collective"),
            reference="paused",
        )
        self.assertEqual(self.send("view")["total"], 100000)

    def test_independent_correction(self) -> None:
        """The author of a changed split cannot settle the resulting statement."""
        self.launch()
        sale = self.sale()
        self.credit(self.first, "dispute", id=sale, version=3)
        self.credit(
            self.owner_session,
            "correct",
            id=sale,
            version=4,
            reason="split",
            credit=dict(mode="individual", shares={self.ids[1]: 10000}),
        )
        self.credit(self.second, "accept", id=sale, version=5)
        self.change(
            "users",
            username="review",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        reviewer = self.operator("review")
        view = self.send("view")
        self.assertFalse(view["independent"])
        self.assertEqual(view["signals"][0]["reasons"], ["correction"])
        self.send("inspect", reviewer, ref=sale, reason="verified")
        with patch("commercial.incentives.time") as clock:
            clock.time.return_value = view["end"]
            self.send("close", status=403)
            self.send("close", self.lead, 403)
            self.send("close", reviewer)
        self.assertEqual(self.send("view")["people"][self.ids[1]]["amount"], 2000)

    def test_terms(self) -> None:
        """Modes are independent, commitments bounded and repeated inputs durable."""
        self.rules.update(
            features=["commission"],
            bonus=0,
            stack=False,
            catalog=[],
            threshold=50000,
            upper=400,
            fixed=100,
            budget=9999,
        )
        self.send("draft", self.lead, 409, rules=self.rules)
        self.rules["budget"] = 10000
        self.launch()
        self.send("join", self.first, 403)
        self.send("view", self.first, 403, branch_id=self.branch("Elsewhere"))
        self.sale()
        self.assertEqual(self.send("view")["spent"], 3200)
        self.assertEqual(self.manage("report")["gross"], 100000)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)
        args = dict(
            json=dict(branch_id=self.branch_id, action="pause", **self.plan),
            headers={"Idempotency-Key": str(uuid4())},
        )

        def pause() -> Row:
            response = self.owner_session.post(
                ROOT + "team/incentives", json=args["json"], headers=args["headers"]
            )
            self.assertEqual(response.status_code, 200)
            return dict(response.json())

        expected = pause()
        self.owner_session = self.login(settings=self.config)
        self.assertEqual(pause(), expected)

    def test_private(self) -> None:
        """No cross-tenant projection, even with matching account names."""
        self.rules["features"].append("recognition")
        self.launch()
        self.send("join", self.first)
        self.send("share", self.first)
        self.sale()
        self.assertEqual(self.send("view", self.second)["recognition"], [self.ids[0]])
        self.send("hide", self.first)
        self.assertFalse(self.send("view", self.second)["recognition"])
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            org = store.provision("Local", "owner", owner["password_hash"])
        foreign = self.login(org=org, settings=self.config)
        business = self.change("businesses", client=foreign, name="North")
        for name in ("North", "South"):
            branch = self.change(
                "branches", client=foreign, name=name, business_id=business["id"]
            )["id"]
            self.send("view", foreign, 403, branch_id=branch)
            self.assertFalse(self.send("list", foreign, branch_id=branch)["items"])
        self.send("view", foreign, 403)
        local = self.branch("South")
        self.send("view", self.owner_session, 403, branch_id=local)
        self.send("list", self.lead, 403, branch_id=local)
        self.assertEqual(self.send("list", branch_id=local)["items"], [])

    def test_rounding_and_expiry(self) -> None:
        """The half-cent rounds once and the larger remainder wins."""
        self.rules.update(target=1, bonus=0)
        self.launch()
        self.send("join", self.first)
        a, b = self.ids[:2]
        ticket = self.call(
            "purchase",
            amount=25,
            payments=dict(cash=25),
            credit=dict(mode="shared", shares={a: 6000, b: 4000}),
            reference="cent",
        )
        for version, client in enumerate((self.first, self.second), 1):
            self.credit(client, "accept", id=ticket["id"], version=version)
        view = self.send("view")
        self.assertEqual([view["people"][u]["amount"] for u in (a, b)], [1, 0])
        with patch("commercial.incentives.time") as clock:
            clock.time.return_value = view["end"]
            self.send("close")
            self.send("redeem", self.first, code="tea")
            order = self.send("view")["orders"][0]
            clock.time.return_value = order["expiry"]
            self.send("approve", status=409, ref=order["ref"])
            self.send("expire", ref=order["ref"])
            self.assertEqual(self.send("view", self.first)["balance"], 10)
            self.send("redeem", self.first, 409, code="tea")
