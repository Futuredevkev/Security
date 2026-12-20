"""Forward validation and staff authorization with synthetic shifts."""

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from commercial.insights.forecast import evaluate
from commercial.models import Forecast
from commercial.tests.test_sales import SalesFixture
from commercial.tests.test_staff_chat import ask


class Weekly(SalesFixture):
    def test_cuts(self) -> None:
        """Do not promote a lagging median on a rising series."""
        self.assertEqual(evaluate(list(range(8)), 4)["selected"], 0)
        self.assertIsNone(evaluate([0] * 8, 4)["weightedPct"])
        with self.assertRaises(ValueError):
            evaluate([0] * 5, 4)

    def test_read(self) -> None:
        """Check replay, currency, exclusions, refunds and disabled access."""
        branch = self.branch_id
        question = "Net sales forecast"
        ask(self.owner_session, branch, question, 403)
        config = self.config.model_copy(update={"forecasts": {branch: Forecast()}})
        client = self.login(settings=config)
        ask(self.login("desk", settings=config), branch, question, 403)
        self.assertFalse(ask(client, branch, question)["rows"])
        zone = ZoneInfo("America/Montevideo")
        target = datetime.now(zone).replace(hour=10, minute=0) + timedelta(days=1)
        with closing(sqlite3.connect(config.database)) as db, db:
            org, user = db.execute(
                "SELECT organization_id,actor_id FROM sales_shift WHERE branch_id=?",
                (branch,),
            ).fetchone()
            for week, net in enumerate([100, 100, 900, 100, 100, 100], 1):
                day = target - timedelta(weeks=week)
                stamp = int(day.timestamp())
                db.execute(
                    "INSERT INTO sales_shift VALUES(?,?,?,?,?,?,?,?,0,0,?,0)",
                    (
                        org,
                        branch,
                        self.register,
                        uuid4().hex,
                        user,
                        stamp,
                        "UYU",
                        str(zone),
                        stamp + 60,
                    ),
                )
                db.execute(
                    "INSERT INTO sales_day(organization_id,branch_id,currency,day,gross,refunds) VALUES(?,?,?,?,?,?)",
                    (org, branch, "UYU", day.date().isoformat(), net + 10, 10),
                )
        reply = ask(client, branch, "Pronóstico de ventas netas")
        score = reply["rows"][0]
        self.assertEqual(
            (score["estimate"], score["mae"], score["baselineMae"]), (100, 0, 400)
        )
        self.assertNotIn("evidence", reply)
        self.assertEqual(
            len(ask(client, branch, question, evidence=True)["evidence"]), 6
        )
        self.assertFalse(ask(client, branch, question, currency="USD")["rows"])
