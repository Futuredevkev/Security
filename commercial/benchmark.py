"""Repeatable synthetic administration benchmark. Never opens deployment files."""

import json
import platform
import secrets
import sqlite3
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr

from .api import create_app
from .db import Database
from .models import Settings


def main() -> None:
    """Measure indexed audit reads and concurrent durable creates through ASGI."""
    with tempfile.TemporaryDirectory() as tmp:
        origin = "https://bench.test"
        path = Path(tmp) / "temporary.db"
        token = secrets.token_urlsafe()
        settings = Settings(
            database=path,
            origin=origin,
            secret=SecretStr(secrets.token_urlsafe()),
            setup_token=SecretStr(token),
        )
        with TestClient(
            create_app(settings), base_url=origin, headers={"Origin": origin}
        ) as client:
            response = client.post(
                "/api/v1/setup",
                json={
                    "name": "Synthetic",
                    "username": "owner",
                    "token": token,
                    "password": secrets.token_urlsafe(),
                },
            )
            response.raise_for_status()
            identity = response.json()
            client.headers["X-CSRF-Token"] = identity["csrf"]
            db = Database(path)

            def operation(write: bool) -> float:
                started = time.perf_counter()
                if write:
                    result = client.post(
                        "/api/v1/businesses",
                        headers={"Idempotency-Key": str(uuid4())},
                        json={"name": uuid4().hex},
                    )
                else:
                    result = client.get("/api/v1/audit?limit=50")
                result.raise_for_status()
                return (time.perf_counter() - started) * 1000

            print(platform.system(), platform.python_version(), sqlite3.sqlite_version)
            for size in (1000, 10000, 100000):
                with db.transaction(write=True) as conn:
                    count = conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
                    conn.executemany(
                        """INSERT INTO audit(seq,organization_id,actor_id,action,resource_id,ts,request_id)
                        VALUES (?,?,?,'benchmark',?,0,?)""",
                        (
                            (
                                n,
                                identity["organization_id"],
                                identity["id"],
                                str(n),
                                uuid4().hex,
                            )
                            for n in range(count + 1, size + 1)
                        ),
                    )
                for write, workers in ((False, 1), (True, 4)):
                    for _ in range(5):
                        operation(write)
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        start = time.perf_counter()
                        elapsed = list(pool.map(operation, [write] * 100))
                        throughput = len(elapsed) / (time.perf_counter() - start)
                    p = statistics.quantiles(elapsed, n=100, method="inclusive")
                    print(
                        json.dumps(
                            {
                                "rows": size,
                                "operation": "create" if write else "page",
                                "workers": workers,
                                "requests_per_second": round(throughput, 1),
                                "ms_p50_p95_p99": [
                                    round(p[i], 2) for i in (49, 94, 98)
                                ],
                            }
                        )
                    )


if __name__ == "__main__":
    main()
