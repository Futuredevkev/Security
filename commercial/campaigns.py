"""Owner-approved customer awards and independent branch review."""

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from fractions import Fraction
from statistics import median
from typing import Literal
from uuid import uuid4

from pydantic import Field

from . import reward_notices
from .campaign_rules import Rules, allocate, scores
from .loyalty import Loyalty
from .loyalty_rules import Program
from .models import CampaignComparison, Identifier, Input
from .order_rules import policy, require
from .service import Refusal, Service, Session
from .store import Row, Store

VOUCHER_TTL_SECONDS = 86400
VoucherEvidence = Literal[
    "in_person_verified", "written_request", "portal_support_ticket"
]


def _voucher_hash(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


class Restrictions(Input):
    """Owner prohibitions on future approvals, independent of sales policies."""

    rankings: bool | None = None
    challenges: bool | None = None
    rewards: bool | None = None


def _limits(engine: Loyalty) -> Row:
    layers = policy(engine.conn, *engine.scope, None)["layers"]
    blocked: dict[str, str] = {}
    for level, layer in layers.items():
        row = engine.conn.execute(
            "SELECT version,rules FROM campaign_policy WHERE org=? AND scope=? ORDER BY version DESC LIMIT 1",
            (engine.scope[0], layer["scope"]),
        ).fetchone()
        layer.update(
            version=row[0] if row else 0, rules=json.loads(row[1]) if row else {}
        )
        for key, value in layer["rules"].items():
            if value is False:
                blocked.setdefault(key, level)
    return dict(layers=layers, blocked=blocked)


class Command(Input):
    """A new edition requires a new draft."""

    branch_id: Identifier
    action: Literal[
        "list",
        "restrict",
        "draft",
        "simulate",
        "approve",
        "pause",
        "resume",
        "review",
        "close",
        "issue",
        "deliver",
        "correct",
        "resolve",
        "issue_voucher",
        "revoke_voucher",
    ]
    id: Identifier | None = None
    rules: Rules | None = None
    level: Literal["organization", "business", "branch"] = "branch"
    restrictions: Restrictions | None = None
    version: int = Field(default=0, ge=0)
    award: Identifier | None = None
    proof: Identifier | None = None
    claimant: Identifier | None = None
    fixture: list[int] = Field(default_factory=list, max_length=100)
    reason: (
        Literal["return", "duplicate", "split", "conflict", "claim", "verified"] | None
    ) = None
    request_evidence: VoucherEvidence | None = None
    titular_verified_in_person: bool = False
    without_device: bool = False
    voucher_id: Identifier | None = None


def _plan(
    engine: Loyalty, r: Rules, values: dict[str, int], fixture: bool = False
) -> Row:
    inventory = engine._claimed(engine.config)
    catalog = {item.id: item for item in engine.config.rewards}
    stock = {}
    eligible = {}
    tiers: dict[str, str | None] = {}
    for prize in r.prizes:
        item = catalog.get(prize.reward)
        require(item)
        assert item
        stock[item.id] = max(0, item.stock - inventory.get(item.id, 0))
        if item.tier and not fixture:
            if not tiers and values:
                tiers = {
                    row["id"]: engine.evaluate_tier(dict(row))
                    for row in engine.conn.execute(
                        "SELECT id,spend,tier FROM loyalty_member WHERE organization_id=? AND branch_id=?",
                        engine.host,
                    )
                    if row["id"] in values
                }
            eligible[item.id] = {m for m in values if tiers.get(m) == item.tier}
    plan = allocate(r, values, stock.copy(), eligible)
    plan["inputs"] = dict(
        stock=stock, eligible={key: sorted(ids) for key, ids in eligible.items()}
    )
    return plan


def _reserve(engine: Loyalty, cid: str, r: Rules, plan: Row) -> None:
    sql = engine.conn.execute
    catalog = {item.id: item for item in engine.config.rewards}
    for member, slots in plan["awards"].items():
        for slot in slots:
            item = catalog[r.prizes[slot].reward]
            require(
                item.stock
                and sql(
                    """INSERT INTO loyalty_inventory VALUES(?,?,?,1)
              ON CONFLICT(organization_id,branch_id,reward_id) DO UPDATE SET claimed=claimed+1 WHERE claimed<?""",
                    (*engine.host, item.id, item.stock),
                ).rowcount
            )
            award_id = uuid4().hex
            expires = engine.now + item.days * 86400
            sql(
                "INSERT INTO campaign_award VALUES(?,?,?,?,?,?,?,?,NULL)",
                (
                    award_id,
                    cid,
                    member,
                    slot,
                    item.id,
                    expires,
                    "earned" if r.manual else "available",
                    uuid4().hex,
                ),
            )
            if not r.manual:
                reward_notices.on_award_available_in_tx(
                    engine.conn,
                    engine.settings,
                    *engine.scope,
                    campaign_id=cid,
                    award_id=award_id,
                    member_id=member,
                    reward_id=item.id,
                    expires_ts=expires,
                    rules=r,
                    now_ts=engine.now,
                    actor_id=engine.actor,
                )


def _pinned(engine: Loyalty, row: Row) -> Rules:
    # Keep eligibility and expiry pinned while honoring lower live ceilings.
    pinned = Program.model_validate_json(
        engine.conn.execute(
            "SELECT config FROM loyalty_program WHERE organization_id=? AND branch_id=? AND version=?",
            (*engine.host, row["program"]),
        ).fetchone()[0]
    )
    ceilings = {item.id: item.stock for item in engine.config.rewards}
    for item in pinned.rewards:
        item.stock = min(item.stock, ceilings.get(item.id, 0))
    engine.config = pinned
    r = Rules.model_validate_json(row["rules"])
    return r


def _review_plan(engine: Loyalty, row: Row, r: Rules, values: dict[str, int]) -> Row:
    plan = json.loads(row["snapshot"]) if row["snapshot"] else _plan(engine, r, values)
    inputs = plan.pop("inputs")
    if row["snapshot"]:
        require(
            allocate(
                r,
                plan["scores"],
                inputs["stock"],
                {key: set(ids) for key, ids in inputs["eligible"].items()},
            )
            == plan
        )
    return plan


def _overlap(
    engine: Loyalty, cid: str, first: int, stop: int, ledger: list[tuple[int, int]]
) -> bool:
    """Withhold sales if another published window can claim the same ledger row."""
    if not ledger:
        return False
    # Bound the comparison even on branches with long pause histories.
    windows = engine.conn.execute(
        """SELECT c.rules,c.effective,i.first_seq,i.last_seq
        FROM campaign c JOIN campaign_interval i ON i.campaign=c.id
        WHERE c.org=? AND c.branch=? AND c.id<>? AND c.effective<?
          AND i.first_seq<? AND (i.last_seq IS NULL OR i.last_seq>=?)
        LIMIT 65""",
        (*engine.scope, cid, stop, max(ledger)[0], min(ledger)[0]),
    ).fetchall()
    if len(windows) > 64:
        return True
    for rules, effective, lower, upper in windows:
        start, end, _ = Rules.model_validate_json(rules).window(engine.zone)
        if end <= first:
            continue
        begin = max(start, effective)
        if any(
            lower < seq and (upper is None or seq <= upper) and begin <= ts < end
            for seq, ts in ledger
        ):
            return True
    return False


def _compare(study: CampaignComparison, result: Row) -> Row:
    """Estimate a matched difference with the historical range as a sensitivity check."""
    scale = Fraction(study.eligible, study.control_eligible)
    offsets = [
        a - b * scale
        for a, b in zip(study.prior_net, study.prior_control_net, strict=True)
    ]
    gap = result["net"] - study.control_net * scale
    delta = gap - median(offsets)
    metrics: Row = dict(
        studyCutoff=study.cutoff,
        eligibleCount=study.eligible,
        exposureCount=study.exposed,
        controlCount=study.control_eligible,
        controlBuyers=study.control_buyers,
        controlNet=study.control_net,
        matchedPeriods=len(offsets),
        netDifference=round(delta),
        differenceLow=round(gap - max(offsets)),
        differenceHigh=round(gap - min(offsets)),
    )
    if (
        study.contribution_bps is not None
        and study.reward_cost is not None
        and study.other_cost is not None
    ):
        cost = study.reward_cost + study.other_cost
        margin = delta * study.contribution_bps / 10000 - cost
        metrics.update(
            rewardCost=study.reward_cost, studyCost=cost, marginDifference=round(margin)
        )
        if cost:
            metrics["returnPct"] = round(100 * margin / cost)
    return metrics


def budget(
    engine: Loyalty,
    cid: str,
    *,
    outcomes: bool = False,
    study: CampaignComparison | None = None,
) -> Row:
    """Read the same allocation without creating a campaign review event."""
    row = engine.conn.execute(
        "SELECT * FROM campaign WHERE org=? AND branch=? AND id=?", (*engine.scope, cid)
    ).fetchone()
    require(row, 403)
    r = _pinned(engine, dict(row))
    first, stop, _ = r.window(engine.zone)
    require(
        not engine.conn.execute(
            "SELECT 1 FROM sales_entry WHERE organization_id=? AND branch_id=? AND ts>=? AND ts<? LIMIT 1 OFFSET 50000",
            (*engine.scope, first, stop),
        ).fetchone(),
        422,
    )
    observed: dict[str, int] = {}
    ledger: list[tuple[int, int]] = []
    values = scores(
        engine,
        r,
        row["effective"] or first,
        cid,
        observed=observed if outcomes else None,
        ledger=ledger if outcomes else None,
    )
    plan = _review_plan(engine, dict(row), r, values)
    if outcomes:
        if len(values) < 5 or engine.held or _limits(engine)["blocked"]:
            return dict(provisional=True, rows=[], warnings=["private"])
        # Opt-in aliases are not impressions. Count only still-consenting members.
        participants = engine.conn.execute(
            """SELECT count(*) FROM campaign_alias a
            JOIN loyalty_link l ON l.customer_id=a.customer
            JOIN customer c ON c.id=l.customer_id
            JOIN loyalty_member m ON m.id=l.member_id
            WHERE a.campaign=? AND l.organization_id=? AND l.branch_id=?
            AND l.segmentation=1 AND m.active=1 AND c.active=1
            AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id)""",
            (cid, *engine.scope),
        ).fetchone()[0]
        by_slot = engine.conn.execute(
            """SELECT slot,count(*),count(*) FILTER (WHERE state='redeemed')
            FROM campaign_award a
            WHERE campaign=? AND state!='corrected'
            AND EXISTS(SELECT 1 FROM loyalty_link l
                JOIN customer c ON c.id=l.customer_id JOIN loyalty_member m ON m.id=l.member_id
                WHERE l.member_id=a.member AND l.organization_id=? AND l.branch_id=?
                AND l.segmentation=1 AND c.active=1 AND m.active=1
                AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id))
            GROUP BY slot""",
            (cid, *engine.scope),
        ).fetchall()
        awards = sum(item[1] for item in by_slot)
        redeemed = sum(item[2] for item in by_slot)
        overlap = _overlap(engine, cid, first, stop, ledger)
        redemption_budget = sum(r.prizes[slot].cost * n for slot, _, n in by_slot)
        comparison: Row = {}
        warnings = ["campaignOverlap"] if overlap else []
        provisional = row["state"] != "closed" or values != plan["scores"]
        if study and (study.organization, study.branch) == engine.scope and not overlap:
            # A single matched window cannot describe pauses, even if no
            # purchases were posted between pause and resume.
            intervals = engine.conn.execute(
                "SELECT last_seq FROM campaign_interval WHERE campaign=? LIMIT 2",
                (cid,),
            ).fetchall()
            if (
                not provisional
                and len(intervals) == 1
                and intervals[0][0] is not None
                and study.matched
                and row["effective"]
                and row["closed"]
                and row["closed"] <= study.cutoff <= engine.now
                and study.first == max(first, row["effective"])
                and study.stop == stop
                and study.currency == engine.currency
                and study.version == row["version"]
                and study.tickets == observed["tickets"]
                and study.buyers == len(values)
                and study.net == observed["net"]
                and study.redeemed == redeemed
                and r.metric == "spend"
                and r.audience == "all"
            ):
                comparison = _compare(study, observed)
                warnings.append("pairedComparison")
            else:
                warnings.append("comparisonUnavailable")
        return dict(
            provisional=provisional,
            warnings=warnings,
            rows=[
                dict(
                    version=row["version"],
                    first=max(first, row["effective"] or first),
                    stop=stop,
                    qualified=len(values),
                    participants=participants if participants >= 5 else None,
                    redemptionBudget=redemption_budget,
                    redemptionPct=round(100 * redeemed / awards) if awards else None,
                    awards=awards,
                    redeemed=redeemed,
                    allocated=r.budget - plan["remaining"],
                    **({} if overlap else observed),
                    **comparison,
                )
            ],
        )
    left = plan["remaining"]
    return dict(
        provisional=row["state"] != "closed" or values != plan["scores"],
        rows=[
            dict(
                version=row["version"],
                first=first,
                stop=stop,
                budget=r.budget,
                allocated=r.budget - left,
                left=left,
                conflicts=len(plan["conflicts"]),
            )
        ],
    )


def _apply(engine: Loyalty, cmd: Command) -> Row:
    sql = engine.conn.execute
    scope = engine.scope
    action = cmd.action
    now = engine.now
    if action == "restrict":
        layer = _limits(engine)["layers"][cmd.level]
        require(cmd.version == layer["version"] and cmd.restrictions)
        assert cmd.restrictions
        sql(
            "INSERT INTO campaign_policy VALUES(?,?,?,?,?,?)",
            (
                scope[0],
                layer["scope"],
                cmd.version + 1,
                cmd.restrictions.model_dump_json(),
                engine.actor,
                now,
            ),
        )
        return dict(id=layer["scope"])
    if action == "list":
        claimed = engine._claimed(engine.config)
        return dict(
            items=[
                dict(row, rules=json.loads(row["rules"]))
                for row in sql(
                    "SELECT id,state,version,rules,program,closed FROM campaign WHERE org=? AND branch=? ORDER BY rowid DESC",
                    scope,
                )
            ],
            limits=_limits(engine),
            host=engine.host[1],
            currency=engine.currency,
            zone=engine.zone,
            rewards=[
                {
                    **item.model_dump(),
                    "remaining": max(0, item.stock - claimed.get(item.id, 0)),
                }
                for item in engine.config.rewards
            ],
            held=engine.held,
        )
    cid = cmd.id or uuid4().hex
    result: Row = dict(id=cid)
    if action == "draft":
        require(cmd.rules and engine.version and not cmd.id)
        assert cmd.rules
        require(cmd.rules.window(engine.zone)[1] > now)
        _plan(engine, cmd.rules, {})
        sql(
            "INSERT INTO campaign VALUES(?,?,?,?,?,?,'draft',1,NULL,NULL,NULL)",
            (cid, *scope, engine.host[1], engine.version, cmd.rules.model_dump_json()),
        )
    else:
        row = sql(
            "SELECT * FROM campaign WHERE org=? AND branch=? AND id=?", (*scope, cid)
        ).fetchone()
        require(row, 403)
        state = row["state"]
        r = _pinned(engine, dict(row))
        first, stop, due = r.window(engine.zone)
        if action == "close" and state == "closed":
            return dict(id=cid, closed=row["closed"])
        require(row["version"] == cmd.version)
        if action in ("simulate", "review"):
            values = scores(engine, r, row["effective"] or first, cid)
            if action == "simulate":
                require(
                    state in ("draft", "simulated")
                    and all(0 < x <= 10**12 for x in cmd.fixture)
                )
                if cmd.fixture:
                    result["fixture"] = _plan(
                        engine, r, {str(i): x for i, x in enumerate(cmd.fixture)}, True
                    )
                result["plan"] = _plan(engine, r, values)
                result["plan"].pop("inputs")
                sql(
                    "UPDATE campaign SET state='simulated',version=version+1 WHERE id=?",
                    (cid,),
                )
            else:
                plan = _review_plan(engine, dict(row), r, values)
                # Live scores already use current consent in this transaction.
                # Only frozen editions can contain withdrawn members.
                changed = False
                if row["snapshot"]:
                    allowed = {
                        x[0]
                        for x in sql(
                            "SELECT member_id FROM loyalty_link WHERE organization_id=? AND branch_id=? AND segmentation=1",
                            scope,
                        )
                    }
                    changed = any(
                        values.get(m) != plan["scores"].get(m) for m in allowed
                    )
                    for key in ("scores", "ranks", "awards"):
                        plan[key] = {m: v for m, v in plan[key].items() if m in allowed}
                result.update(
                    claims=[
                        event[0]
                        for event in sql(
                            """SELECT subject FROM campaign_event e WHERE campaign=? AND action='claim'
                     AND NOT EXISTS(SELECT 1 FROM campaign_event d WHERE d.campaign=e.campaign AND d.action='resolve'
                       AND d.subject=e.subject AND d.seq>e.seq) ORDER BY seq LIMIT 50""",
                            (cid,),
                        )
                    ],
                    signals=[
                        dict(signal)
                        for signal in sql(
                            """SELECT e.id,count(*) AS tickets FROM sales_entry e
                    JOIN sales_entry d ON d.organization_id=e.organization_id AND d.branch_id=e.branch_id
                      AND d.member_id=e.member_id AND d.seq>e.seq AND d.ts BETWEEN e.ts AND e.ts+120
                      AND d.action='purchase' AND d.currency=e.currency
                    CROSS JOIN loyalty_link l ON l.organization_id=e.organization_id AND l.member_id=e.member_id AND l.branch_id=e.branch_id AND l.segmentation=1
                    WHERE e.organization_id=? AND e.branch_id=? AND e.action='purchase' AND e.currency=?
                      AND e.ts>=? AND e.ts<? AND d.ts<? GROUP BY e.seq ORDER BY e.id LIMIT 50""",
                            (
                                *scope,
                                engine.currency,
                                row["effective"] or first,
                                stop,
                                stop,
                            ),
                        )
                    ],
                    plan=plan,
                    changed=changed,
                    awards=reward_notices.review_awards_projection(
                        engine.conn,
                        *scope,
                        cid,
                        now,
                        role=engine.actor_role or "manager",
                        worker_available=bool(
                            engine.settings and engine.settings.reward_dispatcher
                        ),
                    ),
                    events=[
                        dict(e, subject=None)
                        if e["action"] in ("participate", "withdraw")
                        else dict(e)
                        for e in sql(
                            "SELECT ts,action,subject,reason FROM campaign_event WHERE campaign=? ORDER BY seq DESC LIMIT 100",
                            (cid,),
                        )
                    ],
                )
        elif action in ("approve", "pause", "resume", "close"):
            require(
                state
                == dict(
                    approve="simulated", pause="active", resume="paused", close="active"
                )[action]
            )
            if action == "close":
                require(now >= due and not engine.held)
                plan = _plan(engine, r, scores(engine, r, row["effective"], cid))
                _reserve(engine, cid, r, plan)
                sql(
                    "UPDATE campaign SET closed=?,snapshot=? WHERE id=?",
                    (now, json.dumps(plan, sort_keys=True), cid),
                )
                result["closed"] = now
            last = sql(
                "SELECT coalesce(max(seq),0) FROM sales_entry WHERE organization_id=? AND branch_id=?",
                scope,
            ).fetchone()[0]
            if action in ("approve", "resume"):
                sql("INSERT INTO campaign_interval VALUES(?,?,NULL)", (cid, last))
            if action in ("pause", "close"):
                sql(
                    "UPDATE campaign_interval SET last_seq=? WHERE campaign=? AND last_seq IS NULL",
                    (last, cid),
                )
            if action == "approve":
                blocked = _limits(engine)["blocked"]
                require(
                    not (
                        r.visible
                        and "rankings" in blocked
                        or r.prizes
                        and "rewards" in blocked
                        or any(p.kind in ("top", "place") for p in r.prizes)
                        and "rankings" in blocked
                        or (
                            not r.prizes
                            or any(p.kind in ("goal", "community") for p in r.prizes)
                        )
                        and "challenges" in blocked
                    )
                )
                require(
                    now < stop
                    and engine.version == row["program"]
                    and engine.current == engine.currency
                    and not engine.held
                )
                sql(
                    "UPDATE campaign SET effective=? WHERE id=?", (max(now, first), cid)
                )
            sql(
                "UPDATE campaign SET state=?,version=version+1 WHERE id=?",
                (
                    dict(
                        approve="active",
                        pause="paused",
                        resume="active",
                        close="closed",
                    )[action],
                    cid,
                ),
            )
        elif action == "resolve":
            require(cmd.reason)
            if cmd.claimant:
                latest = sql(
                    "SELECT action FROM campaign_event WHERE campaign=? AND subject=? AND action IN ('claim','resolve') ORDER BY seq DESC LIMIT 1",
                    (cid, cmd.claimant),
                ).fetchone()
                require(latest and latest[0] == "claim")
        else:
            require(state == "closed" and cmd.award)
            assert cmd.award is not None
            award = sql(
                "SELECT * FROM campaign_award WHERE campaign=? AND id=?",
                (cid, cmd.award),
            ).fetchone()
            require(award, 403)
            if action == "correct":
                require(cmd.reason and award["state"] in ("earned", "available"))
                sql(
                    "UPDATE loyalty_inventory SET claimed=claimed-1 WHERE organization_id=? AND branch_id=? AND reward_id=?",
                    (*engine.host, award["reward_id"]),
                )
                sql(
                    "UPDATE campaign_award SET state='corrected' WHERE id=?",
                    (cmd.award,),
                )
                sql(
                    """UPDATE campaign_award_voucher
                       SET state='revoked', revoked_by=?, revoked_ts=?,
                           revoked_reason='award_corrected'
                       WHERE award_id=? AND state='active'""",
                    (engine.actor, now, cmd.award),
                )
                reward_notices.cancel_for_award_in_tx(
                    engine.conn,
                    award_id=cmd.award,
                    reason="award_corrected",
                    actor_kind="owner",
                    actor_id=engine.actor,
                    ts=now,
                    cancel_portal_notice=True,
                )
            elif action == "revoke_voucher":
                sql(
                    """UPDATE campaign_award_voucher
                       SET state='expired'
                       WHERE award_id=? AND state='active' AND expires_ts<=?""",
                    (cmd.award, now),
                )
                if cmd.voucher_id is not None:
                    cur = sql(
                        """UPDATE campaign_award_voucher
                           SET state='revoked', revoked_by=?, revoked_ts=?,
                               revoked_reason=?
                           WHERE id=? AND organization_id=? AND branch_id=?
                             AND campaign_id=? AND award_id=? AND state='active'""",
                        (
                            engine.actor,
                            now,
                            cmd.reason or "revoked",
                            cmd.voucher_id,
                            *scope,
                            cid,
                            cmd.award,
                        ),
                    )
                    revoked_id = cmd.voucher_id
                else:
                    active_v = sql(
                        """SELECT id FROM campaign_award_voucher
                           WHERE organization_id=? AND branch_id=?
                             AND campaign_id=? AND award_id=? AND state='active'""",
                        (*scope, cid, cmd.award),
                    ).fetchone()
                    require(active_v is not None)
                    assert active_v is not None
                    revoked_id = str(active_v["id"])
                    cur = sql(
                        """UPDATE campaign_award_voucher
                           SET state='revoked', revoked_by=?, revoked_ts=?,
                               revoked_reason=?
                           WHERE id=? AND state='active'""",
                        (engine.actor, now, cmd.reason or "revoked", revoked_id),
                    )
                require(cur.rowcount == 1)
                result["voucher_id"] = revoked_id
                result["voucher_revoked"] = True
            else:
                link_row = sql(
                    "SELECT customer_id FROM loyalty_link WHERE organization_id=? AND branch_id=? AND member_id=?",
                    (*scope, award["member"]),
                ).fetchone()
                require(not engine.held and award["expires"] > now and link_row)
                assert link_row is not None
                if action == "issue":
                    require(award["state"] == "earned")
                    sql(
                        "UPDATE campaign_award SET state='available' WHERE id=?",
                        (cmd.award,),
                    )
                    reward_notices.on_award_available_in_tx(
                        engine.conn,
                        engine.settings,
                        *scope,
                        campaign_id=cid,
                        award_id=cmd.award,
                        member_id=str(award["member"]),
                        reward_id=str(award["reward_id"]),
                        expires_ts=int(award["expires"]),
                        rules=r,
                        now_ts=now,
                        actor_id=engine.actor,
                    )
                elif action == "issue_voucher":
                    require(award["state"] == "available")
                    if (
                        not cmd.titular_verified_in_person
                        or cmd.request_evidence is None
                    ):
                        raise Refusal(422, "invalid_input")
                    sql(
                        """UPDATE campaign_award_voucher
                           SET state='expired'
                           WHERE award_id=? AND state='active' AND expires_ts<=?""",
                        (cmd.award, now),
                    )
                    if sql(
                        "SELECT 1 FROM campaign_award_voucher WHERE award_id=? AND state='active'",
                        (cmd.award,),
                    ).fetchone():
                        raise Refusal(409, "voucher_exists")
                    has_portal = (
                        sql(
                            "SELECT 1 FROM portal_account WHERE customer_id=?",
                            (link_row["customer_id"],),
                        ).fetchone()
                        is not None
                    )
                    if has_portal and not cmd.without_device:
                        raise Refusal(409, "portal_proof_exists")
                    raw_code = secrets.token_hex(16)
                    while hmac.compare_digest(raw_code, str(award["proof"])):
                        raw_code = secrets.token_hex(16)
                    voucher_id = secrets.token_hex(16)
                    voucher_expires = min(
                        now + VOUCHER_TTL_SECONDS, int(award["expires"])
                    )
                    require(voucher_expires > now)
                    sql(
                        """INSERT INTO campaign_award_voucher (
                               id, organization_id, branch_id, campaign_id, award_id,
                               code_hash, state, evidence_ref,
                               issued_by, issued_ts, expires_ts
                           ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)""",
                        (
                            voucher_id,
                            *scope,
                            cid,
                            cmd.award,
                            _voucher_hash(raw_code),
                            cmd.request_evidence,
                            engine.actor,
                            now,
                            voucher_expires,
                        ),
                    )
                    result["voucher_id"] = voucher_id
                    result["voucher_code"] = raw_code
                    result["voucher_expires"] = voucher_expires
                else:
                    require(award["state"] == "available" and cmd.proof is not None)
                    assert cmd.proof is not None
                    matched_portal = hmac.compare_digest(cmd.proof, str(award["proof"]))
                    matched_voucher_id: str | None = None
                    if not matched_portal:
                        v_row = sql(
                            """SELECT id FROM campaign_award_voucher
                               WHERE organization_id=? AND branch_id=? AND campaign_id=?
                                 AND award_id=? AND state='active' AND expires_ts>?
                                 AND code_hash=?""",
                            (*scope, cid, cmd.award, now, _voucher_hash(cmd.proof)),
                        ).fetchone()
                        if v_row is not None:
                            matched_voucher_id = str(v_row["id"])
                    require(matched_portal or matched_voucher_id is not None)
                    result["receipt"] = uuid4().hex
                    cur = sql(
                        "UPDATE campaign_award SET state='redeemed',receipt=? WHERE id=? AND state='available'",
                        (result["receipt"], cmd.award),
                    )
                    require(cur.rowcount == 1)
                    if matched_voucher_id is not None:
                        sql(
                            """UPDATE campaign_award_voucher
                               SET state='redeemed', redeemed_by=?, redeemed_ts=?
                               WHERE id=? AND state='active'""",
                            (engine.actor, now, matched_voucher_id),
                        )
                    else:
                        sql(
                            """UPDATE campaign_award_voucher
                               SET state='revoked', revoked_by=?, revoked_ts=?,
                                   revoked_reason='award_redeemed'
                               WHERE award_id=? AND state='active'""",
                            (engine.actor, now, cmd.award),
                        )
                    reward_notices.cancel_for_award_in_tx(
                        engine.conn,
                        award_id=cmd.award,
                        reason="award_redeemed",
                        actor_kind="system",
                        actor_id=None,
                        ts=now,
                        cancel_portal_notice=False,
                    )
    if action != "review":
        _event(engine.conn, cid, now, engine.actor, cmd)
    return result


def _event(
    conn: sqlite3.Connection, cid: str, now: int, actor: str | None, cmd: Command
) -> None:
    event_reason: str | None = cmd.reason
    if cmd.action == "issue_voucher":
        event_reason = cmd.request_evidence
    elif cmd.action == "revoke_voucher" and event_reason is None:
        event_reason = "revoked"
    conn.execute(
        "INSERT INTO campaign_event(campaign,ts,actor,action,subject,reason) VALUES(?,?,?,?,?,?)",
        (
            cid,
            now,
            actor,
            cmd.action,
            cmd.claimant if cmd.action == "resolve" else cmd.award,
            event_reason,
        ),
    )


def _authorize(service: Service, store: Store, session: Session, cmd: Command) -> Row:
    actor = service.actor(store, session, write=True)
    org = actor["organization_id"]
    owner = actor["role"] == "owner"
    require(
        service.settings.sales
        and service.settings.customers
        and actor["branch_id"] in (None, cmd.branch_id)
        and store.find("branches", org, cmd.branch_id),
        403,
    )
    require(
        owner
        or (
            actor["role"] == "manager"
            and cmd.action
            in (
                "list",
                "review",
                "deliver",
                "resolve",
                "issue_voucher",
                "revoke_voucher",
            )
        ),
        403,
    )
    require(
        not store.conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone()
    )
    return actor


def _audience(store: Store, org: str, branch: str) -> bytes:
    # Compare the ordered grant set exactly, without materializing Python
    # objects for every profile while holding the register writer.
    row = store.conn.execute(
        """SELECT cast(json_group_array(member_id) AS BLOB) FROM (
            SELECT member_id FROM loyalty_link
            WHERE organization_id=? AND branch_id=? AND segmentation=1
            ORDER BY member_id)""",
        (org, branch),
    ).fetchone()
    return bytes(row[0])


def _review(service: Service, session: Session, cmd: Command, key: str) -> Row:
    """Read one snapshot without holding the till writer, then verify release."""
    with service.store() as store:
        actor = _authorize(service, store, session, cmd)
        org = actor["organization_id"]
        audience = _audience(store, org, cmd.branch_id)
        engine = Loyalty(
            store.conn,
            org,
            cmd.branch_id,
            actor["id"],
            int(time.time()),
            key,
            settings=service.settings,
            actor_role=str(actor["role"]),
        )
        result = _apply(engine, cmd)
    with service.store(write=True) as store:
        require(_authorize(service, store, session, cmd) == actor, 403)
        require(
            store.conn.execute(
                "SELECT 1 FROM campaign WHERE org=? AND branch=? AND id=? AND version=?",
                (org, cmd.branch_id, cmd.id, cmd.version),
            ).fetchone()
        )
        require(_audience(store, org, cmd.branch_id) == audience)
        _event(store.conn, result["id"], engine.now, actor["id"], cmd)
        store.audit(actor, "campaign.review", result["id"], cmd.branch_id)
    return result


def execute(service: Service, session: Session, cmd: Command, key: str) -> Row:
    """Authorize before replay and serialize stock with ordinary redemptions."""
    if cmd.action == "review":
        return _review(service, session, cmd, key)
    write = cmd.action != "list"
    with service.store(write=write) as store:
        actor = _authorize(service, store, session, cmd)
        org = actor["organization_id"]
        if write and (previous := store.previous(actor, key)):
            require(previous["fingerprint"] == service.customer_fingerprint(cmd))
            return dict(json.loads(previous["result"]))
        engine = Loyalty(
            store.conn,
            org,
            cmd.branch_id,
            actor["id"],
            int(time.time()),
            key,
            settings=service.settings,
            actor_role=str(actor["role"]),
        )
        result = _apply(engine, cmd)
        if cmd.action != "list":
            store.audit(actor, "campaign." + cmd.action, result["id"], cmd.branch_id)
        if write:
            store.remember(
                actor,
                key,
                service.customer_fingerprint(cmd),
                json.dumps(
                    {
                        k: v
                        for k, v in result.items()
                        if k
                        in (
                            "id",
                            "receipt",
                            "closed",
                            "voucher_id",
                            "voucher_expires",
                            "voucher_revoked",
                        )
                    }
                ),
            )
        return result
