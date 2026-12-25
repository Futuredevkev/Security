"""Leaf SQL helpers for reward notice state recomputation, cancellation, and export.

Kept free of imports from contact_preferences, private_profile, and reward_notices
so the commercial package dependency graph stays strictly acyclic.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Sequence
from typing import Any, Literal

Row = dict[str, Any]
NoticeState = Literal[
    "portal_only",
    "pending_review",
    "queued",
    "sending",
    "provider_accepted",
    "delivery_confirmed",
    "transient_failed",
    "permanent_rejected",
    "unknown_outcome",
    "suppressed",
    "cancelled",
    "expired",
]

_REASON_RE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_AGGREGATE_PRIORITY: tuple[NoticeState, ...] = (
    "delivery_confirmed",
    "provider_accepted",
    "sending",
    "queued",
    "pending_review",
    "transient_failed",
    "unknown_outcome",
    "permanent_rejected",
    "suppressed",
    "expired",
    "cancelled",
)


def sanitize_reason(reason: str | None) -> str | None:
    """Keep only bounded machine-readable ASCII reason tokens (never PII)."""
    if reason is None:
        return None
    cleaned = reason.strip().lower()
    if _REASON_RE.fullmatch(cleaned):
        return cleaned
    return "provider_error"


def aggregate_notice_state(
    dispatch_states: list[str], fallback: NoticeState = "portal_only"
) -> NoticeState:
    """Compute the deterministic logical notice state from per-channel dispatch rows."""
    if not dispatch_states:
        return fallback
    state_set = set(dispatch_states)
    for candidate in _AGGREGATE_PRIORITY:
        if candidate in state_set:
            return candidate
    return fallback


def log_notice_event(
    conn: sqlite3.Connection,
    *,
    notice_id: str,
    org: str,
    branch: str,
    ts: int,
    actor_kind: Literal["system", "owner", "titular", "provider"],
    actor_id: str | None,
    action: str,
    channel: str | None = None,
    reason: str | None = None,
) -> None:
    """Append one sanitized transition event to reward_notice_event."""
    conn.execute(
        """INSERT INTO reward_notice_event (
               notice_id, organization_id, branch_id, ts,
               actor_kind, actor_id, action, channel, reason
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            notice_id,
            org,
            branch,
            ts,
            actor_kind,
            actor_id,
            action,
            channel,
            sanitize_reason(reason),
        ),
    )


def recompute_notice_state_in_tx(
    conn: sqlite3.Connection,
    notice_id: str,
    ts: int,
    *,
    reason_override: str | None = None,
    fallback_state: NoticeState | None = None,
) -> NoticeState:
    """Recompute and persist parent reward_notice.state deterministically from dispatches."""
    row = conn.execute(
        "SELECT state, reason FROM reward_notice WHERE id=?", (notice_id,)
    ).fetchone()
    if row is None:
        return "cancelled"
    dispatches = conn.execute(
        """SELECT state, last_reason FROM reward_notice_dispatch
           WHERE notice_id=? ORDER BY priority ASC, created_ts ASC""",
        (notice_id,),
    ).fetchall()
    current_state: NoticeState = str(row["state"])  # type: ignore[assignment]
    if dispatches:
        next_state = aggregate_notice_state(
            [str(d["state"]) for d in dispatches], fallback="portal_only"
        )
        next_reason = (
            sanitize_reason(reason_override)
            if reason_override is not None
            else next(
                (
                    str(d["last_reason"])
                    for d in dispatches
                    if str(d["state"]) == next_state and d["last_reason"] is not None
                ),
                None,
            )
        )
    else:
        next_state = fallback_state if fallback_state is not None else current_state
        next_reason = (
            sanitize_reason(reason_override)
            if reason_override is not None
            else (str(row["reason"]) if row["reason"] is not None else None)
        )
    if next_state != current_state or next_reason != row["reason"]:
        conn.execute(
            """UPDATE reward_notice
               SET state=?, reason=?, version=version+1, updated_ts=?
               WHERE id=?""",
            (next_state, next_reason, ts, notice_id),
        )
    return next_state


def cancel_for_award_in_tx(
    conn: sqlite3.Connection,
    *,
    award_id: str,
    reason: str,
    actor_kind: Literal["system", "owner"],
    actor_id: str | None,
    ts: int,
    cancel_portal_notice: bool = False,
) -> int:
    """Cancel pending external dispatches when an award is redeemed, corrected, or expired."""
    safe_reason = sanitize_reason(reason) or "cancelled"
    if cancel_portal_notice:
        conn.execute(
            """UPDATE reward_portal_notice
               SET status='cancelled', updated_ts=?
               WHERE award_id=? AND status='active'""",
            (ts, award_id),
        )
    notices = conn.execute(
        "SELECT id, organization_id, branch_id, state FROM reward_notice WHERE award_id=?",
        (award_id,),
    ).fetchall()
    affected = 0
    for notice in notices:
        nid = str(notice["id"])
        org = str(notice["organization_id"])
        branch = str(notice["branch_id"])
        cur = conn.execute(
            """UPDATE reward_notice_dispatch
               SET state='cancelled', last_reason=?, next_attempt_ts=0, updated_ts=?
               WHERE notice_id=? AND state IN ('pending_review','queued','transient_failed')""",
            (safe_reason, ts, nid),
        )
        if cur.rowcount > 0:
            affected += cur.rowcount
            recompute_notice_state_in_tx(conn, nid, ts, reason_override=safe_reason)
            log_notice_event(
                conn,
                notice_id=nid,
                org=org,
                branch=branch,
                ts=ts,
                actor_kind=actor_kind,
                actor_id=actor_id,
                action="cancelled",
                reason=safe_reason,
            )
        elif (
            str(notice["state"]) in ("portal_only", "pending_review")
            and cancel_portal_notice
        ):
            conn.execute(
                """UPDATE reward_notice
                   SET state='cancelled', reason=?, version=version+1, updated_ts=?
                   WHERE id=?""",
                (safe_reason, ts, nid),
            )
            affected += 1
            log_notice_event(
                conn,
                notice_id=nid,
                org=org,
                branch=branch,
                ts=ts,
                actor_kind=actor_kind,
                actor_id=actor_id,
                action="cancelled",
                reason=safe_reason,
            )
    return affected


def cancel_for_customer_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    channels: Sequence[str] | None = None,
    purposes: Sequence[str] | None = None,
    reason: str,
    actor_kind: Literal["system", "owner", "titular", "provider"],
    actor_id: str | None,
    ts: int,
    cancel_portal_notices: bool = False,
) -> int:
    """Cancel pending external dispatches when contact, consent, or customer status changes."""
    safe_reason = sanitize_reason(reason) or "cancelled"
    if cancel_portal_notices:
        conn.execute(
            """UPDATE reward_portal_notice
               SET status='cancelled', updated_ts=?
               WHERE organization_id=? AND branch_id=? AND customer_id=? AND status='active'""",
            (ts, org, branch, customer_id),
        )
    params: list[object] = [org, branch, customer_id]
    purpose_sql = ""
    if purposes:
        marks = ",".join("?" for _ in purposes)
        purpose_sql = f" AND purpose IN ({marks})"
        params.extend(purposes)
    notices = conn.execute(
        f"""SELECT id FROM reward_notice
            WHERE organization_id=? AND branch_id=? AND customer_id=?{purpose_sql}""",
        params,
    ).fetchall()
    if not notices:
        return 0
    affected = 0
    for notice in notices:
        nid = str(notice["id"])
        d_params: list[object] = [safe_reason, ts, nid]
        ch_sql = ""
        if channels:
            ch_marks = ",".join("?" for _ in channels)
            ch_sql = f" AND channel IN ({ch_marks})"
            d_params.extend(channels)
        cur = conn.execute(
            f"""UPDATE reward_notice_dispatch
                SET state='cancelled', last_reason=?, next_attempt_ts=0, updated_ts=?
                WHERE notice_id=? AND state IN ('pending_review','queued','transient_failed'){ch_sql}""",
            d_params,
        )
        if cur.rowcount > 0:
            affected += cur.rowcount
            recompute_notice_state_in_tx(conn, nid, ts, reason_override=safe_reason)
            log_notice_event(
                conn,
                notice_id=nid,
                org=org,
                branch=branch,
                ts=ts,
                actor_kind=actor_kind,
                actor_id=actor_id if actor_kind == "owner" else None,
                action="cancelled",
                channel=channels[0] if channels and len(channels) == 1 else None,
                reason=safe_reason,
            )
    return affected


def customer_notices_for_export(
    conn: sqlite3.Connection, org: str, branch: str, customer_id: str
) -> list[Row]:
    """Return sanitized subject-scoped reward notices for rights export (no proofs/actors)."""
    rows = conn.execute(
        """SELECT n.id, n.campaign_id, n.award_id, n.purpose, n.occurrence,
                  n.state, n.reason, n.created_ts, n.updated_ts,
                  pn.read_ts AS portal_read_ts
           FROM reward_notice n
           LEFT JOIN reward_portal_notice pn ON pn.id=n.portal_notice_id
           WHERE n.organization_id=? AND n.branch_id=? AND n.customer_id=?
           ORDER BY n.created_ts DESC LIMIT 100""",
        (org, branch, customer_id),
    ).fetchall()
    return [dict(row) for row in rows]


def revoke_push_subscriptions_in_tx(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    customer_id: str,
    *,
    action: str,
    reason: str,
    actor_kind: Literal["titular", "owner", "staff", "provider", "system"],
    actor_id: str | None = None,
    cancel_dispatches: bool = True,
    ts: int | None = None,
) -> int:
    """Revoke all active push subscriptions for one customer without crypto imports."""
    stamp = int(time.time()) if ts is None else ts
    rows = conn.execute(
        """SELECT id FROM customer_push_subscription
           WHERE organization_id=? AND branch_id=? AND customer_id=? AND state='active'""",
        (org, branch, customer_id),
    ).fetchall()
    revoked = 0
    for row in rows:
        sub_id = str(row["id"])
        cur = conn.execute(
            """UPDATE customer_push_subscription
               SET state='revoked', revoked_ts=?, revoked_reason=?, updated_ts=?
               WHERE id=? AND state='active'""",
            (stamp, reason, stamp, sub_id),
        )
        if cur.rowcount > 0:
            revoked += 1
            conn.execute(
                """INSERT INTO customer_push_event (
                       organization_id, branch_id, customer_id, subscription_id, ts,
                       action, actor_kind, actor_id, reason
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    org,
                    branch,
                    customer_id,
                    sub_id,
                    stamp,
                    action,
                    actor_kind,
                    actor_id if actor_kind in ("owner", "staff") else None,
                    reason,
                ),
            )
    if revoked > 0 and cancel_dispatches:
        cancel_actor: Literal["system", "owner", "titular", "provider"] = (
            "owner"
            if actor_kind == "owner"
            else "titular"
            if actor_kind == "titular"
            else "provider"
            if actor_kind == "provider"
            else "system"
        )
        cancel_for_customer_in_tx(
            conn,
            org,
            branch,
            customer_id,
            channels=("push",),
            reason=reason,
            actor_kind=cancel_actor,
            actor_id=actor_id if cancel_actor == "owner" else None,
            ts=stamp,
        )
    return revoked
