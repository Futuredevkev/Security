"""Deterministic branch scoring and whole-tie allocation."""

import json
from datetime import date, datetime, timedelta
from itertools import groupby
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from .loyalty import Loyalty
from .loyalty_rules import Slug
from .models import Input, Name
from .order_rules import require
from .service import Refusal
from .store import Row

NoticeMode = Literal["local_only", "manual", "automatic"]
DeliveryStrategy = Literal["preferred_with_fallback", "all_authorized_channels"]


class Prize(Input):
    """Priority follows list order."""

    reward: Slug
    kind: Literal["place", "top", "goal", "community"]
    threshold: int = Field(ge=1, le=10**12)
    cost: int = Field(ge=1, le=10**9)


class Rules(Input):
    """One immutable edition per campaign."""

    name: Name
    start: str = Field(max_length=10)
    end: str = Field(max_length=10)
    metric: Literal["spend", "days", "frequency", "average", "referrals", "streak"]
    sample: int = Field(default=2, ge=2, le=100)
    audience: Literal["all", "birthday", "inactive"] = "all"
    grace: int = Field(default=7, ge=0, le=90)
    budget: int = Field(ge=0, le=10**12)
    cap: int = Field(default=1, ge=1, le=8)
    manual: bool = False
    visible: bool = False
    prizes: list[Prize] = Field(max_length=8)
    notice_mode: NoticeMode = "manual"
    delivery_strategy: DeliveryStrategy = "preferred_with_fallback"

    def window(self, zone: str) -> tuple[int, int, int]:
        """Return inclusive start, exclusive stop and first close in local time."""
        try:
            a, b = date.fromisoformat(self.start), date.fromisoformat(self.end)
        except ValueError as exc:
            raise Refusal(409, "conflict") from exc
        require(
            2000 <= a.year <= b.year <= 2100
            and 0 <= (b - a).days < 366
            and a.isoformat() == self.start
            and b.isoformat() == self.end
        )

        def midnight(day: date) -> int:
            return int(
                datetime.combine(day, datetime.min.time(), ZoneInfo(zone)).timestamp()
            )

        return (
            midnight(a),
            midnight(b + timedelta(days=1)),
            midnight(b + timedelta(days=1 + self.grace)),
        )


def scores(
    loyalty: Loyalty,
    r: Rules,
    start: int,
    cid: str,
    *,
    observed: dict[str, int] | None = None,
    ledger: list[tuple[int, int]] | None = None,
) -> dict[str, int]:
    """Count each retained purchase once. Visits never qualify."""
    first, stop, _ = r.window(loyalty.zone)
    referral = r.metric == "referrals"
    joins = (
        "JOIN loyalty_purchase p ON p.id=e.id "
        "JOIN loyalty_movement v ON v.seq=p.referral_seq"
        if referral
        else ""
    )
    # A spend review needs neither date ordering nor the referral ledger.
    spend_only = r.metric == "spend" and observed is None
    # Single-interval campaigns seek directly on sales_log(org, branch, seq).
    intervals = loyalty.conn.execute(
        "SELECT first_seq,last_seq FROM campaign_interval WHERE campaign=?",
        (cid,),
    ).fetchall()
    params: dict[str, object] = dict(
        org=loyalty.scope[0],
        branch=loyalty.scope[1],
        currency=loyalty.currency,
        start=max(start, first),
        stop=stop,
    )
    filters: list[str] = []
    if len(intervals) == 1:
        first_seq, last_seq = intervals[0]
        params["first_seq"] = first_seq
        if last_seq is None:
            filters.append("AND e.seq>:first_seq")
        else:
            params["last_seq"] = last_seq
            filters.append("AND e.seq>:first_seq AND e.seq<=:last_seq")
    elif intervals:
        params["cid"] = cid
        filters.append(
            "AND EXISTS(SELECT 1 FROM campaign_interval WHERE campaign=:cid "
            "AND e.seq>first_seq AND (last_seq IS NULL OR e.seq<=last_seq))"
        )
    if observed is not None:
        filters.append(
            "AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id)"
        )
    if r.audience == "birthday":
        filters.append("AND l.birthday_month=cast(substr(e.day,6,2) AS INTEGER)")
    elif r.audience == "inactive":
        params["first"] = first
        filters.append(
            "AND EXISTS(SELECT 1 FROM sales_entry h WHERE h.organization_id=e.organization_id "
            "AND h.branch_id=e.branch_id AND h.member_id=l.member_id AND h.action='purchase' "
            "AND h.ts<:first AND h.amount>h.refunded "
            "GROUP BY h.member_id HAVING max(h.ts)<=:first-7776000)"
        )
    extra = "\n      ".join(filters)
    # Batch at most 512 receipts per SQLite/Python handoff so temporary
    # decoded rows stay in gen-0 while keeping exact arbitrary-precision sums.
    projection = (
        "json_group_array(json_array(l.member_id,e.amount-e.refunded))"
        if spend_only
        else "l.member_id,e.day,e.amount-e.refunded,e.ts,e.seq"
    )
    rows = loyalty.conn.execute(
        f"""
    SELECT {projection}
    FROM sales_entry e INDEXED BY sales_log {joins}
    CROSS JOIN loyalty_link l INDEXED BY sales_segment ON l.organization_id=e.organization_id AND l.branch_id=e.branch_id
      AND l.member_id={"v" if referral else "e"}.member_id
    JOIN loyalty_member m ON m.id=l.member_id
    JOIN customer c ON c.id=l.customer_id
    WHERE e.organization_id=:org AND e.branch_id=:branch AND e.currency=:currency
      AND e.action='purchase' AND e.amount>e.refunded AND e.ts>=:start AND e.ts<:stop
      AND l.segmentation=1 AND c.active=1 AND m.active=1
      {extra}
    {"GROUP BY e.seq/512" if spend_only else "ORDER BY l.member_id,e.day,e.ts"}""",
        params,
    )
    result: dict[str, int] = {}
    if spend_only:
        for (batch,) in rows:
            for member, net in json.loads(batch):
                result[member] = result.get(member, 0) + net
        return result
    for member, group in groupby(rows, lambda row: row[0]):
        tickets = list(group)
        count = len(tickets)
        spend = sum(row[2] for row in tickets)
        days = sorted({date.fromisoformat(row[1]).toordinal() for row in tickets})
        longest = current = previous = 0
        for day in days:
            current = current + 1 if day == previous + 1 else 1
            longest = max(current, longest)
            previous = day
        if r.metric == "average" and count < r.sample:
            continue
        if observed is not None:
            if ledger is not None:
                ledger.extend((ticket[4], ticket[3]) for ticket in tickets)
            observed["tickets"] = observed.get("tickets", 0) + count
            observed["net"] = observed.get("net", 0) + spend
        result[member] = dict(
            spend=spend,
            days=len(days),
            frequency=count,
            average=spend // count,
            streak=longest,
            referrals=count,
        )[r.metric]
    return result


def allocate(
    r: Rules,
    values: dict[str, int],
    stock: dict[str, int],
    eligible: dict[str, set[str]] | None = None,
) -> Row:
    """Skip an entire tied block on shortage and stop that prize tier."""
    order = sorted(values, key=lambda m: (-values[m], m))
    ranks: dict[str, int] = {}
    for i, m in enumerate(order):
        ranks[m] = (
            i + 1 if not i or values[order[i - 1]] != values[m] else ranks[order[i - 1]]
        )
    remaining = r.budget
    awards: dict[str, list[int]] = {}
    conflicts = []
    total = sum(values.values())
    for slot, p in enumerate(r.prizes):
        for value, group in groupby(order, values.__getitem__):
            block = [
                m
                for m in group
                if len(awards.get(m, [])) < r.cap
                and (
                    eligible is None
                    or p.reward not in eligible
                    or m in eligible[p.reward]
                )
            ]
            if not block:
                continue
            rank = ranks[block[0]]
            if not dict(
                place=rank == p.threshold,
                top=rank <= p.threshold,
                goal=value >= p.threshold,
                community=total >= p.threshold,
            )[p.kind]:
                continue
            n = len(block)
            if n > stock[p.reward] or n * p.cost > remaining:
                conflicts.append(dict(slot=slot, rank=rank, size=n))
                break
            remaining -= n * p.cost
            stock[p.reward] -= n
            for m in block:
                awards.setdefault(m, []).append(slot)
    return dict(
        scores=values,
        ranks=ranks,
        awards=awards,
        remaining=remaining,
        conflicts=conflicts,
        stock=stock,
    )
