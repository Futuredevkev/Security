"""Pure calculations for the synthetic staff rehearsal."""

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from .models import Identifier, Input, Name
from .order_rules import Sku, allocate, require
from .sales_inputs import Credit, Money, Positive
from .service import Refusal
from .store import Row

Feature = Literal[
    "hours", "ranking", "challenge", "catalog", "commission", "group", "recognition"
]


class Benefit(Input):
    """Stock and point cost are exclusive to this period."""

    code: Sku
    kind: Literal["voucher", "product", "discount", "experience", "other"]
    price: Positive
    stock: int = Field(ge=1, le=1000)
    limit: int = Field(ge=1, le=100)
    days: int = Field(ge=1, le=365)


class Rules(Input):
    """A single prospective edition per branch and period."""

    name: Name
    start: str = Field(pattern=r"^\d{4}-\d\d-\d\d$")
    cycle: Literal["daily", "weekly", "monthly"]
    features: list[Feature] = Field(min_length=1, max_length=7)
    members: list[Identifier] = Field(min_length=1, max_length=50)
    target: Positive = 100000
    points: Positive = 10
    rate: int = Field(default=0, ge=0, le=10000)
    threshold: Money = 0
    upper: int = Field(default=0, ge=0, le=10000)
    category: list[Sku] = Field(default_factory=list, max_length=50)
    fixed: Money = 0
    group_target: Positive = 100000
    bonus: Money = 0
    stack: bool = False
    cap: Money = 0
    budget: Money = 0
    catalog: list[Benefit] = Field(default_factory=list, max_length=12)

    def preview(self, zone: str) -> Row:
        """Resolve local calendar edges and reserve maximum exposure."""
        try:
            start = datetime.strptime(self.start, "%Y-%m-%d").replace(
                tzinfo=ZoneInfo(zone)
            )
        except ValueError as error:
            raise Refusal(409, "conflict") from error
        require(2000 <= start.year <= 2100)
        end = start + timedelta(days=1 if self.cycle == "daily" else 7)
        if self.cycle == "monthly":
            require(start.day == 1)
            end = (start + timedelta(days=32)).replace(day=1)
        enabled = set(self.features)
        require(len(enabled) == len(self.features))
        require(not self.category or "commission" in enabled)
        require(len(set(self.members)) == len(self.members))
        require("ranking" not in enabled or "hours" in enabled)
        require(
            not enabled.intersection({"catalog", "recognition"})
            or "challenge" in enabled
        )
        require(
            bool(self.catalog) == ("catalog" in enabled)
            and len({b.code for b in self.catalog}) == len(self.catalog)
        )
        require(
            bool(self.rate or self.fixed or self.upper) == ("commission" in enabled)
        )
        require(self.threshold or not self.upper)
        require(not self.bonus or "group" in enabled)
        require(not self.bonus or "commission" not in enabled or self.stack)
        reserve = self.cap * len(self.members) + self.bonus
        require(reserve <= self.budget and (self.cap > 0) == ("commission" in enabled))
        return dict(
            start=int(start.timestamp()),
            end=int(end.timestamp()),
            reserve=reserve,
            sample=self.fee(100000),
        )

    def fee(self, amount: int) -> int:
        """Round once at the ticket level before allocating the cents."""
        excess = max(0, amount - self.threshold) if self.threshold else 0
        return ((amount - excess) * self.rate + excess * self.upper + 5000) // 10000


def calculate(r: Rules, state: Row, sales: list[Row]) -> Row:
    """Reconcile each receipt once, keeping unknown bases unresolved."""
    people: dict[str, Row] = {
        u: dict(net=0, tickets=0, lines=[], amount=0, days=set(), minutes=0)
        for u in r.members
    }
    total = 0
    pending = []
    signals = []
    recent: dict[str, int] = {}
    conflicts = set(r.members)
    for sale in sales:
        proof = sale["evidence"]
        c = Credit.model_validate(proof["credit"])
        if c.mode == "none":
            continue
        conflicts.update(
            filter(
                None, [sale["actor_id"], proof.get("creator"), proof.get("approver")]
            )
        )
        net = sale["amount"] - sale["refunded"]
        known = c.shares.keys() & people.keys()
        if not known and c.mode not in ("pending", "collective"):
            continue
        reasons = []
        if proof.get("approver"):
            reasons.append("correction")
        if "settled" in proof["responses"].values():
            reasons.append("settled")
        if proof.get("reason") in ("self_purchase", "duplicate"):
            reasons.append(proof["reason"])
        if sale["refunded"] * 2 >= sale["amount"]:
            reasons.append("return")
        if sale["actor_id"] in c.shares:
            reasons.append("interest")
        if any(0 <= sale["ts"] - recent.get(u, -1000) <= 120 for u in known):
            reasons.append("split")
        for u in known:
            recent[u] = sale["ts"]
        if reasons:
            signals.append(
                dict(
                    id=sale["id"],
                    version=sale["version"],
                    refund=sale["refunded"],
                    reasons=reasons,
                )
            )
        unresolved = c.mode == "pending" or any(
            proof["responses"].get(u) not in ("accept", "settled") for u in c.shares
        )
        base: int | None = net
        if r.category and net and known:
            if sale["refunded"] or not sale["items"]:
                base = None
            else:
                base = sum(i["amount"] for i in sale["items"] if i["sku"] in r.category)
        if unresolved or base is None:
            pending.append(sale["id"])
        parts = allocate(net, c)
        fees = allocate(r.fee(base or 0), c)
        if not unresolved:
            total += net if c.mode == "collective" else sum(parts[u] for u in known)
        for u in known:
            p = people[u]
            line = dict(
                id=sale["id"],
                version=sale["version"],
                net=parts[u],
                bp=c.shares[u],
                refund=sale["refunded"],
                base=base,
                fee=None if unresolved or base is None else fees[u],
                ts=sale["ts"],
            )
            p["lines"].append(line)
            if unresolved:
                continue
            p["net"] += parts[u]
            p["amount"] += fees[u]
            if parts[u]:
                p["days"].add(sale["day"])
                p["tickets"] += 1
    joined = sorted(u for u in people if state["choices"].get(u) == "join")
    earned = total >= r.group_target and "group" in r.features
    group_members = sorted(
        u for u in people if state.get("group_choices", {}).get(u) == "enroll"
    )
    cohorts: dict[tuple[str, str], list[str]] = defaultdict(list)
    for u, p in people.items():
        p["days"] = len(p["days"])
        p["goal"] = p["net"] // r.target
        p["progress"] = min(10000, p["net"] * 10000 // r.target)
        p["individual"] = min(r.cap, p["amount"] + (r.fixed if p["goal"] else 0))
        p["group"] = 0
        if earned and u in group_members:
            p["group"] = r.bonus // len(group_members) + int(
                group_members.index(u) < r.bonus % len(group_members)
            )
        p["incomplete"] = any(line["fee"] is None for line in p["lines"])
        p["amount"] = p["individual"] + p["group"]
        p["stars"] = int(bool(p["goal"]) and u in joined and "challenge" in r.features)
        p["points"] = p["stars"] * r.points
        p["level"] = min(5, p["goal"]) if p["stars"] else 0
        spans = [s for s in state["shifts"].values() if s["worker"] == u]
        if not spans or not all(s["validated"] for s in spans):
            continue
        p["minutes"] = sum((s["end"] - s["start"]) // 60 - s["rest"] for s in spans)
        keys = {(s["task"], s["opportunity"]) for s in spans}
        covered = all(
            any(s["start"] <= line["ts"] < s["end"] for s in spans)
            for line in p["lines"]
        )
        if (
            covered
            and len(keys) == 1
            and u in joined
            and p["minutes"] >= 60
            and p["tickets"] >= 3
            and "ranking" in r.features
            and not pending
        ):
            cohorts[keys.pop()].append(u)
    for group in cohorts.values():
        if len(group) < 3:
            continue
        for u in group:
            p = people[u]
            p["size"] = len(group)
            p["hourly"] = p["net"] * 60 // p["minutes"]
            p["ranks"] = {
                k: 1 + sum(people[v][k] > p[k] for v in group)
                for k in ("net", "goal", "tickets", "days", "progress")
            }
    return dict(
        people=people,
        group_progress=min(10000, total * 10000 // r.group_target)
        if "group" in r.features
        else None,
        signals=signals,
        total=total,
        pending=pending,
        conflicts=sorted(conflicts),
        spent=sum(p["amount"] for p in people.values()),
    )
