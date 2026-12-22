"""Forward validation and staff authorization with synthetic shifts."""

import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from commercial.insights.forecast import evaluate
from commercial.insights.limits import Limits
from commercial.insights.service_capacity import QueueSample, Staffing
from commercial.models import Forecast
from commercial.store import Row
from commercial.tests.test_api import ROOT
from commercial.tests.test_sales import SalesFixture
from commercial.tests.test_staff_chat import ask


class Weekly(SalesFixture):
    def test_release_holdout(self) -> None:
        """Reserve the last week and compare queue output with a manual balance."""
        data = [120, 120, 120, 120, 480, 120, 120]
        forecast = evaluate(data[:-1], 4)
        self.assertEqual(forecast["recommended"], data[-1])
        self.assertEqual((forecast["mae"], forecast["baselineMae"]), (180, 360))
        sample = QueueSample(
            end=int(time.time()),
            stations=2,
            waiting=6,
            arrivals=[13] * 3,
            served=[10] * 3,
            abandoned=[1] * 3,
            capacity=60,
            complete=True,
        )
        config = self.config.model_copy(update={"queues": {self.branch_id: sample}})
        rows = ask(self.login(settings=config), self.branch_id, "Required stations")[
            "rows"
        ]
        # 36 net arrivals in 15 minutes, 30 or 45 services. Clearing six
        # additional customers in five minutes takes 3.6 stations in total.
        self.assertEqual([r["queueEnd"] for r in rows], [12, 0])
        self.assertEqual([r["maxStations"] for r in rows], [4, 4])

    def test_cuts(self) -> None:
        """Do not promote a lagging median on a rising series."""
        rising = evaluate(list(range(8)), 4)
        self.assertEqual(rising["selected"], 0)
        self.assertEqual((rising["recommended"], rising["selectedMae"]), (7, 1))
        tied = evaluate([0, 0, 0, 0, 0, 10], 4)
        self.assertEqual(tied["selected"], 0)
        self.assertEqual((tied["recommended"], tied["selectedMae"]), (10, 5))
        spike = evaluate([100, 100, 100, 900, 100, 100], 4)
        self.assertEqual(spike["selected"], 1)
        self.assertEqual((spike["recommended"], spike["selectedMae"]), (100, 0))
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
        observed = sample.model_copy(
            update={"waiting": 9, "waits": [7, 8, 9]}
        ).scenarios(now)[0]
        self.assertEqual(
            (
                observed["precisionPct"],
                observed["sensitivityPct"],
                observed["leadMinutes"],
            ),
            (100, 100, 5),
        )
        self.assertEqual((observed["waitMae"], observed["naiveWaitMae"]), (0, 1))
        peak = sample.model_copy(
            update={
                "arrivals": [7, 7, 6, 6, 6],
                "served": [5] * 5,
                "abandoned": [1] * 5,
                "waiting": 8,
            }
        )
        self.assertEqual(peak.scenarios(now)[0]["falsePerHour"], 4)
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

    def test_independent_queue_replay(self) -> None:
        """A wider margin can suppress false crossings but also miss short peaks."""
        now = int(time.time())

        def stream(incoming: list[int], start: int) -> QueueSample:
            return QueueSample(
                end=now,
                opening_waiting=start,
                stations=1,
                capacity=60,
                waiting=start + sum(incoming) - 5 * len(incoming),
                arrivals=incoming,
                served=[5] * len(incoming),
                abandoned=[0] * len(incoming),
                complete=True,
            )

        plateau = stream([6, 6, 5, 5, 5], 6).scenarios(now)[0]
        self.assertEqual(
            (plateau["falsePerHour"], plateau["trialFalsePerHour"]), (4, 0)
        )
        self.assertFalse(plateau["trialImproved"])
        edge = stream([6, 6, 6], 6).scenarios(now)[0]
        self.assertEqual((edge["replayHits"], edge["trialMissed"]), (1, 1))
        self.assertFalse(edge["trialImproved"])
        # Queue 0, 5, 6, 10, 7, 8, 10. The trial misses the first peak
        # but catches the second while the reference is cooling down.
        swapped = stream([10, 6, 9, 2, 6, 7], 0).scenarios(now)[0]
        self.assertEqual((swapped["replayHits"], swapped["trialHits"]), (1, 1))
        self.assertEqual((swapped["replayFalse"], swapped["trialFalse"]), (1, 0))
        self.assertEqual((swapped["replayMissed"], swapped["trialMissed"]), (1, 1))
        self.assertFalse(swapped["trialImproved"])
        preserved = stream([10, 7, 8, 2, 5], 0).scenarios(now)[0]
        self.assertEqual((preserved["replayHits"], preserved["trialHits"]), (1, 1))
        self.assertTrue(preserved["trialImproved"])
        peak = stream([9, 9, 10], 0)
        client = self.login(
            settings=self.config.model_copy(update={"queues": {self.branch_id: peak}})
        )
        for question in ("Required stations", "Simular otra caja"):
            replay = ask(client, self.branch_id, question)["rows"][0]
            self.assertEqual(
                (
                    replay["trialHits"],
                    replay["trialPrecisionPct"],
                    replay["trialSensitivityPct"],
                ),
                (1, 100, 100),
            )
        with self.assertRaises(ValueError):
            QueueSample.model_validate(peak.model_dump() | {"opening_waiting": 1})

    def test_exact_queue_limit(self) -> None:
        """A fractional rate reaching the limit exactly must not trigger a crossing."""
        now = int(time.time())
        sample = QueueSample(
            end=now,
            stations=1,
            capacity=8,
            waiting=3,
            opening_waiting=0,
            arrivals=[1] * 3,
            served=[0] * 3,
            abandoned=[0] * 3,
            limit=4,
            complete=True,
        )
        current, extra = sample.scenarios(now)
        self.assertEqual((current["queueEnd"], current["waitMinutes"]), (4, 30))
        self.assertEqual((current["overMinutes"], current["firstOver"]), (0, None))
        self.assertEqual((extra["queueEnd"], extra["waitMinutes"]), (2, 8))
        longer = sample.model_copy(update={"horizon": 16}).scenarios(now)[0]
        self.assertEqual((longer["overMinutes"], longer["firstOver"]), (1, 16))

    def test_post_history(self) -> None:
        """Replay a peak and a closure without giving the predictor actual staffing."""
        now = int(time.time())
        sample = QueueSample(
            end=now,
            stations=1,
            waiting=8,
            arrivals=[5, 5, 10, 6, 5],
            served=[5, 5, 5, 0, 7],
            abandoned=[0, 0, 0, 1, 0],
            planned_posts=[1, 1, 2, 2, 2],
            open_posts=[1, 1, 1, 0, 2],
            waits=[0, 0, 6, 10, 4],
            capacity=60,
            complete=True,
        )
        settings = self.config.model_copy(update={"queues": {self.branch_id: sample}})
        result = ask(
            self.login(settings=settings), self.branch_id, "Required stations"
        )["rows"][0]
        self.assertEqual(result["absentPostMinutes"], 15)
        self.assertEqual(result["waitChecks"], 3)
        self.assertEqual(result["overTarget"], 2)
        self.assertEqual(result["shortOverTarget"], 1)
        full = sample.model_copy(update={"open_posts": sample.planned_posts}).scenarios(
            now
        )[0]
        self.assertEqual(full["absentPostMinutes"], 0)
        self.assertEqual(full["waitMae"], result["waitMae"])
        self.assertFalse(sample.model_copy(update={"complete": False}).scenarios(now))
        for history in (None, [1, 1, 1], [1, 1, 0, 1, 1]):
            with self.assertRaises(ValueError):
                QueueSample.model_validate(
                    sample.model_dump() | {"open_posts": history}
                )

    def test_read_pressure(self) -> None:
        """Measure independent staff sessions and concurrent reads with recovery."""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from commercial.tests.test_api import PASSWORD

        config = self.config.model_copy(
            update={"forecasts": {self.branch_id: Forecast()}}
        )
        users = [self.login(settings=config)]
        for i in range(1, 4):
            name = f"analyst{i}"
            self.change(
                "users",
                username=name,
                role="manager",
                branch_id=self.branch_id,
                password=PASSWORD,
            )
            users.append(self.login(name, settings=config))
        for count in (1, 2, 4):
            start = time.monotonic()
            for i in range(8):
                ask(users[i % count], self.branch_id, "Net sales forecast")
            print(
                "Serial users", count, round(1000 * (time.monotonic() - start) / 8, 2)
            )
        for count in (1, 2, 4, 8):
            gate = Barrier(count)

            def read(i: int) -> int:
                gate.wait(timeout=10)
                return (
                    users[i % len(users)]
                    .post(
                        ROOT + "sales/ask",
                        json=dict(
                            branch_id=self.branch_id,
                            conversation="b" * 32,
                            question="Net sales forecast",
                        ),
                    )
                    .status_code
                )

            with ThreadPoolExecutor(max_workers=count) as pool:
                statuses = list(pool.map(read, range(count)))
            self.assertIn(200, statuses)
            self.assertTrue(set(statuses) <= {200, 503})
            print("Concurrent reads", count, "backpressure", statuses.count(503))
        ask(users[0], self.branch_id, "Net sales forecast")

    def test_pause(self) -> None:
        """Owner pauses survive fresh sessions, retries and stale requests."""
        branch = self.branch_id
        settings = self.config.model_copy(update={"forecasts": {branch: Forecast()}})
        owner = self.login(settings=settings)
        data = dict(branch_id=branch, module="forecast", paused=True, version=0)
        endpoint = ROOT + "sales/analysis"
        key = {"Idempotency-Key": str(uuid4())}
        self.assertEqual(
            self.desk.post(endpoint, json=data, headers=key).status_code, 403
        )
        for _ in range(2):
            self.assertEqual(
                owner.post(endpoint, json=data, headers=key).status_code, 200
            )
        other = self.login(settings=settings)
        ask(other, branch, "Net sales forecast", 403, evidence=True)
        self.assertTrue(
            ask(other, branch, "")["scope"]["controls"]["forecast"]["paused"]
        )
        self.assertEqual(
            other.post(
                endpoint, json=data, headers={"Idempotency-Key": str(uuid4())}
            ).status_code,
            409,
        )
        with self.db.transaction() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM audit WHERE action='pauseAnalysis' AND branch_id=?",
                    (branch,),
                ).fetchone()[0],
                1,
            )
        data.update(paused=False, version=1)
        self.assertEqual(
            other.post(
                endpoint, json=data, headers={"Idempotency-Key": str(uuid4())}
            ).status_code,
            200,
        )
        ask(other, branch, "Net sales forecast")

    def test_hour(self) -> None:
        """Reconcile sold orders with sales without adding counts or money twice."""
        branch = self.branch_id
        installation = self.change("installations", name="Synthetic", branch_id=branch)[
            "id"
        ]
        response = self.owner_session.post(
            ROOT + "sales/orders",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(action="configure", branch_id=branch, rules=dict(orders=True)),
        )
        self.assertEqual(response.status_code, 200, response.text)
        config = self.config.model_copy(
            update={"insights": Limits(), "forecasts": {branch: Forecast(hour=10)}}
        )
        client = self.login(settings=config)
        zone = ZoneInfo("America/Montevideo")
        target = datetime.now(zone).replace(
            hour=10, minute=0, second=0, microsecond=0
        ) + timedelta(days=1)
        with self.db.transaction(write=True) as db:
            org, user = db.execute(
                "SELECT organization_id,actor_id FROM sales_shift WHERE branch_id=?",
                (branch,),
            ).fetchone()
            db.execute(
                "INSERT INTO access_revision VALUES(?,?,'door',1,'source','camera','out','in','Door',1,0,0,1)",
                (org, installation),
            )
            for week in range(1, 7):
                day = target - timedelta(weeks=week)
                stamp = int(day.timestamp())
                shift, sale = uuid4().hex, uuid4().hex
                db.execute(
                    "INSERT INTO sales_shift VALUES(?,?,?,?,?,?,?,?,0,0,?,0)",
                    (
                        org,
                        branch,
                        self.register,
                        shift,
                        user,
                        stamp,
                        "UYU",
                        str(zone),
                        stamp + 3600,
                    ),
                )
                db.execute(
                    "INSERT INTO sales_day(organization_id,branch_id,currency,day,gross,refunds) VALUES(?,?,?,?,?,?)",
                    (org, branch, "UYU", day.date().isoformat(), 100, 0),
                )
                db.execute(
                    """INSERT INTO sales_entry(seq,organization_id,branch_id,id,actor_id,register_id,shift_id,action,ts,day,timezone,currency,amount,cash,payments,items)
                  VALUES(?,?,?,?,?,?,?,'purchase',?,?,?,'UYU',100,100,'{}','[]')""",
                    (
                        week + 100,
                        org,
                        branch,
                        sale,
                        user,
                        self.register,
                        shift,
                        stamp,
                        day.date().isoformat(),
                        str(zone),
                    ),
                )
                db.execute(
                    """INSERT INTO mobile_order(id,org,branch,creator,version,state,expires,details,sale) VALUES(?,?,?,?,1,'sold',?,'{}',?)""",
                    (uuid4().hex, org, branch, user, stamp, sale),
                )
                db.executemany(
                    "INSERT INTO flow_bucket(organization_id,installation_id,access_id,version,ts,entries) VALUES(?,?,'door',1,?,2)",
                    ((org, installation, stamp + 300 * i) for i in range(12)),
                )
        for q, key, expected in (
            ("Entry forecast", "count_estimate", 24),
            ("Sold order forecast", "count_estimate", 1),
            ("Net sales forecast", "estimate", 100),
        ):
            reply = ask(client, branch, q)
            self.assertEqual(reply["rows"][0][key], expected)
            prefix = "count_" if key.startswith("count_") else ""
            self.assertEqual(reply["rows"][0][prefix + "recommended"], expected)
        # The expected timestamps alone do not establish crossing evidence.
        with self.db.transaction(write=True) as db:
            db.execute(
                """UPDATE flow_bucket SET entries=0,samples=9,dwell_seconds=90
                WHERE ts=(SELECT max(ts) FROM flow_bucket)"""
            )
        self.assertFalse(ask(client, branch, "Entry forecast")["rows"])
        with self.db.transaction(write=True) as db:
            db.execute(
                """UPDATE flow_bucket SET entries=2,samples=0,dwell_seconds=0
                WHERE ts=(SELECT max(ts) FROM flow_bucket)"""
            )
        sample = QueueSample(
            end=int(time.time()),
            stations=1,
            waiting=0,
            arrivals=[1] * 3,
            served=[1] * 3,
            abandoned=[0] * 3,
            capacity=12,
            complete=True,
            staffing=Staffing(
                hour=int(target.timestamp()),
                available_minutes=30,
                queue_share_pct=50,
                opening_backlog=1,
                complete=True,
            ),
        )
        planner = self.login(
            settings=config.model_copy(update={"queues": {branch: sample}})
        )
        scenario = ask(planner, branch, "Puestos necesarios")["rows"][0]
        self.assertEqual(
            (scenario["count_recommended"], scenario["count_selectedMae"]), (24, 0)
        )
        self.assertEqual(
            (scenario["lowPosts"], scenario["highPosts"], scenario["missingMinutes"]),
            (2, 2, 90),
        )
        for history, expected, error, baseline in (
            ([1, 2, 3, 4, 5, 6], 72, 12, True),
            ([2, 2, 2, 10, 2, 3], 30, 6, False),
        ):
            with self.db.transaction(write=True) as db:
                for week, entries in enumerate(reversed(history), 1):
                    start = int((target - timedelta(weeks=week)).timestamp())
                    db.execute(
                        "UPDATE flow_bucket SET entries=? WHERE ts>=? AND ts<?",
                        (entries, start, start + 3600),
                    )
            for question in ("Pronóstico de entradas", "Required stations"):
                result = ask(planner, branch, question)
                row = result["rows"][0]
                self.assertEqual(row["count_recommended"], expected)
                self.assertEqual(row["count_selectedMae"], error)
                self.assertEqual("keepBaseline" in result["warnings"], baseline)
        with self.db.transaction(write=True) as db:
            db.execute("UPDATE flow_bucket SET gaps=1")
        self.assertIn(
            "needShift", ask(planner, branch, "Required stations")["warnings"]
        )
        self.assertFalse(ask(client, branch, "Pronóstico de entradas")["rows"])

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
                shift = uuid4().hex
                db.execute(
                    "INSERT INTO sales_shift VALUES(?,?,?,?,?,?,?,?,0,0,?,0)",
                    (
                        org,
                        branch,
                        self.register,
                        shift,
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
                for index, (action, amount) in enumerate(
                    (("purchase", net + 10), ("refund", -10))
                ):
                    db.execute(
                        """INSERT INTO sales_entry(seq,organization_id,branch_id,id,actor_id,register_id,shift_id,action,ts,day,timezone,currency,amount,cash,payments,items)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,'UYU',?,?,'{}','[]')""",
                        (
                            100 + 2 * week + index,
                            org,
                            branch,
                            uuid4().hex,
                            user,
                            self.register,
                            shift,
                            action,
                            stamp + index,
                            day.date().isoformat(),
                            str(zone),
                            amount,
                            amount,
                        ),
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
        # A newer calendar must not remove a spike from an earlier replay.
        day_key = target.date()
        initial = dict(issued=(day_key - timedelta(weeks=7)).isoformat(), schedule=1)
        recent = dict(
            issued=(day_key - timedelta(days=1)).isoformat(),
            schedule=1,
            excluded=[(day_key - timedelta(weeks=3)).isoformat()],
        )
        future = dict(issued=day_key.isoformat(), schedule=2)

        def replay(*snapshots: Row) -> Row:
            calendar = Forecast.model_validate(dict(snapshots=list(snapshots)))
            local = self.login(
                settings=config.model_copy(update={"forecasts": {branch: calendar}})
            )
            return ask(local, branch, question, evidence=True)

        historical = replay(initial, recent, future)
        self.assertEqual(historical["rows"][0]["baselineMae"], 400)
        self.assertEqual(historical["rows"][0]["calendarIssued"], recent["issued"])
        self.assertEqual(historical["rows"][0]["scheduleRevision"], 1)
        self.assertEqual(
            {r["calendarIssued"] for r in historical["evidence"]}, {initial["issued"]}
        )
        for calendars in (
            (recent,),
            (initial, recent | {"schedule": 2}),
            (initial, recent | {"excluded": [day_key.isoformat()]}),
            (initial | {"excluded": recent["excluded"]}, recent),
        ):
            self.assertFalse(replay(*calendars)["rows"])
        for calendars in ((recent, initial), (initial, initial)):
            with self.assertRaises(ValueError):
                replay(*calendars)
        with self.db.transaction(write=True) as db:
            db.execute(
                "UPDATE sales_day SET gross=gross+1,refunds=refunds+1 WHERE branch_id=? AND day=?",
                (branch, day.date().isoformat()),
            )
        self.assertFalse(ask(self.login(settings=config), branch, question)["rows"])
