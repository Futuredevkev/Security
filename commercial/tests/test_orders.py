"""Synthetic order journeys using isolated staff cookie jars."""

import ast
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path
from typing import Any
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial.db import Database
from commercial.order_rules import allocate
from commercial.sales_inputs import Credit
from commercial.store import Row, Store
from commercial.tests import test_sales as fixtures
from commercial.tests.test_api import PASSWORD, ROOT

LINES = [
    dict(sku="A", quantity=2, amount=60000),
    dict(sku="B", quantity=1, amount=40000),
]
PURCHASE: Row = dict(items=LINES, amount=100000, payments=dict(cash=30000, card=70000))
RETURN: Row = dict(
    kind="refund", amount=25000, payments=dict(card=25000), reason="Fixture"
)
RULES = dict(orders=True, attribution=True, prices={"A": 30000, "B": 40000})


class CreditAllocation(TestCase):
    def test_remainder_and_order_independence(self) -> None:
        """Conserve every minor unit, including ties and the largest sale."""
        ids = [f"{i:032x}" for i in range(8)]
        for weights in ([5000, 5000], [1, 3333, 6666], [1250] * 8):
            shares = dict(zip(ids, weights))
            forward = Credit(mode="shared", shares=shares)
            reverse = Credit(mode="shared", shares=dict(reversed(list(shares.items()))))
            for amount in (*range(101), 99999999999, 10**11):
                with self.subTest(amount=amount, weights=weights):
                    result = allocate(amount, forward)
                    self.assertEqual(result, allocate(amount, reverse))
                    self.assertEqual(sum(result.values()), amount)
                    for user, weight in shares.items():
                        self.assertLess(
                            abs(result[user] * 10000 - amount * weight), 10000
                        )
                    if len(set(weights)) == 1:
                        base, extra = divmod(amount, len(weights))
                        self.assertEqual(
                            list(result.values()),
                            [base + (i < extra) for i in range(len(weights))],
                        )


class OrderArchitecture(TestCase):
    def test_checkout_without_optional_modules(self) -> None:
        """Start a fresh API and complete an order without media or AI modules."""
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, unittest; "
                "sys.modules.update(dict.fromkeys(('local_ai','frigate','sensors','cv2'))); "
                "unittest.main(module=None, argv=['test',"
                "'commercial.tests.test_orders.Orders.test_atomic'])",
            ],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_standalone(self) -> None:
        """Keep the order path independent from media, inference and the NVR."""
        root = Path(__file__).resolve().parents[1]
        graph: dict[str, set[str]] = {}
        paths = [*root.glob("*.py"), *root.glob("insights/*.py")]
        for path in paths:
            if path.name.endswith("benchmark.py"):
                continue
            name = ".".join(path.relative_to(root.parent).with_suffix("").parts)
            package = name.rpartition(".")[0]
            if path.stem == "__init__":
                name = package
            graph[name] = set()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
                if isinstance(node, ast.ImportFrom):
                    base = resolve_name("." * node.level + (node.module or ""), package)
                    modules = [base, *(f"{base}.{alias.name}" for alias in node.names)]
                elif isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                else:
                    continue
                for module in modules:
                    self.assertNotIn(
                        module.split(".")[0],
                        {
                            "frigate",
                            "cv2",
                            "sensors",
                            "tensorflow",
                            "torch",
                            "genai",
                            "numpy",
                            "openvino",
                        },
                        name,
                    )
                    if module == "commercial" or module.startswith("commercial."):
                        self.assertFalse(module.startswith("commercial.tests"), name)
                        graph[name].add(module)
        list(TopologicalSorter(graph).static_order())


class OrdersFixture(fixtures.SalesFixture):
    def setUp(self) -> None:
        """Add an isolated seller to the sale fixture."""
        super().setUp()
        self.seller_id = self.staff("seller", "seller")["id"]
        self.seller = self.operator("seller")
        self.draft = dict(
            items=LINES,
            currency="UYU",
            credit=dict(mode="individual", shares={self.seller_id: 10000}),
        )

    def staff(self, name: str, role: str) -> Row:
        """Provision a synthetic branch account."""
        return self.change(
            "users",
            username=name,
            password=PASSWORD,
            role=role,
            branch_id=self.branch_id,
        )

    def order(
        self,
        action: str,
        client: TestClient | None = None,
        status: int = 200,
        **fields: Any,
    ) -> Row:
        """Issue one command with fresh retry identity."""
        response = (client or self.seller).post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json={"branch_id": self.branch_id, "action": action, **fields},
        )
        self.assertEqual(response.status_code, status, response.text)
        return dict(response.json())

    def sent(self) -> Row:
        """Save and submit once."""
        item = self.order("save", draft=self.draft)
        return self.order("send", id=item["id"], version=1)


class Orders(OrdersFixture):
    def test_order_policy_scope_and_price_boundaries(self) -> None:
        """Apply the tightest cap at each step and reject stale policy snapshots."""
        owner = self.owner_session
        self.order("configure", owner, level="organization", rules={"discount": 1000})
        self.order("configure", owner, level="business", rules={"discount": 500})
        self.order("configure", owner, rules=dict(RULES, discount=800))
        self.order(
            "configure",
            owner,
            status=409,
            level="register",
            register_id=self.register,
            rules={"prices": {"A": 1}},
        )
        policy = self.order("list")["policy"]
        self.assertEqual(policy["discount"], 500)
        self.assertEqual(policy["origins"]["discount"], "business")

        def draft(amount: int) -> Row:
            return dict(self.draft, items=[dict(sku="A", quantity=2, amount=amount)])

        self.order("save", status=409, draft=draft(56999))
        self.order("save", status=409, draft=draft(60001))
        item = self.order("save", draft=draft(57000))
        sent = self.order("send", id=item["id"], version=item["version"])
        self.order(
            "configure",
            owner,
            level="register",
            register_id=self.register,
            rules={"discount": 300},
        )
        desk = dict(register_id=self.register, token=sent["token"])
        self.order("claim", self.desk, status=409, **desk)
        self.assertEqual(self.order("list")["items"][0]["state"], "sent")
        self.order(
            "configure",
            owner,
            level="register",
            register_id=self.register,
            version=1,
            rules={"discount": 900},
        )
        self.order(
            "configure", owner, level="business", version=1, rules={"discount": 600}
        )
        # The new cap would permit this amount, but the seller saw older terms.
        self.order("claim", self.desk, status=409, **desk)
        saved = self.order(
            "save", id=item["id"], version=sent["version"], draft=draft(57000)
        )
        fresh = self.order("send", id=item["id"], version=saved["version"])
        self.assertTrue(self.order("claim", self.desk, **desk)["denied"])
        desk["token"] = fresh["token"]
        self.assertEqual(self.order("claim", self.desk, **desk)["state"], "taken")

    def test_atomic(self) -> None:
        self.order("save", status=409, draft=self.draft)
        self.call("overview", 403, client=self.seller)
        self.order("list", status=403, branch_id=self.branch("Other"))
        self.order("configure", self.owner_session, rules=RULES)
        customer = self.member()
        self.manage("hold", enabled=True, reason="Synthetic freeze")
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
        self.assertTrue(receipt["held"])
        self.assertEqual(self.call("account", code=customer["code"])["pending"], 10)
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

    def test_campaign_stock(self) -> None:
        """Two competitions race for a single gift after an assisted sale."""
        from commercial.campaign_rules import Rules
        from commercial.tests.test_campaigns import edition

        self.order("configure", self.owner_session, rules=RULES)
        member = self.member()
        self.call("purchase", **PURCHASE, reference="Anonymous")

        def post(action: str, **extra: Any) -> Row:
            response = self.owner_session.post(
                ROOT + "sales/campaigns",
                json=dict(action=action, branch_id=self.branch_id, **extra),
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 200, response.text)
            return dict(response.json())

        for client in (self.seller, self.desk):
            self.assertEqual(
                client.post(
                    ROOT + "sales/campaigns",
                    json=dict(action="list", branch_id=self.branch_id),
                    headers={"Idempotency-Key": str(uuid4())},
                ).status_code,
                403,
            )
        rules = edition("gift")
        ids = []
        for _ in range(2):
            cid = post("draft", rules=rules)["id"]
            post("simulate", id=cid, version=1)
            post("approve", id=cid, version=2)
            ids.append(cid)
        sent = self.sent()
        claimed = self.order(
            "claim", self.desk, register_id=self.register, token=sent["token"]
        )
        stamp = self.order("list", self.desk, register_id=self.register)["policy"][
            "stamp"
        ]
        preview = self.call("preview", code=member["code"], amount=100000, items=LINES)
        receipt = self.call(
            "purchase",
            **PURCHASE,
            order=dict(id=sent["id"], version=claimed["version"], policy=stamp),
            code=member["code"],
            version=preview["version"],
            program_version=preview["program_version"],
            expected_points=10,
            reference="ONE",
        )
        due = Rules.model_validate(rules).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock, ThreadPoolExecutor(2) as pool:
            clock.time.return_value = due + 1
            list(pool.map(lambda cid: post("close", id=cid, version=3), ids))
        reviews = [post("review", id=cid, version=4) for cid in ids]
        self.assertEqual(sum(len(x["awards"]) for x in reviews), 1)
        self.assertEqual(sum(x["plan"]["remaining"] for x in reviews), 190)
        request = self.call("request", target=receipt["id"], **RETURN)
        self.manage("approve", target=request["id"])
        for cid in ids:
            review = post("review", id=cid, version=4)
            self.assertTrue(review["changed"])
            self.assertEqual(list(review["plan"]["scores"].values()), [100000])
            if review["awards"]:
                post(
                    "correct",
                    id=cid,
                    version=4,
                    award=review["awards"][0]["id"],
                    reason="return",
                )
        self.assertEqual(
            self.call("account", code=member["code"])["rewards"][0]["stock"], 1
        )

    def test_contention(self) -> None:
        self.order("configure", self.owner_session, rules=RULES)
        self.staff("second", "cashier")
        other = self.operator("second")
        register = self.change("registers", name="Second", branch_id=self.branch_id)[
            "id"
        ]
        self.call("open", client=other, register_id=register, opening=0)
        sent = self.sent()

        def claim(pair: tuple[TestClient, str]) -> int:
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

    def test_creator_is_not_the_credited_seller(self) -> None:
        """Keep creator, credited seller, cashier and reviewer identities separate."""
        owner = self.owner_session
        self.order("configure", owner, rules=RULES)
        colleague = self.staff("colleague", "seller")["id"]
        participant = self.operator("colleague")
        self.draft["credit"] = dict(mode="individual", shares={colleague: 10000})
        sent = self.sent()
        claimed = self.order(
            "claim", self.desk, register_id=self.register, token=sent["token"]
        )
        policy = self.order("list", self.desk, register_id=self.register)["policy"]
        receipt = self.call(
            "purchase",
            **PURCHASE,
            order=dict(
                id=sent["id"], version=claimed["version"], policy=policy["stamp"]
            ),
        )
        sale = receipt["id"]
        self.order("history", status=403, id=sale)
        self.order("dispute", participant, id=sale, version=1)
        self.order(
            "correct",
            owner,
            id=sale,
            version=2,
            reason="split",
            credit=dict(mode="shared", shares={colleague: 6000, self.seller_id: 4000}),
        )
        correction, dispute, proposal = self.order("history", owner, id=sale)["events"]
        initial = proposal["evidence"]
        self.assertEqual(initial["source"], "order")
        self.assertEqual(initial["order"], sent["id"])
        self.assertEqual(initial["creator"], self.seller_id)
        self.assertEqual(initial["cashier"], self.user["id"])
        self.assertEqual(proposal["actor"], self.user["id"])
        self.assertEqual(initial["allocated"], {colleague: PURCHASE["amount"]})
        self.assertEqual(dispute["actor"], colleague)
        self.assertEqual(dispute["evidence"]["responses"], {colleague: "dispute"})
        revised = correction["evidence"]
        self.assertEqual(revised["approver"], correction["actor"])
        self.assertNotIn(
            revised["approver"], (self.seller_id, colleague, self.user["id"])
        )
        self.assertEqual(
            revised["allocated"], {colleague: 60000, self.seller_id: 40000}
        )
        self.assertEqual(revised["responses"], {})

    def test_pos(self) -> None:
        """Credit only active mappings valid at the time of the imported sale."""
        self.order("configure", self.owner_session, rules=RULES)
        owner = self.owner_session
        since = int(time.time()) - 60
        with patch("commercial.orders.time") as clock:
            clock.time.return_value = since
            self.order("map", owner, id=self.seller_id, external="S")
            self.order("map", owner, id=self.seller_id, external="D")
        tickets = [
            dict(
                reference=ref,
                channel="cash",
                currency="UYU",
                amount=1000,
                seller=seller,
                occurred=occurred,
            )
            for ref, seller, occurred in (
                ("VALID", "S", since),
                ("UNMAPPED", "X", since),
                ("OLD", "S", since - 1),
                ("FUTURE", "S", since + 86400),
                ("UNDATED", "S", None),
                ("NOSELLER", None, since),
                ("REMAPPED", "S", since),
                ("INACTIVE", "D", since),
            )
        ]
        source = dict(
            kind="pos-v1", payload=json.dumps(dict(version="pos-v1", tickets=tickets))
        )
        state = self.delivery(
            "approve", self.delivery("preview", source=source), source=source
        )
        for ticket in tickets:
            if ticket["reference"] == "REMAPPED":
                self.order("map", owner, id=self.user["id"], external="S")
            if ticket["reference"] == "INACTIVE":
                self.change(
                    "users/" + self.seller_id,
                    active=False,
                    version=1,
                    branch_id=self.branch_id,
                    role="seller",
                )
            state = self.delivery("sync", state)
        with Database(self.config.database).transaction() as conn:
            evidence = [
                json.loads(r[0])
                for r in conn.execute("SELECT evidence FROM order_event ORDER BY rowid")
            ]
        self.assertEqual(len(evidence), len(tickets))
        self.assertEqual(evidence[0]["credit"]["mode"], "individual")
        self.assertEqual(evidence[0]["allocated"], {self.seller_id: 1000})
        self.assertEqual(evidence[0]["mapping"]["since"], since)
        for proposal in evidence[1:]:
            self.assertEqual(proposal["credit"]["mode"], "pending")
            self.assertEqual(proposal["allocated"], {})
            self.assertIsNone(proposal["mapping"])
        split = Credit(mode="shared", shares={"a" * 32: 6000, "b" * 32: 4000})
        self.assertEqual(list(allocate(100001, split).values()), [60001, 40000])

    def test_snapshot_cut_and_recovery(self) -> None:
        """Compare the independent receipt with a copy taken before checkout."""
        from commercial.db import Database

        self.order("configure", self.owner_session, rules=RULES)
        sent = self.sent()
        claimed = self.order(
            "claim", self.desk, register_id=self.register, token=sent["token"]
        )
        stamp = self.order("list", self.desk, register_id=self.register)["policy"][
            "stamp"
        ]
        old = Database(self.settings.database.with_name("before.db"))
        self.db.backup(old.path)
        key = str(uuid4())
        body = dict(
            **PURCHASE,
            order=dict(id=sent["id"], version=claimed["version"], policy=stamp),
            reference="AFTER",
        )
        receipt = self.call("purchase", uid=key, **body)
        self.db.migrate()
        self.assertEqual(self.call("purchase", uid=key, **body), receipt)
        latest = self.settings.database.with_name("after.db")
        self.db.backup(latest)
        changes = old.differences(latest)
        self.assertIn("order_event", changes)
        self.assertIn("mobile_order", changes)
        before, after = changes["sales_entry"]
        self.assertEqual(after, before + 1)
        restored = Database(self.settings.database.with_name("quarantine.db"))
        old.restore(restored.path)
        with restored.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT state FROM mobile_order").fetchone()[0], "expired"
            )
            self.assertTrue(conn.execute("SELECT 1 FROM sales_freeze").fetchone())
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT amount FROM sales_entry WHERE id=?", (receipt["id"],)
                ).fetchone()[0],
                100000,
            )

    def test_expiry_restore_and_reissue(self) -> None:
        """Invalidate stale handoffs on edit, timeout, transfer and recovery."""
        self.order("configure", self.owner_session, rules=RULES)
        sent = self.sent()
        desk: Row = dict(client=self.desk, register_id=self.register)
        with patch("commercial.orders.time.time", return_value=time.time() + 301):
            self.assertTrue(self.order("claim", token=sent["token"], **desk)["denied"])
        self.order("save", id=sent["id"], version=2, draft=self.draft)
        self.assertTrue(self.order("claim", token=sent["token"], **desk)["denied"])
        sent = self.order("send", id=sent["id"], version=3)
        self.order("claim", token=sent["token"], **desk)
        self.order("release", id=sent["id"], version=5, **desk)
        self.assertTrue(self.order("claim", token=sent["token"], **desk)["denied"])
        copy = self.settings.database.with_name("restore.db")
        self.db.restore(copy)
        restored = self.login(
            "seller", settings=self.config.model_copy(update={"database": copy})
        )
        self.assertEqual(self.order("list", restored)["items"][0]["state"], "expired")
        self.order("save", restored, 409, draft=self.draft)
        self.order("cancel", id=sent["id"], version=6)
        self.order("claim", status=409, id=sent["id"], version=7, **desk)

    def test_separation(self) -> None:
        """Match local names in another organization and deny cross-scope access."""
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            org = store.provision("Local", "owner", owner["password_hash"])
        foreign = self.login(org=org, settings=self.config)
        company = self.change("businesses", client=foreign, name="North")
        for name in ("North", "South"):
            branch = self.change(
                "branches", client=foreign, name=name, business_id=company["id"]
            )["id"]
            self.assertFalse(
                self.order("list", foreign, branch_id=branch)["policy"]["orders"]
            )
            self.order(
                "configure", self.owner_session, 403, branch_id=branch, rules=RULES
            )
        self.order("configure", self.owner_session, rules=RULES)
        self.order("list", foreign, 403)
        local = self.branch("South")
        self.assertFalse(
            self.order("list", self.owner_session, branch_id=local)["policy"]["orders"]
        )
        self.staff("other", "seller")
        other = self.operator("other")
        sent = self.sent()
        self.assertEqual(self.order("list", other)["items"], [])
        self.order("cancel", other, 403, id=sent["id"], version=2)
        self.order("claim", other, 403, register_id=self.register, token=sent["token"])
        self.order("configure", other, 403, rules=RULES)
        self.order(
            "save",
            status=409,
            draft={**self.draft, "items": [dict(sku="A", amount=1, quantity=1)]},
        )
        self.order(
            "save",
            status=422,
            draft={**self.draft, "items": [dict(sku="A", amount=1.5, quantity=1)]},
        )

    def test_unassigned_credit_and_independent_correction(self) -> None:
        """Avoid implicit cashier credit and retain the original proposal."""
        owner = self.owner_session
        self.order("configure", owner, rules=dict(attribution=True))
        for mode in ("none", "collective", "pending"):
            sale = self.call(
                "purchase", **PURCHASE, reference=mode.upper(), credit=dict(mode=mode)
            )
            history = self.order("history", owner, id=sale["id"])
            proof = history["events"][0]["evidence"]
            self.assertEqual(proof["source"], "direct")
            self.assertEqual(proof["cashier"], self.user["id"])
            self.assertEqual(proof["credit"], dict(mode=mode, shares={}))
            self.assertEqual(proof["allocated"], {})
            self.assertEqual(
                sale["id"] in self.order("list", owner)["reviews"], mode == "pending"
            )
        pending = self.order("list", owner)["reviews"][0]
        original = self.order("history", owner, id=pending)["events"][0]
        self.order(
            "correct",
            owner,
            id=pending,
            version=1,
            reason="other",
            credit=dict(mode="individual", shares={self.seller_id: 10000}),
        )
        self.assertNotIn(pending, self.order("list", owner)["reviews"])
        self.order("accept", id=pending, version=2)
        history = self.order("history", owner, id=pending)
        accepted, corrected, proposed = history["events"]
        self.assertEqual(proposed, original)
        self.assertEqual(
            corrected["evidence"]["allocated"], {self.seller_id: PURCHASE["amount"]}
        )
        self.assertEqual(corrected["evidence"]["approver"], corrected["actor"])
        self.assertEqual(accepted["evidence"]["responses"], {self.seller_id: "accept"})
        self.assertEqual(history["remaining"], PURCHASE["amount"])

    def test_shared_and_direct(self) -> None:
        """Reject invalid allocations and preserve anonymous checkout."""
        base = self.call("purchase", **PURCHASE, reference="BASE")
        self.order("history", self.owner_session, 403, id=base["id"])
        self.order("configure", self.owner_session, rules=dict(attribution=True))
        self.call(
            "purchase",
            422,
            **PURCHASE,
            credit=dict(mode="shared", shares={self.seller_id: 6000}),
        )
        split = dict(
            mode="shared", shares={self.seller_id: 6000, self.user["id"]: 4000}
        )
        sale = self.call("purchase", **PURCHASE, reference="SHARED", credit=split)
        self.assertEqual(self.order("list")["mine"], [sale["id"]])
        history = self.order("history", id=sale["id"])
        self.assertEqual(
            history["events"][0]["evidence"]["allocated"],
            {self.seller_id: 60000, self.user["id"]: 40000},
        )
        self.order("accept", id=sale["id"], version=1)
        self.order("dispute", self.desk, id=sale["id"], version=2)
        self.assertEqual(
            self.order("list", self.owner_session)["reviews"], [sale["id"]]
        )
        self.order(
            "correct",
            self.desk,
            403,
            id=sale["id"],
            version=3,
            reason="split",
            credit=split,
        )
        request = self.call("request", target=sale["id"], **RETURN)
        self.manage("approve", target=request["id"])
        self.assertEqual(self.order("history", id=sale["id"])["remaining"], 75000)

    def test_revocation_and_stale_review(self) -> None:
        """Reject checkout on changed policy, rescinded staff or a reused code."""
        self.order("configure", self.owner_session, rules=RULES)
        sent = self.sent()
        desk: Row = dict(client=self.desk, register_id=self.register)
        with patch("commercial.orders.time.time", return_value=time.time()):
            for _ in range(10):
                self.assertTrue(
                    self.order("claim", token="O-" + "0" * 16, **desk)["denied"]
                )
            self.assertTrue(self.order("claim", token=sent["token"], **desk)["denied"])
        self.order("claim", id=sent["id"], version=2, **desk)
        info = self.order("list", **desk)
        link = dict(id=sent["id"], version=3, policy=info["policy"]["stamp"])
        self.order(
            "configure",
            self.owner_session,
            level="register",
            register_id=self.register,
            rules=dict(orders=False),
        )
        self.call("purchase", 409, **PURCHASE, order=link)
        self.order("release", id=sent["id"], version=3, **desk)
        self.order(
            "configure",
            self.owner_session,
            level="register",
            register_id=self.register,
            version=1,
            rules=dict(orders=True),
        )
        self.order("claim", id=sent["id"], version=4, **desk)
        link.update(version=5, policy=self.order("list", **desk)["policy"]["stamp"])
        self.change(
            "users/" + self.seller_id,
            active=False,
            version=1,
            branch_id=self.branch_id,
            role="seller",
        )
        self.order("list", status=401)
        self.call("purchase", 409, **PURCHASE, order=link)
        self.assertEqual(self.call("overview")["shift"]["expected"], 50000)

    def test_competing_checkouts(self) -> None:
        """Two different keys and registers cannot convert the same lease twice."""
        self.order("configure", self.owner_session, rules=RULES)
        self.staff("alternate", "cashier")
        other = self.operator("alternate")
        second = self.change("registers", name="Alternate", branch_id=self.branch_id)[
            "id"
        ]
        self.call("open", client=other, register_id=second, opening=0)
        sent = self.sent()
        self.order(
            "claim", self.desk, id=sent["id"], version=2, register_id=self.register
        )
        link = dict(
            id=sent["id"],
            version=3,
            policy=self.order("list", self.desk, register_id=self.register)["policy"][
                "stamp"
            ],
        )

        def convert(pair: tuple[TestClient, str]) -> int:
            client, register = pair
            return client.post(
                ROOT + "sales/write",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(
                    **PURCHASE,
                    order=link,
                    reference="COMPETE",
                    action="purchase",
                    branch_id=self.branch_id,
                    register_id=register,
                ),
            ).status_code

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(
                list(pool.map(convert, [(self.desk, self.register), (other, second)])),
                [200, 409],
            )
        with self.db.transaction() as conn:
            self.assertEqual(
                tuple(
                    conn.execute(
                        "SELECT count(*),sum(amount) FROM sales_entry WHERE action='purchase'"
                    ).fetchone()
                ),
                (1, 100000),
            )
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM order_event WHERE action='proposal'"
                ).fetchone()[0],
                1,
            )

    def test_list_reads_without_writer_lock(self) -> None:
        """Order queue listing reads a snapshot without blocking on the writer."""
        self.order("configure", self.owner_session, rules=RULES)
        self.sent()
        with self.db.transaction(write=True):
            listed = self.order("list", self.desk, register_id=self.register)
        self.assertEqual(len(listed["items"]), 1)
