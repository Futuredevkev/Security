"""Measure the authorized capacity projection alongside a register read."""

import time
from statistics import quantiles

from commercial.insights.service_capacity import QueueSample
from commercial.tests.test_local_ai import Contract
from commercial.tests.test_sales import Sales
from commercial.tests.test_staff_chat import ask


def measure() -> None:
    """Hold the synthetic station capacity and arrival ramp constant."""
    lab = Sales()
    try:
        lab.setUp()
        sample = QueueSample(
            end=int(time.time()),
            stations=1,
            waiting=10,
            arrivals=[7] * 3,
            served=[5] * 3,
            abandoned=[1] * 3,
            capacity=60,
            complete=True,
        )
        client = lab.login(
            settings=lab.config.model_copy(update={"queues": {lab.branch_id: sample}})
        )
        start = time.monotonic()
        cpu = time.process_time()
        samples = []
        while time.monotonic() - start < 42:
            before = time.monotonic()
            result = ask(client, lab.branch_id, "Required stations")
            middle = time.monotonic()
            assert [r["queueEnd"] for r in result["rows"]] == [13, 0]
            assert lab.call("overview")["shift"]
            samples.append(
                ((middle - before) * 1000, (time.monotonic() - middle) * 1000)
            )
            if len(samples) == 30:
                # Exercise simulated outage, recovery and cross-domain
                # contention inside the recording window, outside read timings.
                for method in ("test_probe", "test_limits", "test_concurrency"):
                    Contract(method).debug()
            time.sleep(0.15)
        assert len(samples) >= 30
        for k, series in zip(("staff", "overview"), zip(*samples)):
            q = quantiles(series[1:], n=100, method="inclusive")
            print(k, len(series), series[0], q[49], q[94], q[98])
        print("cpu", time.process_time() - cpu)
    finally:
        lab.doCleanups()


if __name__ == "__main__":
    measure()
