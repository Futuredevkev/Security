"""Compare two simultaneous register sessions on disposable synthetic data."""

import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from httpx2 import HTTPStatusError

from commercial.sales_benchmark import _seed
from commercial.store import Row
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_sales import Sales


def measure(enabled: bool, *, mixed: bool = False) -> None:
    """Record 100 HTTP latencies per operation at three database sizes."""
    fixture = Sales()
    fixture.busy_retries = 0
    try:
        fixture.setUp()
        fixture.member()
        branch = fixture.branch_id
        fixture.change(
            "users",
            username="backup",
            password=PASSWORD,
            role="cashier",
            branch_id=branch,
        )
        second = fixture.operator("backup")
        register = fixture.change("registers", name="Backup", branch_id=branch)["id"]
        fixture.call("open", client=second, register_id=register, opening=0)
        desks = [(fixture.desk, fixture.register), (second, register)]
        if enabled:
            fixture.owner_session.post(
                ROOT + "sales/orders",
                json=dict(
                    branch_id=branch,
                    action="configure",
                    rules=dict(orders=True, attribution=True),
                ),
                headers={"Idempotency-Key": str(uuid4())},
            ).raise_for_status()
            fixture.change(
                "users",
                username="seller",
                password=PASSWORD,
                role="seller",
                branch_id=branch,
            )
            seller = fixture.operator("seller")
            for _ in range(50):
                draft = seller.post(
                    ROOT + "sales/orders",
                    headers={"Idempotency-Key": str(uuid4())},
                    json=dict(
                        branch_id=branch,
                        action="save",
                        draft=dict(
                            currency="UYU",
                            credit=dict(mode="collective"),
                            items=[
                                dict(sku="A", quantity=2, amount=60000),
                                dict(sku="B", quantity=1, amount=40000),
                            ],
                        ),
                    ),
                )
                draft.raise_for_status()
                seller.post(
                    ROOT + "sales/orders",
                    headers={"Idempotency-Key": str(uuid4())},
                    json=dict(
                        branch_id=branch,
                        action="send",
                        version=1,
                        id=draft.json()["id"],
                    ),
                ).raise_for_status()
        start = 0

        active = fixture.db
        with active.transaction() as conn:
            campaigns = (
                enabled and conn.execute("PRAGMA user_version").fetchone()[0] >= 12
            )
        cid = ""
        if campaigns:
            from commercial.tests.test_campaigns import edition

            for version, step in enumerate(("draft", "simulate", "approve")):
                payload: Row = (
                    dict(rules=edition("gift"))
                    if not version
                    else dict(id=cid, version=version)
                )
                reply = fixture.owner_session.post(
                    ROOT + "sales/campaigns",
                    json=dict(branch_id=branch, action=step, **payload),
                    headers={"Idempotency-Key": str(uuid4())},
                )
                reply.raise_for_status()
                cid = reply.json()["id"]
        reviewers = [fixture.owner_session, fixture.operator("owner")]
        for size in [100, 1000, 10000]:
            for i in range(start, size, 500):
                _seed(fixture, i, min(size, i + 500))
            with active.transaction(write=True) as conn:
                conn.executemany(
                    """INSERT INTO sales_entry(seq,organization_id,branch_id,id,actor_id,action,ts,day,timezone,currency,member_id,amount,cash,payments,items)
                 VALUES(?,?,?,?,?,'purchase',unixepoch(),date('now','-3 hours'),'America/Montevideo','UYU',?,10000,10000,'{"cash":10000}','[]')""",
                    (
                        (
                            size * 1000 + i,
                            fixture.org,
                            branch,
                            uuid4().hex,
                            fixture.identity["id"],
                            f"{i:032x}",
                        )
                        for i in range(start, size)
                    ),
                )
            start = size

            def request(action: str, index: int) -> None:
                client, desk = desks[index]
                if action == "ranking":
                    fixture.call("ranking", client=reviewers[index])
                elif action == "review":
                    review = reviewers[index].post(
                        ROOT + "sales/campaigns",
                        json=dict(branch_id=branch, action="review", id=cid, version=3),
                        headers={"Idempotency-Key": str(uuid4())},
                    )
                    review.raise_for_status()
                    fixture.assertEqual(len(review.json()["plan"]["scores"]), size)
                elif action == "list":
                    queue = client.post(
                        ROOT + "sales/orders",
                        json=dict(branch_id=branch, register_id=desk, action=action),
                        headers={"Idempotency-Key": str(uuid4())},
                    )
                    queue.raise_for_status()
                    fixture.assertEqual(len(queue.json()["items"]), 50)
                elif action == "purchase":
                    options: Row = {"credit": {"mode": "collective"}} if enabled else {}
                    fixture.call(
                        action,
                        client=client,
                        register_id=desk,
                        reference=uuid4().hex,
                        amount=100000,
                        payments=dict(cash=30000, card=70000),
                        **options,
                    )
                else:
                    fixture.call(action, client=client, register_id=desk)

            def sample(index: int, actions: list[str]) -> dict[str, list[float]]:
                result: dict[str, list[float]] = {name: [] for name in actions}
                for _ in range(50):
                    for action in actions:
                        before = time.perf_counter()
                        try:
                            request(action, index)
                        except (AssertionError, HTTPStatusError) as exc:
                            print(
                                "failure", size, action, type(exc).__name__, flush=True
                            )
                            raise
                        result[action].append((time.perf_counter() - before) * 1000)
                return result

            def report(name: str, times: list[float]) -> None:
                cuts = statistics.quantiles(times, n=100, method="inclusive")
                print(
                    size, name, *[round(cuts[i], 2) for i in (49, 94, 98)], flush=True
                )

            if campaigns and size == 10000:
                before = time.perf_counter()
                response = reviewers[0].post(
                    ROOT + "sales/campaigns",
                    json=dict(branch_id=branch, action="review", id=cid, version=3),
                    headers={"Idempotency-Key": str(uuid4())},
                )
                response.raise_for_status()
                received = time.perf_counter()
                body = response.json()
                decoded = time.perf_counter()
                json.dumps(body, separators=(",", ":"))
                print(
                    "review bytes, HTTP, decode, reencode ms",
                    len(response.content),
                    *[
                        round(1000 * t, 2)
                        for t in (
                            received - before,
                            decoded - received,
                            time.perf_counter() - decoded,
                        )
                    ],
                    flush=True,
                )
                fixture.assertEqual(
                    body["plan"]["scores"], {f"{i:032x}": 10000 for i in range(size)}
                )
                fixture.assertEqual(set(body["plan"]["ranks"].values()), {1})

            actions = ["overview", "purchase"]
            if enabled:
                actions.extend(["list", "ranking"])
            if campaigns:
                actions.append("review")
            if mixed:
                with ThreadPoolExecutor(4) as pool:
                    jobs = [
                        pool.submit(sample, i, group)
                        for group in (["purchase", "list"], ["ranking", "review"])
                        for i in range(2)
                    ]
                    for action in actions[1:]:
                        report(
                            action,
                            [t for job in jobs for t in job.result().get(action, [])],
                        )
            else:
                with ThreadPoolExecutor(2) as pool:
                    for action in actions:
                        jobs = [pool.submit(sample, i, [action]) for i in range(2)]
                        report(
                            action, [t for job in jobs for t in job.result()[action]]
                        )
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    measure(True)
