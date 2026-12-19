"""Reproducible, branch-only comparisons of posted sales."""

import hashlib
import json
import sqlite3
from datetime import date, timedelta

from .sales_inputs import Brief
from .service import Refusal
from .store import Row

_MAX_ROWS = 50000
_FIELDS = ("gross", "refunds", "tickets", "valid", "remaining")


def _period(rows: list[Row], start: date, end: date) -> Row:
    days = [r for r in rows if start.isoformat() <= r["day"] <= end.isoformat()]
    totals = {key: sum(r[key] for r in days) for key in _FIELDS}
    valid = totals["valid"]
    if max(totals.values()) > 2**53 - 1:
        raise Refusal(422, "narrow_period")
    return dict(
        start=start.isoformat(),
        end=end.isoformat(),
        observed=len(days),
        **totals,
        net=totals["gross"] - totals["refunds"],
        average=(totals["remaining"] + valid // 2) // valid if valid else None,
    )


def summarize(
    conn: sqlite3.Connection,
    scope: tuple[str, str],
    currency: str,
    timezone: str,
    today: str,
    body: Brief,
    customers: bool,
) -> Row:
    """Compute two adjacent local windows in one authorized read snapshot."""
    try:
        end = date.fromisoformat(body.end or today)
    except ValueError as exc:
        raise Refusal(422, "invalid_input") from exc
    if end.year < 1972 or end.isoformat() > today:
        raise Refusal(422, "invalid_input")
    width = timedelta(days=body.days)
    start = end - width + timedelta(days=1)
    prior = start - width
    unit = body.currency or currency
    args = (*scope, unit, prior.isoformat(), end.isoformat())
    rows = [
        dict(r)
        for r in conn.execute(
            """
        SELECT day,gross,refunds,tickets,valid,remaining FROM sales_day
        WHERE organization_id=? AND branch_id=? AND currency=? AND day BETWEEN ? AND ?
        ORDER BY day""",
            args,
        )
    ]
    current = _period(rows, start, end)
    previous = _period(rows, prior, start - timedelta(days=1))
    cohort = None
    if customers:
        # Limit source rows before joining eligibility and grouping members.
        counts = conn.execute(
            """
        WITH source AS MATERIALIZED (
            SELECT organization_id,branch_id,member_id,day FROM sales_cohort INDEXED BY sales_period
            WHERE organization_id=? AND branch_id=? AND currency=? AND day BETWEEN ? AND ?
            AND tickets>0 LIMIT ?
        ), members AS (
            SELECT s.member_id, max(s.day<?) old, max(s.day>=?) recent
            FROM source s CROSS JOIN loyalty_link l USING(organization_id,branch_id,member_id)
            CROSS JOIN customer c ON c.id=l.customer_id CROSS JOIN loyalty_member m ON m.id=s.member_id
            WHERE l.segmentation=1 AND c.active=1 AND m.active=1
            AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id)
            GROUP BY s.member_id
        )
        SELECT (SELECT count(*) FROM source) volume, count(*) FILTER(WHERE old) previous_buyers,
          count(*) FILTER(WHERE recent) buyers, count(*) FILTER(WHERE old AND recent) retained
        FROM members""",
            (*args, _MAX_ROWS + 1, start.isoformat(), start.isoformat()),
        ).fetchone()
        if counts["volume"] > _MAX_ROWS:
            raise Refusal(422, "narrow_period")
        cohort = {k: counts[k] for k in ("previous_buyers", "buyers", "retained")}
    comparable = (
        end.isoformat() < today
        and current["observed"] == previous["observed"] == body.days
    )
    delta = current["net"] - previous["net"] if comparable else None
    if delta is not None and abs(delta) > 2**53 - 1:
        raise Refusal(422, "narrow_period")
    advice = "coverage"
    if delta is not None:
        advice = (
            "refunds"
            if current["refunds"] > previous["refunds"]
            else (
                "traffic"
                if current["tickets"] < previous["tickets"]
                else "basket"
                if delta < 0
                else "monitor"
            )
        )
    result: Row = dict(
        version="sales-v1",
        organization_id=scope[0],
        branch_id=scope[1],
        currency=unit,
        timezone=timezone,
        days=body.days,
        current=current,
        previous=previous,
        cohort=cohort,
        delta=delta,
        advice=advice,
        evidence=rows,
    )
    result["digest"] = hashlib.sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return result
