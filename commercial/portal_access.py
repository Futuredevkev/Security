"""Scoped, short-lived credentials shared by the counter and customer portal."""

import hashlib
import secrets
import sqlite3
import time

from . import Refusal, reward_notice_ops
from .store import Row

_TTL = {
    "invite": 600,
    "activate": 600,
    "physical": 86400,
    "present": 120,
    "authorize": 120,
}


def digest(code: str) -> str:
    """Keep the raw credential out of persistent storage."""
    return hashlib.sha256(code.upper().encode()).hexdigest()


def log(
    conn: sqlite3.Connection,
    customer_id: str,
    action: str,
    notice: str | None = None,
    decision: bool | None = None,
) -> None:
    """Record an erasable subject timeline without pretending to be a staff user."""
    conn.execute(
        """INSERT INTO portal_event(customer_id,action,ts,notice,decision)
        VALUES(?,?,unixepoch(),?,?)""",
        (customer_id, action, notice, decision),
    )


def restore(conn: sqlite3.Connection) -> None:
    """Revoke all web and paper proofs including unused branch invitations."""
    conn.execute("DELETE FROM portal_code")
    conn.execute("DELETE FROM portal_account")


def requests(conn: sqlite3.Connection, org: str, branch: str, after: str = "") -> Row:
    """List unresolved closure requests with non-PII benefit counts for review."""
    now = int(time.time())
    rows = conn.execute(
        """SELECT p.customer_id, c.name, c.version, p.requested,
        COALESCE((
            SELECT CASE
                WHEN m.balance > 0 THEN MAX(
                    0,
                    m.balance - COALESCE((
                        SELECT SUM(lot.remaining)
                        FROM loyalty_lot lot
                        WHERE lot.member_id = m.id
                          AND lot.remaining > 0
                          AND lot.expires <= ?
                    ), 0)
                )
                ELSE 0
            END
            FROM loyalty_link l
            JOIN loyalty_member m ON m.id = l.member_id
            WHERE l.organization_id = p.organization_id
              AND l.branch_id = p.branch_id
              AND l.customer_id = p.customer_id
              AND m.active = 1
        ), 0) AS available_points,
        (
            SELECT count(*)
            FROM loyalty_redemption r
            JOIN loyalty_link l ON l.organization_id = r.organization_id
              AND l.branch_id = r.branch_id
              AND l.member_id = r.member_id
            WHERE l.organization_id = p.organization_id
              AND l.branch_id = p.branch_id
              AND l.customer_id = p.customer_id
              AND r.expires > ?
              AND r.used IS NULL
              AND r.reversed IS NULL
        ) AS active_coupons,
        (
            SELECT count(*)
            FROM campaign_award a
            JOIN campaign ca ON ca.id = a.campaign
            JOIN loyalty_link l ON l.organization_id = ca.org
              AND l.branch_id = ca.branch
              AND l.member_id = a.member
            WHERE l.organization_id = p.organization_id
              AND l.branch_id = p.branch_id
              AND l.customer_id = p.customer_id
              AND a.state IN ('earned', 'available')
              AND a.expires > ?
        ) AS available_awards
        FROM portal_request p
        JOIN customer c ON c.id = p.customer_id
        WHERE p.organization_id = ? AND p.branch_id = ? AND p.customer_id > ?
        ORDER BY p.customer_id LIMIT 26""",
        (now, now, now, org, branch, after or ""),
    ).fetchall()
    return dict(
        items=[dict(row) for row in rows[:25]],
        next=rows[24][0] if len(rows) > 25 else None,
    )


def reopen_closure(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> None:
    """Clear a pending portal self-closure request after verified owner review."""
    deleted = conn.execute(
        """DELETE FROM portal_request
        WHERE organization_id=? AND branch_id=? AND customer_id=?
        AND EXISTS (
            SELECT 1 FROM customer c
            WHERE c.organization_id=portal_request.organization_id
              AND c.branch_id=portal_request.branch_id
              AND c.id=portal_request.customer_id
              AND c.active=1
        )""",
        (org, branch, customer_id),
    )
    if not deleted.rowcount:
        raise Refusal(404, "not_found")
    conn.execute(
        "UPDATE customer SET version=version+1 WHERE organization_id=? AND branch_id=? AND id=? AND active=1",
        (org, branch, customer_id),
    )
    log(conn, customer_id, "reopen")


def history(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    before: int | None = None,
) -> Row:
    """Include portal consent evidence in scoped rights exports."""
    rows = conn.execute(
        """SELECT e.seq,e.action,e.ts,e.notice,e.decision FROM portal_event e
        JOIN customer c ON c.id=e.customer_id
        WHERE c.organization_id=? AND c.branch_id=? AND e.customer_id=? AND e.seq<?
        ORDER BY e.seq DESC LIMIT 101""",
        (org, branch, customer_id, before or 2**63 - 1),
    ).fetchall()
    return dict(
        items=[dict(row) for row in rows[:100]],
        next=rows[99][0] if len(rows) > 100 else None,
    )


def issue(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str | None,
    purpose: str,
    reward_id: str | None = None,
    cost: int | None = None,
    register_id: str | None = None,
    program_version: int | None = None,
    shift_id: str | None = None,
) -> str:
    """Rotate a proof inside the surrounding authorized transaction."""
    now = int(time.time())
    conn.execute(
        """DELETE FROM portal_code WHERE digest IN
        (SELECT digest FROM portal_code WHERE expires<=? ORDER BY expires LIMIT 32)""",
        (now,),
    )
    if customer_id:
        allowed = conn.execute(
            """SELECT 1 FROM customer WHERE organization_id=? AND branch_id=?
            AND id=? AND active AND NOT EXISTS (SELECT 1 FROM portal_request WHERE customer_id=customer.id)""",
            (org, branch, customer_id),
        ).fetchone()
        if not allowed:
            raise Refusal(404, "not_found")
        conn.execute(
            "DELETE FROM portal_code WHERE customer_id=? AND purpose=?",
            (customer_id, purpose),
        )
    code = secrets.token_hex(16).upper()
    conn.execute(
        """INSERT INTO portal_code
        (digest,organization_id,branch_id,customer_id,purpose,created,expires,reward_id,cost,register_id,program_version,shift_id)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            digest(code),
            org,
            branch,
            customer_id,
            purpose,
            now,
            now + _TTL[purpose],
            reward_id,
            cost,
            register_id,
            program_version,
            shift_id,
        ),
    )
    return code


def invite(conn: sqlite3.Connection, org: str, branch: str) -> str:
    """Offer one voluntary registration without publishing a branch directory."""
    if conn.execute(
        """SELECT 1 FROM portal_code WHERE organization_id=? AND branch_id=?
            AND purpose='invite' AND expires>unixepoch() LIMIT 1 OFFSET 99""",
        (org, branch),
    ).fetchone():
        raise Refusal(429, "rate_limited")
    return issue(conn, org, branch, None, "invite")


def activate(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    physical: bool = False,
) -> str:
    """Issue one printed proof or immediately invalidate old web access for recovery."""
    code = issue(conn, org, branch, customer_id, "physical" if physical else "activate")
    if not physical:
        conn.execute("DELETE FROM portal_account WHERE customer_id=?", (customer_id,))
        conn.execute(
            "DELETE FROM portal_code WHERE customer_id=? AND purpose!='activate'",
            (customer_id,),
        )
        reward_notice_ops.revoke_push_subscriptions_in_tx(
            conn,
            org,
            branch,
            customer_id,
            action="revoked_session",
            reason="account_recovery",
            actor_kind="system",
            actor_id=None,
        )
    log(conn, customer_id, "physical" if physical else "activate")
    return code


def resolve(conn: sqlite3.Connection, org: str, branch: str, code: str) -> str | None:
    """Resolve a presentation only. Never accept this QR for spending."""
    row = conn.execute(
        """SELECT customer_id FROM portal_code WHERE digest=? AND organization_id=? AND branch_id=?
        AND purpose='present' AND created<=unixepoch() AND expires>unixepoch()
        AND EXISTS (SELECT 1 FROM portal_account a WHERE a.customer_id=portal_code.customer_id
        AND session IS NOT NULL AND issued<=unixepoch() AND expires>unixepoch())""",
        (digest(code), org, branch),
    ).fetchone()
    return str(row[0]) if row else None


def consume(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    reward_id: str,
    cost: int,
    register_id: str,
    code: str,
    *,
    portal_enabled: bool = False,
) -> None:
    """Burn one authorization atomically with the counter action or roll both back."""
    used = conn.execute(
        """DELETE FROM portal_code WHERE digest=? AND organization_id=? AND branch_id=?
        AND customer_id=? AND created<=unixepoch() AND expires>unixepoch()
        AND NOT EXISTS (SELECT 1 FROM portal_request p WHERE p.customer_id=portal_code.customer_id)
        AND (purpose='physical' OR (? AND purpose='authorize' AND reward_id=? AND cost=? AND register_id=?
        AND EXISTS (SELECT 1 FROM sales_shift s WHERE s.id=portal_code.shift_id AND s.closed IS NULL)
        AND program_version=(SELECT p.version FROM loyalty_program p JOIN loyalty_scope l
           ON p.organization_id=l.organization_id AND p.branch_id=l.host_branch_id
           WHERE l.organization_id=portal_code.organization_id AND l.branch_id=portal_code.branch_id
           AND p.draft=0 AND p.start<=unixepoch() ORDER BY p.version DESC LIMIT 1)
        AND EXISTS (SELECT 1 FROM portal_account a WHERE a.customer_id=portal_code.customer_id
        AND session IS NOT NULL AND issued<=unixepoch() AND expires>unixepoch()))) RETURNING purpose""",
        (
            digest(code),
            org,
            branch,
            customer_id,
            portal_enabled,
            reward_id,
            cost,
            register_id,
        ),
    ).fetchone()
    if not used:
        raise Refusal(403, "forbidden")
    log(conn, customer_id, "used_" + used[0])
