"""Compare two simultaneous register sessions on disposable synthetic data."""

import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from commercial.sales_benchmark import _seed
from commercial.store import Row
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_sales import Sales


def measure(enabled: bool) -> None:
    """Record 100 HTTP latencies per operation at three database sizes."""
    fixture = Sales()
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
        for size in [100, 1000, 10000]:
            for i in range(start, size, 500):
                _seed(fixture, i, min(size, i + 500))
            start = size

            def sample(index: int) -> list[float]:
                client, desk = desks[index]
                result = []
                for _ in range(50):
                    before = time.perf_counter()
                    if action == "list":
                        queue = client.post(
                            ROOT + "sales/orders",
                            json=dict(
                                branch_id=branch, register_id=desk, action=action
                            ),
                            headers={"Idempotency-Key": str(uuid4())},
                        )
                        queue.raise_for_status()
                        fixture.assertEqual(len(queue.json()["items"]), 50)
                    elif action == "purchase":
                        options: Row = (
                            {"credit": {"mode": "collective"}} if enabled else {}
                        )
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
                    result.append((time.perf_counter() - before) * 1000)
                return result

            with ThreadPoolExecutor(2) as pool:
                for action in (
                    ["overview", "purchase", "list"]
                    if enabled
                    else ["overview", "purchase"]
                ):
                    values = sum(pool.map(sample, range(2)), [])
                    cuts = statistics.quantiles(values, n=100, method="inclusive")
                    print(
                        size,
                        action,
                        *[round(cuts[i], 2) for i in (49, 94, 98)],
                        flush=True,
                    )
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    measure(True)
