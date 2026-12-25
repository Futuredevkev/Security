"""Branch-limited business periods and independent economic checks."""

import json
import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .insights import UNUSABLE_CROSSING_SQL
from .loyalty import Loyalty
from .private_profile import customer_awards
from .sales_inputs import Ranking, Report, Rights
from .service import Refusal
from .store import Row

_SCOPE = "organization_id=? AND branch_id=?"
_SORT = {
    "spend": "spend DESC",
    "average": "average DESC",
    "frequency": "days_active DESC",
    "tickets": "tickets DESC",
    "recent": "age NULLS LAST",
    "new": "created DESC",
    "repeat": "tickets DESC",
    "inactive": "age DESC",
    "near": "distance",
}


def subject(conn: sqlite3.Connection, scope: tuple[str, str], body: Rights) -> Row:
    """Export one private timeline page, omitting staff, grants, tokens and other members."""
    if not conn.execute(
        f"SELECT 1 FROM customer WHERE {_SCOPE} AND id=?", (*scope, body.customer_id)
    ).fetchone():
        raise Refusal(404, "not_found")
    rows = conn.execute(
        """SELECT s.position,coalesce(e.ts,p.ts,l.ts,m.ts) ts,
      coalesce(e.action,p.action,l.action,m.kind) action,p.notice,p.decision,
      l.segmentation,m.points,m.version,e.amount,e.currency,e.refunded,e.items,
      r.name AS reward,r.cost,r.expires
      FROM sales_subject s LEFT JOIN portal_event p ON s.portal=p.seq
      LEFT JOIN loyalty_movement m ON s.movement=m.seq
      LEFT JOIN loyalty_consent l ON s.consent=l.seq
      LEFT JOIN sales_entry e ON s.entry=e.id
      LEFT JOIN loyalty_redemption r ON e.id=r.id
      WHERE s.customer_id=? AND s.position<? ORDER BY s.position DESC LIMIT 51""",
        (body.customer_id, body.before or 2**63 - 1),
    ).fetchall()
    items = []
    for row in rows[:50]:
        item = {k: v for k, v in dict(row).items() if v is not None}
        if "items" in item:
            item["items"] = json.loads(item["items"])
        if item["action"] in {"redeem", "use"}:
            for field in ("amount", "currency", "refunded", "items"):
                item.pop(field, None)
        items.append(item)
    return dict(
        items=items,
        next=rows[49]["position"] if len(rows) > 50 else None,
        awards=customer_awards(conn, *scope, body.customer_id)
        if body.before is None
        else [],
    )


def _ranking(
    conn: sqlite3.Connection,
    scope: tuple[str, str],
    currency: str,
    start: str,
    end: str,
    first: int,
    stop: int,
    body: Ranking,
    loyalty: Loyalty,
) -> Row:
    # Join only the current branch link. Never expose another branch's transaction history.
    marks = ",".join("?" for _ in loyalty.config.rewards) or "NULL"
    claimed = dict(
        conn.execute(
            f"SELECT reward_id,claimed FROM loyalty_inventory WHERE {_SCOPE} AND reward_id IN ({marks})",
            (*loyalty.host, *(r.id for r in loyalty.config.rewards)),
        )
    )
    rewards = (
        []
        if loyalty.held
        else [r for r in loyalty.config.rewards if r.stock > claimed.get(r.id, 0)]
    )
    params: Row = dict(
        org=scope[0],
        branch=scope[1],
        currency=currency,
        start=start,
        end=end,
        now=loyalty.now,
        first=first,
        stop=stop,
        spend=body.min_spend,
        visits=body.min_visits,
        age=body.min_age,
        inactive=body.min_age or 30,
        offset=body.offset,
    )
    terms = []
    for i, reward in enumerate(rewards):
        terms.append(f"(:cost{i},:tier{i})")
        params[f"cost{i}"] = reward.cost
        params[f"tier{i}"] = reward.tier
    values = ",".join(terms) or "(NULL,NULL)"
    # Page before lot and recency lookups unless they affect the ordering.
    early = not body.min_age and body.sort not in {"recent", "inactive", "near"}
    order = f"ORDER BY {_SORT[body.sort]},id"
    limit = "LIMIT 51 OFFSET :offset"
    filters = {
        "new": "AND c.created>=:first",
        "repeat": "AND p.tickets>=2",
    }
    late_filters = {
        "near": "AND distance IS NOT NULL",
        "inactive": "AND (age IS NULL OR age>=:inactive)",
    }
    period = """
        SELECT member_id,sum(spend) spend,sum(tickets) tickets,count(*) days_active
        FROM sales_cohort WHERE organization_id=:org AND branch_id=:branch AND currency=:currency
        AND day BETWEEN :start AND :end AND tickets>0 GROUP BY member_id
    """
    # For the default first page, try the highest positive totals before
    # looking up profiles. Any rejected row or short page requires the full
    # query, which also ranks members with no activity.
    shortlist = early and body.sort == "spend" and not body.offset
    leaders = """
        SELECT p.*,l.customer_id FROM period p CROSS JOIN loyalty_link l
        WHERE l.organization_id=:org AND l.branch_id=:branch AND l.segmentation=1
          AND l.member_id=p.member_id AND p.spend>0 AND p.spend>=:spend AND p.tickets>=:visits
        ORDER BY p.spend DESC,l.customer_id LIMIT 51
    """

    def query(restrict: bool) -> list[sqlite3.Row]:
        source = (
            "leaders p CROSS JOIN loyalty_link l ON l.customer_id=p.customer_id AND l.member_id=p.member_id"
            if restrict
            else "loyalty_link l LEFT JOIN period p ON p.member_id=l.member_id"
        )
        return conn.execute(
            f"""WITH costs(cost,tier) AS (VALUES {values}),period AS ({period}),
        leaders AS MATERIALIZED ({leaders}
        ), candidates AS (
        SELECT c.name,c.created,c.id AS id,m.id AS member_id,m.balance AS booked,m.tier,
        coalesce(p.spend,0) spend,coalesce(p.tickets,0) tickets,coalesce(p.days_active,0) days_active,
        (p.spend+p.tickets/2)/p.tickets AS average
        FROM {source} JOIN customer c ON l.customer_id=c.id JOIN loyalty_member m ON l.member_id=m.id
        WHERE l.organization_id=:org AND l.branch_id=:branch AND l.segmentation=1 AND c.active=1 AND m.active=1 AND c.created<:stop
        AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id)
        AND coalesce(p.spend,0)>=:spend AND coalesce(p.tickets,0)>=:visits {filters.get(body.sort, "")}
        ), page AS {"MATERIALIZED" if early else ""} (
        SELECT * FROM candidates {order + " " + limit if early else ""}
        ), eligible AS (
        SELECT *,max(0,booked-coalesce((SELECT sum(remaining) FROM loyalty_lot INDEXED BY loyalty_first_expiry
            WHERE member_id=page.member_id AND remaining>0 AND expires<=:now),0)) balance,
        (SELECT CAST(julianday(:end)-julianday(max(day)) AS INTEGER) FROM sales_cohort h INDEXED BY sales_recency
          WHERE h.organization_id=:org AND h.branch_id=:branch AND h.currency=:currency
          AND h.day<=:end AND h.member_id=page.member_id AND h.tickets>0) age
        FROM page),
        ranked AS (SELECT *, (SELECT min(cost)-balance-min(0,booked) FROM costs WHERE cost>balance AND
            (costs.tier IS NULL OR costs.tier=eligible.tier)) distance FROM eligible)
        SELECT id AS subject,member_id,name,spend,tickets,average,days_active,age,balance,distance FROM ranked
        WHERE coalesce(age,2147483647)>=:age {late_filters.get(body.sort, "")}
        {order} {"" if early else limit}""",
            params,
        ).fetchall()

    rows = query(shortlist)
    if shortlist and len(rows) < 51:
        rows = query(False)
    return dict(
        items=[dict(r) for r in rows[:50]],
        next=body.offset + 50 if len(rows) > 50 else None,
    )


def release_ranking(
    conn: sqlite3.Connection, scope: tuple[str, str], result: Row
) -> None:
    """Withhold the page on a concurrent withdrawal, closure or identity change."""
    items = result["items"]
    if not items:
        return
    # This check holds the register writer. Fetch the entire bounded page in
    # one statement, keeping the customer, member and display name together.
    # Drive the join from the page. An IN filter alone can scan every
    # segmented member in the branch before checking the requested IDs.
    placeholders = ",".join("(?,?)" for _ in items)
    identities = [
        value for item in items for value in (item["subject"], item["member_id"])
    ]
    visible = {
        (subject, member, name)
        for subject, member, name in conn.execute(
            f"""WITH requested(subject,member) AS (VALUES {placeholders})
            SELECT l.customer_id,l.member_id,c.name
            FROM requested r CROSS JOIN loyalty_link l
            JOIN customer c ON c.id=l.customer_id
            JOIN loyalty_member m ON m.id=l.member_id
            WHERE l.organization_id=? AND l.branch_id=?
            AND l.customer_id=r.subject AND l.member_id=r.member
            AND l.segmentation=1 AND c.active=1 AND m.active=1
            AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id)""",
            (*identities, *scope),
        )
    }
    if any(
        (item["subject"], item["member_id"], item["name"]) not in visible
        for item in items
    ):
        raise Refusal(409, "stale_version")
    for item in items:
        del item["subject"], item["member_id"]


def report(
    conn: sqlite3.Connection,
    scope: tuple[str, str],
    default_currency: str,
    timezone: str,
    body: Report | Ranking,
    loyalty: Loyalty,
    insights: bool = False,
) -> Row:
    """Keep posted cash flow and restated ticket cohorts separate."""
    zone = ZoneInfo(timezone)
    try:
        end = date.fromisoformat(body.end) if body.end else datetime.now(zone).date()
    except ValueError as exc:
        raise Refusal(422, "invalid_input") from exc
    if not 1972 <= end.year <= 9997:
        raise Refusal(422, "invalid_input")
    stop = end + timedelta(days=1)
    start = stop - timedelta(days=body.days)
    prior = start - timedelta(days=body.days)
    first, last = [
        int(datetime(d.year, d.month, d.day, tzinfo=zone).timestamp())
        for d in (start, stop)
    ]
    currency = body.currency or default_currency
    if isinstance(body, Ranking):
        return _ranking(
            conn,
            scope,
            currency,
            start.isoformat(),
            end.isoformat(),
            first,
            last,
            body,
            loyalty,
        )
    rows = [
        dict(r)
        for r in conn.execute(
            f"""SELECT day,gross,refunds,tickets,identified,remaining,valid
       FROM sales_day WHERE {_SCOPE} AND currency=? AND day BETWEEN ? AND ? ORDER BY day""",
            (*scope, currency, start.isoformat(), end.isoformat()),
        )
    ]
    totals = {
        k: sum(r[k] for r in rows)
        for k in ("gross", "refunds", "tickets", "identified", "remaining", "valid")
    }
    buyers = conn.execute(
        """WITH cohort AS (
         SELECT h.member_id,sum(CASE WHEN day>=? THEN tickets ELSE 0 END) current_count,
          sum(CASE WHEN day<? THEN tickets ELSE 0 END) previous_count
         FROM sales_cohort h JOIN loyalty_link l USING(organization_id,branch_id,member_id)
         WHERE organization_id=? AND branch_id=? AND currency=? AND day BETWEEN ? AND ? AND segmentation=1 AND h.tickets>0
         AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=l.customer_id) GROUP BY h.member_id)
         SELECT count(*) FILTER(WHERE current_count>0) buyers,count(*) FILTER(WHERE current_count>1) repeat,
           count(*) FILTER(WHERE previous_count>0) previous_buyers,
           count(*) FILTER(WHERE previous_count>0 AND current_count>0) retained FROM cohort""",
        (
            start.isoformat(),
            start.isoformat(),
            *scope,
            currency,
            prior.isoformat(),
            end.isoformat(),
        ),
    ).fetchone()
    issued, spent = conn.execute(
        f"""SELECT coalesce(sum(issued),0),coalesce(sum(spent),0)
       FROM sales_points WHERE {_SCOPE} AND hour>=? AND hour<?""",
        (*scope, first, last),
    ).fetchone()
    redeemed = conn.execute(
        """SELECT coalesce(sum(a.points),0) FROM loyalty_movement d INDEXED BY sales_debits
        CROSS JOIN loyalty_allocation a ON a.debit=d.seq
        CROSS JOIN loyalty_redemption r ON r.id=d.operation_id
        CROSS JOIN loyalty_movement c ON c.seq=a.lot
        WHERE d.kind='redemption' AND r.reversed IS NULL AND c.organization_id=? AND c.branch_id=?
        AND c.ts>=? AND c.ts<? AND c.kind IN ('purchase','visit','referral','adjustment')""",
        (*scope, first, last),
    ).fetchone()[0]
    outstanding = conn.execute(
        """WITH expired AS MATERIALIZED (SELECT member_id,sum(remaining) points FROM loyalty_lot
           INDEXED BY sales_expiring WHERE remaining>0 AND expires<=? GROUP BY member_id)
       SELECT coalesce(sum(max(0,m.balance-coalesce(e.points,0))),0)
       FROM loyalty_link l JOIN loyalty_member m INDEXED BY sales_balance ON m.id=l.member_id
       LEFT JOIN expired e ON e.member_id=m.id
       WHERE l.organization_id=? AND l.branch_id=?""",
        (loyalty.now, *scope),
    ).fetchone()[0]
    entries = None
    if insights:
        # Require a single non-calibration revision with evidence in every slot.
        count, slots, revisions, bad, total = conn.execute(
            f"""SELECT count(*),count(DISTINCT f.ts),
         count(DISTINCT a.rowid),sum({UNUSABLE_CROSSING_SQL}),sum(f.entries)
         FROM installations i JOIN flow_bucket f ON f.organization_id=i.organization_id AND f.installation_id=i.id
         JOIN access_revision a ON (a.organization_id,a.installation_id,a.access_id,a.version)=
         (f.organization_id,f.installation_id,f.access_id,f.version)
         WHERE i.organization_id=? AND i.branch_id=? AND f.ts>=? AND f.ts<? AND a.calibration=0""",
            (*scope, first, last),
        ).fetchone()
        if (
            count == slots == (last - first) // 300
            and revisions == 1
            and not bad
            and total
        ):
            entries = total
    valid = totals["valid"]
    return dict(
        **totals,
        **dict(buyers),
        days=rows,
        net=totals["gross"] - totals["refunds"],
        average=(totals["remaining"] + valid // 2) // valid if valid else None,
        issued=issued,
        spent=spent,
        redeemed=redeemed,
        outstanding=outstanding,
        entries=entries,
        currency=currency,
        coverage="partial",
    )


def check(
    conn: sqlite3.Connection, scope: tuple[str, str], loyalty: Loyalty, frozen: bool
) -> Row:
    """Reconcile receipts, refund totals, shift cash, loyalty and projection totals."""
    errors = loyalty.reconcile()["mismatches"]
    for receipt in conn.execute(
        """SELECT e.id,e.action,k.result FROM sales_entry e
        JOIN sales_receipt_key k ON k.operation_id=e.id
        WHERE e.organization_id=? AND e.branch_id=?""",
        scope,
    ):
        try:
            payload = json.loads(receipt["result"])
        except json.JSONDecodeError:
            errors += 1
            continue
        if (
            not isinstance(payload, dict)
            or payload.get("id") != receipt["id"]
            or payload.get("action") != receipt["action"]
        ):
            errors += 1
    errors += conn.execute(
        """SELECT count(*) FROM sales_entry e WHERE e.organization_id=? AND e.branch_id=? AND
       (NOT EXISTS(SELECT 1 FROM sales_receipt_key k WHERE k.operation_id=e.id) OR
       (e.action='purchase' AND (e.refunded<>(SELECT coalesce(-sum(amount),0) FROM sales_entry r
        WHERE r.organization_id=e.organization_id AND r.branch_id=e.branch_id AND r.target=e.id AND r.action IN ('void','refund'))
        OR (e.member_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM loyalty_purchase p
         WHERE p.id=e.id AND p.member_id=e.member_id AND p.amount=e.amount AND p.returned=e.refunded)))))""",
        scope,
    ).fetchone()[0]
    errors += conn.execute(
        f"""SELECT count(*) FROM sales_shift s WHERE {_SCOPE} AND
      s.expected<>s.opening+(SELECT coalesce(sum(cash),0) FROM sales_entry e WHERE e.shift_id=s.id)""",
        scope,
    ).fetchone()[0]
    errors += conn.execute(
        f"""WITH sums AS (
       SELECT currency,day,sum(CASE WHEN action='purchase' THEN amount ELSE 0 END) gross,
       sum(CASE WHEN action='purchase' THEN 0 ELSE -amount END) refunds,
       sum(CASE WHEN action='purchase' THEN amount-refunded ELSE 0 END) remaining,
       sum(action='purchase') tickets,sum(action='purchase' AND member_id IS NOT NULL) identified,
       sum(action='purchase' AND amount>refunded) valid
       FROM sales_entry WHERE {_SCOPE} AND action IN ('purchase','refund','void') GROUP BY currency,day
       UNION ALL SELECT currency,day,-gross,-refunds,-remaining,-tickets,-identified,-valid FROM sales_day WHERE {_SCOPE})
       SELECT count(*) FROM (SELECT day FROM sums GROUP BY currency,day HAVING sum(gross)<>0 OR sum(refunds)<>0 OR sum(remaining)<>0
          OR sum(tickets)<>0 OR sum(identified)<>0 OR sum(valid)<>0)""",
        (*scope, *scope),
    ).fetchone()[0]
    errors += conn.execute(
        f"""WITH grouped AS (
        SELECT currency,day,member_id,sum(amount-refunded) spend,sum(amount>refunded) tickets
        FROM sales_entry WHERE {_SCOPE} AND action='purchase' AND member_id IS NOT NULL GROUP BY currency,day,member_id
        UNION ALL SELECT currency,day,member_id,-spend,-tickets FROM sales_cohort WHERE {_SCOPE})
        SELECT count(*) FROM (SELECT day FROM grouped GROUP BY currency,day,member_id HAVING sum(spend)<>0 OR sum(tickets)<>0)""",
        (*scope, *scope),
    ).fetchone()[0]
    errors += conn.execute(
        f"""WITH movements AS (
        SELECT ts/3600*3600 hour,sum(CASE WHEN kind IN ('purchase','visit','referral','adjustment') AND points>0 THEN points ELSE 0 END) issued,
        sum(CASE WHEN kind='redemption' THEN -points ELSE 0 END) spent
        FROM loyalty_movement WHERE {_SCOPE} GROUP BY hour
        UNION ALL SELECT hour,-issued,-spent FROM sales_points WHERE {_SCOPE})
        SELECT count(*) FROM (SELECT hour FROM movements GROUP BY hour HAVING sum(issued)<>0 OR sum(spent)<>0)""",
        (*scope, *scope),
    ).fetchone()[0]
    pending = conn.execute(
        f"SELECT count(*) FROM sales_request WHERE {_SCOPE} AND resolved IS NULL", scope
    ).fetchone()[0]
    verified = conn.execute(
        f"SELECT coalesce(max(seq),0) FROM sales_entry WHERE {_SCOPE}", scope
    ).fetchone()[0]
    queued, oldest, failed = conn.execute(
        """SELECT count(*),min(q.ts),coalesce(sum(q.failed),0)
        FROM sales_outbox q JOIN sales_entry e ON q.id=e.id
        WHERE e.organization_id=? AND e.branch_id=?""",
        scope,
    ).fetchone()
    last = conn.execute(
        f"SELECT last_ts FROM sales_verification WHERE {_SCOPE}", scope
    ).fetchone()
    return dict(
        mismatches=errors + failed,
        failed_checks=int(failed),
        open_requests=pending,
        frozen=frozen,
        verified=verified,
        pending_checks=queued,
        oldest_check=oldest,
        last_check=last[0] if last else None,
    )
