"""Synthetic order journeys using isolated staff cookie jars."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from commercial.order_rules import allocate
from commercial.sales_inputs import Credit
from commercial.tests import test_sales as fixtures
from commercial.tests.test_api import PASSWORD, ROOT

LINES = [
    dict(sku="A", quantity=2, amount=60000),
    dict(sku="B", quantity=1, amount=40000),
]
PURCHASE = dict(items=LINES, amount=100000, payments=dict(cash=30000, card=70000))
RETURN = dict(kind="refund", amount=25000, payments=dict(card=25000), reason="Fixture")
RULES = dict(orders=True, attribution=True, prices={"A": 30000, "B": 40000})


class Orders(fixtures.AdministrationFixture):
    call = fixtures.Sales.call
    operator = fixtures.Sales.operator
    delivery = fixtures.Sales.delivery
    manage = fixtures.Sales.manage
    member = fixtures.Sales.member
    busy_retries = 0

    def setUp(self):
        """Reuse the real sale fixture without duplicating its tests."""
        super().setUp()
        self.branch_id = self.branch()
        self.register = self.change("registers", name="Desk", branch_id=self.branch_id)[
            "id"
        ]
        self.config = self.settings.model_copy(
            update={"sales": True, "customers": True}
        )
        self.user = self.staff("desk", "cashier")
        self.seller_id = self.staff("seller", "seller")["id"]
        self.desk = self.login("desk", settings=self.config)
        self.seller = self.operator("seller")
        self.owner_session = self.operator("owner")
        self.call("open", opening=0)
        self.draft = dict(
            items=LINES,
            currency="UYU",
            credit=dict(mode="individual", shares={self.seller_id: 10000}),
        )

    def staff(self, name, role):
        """Provision a synthetic branch account."""
        return self.change(
            "users",
            username=name,
            password=PASSWORD,
            role=role,
            branch_id=self.branch_id,
        )

    def order(self, action, client=None, status=200, **fields):
        """Issue one command with fresh retry identity."""
        response = (client or self.seller).post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json={"branch_id": self.branch_id, "action": action, **fields},
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def sent(self):
        """Save and submit once."""
        item = self.order("save", draft=self.draft)
        return self.order("send", id=item["id"], version=1)

    def test_atomic(self):
        self.order("save", status=409, draft=self.draft)
        self.call("overview", 403, client=self.seller)
        self.order("list", status=403, branch_id=self.branch("Other"))
        self.order("configure", self.owner_session, rules=RULES)
        customer = self.member()
        sent = self.sent()
        claimed = self.order(
            "claim", self.desk, register_id=self.register, token=sent["token"]
        )
        stamp = self.order("list", self.desk, register_id=self.register)["policy"][
            "stamp"
        ]
        link = dict(id=sent["id"], version=claimed["version"], policy=stamp)
        preview = self.call(
            "preview", code=customer["code"], amount=100000, items=LINES
        )
        body = dict(
            **PURCHASE,
            order=link,
            code=customer["code"],
            version=preview["version"],
            program_version=preview["program_version"],
            expected_points=10,
            reference="ONE",
        )
        with patch("commercial.orders.attribution", side_effect=RuntimeError("stop")):
            with self.assertRaises(RuntimeError):
                self.call("purchase", **body)
        key = str(uuid4())
        receipt = self.call("purchase", uid=key, **body)
        self.assertEqual(receipt["points"], 10)
        self.assertEqual(self.call("status", key=key)["id"], receipt["id"])
        self.assertEqual(self.call("purchase", uid=key, **body), receipt)
        self.call("purchase", 409, **{**body, "reference": "TWO"})
        item = self.order("list")["items"][0]
        self.assertEqual(item["sale"], receipt["id"])
        self.assertNotIn("payments", item)
        self.assertEqual(
            self.order("history", id=item["sale"])["events"][0]["evidence"][
                "allocated"
            ],
            {self.seller_id: 100000},
        )
        self.order("dispute", id=item["sale"], version=1)
        self.order(
            "correct",
            self.owner_session,
            id=item["sale"],
            version=2,
            reason="split",
            credit=dict(mode="collective"),
        )
        request = self.call("request", target=item["sale"], **RETURN)
        self.manage("approve", target=request["id"])

    def test_contention(self):
        self.order("configure", self.owner_session, rules=RULES)
        self.staff("second", "cashier")
        other = self.operator("second")
        register = self.change("registers", name="Second", branch_id=self.branch_id)[
            "id"
        ]
        self.call("open", client=other, register_id=register, opening=0)
        sent = self.sent()

        def claim(pair):
            client, desk = pair
            return client.post(
                ROOT + "sales/orders",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(
                    branch_id=self.branch_id,
                    register_id=desk,
                    action="claim",
                    id=sent["id"],
                    version=2,
                ),
            ).status_code

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(
                sorted(
                    pool.map(claim, [(self.desk, self.register), (other, register)])
                ),
                [200, 409],
            )
        with patch("commercial.orders.time.time", return_value=time.time() + 310):
            self.order(
                "claim", self.desk, register_id=self.register, id=sent["id"], version=3
            )
        self.order(
            "return", self.desk, register_id=self.register, id=sent["id"], version=4
        )
        self.order(
            "configure",
            self.owner_session,
            version=1,
            rules={**RULES, "prices": {"A": 40000}},
        )
        self.order("send", status=409, id=sent["id"], version=5)
        self.order(
            "configure",
            self.owner_session,
            level="organization",
            rules={"orders": False},
        )
        self.assertFalse(self.order("list")["policy"]["orders"])

    def test_pos(self):
        self.order("configure", self.owner_session, rules=RULES)
        self.order("map", self.owner_session, id=self.seller_id, external="S")
        tickets = [
            dict(
                reference=ref,
                channel="cash",
                currency="UYU",
                amount=1000,
                seller=ref,
                occurred=int(time.time()),
            )
            for ref in ("S", "X")
        ]
        source = dict(
            kind="pos-v1", payload=json.dumps(dict(version="pos-v1", tickets=tickets))
        )
        state = self.delivery(
            "approve", self.delivery("preview", source=source), source=source
        )
        for _ in tickets:
            state = self.delivery("sync", state)
        with fixtures.Database(self.config.database).transaction() as conn:
            self.assertEqual(
                [
                    json.loads(r[0])["credit"]["mode"]
                    for r in conn.execute(
                        "SELECT evidence FROM order_event ORDER BY rowid"
                    )
                ],
                ["individual", "pending"],
            )
        split = Credit(mode="shared", shares={"a" * 32: 6000, "b" * 32: 4000})
        self.assertEqual(list(allocate(100001, split).values()), [60001, 40000])
