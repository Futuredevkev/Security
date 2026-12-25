"""Voluntary synthetic shift goals and nonmonetary recognition."""

import time
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field

from .models import Identifier, Input
from .service import Refusal, Service, Session
from .store import Row, Store


class Scope(Input):
    branch_id: Identifier
    register_id: Identifier


class View(Scope):
    before: Identifier | None = None


class Assignment(Scope):
    shift: Identifier


class Offer(Assignment):
    action: Literal["offer"]
    hours: int = Field(ge=1, le=12)
    rate: int = Field(ge=1, le=5)


class Response(Assignment):
    action: Literal["accept", "decline"]


class Claim(Assignment):
    action: Literal["claim"]
    sale: Identifier


class Appeal(Assignment):
    action: Literal["appeal"]
    reason: Literal["opportunity", "credit", "returns"]


class Decision(Assignment):
    action: Literal["grant", "uphold"]
    reason: Literal["verified", "exception"]


Command = Annotated[
    Offer | Response | Claim | Appeal | Decision, Field(discriminator="action")
]


def _check(valid: object) -> None:
    if not valid:
        raise Refusal(409, "conflict")


def _claimable(store: Store, shift: str, worker: str) -> list[Row]:
    """Return recent eligible manual shift purchases not yet claimed."""
    rows = store.conn.execute(
        """SELECT e.id, e.ts, e.amount, e.currency, e.reference
        FROM sales_entry e
        WHERE e.shift_id=? AND e.actor_id=?
          AND e.action='purchase' AND e.refunded=0
          AND e.seq > (SELECT cutoff FROM team_event WHERE shift=? AND action='accept')
          AND NOT EXISTS(SELECT 1 FROM pos_posting WHERE sale=e.id)
          AND NOT EXISTS(SELECT 1 FROM team_event WHERE sale=e.id)
        ORDER BY e.seq DESC LIMIT 50""",
        (shift, worker, shift),
    ).fetchall()
    return [dict(row) for row in rows]


def _summary(store: Store, goal: Row) -> Row:
    events = [
        dict(row)
        for row in store.conn.execute(
            """SELECT t.action,t.ts,t.reason,t.sale,e.refunded>0 AS refunded
        FROM team_event t LEFT JOIN sales_entry e ON t.sale=e.id
        WHERE t.shift=? ORDER BY t.seq LIMIT 104""",
            (goal["shift"],),
        )
    ]
    actions = {event["action"] for event in events}
    state = next(
        a
        for a in ("grant", "uphold", "appeal", "decline", "accept", "offer")
        if a in actions
    )
    claims = [e for e in events if e["sale"]]
    count = sum(e["refunded"] == 0 for e in claims)
    closed = goal["closed"] is not None
    return dict(
        shift=goal["shift"],
        badge=goal["badge"],
        worker=goal["worker"],
        hours=goal["hours"],
        target=goal["target"],
        closed=closed,
        revoked=bool(goal["revoked"]),
        events=events,
        state=state,
        count=count,
        star=closed
        and not goal["revoked"]
        and (
            state == "grant"
            or (state in ("accept", "uphold") and count >= goal["target"])
        ),
    )


def _change(
    store: Store, actor: Row, body: Command, key: str, fingerprint: str
) -> None:
    sql = store.conn.execute
    user = actor["id"]
    scope = (actor["organization_id"], body.branch_id, body.register_id, body.shift)
    role = (
        "manager"
        if isinstance(body, Offer)
        else "owner"
        if isinstance(body, Decision)
        else "cashier"
    )
    if actor["role"] != role:
        raise Refusal(403, "forbidden")
    previous = sql(
        "SELECT fingerprint FROM team_event WHERE actor=? AND token=?", (user, key)
    ).fetchone()
    if previous:
        _check(previous[0] == fingerprint)
        return
    shift = sql(
        """SELECT s.actor_id,s.closed,u.active,u.branch_id,u.role,u.presale FROM sales_shift s
        JOIN users u ON u.id=s.actor_id WHERE s.organization_id=? AND s.branch_id=? AND s.register_id=? AND s.id=?""",
        scope,
    ).fetchone()
    if not shift or (role == "cashier" and shift["actor_id"] != user):
        raise Refusal(404, "not_found")
    goal = sql("SELECT * FROM team_goal WHERE shift=?", (body.shift,)).fetchone()
    cutoff = None
    if isinstance(body, Offer):
        _check(
            not goal
            and shift["closed"] is None
            and shift["active"]
            and shift["role"] == "cashier"
            and not shift["presale"]
            and shift["branch_id"] == body.branch_id
        )
        sql(
            """INSERT INTO team_goal(organization_id,branch_id,register_id,shift,badge,worker,proposer,hours,target)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                *scope,
                uuid4().hex,
                shift["actor_id"],
                user,
                body.hours,
                body.rate * body.hours,
            ),
        )
    else:
        _check(goal and not goal["revoked"])
        status = _summary(store, dict(goal, closed=shift["closed"]))
        state = status["state"]
        if isinstance(body, Response):
            _check(not status["closed"] and state == "offer")
            cutoff = sql(
                "SELECT coalesce(max(seq),0) FROM sales_entry WHERE organization_id=? AND branch_id=?",
                scope[:2],
            ).fetchone()[0]
        elif isinstance(body, Claim):
            _check(
                not status["closed"]
                and state == "accept"
                and len(status["events"]) < 102
            )
            _check(
                sql(
                    """SELECT 1 FROM sales_entry e WHERE e.id=? AND e.shift_id=? AND e.actor_id=?
                AND e.action='purchase' AND e.refunded=0 AND e.seq>
                (SELECT cutoff FROM team_event WHERE shift=? AND action='accept')
                AND NOT EXISTS(SELECT 1 FROM pos_posting WHERE sale=e.id)
                AND NOT EXISTS(SELECT 1 FROM team_event WHERE sale=e.id)""",
                    (body.sale, body.shift, user, body.shift),
                ).fetchone()
            )
        elif isinstance(body, Appeal):
            _check(status["closed"] and state == "accept")
        else:
            _check(state == "appeal" and user not in (goal["worker"], goal["proposer"]))
            _check((body.action == "grant") == (body.reason == "exception"))
    sql(
        """INSERT INTO team_event(shift,actor,token,fingerprint,action,ts,reason,cutoff,sale)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            body.shift,
            user,
            key,
            fingerprint,
            body.action,
            int(time.time()),
            body.reason if isinstance(body, (Appeal, Decision)) else None,
            cutoff,
            body.sale if isinstance(body, Claim) else None,
        ),
    )
    store.audit(actor, "team.change", body.register_id, body.branch_id)


def execute(
    service: Service, session: Session, body: View | Command, key: str = ""
) -> Row:
    """Check grants, record evidence and release only the requested register."""
    with service.store(write=True) as store:
        actor = service.actor(store, session, write=True)
        org = actor["organization_id"]
        register = store.find("registers", org, body.register_id)
        if not (
            service.settings.sales
            and service.settings.team
            and actor["role"] in ("cashier", "manager", "owner")
            and actor["branch_id"] in (None, body.branch_id)
            and register
            and register["branch_id"] == body.branch_id
        ):
            raise Refusal(403, "forbidden")
        if store.conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone():
            raise Refusal(409, "frozen")
        if not isinstance(body, View):
            _change(store, actor, body, key, service.customer_fingerprint(body))
            return {"shift": body.shift}
        personal = actor["role"] == "cashier"
        boundary = 2**63 - 1
        if body.before:
            prior = store.conn.execute(
                "SELECT seq,worker FROM team_goal WHERE organization_id=? AND branch_id=? AND register_id=? AND badge=?",
                (org, body.branch_id, body.register_id, body.before),
            ).fetchone()
            if not prior or personal and prior["worker"] != actor["id"]:
                raise Refusal(404, "not_found")
            boundary = prior["seq"]
        rows = store.conn.execute(
            """SELECT g.*,s.closed FROM team_goal g JOIN sales_shift s ON s.id=g.shift
            WHERE g.organization_id=? AND g.branch_id=? AND g.register_id=? AND g.seq<? """
            + ("AND g.worker=? " if personal else "")
            + "ORDER BY g.seq DESC LIMIT 6",
            (
                org,
                body.branch_id,
                body.register_id,
                boundary,
                *([actor["id"]] if personal else []),
            ),
        ).fetchall()
        current = None
        if actor["role"] == "manager":
            current = store.conn.execute(
                """SELECT s.id,s.actor_id FROM sales_shift s JOIN users u ON u.id=s.actor_id
                WHERE s.organization_id=? AND s.branch_id=? AND s.register_id=? AND s.closed IS NULL
                AND u.active=1 AND u.role='cashier' AND u.presale=0 AND u.branch_id=s.branch_id""",
                (org, body.branch_id, body.register_id),
            ).fetchone()
        items: list[Row] = []
        for r in rows[:5]:
            summary = _summary(store, dict(r))
            if (
                personal
                and not summary["closed"]
                and not summary["revoked"]
                and summary["state"] == "accept"
            ):
                summary["claimable"] = _claimable(store, summary["shift"], actor["id"])
            else:
                summary["claimable"] = []
            items.append(summary)
        staff_ids: set[str] = {str(g["worker"]) for g in items}
        if current and current["actor_id"]:
            staff_ids.add(str(current["actor_id"]))
        store.audit(actor, "team.read", body.register_id, body.branch_id)
        return dict(
            current=dict(current) if current else None,
            items=items,
            staff_names=store.usernames(org, staff_ids),
            next=rows[4]["badge"] if len(rows) > 5 else None,
        )
