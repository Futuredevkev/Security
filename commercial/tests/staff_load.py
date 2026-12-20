"""Measure two independent staff sessions and reserve checkout capacity."""

import time
from concurrent.futures import ThreadPoolExecutor
from statistics import quantiles

from commercial.sales_benchmark import _seed
from commercial.tests.test_sales import Sales
from commercial.tests.test_staff_chat import ask


def measure() -> None:
    """Check exact totals and inclusive quantiles over isolated stores."""
    lab = Sales()
    try:
        lab.setUp()
        lab.member()
        clients = [lab.owner_session, lab.operator("owner")]
        start = 0
        for size in (100, 1000, 10000):
            for offset in range(start, size, 500):
                _seed(lab, offset, min(offset + 500, size))
            start = size

            def sample(i: int) -> tuple[float, float]:
                before = time.perf_counter()
                reply = ask(clients[i % 2], lab.branch_id, "Sales")
                middle = time.perf_counter()
                assert reply["rows"][0]["gross"] == size * 10000
                assert reply["rows"][0]["average"] == 10000
                assert lab.call("overview")["shift"]
                return (middle - before) * 1000, (time.perf_counter() - middle) * 1000

            with ThreadPoolExecutor(2) as pool:
                # Each client owns its cookie jar. Pair the two reads every round.
                pairs = [value for _ in range(50) for value in pool.map(sample, [0, 1])]
            for name, series in zip(("ask", "overview"), zip(*pairs)):
                q = quantiles(series, n=100, method="inclusive")
                print(size, name, *(round(q[k], 2) for k in (49, 94, 98)))
                assert q[94] < 250 and q[98] < 1000
    finally:
        lab.doCleanups()


if __name__ == "__main__":
    measure()
