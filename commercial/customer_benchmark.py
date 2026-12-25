"""Measure synthetic customer HTTP workflows in a disposable local database."""

import hashlib
import shutil
import statistics
import tempfile
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from commercial.tests.test_api import ROOT, AdministrationFixture


def _seed(fixture: AdministrationFixture, branch: str, start: int, stop: int) -> None:
    # Generate ten timeline entries per alias without timing fixture ingestion.
    scope = (fixture.org, branch)
    actor = fixture.identity["id"]
    with fixture.db.transaction(write=True) as conn:
        for index in range(start, stop):
            target = f"{index:032x}"
            alias = f"Person {index:06}"
            digest = hashlib.sha256(target.upper().encode()).hexdigest()
            conn.execute(
                """INSERT INTO customer
                (organization_id,branch_id,id,name,sort_key,language,created,version,
                 visits,digest,count,last) VALUES(?,?,?,?,?,'en',1,9,1,?,8,8000)""",
                (*scope, target, alias, alias.lower(), digest),
            )
            conn.executemany(
                """INSERT INTO customer_event
                (organization_id,branch_id,customer_id,seq,action,ts,actor_id,notice,decision)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    (
                        *scope,
                        target,
                        seq,
                        action,
                        ts,
                        actor,
                        notice,
                        1 if notice else None,
                    )
                    for seq, action, ts, notice in [
                        (2, "registry", 1, "registry-v1"),
                        (3, "consent", 1, "visits-v1"),
                        *((i * 2 + 2, "visit", i * 1000, None) for i in range(1, 9)),
                    ]
                ),
            )


def main() -> None:
    """Report latency including session checks, access audit and SQLite commits."""
    if shutil.disk_usage(tempfile.gettempdir()).free < 3 * 1024**3:
        raise RuntimeError("At least 3 GiB of temporary space required")
    fixture = AdministrationFixture()
    try:
        fixture.setUp()
        branch = fixture.branch()
        config = fixture.settings.model_copy(update={"customers": True})
        clients = [fixture.login(settings=config) for _ in range(4)]
        start = 0
        for size in (1000, 10000, 100000):
            for offset in range(start, size, 1000):
                _seed(fixture, branch, offset, offset + 1000)
            print("profiles", size, "bytes", Path(config.database).stat().st_size)

            def request(i: int) -> float:
                client = clients[i % 4]
                began = time.perf_counter()
                if action == "search":
                    operation = "read"
                    fields: dict[str, object] = {
                        "prefix": f"Person {(size - 100) // 100:04}"
                    }
                else:
                    operation = "write"
                    fields = {
                        "version": 9,
                        "confirmed": True,
                        "code": f"{size - i - 1:032X}",
                    }
                response = client.post(
                    ROOT + "customers/" + operation,
                    headers={"Idempotency-Key": str(uuid4())},
                    json={"action": action, "branch_id": branch, **fields},
                )
                response.raise_for_status()
                if action == "search" and len(response.json()["items"]) != 25:
                    raise RuntimeError("Unexpected result size")
                return (time.perf_counter() - began) * 1000

            for action, workers in (("search", 1), ("visit", 4)):
                began = time.perf_counter()
                with ThreadPoolExecutor(workers) as pool:
                    samples = list(pool.map(request, range(100)))
                elapsed = time.perf_counter() - began
                cuts = statistics.quantiles(samples, n=100, method="inclusive")
                print(
                    action,
                    "ms",
                    [round(cuts[i], 2) for i in (49, 94, 98)],
                    "requests/s",
                    round(100 / elapsed, 1),
                )
            action = "search"
            tracemalloc.start()
            for i in range(20):
                request(i)
            print("search traced peak", tracemalloc.get_traced_memory()[1])
            tracemalloc.stop()
            start = size
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
