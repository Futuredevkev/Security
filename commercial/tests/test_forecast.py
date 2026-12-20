"""Forward validation and staff authorization with synthetic shifts."""

import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from commercial.insights.forecast import evaluate
from commercial.insights.service_capacity import QueueSample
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

    def test_queue(self) -> None:
        """Compare a known backlog without treating entries as a queue."""
        now = int(time.time())
        sample = QueueSample(
            end=now,
            stations=1,
            waiting=10,
            arrivals=[7] * 3,
            served=[5] * 3,
            abandoned=[1] * 3,
            capacity=60,
            complete=True,
        )
        config = self.config.model_copy(update={"queues": {self.branch_id: sample}})
        client = self.login(settings=config)
        for question in ("Simular otra caja", "Required stations"):
            current, extra = ask(client, self.branch_id, question)["rows"]
            self.assertEqual(
                (current["queueEnd"], current["overMinutes"], extra["queueEnd"]),
                (13, 15, 0),
            )
            self.assertEqual(current["maxStations"], 4)
        self.assertFalse(sample.scenarios(now + 301))
        self.assertNotIn(
            "waitMinutes",
            sample.model_copy(update={"capacity": None}).scenarios(now)[0],
        )
        ask(
            self.login("desk", settings=config),
            self.branch_id,
            "Required stations",
            403,
        )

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
