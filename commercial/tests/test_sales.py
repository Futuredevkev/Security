"""Exercise register operations through the authenticated ASGI application."""

import base64
import hashlib
import io
import json
import sqlite3
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial.db import Database
from commercial.insights.limits import Limits
from commercial.sales_verification import verify_page
from commercial.service import Service
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT, AdministrationFixture
from commercial.tests.test_customers import ENROLL

READ = {
    "overview",
    "history",
    "preview",
    "status",
    "brief",
    "report",
    "ranking",
    "requests",
    "reconcile",
    "program",
    "account",
    "export",
    "closures",
    "rights",
    "simulate",
}
TICKET: Row = dict(
    amount=25000, payments={"cash": 15000, "card": 10000}, reference="Ticket-01"
)


class SalesFixture(AdministrationFixture):
    # Only load measurements opt into retries. Tests observe the first result.
    busy_retries = 0

    def setUp(self) -> None:
        """Create one branch and two independent operators."""
        super().setUp()
        self.retries: SimpleQueue[str] = SimpleQueue()
        self.branch_id = self.branch()
        self.register = self.change("registers", branch_id=self.branch_id, name="Desk")[
            "id"
        ]
        self.config = self.settings.model_copy(
            update={"sales": True, "customers": True}
        )
        self.user = self.change(
            "users",
            username="desk",
            password=PASSWORD,
            role="cashier",
            branch_id=self.branch_id,
        )
        self.desk = self.login("desk", settings=self.config)
        self.owner_session = self.operator("owner")
        self.call("open", opening=50000)

    def operator(self, name: str) -> TestClient:
        """Share one running staff application across independent cookie jars."""
        client = TestClient(
            self.desk.app,
            base_url=self.config.origin,
            headers={"Origin": self.config.origin},
        )
        self.addCleanup(client.close)
        response = client.post(
            ROOT + "login",
            json={"organization_id": self.org, "username": name, "password": PASSWORD},
        )
        response.raise_for_status()
        client.headers["X-CSRF-Token"] = response.json()["csrf"]
        return client

    def call(
        self,
        action: str,
        expected: int = 200,
        *,
        client: TestClient | None = None,
        uid: str | None = None,
        **values: Any,
    ) -> Row:
        """Check HTTP and cache boundaries for successful and failed operations."""
        read = action in READ
        headers = {} if read else {"Idempotency-Key": uid or str(uuid4())}
        for attempt in range(self.busy_retries + 1):
            response = (client or self.desk).post(
                ROOT + "sales/" + ("read" if read else "write"),
                json={
                    "branch_id": self.branch_id,
                    "register_id": self.register,
                    "action": action,
                    **values,
                },
                headers=headers,
            )
            if response.status_code != 503 or attempt == self.busy_retries:
                break
            self.retries.put(action)
            time.sleep(0.1 * 2**attempt)
        self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        return dict(response.json())

    def manage(self, action: str, expected: int = 200, **values: Any) -> Row:
        """Use the independent owner session."""
        return self.call(action, expected, client=self.owner_session, **values)

    def member(self) -> Row:
        """Set up a consenting synthetic membership."""
        self.manage(
            "publish",
            config={
                "unit": 10000,
                "rewards": [
                    {
                        "id": "gift",
                        "name": "Gift",
                        "kind": "product",
                        "cost": 2,
                        "stock": 1,
                    }
                ],
            },
            version=0,
        )
        response = self.owner_session.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(action="enroll", branch_id=self.branch_id, **ENROLL),
        )
        data = dict(response.json())
        self.call("join", code=data["code"], consent=True, segmentation=True)
        return data

    def delivery(
        self,
        action: str,
        state: Row | None = None,
        expected: int = 200,
        owner: bool = False,
        **values: Any,
    ) -> Row:
        """Exercise the simulated inbox through staff authentication."""
        response = (self.owner_session if owner else self.desk).post(
            ROOT + "sales/import",
            json=dict(
                dict(
                    action=action,
                    branch_id=self.branch_id,
                    register_id=self.register,
                    revision=(state or {}).get("revision", 0),
                    token=(state or {}).get("token", ""),
                ),
                **values,
            ),
        )
        self.assertEqual(response.status_code, expected, response.text)
        return dict(response.json())


class Sales(SalesFixture):
    def test_import_recovery(self) -> None:
        source = dict(
            kind="csv",
            payload="currency,reference,channel,amount\nUYU,a,cash,150\nUYU,b,card,350",
        )
        preview = self.delivery("preview", source=source)
        self.delivery(
            "approve",
            preview,
            409,
            source=dict(source, payload=source["payload"].replace("150", "151")),
        )
        batch = self.delivery("approve", preview, source=source)
        self.assertEqual(batch, self.delivery("approve", preview, source=source))
        self.change(
            "users",
            username="backup",
            password=PASSWORD,
            role="cashier",
            branch_id=self.branch_id,
        )
        other = self.operator("backup")
        for action in ("status", "sync"):
            response = other.post(
                ROOT + "sales/import",
                json=dict(
                    action=action,
                    branch_id=self.branch_id,
                    register_id=self.register,
                    token=batch["token"],
                ),
            )
            self.assertEqual(response.status_code, 403)
        self.call("close", 409, declared=50000)
        for _ in range(3):
            batch = self.delivery("offline", batch)
        self.assertEqual(batch["status"], "paused")
        self.delivery("sync", batch, 409)
        batch = self.delivery("retry", batch)
        first = self.delivery("sync", batch)
        self.assertEqual(first, self.delivery("sync", batch))
        self.assertEqual(first["posted"], 1)
        done = self.delivery("sync", self.delivery("status"))
        self.assertEqual(
            (done["status"], done["amount"], done["rows"]), ("complete", 500, [])
        )
        self.assertEqual(self.call("overview")["shift"]["expected"], 50150)
        self.delivery("status", expected=403, branch_id=self.branch("Elsewhere"))
        self.call("purchase", 409, amount=150, payments={"cash": 150}, reference="A")

    def test_import_review(self) -> None:
        source = dict(
            kind="ocr",
            payload="reference=Ticket-01\namount=25000\nchannel=card\ncurrency=UYU",
        )
        preview = self.delivery("preview", source=source)
        self.assertFalse(self.delivery("status"))
        batch = self.delivery("approve", preview, source=source)
        self.call("purchase", **TICKET)
        conflict = self.delivery("sync", batch)
        self.assertEqual(conflict["status"], "conflict")
        self.delivery("resolve", conflict, 403)
        self.assertEqual(
            self.delivery("resolve", conflict, owner=True)["status"], "excluded"
        )
        ticket = dict(
            reference="ticket-01", amount=25000, channel="cash", currency="UYU"
        )
        provider = dict(
            kind="pos-v1", payload=json.dumps(dict(version="pos-v1", tickets=[ticket]))
        )
        duplicate = self.delivery("preview", source=provider)
        self.assertEqual(duplicate["errors"], [1])
        self.delivery("approve", duplicate, 409, source=provider)
        for kind, payload in [
            ("xlsx", "AAAA"),
            ("csv", "x,y"),
            ("ocr", "reference=x"),
            ("pos-v1", "{}"),
        ]:
            self.delivery(
                "preview", expected=422, source=dict(kind=kind, payload=payload)
            )

    def test_import_sheet(self) -> None:
        for formula in ["", "<f>1</f>"]:
            data = io.BytesIO()
            rows = ""
            for n, values in enumerate(
                [
                    ["reference", "amount", "channel", "currency"],
                    ["x", "1", "cash", "UYU"],
                ],
                1,
            ):
                rows += (
                    "<row>"
                    + "".join(
                        f'<c r="{col}{n}" t="inlineStr">{formula}<is><t>{value}</t></is></c>'
                        for col, value in zip("ABCD", values)
                    )
                    + "</row>"
                )
            with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as book:
                book.writestr(
                    "xl/worksheets/sheet1.xml",
                    f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{rows}</sheetData></worksheet>',
                )
            result = self.delivery(
                "preview",
                expected=422 if formula else 200,
                source=dict(
                    kind="xlsx", payload=base64.b64encode(data.getvalue()).decode()
                ),
            )
            if not formula:
                self.assertEqual(result["total"], 1)

    def test_exact_amounts_shift_and_report(self) -> None:
        """Exercise strict amounts, tender totals, duplicate receipts and shift cash."""
        self.call("open", 409, opening=0)
        for value in (-1, 0, 1.5, True, "1", 10**12):
            self.call("purchase", 422, amount=value, payments={"cash": value})
        self.call("purchase", 422, amount=20, payments={"cash": 10})
        self.call(
            "purchase", 422, **TICKET, items=[dict(sku="A", quantity=1, amount=100)]
        )
        self.call("purchase", **TICKET, items=[dict(sku="A", quantity=1, amount=25000)])
        self.call("purchase", 409, **TICKET)
        self.call("cash", amount=-1000, reason="Deposit")
        self.call("cash", 409, amount=-65000, reason="Overspend")
        self.assertEqual(self.call("overview")["shift"]["expected"], 64000)
        self.call("close", 422, declared=0)
        self.assertEqual(
            self.call("close", declared=63999, reason="Count")["difference"], -1
        )
        self.call("purchase", 409, **TICKET)
        summary = self.manage("report")
        self.assertEqual(
            (summary["gross"], summary["average"], summary["tickets"]),
            (25000, 25000, 1),
        )
        self.assertIsNone(summary["entries"])
        history = self.call("history")["items"]
        self.assertEqual(history[0]["expected"], 64000)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_independent_tender_ledger(self) -> None:
        """Reconcile split tenders across a closed shift without production math."""
        sales = [(12001, 4999), (199, 30001), (4500, 1)]
        refunds = [(1, 0), (0, 10001), (4499, 1)]
        receipts = []
        for index, (cash, card) in enumerate(sales):
            ticket: Row = dict(
                amount=cash + card,
                payments={"cash": cash, "card": card},
                reference=f"Ledger-{index}",
            )
            key = str(uuid4())
            receipt = self.call("purchase", uid=key, **ticket)["id"]
            self.assertEqual(self.call("purchase", uid=key, **ticket)["id"], receipt)
            receipts.append(receipt)

        first_close = 50000 + sum(cash for cash, _ in sales)
        self.assertEqual(self.call("close", declared=first_close)["difference"], 0)
        self.call("open", opening=10000)
        for receipt, (cash, card) in zip(receipts, refunds, strict=True):
            tender = {k: v for k, v in (("cash", cash), ("card", card)) if v}
            request = self.call(
                "request",
                kind="refund",
                target=receipt,
                payments=tender,
                amount=cash + card,
                reason="Returned after close",
            )
            key = str(uuid4())
            for _ in range(2):
                self.manage("approve", uid=key, target=request["id"])

        gross = sum(map(sum, sales))
        returned = sum(map(sum, refunds))
        report = self.manage("report")
        self.assertEqual(
            (report["tickets"], report["gross"], report["refunds"], report["net"]),
            (3, gross, returned, gross - returned),
        )
        second_close = 10000 - sum(cash for cash, _ in refunds)
        self.assertEqual(self.call("close", declared=second_close)["difference"], 0)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_duplicate_and_recovery(self) -> None:
        """Retry one key concurrently and again after a grant change."""
        key = str(uuid4())
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(
                pool.map(lambda _: self.call("purchase", uid=key, **TICKET), range(100))
            )
        self.assertEqual(len({row["id"] for row in results}), 1)
        self.call("purchase", 409, uid=key, amount=100, payments={"cash": 100})
        self.assertEqual(self.call("status", key=key)["id"], results[0]["id"])
        self.change(
            "users/" + self.user["id"],
            version=1,
            active=True,
            role="cashier",
            branch_id=self.branch_id,
        )
        self.call("purchase", 401, uid=key, **TICKET)
        self.desk = self.login("desk", settings=self.config)
        with patch("commercial.sales.time", autospec=True) as clock:
            clock.time.return_value = int(time.time()) + 172800
            self.assertEqual(self.call("purchase", uid=key, **TICKET), results[0])
        self.assertEqual(self.manage("report")["tickets"], 1)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_retry_after_writer_saturation(self) -> None:
        """Hold a separate writer through the deadline, then retry one key."""
        key = str(uuid4())
        with self.db.transaction(write=True):
            self.call("purchase", 503, uid=key, **TICKET)
        self.assertEqual(self.manage("report")["tickets"], 0)
        receipt = self.call("purchase", uid=key, **TICKET)
        self.assertEqual(self.call("purchase", uid=key, **TICKET), receipt)
        self.assertEqual(self.manage("report")["tickets"], 1)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_purchase_process_loss(self) -> None:
        """Retry the same award after process loss on either side of commit."""
        code = self.member()["code"]
        quote = self.call("preview", amount=TICKET["amount"], code=code)
        payload: Row = dict(
            **TICKET,
            code=code,
            version=quote["version"],
            program_version=quote["program_version"],
            expected_points=quote["points"],
        )
        key = str(uuid4())
        child = """
import json
import os
import sys
from commercial.models import Settings
from commercial.sales import write
from commercial.sales_inputs import Purchase
from commercial.service import Service, Session
from commercial.store import Store

data = json.load(sys.stdin)
service = Service(Settings.model_validate_json(json.dumps(data["settings"])))
if data["interrupt"]:
    Store.audit = lambda *args, **kwargs: os._exit(37)
write(service, Session(**data["session"]), Purchase(**data["body"]), data["key"])
os._exit(38)
"""
        for interrupt, expected in ((True, 37), (False, 38)):
            data = dict(
                settings={
                    **self.config.model_dump(mode="json"),
                    "secret": self.config.secret.get_secret_value(),
                },
                session=dict(
                    token=self.desk.cookies["__Host-commercial"],
                    csrf=self.desk.headers["X-CSRF-Token"],
                ),
                body=dict(
                    action="purchase",
                    branch_id=self.branch_id,
                    register_id=self.register,
                    **payload,
                ),
                key=key,
                interrupt=interrupt,
            )
            process = subprocess.run(
                [sys.executable, "-c", child],
                input=json.dumps(data).encode(),
                timeout=45,
            )
            self.assertEqual(process.returncode, expected)
            self.assertEqual(self.manage("report")["tickets"], int(not interrupt))
        recovered = self.call("purchase", uid=key, **payload)
        self.assertEqual(self.call("status", key=key)["id"], recovered["id"])
        self.assertEqual(self.manage("report")["tickets"], 1)
        self.assertEqual(self.call("account", code=code)["available"], 2)
        self.assertEqual(self.call("overview")["shift"]["expected"], 65000)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_rollback_and_suspected_duplicate(self) -> None:
        """Roll back on audit failure and require unreferenced duplicate confirmation."""
        with patch.object(
            Store, "audit", side_effect=sqlite3.OperationalError("disk full")
        ):
            self.call("purchase", 503, **TICKET)
        self.assertEqual(self.manage("report")["tickets"], 0)
        self.assertEqual(self.call("overview")["shift"]["expected"], 50000)
        self.call("purchase", amount=12, payments={"card": 12})
        self.assertEqual(
            self.call("purchase", 409, amount=12, payments={"card": 12})["detail"],
            "possible_duplicate",
        )
        self.call("purchase", amount=12, payments={"card": 12}, acknowledge=True)
        self.assertEqual(self.manage("report")["tickets"], 2)

    def test_scope_and_feature_flags(self) -> None:
        """Deny disabled and out-of-scope operations."""
        self.call("overview", 403, client=self.client)
        self.call("report", 403)
        self.call("export", 403)
        self.call("ranking", 403)
        self.call("assign", 403, enabled=True, target=self.user["id"])
        other = self.branch("Remote")
        self.call("history", 403, branch_id=other)
        self.manage("overview", 403, branch_id=other)
        self.manage("purchase", 403, **TICKET)
        self.manage("assign", target=self.identity["id"], enabled=True)
        self.manage("purchase", 403, **TICKET)
        self.call("overview", 403, register_id=None)
        self.call("overview", 422, organization_id=self.org)
        self.manage("report", 422, end="2026-02-31")

    def test_foreign_owner_cannot_recover_or_replay_sales(self) -> None:
        """A valid owner session from another organization cannot use a known key."""
        key = str(uuid4())
        receipt = self.call("purchase", uid=key, **TICKET)
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            other = store.provision("Local", "owner", owner["password_hash"])
        foreign = self.login(org=other, settings=self.config)
        self.call("status", 404, key=key, client=foreign)
        self.call("purchase", 404, uid=key, client=foreign, **TICKET)
        for action in ("brief", "report", "ranking", "export", "history"):
            self.call(action, 404, client=foreign)
        self.assertEqual(self.call("status", key=key)["id"], receipt["id"])
        self.assertEqual(self.manage("report")["tickets"], 1)

    def test_brief(self) -> None:
        """Bound comparisons, exclude foreign sources and reproduce the audit reference."""
        self.call("brief", 403)
        self.manage("brief", 422, days=367)
        self.manage("brief", 422, end="2099-01-01")
        self.manage("brief", 422, sql="SELECT 1")
        period: Row = dict(days=1, end="2020-02-29")
        empty = self.manage("brief", **period)
        self.assertIsNone(empty["delta"])
        with self.db.transaction(write=True) as conn:
            conn.executemany(
                "INSERT INTO sales_day VALUES(?,?,?,?,?,?,1,0,?,1)",
                [
                    (
                        self.org,
                        self.branch_id,
                        empty["currency"],
                        day,
                        1000,
                        refund,
                        1000 - refund,
                    )
                    for day, refund in [("2020-02-28", 0), ("2020-02-29", 100)]
                ],
            )
        self.member()
        with self.db.transaction(write=True) as conn:
            conn.execute("""INSERT INTO sales_cohort
                SELECT d.organization_id,d.branch_id,d.currency,d.day,l.member_id,1,d.remaining
                FROM sales_day d JOIN loyalty_link l USING(organization_id,branch_id)""")
        result = self.manage("brief", **period)
        self.assertEqual(
            result["cohort"], dict(previous_buyers=1, buyers=1, retained=1)
        )
        self.assertEqual(result, self.manage("brief", **period))
        self.assertEqual(result["delta"], -100)
        self.assertEqual(result["advice"], "refunds")
        self.assertEqual(result["current"]["average"], 900)
        self.assertNotEqual(empty["digest"], result["digest"])
        payload = {k: v for k, v in result.items() if k != "digest"}
        self.assertEqual(
            result["digest"],
            hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
        )
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM audit WHERE action='sales.brief' AND resource_id=?",
                    (result["digest"],),
                ).fetchone()[0],
                2,
            )

    def test_team(self) -> None:
        """Exercise opt-in, explicit attribution, returns and independent appeal."""
        scope = dict(branch_id=self.branch_id, register_id=self.register)
        shift = self.call("overview")["shift"]["id"]

        def run(
            client: TestClient,
            action: str = "",
            expected: int = 200,
            token: str = "",
            **data: Any,
        ) -> Row:
            payload: Row = {**scope, **data}
            if action:
                payload.update(action=action, shift=shift)
            reply = client.post(
                ROOT + "team/" + ("write" if action else "read"),
                json=payload,
                headers={"Idempotency-Key": token or str(uuid4())},
            )
            self.assertEqual(reply.status_code, expected, reply.text)
            return dict(reply.json())

        run(self.desk, expected=403)
        for name, role in [("lead", "manager"), ("other", "cashier")]:
            self.change(
                "users",
                username=name,
                password=PASSWORD,
                role=role,
                branch_id=self.branch_id,
            )
        config = self.config.model_copy(update={"team": True})
        lead, worker, other, owner = [
            self.login(name, settings=config)
            for name in ("lead", "desk", "other", "owner")
        ]
        self.assertEqual(run(lead)["current"]["id"], shift)
        self.assertIsNone(run(other)["current"])
        run(worker, expected=403, branch_id=uuid4().hex)
        run(owner, "offer", 403, rate=1, hours=1)
        run(lead, "offer", 422, rate=6, hours=1)
        key = str(uuid4())
        for _ in range(2):
            run(lead, "offer", token=key, rate=1, hours=1)
        run(lead, "offer", 409, token=key, rate=2, hours=1)
        self.assertFalse(run(other)["items"])
        run(other, "accept", 404)
        early = self.call("purchase", **TICKET)["id"]
        run(worker, "accept")
        run(worker, "claim", 409, sale=early)
        sale = self.call(
            "purchase", amount=5000, payments={"cash": 5000}, reference="Later"
        )["id"]
        run(worker, "claim", sale=sale)
        run(worker, "claim", 409, sale=sale)

        def goal() -> Row:
            return dict(run(worker)["items"][0])

        copy = self.settings.database.with_name("team-restore.db")
        self.db.restore(copy)
        with Database(copy).transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT revoked FROM team_goal").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute("SELECT count(*) FROM team_event").fetchone()[0], 3
            )
        self.assertFalse(goal()["star"])
        run(worker, "appeal", 409, reason="returns")
        self.call("close", declared=70000)
        self.assertTrue(goal()["star"])
        self.call("open", opening=50000)
        request = self.call(
            "request",
            kind="refund",
            target=sale,
            amount=100,
            reason="Return",
            payments={"cash": 100},
        )
        self.manage("approve", target=request["id"])
        self.assertFalse(goal()["star"])
        self.assertEqual(goal()["count"], 0)
        run(worker, "appeal", reason="returns")
        run(lead, "grant", 403, reason="exception")
        run(owner, "grant", reason="exception")
        run(owner, "uphold", 409, reason="verified")
        self.assertTrue(goal()["star"])
        self.assertEqual(len(goal()["events"]), 5)

    def test_returns_and_separation(self) -> None:
        """Check review separation, balances and tender limits."""
        sale = self.call("purchase", **TICKET)
        change: Row = dict(
            kind="refund",
            target=sale["id"],
            amount=10000,
            reason="Return",
            payments={"cash": 10000},
        )
        requests = [self.call("request", **change)["id"] for _ in range(2)]
        requests.append(
            self.call("request", **{**change, "payments": {"card": 10000}})["id"]
        )
        self.call("approve", 403, target=requests[0])
        self.assertEqual(len(self.manage("requests")["items"]), 3)
        self.manage("approve", target=requests[0])
        self.manage("approve", 409, target=requests[0])
        self.call(
            "request", 409, kind="void", target=sale["id"], amount=0, reason="Cancel"
        )
        self.manage("approve", 409, target=requests[1])
        self.manage("approve", target=requests[2])
        self.manage("reject", target=requests[1])
        self.assertEqual(self.manage("requests")["items"], [])
        r = self.manage("report")
        self.assertEqual((r["refunds"], r["net"], r["average"]), (20000, 5000, 5000))
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_synthetic_match_cannot_authorize_redemption(self) -> None:
        """Keep actual reward authorization independent of positive simulations."""
        self.config.synthetic_assistance = True
        self.assertTrue(self.desk.get(ROOT + "me").json()["synthetic_assistance"])
        member = self.member()
        code = member["code"]
        quote = self.call("preview", amount=TICKET["amount"], code=code)
        self.call(
            "purchase",
            **TICKET,
            code=code,
            version=quote["version"],
            program_version=quote["program_version"],
            expected_points=quote["points"],
        )
        self.change(
            "users",
            username="supervisor",
            password=PASSWORD,
            role="manager",
            branch_id=self.branch_id,
        )
        manager = self.operator("supervisor")
        for action, version, fields, outcome in (
            (
                "simulate_enroll",
                1,
                dict(consent=True, notice="simulation-v1"),
                "enrolled",
            ),
            ("simulate_check", 2, dict(voluntary=True, scenario="clear"), "match"),
        ):
            response = manager.post(
                ROOT + "assistance",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(
                    branch_id=self.branch_id,
                    id=member["id"],
                    code=code,
                    action=action,
                    version=version,
                    **fields,
                ),
            )
            self.assertEqual(response.json(), {"simulation": outcome})
        redemption = dict(
            code=code,
            reward_id="gift",
            version=self.call("account", code=code)["version"],
            program_version=1,
        )
        self.call("redeem", 422, authorization="match", **redemption)
        self.call("redeem", 403, authorization=code, **redemption)
        self.assertEqual(self.call("account", code=code)["available"], 2)
        proof = self.manage("physical", customer_id=member["id"])["code"]
        self.call("redeem", authorization=proof, **redemption)
        self.assertEqual(self.call("account", code=code)["available"], 0)

    def test_membership_and_redemption_debt(self) -> None:
        """Require an independent proof and retain debt when reversing a spent sale."""
        member = self.member()
        code = member["code"]
        quote = self.call("preview", amount=TICKET["amount"], code=code)
        self.assertEqual(quote["points"], 2)
        payload: Row = dict(
            **TICKET,
            code=code,
            version=quote["version"],
            program_version=quote["program_version"],
            expected_points=quote["points"],
        )
        sale = self.call("purchase", **payload)
        self.assertEqual(sale["points"], 2)
        ranked = self.manage("ranking")["items"][0]
        self.assertEqual(ranked["spend"], 25000)
        self.assertNotIn("subject", ranked)
        self.assertNotIn("member_id", ranked)
        self.assertEqual(self.manage("report")["buyers"], 1)
        brief = self.manage("brief")
        self.assertEqual(brief["cohort"]["buyers"], 1)
        with patch("commercial.intelligence._MAX_ROWS", 0):
            self.manage("brief", 422)
        self.assertNotIn(code, json.dumps(brief))
        self.assertNotIn(member["id"], json.dumps(brief))
        version = self.call("account", code=code)["version"]
        self.call(
            "redeem",
            403,
            code=code,
            reward_id="gift",
            version=version,
            program_version=1,
            authorization=code,
        )
        proof = self.manage("physical", customer_id=member["id"])["code"]
        self.call(
            "redeem",
            code=code,
            reward_id="gift",
            version=version,
            program_version=1,
            authorization=proof,
        )
        self.assertEqual(self.call("account", code=code)["available"], 0)
        self.assertEqual(self.manage("report")["redeemed"], 2)
        request = self.call(
            "request", kind="void", amount=0, target=sale["id"], reason="Cancelled"
        )
        self.manage("approve", target=request["id"])
        self.assertEqual(self.call("account", code=code)["debt"], 2)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)
        with self.db.transaction() as conn:
            dump = "".join(conn.iterdump())
        self.assertNotIn(proof, dump)
        self.assertNotIn(code, dump)

    def test_ranking_release_rechecks_the_complete_page_once(self) -> None:
        """Preserve order and recheck every grant before stripping internal IDs."""
        from commercial.sales_benchmark import _seed
        from commercial.sales_reports import release_ranking
        from commercial.service import Refusal

        self.member()
        _seed(self, 1, 51)
        scope = self.org, self.branch_id

        def page() -> Row:
            return {
                "items": [
                    dict(subject=f"{i:032x}", member_id=f"{i:032x}", name=f"Member {i}")
                    for i in range(50, 0, -1)
                ]
            }

        with self.db.transaction(write=True) as conn:
            release_ranking(conn, scope, {"items": []})
            stale = page()
            stale["items"][-1]["name"] = "Previous name"
            with self.assertRaises(Refusal):
                release_ranking(conn, scope, stale)
            wrong = page()
            wrong["items"][0]["member_id"] = wrong["items"][1]["member_id"]
            with self.assertRaises(Refusal):
                release_ranking(conn, scope, wrong)
            with self.assertRaises(Refusal):
                release_ranking(conn, (self.org, "b" * 32), page())
            result = page()
            statements: list[str] = []
            conn.set_trace_callback(statements.append)
            try:
                release_ranking(conn, scope, result)
            finally:
                conn.set_trace_callback(None)
            self.assertEqual(
                result["items"], [{"name": f"Member {i}"} for i in range(50, 0, -1)]
            )
            conn.execute(
                "UPDATE loyalty_link SET segmentation=0 WHERE member_id=?",
                (f"{24:032x}",),
            )
            with self.assertRaises(Refusal):
                release_ranking(conn, scope, page())
            self.assertEqual(len(statements), 1)

    def test_ranking_expired_lots_and_tied_pages(self) -> None:
        """Page by stable identity and subtract only the matching expired lots."""
        from commercial.sales_benchmark import _seed

        self.member()
        _seed(self, 1, 53)
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE loyalty_lot SET expires=1 WHERE member_id=?", (f"{1:032x}",)
            )
        first = self.manage("ranking")
        self.assertEqual(first["next"], 50)
        self.assertEqual(first["items"][0]["balance"], 0)
        self.assertEqual(first["items"][1]["balance"], 10)
        second = self.manage("ranking", offset=first["next"], min_visits=1)
        self.assertEqual(
            [item["name"] for item in second["items"]], ["Member 51", "Member 52"]
        )
        self.assertIsNone(second["next"])
        self.assertEqual(
            self.manage("ranking", sort="near")["items"][0]["name"], "Member 1"
        )
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "INSERT INTO portal_request VALUES(?,?,?,1)",
                (f"{1:032x}", self.org, self.branch_id),
            )
        page = self.manage("ranking")
        self.assertEqual(
            [r["name"] for r in page["items"]], [f"Member {i}" for i in range(2, 52)]
        )
        self.assertEqual(page["next"], 50)
        self.assertEqual(
            self.manage("ranking", offset=50)["items"][0]["name"], "Member 52"
        )

    def test_subject_and_erasure(self) -> None:
        """Separate personal rights history from retained economic records."""
        member = self.member()
        key = member["id"]
        self.call("rights", 403, customer_id=key)
        preview = self.call("preview", amount=TICKET["amount"], code=member["code"])
        self.call(
            "purchase",
            **TICKET,
            code=member["code"],
            version=preview["version"],
            program_version=1,
            expected_points=2,
        )
        for sort in ("spend", "average", "new", "tickets", "frequency", "recent"):
            self.assertEqual(
                self.manage("ranking", sort=sort)["items"][0]["average"], 25000
            )
        self.assertEqual(self.manage("ranking", sort="repeat")["items"], [])
        self.assertEqual(self.manage("ranking", min_age=3)["items"], [])
        for version, action in enumerate(("close", "erase"), start=1):
            response = self.owner_session.post(
                ROOT + "customers/write",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(
                    action=action, id=key, branch_id=self.branch_id, version=version
                ),
            )
            self.assertEqual(response.status_code, 200, response.text)
            if action == "close":
                self.assertEqual(self.manage("brief")["cohort"]["buyers"], 0)
                items = self.manage("rights", customer_id=key)["items"]
                self.assertEqual(items[0]["action"], "close")
                self.assertTrue(any(item.get("amount") == 25000 for item in items))
                self.assertNotIn(member["code"], str(items))
                self.assertEqual(self.manage("ranking")["items"], [])
        self.manage("rights", 404, customer_id=key)
        self.assertEqual(self.manage("report")["net"], 25000)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

    def test_aggregate_coverage(self) -> None:
        """Reject incomplete or calibration data for aggregate conversion."""
        installation = self.change(
            "installations", name="Synthetic", branch_id=self.branch_id
        )["id"]
        self.owner_session = self.login(
            settings=self.config.model_copy(update={"insights": Limits()})
        )
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """INSERT INTO access_revision VALUES(?,?,'door',1,'source','camera','out','in','Door',1,0,0,1)""",
                (self.org, installation),
            )
            conn.executemany(
                """INSERT INTO flow_bucket(organization_id,installation_id,access_id,version,ts,entries)
            VALUES(?,?,'door',1,?,1)""",
                ((self.org, installation, 1735700400 + i * 300) for i in range(288)),
            )
        period: Row = dict(end="2025-01-01", days=1)
        self.assertEqual(self.manage("report", **period)["entries"], 288)
        original = self.manage("report", **period)
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """UPDATE flow_bucket SET entries=0,samples=10,dwell_seconds=300
                WHERE ts=1735700400"""
            )
        partial = self.manage("report", **period)
        self.assertIsNone(partial["entries"])
        for key in ("gross", "net", "refunds"):
            self.assertEqual(partial[key], original[key])
        with self.db.transaction(write=True) as conn:
            conn.execute("UPDATE flow_bucket SET exits=1 WHERE ts=1735700400")
        self.assertEqual(self.manage("report", **period)["entries"], 287)
        with self.db.transaction(write=True) as conn:
            conn.execute("UPDATE flow_bucket SET gaps=1 WHERE ts=1735700400")
        self.assertIsNone(self.manage("report", **period)["entries"])
        with self.db.transaction(write=True) as conn:
            conn.execute("UPDATE flow_bucket SET gaps=0")
            conn.execute("UPDATE access_revision SET calibration=1")
        self.assertIsNone(self.manage("report", **period)["entries"])

    def test_post_commit_verification(self) -> None:
        """Recover unacknowledged work and freeze on a corrupt receipt."""
        service = Service(self.config)
        with patch("commercial.sales_verification.verify_page", return_value=0):
            self.call("purchase", **TICKET)
            self.assertGreater(verify_page(service), 0)
            self.assertEqual(verify_page(service), 0)
            self.call("purchase", amount=1, payments={"card": 1})
            with patch("commercial.sales_verification.json") as decoder:
                decoder.loads.return_value = {}
                self.assertEqual(verify_page(service), 1)
            self.assertEqual(verify_page(service), 0)
            self.assertTrue(self.call("overview")["frozen"])
            self.call("purchase", 409, amount=42, payments={"card": 42})

    def test_pilot_shift_snapshot_boundary(self) -> None:
        """Keep a recovered shift frozen when a later receipt is missing."""
        key = str(uuid4())
        sale = self.call("purchase", uid=key, **TICKET)
        self.assertEqual(self.call("status", key=key)["id"], sale["id"])
        self.assertEqual(self.call("purchase", uid=key, **TICKET), sale)
        request = self.call(
            "request",
            kind="refund",
            target=sale["id"],
            amount=5000,
            reason="Partial return",
            payments={"cash": 5000},
        )["id"]
        self.call("approve", 403, target=request)
        self.manage("approve", target=request)
        snapshot = self.settings.database.with_name("midshift.db")
        self.db.backup(snapshot)
        self.call(
            "purchase",
            amount=12550,
            payments={"cash": 12550},
            reference="Ticket-02",
        )
        self.assertEqual(self.call("overview")["shift"]["expected"], 72550)
        self.assertEqual(self.call("close", declared=72550)["difference"], 0)
        final = self.manage("report")
        self.assertEqual(
            [final[k] for k in ("tickets", "gross", "refunds", "net")],
            [2, 37550, 5000, 32550],
        )
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)

        restored = snapshot.with_name("isolated.db")
        Database(snapshot).restore(restored)
        settings = self.config.model_copy(update={"database": restored})
        self.owner_session = self.login(settings=settings)
        self.desk = self.login("desk", settings=settings)
        recovered = self.manage("report")
        self.assertEqual(recovered["tickets"], 1)
        self.assertEqual(final["net"] - recovered["net"], 12550)
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)
        self.assertTrue(self.call("overview")["frozen"])
        self.call("purchase", 409, amount=12550, payments={"cash": 12550})

    def test_restore_freeze(self) -> None:
        """Require post-restore reconciliation and refuse unresolved mismatches."""
        self.call("purchase", **TICKET)
        copy = self.settings.database.with_name("restored.db")
        self.db.restore(copy)
        settings = self.config.model_copy(update={"database": copy})
        self.owner_session = self.login(settings=settings)
        self.desk = self.login("desk", settings=settings)
        self.assertTrue(self.call("overview")["frozen"])
        self.call("purchase", 409, **TICKET)
        self.manage("resume", 409, reason="Verification")
        self.assertEqual(self.manage("reconcile")["mismatches"], 0)
        self.manage("resume", reason="Checked independent record")
        with Database(copy).transaction(write=True) as conn:
            conn.execute("UPDATE sales_shift SET expected=0")
        self.assertTrue(self.manage("reconcile")["frozen"])
        self.manage("resume", 409, reason="Unresolved")
