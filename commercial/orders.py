"""Branch queue, lease transitions and receipt-bound conversion."""

import hashlib
import json
import secrets
import time
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .models import Identifier, Input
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
        Literal["mapping", "split", "self_purchase", "duplicate", "other"] | None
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


def _review(store: Store, actor: Row, cmd: Command, now: int) -> Row:
    sql = store.conn.execute
    user = actor["id"]
    if not cmd.id:
        raise Refusal(403, "forbidden")
    sale = sql(
        "SELECT amount,actor_id,refunded,currency FROM sales_entry WHERE organization_id=? AND branch_id=? AND id=? AND action='purchase'",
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
    require(manager or participant or sale["actor_id"] == user, 403)
    if cmd.action == "history":
        return dict(
            remaining=sale["amount"] - sale["refunded"],
            currency=sale["currency"],
            events=[
                {**dict(row), "evidence": json.loads(row["evidence"])}
                for row in (rows if manager else rows[:1])
            ],
        )
    require(cmd.version == rows[0]["version"] and cmd.id)
    if cmd.action == "correct":
        if cmd.credit is None:
            raise Refusal(409, "conflict")
        require(
            manager
            and user not in (sale["actor_id"], current.get("creator"))
            and not participant
            and user not in cmd.credit.shares
            and cmd.reason,
            403,
        )
        validate_staff(store.conn, cmd.branch_id, cmd.credit)
        current.update(
            credit=cmd.credit.model_dump(),
            responses={},
            allocated=allocate(sale["amount"], cmd.credit),
            reason=cmd.reason,
            approver=user,
        )
    else:
        require(
            participant
            and (
                user not in current["responses"]
                or current["responses"][user] == "accept"
                and cmd.action == "dispute"
            ),
            403,
        )
        current["responses"][user] = cmd.action
    event(store.conn, cmd.id, cmd.version + 1, user, now, cmd.action, current)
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
        result = _apply(store, actor, cmd, now, rules)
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


def _apply(store: Store, actor: Row, cmd: Command, now: int, rules: Row) -> Row:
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
    if action in ("history", "accept", "dispute", "correct"):
        return _review(store, actor, cmd, now)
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

        return dict(
            items=items,
            policy=rules,
            currency=currency,
            operate=bool(shift),
            mine=inbox(user),
            reviews=inbox("review") if role in ("owner", "manager") else [],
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
        require(
            (seller and creator == user)
            or action == "cancel"
            and role in ("manager", "owner"),
            403,
        )
        require(state != "taken" or row["lease"] <= now)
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
        require(row and not credit)
        require(
            sql(
                "SELECT 1 FROM users WHERE id=? AND branch_id=? AND active=1 AND presale=1",
                (row["creator"], branch),
            ).fetchone(),
            403,
        )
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
