"""Review and synchronize one synthetic register inbox at a time."""

import json
from uuid import uuid4

from . import sales
from .import_inputs import Command, Ticket, parse
from .sales_inputs import Info
from .service import Refusal, Service, Session
from .store import Row, Store

_SCOPE = "organization_id=? AND branch_id=? AND register_id=?"


def execute(service: Service, session: Session, cmd: Command) -> Row:
    """Bind approval to exact source, operator and shift. Resume by revision."""
    action = cmd.action
    preview = action in {"preview", "approve"}
    if preview != bool(cmd.source):
        raise Refusal(422, "invalid_input")
    mapping, tickets = parse(cmd.source) if cmd.source else ([], [])
    with service.store(write=True) as store:
        c = sales.Counter(
            service,
            store,
            session,
            Info(
                action="overview", branch_id=cmd.branch_id, register_id=cmd.register_id
            ),
        )
        scope = (*c.scope, c.register)
        batch = c.sql(
            f"SELECT * FROM pos_batch WHERE {_SCOPE} ORDER BY seq DESC LIMIT 1", scope
        ).fetchone()
        state: Row = json.loads(batch["state"]) if batch else {}
        if (
            batch
            and c.role == "cashier"
            and not cmd.source
            and not c.sql(
                "SELECT 1 FROM sales_shift WHERE id=? AND actor_id=?",
                (batch["shift_id"], c.user),
            ).fetchone()
        ):
            raise Refusal(403, "forbidden")
        if action == "status":
            return state
        if c.frozen:
            raise Refusal(409, "frozen")
        if cmd.source:
            if not c.shift or c.shift["actor_id"] != c.user or not c.operate:
                raise Refusal(403, "forbidden")
            token = service.customer_fingerprint(
                cmd.model_copy(
                    update={"action": "preview", "token": c.shift["id"], "revision": 0}
                )
            )
            if action == "approve" and token != cmd.token:
                raise Refusal(409, "stale_version")
            previous = c.sql(
                f"SELECT state FROM pos_batch WHERE {_SCOPE} AND token=?",
                (*scope, token),
            ).fetchone()
            if previous:
                return dict(json.loads(previous[0]))
            seen = set()
            errors = []
            for n, ticket in enumerate(tickets, 1):
                ref = ticket.reference.upper()
                if (
                    ticket.currency != c.currency
                    or ticket.currency != c.shift["currency"]
                    or ref in seen
                    or _exists(c, ref)
                ):
                    errors.append(n)
                seen.add(ref)
            state = dict(
                token=token,
                id=uuid4().hex,
                kind=cmd.source.kind,
                mapping=mapping,
                rows=[t.model_dump() for t in tickets],
                errors=errors,
                count=len(tickets),
                currency=c.currency,
                total=sum(t.amount for t in tickets),
                posted=0,
                amount=0,
                revision=0,
                attempts=0,
                created=c.ts,
                status="preview",
            )
            if action == "preview":
                return state
            if errors or (batch and batch["active"]):
                raise Refusal(409, "conflict")
            state["status"] = "pending"
            c.sql(
                "INSERT INTO pos_batch(organization_id,branch_id,register_id,shift_id,token,active,state) VALUES(?,?,?,?,?,1,?)",
                (*scope, c.shift["id"], token, json.dumps(state)),
            )
        else:
            if not batch or batch["token"] != cmd.token:
                raise Refusal(409, "stale_version")
            if cmd.revision < state["revision"] or not batch["active"]:
                return state
            if cmd.revision != state["revision"]:
                raise Refusal(409, "stale_version")
            if action == "resolve":
                if c.role == "cashier":
                    raise Refusal(403, "forbidden")
                state["excluded_references"] = [
                    str(row["reference"]).upper()
                    for row in state["rows"][state["posted"] :]
                ]
                state["status"] = "excluded"
            else:
                if not c.shift or c.shift["id"] != batch["shift_id"]:
                    raise Refusal(409, "shift_required")
                if c.shift["actor_id"] != c.user or not c.operate:
                    raise Refusal(403, "forbidden")
                _advance(service, session, store, c, cmd, state)
            state["revision"] += 1
            active = state["status"] not in {"complete", "excluded"}
            if not active:
                state["rows"] = []
            c.sql(
                f"UPDATE pos_batch SET active=?, state=? WHERE {_SCOPE} AND token=?",
                (int(active), json.dumps(state), *scope, cmd.token),
            )
        store.audit(c.actor, "import." + action, state["id"], cmd.branch_id)
        return state


def _exists(c: sales.Counter, ref: str) -> bool:
    return bool(
        c.sql(
            f"SELECT 1 FROM sales_entry WHERE {_SCOPE} AND reference=?",
            (*c.scope, c.register, ref),
        ).fetchone()
    )


def _advance(
    service: Service,
    session: Session,
    store: Store,
    c: sales.Counter,
    cmd: Command,
    state: Row,
) -> None:
    if cmd.action == "retry" and state["status"] == "paused":
        state.update(status="pending", attempts=0)
        return
    if state["status"] != "pending" or cmd.action == "retry":
        raise Refusal(409, "conflict")
    if cmd.action == "offline":
        state["attempts"] += 1
        if state["attempts"] >= 3:
            state["status"] = "paused"
        return
    ticket = Ticket.model_validate(state["rows"][state["posted"]])
    if ticket.currency != c.currency or ticket.currency != c.shift["currency"]:
        raise Refusal(409, "conflict")
    if _exists(c, ticket.reference.upper()):
        state["status"] = "conflict"
        state["conflict_reference"] = ticket.reference.upper()
        return
    body = ticket.purchase(cmd)
    counter = sales.Counter(service, store, session, body)
    receipt = sales.record(
        service,
        store,
        counter,
        body,
        str(uuid4()),
        dict(
            seller=ticket.seller,
            occurred=ticket.occurred,
            batch=state["id"],
            kind=state["kind"],
        ),
    )
    c.sql("INSERT INTO pos_posting VALUES(?,?)", (cmd.token, receipt["id"]))
    state["posted"] += 1
    state["amount"] += ticket.amount
    state["attempts"] = 0
    actual = c.sql(
        """SELECT count(*),sum(amount) FROM pos_posting p JOIN sales_entry e ON e.id=p.sale
        WHERE p.token=? AND e.organization_id=? AND e.branch_id=? AND e.register_id=?
        AND e.shift_id=? AND e.currency=? AND e.action='purchase'""",
        (cmd.token, *c.scope, c.register, c.shift["id"], ticket.currency),
    ).fetchone()
    if tuple(actual) != (state["posted"], state["amount"]):
        raise Refusal(409, "conflict")
    if state["posted"] == state["count"]:
        if state["amount"] != state["total"]:
            raise Refusal(409, "conflict")
        state["status"] = "complete"
