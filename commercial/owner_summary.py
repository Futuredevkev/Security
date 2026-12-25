"""One notice each morning with the previous day of every branch, for owners."""

import json
import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import staff_notices
from .service import Service
from .store import Row

_TEXT = {
    "es": {
        "title": "{branch}, resumen del {day}",
        "sales": "Ventas: {gross} en {tickets} tickets",
        "none": "Sin ventas",
        "refunds": "Devoluciones: {refunds}",
        "exact": "Cajas cerradas: {closed}, sin diferencias",
        "short": "Faltó dinero en {count} cajas: {amount}",
        "over": "Sobró dinero en {count} cajas: {amount}",
        "open": "Cajas sin cerrar: {count}",
        "pending": "Pendientes de revisar: {count}",
    },
    "en": {
        "title": "{branch}, summary of {day}",
        "sales": "Sales: {gross} in {tickets} tickets",
        "none": "No sales",
        "refunds": "Refunds: {refunds}",
        "exact": "Registers closed: {closed}, no differences",
        "short": "Money was missing in {count} registers: {amount}",
        "over": "There was extra money in {count} registers: {amount}",
        "open": "Registers left open: {count}",
        "pending": "Waiting for review: {count}",
    },
}


def waiting(conn: sqlite3.Connection, scope: tuple[str, str], portal: bool) -> int:
    """Count what the Approvals tab shows for a branch."""
    count = conn.execute(
        """SELECT (SELECT count(*) FROM sales_request
                WHERE organization_id=?1 AND branch_id=?2 AND resolved IS NULL)
            + (SELECT count(*) FROM pos_batch
                WHERE organization_id=?1 AND branch_id=?2 AND active=1
                AND json_extract(state,'$.status') IN ('conflict','paused'))
            + CASE WHEN ?3 THEN (SELECT count(*) FROM portal_request
                WHERE organization_id=?1 AND branch_id=?2) ELSE 0 END""",
        (*scope, portal),
    ).fetchone()[0]
    return int(count)


def figures(
    conn: sqlite3.Connection,
    scope: tuple[str, str],
    day: str,
    first: int,
    last: int,
    portal: bool,
) -> Row | None:
    """Collect a closed day, or nothing when the branch had no activity."""
    sales = [
        dict(row)
        for row in conn.execute(
            """SELECT currency,gross,refunds,tickets FROM sales_day
            WHERE organization_id=? AND branch_id=? AND day=? ORDER BY currency""",
            (*scope, day),
        )
    ]
    # Shortages and surpluses stay apart, so one cannot hide the other
    cash = [
        dict(row)
        for row in conn.execute(
            """SELECT currency,count(*) AS closed,
                sum(declared<expected) AS short,
                sum(max(expected-declared,0)) AS missing,
                sum(declared>expected) AS over,
                sum(max(declared-expected,0)) AS extra
            FROM sales_shift WHERE organization_id=? AND branch_id=?
            AND closed>=? AND closed<? GROUP BY currency ORDER BY currency""",
            (*scope, first, last),
        )
    ]
    left_open = conn.execute(
        """SELECT count(*) FROM sales_shift WHERE organization_id=? AND branch_id=?
        AND opened<? AND closed IS NULL""",
        (*scope, last),
    ).fetchone()[0]
    pending = (
        waiting(conn, scope, portal)
        + conn.execute(
            "SELECT count(*) FROM credit_inbox WHERE branch=? AND recipient='review'",
            (scope[1],),
        ).fetchone()[0]
    )
    if not (sales or cash or left_open or pending):
        return None
    return dict(day=day, sales=sales, cash=cash, open=left_open, pending=pending)


def collect(service: Service, now: int) -> None:
    """Leave one notice for each branch once the chosen hour has passed."""
    settings = service.settings
    if settings.owner_summary is None or not settings.sales:
        return
    with service.store() as store:
        organizations = store.conn.execute(
            "SELECT id,timezone FROM organizations"
        ).fetchall()
    for org in organizations:
        zone = ZoneInfo(org["timezone"])
        local = datetime.fromtimestamp(now, zone)
        if local.hour < settings.owner_summary.hour:
            continue
        today = local.replace(hour=0, minute=0, second=0, microsecond=0)
        # Midnight by midnight, because some days do not last 24 hours
        start = today - timedelta(days=1)
        day = start.date().isoformat()
        query = """SELECT b.id FROM branches b WHERE b.organization_id=?
            AND NOT EXISTS(SELECT 1 FROM staff_notice s WHERE s.event='summary.daily'
                AND s.subject=b.id AND s.occurrence=?) ORDER BY b.id"""
        found = []
        with service.store() as store:
            for (branch,) in store.conn.execute(query, (org["id"], day)).fetchall():
                data = figures(
                    store.conn,
                    (org["id"], branch),
                    day,
                    int(start.timestamp()),
                    int(today.timestamp()),
                    bool(settings.portal_origin),
                )
                if data:
                    found.append((branch, data))
        if not found:
            continue
        with service.store(write=True) as store:
            for branch, data in found:
                staff_notices.record(
                    store.conn,
                    chats=settings.telegram,
                    org=org["id"],
                    branch=branch,
                    event="summary.daily",
                    audience=staff_notices.OWNER,
                    subject=branch,
                    occurrence=day,
                    reason=json.dumps(data),
                    now=now,
                )


def text(branch: str, data: Row, language: str) -> str:
    """Write the notice as a short message."""
    words = _TEXT[language]

    def money(amount: int, currency: str) -> str:
        whole = f"{amount / 100:,.2f}"
        if language == "es":
            whole = whole.translate(str.maketrans(",.", ".,"))
        return f"{currency} {whole}"

    day = f"{data['day'][8:]}/{data['day'][5:7]}" if language == "es" else data["day"]
    lines = [words["title"].format(branch=branch, day=day)]
    for row in data["sales"]:
        lines.append(
            words["sales"].format(
                gross=money(row["gross"], row["currency"]), tickets=row["tickets"]
            )
        )
        if row["refunds"]:
            lines.append(
                words["refunds"].format(refunds=money(row["refunds"], row["currency"]))
            )
    if not data["sales"]:
        lines.append(words["none"])
    for row in data["cash"]:
        if not row["short"] and not row["over"]:
            lines.append(words["exact"].format(closed=row["closed"]))
        for key, amount in (("short", "missing"), ("over", "extra")):
            if row[key]:
                lines.append(
                    words[key].format(
                        count=row[key], amount=money(row[amount], row["currency"])
                    )
                )
    for key in ("open", "pending"):
        if data[key]:
            lines.append(words[key].format(count=data[key]))
    return "\n".join(lines)
