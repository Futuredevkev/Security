"""Measure query plans, page query counts, photo memory, and outbox dispatch budgets.

Runs exclusively on disposable synthetic data with fake transports and prints a
machine-readable JSON summary so local runs can be reproduced and audited.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
import time
import tracemalloc
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from commercial import portal, reward_notices
from commercial.campaign_rules import Rules
from commercial.contact_preferences import ExternalChannel, VerificationDelivery
from commercial.db import Database
from commercial.private_crypto import init_keyring_file
from commercial.reward_notices import (
    ChannelMaturity,
    DispatchMessage,
    NoticeTransport,
    TransportResult,
)
from commercial.service import Service
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture
from commercial.tests.test_private_photo import _make_jpeg_with_exif_gps


def _quantiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    if len(values) == 1:
        v = round(values[0], 2)
        return {"p50": v, "p95": v, "p99": v, "max": v}
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    return {
        "p50": round(cuts[49], 2),
        "p95": round(cuts[94], 2),
        "p99": round(cuts[98], 2),
        "max": round(max(values), 2),
    }


class _DelayedTransport:
    """Synthetic external transport simulating bounded network latency outside DB locks."""

    def __init__(self, delay_ms: float = 5.0) -> None:
        self.name = "bench_smtp"
        self.maturity: ChannelMaturity = "locally_tested"
        self.delay_s = delay_ms / 1000.0
        self.count = 0

    def send(self, message: DispatchMessage) -> TransportResult:
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        self.count += 1
        return TransportResult(
            outcome="provider_accepted",
            provider_name=self.name,
            reason="accepted",
            provider_ref=f"bench:{self.count}:{message.dispatch_id[:10]}",
            http_status=200,
        )

    def reconcile(
        self,
        *,
        organization_id: str,
        channel: ExternalChannel,
        idempotency_key: str,
        provider_ref: str | None,
    ) -> TransportResult | None:
        return None


def measure_rewards() -> dict[str, Any]:
    """Execute query-plan, pagination, photo-memory, and outbox-backlog benchmarks."""
    fixture = PortalFixture()
    fixture.setUp()
    try:
        photos_dir = fixture.settings.database.parent / "bench_photos"
        keyring_file = fixture.settings.database.parent / "bench_keyring.json"
        init_keyring_file(keyring_file, "k1")
        deliveries: list[VerificationDelivery] = []
        cfg = fixture.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring_file=keyring_file,
                private_photos_dir=photos_dir,
            )
        )
        fixture.config = cfg
        fixture.staff = fixture.login(settings=cfg)
        fixture.prepare()

        # Enable email dispatch (live_mode=False rehearsal=False, fast ramp=25 for backlog drain).
        pol = fixture.staff.post(
            ROOT + "rewards/notices/read",
            json=dict(action="policy", branch_id=fixture.branch_id),
        ).json()["policy"]
        fixture.staff.post(
            ROOT + "rewards/notices/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="configure_policy",
                branch_id=fixture.branch_id,
                version=pol["version"],
                dispatcher_enabled=True,
                paused=False,
                rehearsal=False,
                email_enabled=True,
                per_customer_daily_cap=20,
                per_org_hourly_cap=1000,
                reconnect_ramp_per_tick=25,
            ),
        ).raise_for_status()

        # Publish version 2 of loyalty program with 1000 stock so 200 awards reserve cleanly.
        with fixture.db.transaction() as conn:
            prog = conn.execute(
                "SELECT config FROM loyalty_program WHERE organization_id=? AND branch_id=? ORDER BY version DESC LIMIT 1",
                (fixture.org, fixture.branch_id),
            ).fetchone()
            assert prog is not None
            prog_cfg = json.loads(prog[0])
        for r in prog_cfg["rewards"]:
            r["stock"] = 1000
        fixture.staff_action("publish", version=1, config=prog_cfg)

        members: list[tuple[TestClient, str]] = []
        for idx in range(50):
            inv = fixture.staff_action("invite")["code"]
            client = TestClient(
                portal.create_app(cfg, verification_sender=deliveries.append),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
            client.__enter__()
            fixture.addCleanup(client.__exit__, None, None, None)
            num = f"{1000 + idx:04d}" * 4
            reg = client.post(
                ROOT + "register",
                json=dict(
                    number=num,
                    password=PASSWORD,
                    code=inv,
                    consent=True,
                    profile=dict(name=f"BenchMember{idx:03d}", language="es-UY"),
                    visits=False,
                ),
            )
            reg.raise_for_status()
            client.headers["X-CSRF-Token"] = reg.json()["csrf"]
            client.post(
                ROOT + "account",
                json=dict(action="join", version=2, confirmed=True, segmentation=True),
            ).raise_for_status()
            client.post(
                ROOT + "account",
                json=dict(
                    action="private_update",
                    password=PASSWORD,
                    version=0,
                    greeting_name=f"Winner{idx:03d}",
                    email=f"winner{idx:03d}@example.test",
                    timezone="America/Montevideo",
                    preferred_channel="email",
                ),
            ).raise_for_status()
            deliveries.clear()
            vreq = client.post(
                ROOT + "account",
                json=dict(
                    action="contact_verify_request",
                    password=PASSWORD,
                    destination_type="email",
                    channel="email",
                ),
            ).json()
            client.post(
                ROOT + "account",
                json=dict(
                    action="contact_verify_confirm",
                    challenge_id=vreq["challenge_id"],
                    code=deliveries[-1].code,
                ),
            ).raise_for_status()
            client.post(
                ROOT + "account",
                json=dict(
                    action="contact_consent_set",
                    password=PASSWORD,
                    decisions=[
                        dict(
                            purpose="award_available",
                            channel="email",
                            granted=True,
                            notice_version="notice-award-available-v1",
                            expected_version=0,
                        )
                    ],
                ),
            ).raise_for_status()
            with fixture.db.transaction() as conn:
                cid_cust = str(
                    conn.execute(
                        "SELECT customer_id FROM portal_account WHERE number=?",
                        (num,),
                    ).fetchone()[0]
                )
            members.append((client, cid_cust))

        # Launch 4 editions of 50 winners each -> 200 queued notices backlog!
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        campaign_ids: list[str] = []
        for ed_idx in range(4):
            cid = str(
                command(
                    fixture,
                    "draft",
                    rules={
                        **edition(),
                        "notice_mode": "automatic",
                        "budget": 1000,
                        "prizes": [
                            dict(reward="tea", kind="top", threshold=60, cost=10)
                        ],
                    },
                )["id"]
            )
            command(fixture, "simulate", id=cid, version=1)
            command(fixture, "approve", id=cid, version=2)
            for client, _ in members:
                code = client.post(
                    ROOT + "account", json=dict(action="present")
                ).json()["code"]
                prev = fixture.staff_action(
                    "preview", amount=10000 + ed_idx * 100, code=code
                )
                fixture.staff_action(
                    "purchase",
                    reference=uuid4().hex,
                    amount=10000 + ed_idx * 100,
                    expected_points=prev["points"],
                    code=code,
                    version=prev["version"],
                    program_version=2,
                    payments={"cash": 10000 + ed_idx * 100},
                )
            with patch("commercial.campaigns.time") as clock:
                clock.time.return_value = due + 1 + ed_idx
                command(fixture, "close", id=cid, version=3)
            campaign_ids.append(cid)

        # 2. EXPLAIN QUERY PLAN for hot queries.
        plans: dict[str, list[str]] = {}
        queries = {
            "notice_queue_branch": (
                "SELECT id FROM reward_notice WHERE organization_id=? AND branch_id=? ORDER BY updated_ts DESC LIMIT 26",
                (fixture.org, fixture.branch_id),
            ),
            "portal_inbox_unread": (
                "SELECT count(*) FROM reward_portal_notice WHERE organization_id=? AND branch_id=? AND customer_id=? AND status='active' AND read_ts IS NULL",
                (fixture.org, fixture.branch_id, members[0][1]),
            ),
            "dispatch_claim_probe": (
                "SELECT id FROM reward_notice_dispatch WHERE state='queued' AND next_attempt_ts<=? ORDER BY next_attempt_ts ASC LIMIT 25",
                (due + 86400,),
            ),
            "private_profile_pk": (
                "SELECT version FROM customer_private_profile WHERE organization_id=? AND branch_id=? AND customer_id=?",
                (fixture.org, fixture.branch_id, members[0][1]),
            ),
            "push_active_lookup": (
                "SELECT id FROM customer_push_subscription WHERE organization_id=? AND branch_id=? AND customer_id=? AND state='active'",
                (fixture.org, fixture.branch_id, members[0][1]),
            ),
            "voucher_active_lookup": (
                "SELECT id FROM campaign_award_voucher WHERE award_id=? AND state='active'",
                ("0" * 32,),
            ),
        }
        with fixture.db.transaction() as conn:
            for name, (sql, params) in queries.items():
                rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
                plans[name] = [str(r[3]) for r in rows]

        # 3. Measure SQL query counts per page (prove zero N+1 private profile / photo reads!).
        query_counts: dict[str, dict[str, int]] = {}
        orig_connect = Database._connect

        def _count_queries(label: str, fn: Any) -> None:
            sql_log: list[str] = []

            @contextmanager
            def _traced_connect(
                self_db: Database, mode: str = "ro"
            ) -> Iterator[sqlite3.Connection]:
                with orig_connect(self_db, mode) as conn:
                    conn.set_trace_callback(sql_log.append)
                    yield conn

            with patch.object(Database, "_connect", _traced_connect):
                fn()
            query_counts[label] = {
                "total_sql": len(sql_log),
                "private_profile_reads": sum(
                    1 for s in sql_log if "customer_private_profile" in s
                ),
                "private_photo_reads": sum(
                    1 for s in sql_log if "customer_private_photo" in s
                ),
            }

        _count_queries(
            "campaign_review_50_awards",
            lambda: command(fixture, "review", id=campaign_ids[0], version=4),
        )
        _count_queries(
            "notice_queue_page_25",
            lambda: fixture.staff.post(
                ROOT + "rewards/notices/read",
                json=dict(action="queue", branch_id=fixture.branch_id),
            ).raise_for_status(),
        )
        _count_queries(
            "private_profile_single_on_demand",
            lambda: fixture.staff.post(
                ROOT + "customers/private/read",
                json=dict(
                    action="summary",
                    branch_id=fixture.branch_id,
                    customer_id=members[0][1],
                    purpose="award_contact",
                ),
            ).raise_for_status(),
        )

        # 4. Photo upload sanitization + encryption latency & peak memory (20 high-res EXIF JPEGs).
        sample_jpeg = _make_jpeg_with_exif_gps(1200, 900)
        photo_ms: list[float] = []
        tracemalloc.start()
        for idx in range(20):
            client, _ = members[idx]
            t_start = time.perf_counter()
            prep = client.post(
                ROOT + "account",
                json=dict(
                    action="private_photo_prepare",
                    password=PASSWORD,
                    version=0,
                    confirmed=True,
                ),
            ).json()
            up = client.put(
                ROOT + "account/photo",
                content=sample_jpeg,
                headers={
                    "Content-Type": "image/jpeg",
                    "Content-Length": str(len(sample_jpeg)),
                    "X-Photo-Upload-Token": prep["upload_token"],
                },
            )
            up.raise_for_status()
            photo_ms.append((time.perf_counter() - t_start) * 1000.0)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        # 5. Drain 200 queued notices in bounded batches of 25 WHILE concurrent POS runs!
        midday = int(
            datetime.fromtimestamp(due + 86400, tz=ZoneInfo("America/Montevideo"))
            .replace(hour=14, minute=0, second=0)
            .timestamp()
        )
        delayed = _DelayedTransport(delay_ms=4.0)
        transports: dict[ExternalChannel, NoticeTransport] = {"email": delayed}
        batch_ms: list[float] = []
        pos_ms: list[float] = []
        service = Service(cfg)

        def _drain_all() -> int:
            total = 0
            tick = 0
            while True:
                t0 = time.perf_counter()
                processed = reward_notices.dispatch_batch(
                    service,
                    transports=transports,
                    worker_id=f"bench-{tick}",
                    now_fn=lambda: midday + tick,
                    max_batch=25,
                )
                elapsed = (time.perf_counter() - t0) * 1000.0
                if processed == 0:
                    break
                batch_ms.append(elapsed)
                total += processed
                tick += 1
            return total

        def _concurrent_pos() -> None:
            for _ in range(50):
                t0 = time.perf_counter()
                fixture.staff_action(
                    "purchase",
                    reference=uuid4().hex,
                    amount=15000,
                    payments={"cash": 15000},
                )
                pos_ms.append((time.perf_counter() - t0) * 1000.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            drain_fut = pool.submit(_drain_all)
            pos_fut = pool.submit(_concurrent_pos)
            total_drained = drain_fut.result()
            pos_fut.result()

        # 6. Crash / restart lease recovery latency across 50 simulated stale in-flight leases.
        with fixture.db.transaction(write=True) as conn:
            conn.execute(
                """UPDATE reward_notice_dispatch
                   SET state='sending', lease_owner='crashed-worker',
                       lease_expires_ts=?
                   WHERE id IN (SELECT id FROM reward_notice_dispatch LIMIT 50)""",
                (midday - 10,),
            )
        t_rec = time.perf_counter()
        with fixture.db.transaction(write=True) as conn:
            recovered = reward_notices._recover_expired_leases_in_tx(conn, midday + 100)
        recovery_ms = round((time.perf_counter() - t_rec) * 1000.0, 2)

        # 7. Attempt retention pruning latency across 200 historical attempt rows.
        with fixture.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice_attempt SET started_ts=?, finished_ts=?",
                (midday - 120 * 86400, midday - 120 * 86400),
            )
        t_prune = time.perf_counter()
        with fixture.db.transaction(write=True) as conn:
            pruned = reward_notices.prune_old_attempts_in_tx(
                conn, fixture.org, now_ts=midday + 200
            )
        prune_ms = round((time.perf_counter() - t_prune) * 1000.0, 2)

        assert total_drained == 200, (
            f"expected 200 drained notices, got {total_drained}"
        )
        assert recovered == 50, f"expected 50 recovered leases, got {recovered}"
        assert pruned == 200, f"expected 200 pruned attempts, got {pruned}"

        result = {
            "explain_query_plan": plans,
            "queries_per_page": query_counts,
            "photo_upload_20x_1200x900": {
                "input_bytes": len(sample_jpeg),
                "latency_ms": _quantiles(photo_ms),
                "tracemalloc_peak_mib": round(peak_bytes / (1024 * 1024), 2),
            },
            "outbox_200_backlog_with_concurrent_pos": {
                "drained_count": total_drained,
                "batches_of_25": len(batch_ms),
                "batch_tick_ms": _quantiles(batch_ms),
                "concurrent_pos_50_ms": _quantiles(pos_ms),
            },
            "restart_lease_recovery_50": {
                "recovered_leases": recovered,
                "elapsed_ms": recovery_ms,
            },
            "prune_attempts_200": {
                "pruned_rows": pruned,
                "elapsed_ms": prune_ms,
            },
        }
        print(json.dumps(result, indent=2, sort_keys=True), flush=True)
        return result
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    measure_rewards()
