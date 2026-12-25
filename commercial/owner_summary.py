"""Figures and text of the previous day of a branch, for its owner."""

import sqlite3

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
