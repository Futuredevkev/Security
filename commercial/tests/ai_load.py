"""Exercise the shared planner with synthetic, delayed CPU responses."""

import asyncio
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

from local_ai import Domain, Health, Plan, Planner, Scope


class Simulator:
    active = 0
    peak = 0

    async def select(self, question: str, allowed: Plan) -> str:
        """Simulate provider latency without generating any facts."""
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0.035)
            return allowed.value
        finally:
            self.active -= 1


async def measure(mode: str) -> None:
    """Run one or two clients for 45 seconds with no persistent data."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for name in ("security", "staff", "inference"):
            (root / name).write_bytes(b"0")
        provider = Simulator()
        start = time.monotonic()
        cpu = time.process_time()

        async def client(domain: Domain) -> None:
            scope = Scope(domain, "org", "site", "user", "session", "thread", "1")
            planner = Planner(
                domain,
                provider,
                root,
                lambda s, p: s == scope,
                lambda: Health(True, True, True, True, True),
                lambda s, o: None,
            )
            values = []
            while time.monotonic() - start < 45:
                before = time.monotonic()
                result = await planner.propose(scope, "¿Me mostrás el resumen de ayer?")
                assert result == (
                    Plan.EVENTS if domain == Domain.SECURITY else Plan.SALES
                )
                values.append((time.monotonic() - before) * 1000)
                await asyncio.sleep(0.04)
            q = statistics.quantiles(values[1:], n=100, method="inclusive")
            print(
                json.dumps(
                    dict(
                        domain=domain,
                        n=len(values),
                        first=values[0],
                        p50=q[49],
                        p95=q[94],
                        p99=q[98],
                    )
                )
            )
            assert q[94] < 250 and q[98] < 1000

        await asyncio.gather(*(client(d) for d in Domain if mode in ("both", d.value)))
        print("cpu seconds", time.process_time() - cpu, "peak", provider.peak)
        assert provider.peak == 1


if __name__ == "__main__":
    asyncio.run(measure(sys.argv[1]))
