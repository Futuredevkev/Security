"""Durable post-commit checks. No customer details or external dispatch."""

import json
import logging
import sqlite3
import time
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

from . import sales_reports
from .db import Database, DatabaseBusy, InvalidDatabase
from .loyalty import Loyalty
from .runtime import Runtime
from .service import Service
from .store import Row, Store

logger = logging.getLogger(__name__)

_OUTBOX_SELECT = """SELECT q.seq,q.ts,e.organization_id,e.branch_id,e.id,e.action,k.result,
  e.amount,e.refunded,e.member_id,p.member_id AS earning_member,p.amount AS original,p.returned
  FROM sales_outbox q JOIN sales_entry e ON q.id=e.id
  LEFT JOIN sales_receipt_key k ON k.operation_id=e.id
  LEFT JOIN loyalty_purchase p ON p.id=e.id"""


def _outbox_failures(row: sqlite3.Row) -> list[str]:
    """Return deterministic non-PII failure codes for one sales_outbox row."""
    reasons: list[str] = []
    try:
        receipt = json.loads(row["result"] or "null")
    except json.JSONDecodeError:
        receipt = None
    if (
        not isinstance(receipt, dict)
        or receipt.get("id") != row["id"]
        or receipt.get("action") != row["action"]
    ):
        reasons.append("receipt_mismatch")
    if row["action"] == "purchase" and row["member_id"]:
        if (
            row["earning_member"] != row["member_id"]
            or row["original"] != row["amount"]
            or row["returned"] != row["refunded"]
        ):
            reasons.append("loyalty_purchase_mismatch")
    return reasons


def verify_page(service: Service) -> int:
    """Check and acknowledge a bounded page atomically across competing workers."""
    with service.store() as store:
        if not store.conn.execute(
            "SELECT 1 FROM sales_outbox WHERE failed=0 LIMIT 1"
        ).fetchone():
            return 0
    with service.store(write=True) as store:
        sql = store.conn.execute
        rows = sql(
            f"{_OUTBOX_SELECT} WHERE q.failed=0 ORDER BY q.seq LIMIT 50"
        ).fetchall()
        for row in rows:
            scope = (row["organization_id"], row["branch_id"])
            if _outbox_failures(row):
                sql("UPDATE sales_outbox SET failed=1 WHERE seq=?", (row["seq"],))
                sql("INSERT OR IGNORE INTO sales_freeze VALUES(?)", (scope[0],))
                sql("DELETE FROM sales_check WHERE organization_id=?", (scope[0],))
                logger.error("Economic verification failed, organization frozen")
                continue
            sql(
                """INSERT INTO sales_verification VALUES(?,?,1,?) ON CONFLICT DO UPDATE SET
                 count=count+1,last_ts=excluded.last_ts""",
                (*scope, int(time.time())),
            )
            sql("DELETE FROM sales_outbox WHERE seq=?", (row["seq"],))
        return len(rows)


def inspect_failed_outbox(
    database: Path,
    organization_id: str | None = None,
    *,
    limit: int = 200,
) -> list[Row]:
    """Inspect failed sales_outbox rows without disclosing customer PII."""
    bounded = max(1, min(limit, 500))
    where = "WHERE q.failed=1"
    args: list[object] = []
    if organization_id is not None:
        where += " AND e.organization_id=?"
        args.append(organization_id)
    args.append(bounded)
    with Database(database).transaction() as conn:
        rows = conn.execute(
            f"{_OUTBOX_SELECT} {where} ORDER BY q.seq LIMIT ?",
            args,
        ).fetchall()
        items: list[Row] = []
        for row in rows:
            reasons = _outbox_failures(row)
            items.append(
                {
                    "seq": int(row["seq"]),
                    "organization_id": str(row["organization_id"]),
                    "branch_id": str(row["branch_id"]),
                    "entry_id": str(row["id"]),
                    "action": str(row["action"]),
                    "ts": int(row["ts"]),
                    "valid_now": not reasons,
                    "failure_reasons": reasons,
                }
            )
        return items


def reverify_failed_outbox(
    database: Path,
    organization_id: str,
    *,
    confirm: bool = False,
) -> Row:
    """Re-verify failed sales_outbox rows on a stopped store and clear only if clean."""
    now_ts = int(time.time())
    with Database(database).transaction(write=confirm) as conn:
        if not conn.execute(
            "SELECT 1 FROM organizations WHERE id=?", (organization_id,)
        ).fetchone():
            raise ValueError("Unknown organization")
        frozen = bool(
            conn.execute(
                "SELECT 1 FROM sales_freeze WHERE organization_id=?",
                (organization_id,),
            ).fetchone()
        )
        rows = conn.execute(
            f"{_OUTBOX_SELECT} WHERE q.failed=1 AND e.organization_id=? ORDER BY q.seq",
            (organization_id,),
        ).fetchall()
        items: list[Row] = []
        valid_rows: list[sqlite3.Row] = []
        still_invalid = 0
        for row in rows:
            reasons = _outbox_failures(row)
            if reasons:
                still_invalid += 1
            else:
                valid_rows.append(row)
            items.append(
                {
                    "seq": int(row["seq"]),
                    "branch_id": str(row["branch_id"]),
                    "entry_id": str(row["id"]),
                    "action": str(row["action"]),
                    "ts": int(row["ts"]),
                    "valid_now": not reasons,
                    "failure_reasons": reasons,
                }
            )
        branches = [
            str(r[0])
            for r in conn.execute(
                "SELECT id FROM branches WHERE organization_id=? ORDER BY id",
                (organization_id,),
            )
        ]
        ledger_errors = 0
        branch_errors: dict[str, int] = {}
        for branch_id in branches:
            loyalty = Loyalty(
                conn, organization_id, branch_id, None, now_ts, uuid4().hex
            )
            report = sales_reports.check(
                conn, (organization_id, branch_id), loyalty, frozen
            )
            err = int(report["mismatches"]) - int(report["failed_checks"])
            if err > 0:
                ledger_errors += err
                branch_errors[branch_id] = err

        cleared = 0
        can_clear = still_invalid == 0 and ledger_errors == 0
        if confirm and can_clear and valid_rows:
            per_branch: dict[str, int] = {}
            for row in valid_rows:
                conn.execute("DELETE FROM sales_outbox WHERE seq=?", (row["seq"],))
                branch_id = str(row["branch_id"])
                per_branch[branch_id] = per_branch.get(branch_id, 0) + 1
                cleared += 1
            for branch_id, count in per_branch.items():
                conn.execute(
                    """INSERT INTO sales_verification VALUES(?,?,?,?)
                    ON CONFLICT DO UPDATE SET count=count+excluded.count,last_ts=excluded.last_ts""",
                    (organization_id, branch_id, count, now_ts),
                )
            owner = conn.execute(
                """SELECT id,organization_id,branch_id FROM users
                WHERE organization_id=? AND role='owner' AND active=1 ORDER BY id LIMIT 1""",
                (organization_id,),
            ).fetchone()
            if owner:
                Store(conn).audit(
                    dict(owner), "sales.outbox_console_reverify", organization_id
                )

        return {
            "organization_id": organization_id,
            "failed_found": len(rows),
            "reverified_valid": len(valid_rows),
            "still_invalid": still_invalid,
            "ledger_errors": ledger_errors,
            "branch_errors": branch_errors,
            "cleared": cleared,
            "confirmed": confirm,
            "frozen": frozen,
            "ready_to_resume": can_clear and (confirm or len(rows) == 0),
            "items": items[:200],
        }


class Verification:
    """Process local work after commit with a bounded shutdown and retry delay."""

    def __init__(self, runtime: Runtime):
        self.runtime = runtime
        self.stop_signal = Event()
        self.worker = Thread(target=self._run, name="sales-verification", daemon=True)

    def start(self) -> None:
        """Start only on an enabled staff deployment."""
        if self.runtime.service.settings.sales:
            self.worker.start()

    def stop(self) -> None:
        """Leave unfinished receipts durable for the next process."""
        self.stop_signal.set()
        if self.worker.is_alive():
            self.worker.join(3)
            if self.worker.is_alive():
                logger.warning("Verification shutdown deadline reached")

    def _run(self) -> None:
        delay = 1.0
        while not self.stop_signal.wait(delay):
            try:
                if not self.runtime.space_available():
                    delay = 10
                    continue
                size = verify_page(self.runtime.service)
            except (DatabaseBusy, InvalidDatabase, sqlite3.Error, OSError) as exc:
                delay = min(30, max(1, delay * 2))
                logger.warning("Verification postponed (%s)", type(exc).__name__)
            else:
                delay = 0.1 if size == 50 else 1.0
