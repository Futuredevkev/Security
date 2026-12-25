"""Economic invariants on synthetic isolated SQLite installations."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from pydantic import ValidationError

from commercial.db import Database
from commercial.loyalty import Loyalty
from commercial.loyalty_rules import Program
from commercial.service import Refusal

DAY = 86400
CONFIG = Program.model_validate(
    dict(
        unit=100,
        expiry_days=7,
        visit_points=3,
        referral_points=5,
        tiers=[dict(name="Gold", min_spend=1000, multiplier=20000, days=3)],
        rewards=[
            dict(id="tea", name="Tea", kind="product", cost=6, stock=1),
            dict(id="coffee", name="Coffee", kind="coupon", cost=2, stock=3, days=1),
        ],
    )
)


class LoyaltyTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Database(Path(temp.name) / "loyalty.db")
        self.db.migrate()
        self.ts = 1712345678
        with self.db.transaction(write=True) as conn:
            conn.execute("INSERT INTO organizations(id,name) VALUES('o','Example')")
            conn.execute(
                "INSERT INTO businesses(id,organization_id,name) VALUES('b','o','Example')"
            )
            conn.execute(
                "INSERT INTO users(id,organization_id,username,password_hash,role) VALUES('user','o','owner','test','owner')"
            )
            for branch in ("shop", "second"):
                conn.execute(
                    "INSERT INTO branches(id,organization_id,business_id,name) VALUES(?,'o','b',?)",
                    (branch, branch),
                )
            for name, branch in [("a", "shop"), ("b", "shop"), ("c", "second")]:
                conn.execute(
                    "INSERT INTO customer(organization_id,branch_id,id,name,sort_key,language,created,visits) VALUES('o',?,?,?,?,'en',1,1)",
                    (branch, name, name, name),
                )
            self.engine(conn).publish(0, CONFIG)
            self.engine(conn).join("a")

    def engine(self, conn: sqlite3.Connection, branch: str = "shop") -> Loyalty:
        """Give each command a distinct operation reference."""
        return Loyalty(conn, "o", branch, "user", self.ts, uuid4().hex)

    def test_fragmented_debit_prefers_returned_award(self) -> None:
        """Consume the preferred award before earlier deadlines and break ties by ID."""
        with self.db.transaction(write=True) as conn:
            engine = self.engine(conn)
            member = engine._member("a")
            lots = [
                engine._post(
                    member, "adjustment", 3, str(i), {}, expires=self.ts + delay
                )
                for i, delay in enumerate((2, 1, 1, 3))
            ]
            debit = engine._post(member, "refund", -7, "return", {}, preferred=lots[3])
            self.assertEqual(
                dict(
                    conn.execute(
                        "SELECT lot,points FROM loyalty_allocation WHERE debit=?",
                        (debit,),
                    )
                ),
                {lots[3]: 3, lots[1]: 3, lots[2]: 1},
            )
            self.assertEqual(engine.account("a")["available"], 5)
            self.assertEqual(engine.reconcile()["mismatches"], 0)

    def test_batch_expiry_preserves_order_and_versions(self) -> None:
        """Expire only due lots, including a tie and a partially spent lot."""
        with self.db.transaction(write=True) as conn:
            engine = self.engine(conn)
            member = engine._member("a")
            assert member
            lots = [
                engine._post(
                    member, "adjustment", 3, str(i), {}, expires=self.ts + delay
                )
                for i, delay in enumerate((2, 1, 1, 3))
            ]
            engine._post(member, "adjustment", -1, "debit", {})
            version = member["version"]
            self.ts += 2
            fresh = self.engine(conn)
            fresh._refresh(member)
            self.assertEqual(member["version"], version + 3)
            self.assertEqual(fresh.account("a")["available"], 3)
            rows = conn.execute(
                """SELECT source_id,points,local_seq FROM loyalty_movement
                WHERE kind='expiry' ORDER BY seq"""
            )
            self.assertEqual(
                [tuple(row) for row in rows],
                [(str(lots[1]), -2, 6), (str(lots[2]), -3, 7), (str(lots[0]), -3, 8)],
            )
            self.assertEqual(fresh.reconcile()["mismatches"], 0)

    def test_rounding_priorities_and_immutable_rules(self) -> None:
        with self.db.transaction(write=True) as conn:
            engine = self.engine(conn)
            ending = self.ts + 1
            config = Program.model_validate(
                dict(
                    unit=100,
                    rounding="half_up",
                    promotions=[
                        dict(
                            id="second", name="Second", start=1, end=ending, bonus=200
                        ),
                        dict(
                            id="first",
                            name="First",
                            start=1,
                            end=ending,
                            bonus=2,
                            priority=1,
                            exclusive=True,
                        ),
                    ],
                )
            )
            self.assertEqual(engine.simulate(config, 50)["points"], 3)
            self.ts = ending
            self.assertEqual(self.engine(conn).simulate(config, 50)["points"], 1)
            with self.assertRaises(ValidationError):
                Program.model_validate({"unit": 0})
            with self.assertRaises(ValidationError):
                Program.model_validate({"rules": "untrusted"})
            with self.assertRaises(Refusal):
                engine.publish(0, config)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE loyalty_program SET config='{}'")

    def test_return_after_spend_and_republish(self) -> None:
        with self.db.transaction(write=True) as conn:
            sale = self.engine(conn)
            self.assertEqual(sale.purchase("a", 1000)["points"], 10)
            view = sale.account("a")
            self.assertEqual(view["tier"], "Gold")
            self.engine(conn).redeem("a", "tea", view["version"])
            self.engine(conn).publish(1, Program(unit=1))
            self.assertEqual(self.engine(conn).refund(sale.op, 601)["points"], -7)
            self.assertEqual(self.engine(conn).refund(sale.op, 999)["points"], -3)
            self.assertEqual(self.engine(conn).refund(sale.op, 1000)["points"], 0)
            engine = self.engine(conn)
            self.assertEqual(engine.account("a")["debt"], 6)
            self.assertEqual(engine.account("a")["available"], 0)
            self.assertEqual(engine.purchase("a", 8)["points"], 8)
            self.assertEqual(engine.account("a")["available"], 2)
            self.assertEqual(engine.reconcile()["mismatches"], 0)
            with self.assertRaises(Refusal):
                self.engine(conn).refund(sale.op, 1001)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM loyalty_movement")

    def test_stock_conflict_across_writers(self) -> None:
        with self.db.transaction(write=True) as conn:
            self.engine(conn).join("b")
            versions = {}
            for name in ("a", "b"):
                self.engine(conn).purchase(name, 600)
                versions[name] = self.engine(conn).account(name)["version"]

        def redeem(subject: str) -> bool:
            try:
                with self.db.transaction(write=True) as conn:
                    self.engine(conn).redeem(subject, "tea", versions[subject])
            except Refusal:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(redeem, ["a", "b"])), 1)
        with self.db.transaction(write=True) as conn:
            self.assertEqual(self.engine(conn).reconcile()["mismatches"], 0)
            self.assertEqual(
                conn.execute("SELECT sum(balance) FROM loyalty_member").fetchone()[0], 6
            )

    def test_reversal_preserves_expiry_and_tier_window(self) -> None:
        with self.db.transaction(write=True) as conn:
            sale = self.engine(conn)
            sale.purchase("a", 1000)
            redeem = self.engine(conn)
            redeem.redeem("a", "tea", sale.account("a")["version"])
            self.ts += 3 * DAY
            self.assertIsNone(self.engine(conn).account("a")["tier"])
            self.engine(conn).reverse(redeem.op)
            with self.assertRaises(Refusal):
                self.engine(conn).reverse(redeem.op)
            self.ts += 4 * DAY
            self.assertEqual(self.engine(conn).account("a")["available"], 0)
            self.assertEqual(self.engine(conn).refund(sale.op, 1000)["points"], 0)
            self.assertEqual(self.engine(conn).reconcile()["mismatches"], 0)

    def test_coupon_and_referral(self) -> None:
        with self.db.transaction(write=True) as conn:
            self.engine(conn).join("b", "a")
            sale = self.engine(conn)
            sale.purchase("b", 100)
            self.engine(conn).purchase("b", 100)
            self.assertEqual(sale.account("a")["balance"], 5)
            redeem = self.engine(conn)
            coupon = redeem.redeem("a", "coffee", sale.account("a")["version"])[
                "coupon_id"
            ]
            with self.assertRaises(Refusal):
                self.engine(conn).use("b", coupon)
            self.engine(conn).use("a", coupon)
            with self.assertRaises(Refusal):
                self.engine(conn).use("a", coupon)
            with self.assertRaises(Refusal):
                self.engine(conn).reverse(redeem.op)
            self.engine(conn).refund(sale.op, 100)
            self.assertEqual(sale.account("a")["debt"], 2)
            self.assertEqual(sale.reconcile()["mismatches"], 0)

    def test_shared_scope_and_withdrawal(self) -> None:
        with self.db.transaction(write=True) as conn:
            guest = self.engine(conn, "second")
            self.assertEqual(guest.visit("c", 1)["points"], 0)
            guest.share("shop")
            self.assertFalse(guest.account("a"))
            guest.link("c", "shop", "a", True)
            self.assertEqual(guest.visit("c", 2)["points"], 3)
            self.assertEqual(self.engine(conn).visit("a", 1)["points"], 0)
            self.assertFalse(self.engine(conn).account("a")["segmentation"])
            from commercial.campaign_rules import Rules, scores
            from commercial.tests.test_campaigns import edition

            policy = Rules.model_validate(
                {**edition(), "start": "2024-04-01", "end": "2024-04-30"}
            )
            member = guest.account("c")["member_id"]
            for branch in ("shop", "second"):
                conn.execute(
                    """INSERT INTO sales_entry(seq,organization_id,branch_id,id,actor_id,action,ts,day,timezone,currency,member_id,amount,cash,payments,items)
                 VALUES(1,'o',?,?,'user','purchase',?,'2024-04-05','America/Montevideo',?,?,10000,10000,'{}','[]')""",
                    (branch, uuid4().hex, self.ts, guest.currency, member),
                )
            self.assertEqual(scores(guest, policy, 0, "test"), {member: 10000})
            self.assertFalse(scores(self.engine(conn), policy, 0, "test"))
            guest.segment("c", False)
            self.assertFalse(scores(guest, policy, 0, "test"))
            guest.close("c")
            self.assertFalse(guest.account("c"))
            self.assertEqual(self.engine(conn).account("a")["available"], 3)
            conn.execute("UPDATE customer SET active=0,visits=0 WHERE id='a'")
            self.assertFalse(self.engine(conn).account("a"))
            self.assertEqual(
                conn.execute("SELECT active FROM loyalty_member").fetchone()[0], 0
            )

    def test_pending_close_and_reconciliation(self) -> None:
        with self.db.transaction(write=True) as conn:
            self.engine(conn).adjust("a", 9)
            conn.execute("INSERT INTO portal_request VALUES('a','o','shop',1)")
            self.assertFalse(self.engine(conn).account("a"))
            with self.assertRaises(Refusal):
                self.engine(conn).adjust("a", -1)
            conn.execute("UPDATE loyalty_member SET balance=3")
            self.assertEqual(self.engine(conn).reconcile()["mismatches"], 1)

    def test_drafts_schedule_caps_birthday_sku_inactivity(self) -> None:
        with self.db.transaction(write=True) as conn:
            config = Program.model_validate(
                dict(
                    unit=100,
                    daily_limit=7,
                    monthly_limit=9,
                    promotions=[
                        dict(
                            id="recovery",
                            name="Return",
                            start=0,
                            end=self.ts + 30 * DAY,
                            sku="TEST",
                            bonus=5,
                            inactivity_days=2,
                            birthday=True,
                        )
                    ],
                )
            )
            draft = self.engine(conn).publish(1, config, draft=True)
            self.assertEqual((draft["version"], draft["latest_version"]), (1, 2))
            self.engine(conn).purchase("a", 100)
            scheduled = self.engine(conn).publish(2, config, self.ts + DAY)
            self.assertEqual(scheduled["version"], 1)
            self.ts += 2 * DAY
            engine = self.engine(conn)
            self.assertEqual(engine.version, 3)
            self.assertEqual(engine.preview("a", 100, ["TEST"])["points"], 1)
            engine.birthday("a", 4)
            self.assertEqual(engine.preview("a", 100)["points"], 1)
            self.assertEqual(engine.purchase("a", 100, ["TEST"])["points"], 6)
            self.assertEqual(self.engine(conn).purchase("a", 1000)["points"], 1)
            self.ts += DAY
            self.assertEqual(self.engine(conn).preview("a", 900)["points"], 1)
            self.engine(conn).birthday("a", None)
            self.assertEqual(self.engine(conn).refund(engine.op, 50)["points"], -1)
            self.assertEqual(self.engine(conn).reconcile()["mismatches"], 0)

    def test_expiry_without_read_and_grace(self) -> None:
        with self.db.transaction(write=True) as conn:
            policy = Program.model_validate(
                dict(
                    unit=100,
                    expiry_days=7,
                    tiers=[dict(name="Gold", min_spend=100, days=2, grace_days=2)],
                )
            )
            self.engine(conn).publish(1, policy)
            self.engine(conn).purchase("a", 500)
            self.ts += 3 * DAY
            self.assertEqual(self.engine(conn).account("a")["tier"], "Gold")
            self.assertEqual(
                self.engine(conn).outstanding(), dict(available=5, expiring=5, debt=0)
            )
            self.ts += DAY
            self.assertIsNone(self.engine(conn).account("a")["tier"])
            self.ts += 3 * DAY
            self.assertEqual(self.engine(conn).outstanding()["available"], 0)
            self.assertEqual(self.engine(conn).account("a")["available"], 0)

    def test_branch_history_and_scoped_link(self) -> None:
        with self.db.transaction(write=True) as conn:
            self.engine(conn).purchase("a", 400)
            guest = self.engine(conn, "second")
            guest.share("shop")
            guest.link("c", "shop", "a")
            account = guest.account("c")
            self.assertEqual(account["available"], 4)
            self.assertEqual(account["movements"], [])
            self.assertEqual(account["spend"], 0)
            guest.purchase("c", 200)
            self.assertEqual(guest.account("c")["spend"], 200)
            self.assertEqual(self.engine(conn).account("a")["spend"], 400)
            self.assertEqual(self.engine(conn).account("a")["available"], 6)

    def test_closed_branch_cannot_inherit_shared_history(self) -> None:
        """A surviving link cannot restore another branch's erased identity."""
        with self.db.transaction(write=True) as conn:
            self.engine(conn).purchase("a", 400)
            guest = self.engine(conn, "second")
            guest.share("shop")
            guest.link("c", "shop", "a")
            self.engine(conn).close("a")
            conn.execute("DELETE FROM customer WHERE id='a'")
            with self.assertRaises(Refusal):
                self.engine(conn).link("b", "second", "c")
            self.assertEqual(guest.account("c")["available"], 4)
            fresh = self.engine(conn).join("b")
            self.assertEqual(fresh["available"], 0)
            self.assertEqual(fresh["movements"], [])

    def test_closure_and_refund_without_reattachment(self) -> None:
        with self.db.transaction(write=True) as conn:
            sale = self.engine(conn)
            sale.purchase("a", 500)
            self.engine(conn).close("a")
            conn.execute("DELETE FROM customer WHERE id='a'")
            self.assertEqual(self.engine(conn).refund(sale.op, 500)["points"], -5)
            self.assertFalse(self.engine(conn).account("a"))
            self.assertEqual(self.engine(conn).reconcile()["mismatches"], 0)

    def test_coupon_and_sequence_scope(self) -> None:
        with self.db.transaction(write=True) as conn:
            self.engine(conn).purchase("a", 400)
            guest = self.engine(conn, "second")
            guest.share("shop")
            guest.link("c", "shop", "a")
            guest.purchase("c", 100)
            self.assertEqual(guest.account("c")["movements"][0]["seq"], 1)
            owner = self.engine(conn)
            coupon = owner.redeem("a", "coffee", owner.account("a")["version"])
            self.assertEqual(guest.account("c")["coupons"], [])
            with self.assertRaises(Refusal):
                guest.use("c", coupon["coupon_id"])
            owner.use("a", coupon["coupon_id"])

    def test_shared_hold_preserves_accrual_and_cancels_proofs(self) -> None:
        with self.db.transaction(write=True) as conn:
            guest = self.engine(conn, "second")
            guest.share("shop")
            guest.link("c", "shop", "a")
            self.engine(conn).purchase("a", 1000)
            coupon = guest.redeem("c", "coffee", guest.account("c")["version"])
            conn.execute("""INSERT INTO portal_code(digest,organization_id,branch_id,customer_id,purpose,created,expires)
                 VALUES('test','o','second','c','physical',1,2)""")
            self.engine(conn).hold(True)
            self.assertEqual(
                conn.execute("SELECT count(*) FROM portal_code").fetchone()[0], 0
            )
            self.assertTrue(self.engine(conn, "second").purchase("c", 100)["held"])
            view = guest.account("c")
            self.assertEqual(view["available"], 0)
            self.assertEqual(view["pending"], 10)
            with self.assertRaises(Refusal):
                guest.hold(False)
            with self.assertRaises(Refusal):
                guest.redeem("c", "tea", view["version"])
            with self.assertRaises(Refusal):
                guest.use("c", coupon["coupon_id"])
            self.engine(conn).hold(False)
            self.assertEqual(guest.account("c")["available"], 10)
            guest.use("c", coupon["coupon_id"])
            self.assertEqual(guest.reconcile()["mismatches"], 0)

    def test_reconcile_checks_lot_deadlines_and_branch_totals(self) -> None:
        with self.db.transaction(write=True) as conn:
            self.engine(conn).purchase("a", 1000)
            self.assertEqual(self.engine(conn).reconcile()["mismatches"], 0)
            conn.execute("UPDATE loyalty_lot SET expires=expires+1")
            conn.execute("UPDATE loyalty_branch_totals SET purchases=0")
            self.assertEqual(self.engine(conn).reconcile()["mismatches"], 2)
