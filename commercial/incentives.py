"""Branch-scoped rehearsal commands and private projections."""

import hashlib
import json
import time
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .incentive_rules import Feature, Rules, calculate
from .models import Identifier, Input
from .order_rules import Sku, require
from .service import Refusal, Service, Session
from .store import Row, Store


class Span(Input):
    """UTC seconds, with an independently declared unpaid break."""

    start: int = Field(gt=0, lt=2**34)
    end: int = Field(gt=0, lt=2**34)
    rest: int = Field(ge=0, le=720)
    task: Sku
    opportunity: Sku


class Command(Input):
    """Use the last observed revision for every transition."""

    branch_id: Identifier
    action: Literal[
        "list",
        "view",
        "restrict",
        "draft",
        "publish",
        "pause",
        "join",
        "decline",
        "enroll",
        "leave",
        "share",
        "hide",
        "record",
        "validate",
        "appeal",
        "resolve",
        "inspect",
        "close",
        "adjust",
        "reconcile",
        "proof",
        "redeem",
        "approve",
        "deliver",
        "reverse",
        "expire",
    ]
    level: Literal["organization", "business", "branch"] = "branch"
    blocked: list[Feature] = Field(default_factory=list, max_length=7)
    id: Identifier | None = None
    version: int = Field(default=0, ge=0)
    rules: Rules | None = None
    stamp: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    span: Span | None = None
    ref: Identifier | None = None
    code: Sku | None = None
    reason: (
        Literal[
            "opportunity",
            "missing",
            "collaboration",
            "hours",
            "return",
            "calculation",
            "self_purchase",
            "duplicate",
            "verified",
            "exception",
        ]
        | None
    ) = None


def _load(store: Store, org: str, branch: str, plan: str) -> Row:
    state: Row = dict(
        version=0,
        choices={},
        group_choices={},
        agreed={},
        shared={},
        shifts={},
        claims={},
        reviews={},
        orders={},
        history=[],
        snapshots=[],
        status="draft",
    )
    for row in store.conn.execute(
        "SELECT version,actor,action,ts,evidence FROM incentive_event WHERE org=? AND branch=? AND plan=? ORDER BY version",
        (org, branch, plan),
    ):
        version, user, action, ts, data = row
        e = json.loads(data)
        state["version"] = version
        state["history"].append(
            dict(
                version=version,
                actor=user,
                action=action,
                ts=ts,
                ref=e.get("ref"),
                reason=e.get("reason"),
                worker=e.get("worker"),
            )
        )
        if action == "draft":
            state.update(e, proposer=user)
        elif action == "publish":
            state.update(e, status="live")
        elif action == "pause":
            state.update(e, status="paused")
        elif action in ("join", "decline"):
            state["choices"][user] = action
            state["agreed"][user] = ts
        elif action in ("enroll", "leave"):
            state["group_choices"][user] = action
            state["agreed"][user] = ts
        elif action in ("share", "hide"):
            state["shared"][user] = action == "share"
        elif action in ("record", "validate"):
            state["shifts"][e["ref"]] = e
        elif action in ("appeal", "resolve"):
            state["claims"][e["ref"]] = e
        elif action == "inspect":
            state["reviews"][e["ref"]] = e
        elif action in ("close", "adjust"):
            state["snapshots"].append(e["statement"])
            state["status"] = action
        elif action in ("reconcile", "proof"):
            state["status"] = action
            if action == "proof":
                state["proof"] = e["ref"]
        else:
            state["orders"][e["ref"]] = e
    require(state["version"] and "rules" in state, 403)
    return state


def _source(store: Store, org: str, branch: str, state: Row, r: Rules) -> Row:
    rows = store.conn.execute(
        """
    SELECT s.id,s.ts,s.day,s.amount,s.actor_id,s.refunded,s.items,o.version,o.evidence
    FROM sales_entry s JOIN order_event o ON o.subject=s.id AND o.version=(
        SELECT max(version) FROM order_event WHERE subject=s.id)
    WHERE s.organization_id=? AND s.branch_id=? AND s.action='purchase'
    AND s.ts>=? AND s.ts<? AND s.seq>? AND s.seq<=? AND s.currency=?
    ORDER BY s.seq LIMIT 5001""",
        (
            org,
            branch,
            state["start"],
            state["end"],
            state.get("cutoff", 2**63 - 1),
            state.get("stop", 2**63 - 1),
            state["currency"],
        ),
    ).fetchall()
    require(len(rows) <= 5000)
    return calculate(
        r,
        state,
        [
            {
                **dict(row),
                "items": json.loads(row["items"]),
                "evidence": json.loads(row["evidence"]),
            }
            for row in rows
        ],
    )


def _independent(state: Row, result: Row, user: str) -> bool:
    return bool(
        user != state["proposer"]
        and user not in result["conflicts"]
        and all(user not in old["conflicts"] for old in state["snapshots"])
    )


def _check_members(store: Store, branch: str, r: Rules) -> None:
    for member in r.members:
        require(
            store.conn.execute(
                "SELECT 1 FROM users WHERE branch_id=? AND id=? AND role='cashier' AND active=1",
                (branch, member),
            ).fetchone(),
            403,
        )


def _enrollment(store: Store, org: str, branch: str, state: Row) -> bool:
    return not store.conn.execute(
        """SELECT 1 FROM sales_entry WHERE organization_id=? AND branch_id=?
        AND seq>? AND action='purchase' AND ts>=? AND ts<?""",
        (org, branch, state.get("cutoff"), state["start"], state["end"]),
    ).fetchone()


def _stamp(result: Row) -> str:
    # The journal can change without advancing the period revision.
    return hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()


def _pending_details(
    store: Store,
    org: str,
    branch: str,
    state: Row,
    r: Rules,
    pending_ids: list[str],
    now: int,
) -> list[Row]:
    """Classify each pending sale blocking period settlement for managers."""
    details: list[Row] = []
    members = set(r.members)
    for sale_id in pending_ids:
        sale_row = store.conn.execute(
            "SELECT amount,refunded,items FROM sales_entry WHERE organization_id=? AND branch_id=? AND id=? AND action='purchase'",
            (org, branch, sale_id),
        ).fetchone()
        ev_row = store.conn.execute(
            "SELECT evidence FROM order_event WHERE subject=? ORDER BY version DESC LIMIT 1",
            (sale_id,),
        ).fetchone()
        if not sale_row or not ev_row:
            details.append(dict(id=sale_id, reasons=[], can_settle=False))
            continue
        ev = json.loads(ev_row["evidence"])
        credit = ev["credit"]
        responses = ev["responses"]
        reasons: list[str] = []
        if credit["mode"] == "pending":
            reasons.append("pending_credit")
        if "dispute" in responses.values():
            reasons.append("disputed")
        for participant_id in credit["shares"]:
            if participant_id in responses:
                continue
            user_row = store.conn.execute(
                "SELECT active,branch_id FROM users WHERE organization_id=? AND id=?",
                (org, participant_id),
            ).fetchone()
            if not user_row or not user_row["active"]:
                tag = "inactive_staff"
            elif user_row["branch_id"] != branch:
                tag = "transferred_staff"
            else:
                tag = "unanswered"
            if tag not in reasons:
                reasons.append(tag)
        net = int(sale_row["amount"]) - int(sale_row["refunded"])
        items = json.loads(sale_row["items"])
        if (
            r.category
            and net > 0
            and (credit["shares"].keys() & members)
            and (int(sale_row["refunded"]) > 0 or not items)
        ):
            reasons.append("category_incomplete")
        can_settle = (
            "pending_credit" not in reasons
            and "disputed" not in reasons
            and (
                "inactive_staff" in reasons
                or "transferred_staff" in reasons
                or ("unanswered" in reasons and now >= state["end"])
            )
        )
        details.append(dict(id=sale_id, reasons=reasons, can_settle=can_settle))
    return details


def _view(state: Row, r: Rules, result: Row, user: str, manager: bool, now: int) -> Row:
    history = state["history"]
    snapshots = state["snapshots"]
    latest = snapshots[-1] if snapshots else None

    def visible(item: Row) -> bool:
        return bool(manager or item["worker"] == user)

    orders = [v for v in state["orders"].values() if visible(v)]
    balances = (
        {u: max(s["people"][u]["points"] for s in snapshots) for u in r.members}
        if latest
        else {}
    )
    stock = {b.code: b.stock for b in r.catalog}
    for order in state["orders"].values():
        if order["status"] not in ("reverse", "expire"):
            stock[order["code"]] -= 1
            balances[order["worker"]] -= order["price"]
    view: Row = dict(
        source="sales_entry/order_event",
        as_of=now,
        version=state["version"],
        status=state["status"],
        currency=state["currency"],
        zone=state["zone"],
        start=state["start"],
        end=state["end"],
        rules=r.model_dump(exclude=set() if manager else {"members", "budget"}),
        stock=stock,
        orders=orders,
        shifts=[s for s in state["shifts"].values() if visible(s)],
        claims=[s for s in state["claims"].values() if visible(s)],
        choice=state["choices"].get(user),
        group_choice=state["group_choices"].get(user),
        group_progress=result["group_progress"],
        shared=state["shared"].get(user, False),
        recognition=[
            u
            for u, p in result["people"].items()
            if p["stars"] and state["shared"].get(u)
        ],
        balance=balances.get(user, 0),
        provisional=not latest
        or bool(result["pending"])
        or latest != result
        or any(not s["validated"] for s in state["shifts"].values())
        or any(not c["resolved"] for c in state["claims"].values()),
    )
    if manager:
        view.update(
            result,
            independent=_independent(state, result, user),
            stamp=_stamp(result),
            reviews=state["reviews"],
            history=history,
            snapshots=snapshots,
            reserve=state["reserve"],
            sample=state["sample"],
            proposer=state["proposer"],
            balances=balances,
            proof=state.get("proof"),
        )
    else:
        view.update(
            people={user: result["people"][user]},
            history=[
                {**h, "actor": None}
                for h in history
                if h["worker"] == user or h["actor"] == user
            ],
            snapshots=[dict(people={user: s["people"][user]}) for s in snapshots],
        )
    return view


def _change(
    cmd: Command,
    state: Row,
    r: Rules,
    result: Row,
    user: str,
    role: str,
    now: int,
    cutoff: int,
    blocked: set[str],
) -> Row:
    action = cmd.action
    independent = role in ("owner", "manager") and _independent(state, result, user)
    worker = user in r.members
    live = (
        state["status"] == "live"
        and now < state["end"]
        and not blocked.intersection(r.features)
    )
    ref = cmd.ref or uuid4().hex
    e: Row = dict(ref=ref, worker=user)
    if action == "publish":
        require(role == "owner" and independent, 403)
        require(
            state["status"] == "draft"
            and now < state["end"]
            and not blocked.intersection(r.features)
        )
        return dict(cutoff=cutoff, start=max(now, state["start"]))
    if action == "pause":
        require(role == "owner", 403)
        require(state["status"] == "live")
        return dict(stop=cutoff)
    if action in ("enroll", "leave"):
        require(worker and live and "group" in r.features, 403)
        require(not any(s["worker"] == user for s in state["shifts"].values()))
        require(
            user not in state["group_choices"]
            or action == "leave"
            and state["group_choices"][user] == "enroll"
        )
        return e
    if action in ("join", "decline"):
        require(
            worker
            and live
            and user not in state["choices"]
            and set(r.features).intersection({"challenge", "ranking"}),
            403,
        )
        require(not any(s["worker"] == user for s in state["shifts"].values()))
        return e
    if action in ("share", "hide"):
        require(
            worker
            and "recognition" in r.features
            and state["choices"].get(user) == "join"
            and (action == "hide" or live),
            403,
        )
        return e
    if action == "record":
        require(worker and "hours" in r.features and state["status"] != "draft", 403)
        span = cmd.span
        if span is None:
            raise Refusal(409, "conflict")
        shifts = state["shifts"]
        require(not cmd.ref or ref in shifts and shifts[ref]["worker"] == user, 403)
        require(
            max(state["start"], state["agreed"].get(user, state["start"]))
            <= span.start
            < span.end
            <= min(now, state["end"])
            and span.rest * 60 + 60 <= span.end - span.start <= 86400
        )
        require(
            all(
                k == ref
                or s["worker"] != user
                or span.end <= s["start"]
                or span.start >= s["end"]
                for k, s in shifts.items()
            )
        )
        return dict(**e, **span.model_dump(), validated=False)
    if action == "validate":
        require(independent, 403)
        shift = state["shifts"].get(ref)
        require(shift and not shift["validated"])
        return {**shift, "validated": True}
    if action == "appeal":
        require(
            worker
            and cmd.reason
            and cmd.reason not in ("verified", "exception")
            and state["status"] != "draft",
            403,
        )
        require(
            not any(
                c["worker"] == user and not c["resolved"]
                for c in state["claims"].values()
            )
        )
        return dict(
            ref=uuid4().hex,
            worker=user,
            reason=cmd.reason,
            receipt=cmd.ref,
            resolved=False,
        )
    if action == "inspect":
        require(independent, 403)
        signal = next((s for s in result["signals"] if s["id"] == ref), None)
        require(
            signal
            and cmd.stamp == _stamp(result)
            and cmd.reason in ("verified", "exception")
        )
        return dict(ref=ref, reason=cmd.reason, signal=signal)
    if action == "resolve":
        require(independent, 403)
        claim = state["claims"].get(ref)
        require(
            claim and not claim["resolved"] and cmd.reason in ("verified", "exception")
        )
        return {**claim, "resolved": True, "decision": cmd.reason}
    snapshots = state["snapshots"]
    if action in ("close", "adjust", "reconcile", "proof"):
        require(independent, 403)
        require(
            cmd.stamp == _stamp(result)
            and now >= state["end"]
            and state["status"] != "draft"
            and not result["pending"]
            and all(c["resolved"] for c in state["claims"].values())
        )
        require(all(s["validated"] for s in state["shifts"].values()))
        if action == "close":
            require(not snapshots)
            return dict(statement=result, reason=cmd.reason)
        require(snapshots)
        if action == "adjust":
            require(result != snapshots[-1] and cmd.reason)
            return dict(statement=result, reason=cmd.reason)
        require(snapshots[-1] == result)
        if action == "proof":
            require(
                state["status"] == "reconcile" and cmd.ref and not state.get("proof")
            )
        else:
            require(state["status"] in ("close", "adjust"))
        return e
    require(snapshots and "catalog" in r.features)
    if action == "redeem":
        require(worker and "catalog" not in blocked, 403)
        benefit = next((b for b in r.catalog if b.code == cmd.code), None)
        if not benefit:
            raise Refusal(409, "conflict")
        v = _view(state, r, result, user, False, now)
        expiry = state["end"] + benefit.days * 86400
        require(
            now < expiry
            and v["balance"] >= benefit.price
            and v["stock"][benefit.code] > 0
            and sum(
                o["code"] == cmd.code and o["status"] not in ("expire", "reverse")
                for o in v["orders"]
            )
            < benefit.limit
        )
        return dict(
            ref=uuid4().hex,
            worker=user,
            status=action,
            code=cmd.code,
            price=benefit.price,
            expiry=expiry,
        )
    require(independent, 403)
    order = state["orders"].get(ref)
    require(order and order["status"] not in ("expire", "reverse"))
    if action == "reverse":
        require(cmd.reason)
    elif action == "expire":
        require(now >= order["expiry"] and order["status"] != "deliver")
    else:
        require(
            now < order["expiry"]
            and (order["status"], action)
            in (("redeem", "approve"), ("approve", "deliver"))
        )
    return {**order, "status": action, "reason": cmd.reason}


def _list_summary(
    store: Store,
    org: str,
    branch: str,
    plan: str,
    user: str,
    manager: bool,
    now: int,
    blocked: set[str],
) -> Row:
    """Return actor-scoped status and pending counts for one plan in list()."""
    state = _load(store, org, branch, plan)
    r = Rules.model_validate(state["rules"])
    if manager:
        claims = sum(1 for c in state["claims"].values() if not c["resolved"])
        shifts = sum(1 for s in state["shifts"].values() if not s["validated"])
        orders = sum(
            1 for o in state["orders"].values() if o["status"] in ("redeem", "approve")
        )
        sales = (
            len(_source(store, org, branch, state, r)["pending"])
            if state["status"] in ("live", "paused", "close", "adjust")
            else 0
        )
        choice = 0
        total = claims + shifts + orders + sales
    else:
        claims = sum(
            1
            for c in state["claims"].values()
            if c["worker"] == user and not c["resolved"]
        )
        shifts = sum(
            1
            for s in state["shifts"].values()
            if s["worker"] == user and not s["validated"]
        )
        orders = sum(
            1
            for o in state["orders"].values()
            if o["worker"] == user and o["status"] in ("redeem", "approve")
        )
        sales = 0
        live = (
            state["status"] == "live"
            and now < state["end"]
            and not blocked.intersection(r.features)
        )
        needs_choice = bool(
            live
            and (
                (
                    set(r.features).intersection({"challenge", "ranking"})
                    and user not in state["choices"]
                )
                or ("group" in r.features and user not in state["group_choices"])
            )
        )
        choice = 1 if needs_choice else 0
        total = claims + shifts + orders + choice
    return dict(
        id=plan,
        name=r.name,
        start=state["start"],
        end=state["end"],
        status=state["status"],
        pending=dict(
            total=total,
            claims=claims,
            shifts=shifts,
            orders=orders,
            sales=sales,
            choice=choice,
        ),
    )


def execute(service: Service, session: Session, cmd: Command, key: str) -> Row:
    """Serialize approvals, inventory reservations and immutable retry receipts."""
    with service.store(write=True) as store:
        actor = service.actor(store, session, write=True, allow_seller=True)
        org, user, role = actor["organization_id"], actor["id"], actor["role"]
        branch, action = cmd.branch_id, cmd.action
        sql = store.conn.execute
        now = int(time.time())
        manager = role in ("manager", "owner")
        require(
            service.settings.sales
            and service.settings.team
            and actor["branch_id"] in (None, branch)
            and role in ("manager", "owner", "cashier", "seller"),
            403,
        )
        info = sql(
            "SELECT b.business_id,o.currency,o.timezone FROM branches b JOIN organizations o ON o.id=b.organization_id WHERE b.id=? AND o.id=?",
            (branch, org),
        ).fetchone()
        require(info, 403)
        require(
            not sql(
                "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
            ).fetchone()
        )
        scopes = dict(organization=org, business=info[0], branch=branch)
        layers: Row = {}
        blocked: set[str] = set()
        for level, scope in scopes.items():
            row = sql(
                "SELECT version,evidence FROM incentive_event WHERE org=? AND plan=? AND action='restrict' ORDER BY version DESC LIMIT 1",
                (org, scope),
            ).fetchone()
            denied = json.loads(row[1])["blocked"] if row else []
            layers[level] = dict(version=row[0] if row else 0, blocked=denied)
            blocked.update(denied)
        fingerprint = service.customer_fingerprint(cmd)
        retry = sql(
            "SELECT plan,version,fingerprint FROM incentive_event WHERE actor=? AND token=?",
            (user, key),
        ).fetchone()
        if retry:
            require(retry[2] == fingerprint)
            return dict(id=retry[0], version=retry[1])
        plan = cmd.id or uuid4().hex
        data: Row
        if action == "list":
            items = []
            for pid, raw in sql(
                "SELECT plan,evidence FROM incentive_event WHERE org=? AND branch=? AND action='draft' ORDER BY seq DESC",
                (org, branch),
            ):
                d = json.loads(raw)
                if (
                    manager
                    or user in d["rules"]["members"]
                    and sql(
                        "SELECT 1 FROM incentive_event WHERE plan=? AND action='publish'",
                        (pid,),
                    ).fetchone()
                ):
                    items.append(
                        _list_summary(
                            store, org, branch, pid, user, manager, now, blocked
                        )
                    )
                    if len(items) >= 100:
                        break
            return dict(items=items, layers=layers, blocked=sorted(blocked))
        if action == "restrict":
            require(role == "owner", 403)
            plan = scopes[cmd.level]
            require(cmd.version == layers[cmd.level]["version"])
            data = dict(blocked=cmd.blocked)
        elif action == "draft":
            require(
                role == "manager" and cmd.rules and not cmd.id and not cmd.version, 403
            )
            assert cmd.rules
            r = cmd.rules
            require(not set(r.features).intersection(blocked))
            _check_members(store, branch, r)
            data = dict(
                **r.preview(info[2]),
                rules=r.model_dump(),
                currency=info[1],
                zone=info[2],
            )
            require(data["end"] > now)
        else:
            state = _load(store, org, branch, plan)
            r = Rules.model_validate(state["rules"])
            require(manager or user in r.members and state["status"] != "draft", 403)
            result = _source(store, org, branch, state, r)
            if action == "view":
                store.audit(actor, "incentives.view", plan, branch)
                view = _view(state, r, result, user, manager, now)
                if manager:
                    view["pending_details"] = _pending_details(
                        store, org, branch, state, r, result["pending"], now
                    )
                view["enrollment"] = _enrollment(store, org, branch, state)
                view["enrollment"] = view["enrollment"] and not any(
                    s["worker"] == user for s in state["shifts"].values()
                )
                staff_ids: set[str] = {str(u) for u in view["people"]}
                staff_ids.update(str(u) for u in view["recognition"])
                for item in (*view["orders"], *view["shifts"], *view["claims"]):
                    if item.get("worker"):
                        staff_ids.add(str(item["worker"]))
                for hist in view["history"]:
                    if hist.get("actor"):
                        staff_ids.add(str(hist["actor"]))
                    if hist.get("worker"):
                        staff_ids.add(str(hist["worker"]))
                if manager and view.get("proposer"):
                    staff_ids.add(str(view["proposer"]))
                view["staff_names"] = store.usernames(org, staff_ids)
                return view
            require(cmd.version == state["version"])
            require(
                action != "record"
                or cmd.ref
                or "hours" not in blocked
                and state["status"] != "paused"
            )
            if action == "publish":
                _check_members(store, branch, r)
                require((state["currency"], state["zone"]) == (info[1], info[2]))
                require(
                    not sql(
                        """SELECT 1 FROM incentive_event d JOIN incentive_event p ON d.plan=p.plan AND p.action='publish'
                WHERE d.org=? AND d.branch=? AND d.action='draft'
                AND json_extract(d.evidence,'$.start')<? AND json_extract(d.evidence,'$.end')>?""",
                        (org, branch, state["end"], state["start"]),
                    ).fetchone()
                )
            if action == "record" and cmd.span:
                # Account moves cannot create overlapping hours at another branch.
                require(
                    not sql(
                        """WITH latest AS (
                    SELECT evidence,row_number() OVER (
                        PARTITION BY plan,json_extract(evidence,'$.ref') ORDER BY version DESC
                    ) AS position FROM incentive_event
                    WHERE org=? AND actor=? AND plan<>? AND action='record')
                    SELECT 1 FROM latest WHERE position=1
                    AND json_extract(evidence,'$.start')<? AND json_extract(evidence,'$.end')>?""",
                        (org, user, plan, cmd.span.end, cmd.span.start),
                    ).fetchone()
                )
            cutoff = sql(
                "SELECT coalesce(max(seq),0) FROM sales_entry WHERE organization_id=? AND branch_id=?",
                (org, branch),
            ).fetchone()[0]
            if action in ("join", "enroll", "leave"):
                require(_enrollment(store, org, branch, state))
            data = _change(cmd, state, r, result, user, role, now, cutoff, blocked)
        sql(
            "INSERT INTO incentive_event(org,branch,plan,version,actor,token,fingerprint,ts,action,evidence) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                org,
                branch,
                plan,
                cmd.version + 1,
                user,
                key,
                fingerprint,
                now,
                action,
                json.dumps(data),
            ),
        )
        store.audit(actor, "incentives." + action, plan, branch)
        return dict(id=plan, version=cmd.version + 1)
