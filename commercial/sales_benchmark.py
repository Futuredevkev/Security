"""Reproduce bounded synthetic HTTP measurements on a disposable sales database."""

import argparse
import hashlib
import shutil
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from .store import Row
from .tests.test_api import PASSWORD
from .tests.test_sales import Sales, SalesFixture


def _seed(fixture: SalesFixture, first: int, last: int) -> None:
    """Insert synthetic independent award histories and a day of ranking data."""
    org, branch = fixture.org, fixture.branch_id
    now = int(time.time())
    day = datetime.fromtimestamp(now, ZoneInfo("America/Montevideo")).date().isoformat()
    with fixture.db.transaction(write=True) as conn:
        rows = [
            (
                org,
                branch,
                f"{i:032x}",
                f"Member {i}",
                f"member {i}",
                now,
                hashlib.sha256(f"{i:032X}".encode()).hexdigest(),
            )
            for i in range(first, last)
        ]
        conn.executemany(
            """INSERT INTO customer(organization_id,branch_id,id,name,sort_key,created,digest,visits,language)
          VALUES(?,?,?,?,?,?,?,0,'en')""",
            rows,
        )
        conn.executemany(
            "INSERT INTO loyalty_member(organization_id,branch_id,id,balance) VALUES(?,?,?,10)",
            (r[:3] for r in rows),
        )
        conn.executemany(
            """INSERT INTO loyalty_link(organization_id,branch_id,host_branch_id,customer_id,member_id,segmentation)
          VALUES(?,?,?,?,?,1)""",
            ((org, branch, branch, r[2], r[2]) for r in rows),
        )
        conn.execute(
            """INSERT INTO sales_day(organization_id,branch_id,currency,day,gross,tickets,identified,remaining,valid)
           VALUES(?,?,'UYU',?,?,?,?,?,?) ON CONFLICT DO UPDATE SET gross=gross+excluded.gross,tickets=tickets+excluded.tickets,
           identified=identified+excluded.identified,remaining=remaining+excluded.remaining,valid=valid+excluded.valid""",
            (
                org,
                branch,
                day,
                len(rows) * 10000,
                len(rows),
                len(rows),
                len(rows) * 10000,
                len(rows),
            ),
        )
        conn.executemany(
            "INSERT INTO sales_cohort VALUES(?,?,'UYU',?,?,1,10000)",
            ((org, branch, day, r[2]) for r in rows),
        )
        previous = conn.execute(
            "SELECT coalesce(max(seq),0) FROM loyalty_movement"
        ).fetchone()[0]
        conn.execute(
            """WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<10)
           INSERT INTO loyalty_movement(organization_id,branch_id,host_branch_id,member_id,operation_id,kind,points,ts,source_id,version,detail,local_seq)
           SELECT organization_id,branch_id,branch_id,id,printf('%s.%d',id,i),'adjustment',1,?,id,1,
           '{"expires":9223372036854775807}',i FROM loyalty_member CROSS JOIN n WHERE id>=? AND id<?""",
            (now, rows[0][2], f"{last:032x}"),
        )
        conn.execute(
            """INSERT INTO loyalty_lot(seq,member_id,remaining,expires)
          SELECT seq,member_id,1,9223372036854775807 FROM loyalty_movement WHERE seq>?""",
            (previous,),
        )


def measure(maximum: int) -> None:
    """Grow synthetic ledgers and time real authorized register requests."""
    if shutil.disk_usage(tempfile.gettempdir()).free < max(2**30, maximum * 60000):
        raise RuntimeError("Insufficient scratch space")
    fixture = Sales()
    fixture.busy_retries = 2
    try:
        fixture.setUp()
        fixture.manage(
            "publish",
            config={
                "unit": 10000,
                "rewards": [
                    dict(id="gift", cost=2, kind="product", stock=10000, name="Gift")
                ],
            },
            version=0,
        )
        desks = [(fixture.desk, fixture.register)]
        start = 0
        for size, workers in (
            (100, 2),
            (1000, 2),
            (10000, 4),
            (100000, 8),
            (1000000, 16),
        ):
            if size > maximum:
                break
            while len(desks) < workers:
                name = f"cashier{len(desks)}"
                fixture.change(
                    "users",
                    username=name,
                    role="cashier",
                    password=PASSWORD,
                    branch_id=fixture.branch_id,
                )
                register = fixture.change(
                    "registers", branch_id=fixture.branch_id, name=name
                )["id"]
                client = fixture.operator(name)
                fixture.call("open", opening=0, client=client, register_id=register)
                desks.append((client, register))
            for i in range(start, size, 500):
                _seed(fixture, i, min(i + 500, size))
            start = size
            db = Path(fixture.config.database)
            print(
                "profiles",
                size,
                "desks",
                workers,
                "bytes",
                sum(p.stat().st_size for p in db.parent.glob(db.name + "*")),
            )

            def request(i: int) -> float:
                client, register = desks[i % workers]
                data: Row = dict(client=client, register_id=register)
                code = f"{size - 1 - i % size:032X}"
                if action == "purchase":
                    quote = fixture.call("preview", amount=10000, code=code, **data)
                    data.update(
                        amount=10000,
                        code=code,
                        expected_points=quote["points"],
                        reference=uuid4().hex,
                        payments=dict(card=10000),
                        version=quote["version"],
                        program_version=quote["program_version"],
                    )
                elif action == "account":
                    data.update(code=code)
                elif action == "redeem":
                    proof = fixture.manage("physical", customer_id=code.lower())["code"]
                    account = fixture.call("account", code=code, **data)
                    data.update(
                        code=code,
                        reward_id="gift",
                        version=account["version"],
                        program_version=1,
                        authorization=proof,
                    )
                elif action == "approve":
                    sale = fixture.call(
                        "purchase",
                        reference=uuid4().hex,
                        amount=10000,
                        payments={"card": 10000},
                        **data,
                    )
                    req = fixture.call(
                        "request",
                        kind="refund",
                        amount=10000,
                        target=sale["id"],
                        reason="Benchmark",
                        **data,
                    )
                    data = dict(client=fixture.owner_session, target=req["id"])
                else:
                    data = dict(client=fixture.owner_session)
                before = time.perf_counter()
                result = fixture.call(action, **data)
                elapsed = (time.perf_counter() - before) * 1000
                if action == "ranking" and len(result["items"]) != 50:
                    raise RuntimeError("Incomplete ranking")
                if action == "purchase" and result["points"] != 1:
                    raise RuntimeError("Unexpected credit")
                return elapsed

            for action in (
                "account",
                "purchase",
                "redeem",
                "approve",
                "report",
                "ranking",
            ):
                reads = action in ("account", "report", "ranking")
                samples = 20 if reads else 100
                previous_retries = fixture.retries.qsize()
                for i in range(3):
                    request(i + samples)
                then = time.perf_counter()
                with ThreadPoolExecutor(1 if reads else workers) as pool:
                    values = list(pool.map(request, range(samples)))
                cuts = statistics.quantiles(values, n=100, method="inclusive")
                print(
                    action,
                    samples,
                    [round(cuts[i], 2) for i in (49, 94, 98)],
                    "flows/s",
                    round(samples / (time.perf_counter() - then), 2),
                    "503 retries including setup and warmup",
                    fixture.retries.qsize() - previous_retries,
                )
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profiles",
        type=int,
        choices=(100, 1000, 10000, 100000, 1000000),
        default=1000,
    )
    measure(parser.parse_args().profiles)
