"""Measure comparable staff reads independently of the customer profile count."""

import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from commercial.sales_benchmark import _seed
from commercial.tests.test_api import ROOT
from commercial.tests.test_incentives import Incentives


def measure() -> None:
    """Time two concurrent readers on three equivalent synthetic tasks."""
    f = Incentives()
    try:
        f.setUp()
        f.member()
        members = [*f.ids[:2], f.user["id"]]
        clients = [f.first, f.second, f.desk]
        now = int(time.time())
        yesterday = datetime.fromtimestamp(
            now, ZoneInfo("America/Montevideo")
        ) - timedelta(days=1)
        f.rules.update(
            members=members,
            cycle="weekly",
            start=yesterday.date().isoformat(),
            budget=20000,
        )
        with patch("commercial.incentives.time") as clock:
            clock.time.return_value = now - 4000
            f.launch()
            for person in clients:
                f.send("join", person)
        for i in range(3):
            ticket = f.call(
                "purchase",
                reference=f"TEST-{i}",
                amount=10000,
                payments=dict(cash=10000),
                credit=dict(
                    mode="shared",
                    shares=dict(zip(members, [4000, 3000, 3000], strict=True)),
                ),
            )
            for version, person in enumerate(clients, 1):
                f.credit(person, "accept", id=ticket["id"], version=version)
        with patch("commercial.incentives.time") as clock:
            clock.time.return_value = now + 600
            for person in clients:
                f.send(
                    "record",
                    person,
                    span=dict(
                        start=now - 3900,
                        end=now + 300,
                        rest=10,
                        task="desk",
                        opportunity="standard",
                    ),
                )
                f.send("validate", ref=f.send("view")["shifts"][-1]["ref"])

        def sample(client: TestClient) -> list[float]:
            timings = []
            for _ in range(50):
                before = time.perf_counter()
                response = client.post(
                    ROOT + "team/incentives",
                    json=dict(branch_id=f.branch_id, action="view", **f.plan),
                    headers={"Idempotency-Key": str(uuid4())},
                )
                response.raise_for_status()
                f.assertEqual(response.json()["people"][members[0]]["ranks"]["net"], 1)
                timings.append((time.perf_counter() - before) * 1000)
            return timings

        previous = 0
        with ThreadPoolExecutor(2) as pool:
            for size in (100, 1000, 10000):
                for start in range(previous, size, 500):
                    _seed(f, start, min(size, start + 500))
                previous = size
                samples = sum(pool.map(sample, [f.owner_session, f.lead]), [])
                cuts = statistics.quantiles(samples, n=100, method="inclusive")
                print(size, *[round(cuts[i], 2) for i in (49, 94, 98)], flush=True)
    finally:
        f.doCleanups()


if __name__ == "__main__":
    measure()
