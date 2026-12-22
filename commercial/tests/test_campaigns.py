"""Authenticated customer incentives on disposable commercial stores."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from commercial.campaign_rules import Rules, allocate
from commercial.db import Database
from commercial.loyalty import Loyalty
from commercial.store import Row, Store
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_portal import PortalFixture


def edition(reward: str = "tea") -> Row:
    """Use today's local business date."""
    today = datetime.now(ZoneInfo("America/Montevideo")).date().isoformat()
    return dict(
        name="Club challenge",
        start=today,
        end=today,
        metric="spend",
        visible=True,
        budget=100,
        grace=0,
        prizes=[dict(reward=reward, kind="top", threshold=n, cost=10) for n in (3, 10)],
    )


def command(
    lab: PortalFixture,
    action: str,
    status: int = 200,
    client: TestClient | None = None,
    **values: Any,
) -> Row:
    """Post through the independent staff origin."""
    response = (client or lab.staff).post(
        ROOT + "sales/campaigns",
        json={"branch_id": lab.branch_id, "action": action, **values},
        headers={"Idempotency-Key": str(uuid4())},
    )
    lab.assertEqual(response.status_code, status, response.text)
    return dict(response.json())


def launch(lab: PortalFixture, **options: Any) -> str:
    """Publish only after simulating a tie."""
    cid = str(command(lab, "draft", rules={**edition(), **options})["id"])
    plan = command(lab, "simulate", id=cid, version=1, fixture=[4, 3, 2, 2, 1])[
        "fixture"
    ]
    lab.assertEqual(plan["remaining"], 50)
    command(lab, "approve", id=cid, version=2)
    return cid


class Campaigns(PortalFixture):
    def test_scope_ramps(self) -> None:
        """Scale branches then editions without reusing a foreign scope."""
        self.prepare()
        branches = [self.branch_id]
        editions: set[str] = set()
        for axis in ("branches", "campaigns"):
            for count in (1, 4, 16):
                if axis == "branches":
                    while len(branches) < count:
                        branches.append(self.branch(f"Store {len(branches)}"))
                else:
                    while len(editions) < count:
                        editions.add(command(self, "draft", rules=edition())["id"])
                start = time.perf_counter()
                for i in range(16):
                    branch = (
                        branches[i % count] if axis == "branches" else self.branch_id
                    )
                    rows = command(self, "list", branch_id=branch)["items"]
                    self.assertEqual({row["id"] for row in rows}, editions)
                print(
                    "Scope mean ms",
                    axis,
                    count,
                    round((time.perf_counter() - start) * 1000 / 16, 2),
                )
        self.assertFalse(command(self, "list", branch_id=branches[-1])["items"])

    def test_limits(self) -> None:
        """A tie at third cannot consume one unit or skip to fourth."""
        rules = Rules.model_validate(edition())
        values = dict(a=8, b=6, c=5, d=5, e=1)
        result = allocate(rules, values, {"tea": 3})
        self.assertEqual(result["awards"], {"a": [0], "b": [0]})
        self.assertEqual(result["stock"], {"tea": 1})
        rules.budget = 40
        result = allocate(rules, values, {"tea": 10})
        self.assertEqual(result["remaining"], 0)
        self.assertEqual(result["awards"], {"a": [0], "b": [0], "c": [0], "d": [0]})

    def test_parent_restriction(self) -> None:
        """A branch cannot bypass an organization ban."""
        self.prepare()
        command(
            self, "restrict", level="organization", restrictions=dict(rewards=False)
        )
        command(self, "restrict", level="branch", restrictions=dict(rewards=True))
        cid = command(self, "draft", rules=edition())["id"]
        command(self, "simulate", id=cid, version=1)
        command(self, "approve", 409, id=cid, version=2)
        command(self, "restrict", version=1, level="organization", restrictions={})
        command(self, "approve", id=cid, version=2)

    def test_isolation(self) -> None:
        """Identical branch names cannot confer access across tenants."""
        self.prepare()
        cid = launch(self)
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            foreign = store.provision("Local", "owner", owner["password_hash"])
        other = self.login(org=foreign, settings=self.config)
        company = self.change("businesses", client=other, name="North")
        for name in ("North", "South"):
            branch = self.change(
                "branches", client=other, name=name, business_id=company["id"]
            )["id"]
            self.assertFalse(
                command(self, client=other, action="list", branch_id=branch)["items"]
            )
            command(
                self,
                status=403,
                client=other,
                action="review",
                id=cid,
                version=3,
                branch_id=branch,
            )
        command(
            self,
            status=403,
            client=other,
            action="list",
            branch_id=self.branch_id,
        )
        local = self.branch("South")
        self.assertFalse(
            command(self, client=self.staff, action="list", branch_id=local)["items"]
        )
        manager = self.change(
            "users",
            username="reviewer",
            role="manager",
            branch_id=self.branch_id,
            password=PASSWORD,
        )
        session = self.login("reviewer", settings=self.config)
        command(self, status=403, client=session, action="list", branch_id=local)
        command(
            self,
            status=403,
            client=session,
            action="pause",
            id=cid,
            version=3,
            branch_id=self.branch_id,
        )
        self.change(
            "users/" + manager["id"],
            version=1,
            active=False,
            role="manager",
            branch_id=self.branch_id,
        )
        command(
            self,
            status=401,
            client=session,
            action="list",
            branch_id=self.branch_id,
        )

    def test_aliases(self) -> None:
        """The fifth alias enables only an independently ranked anonymous board."""
        self.prepare()
        cid = launch(self)
        self.enroll()
        self.call("join", version=1, confirmed=True, segmentation=True)
        self.call("participate", campaign=cid)
        with self.db.transaction(write=True) as conn:
            for i in range(4):
                customer = uuid4().hex
                conn.execute(
                    "INSERT INTO customer(organization_id,branch_id,id,name,sort_key,language,created,visits) VALUES(?,?,?,'Hidden','hidden','en',1,0)",
                    (self.org, self.branch_id, customer),
                )
                Loyalty(
                    conn, self.org, self.branch_id, None, 1_900_000_000, uuid4().hex
                ).join(customer, segmentation=True)
                conn.execute(
                    "INSERT INTO campaign_alias VALUES(?,?,?)", (cid, customer, str(i))
                )
        view = self.call("view")
        board = view["campaigns"][0]["board"]
        self.assertEqual(len(board), 5)
        self.assertTrue(
            all(set(item) == {"alias", "rank"} and item["rank"] == 1 for item in board)
        )
        self.call(
            "preferences",
            language="en",
            visits=False,
            segmentation=False,
            version=1,
            member_version=view["account"]["version"],
            birthday_month=None,
        )
        private = self.call("view")["campaigns"][0]
        self.assertFalse(private["board"])
        self.assertIsNone(private["alias"])
        self.assertIsNone(private["score"])
        self.call("participate", 409, campaign=cid)

    def test_review_release(self) -> None:
        """A concurrent policy change must invalidate an unfinished review."""
        from commercial import campaigns

        self.prepare()
        cid = launch(self)
        apply = campaigns._apply

        def pause(engine: Loyalty, cmd: campaigns.Command) -> Row:
            result = apply(engine, cmd)
            if cmd.action == "review":
                command(self, "pause", id=cid, version=3)
            return result

        with patch.object(campaigns, "_apply", side_effect=pause):
            command(self, "review", 409, id=cid, version=3)
        self.assertEqual(command(self, "list")["items"][0]["state"], "paused")
        with self.db.transaction() as conn:
            self.assertFalse(
                conn.execute(
                    "SELECT 1 FROM campaign_event WHERE campaign=? AND action='review'",
                    (cid,),
                ).fetchone()
            )

    def test_withdrawal_during_review(self) -> None:
        """A consent change invalidates a snapshot even without a new edition."""
        from commercial import campaigns

        self.prepare()
        cid = launch(self)
        self.enroll()
        self.call("join", version=1, confirmed=True, segmentation=True)
        apply = campaigns._apply

        def withdraw(engine: Loyalty, cmd: campaigns.Command) -> Row:
            result = apply(engine, cmd)
            with self.db.transaction(write=True) as conn:
                self.assertEqual(
                    conn.execute(
                        "UPDATE loyalty_link SET segmentation=0 WHERE segmentation=1"
                    ).rowcount,
                    1,
                )
            return result

        with patch.object(campaigns, "_apply", side_effect=withdraw):
            command(self, "review", 409, id=cid, version=3)
        self.assertFalse(command(self, "review", id=cid, version=3)["plan"]["scores"])

    def test_portal_and_close(self) -> None:
        """One purchase, no point debit, one receipt and independent consent."""
        self.prepare()
        cid = launch(self, manual=True)
        self.enroll()
        self.call("join", version=1, confirmed=True, segmentation=True)
        self.call("participate", campaign=cid)
        self.call("claim", campaign=cid)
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
        view = self.call("view")["campaigns"][0]
        self.assertEqual(view["score"], 60000)
        with self.db.transaction() as conn:
            engine = Loyalty(
                conn,
                self.org,
                self.branch_id,
                None,
                int(datetime.now().timestamp()),
                uuid4().hex,
            )
            from commercial.campaign_rules import scores

            for metric in ("frequency", "days", "streak", "average", "referrals"):
                r = Rules.model_validate({**edition(), "metric": metric})
                self.assertEqual(
                    list(scores(engine, r, 0, cid).values()),
                    [] if metric in ("average", "referrals") else [1],
                )
        self.assertTrue(view["alias"])
        self.call("claim", campaign=cid)
        claims = command(self, "review", id=cid, version=3)["claims"]
        self.assertEqual(len(claims), 1)
        command(
            self, "resolve", id=cid, version=3, claimant=claims[0], reason="verified"
        )
        self.assertEqual(self.call("view")["campaigns"][0]["claim"], "resolve")
        self.assertEqual(view["board"], [])
        self.assertNotIn("ranks", view)
        self.call("withdraw", campaign=cid)
        self.assertIsNone(self.call("view")["campaigns"][0]["alias"])
        command(self, "close", 409, id=cid, version=3)
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            with patch("commercial.campaigns._reserve", side_effect=RuntimeError):
                with self.assertRaises(RuntimeError):
                    command(self, "close", id=cid, version=3)
            closed = command(self, "close", id=cid, version=3)
        self.staff = self.login(settings=self.config)
        self.assertEqual(command(self, "close", id=cid, version=3), closed)
        award = self.call("view")["campaigns"][0]["awards"][0]
        self.assertEqual(award["state"], "earned")
        args = dict(id=cid, version=4, award=award["id"])
        command(self, "issue", **args)
        proof = self.call("view")["campaigns"][0]["awards"][0]["proof"]
        copy = self.settings.database.with_name("restored.db")
        self.db.restore(copy)
        with Database(copy).transaction() as conn:
            self.assertNotEqual(
                conn.execute("SELECT proof FROM campaign_award").fetchone()[0], proof
            )
            self.assertTrue(conn.execute("SELECT 1 FROM sales_freeze").fetchone())
            self.assertFalse(conn.execute("SELECT 1 FROM campaign_alias").fetchone())
        self.staff_action("hold", enabled=True, reason="Test")
        command(self, "deliver", 409, proof=proof, **args)
        self.staff_action("hold", enabled=False, reason="Test")
        command(self, "deliver", 409, **args)
        with patch("commercial.store.Store.audit", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                command(self, "deliver", proof=proof, **args)

        def redeem(_: int) -> int:
            return self.staff.post(
                ROOT + "sales/campaigns",
                json=dict(
                    branch_id=self.branch_id, action="deliver", proof=proof, **args
                ),
                headers={"Idempotency-Key": str(uuid4())},
            ).status_code

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(redeem, range(2))), [200, 409])
        result = self.call("view")
        self.assertEqual(result["account"]["available"], 6)
        self.assertTrue(result["campaigns"][0]["awards"][0]["receipt"])
        self.assertEqual(
            command(self, "review", id=cid, version=4)["plan"]["remaining"], 90
        )

    def test_list_reads_without_writer_lock_and_tracks_intervals(self) -> None:
        """Campaign listing reads without the writer and pause/resume intervals stay exact."""
        self.prepare()
        cid = launch(self)
        self.enroll()
        self.call("join", version=1, confirmed=True, segmentation=True)
        with self.db.transaction(write=True):
            listed = command(self, "list")
        self.assertEqual([item["id"] for item in listed["items"]], [cid])

        def buy(amount: int) -> None:
            code = self.call("present")["code"]
            preview = self.staff_action("preview", amount=amount, code=code)
            self.staff_action(
                "purchase",
                amount=amount,
                expected_points=preview["points"],
                code=code,
                version=preview["version"],
                program_version=1,
                payments={"cash": amount},
            )

        # Purchase in interval 1, pause, purchase while paused, resume, purchase in interval 2.
        buy(10000)
        self.assertEqual(
            list(command(self, "review", id=cid, version=3)["plan"]["scores"].values()),
            [10000],
        )
        command(self, "pause", id=cid, version=3)
        buy(20000)
        command(self, "resume", id=cid, version=4)
        buy(30000)
        review = command(self, "review", id=cid, version=5)
        self.assertEqual(list(review["plan"]["scores"].values()), [40000])
