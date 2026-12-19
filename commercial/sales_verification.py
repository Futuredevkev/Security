"""Durable post-commit checks. No customer details or external dispatch."""

import json
import logging
import sqlite3
import time
from threading import Event, Thread

from .db import DatabaseBusy, InvalidDatabase
from .runtime import Runtime
from .service import Service

logger = logging.getLogger(__name__)


def verify_page(service: Service) -> int:
    """Check and acknowledge a bounded page atomically across competing workers."""
    with service.store() as store:
        if not store.conn.execute(
            "SELECT 1 FROM sales_outbox WHERE failed=0 LIMIT 1"
        ).fetchone():
            return 0
    with service.store(write=True) as store:
        sql = store.conn.execute
        rows = sql("""SELECT q.seq,e.organization_id,e.branch_id,e.id,e.action,k.result,e.amount,e.refunded,
          e.member_id,p.member_id AS earning_member,p.amount AS original,p.returned
          FROM sales_outbox q JOIN sales_entry e ON q.id=e.id
          LEFT JOIN sales_receipt_key k ON k.operation_id=e.id
          LEFT JOIN loyalty_purchase p ON p.id=e.id
          WHERE q.failed=0 ORDER BY q.seq LIMIT 50""").fetchall()
        for row in rows:
            scope = (row["organization_id"], row["branch_id"])
            try:
                receipt = json.loads(row["result"] or "null")
            except json.JSONDecodeError:
                receipt = None
            valid = (
                isinstance(receipt, dict)
                and receipt.get("id") == row["id"]
                and receipt.get("action") == row["action"]
            )
            if row["action"] == "purchase" and row["member_id"]:
                valid = (
                    valid
                    and row["earning_member"] == row["member_id"]
                    and row["original"] == row["amount"]
                    and row["returned"] == row["refunded"]
                )
            if not valid:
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
