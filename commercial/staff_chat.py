"""Closed staff questions. Only commercial projections can supply numbers."""

import asyncio
import hashlib
import json
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import Request
from pydantic import Field

from . import campaigns, incentives, orders, sales
from .insights import UNUSABLE_CROSSING_SQL, forecast, modules
from .loyalty import Loyalty
from .models import Identifier, Input
from .order_rules import policy, require
from .sales_inputs import Brief, Currency
from .service import Refusal, Service, Session, read_interrupted
from .store import Row, Store

if TYPE_CHECKING:
    from local_ai import Planner, Scope

Tool = Literal[
    "capacity",
    "entryForecast",
    "orderForecast",
    "forecast",
    "sales",
    "why",
    "trial",
    "repeat",
    "expiry",
    "flow",
    "orders",
    "split",
    "commission",
    "goal",
    "outcomes",
    "budget",
    "wait",
    "motion",
    "clarify",
    "menu",
]
REPORTS = {"sales", "why", "trial", "repeat", "flow"}
PHRASES: dict[Tool, str] = {
    "capacity": "simular otra caja|simulate another register|puestos necesarios|required stations",
    "entryForecast": "pronostico de entradas|entry forecast",
    "orderForecast": "pronostico de pedidos vendidos|sold order forecast",
    "forecast": "pronostico de ventas netas|net sales forecast",
    "sales": "sales|ventas|ventas de ayer|cuanto vendimos|cuanto vendimos ayer y como se compara con el martes pasado|how much did we sell yesterday compared with last tuesday|how much did we sell|ticket promedio|average ticket|refunds|devoluciones|y ayer|and yesterday|y hoy|and today",
    "why": "por que vendimos menos|why did sales fall|why|por que",
    "trial": "que recomendarias probar|what would you try|what should we try",
    "repeat": "cuantos clientes volvieron|how many customers returned|returning customers",
    "expiry": "que beneficios vencen pronto|which benefits expire soon|expiring points",
    "flow": "en que horario entra mas gente y se vende menos|when do more people enter but sales fall|mapa horario de entradas|hourly entries",
    "orders": "que pedidos esperan en mi caja|which orders are waiting at my register|pending orders",
    "split": "como se repartio esta venta|how was this sale split|sale split",
    "commission": "por que cambio mi comision estimada|why did my estimated commission change|my commission",
    "goal": "que me falta para mi objetivo|how far am i from my goal|my target",
    "outcomes": "resultados de la campana|campaign outcomes",
    "budget": "que presupuesto queda para la campana|what budget remains for the campaign|campaign budget",
    "wait": "fila|queue|tiempo en caja|checkout time|cuanto demoraron en caja|cuanto tiempo de fila|how long was the queue",
    "motion": "movimiento de video|video motion|mapa de movimiento",
}


class Question(Input):
    """Never accept a command, user, URL or generated evidence."""

    branch_id: Identifier
    register_id: Identifier | None = None
    conversation: Identifier
    question: str = Field(max_length=320)
    subject: Identifier | None = None
    end: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    days: int = Field(default=1, ge=1, le=31)
    currency: Currency | None = None
    tuesday: bool = False
    evidence: bool = False


def interpret(q: Question, today: date) -> Tool:
    """Resolve explicit relative dates before reading any report."""
    words = "".join(
        c
        for c in unicodedata.normalize("NFD", q.question.lower())
        if not unicodedata.combining(c)
    )
    words = " ".join(re.sub(r"[¿?!.]", " ", words).split())
    if not words:
        return "menu"
    for tool, phrases in PHRASES.items():
        for phrase in phrases.split("|"):
            if words == phrase or (
                tool in REPORTS
                and not re.search(r"\b(ayer|yesterday|hoy|today)\b", phrase)
                and words
                in {
                    phrase + " " + suffix
                    for suffix in ("ayer", "hoy", "yesterday", "today")
                }
            ):
                if re.search(r"\b(ayer|yesterday|hoy|today)\b", words):
                    q.end = (
                        today
                        - timedelta(days=int("ayer" in words or "yesterday" in words))
                    ).isoformat()
                    q.days = 1
                    q.tuesday = "martes" in words or "tuesday" in words
                return tool
    return "clarify"


def _access(service: Service, store: Store, session: Session, q: Question) -> Row:
    actor = service.actor(store, session, write=True, allow_seller=True)
    org, branch, user, role = (
        actor["organization_id"],
        q.branch_id,
        actor["id"],
        actor["role"],
    )
    require(service.settings.sales and actor["branch_id"] in (None, branch), 403)
    rules = policy(store.conn, org, branch, q.register_id)
    sql = store.conn.execute
    require(
        not sql(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone(),
        403,
    )
    info = sql(
        "SELECT currency,timezone FROM organizations WHERE id=?", (org,)
    ).fetchone()
    tools = []
    controls: Row = {}
    if role in ("owner", "manager", "admin"):
        controls = modules.controls(
            store, org, branch, modules.installed(service.settings, branch)
        )
        paused = {k for k, v in controls.items() if v["paused"]}
        tools.extend(["sales", "why", "trial"])
        if branch in service.settings.queues and "capacity" not in paused:
            tools.append("capacity")
        if branch in service.settings.forecasts and "forecast" not in paused:
            tools.append("forecast")
            if service.settings.forecasts[branch].hour is not None:
                if (
                    service.settings.insights
                    and service.settings.insights.business_hour == 0
                ):
                    tools.append("entryForecast")
                if rules["orders"] and role != "admin":
                    tools.append("orderForecast")
        if service.settings.customers:
            tools.extend(["repeat", "expiry"])
            if role != "admin":
                tools.append("budget")
                if (
                    branch in service.settings.campaign_outcomes
                    and "outcomes" not in paused
                ):
                    tools.append("outcomes")
        if service.settings.insights and service.settings.insights.business_hour == 0:
            tools.append("flow")
    restrictions = []
    if role in ("seller", "cashier") and service.settings.team:
        blocked = set()
        for level in ("organization", "business", "branch"):
            rule = sql(
                "SELECT version,evidence FROM incentive_event WHERE org=? AND plan=? AND action='restrict' ORDER BY version DESC LIMIT 1",
                (org, rules["layers"][level]["scope"]),
            ).fetchone()
            if rule:
                blocked.update(json.loads(rule[1])["blocked"])
                restrictions.append((level, rule[0]))
        if "commission" not in blocked:
            tools.append("commission")
        tools.append("goal")
    if rules["attribution"] and role != "admin":
        tools.append("split")
    shift = sql(
        """SELECT id FROM sales_shift WHERE organization_id=? AND branch_id=? AND register_id=? AND actor_id=? AND closed IS NULL
    AND (?='cashier' OR EXISTS(SELECT 1 FROM sales_assignment WHERE branch_id=? AND actor_id=?))""",
        (org, branch, q.register_id, user, role, branch, user),
    ).fetchone()
    if rules["orders"] and shift:
        tools.append("orders")
    return dict(
        org=org,
        branch=branch,
        actor=user,
        role=role,
        register=q.register_id,
        shift=shift[0] if shift else None,
        tools=tools,
        currency=info[0],
        zone=info[1],
        grants=restrictions,
        controls=controls if role == "owner" else {},
        history=hashlib.sha256(session.csrf.encode()).hexdigest(),
        policy=rules["stamp"],
    )


def _bounds(day: date, width: int, zone: str) -> tuple[int, int]:
    stop = day + timedelta(days=1)

    def stamp(d: date) -> int:
        return int(datetime(d.year, d.month, d.day, tzinfo=ZoneInfo(zone)).timestamp())

    return stamp(stop - timedelta(days=width)), stamp(stop)


def _hours(counter: sales.Counter, start: int, stop: int) -> list[Row]:
    # Match the official single revision, complete five-minute coverage gate.
    slots = counter.sql(
        f"""SELECT f.ts,f.entries,a.rowid,{UNUSABLE_CROSSING_SQL},f.visits
    FROM installations i JOIN flow_bucket f ON f.organization_id=i.organization_id AND f.installation_id=i.id
    JOIN access_revision a ON (a.organization_id,a.installation_id,a.access_id,a.version)=
    (f.organization_id,f.installation_id,f.access_id,f.version)
    WHERE i.organization_id=? AND i.branch_id=? AND f.ts>=? AND f.ts<? AND a.calibration=0 ORDER BY f.ts LIMIT 301""",
        (*counter.scope, start, stop),
    ).fetchall()
    if (
        not slots
        or [r[0] for r in slots] != list(range(start, stop, 300))
        or any(r[2] != slots[0][2] or r[3] for r in slots)
        or not sum(r[1] for r in slots)
        or len(slots) % 12
    ):
        return []
    sales_by_hour = {
        r[0]: r[1:]
        for r in counter.sql(
            """SELECT (ts-?)/3600,count(*),sum(amount) FROM sales_entry
        WHERE organization_id=? AND branch_id=? AND currency=? AND action='purchase' AND ts>=? AND ts<? GROUP BY 1""",
            (start, *counter.scope, counter.currency, start, stop),
        )
    }
    rows = []
    for i in range(0, len(slots), 12):
        tickets, gross = sales_by_hour.get(i // 12, (0, 0))
        samples = slots[i : i + 12]
        rows.append(
            dict(
                hour=samples[0][0],
                entries=sum(r[1] for r in samples),
                visits=sum(r[4] for r in samples),
                tickets=tickets,
                gross=gross,
            )
        )
    entries = sum(r["entries"] for r in rows)
    gross = sum(r["gross"] for r in rows)
    for row in rows:
        row["contrast"] = int(
            row["entries"] * len(rows) > entries and row["gross"] * len(rows) < gross
        )
    return sorted(rows, key=lambda r: (-r["contrast"], -r["entries"], r["gross"]))


def _report(
    service: Service, store: Store, session: Session, q: Question, tool: Tool, out: Row
) -> None:
    body = Brief(
        action="brief",
        branch_id=q.branch_id,
        register_id=q.register_id,
        days=q.days,
        end=q.end,
        currency=q.currency,
    )
    c = sales.Counter(service, store, session, body)
    snap = c.view(body)
    current, previous = snap["current"], snap["previous"]
    end = date.fromisoformat(current["end"])
    today = date.fromisoformat(c.day)
    daily = snap["evidence"]
    if q.tuesday and tool in ("sales", "why", "trial"):
        if q.days != 1:
            raise Refusal(422, "invalid_input")
        prior = end - timedelta(days=(end.weekday() - 1) % 7 or 7)
        comparison = c.view(body.model_copy(update={"end": prior.isoformat()}))
        previous = comparison["current"]
        daily = [r for r in daily if r["day"] == current["end"]] + [
            r for r in comparison["evidence"] if r["day"] == previous["end"]
        ]
    out.update(
        currency=snap["currency"],
        end=end.isoformat(),
        days=q.days,
        tuesday=q.tuesday and tool in ("sales", "why", "trial"),
        source="brief",
    )
    periods = [current] if tool == "flow" else [current, previous]
    warnings = out["warnings"]
    if end >= today or any(p["observed"] != q.days for p in periods):
        warnings.append("partial")
    for p in periods:
        first, last = _bounds(date.fromisoformat(p["end"]), q.days, c.zone)
        if c.sql(
            """SELECT 1 FROM sales_shift WHERE organization_id=? AND branch_id=? AND currency=? AND opened<? AND (closed IS NULL OR closed>=? AND declared!=expected) LIMIT 1""",
            (*c.scope, snap["currency"], last, first),
        ).fetchone():
            warnings.append("closure")
            break
    if c.sql(
        "SELECT 1 FROM sales_check WHERE organization_id=? AND branch_id=? AND errors>0",
        c.scope,
    ).fetchone():
        warnings.append("check")
    if tool == "flow":
        out["source"] = "flow"
        if q.days != 1 or snap["currency"] != c.currency:
            warnings.append("flowWindow")
            return
        rows = _hours(c, *_bounds(end, 1, c.zone))
        if not rows:
            warnings.append("coverage")
            return
        if warnings:
            return
        if (
            sum(r["gross"] for r in rows) != current["gross"]
            or sum(r["tickets"] for r in rows) != current["tickets"]
        ):
            warnings.append("check")
        else:
            out["rows"] = rows
            if not any(r["contrast"] for r in rows):
                warnings.append("noContrast")
        return
    if tool == "repeat":
        cohort = snap["cohort"]
        if not warnings and cohort and min(cohort.values()) >= 5:
            out["rows"] = [
                dict(
                    start=current["start"],
                    end=current["end"],
                    priorStart=previous["start"],
                    priorEnd=previous["end"],
                    **cohort,
                )
            ]
        else:
            warnings.append("private")
        return
    if q.evidence and daily:
        out["evidence"] = daily
    out["rows"] = periods
    if warnings:
        return
    if not current["valid"] or not previous["valid"]:
        warnings.append("zero")
        return
    a, b = current, previous
    # Round the volume contribution once. Assign its residual to basket.
    numerator = (a["valid"] - b["valid"]) * b["remaining"]
    volume = (1 if numerator >= 0 else -1) * (
        (abs(numerator) + b["valid"] // 2) // b["valid"]
    )
    restated = a["remaining"] - b["remaining"]
    delta = a["net"] - b["net"]
    out["rows"].append(
        dict(
            delta=delta,
            volume=volume,
            basket=restated - volume,
            timing=delta - restated,
        )
    )
    if tool == "why" and delta >= 0:
        warnings.append("noDecline")
    if tool == "trial":
        warnings.append("traffic" if a["valid"] < b["valid"] else "basketTrial")


def _team(
    service: Service, session: Session, q: Question, tool: Tool, out: Row
) -> None:
    user = out["scope"]["actor"]
    listing = incentives.execute(
        service,
        session,
        incentives.Command(branch_id=q.branch_id, action="list"),
        uuid4().hex,
    )
    require(tool != "commission" or "commission" not in listing["blocked"], 403)
    ids = [item["id"] for item in listing["items"]]
    if not q.subject:
        out["choices"] = ids
        out["choice_labels"] = {
            item["id"]: str(item["name"]) for item in listing["items"]
        }
        out["warnings"].append("choose")
        return
    require(q.subject in ids, 403)
    v = incentives.execute(
        service,
        session,
        incentives.Command(branch_id=q.branch_id, action="view", id=q.subject),
        uuid4().hex,
    )
    rules = v["rules"]
    require(
        user in v["people"]
        and not set(rules["features"]).intersection(listing["blocked"]),
        403,
    )
    require(tool != "commission" or "commission" in rules["features"], 403)
    p = v["people"][user]
    out.update(
        source="incentives",
        currency=v["currency"],
        zone=v["zone"],
        provisional=v["provisional"],
    )
    if p["incomplete"]:
        out["warnings"].append("incomplete")
        return
    row = dict(
        first=v["start"],
        stop=v["end"],
        version=v["version"],
        credited=p["net"],
        target=rules["target"],
        gap=max(0, rules["target"] - p["net"]),
    )
    if tool == "commission":
        row.update(
            amount=p["amount"],
            individual=p["individual"],
            group=p["group"],
            rate=rules["rate"],
            cap=rules["cap"],
            fixed=rules["fixed"],
            upper=rules["upper"],
            threshold=rules["threshold"],
        )
        if v["snapshots"]:
            old = v["snapshots"][-1]["people"][user]
            if not old["incomplete"]:
                row.update(
                    previous=old["amount"],
                    delta=p["amount"] - old["amount"],
                    priorCredit=old["net"],
                )
        if "previous" not in row:
            out["warnings"].append("baseline")
    if q.evidence and p["lines"]:
        out["evidence"] = [
            dict(
                receipt=line["id"],
                version=line["version"],
                hour=line["ts"],
                credited=line["net"],
                bp=line["bp"],
                refunds=line["refund"],
                **({"fee": line["fee"]} if tool == "commission" else {}),
            )
            for line in p["lines"][:50]
        ]
        if len(p["lines"]) > 50:
            out["warnings"].append("limited")
    out["rows"] = [row]


def _project(
    service: Service, store: Store, session: Session, q: Question, tool: Tool, out: Row
) -> None:
    scope = out["scope"]
    now = out["cutoff"]
    org, branch, user = scope["org"], q.branch_id, scope["actor"]
    sql = store.conn.execute
    actor = service.actor(store, session, write=True, allow_seller=True)
    if tool in REPORTS:
        _report(service, store, session, q, tool, out)
    elif tool == "capacity":
        sample = service.settings.queues[branch]
        out.update(source="capacity", rows=sample.scenarios(now))
        if sample.staffing and out["rows"] and "entryForecast" in scope["tools"]:
            calendar = service.settings.forecasts[branch]
            target = datetime.fromtimestamp(
                now, ZoneInfo(scope["zone"])
            ).date() + timedelta(days=calendar.horizon)
            demand: Row = dict(rows=[], warnings=[])
            forecast.project(
                store,
                scope,
                scope["currency"],
                target,
                calendar,
                demand,
                "entryForecast",
            )
            if demand["rows"] and (
                plan := sample.staffing_range(now, demand["rows"][0])
            ):
                out["rows"][0].update(plan)
                out["warnings"].extend(demand["warnings"])
                out["warnings"].append("stationTrial")
            else:
                out["warnings"].append("needShift")
        if not out["rows"] or sample.capacity is None:
            out["warnings"].append("needService")
    elif tool in ("forecast", "entryForecast", "orderForecast"):
        config = service.settings.forecasts[branch]
        target = datetime.fromtimestamp(
            now, ZoneInfo(scope["zone"])
        ).date() + timedelta(days=config.horizon)
        forecast.project(
            store,
            scope,
            q.currency or scope["currency"],
            target,
            config,
            out,
            tool,
        )
        if not q.evidence:
            out.pop("evidence", None)
    elif tool == "expiry":
        stop = now + 7 * 86400
        counts = sql(
            """SELECT count(DISTINCT l.member_id),sum(t.remaining) FROM loyalty_link l
        JOIN loyalty_lot t ON t.member_id=l.member_id JOIN loyalty_movement m ON m.seq=t.seq
        JOIN loyalty_member b ON b.id=l.member_id JOIN customer c ON c.id=l.customer_id
        WHERE l.organization_id=? AND l.branch_id=? AND m.organization_id=? AND m.branch_id=?
        AND l.segmentation=1 AND c.active=1 AND b.active=1 AND t.remaining>0 AND t.expires>? AND t.expires<=?
        AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id)""",
            (org, branch, org, branch, now, stop),
        ).fetchone()
        out["source"] = "lots"
        if counts[0] >= 5:
            out["rows"] = [dict(points=counts[1], stop=stop)]
        else:
            out["warnings"].append("private")
    elif tool == "orders":
        view = orders._apply(
            store,
            actor,
            orders.Command(branch_id=branch, register_id=q.register_id, action="list"),
            now,
            policy(store.conn, org, branch, q.register_id),
        )
        require(view["operate"], 403)
        out["source"] = "orders"
        out["rows"] = [
            dict(
                receipt=i["id"],
                version=i["version"],
                mine=int(i["mine"]),
                expires=i["expires"],
            )
            for i in view["items"]
            if i["mine"] or i["available"] or i["state"] == "sent"
        ]
        if len(view["items"]) == 50:
            out["warnings"].append("limited")
    elif tool == "split":
        if not q.subject:
            out["warnings"].append("receipt")
            return
        sale = sql(
            "SELECT register_id FROM sales_entry WHERE organization_id=? AND branch_id=? AND id=?",
            (org, branch, q.subject),
        ).fetchone()
        require(
            sale
            and (not q.register_id or sale[0] == q.register_id)
            and policy(store.conn, org, branch, sale[0])["attribution"],
            403,
        )
        history = orders._review(
            store,
            actor,
            orders.Command(action="history", branch_id=branch, id=q.subject),
            now,
        )
        event = history["events"][0]
        evidence = event["evidence"]
        out.update(source="orders", currency=history["currency"])
        out["rows"] = [dict(version=event["version"], remaining=history["remaining"])]
        for who, value in evidence["allocated"].items():
            if who == user or actor["role"] in ("manager", "owner"):
                out["rows"].append(
                    dict(
                        share=value,
                        bp=evidence["credit"]["shares"][who],
                        mine=int(who == user),
                    )
                )
        if len(out["rows"]) == 1:
            out["warnings"].append("unassigned")
    elif tool in ("budget", "outcomes"):
        if not q.subject:
            campaign_rows = sql(
                "SELECT id, json_extract(rules, '$.name') FROM campaign WHERE org=? AND branch=? ORDER BY rowid DESC LIMIT 50",
                (org, branch),
            ).fetchall()
            out["choices"] = [str(r[0]) for r in campaign_rows]
            out["choice_labels"] = {str(r[0]): str(r[1] or r[0]) for r in campaign_rows}
            out["warnings"].append("choose")
            return
        engine = Loyalty(store.conn, org, branch, user, now, uuid4().hex)
        out.update(
            source="campaigns",
            currency=engine.currency,
            zone=engine.zone,
            **campaigns.budget(
                engine,
                q.subject,
                outcomes=tool == "outcomes",
                study=service.settings.campaign_comparisons.get(q.subject),
            ),
        )
        if engine.held or campaigns._limits(engine)["blocked"]:
            out["warnings"].append("restricted")


async def _select(planner: "Planner", scope: "Scope", question: str) -> bool:
    from local_ai import Failure, Plan

    async def proposal() -> bool:
        try:
            async with asyncio.timeout(4):
                await planner.probe(scope)
                return await planner.propose(scope, question) == Plan.SALES
        except TimeoutError:
            raise Failure("timeout") from None

    work = asyncio.create_task(proposal())
    interrupted = read_interrupted.get()
    try:
        while not work.done():
            if interrupted and interrupted():
                raise Failure("timeout")
            await asyncio.wait({work}, timeout=0.05)
        return work.result()
    finally:
        if not work.done():
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)


_slots = threading.BoundedSemaphore(2)


async def ask(
    request: Request,
    service: Service,
    session: Session,
    q: Question,
    planner: "Planner | None",
) -> Row:
    """Stop abandoned reads and bound concurrent work without occupying the API loop."""
    if not _slots.acquire(blocking=False):
        raise Refusal(503, "unavailable")
    cancelled = threading.Event()
    deadline = time.monotonic() + 8

    def run() -> Row:
        token = read_interrupted.set(
            lambda: cancelled.is_set() or time.monotonic() >= deadline
        )
        try:
            return answer(service, session, q, planner)
        finally:
            read_interrupted.reset(token)
            _slots.release()

    task = asyncio.create_task(asyncio.to_thread(run))
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=0.05)
            if not task.done() and (
                time.monotonic() >= deadline or await request.is_disconnected()
            ):
                raise Refusal(503, "unavailable")
        return task.result()
    finally:
        cancelled.set()
        if not task.done():
            await asyncio.gather(task, return_exceptions=True)


def answer(
    service: Service, session: Session, q: Question, planner: "Planner | None" = None
) -> Row:
    """Authorize every turn and evidence replay, including after slow selection."""
    with service.store() as store:
        access = _access(service, store, session, q)
    today = datetime.now(ZoneInfo(access["zone"])).date()
    tool = interpret(q, today)
    if (
        q.evidence
        and tool in ("budget", "commission", "goal", "split", "outcomes")
        and not q.subject
    ):
        raise Refusal(422, "invalid_input")
    if q.subject and tool not in ("commission", "goal", "budget", "split", "outcomes"):
        raise Refusal(422, "invalid_input")
    if tool not in ("menu", "clarify", "motion", "wait"):
        require(tool in access["tools"], 403)
    out: Row = dict(
        scope=access,
        zone=access["zone"],
        currency=access["currency"],
        tool=tool,
        rows=[],
        warnings=[],
        source=None,
        provisional=True,
        local="rules",
    )
    if planner is not None and tool == "sales":
        from local_ai import Domain, Failure, Scope

        scope = Scope(
            Domain.STAFF,
            access["org"],
            q.branch_id,
            access["actor"],
            hashlib.sha256(session.token.encode()).hexdigest(),
            q.conversation,
            hashlib.sha256(json.dumps(access, sort_keys=True).encode()).hexdigest(),
        )
        try:
            out["local"] = (
                "selector"
                if asyncio.run(_select(planner, scope, q.question))
                else "fallback"
            )
        except Failure as exc:
            if str(exc) == "denied":
                raise Refusal(403, "forbidden") from None
            out["local"] = "fallback"
    out["cutoff"] = int(time.time())
    with service.store() as store:
        require(access == _access(service, store, session, q), 403)
        if tool in ("commission", "goal"):
            _team(service, session, q, tool, out)
        else:
            _project(service, store, session, q, tool, out)
    rows = out["rows"]
    if q.evidence and rows:
        out.setdefault("evidence", rows)
        if tool in ("commission", "goal", "split", "budget", "outcomes"):
            out["reference"] = q.subject
        elif tool == "orders":
            out["reference"] = access["shift"]
        out["warnings"].append("refreshed")
    require(
        len(rows) <= 50
        and len(out.get("evidence", [])) <= 62
        and all(
            value is None
            or isinstance(value, str)
            or isinstance(value, int)
            and abs(value) < 2**53
            for row in rows + out.get("evidence", [])
            for value in row.values()
        ),
        422,
    )
    out["status"] = (
        "answered"
        if rows
        else "clarify"
        if tool == "clarify" or out.get("choices")
        else "empty"
    )
    out["revision"] = hashlib.sha256(
        json.dumps(
            [
                tool,
                access,
                q.subject,
                out["currency"],
                rows,
                out.get("evidence"),
                out["warnings"],
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    with service.store(write=True) as store:
        require(access == _access(service, store, session, q), 403)
        if tool != "menu":
            store.audit(
                service.actor(store, session, write=True, allow_seller=True),
                "staff." + tool,
                out["revision"],
                q.branch_id,
            )
    out["scope"] = {
        k: access[k]
        for k in ("org", "branch", "register", "tools", "history", "role", "controls")
    }
    return out
