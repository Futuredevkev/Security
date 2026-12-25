"""Reproducible single-writer flow and historical read benchmark."""

import platform
import sqlite3
import tempfile
import time
import tracemalloc
from datetime import date
from pathlib import Path

from ..db import Database
from ..models import Settings
from ..mqtt import Observation
from ..service import Service
from ..store import Store
from .engine import Engine
from .report import Window, history


def percentiles(values: list[float]) -> list[float]:
    """Nearest-rank p50, p95 and p99 in milliseconds for 100 samples."""
    return [round(sorted(values)[i] * 1000, 3) for i in (49, 94, 98)]


def run(path: Path) -> None:
    """Generate fresh synthetic identities and validate an independent count."""
    db = Database(path)
    db.migrate()
    with db.transaction(write=True) as conn:
        store = Store(conn)
        org = store.provision("Demo", "test", "unused")
        business = store.insert("businesses", org, {"name": "Demo"})
        branch = store.insert(
            "branches", org, {"name": "Test", "business_id": business["id"]}
        )
        device = store.insert(
            "installations", org, {"name": "Test", "branch_id": branch["id"]}
        )["id"]
    settings = Settings.model_validate(
        dict(
            database=path,
            origin="https://test.example",
            secret="x" * 32,
            insights={},
            mqtt=dict(
                organization_id=org,
                installation_id=device,
                host="broker.test",
                topic_prefix="test",
                cameras=["primary"],
                username="observer",
                password="test",
            ),
        )
    )
    service = Service(settings)
    engine = Engine(service, lambda: True)
    base = 1780300800
    with service.store(write=True) as store:
        store.set_enabled(org, device, service.source_id, True)
        store.conn.execute(
            "INSERT INTO access_revision VALUES(?,?,?,1,?,'primary','A','B','Door',1,0,?,1)",
            (org, device, "a" * 32, service.source_id, base),
        )
    print(
        platform.python_version(),
        sqlite3.sqlite_version,
        "baseline bytes",
        path.stat().st_size,
    )
    writes: list[float] = []
    reads: list[float] = []
    tracemalloc.start()
    start = time.perf_counter()
    for i in range(105):
        now = base + 300 * i
        batch = [
            Observation(
                org,
                device,
                1,
                "primary",
                str(i * 25 + n),
                "person",
                now + step,
                False,
                (zone,),
                "end" if step == 3 else "update",
                now + step,
            )
            for step, zone in enumerate("ABBA")
            for n in range(25)
        ]
        t = time.perf_counter()
        engine.process(batch, now + 4)
        writes.append(time.perf_counter() - t)
        if i in (4, 54, 104):
            print(
                "batches",
                i + 1,
                "db bytes",
                path.stat().st_size,
                "traced bytes",
                tracemalloc.get_traced_memory(),
            )
    with db.transaction(write=True) as conn:
        assert conn.execute("SELECT count(*) FROM crossing").fetchone()[0] == 5250
        assert tuple(
            conn.execute(
                "SELECT sum(entries),sum(exits),sum(visits) FROM flow_bucket"
            ).fetchone()
        ) == (2625, 2625, 2625)
        conn.executemany(
            "INSERT INTO flow_bucket(organization_id,installation_id,access_id,version,ts,entries) VALUES(?,?,?,1,?,1)",
            ((org, device, "a" * 32, base - 300 * i) for i in range(1, 10001)),
        )
    tracemalloc.stop()
    window = Window(installation_id=device, days=40, end=date(2026, 6, 2))
    for i in range(105):
        t = time.perf_counter()
        with db.transaction() as conn:
            report = history(conn, org, window, "America/Montevideo", 0)
            assert report["summary"]["entries"] == 12625
        reads.append(time.perf_counter() - t)
    elapsed = time.perf_counter() - start
    tracemalloc.start()
    with db.transaction() as conn:
        history(conn, org, window, "America/Montevideo", 0)
    print("history traced peak bytes", tracemalloc.get_traced_memory()[1])
    tracemalloc.stop()
    print(
        "write ms",
        percentiles(writes[5:]),
        "history ms",
        percentiles(reads[5:]),
        "elapsed seconds",
        round(elapsed, 2),
        "final bytes",
        path.stat().st_size,
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder) / "synthetic.db")
