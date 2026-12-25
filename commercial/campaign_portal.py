"""Customer projection without seller, register or private ranking fields."""

import json
from typing import Literal
from uuid import uuid4

from .campaign_rules import Rules, scores
from .loyalty import Loyalty
from .models import Identifier, Input
from .order_rules import require
from .store import Row


class Participation(Input):
    """Session-bound decisions about one published campaign."""

    action: Literal["participate", "withdraw", "claim"]
    campaign: Identifier


def _claim(engine: Loyalty, cid: str, member: str) -> str | None:
    event = engine.conn.execute(
        "SELECT action FROM campaign_event WHERE campaign=? AND subject=? AND action IN ('claim','resolve') ORDER BY seq DESC LIMIT 1",
        (cid, member),
    ).fetchone()
    return str(event[0]) if event else None


def decide(engine: Loyalty, customer: str, body: Participation) -> Row:
    """Record voluntary participation, withdrawal or review request."""
    sql = engine.conn.execute
    cid = body.campaign
    row = sql(
        "SELECT rules,state FROM campaign WHERE org=? AND branch=? AND id=? AND state IN ('active','paused','closed')",
        (*engine.scope, cid),
    ).fetchone()
    member = engine._required(customer)
    require(row, 403)
    if body.action == "claim" and _claim(engine, cid, member["id"]) == "claim":
        return {}
    if body.action == "participate":
        rules = Rules.model_validate_json(row["rules"])
        require(
            member["segmentation"]
            and rules.visible
            and row["state"] == "active"
            and engine.now < rules.window(engine.zone)[1]
        )
        sql(
            "INSERT INTO campaign_alias VALUES(?,?,?) ON CONFLICT(campaign,customer) DO NOTHING",
            (cid, customer, uuid4().hex[:16]),
        )
    elif body.action == "withdraw":
        sql(
            "DELETE FROM campaign_alias WHERE campaign=? AND customer=?",
            (cid, customer),
        )
    sql(
        "INSERT INTO campaign_event(campaign,ts,action,subject) VALUES(?,?,?,?)",
        (cid, engine.now, body.action, member["id"]),
    )
    return {}


def _reward_names(
    engine: Loyalty,
    cache: dict[tuple[str, int], dict[str, str]],
    host: str,
    program_version: int,
) -> dict[str, str]:
    key = (host, program_version)
    if key not in cache:
        prog_row = engine.conn.execute(
            """SELECT config FROM loyalty_program
               WHERE organization_id=? AND branch_id=? AND version=?""",
            (engine.scope[0], host, program_version),
        ).fetchone()
        names: dict[str, str] = {}
        if prog_row is not None:
            try:
                cfg = json.loads(str(prog_row["config"]))
                for rew in cfg.get("rewards", []):
                    if isinstance(rew, dict) and "id" in rew and "name" in rew:
                        names[str(rew["id"])] = str(rew["name"])
            except json.JSONDecodeError:
                pass
        cache[key] = names
    return cache[key]


def wallet(engine: Loyalty, customer: str, account: Row) -> list[Row]:
    """Re-rank only current participants, suppress groups smaller than five."""
    sql = engine.conn.execute
    member = account["member_id"]
    reward_names_cache: dict[tuple[str, int], dict[str, str]] = {}
    items = []
    for row in sql(
        "SELECT * FROM campaign WHERE org=? AND branch=? AND state IN ('active','paused','closed') ORDER BY rowid DESC",
        engine.scope,
    ):
        cid = row["id"]
        r = Rules.model_validate_json(row["rules"])
        names = _reward_names(
            engine, reward_names_cache, str(row["host"]), int(row["program"])
        )
        values: dict[str, int] = {}
        alias = None
        board = []
        if account["segmentation"]:
            values = (
                json.loads(row["snapshot"])["scores"]
                if row["snapshot"]
                else scores(engine, r, row["effective"], cid)
            )
            if r.visible:
                peers = {}
                for link in sql(
                    """SELECT a.alias,l.member_id,l.customer_id FROM campaign_alias a JOIN loyalty_link l ON a.customer=l.customer_id
                    WHERE a.campaign=? AND l.segmentation=1 AND l.organization_id=? AND l.branch_id=?""",
                    (cid, *engine.scope),
                ):
                    if link[2] == customer:
                        alias = link[0]
                    peers[link[0]] = values.get(link[1], 0)
                if alias and len(peers) >= 5:
                    rank = 0
                    previous = -1
                    for index, key in enumerate(
                        sorted(peers, key=lambda x: (-peers[x], x))
                    ):
                        if peers[key] != previous:
                            rank = index + 1
                            previous = peers[key]
                        board.append(dict(alias=key, rank=rank))
        awards = []
        for award in sql(
            "SELECT * FROM campaign_award WHERE campaign=? AND member=?", (cid, member)
        ):
            state = award["state"]
            if state in ("earned", "available") and award["expires"] <= engine.now:
                state = "expired"
            reward_id = str(award["reward_id"])
            awards.append(
                dict(
                    id=award["id"],
                    reward=reward_id,
                    reward_name=names.get(reward_id, reward_id),
                    expires=award["expires"],
                    state=state,
                    receipt=award["receipt"],
                    proof=award["proof"]
                    if state == "available" and not engine.held
                    else None,
                )
            )
        items.append(
            dict(
                id=cid,
                name=r.name,
                start=r.start,
                end=r.end,
                state=row["state"],
                effective=row["effective"],
                metric=r.metric,
                audience=r.audience,
                grace=r.grace,
                cap=r.cap,
                sample=r.sample,
                prizes=[
                    {
                        **p.model_dump(exclude={"cost"}),
                        "reward_name": names.get(p.reward, p.reward),
                    }
                    for p in r.prizes
                ],
                score=values.get(member, 0) if account["segmentation"] else None,
                alias=alias,
                board=board,
                joinable=bool(
                    r.visible
                    and account["segmentation"]
                    and row["state"] == "active"
                    and engine.now < r.window(engine.zone)[1]
                ),
                claim=_claim(engine, cid, member),
                awards=awards,
            )
        )
    return items
