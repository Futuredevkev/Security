"""Branch queue, lease transitions and receipt-bound conversion."""

import hashlib
import json
import secrets
import sqlite3
import time
from typing import Literal
from uuid import uuid4

from pydantic import Field

from . import staff_notices
from .models import Identifier, Input, TelegramSettings
from .order_rules import (
    Level,
    Rules,
    allocate,
    attribution,
    event,
    policy,
    require,
    validate_staff,
)
from .sales_inputs import Credit, Currency, Item, Purchase
from .service import Refusal, Service, Session
from .store import Row, Store


class Draft(Input):
    """Line amounts are net totals. No personal notes or credentials."""

    items: list[Item] = Field(min_length=1, max_length=48)
    currency: Currency
    credit: Credit
    note: Literal["", "gift", "pickup", "delivery"] = ""
    identify: bool = False


_CORRECT_REASONS = ("mapping", "split", "self_purchase", "duplicate", "other")
_SETTLE_REASONS = ("inactive_staff", "transferred_staff", "period_ended")
_RETURN_REASONS = ("price", "stock", "customer_id", "changed_mind", "other")


class Command(Input):
    """Scoped reads and compare-and-swap writes."""

    branch_id: Identifier
    register_id: Identifier | None = None
    action: Literal[
        "list",
        "configure",
        "map",
        "save",
        "send",
        "cancel",
        "claim",
        "release",
        "return",
        "history",
        "accept",
        "dispute",
        "correct",
        "settle",
    ]
    id: Identifier | None = None
    version: int = Field(default=0, ge=0, lt=2**63)
    stamp: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    level: Level = "branch"
    rules: Rules | None = None
    draft: Draft | None = None
    token: str | None = Field(default=None, pattern="^O-[0-9A-F]{16}$")
    external: str | None = Field(default=None, pattern="^[A-Za-z0-9_.-]{1,32}$")
    credit: Credit | None = None
    reason: (
        Literal[
            "mapping",
            "split",
            "self_purchase",
            "duplicate",
            "inactive_staff",
            "transferred_staff",
            "period_ended",
            "other",
        ]
        | None
    ) = None
    return_reason: (
        Literal["price", "stock", "customer_id", "changed_mind", "other"] | None
    ) = None


def _validate(
    store: Store, branch: str, draft: Draft, rules: Row, currency: str
) -> None:
    require(rules["orders"] and draft.currency == currency)
    require(0 < sum(line.amount for line in draft.items) <= 10**11)
    require(rules["attribution"] or draft.credit.mode == "none")
    validate_staff(store.conn, branch, draft.credit)
    if rules["prices"]:
        for line in draft.items:
            unit = rules["prices"].get(line.sku)
            require(unit)
            gross = unit * line.quantity
            require(
                gross * (10000 - rules["discount"])
                <= line.amount * 10000
                <= gross * 10000
            )


def _ended_periods(
    conn: sqlite3.Connection, org: str, branch: str, now: int
) -> list[Row]:
    """Return published incentive periods in this branch that have already ended."""
    periods: list[Row] = []
    for row in conn.execute(
        """SELECT d.plan, d.evidence AS draft_ev, p.evidence AS pub_ev,
            (SELECT evidence FROM incentive_event
             WHERE plan=d.plan AND action='pause'
             ORDER BY version DESC LIMIT 1) AS pause_ev
        FROM incentive_event d
        JOIN incentive_event p ON p.plan=d.plan AND p.action='publish'
        WHERE d.org=? AND d.branch=? AND d.action='draft'
        ORDER BY d.seq DESC LIMIT 100""",
        (org, branch),
    ):
        draft_ev = json.loads(row["draft_ev"])
        pub_ev = json.loads(row["pub_ev"])
        pause_ev = json.loads(row["pause_ev"]) if row["pause_ev"] else {}
        end = int(draft_ev["end"])
        if end > now:
            continue
        periods.append(
            dict(
                start=int(pub_ev.get("start", draft_ev["start"])),
                end=end,
                cutoff=int(pub_ev.get("cutoff", 2**63 - 1)),
                stop=int(pause_ev.get("stop", 2**63 - 1)),
                currency=draft_ev["currency"],
                members=set(draft_ev["rules"]["members"]),
            )
        )
    return periods


def _settle_conditions(
    conn: sqlite3.Connection,
    org: str,
    branch: str,
    sale: Row,
    current: Row,
    now: int,
    ended_periods: list[Row] | None = None,
) -> dict[str, set[str]]:
    """Compute server-verified settlement conditions for unanswered participants."""
    credit = current["credit"]
    responses = current["responses"]
    if credit["mode"] == "pending" or "dispute" in responses.values():
        return {}
    unanswered = [u for u in credit["shares"] if u not in responses]
    if not unanswered:
        return {}
    periods = (
        _ended_periods(conn, org, branch, now)
        if ended_periods is None
        else ended_periods
    )
    in_ended_period = any(
        sale["currency"] == period["currency"]
        and period["start"] <= sale["ts"] < period["end"]
        and period["cutoff"] < sale["seq"] <= period["stop"]
        and bool(credit["shares"].keys() & period["members"])
        for period in periods
    )
    conditions: dict[str, set[str]] = {}
    for participant_id in unanswered:
        user_row = conn.execute(
            "SELECT active,branch_id FROM users WHERE organization_id=? AND id=?",
            (org, participant_id),
        ).fetchone()
        reasons: set[str] = set()
        if not user_row or not user_row["active"]:
            reasons.add("inactive_staff")
        elif user_row["branch_id"] != branch:
            reasons.add("transferred_staff")
        if in_ended_period:
            reasons.add("period_ended")
        if reasons:
            conditions[participant_id] = reasons
    return conditions


def _review(
    store: Store,
    actor: Row,
    cmd: Command,
    now: int,
    chats: TelegramSettings | None = None,
) -> Row:
    sql = store.conn.execute
    user = actor["id"]
    if not cmd.id:
        raise Refusal(403, "forbidden")
    sale = sql(
        "SELECT seq,ts,amount,actor_id,refunded,currency FROM sales_entry WHERE organization_id=? AND branch_id=? AND id=? AND action='purchase'",
        (actor["organization_id"], cmd.branch_id, cmd.id),
    ).fetchone()
    rows = sql(
        "SELECT * FROM order_event WHERE subject=? ORDER BY version DESC LIMIT 50",
        (cmd.id,),
    ).fetchall()
    require(sale and rows and cmd.id, 403)
    current = json.loads(rows[0]["evidence"])
    manager = actor["role"] in ("owner", "manager")
    participant = user in current["credit"]["shares"]
    independent = (
        manager
        and user not in (sale["actor_id"], current.get("creator"))
        and not participant
    )
    require(manager or participant or sale["actor_id"] == user, 403)
    if cmd.action == "history":
        settle_reasons: list[str] = []
        if independent:
            conds = _settle_conditions(
                store.conn,
                actor["organization_id"],
                cmd.branch_id,
                dict(sale),
                current,
                now,
            )
            settle_reasons = sorted({r for rs in conds.values() for r in rs})
        history_events = [
            {**dict(row), "evidence": json.loads(row["evidence"])}
            for row in (rows if manager else rows[:1])
        ]
        staff_ids: set[str] = set()
        for ev_item in history_events:
            if ev_item.get("actor"):
                staff_ids.add(str(ev_item["actor"]))
            ev_body = ev_item["evidence"]
            for field in ("cashier", "creator", "approver"):
                if ev_body.get(field):
                    staff_ids.add(str(ev_body[field]))
            staff_ids.update(str(u) for u in ev_body["credit"]["shares"])
        return dict(
            remaining=sale["amount"] - sale["refunded"],
            currency=sale["currency"],
            events=history_events,
            settle_reasons=settle_reasons,
            staff_names=store.usernames(actor["organization_id"], staff_ids),
        )
    require(cmd.version == rows[0]["version"] and cmd.id)
    if cmd.action == "correct":
        if cmd.credit is None:
            raise Refusal(409, "conflict")
        require(
            independent
            and user not in cmd.credit.shares
            and cmd.reason in _CORRECT_REASONS,
            403,
        )
        validate_staff(store.conn, cmd.branch_id, cmd.credit)
        current.pop("settlements", None)
        current.update(
            credit=cmd.credit.model_dump(),
            responses={},
            allocated=allocate(sale["amount"], cmd.credit),
            reason=cmd.reason,
            approver=user,
        )
    elif cmd.action == "settle":
        require(independent, 403)
        require(cmd.reason in _SETTLE_REASONS)
        conds = _settle_conditions(
            store.conn,
            actor["organization_id"],
            cmd.branch_id,
            dict(sale),
            current,
            now,
        )
        eligible = [u for u, rs in conds.items() if cmd.reason in rs]
        require(eligible)
        settlements = dict(current.get("settlements") or {})
        for participant_id in eligible:
            current["responses"][participant_id] = "settled"
            settlements[participant_id] = dict(
                actor=user,
                reason=cmd.reason,
                ts=now,
            )
        current["settlements"] = settlements
    else:
        require(
            participant
            and (
                user not in current["responses"]
                or current["responses"][user] in ("accept", "settled")
                and cmd.action == "dispute"
            ),
            403,
        )
        current["responses"][user] = cmd.action
    event(store.conn, cmd.id, cmd.version + 1, user, now, cmd.action, current)
    if cmd.action == "dispute":
        staff_notices.record(
            store.conn,
            chats=chats,
            org=actor["organization_id"],
            branch=cmd.branch_id,
            event="sale.disputed",
            audience=staff_notices.RESPONSIBLE,
            subject=cmd.id,
            occurrence=str(cmd.version + 1),
            reason="",
            now=now,
        )
    return dict(version=cmd.version + 1)


def execute(service: Service, session: Session, cmd: Command, key: str) -> Row:
    """Serialize branch changes and retain retry receipts without handoff tokens."""
    write = cmd.action != "list"
    with service.store(write=write) as store:
        actor = service.actor(store, session, write=True, allow_seller=True)
        require(
            service.settings.sales and actor["branch_id"] in (None, cmd.branch_id), 403
        )
        org = actor["organization_id"]
        sql = store.conn.execute
        now = int(time.time())
        rules = policy(store.conn, org, cmd.branch_id, cmd.register_id)
        if cmd.action not in ("list", "history"):
            require(
                not sql(
                    "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
                ).fetchone()
            )
            previous = store.previous(actor, key)
            if previous:
                require(previous["fingerprint"] == service.customer_fingerprint(cmd))
                return dict(json.loads(previous["result"]))
        if cmd.action == "claim" and cmd.token:
            minute = now // 60
            count = sql(
                """INSERT INTO order_attempt VALUES(?,?,1) ON CONFLICT(actor)
            DO UPDATE SET attempts=CASE WHEN minute=excluded.minute THEN attempts+1 ELSE 1 END,minute=excluded.minute RETURNING attempts""",
                (actor["id"], minute),
            ).fetchone()[0]
            if count > 10:
                return {"denied": True}
        result = _apply(store, actor, cmd, now, rules, service.settings.telegram)
        if cmd.action != "list":
            store.audit(
                actor,
                "orders." + cmd.action,
                result.get("id") or cmd.id or cmd.branch_id,
                cmd.branch_id,
            )
            if cmd.action != "history":
                store.remember(
                    actor,
                    key,
                    service.customer_fingerprint(cmd),
                    json.dumps({k: v for k, v in result.items() if k != "token"}),
                )
        return result


def _apply(
    store: Store,
    actor: Row,
    cmd: Command,
    now: int,
    rules: Row,
    chats: TelegramSettings | None = None,
) -> Row:
    sql = store.conn.execute
    org, user, role = actor["organization_id"], actor["id"], actor["role"]
    branch, register, action = cmd.branch_id, cmd.register_id, cmd.action
    scope = (org, branch)
    if action == "configure":
        require(role == "owner", 403)
        layer = rules["layers"].get(cmd.level)
        if (
            not layer
            or cmd.rules is None
            or cmd.version != layer["version"]
            or cmd.stamp
            and cmd.stamp != rules["stamp"]
            or cmd.rules.prices
            and cmd.level != "branch"
        ):
            raise Refusal(409, "conflict")
        sql(
            "INSERT INTO order_policy VALUES(?,?,?,?,?,?)",
            (
                org,
                layer["scope"],
                cmd.version + 1,
                user,
                now,
                cmd.rules.model_dump_json(),
            ),
        )
        return policy(store.conn, org, branch, register)
    if action == "map":
        require(role == "owner" and cmd.external and rules["attribution"], 403)
        if cmd.id:
            validate_staff(
                store.conn, branch, Credit(mode="individual", shares={cmd.id: 10000})
            )
        sql(
            "DELETE FROM pos_seller WHERE branch=? AND external=?",
            (branch, cmd.external),
        )
        if cmd.id:
            sql(
                "INSERT INTO pos_seller VALUES(?,?,?,?,?)",
                (branch, cmd.external, cmd.id, now, user),
            )
        return {}
    if action in ("history", "accept", "dispute", "correct", "settle"):
        return _review(store, actor, cmd, now, chats)
    seller = role == "seller"
    shift = (
        sql(
            """SELECT id FROM sales_shift WHERE organization_id=? AND branch_id=? AND register_id=? AND actor_id=? AND closed IS NULL
        AND (?='cashier' OR EXISTS(SELECT 1 FROM sales_assignment WHERE branch_id=? AND actor_id=?))""",
            (*scope, register, user, role, branch, user),
        ).fetchone()
        if not seller
        else None
    )
    currency = sql("SELECT currency FROM organizations WHERE id=?", (org,)).fetchone()[
        0
    ]
    if action == "list":
        rows: list[Row] = []
        if seller:
            rows = sql(
                "SELECT * FROM mobile_order WHERE creator=? AND org=? AND branch=? ORDER BY expires DESC LIMIT 50",
                (user, *scope),
            ).fetchall()
        elif (shift and rules["orders"]) or role in ("manager", "owner"):
            rows = sql(
                "SELECT * FROM mobile_order WHERE org=? AND branch=? AND state IN ('sent','taken') AND expires>? ORDER BY (shift=?) DESC,expires,id LIMIT 50",
                (*scope, now, shift[0] if shift else None),
            ).fetchall()
        else:
            rows = []
        items = []
        creator_ids = {str(r["creator"]) for r in rows}
        active_creators: set[str] = set()
        if creator_ids:
            marks = ",".join("?" for _ in creator_ids)
            active_creators = {
                str(r[0])
                for r in sql(
                    f"SELECT id FROM users WHERE organization_id=? AND branch_id=? AND active=1 AND presale=1 AND id IN ({marks})",
                    (org, branch, *creator_ids),
                )
            }
        for row in rows:
            item = {
                k: row[k]
                for k in ("id", "creator", "version", "state", "sale", "expires")
            }
            if row["state"] not in ("sold", "cancelled") and row["expires"] <= now:
                item["state"] = "expired"
            item.update(
                **json.loads(row["details"]),
                mine=bool(
                    row["state"] == "taken"
                    and shift
                    and row["shift"] == shift[0]
                    and row["lease"] > now
                ),
                available=row["lease"] <= now,
                creator_active=str(row["creator"]) in active_creators,
            )
            items.append(item)
        if role != "owner":
            rules.pop("layers")

        def inbox(recipient: str) -> list[str]:
            return [
                r[0]
                for r in sql(
                    "SELECT sale FROM credit_inbox WHERE branch=? AND recipient=? ORDER BY ts DESC LIMIT 50",
                    (branch, recipient),
                )
            ]

        unanswered: list[str] = []
        if role in ("owner", "manager"):
            ended = _ended_periods(store.conn, org, branch, now)
            candidates = sql(
                """SELECT s.id, s.seq, s.ts, s.amount, s.actor_id, s.refunded, s.currency, o.evidence
                FROM (
                    SELECT sale, max(ts) AS latest_ts
                    FROM credit_inbox
                    WHERE branch=? AND recipient<>'review'
                    GROUP BY sale
                    ORDER BY latest_ts DESC
                    LIMIT 50
                ) c
                JOIN sales_entry s ON s.organization_id=? AND s.branch_id=? AND s.id=c.sale AND s.action='purchase'
                JOIN order_event o ON o.subject=s.id AND o.version=(
                    SELECT max(version) FROM order_event WHERE subject=s.id
                )""",
                (branch, org, branch),
            ).fetchall()
            for cand in candidates:
                ev = json.loads(cand["evidence"])
                if _settle_conditions(
                    store.conn,
                    org,
                    branch,
                    dict(cand),
                    ev,
                    now,
                    ended_periods=ended,
                ):
                    unanswered.append(str(cand["id"]))

        mine_ids = inbox(user)
        mine_status: dict[str, str] = {}
        if mine_ids:
            marks = ",".join("?" for _ in mine_ids)
            ev_rows = sql(
                f"""SELECT o.subject, o.evidence
                FROM order_event o
                WHERE o.subject IN ({marks})
                  AND o.version=(SELECT max(version) FROM order_event WHERE subject=o.subject)""",
                mine_ids,
            ).fetchall()
            for ev_row in ev_rows:
                ev = json.loads(ev_row["evidence"])
                sid = str(ev_row["subject"])
                if user in ev["credit"]["shares"]:
                    mine_status[sid] = str(ev["responses"].get(user) or "pending")
                else:
                    mine_status[sid] = "reassigned"
        staff_ids = {str(item["creator"]) for item in items} | {
            str(uid) for item in items for uid in item["draft"]["credit"]["shares"]
        }
        return dict(
            items=items,
            policy=rules,
            currency=currency,
            operate=bool(shift),
            mine=mine_ids,
            mine_status=mine_status,
            reviews=inbox("review") if role in ("owner", "manager") else [],
            unanswered=unanswered,
            staff_names=store.usernames(org, staff_ids),
        )
    token = None
    lease = 0
    holder = None
    if action == "claim" and cmd.token:
        require(shift, 403)
        row = sql(
            "SELECT * FROM mobile_order WHERE org=? AND branch=? AND token=? AND expires>?",
            (*scope, hashlib.sha256(cmd.token.encode()).hexdigest(), now),
        ).fetchone()
        if not row or json.loads(row["details"]).get("token_until", 0) <= now:
            return {"denied": True}
    else:
        row = sql(
            "SELECT * FROM mobile_order WHERE org=? AND branch=? AND id=?",
            (*scope, cmd.id),
        ).fetchone()
        if (
            row
            and action in ("claim", "release", "return")
            and row["state"] == "cancelled"
            and not sql(
                "SELECT 1 FROM users WHERE id=? AND branch_id=? AND active=1 AND presale=1",
                (row["creator"], branch),
            ).fetchone()
        ):
            raise Refusal(409, "creator_inactive")
        require(
            (row and row["version"] == cmd.version)
            or (not cmd.id and action == "save" and not cmd.version)
        )
    if row:
        require(
            row["expires"] > now
            and row["state"] not in ("sold", "expired", "cancelled")
        )
        subject, version, state, creator = (
            row["id"],
            row["version"] + 1,
            row["state"],
            row["creator"],
        )
        details = json.loads(row["details"])
        draft = Draft.model_validate(details["draft"])
    else:
        if not cmd.draft:
            raise Refusal(409, "conflict")
        subject, version, state, creator = uuid4().hex, 1, "draft", user
        draft = cmd.draft
        details = {}
    if action in ("save", "send", "cancel"):
        creator_active = bool(
            sql(
                "SELECT 1 FROM users WHERE id=? AND branch_id=? AND active=1 AND presale=1",
                (creator, branch),
            ).fetchone()
        )
        shift_cancel_inactive = (
            action == "cancel"
            and bool(shift)
            and bool(row)
            and state == "taken"
            and row["shift"] == (shift[0] if shift else None)
            and not creator_active
        )
        require(
            (seller and creator == user)
            or action == "cancel"
            and (role in ("manager", "owner") or shift_cancel_inactive),
            403,
        )
        require(state != "taken" or row["lease"] <= now or shift_cancel_inactive)
        if action == "cancel":
            state = "cancelled"
        else:
            require(not register, 403)
            if action == "save":
                if cmd.draft is None:
                    raise Refusal(409, "conflict")
                draft = cmd.draft
            _validate(store, branch, draft, rules, currency)
            require(action == "save" or details["policy"] == rules["stamp"])
            details = dict(draft=draft.model_dump(), policy=rules["stamp"])
            state = "draft" if action == "save" else "sent"
            if action == "send":
                details["token_until"] = now + 300
                token = "O-" + secrets.token_hex(8).upper()
    else:
        if not shift:
            raise Refusal(403, "forbidden")
        if action == "claim":
            require(state == "sent" or state == "taken" and row["lease"] <= now)
            _validate(store, branch, draft, rules, currency)
            require(details["policy"] == policy(store.conn, org, branch, None)["stamp"])
            state, holder, lease = "taken", shift[0], now + 300
            details["lease_policy"] = rules["stamp"]
        else:
            require(
                state == "taken" and row["shift"] == shift[0] and row["lease"] > now
            )
            state = "sent" if action == "release" else "returned"
            if action == "return":
                if cmd.return_reason is not None:
                    require(cmd.return_reason in _RETURN_REASONS)
                    details["return_reason"] = cmd.return_reason
                else:
                    details.pop("return_reason", None)
                details["returned_at"] = now
    digest = hashlib.sha256(token.encode()).hexdigest() if token else None
    sql(
        """INSERT INTO mobile_order VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL)
    ON CONFLICT(id) DO UPDATE SET version=excluded.version,state=excluded.state,token=excluded.token,
    lease=excluded.lease,shift=excluded.shift,details=excluded.details""",
        (
            subject,
            org,
            branch,
            creator,
            version,
            state,
            row["expires"] if row else now + 86400,
            digest,
            lease,
            holder,
            json.dumps(details),
        ),
    )
    event(
        store.conn,
        subject,
        version,
        user,
        now,
        action,
        dict(**details, state=state, shift=holder),
    )
    if action == "return":
        staff_notices.record(
            store.conn,
            chats=chats,
            org=org,
            branch=branch,
            event="order.returned",
            audience=creator,
            subject=subject,
            occurrence=str(version),
            reason=details.get("return_reason", ""),
            now=now,
        )
    return dict(id=subject, state=state, version=version, token=token)


def convert(
    store: Store,
    actor: Row,
    body: Purchase,
    sale: str,
    shift: str | None,
    now: int,
    pos: Row | None,
) -> None:
    """Run after journaling but before committing the purchase."""
    org, user, branch = actor["organization_id"], actor["id"], body.branch_id
    sql = store.conn.execute
    if not body.order and not body.credit and not pos:
        return
    rules = policy(store.conn, org, branch, body.register_id)
    proof: Row = {}
    source = "direct"
    credit = body.credit
    if body.order:
        link = body.order
        row = sql(
            """SELECT * FROM mobile_order WHERE org=? AND branch=? AND id=? AND version=? AND state='taken'
            AND shift=? AND lease>? AND expires>?""",
            (org, branch, link.id, link.version, shift, now, now),
        ).fetchone()
        if not row:
            existing = sql(
                "SELECT creator, state FROM mobile_order WHERE org=? AND branch=? AND id=?",
                (org, branch, link.id),
            ).fetchone()
            if (
                existing
                and existing["state"] == "cancelled"
                and not sql(
                    "SELECT 1 FROM users WHERE id=? AND branch_id=? AND active=1 AND presale=1",
                    (existing["creator"], branch),
                ).fetchone()
            ):
                raise Refusal(409, "creator_inactive")
        require(row and not credit)
        if not sql(
            "SELECT 1 FROM users WHERE id=? AND branch_id=? AND active=1 AND presale=1",
            (row["creator"], branch),
        ).fetchone():
            raise Refusal(409, "creator_inactive")
        details = json.loads(row["details"])
        draft = Draft.model_validate(details["draft"])
        require(
            link.policy == rules["stamp"] == details["lease_policy"]
            and draft.items == body.items
        )
        require(not draft.identify or body.code)
        _validate(
            store,
            branch,
            draft,
            rules,
            sql("SELECT currency FROM organizations WHERE id=?", (org,)).fetchone()[0],
        )
        sql(
            "UPDATE mobile_order SET state='sold',version=version+1,sale=? WHERE id=?",
            (sale, link.id),
        )
        event(store.conn, link.id, link.version + 1, user, now, "sold", dict(sale=sale))
        source = "order"
        proof = dict(order=link.id, creator=row["creator"], order_version=link.version)
        credit = draft.credit if rules["attribution"] else None
    elif pos and rules["attribution"]:
        source = "pos"
        credit = Credit(mode="pending")
        mapped = sql(
            """SELECT p.* FROM pos_seller p JOIN users u ON u.id=p.seller AND u.branch_id=p.branch AND u.active=1
          WHERE p.branch=? AND external=? AND since<=? AND ?<=?""",
            (branch, pos["seller"], pos["occurred"], pos["occurred"], now),
        ).fetchone()
        proof = dict(**pos, mapping=dict(mapped) if mapped else None)
        if mapped and pos["kind"] == "pos-v1":
            credit = Credit(mode="individual", shares={mapped["seller"]: 10000})
    if credit:
        require(rules["attribution"])
        validate_staff(store.conn, branch, credit)
        attribution(
            store.conn,
            sale,
            user,
            now,
            body.amount,
            credit,
            source,
            rules["stamp"],
            branch=branch,
            cashier=user,
            versions={k: v["version"] for k, v in rules["layers"].items()},
            **proof,
        )
