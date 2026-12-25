"""Branch-scoped loyalty commands inside the caller's commercial transaction."""

import json
import sqlite3
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from .loyalty_rules import Program, evaluate
from .models import Settings
from .service import Refusal
from .store import Row

_SCOPE = "organization_id=? AND branch_id=?"
_NEVER = 2**63 - 1
_DAY = 86400


def _require(condition: object, code: str = "conflict") -> None:
    if not condition:
        raise Refusal(409, code)


class Loyalty:
    """Apply all account changes under the caller's authenticated writer lock."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        org: str,
        branch: str,
        actor: str | None,
        now: int,
        operation: str,
        *,
        settings: Settings | None = None,
        actor_role: str | None = None,
    ):
        self.conn = conn
        self.scope = (org, branch)
        self.actor = actor
        self.now = now
        self.op = operation
        self.settings = settings
        self.actor_role = actor_role
        self._load()

    def _load(self) -> None:
        org, branch = self.scope
        host = self.conn.execute(
            f"SELECT host_branch_id FROM loyalty_scope WHERE {_SCOPE}", self.scope
        ).fetchone()
        self.host = (org, host[0] if host else branch)
        self.latest = self.conn.execute(
            f"SELECT * FROM loyalty_program WHERE {_SCOPE} ORDER BY version DESC LIMIT 1",
            self.host,
        ).fetchone()
        self.latest_version = int(self.latest["version"]) if self.latest else 0
        row = self.conn.execute(
            f"SELECT * FROM loyalty_program WHERE {_SCOPE} AND draft=0 AND start<=? ORDER BY version DESC LIMIT 1",
            (*self.host, self.now),
        ).fetchone()
        self.config = Program.model_validate_json(row["config"]) if row else Program()
        self.version = int(row["version"]) if row else 0
        defaults = self.conn.execute(
            "SELECT currency,timezone FROM organizations WHERE id=?", (org,)
        ).fetchone()
        if not defaults:
            raise Refusal(404, "not_found")
        self.current = defaults["currency"]
        self.currency = self.latest["currency"] if self.latest else self.current
        self.zone = self.latest["timezone"] if self.latest else defaults["timezone"]

    @property
    def held(self) -> bool:
        """Read the last host decision for the entire shared program."""
        last = self.conn.execute(
            f"SELECT enabled FROM loyalty_hold WHERE {_SCOPE} ORDER BY seq DESC LIMIT 1",
            self.host,
        ).fetchone()
        return bool(last and last[0])

    def hold(self, enabled: bool) -> Row:
        """Suspend spending while preserving accrual and corrective accounting."""
        _require(self.version and self.scope == self.host and self.held != enabled)
        self.conn.execute(
            """INSERT INTO loyalty_hold(organization_id,branch_id,enabled,actor_id,ts,operation_id)
           VALUES(?,?,?,?,?,?)""",
            (*self.host, enabled, self.actor, self.now, self.op),
        )
        self.conn.execute(
            """DELETE FROM portal_code WHERE organization_id=?
            AND purpose IN ('authorize','physical') AND branch_id IN
            (SELECT branch_id FROM loyalty_scope WHERE organization_id=? AND host_branch_id=?)""",
            (self.scope[0], *self.host),
        )
        return dict(held=enabled)

    def program(self) -> Row:
        """Return the current version or an unpublished default for editing."""
        claimed = self._claimed(self.config)
        stock_remaining = {
            r.id: max(0, r.stock - claimed.get(r.id, 0)) for r in self.config.rewards
        }
        return dict(
            version=self.version,
            config=self.config.model_dump(),
            latest_version=self.latest_version,
            latest_config=json.loads(self.latest["config"])
            if self.latest
            else self.config.model_dump(),
            start=self.latest["start"] if self.latest else 0,
            draft=bool(self.latest and self.latest["draft"]),
            currency=self.currency,
            timezone=self.zone,
            host_branch_id=self.host[1],
            held=self.held,
            stock_remaining=stock_remaining,
        )

    def publish(
        self, version: int, config: Program, start: int = 0, draft: bool = False
    ) -> Row:
        """Append a validated program without resetting total reward stock."""
        _require(
            self.host == self.scope and self.latest_version == version, "stale_version"
        )
        _require(self.currency == self.current)
        for p in config.promotions:
            if p.branch_id and p.branch_id != self.host[1]:
                _require(
                    self.conn.execute(
                        f"SELECT 1 FROM loyalty_scope WHERE {_SCOPE} AND host_branch_id=?",
                        (self.scope[0], p.branch_id, self.host[1]),
                    ).fetchone()
                )
        if not version:
            self.conn.execute(
                "INSERT INTO loyalty_scope VALUES(?,?,?)", (*self.scope, self.host[1])
            )
        inventory = self._claimed(config)
        _require(all(r.stock >= inventory.get(r.id, 0) for r in config.rewards))
        self.conn.execute(
            "INSERT INTO loyalty_program VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                *self.scope,
                version + 1,
                self.currency,
                self.zone,
                config.model_dump_json(),
                start or self.now,
                draft,
                self.actor,
                self.now,
                self.op,
            ),
        )
        self._load()
        return self.program()

    def share(self, host_branch_id: str) -> Row:
        """Opt a fresh branch into an existing program of the same business."""
        _require(not self.latest_version and host_branch_id != self.scope[1])
        _require(
            self.conn.execute(
                """SELECT 1 FROM branches b JOIN branches h
            ON b.organization_id=h.organization_id AND b.business_id=h.business_id
            JOIN loyalty_program p ON p.organization_id=h.organization_id AND p.branch_id=h.id
            WHERE b.organization_id=? AND b.id=? AND h.id=? AND p.draft=0 AND p.start<=? LIMIT 1""",
                (*self.scope, host_branch_id, self.now),
            ).fetchone()
        )
        self.conn.execute(
            "INSERT INTO loyalty_scope VALUES(?,?,?)", (*self.scope, host_branch_id)
        )
        self._load()
        return self.program()

    def simulate(
        self, config: Program, amount: int, tier: str | None = None, ordinal: int = 1
    ) -> Row:
        """Preview a synthetic sale without committing an award."""
        return evaluate(
            config, amount, self.now, self.zone, self.scope[1], tier, ordinal
        )

    def _member(self, customer_id: str, branch: str | None = None) -> Row:
        row = self.conn.execute(
            """SELECT m.*,l.segmentation,l.birthday_month FROM loyalty_link l
            JOIN loyalty_member m ON m.id=l.member_id
            WHERE l.organization_id=? AND l.branch_id=? AND l.customer_id=? AND l.host_branch_id=?
            AND m.active=1 AND NOT EXISTS(SELECT 1 FROM portal_request p WHERE p.customer_id=l.customer_id)""",
            (self.scope[0], branch or self.scope[1], customer_id, self.host[1]),
        ).fetchone()
        return dict(row) if row else {}

    def _required(self, customer_id: str) -> Row:
        member = self._member(customer_id)
        if not member:
            raise Refusal(404, "not_found")
        return member

    def _consent(self, member_id: str, action: str, segmentation: bool) -> None:
        self.conn.execute(
            """INSERT INTO loyalty_consent
            (organization_id,branch_id,host_branch_id,member_id,ts,actor_id,action,segmentation,operation_id)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                *self.scope,
                self.host[1],
                member_id,
                self.now,
                self.actor,
                action,
                segmentation,
                self.op,
            ),
        )

    def _attach(
        self, customer_id: str, member_id: str, segmentation: bool, action: str
    ) -> Row:
        _require(
            self.version
            and self.conn.execute(
                f"""SELECT 1 FROM customer WHERE {_SCOPE} AND id=? AND active=1
            AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=customer.id)""",
                (*self.scope, customer_id),
            ).fetchone()
        )
        result = self.conn.execute(
            """INSERT INTO loyalty_link VALUES(?,?,?,?,NULL,?,?) ON CONFLICT DO NOTHING""",
            (*self.scope, self.host[1], customer_id, member_id, segmentation),
        )
        _require(result.rowcount)
        self._consent(member_id, action, segmentation)
        return self.account(customer_id)

    def join(
        self,
        customer_id: str,
        referrer_id: str | None = None,
        segmentation: bool = False,
    ) -> Row:
        """Create a new membership only after positive enrollment."""
        _require(self.version and customer_id != referrer_id)
        referrer = self._required(referrer_id)["id"] if referrer_id else None
        member_id = uuid4().hex
        self.conn.execute(
            "INSERT INTO loyalty_member(organization_id,branch_id,id,referrer_id) VALUES(?,?,?,?)",
            (*self.host, member_id, referrer),
        )
        return self._attach(customer_id, member_id, segmentation, "join")

    def link_preview(self, host_branch_id: str, host_customer_id: str) -> Row:
        """Preview non-PII host alias and branch name before confirming a link."""
        _require(self.version and host_branch_id != self.scope[1])
        host = self._member(host_customer_id, host_branch_id)
        if not host:
            raise Refusal(404, "not_found")
        row = self.conn.execute(
            """SELECT c.name AS host_alias, b.name AS host_branch_name
            FROM customer c
            JOIN branches b ON b.organization_id=c.organization_id AND b.id=c.branch_id
            WHERE c.organization_id=? AND c.branch_id=? AND c.id=? AND c.active=1""",
            (self.scope[0], host_branch_id, host_customer_id),
        ).fetchone()
        if not row:
            raise Refusal(404, "not_found")
        blocked_closed = bool(
            self.conn.execute(
                f"""SELECT 1 FROM loyalty_consent WHERE {_SCOPE}
                AND host_branch_id=? AND member_id=? AND action='close' LIMIT 1""",
                (*self.scope, self.host[1], host["id"]),
            ).fetchone()
        )
        return dict(
            host_branch_id=host_branch_id,
            host_branch_name=row["host_branch_name"],
            host_customer_id=host_customer_id,
            host_alias=row["host_alias"],
            tier=host["tier"],
            blocked_closed=blocked_closed,
        )

    def _can_unlink(self, customer_id: str, member_id: str) -> bool:
        """Allow unlinking only a cross-branch link with zero local economic activity."""
        has_other_link = self.conn.execute(
            "SELECT 1 FROM loyalty_link WHERE member_id=? AND customer_id<>? LIMIT 1",
            (member_id, customer_id),
        ).fetchone()
        if not has_other_link:
            return False
        latest_link_event = self.conn.execute(
            f"""SELECT action FROM loyalty_consent
            WHERE {_SCOPE} AND host_branch_id=? AND member_id=?
            AND action IN ('join','link','unlink')
            ORDER BY seq DESC LIMIT 1""",
            (*self.scope, self.host[1], member_id),
        ).fetchone()
        if not latest_link_event or latest_link_event[0] != "link":
            return False
        for query, params in (
            (
                f"SELECT 1 FROM loyalty_purchase WHERE {_SCOPE} AND member_id=? LIMIT 1",
                (*self.scope, member_id),
            ),
            (
                f"SELECT 1 FROM loyalty_redemption WHERE {_SCOPE} AND member_id=? LIMIT 1",
                (*self.scope, member_id),
            ),
            (
                f"SELECT 1 FROM loyalty_movement WHERE {_SCOPE} AND member_id=? LIMIT 1",
                (*self.scope, member_id),
            ),
            (
                f"SELECT 1 FROM sales_entry WHERE {_SCOPE} AND member_id=? LIMIT 1",
                (*self.scope, member_id),
            ),
            (
                """SELECT 1 FROM campaign_award a
                JOIN campaign c ON c.id=a.campaign
                WHERE c.org=? AND c.branch=? AND a.member=? LIMIT 1""",
                (*self.scope, member_id),
            ),
        ):
            if self.conn.execute(query, params).fetchone():
                return False
        return True

    def unlink(self, customer_id: str) -> Row:
        """Detach a mistaken cross-branch link while preserving the host membership."""
        row = self.conn.execute(
            f"SELECT member_id FROM loyalty_link WHERE {_SCOPE} AND customer_id=?",
            (*self.scope, customer_id),
        ).fetchone()
        if not row:
            raise Refusal(404, "not_found")
        member_id = str(row["member_id"])
        _require(self._can_unlink(customer_id, member_id))
        # Record immutable consent before removing the link so subject history indexes it.
        self._consent(member_id, "unlink", False)
        self.conn.execute(
            f"DELETE FROM loyalty_link WHERE {_SCOPE} AND customer_id=?",
            (*self.scope, customer_id),
        )
        return dict(unlinked=True)

    def link(
        self,
        customer_id: str,
        host_branch_id: str,
        host_customer_id: str,
        segmentation: bool = False,
    ) -> Row:
        """Bind an independently verified identity without merging balances."""
        _require(host_branch_id != self.scope[1])
        host = self._member(host_customer_id, host_branch_id)
        _require(host)
        # A surviving shared balance must never reopen a closed branch history.
        _require(
            not self.conn.execute(
                f"""SELECT 1 FROM loyalty_consent WHERE {_SCOPE}
                AND host_branch_id=? AND member_id=? AND action='close' LIMIT 1""",
                (*self.scope, self.host[1], host["id"]),
            ).fetchone()
        )
        return self._attach(customer_id, host["id"], segmentation, "link")

    def segment(self, customer_id: str, segmentation: bool) -> Row:
        """Record separate branch-level segmentation consent."""
        member = self._required(customer_id)
        self.conn.execute(
            f"UPDATE loyalty_link SET segmentation=? WHERE {_SCOPE} AND customer_id=?",
            (segmentation, *self.scope, customer_id),
        )
        self.conn.execute(
            "UPDATE loyalty_member SET version=version+1 WHERE id=?", (member["id"],)
        )
        self._consent(member["id"], "segment", segmentation)
        return dict(segmentation=segmentation)

    def birthday(self, customer_id: str, month: int | None) -> Row:
        """Store only a voluntary month on the erasable branch identity."""
        member = self._required(customer_id)
        _require(month is None or 1 <= month <= 12)
        self.conn.execute(
            f"UPDATE loyalty_link SET birthday_month=? WHERE {_SCOPE} AND customer_id=?",
            (month, *self.scope, customer_id),
        )
        self.conn.execute(
            "UPDATE loyalty_member SET version=version+1 WHERE id=?", (member["id"],)
        )
        self._consent(
            member["id"],
            "birthday" if month else "birthday_off",
            bool(member["segmentation"]),
        )
        return dict(birthday_month=month)

    def close(self, customer_id: str) -> Row:
        """Forget the identity link while preserving corrective economics."""
        row = self.conn.execute(
            f"SELECT member_id FROM loyalty_link WHERE {_SCOPE} AND customer_id=?",
            (*self.scope, customer_id),
        ).fetchone()
        if row:
            self._consent(row[0], "close", False)
            self.conn.execute(
                f"DELETE FROM loyalty_link WHERE {_SCOPE} AND customer_id=?",
                (*self.scope, customer_id),
            )
        return dict(active=False)

    def evaluate_tier(self, m: Row) -> str | None:
        """Evaluate rolling spend without posting a tier change during simulation."""
        tier = None
        m["next_tier"] = None
        for t in sorted(self.config.tiers, key=lambda t: -t.min_spend):
            spent = m["spend"]
            if t.days:
                spent = self.conn.execute(
                    """SELECT coalesce(sum(amount-returned),0) FROM loyalty_purchase
                    WHERE member_id=? AND ts>?""",
                    (
                        m["id"],
                        self.now
                        - (t.days + (t.grace_days if m["tier"] == t.name else 0))
                        * _DAY,
                    ),
                ).fetchone()[0]
            if spent >= t.min_spend:
                tier = t.name
                break
            m["next_tier"] = dict(
                name=t.name, remaining=t.min_spend - spent, days=t.days
            )
        return tier

    def _tier(self, m: Row) -> None:
        tier = self.evaluate_tier(m)
        if tier != m["tier"]:
            self.conn.execute(
                "INSERT INTO loyalty_tier(member_id,ts,version,tier,operation_id) VALUES(?,?,?,?,?)",
                (m["id"], self.now, self.version, tier, self.op),
            )
            self.conn.execute(
                "UPDATE loyalty_member SET tier=?,version=version+1 WHERE id=?",
                (tier, m["id"]),
            )
            m["tier"] = tier
            m["version"] += 1

    def _expiry(self) -> int:
        return (
            self.now + self.config.expiry_days * _DAY
            if self.config.expiry_days
            else _NEVER
        )

    def _post(
        self,
        m: Row,
        kind: str,
        points: int,
        source: str,
        detail: Row,
        *,
        expires: int | None = None,
        preferred: int | None = None,
        version: int | None = None,
    ) -> int:
        if points > 0:
            detail["expires"] = expires or self._expiry()
        cursor = self.conn.execute(
            """INSERT INTO loyalty_movement
            (organization_id,branch_id,host_branch_id,member_id,operation_id,kind,points,ts,actor_id,source_id,version,detail,local_seq)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,(SELECT coalesce(max(local_seq),0)+1 FROM loyalty_movement WHERE member_id=? AND branch_id=?))""",
            (
                *self.scope,
                self.host[1],
                m["id"],
                self.op,
                kind,
                points,
                self.now,
                self.actor,
                source,
                version or self.version,
                json.dumps(detail, separators=(",", ":")),
                m["id"],
                self.scope[1],
            ),
        )
        seq = int(cursor.lastrowid or 0)
        # Consume a returned award first, then the earliest unused lots.
        if points < 0 and kind != "expiry":
            needed = min(-points, max(0, m["balance"]))
            while needed:
                if preferred is not None:
                    lot = self.conn.execute(
                        "SELECT * FROM loyalty_lot WHERE member_id=? AND seq=? AND remaining>0",
                        (m["id"], preferred),
                    ).fetchone()
                    preferred = None
                    if not lot:
                        continue
                else:
                    # Avoid sorting every remaining lot again for each allocation.
                    lot = self.conn.execute(
                        """SELECT seq,remaining FROM loyalty_lot INDEXED BY loyalty_first_expiry
                        WHERE member_id=? AND remaining>0 ORDER BY expires,seq LIMIT 1""",
                        (m["id"],),
                    ).fetchone()
                _require(lot)
                used = min(needed, lot["remaining"])
                self.conn.execute(
                    "UPDATE loyalty_lot SET remaining=remaining-? WHERE seq=?",
                    (used, lot["seq"]),
                )
                self.conn.execute(
                    "INSERT INTO loyalty_allocation VALUES(?,?,?)",
                    (seq, lot["seq"], used),
                )
                needed -= used
        if points > 0 and kind == "reversal":
            self.conn.execute(
                "UPDATE loyalty_lot SET remaining=remaining+? WHERE seq=? AND member_id=?",
                (max(0, points + min(0, m["balance"])), detail["lot"], m["id"]),
            )
        elif points > 0:
            self.conn.execute(
                "INSERT INTO loyalty_lot(seq,member_id,remaining,expires) VALUES(?,?,?,?)",
                (
                    seq,
                    m["id"],
                    max(0, points + min(0, m["balance"])),
                    detail["expires"],
                ),
            )
        self.conn.execute(
            "UPDATE loyalty_member SET balance=balance+?,version=version+1 WHERE id=?",
            (points, m["id"]),
        )
        m["balance"] += points
        m["version"] += 1
        return seq

    def _refresh(self, m: Row) -> None:
        # Keep one immutable entry per lot but update the member only once.
        due = (m["id"], self.now)
        count, points = self.conn.execute(
            """SELECT count(*),sum(remaining) FROM loyalty_lot INDEXED BY loyalty_first_expiry
            WHERE member_id=? AND remaining>0 AND expires<=?""",
            due,
        ).fetchone()
        if count:
            last = self.conn.execute(
                """SELECT coalesce(max(local_seq),0) FROM loyalty_movement
                WHERE member_id=? AND branch_id=?""",
                (m["id"], self.scope[1]),
            ).fetchone()[0]
            self.conn.execute(
                """INSERT INTO loyalty_movement
                (organization_id,branch_id,host_branch_id,member_id,operation_id,
                 kind,points,ts,actor_id,source_id,version,detail,local_seq)
                SELECT ?,?,?,member_id,?,'expiry',-remaining,?,?,CAST(seq AS TEXT),?,
                       json_object('expires',expires),?+row_number() OVER (ORDER BY expires,seq)
                FROM loyalty_lot INDEXED BY loyalty_first_expiry
                WHERE member_id=? AND remaining>0 AND expires<=?
                ORDER BY expires,seq""",
                (
                    *self.scope,
                    self.host[1],
                    self.op,
                    self.now,
                    self.actor,
                    self.version,
                    last,
                    *due,
                ),
            )
            self.conn.execute(
                """UPDATE loyalty_lot SET expired=remaining,remaining=0
                WHERE member_id=? AND remaining>0 AND expires<=?""",
                due,
            )
            self.conn.execute(
                "UPDATE loyalty_member SET balance=balance-?,version=version+? WHERE id=?",
                (points, count, m["id"]),
            )
            m["balance"] -= points
            m["version"] += count
        self._tier(m)

    def _claimed(self, config: Program) -> dict[str, int]:
        if not config.rewards:
            return {}
        marks = ",".join("?" for _ in config.rewards)
        return dict(
            self.conn.execute(
                f"SELECT reward_id,claimed FROM loyalty_inventory WHERE {_SCOPE} AND reward_id IN ({marks})",
                (*self.host, *(r.id for r in config.rewards)),
            ).fetchall()
        )

    def account(self, customer_id: str, before: int | None = None) -> Row:
        """Read a bounded view of the enrolled account after expiry."""
        m = self._member(customer_id)
        if not m:
            return {}
        self._refresh(m)
        local = self.conn.execute(
            f"SELECT spend,purchases FROM loyalty_branch_totals WHERE {_SCOPE} AND member_id=?",
            (*self.scope, m["id"]),
        ).fetchone()
        movements = [
            dict(row)
            for row in self.conn.execute(
                """SELECT local_seq AS seq,kind,points,ts FROM loyalty_movement
            WHERE member_id=? AND branch_id=? AND local_seq<? ORDER BY local_seq DESC LIMIT 51""",
                (m["id"], self.scope[1], before or _NEVER),
            )
        ]
        coupons = [
            dict(row)
            for row in self.conn.execute(
                """SELECT coupon_id AS id,reward_id,name,expires FROM loyalty_redemption
            WHERE member_id=? AND branch_id=? AND expires>? AND used IS NULL AND reversed IS NULL ORDER BY expires LIMIT 50""",
                (m["id"], self.scope[1], self.now),
            )
        ]
        held = self.held
        claimed = self._claimed(self.config)
        deadline = self.conn.execute(
            """SELECT expires,sum(remaining) AS points FROM loyalty_lot
            WHERE member_id=? AND remaining>0 AND expires<?
            GROUP BY expires ORDER BY expires LIMIT 1""",
            (m["id"], _NEVER),
        ).fetchone()
        return dict(
            member_id=m["id"],
            next_expiry=dict(deadline) if deadline else None,
            next_tier=m["next_tier"] if self.actor is None else None,
            active=True,
            balance=m["balance"],
            held=held,
            pending=max(m["balance"], 0) if held else 0,
            available=0 if held else max(m["balance"], 0),
            debt=max(-m["balance"], 0),
            tier=m["tier"],
            spend=local[0] if local else 0,
            purchases=local[1] if local else 0,
            version=m["version"],
            movements=movements[:50],
            next=movements[49]["seq"] if len(movements) > 50 else None,
            coupons=coupons,
            rewards=[
                dict(r.model_dump(), stock=max(0, r.stock - claimed.get(r.id, 0)))
                for r in self.config.rewards
                if r.tier in (None, m["tier"])
            ],
            program_version=self.version,
            birthday_month=m["birthday_month"] if self.actor is None else None,
            segmentation=bool(m["segmentation"]),
            can_unlink=(
                self._can_unlink(customer_id, m["id"])
                if self.actor is not None
                else False
            ),
        )

    def preview(
        self, customer_id: str, amount: int, skus: list[str] | None = None
    ) -> Row:
        """Preview earning under current terms without changing purchase counters."""
        m = self._member(customer_id)
        if not m:
            return dict(
                points=0,
                member_id=None,
                version=0,
                program_version=self.version,
                held=self.held,
            )
        _require(self.current == self.currency)
        self._refresh(m)
        local = datetime.fromtimestamp(self.now, ZoneInfo(self.zone))
        last = self.conn.execute(
            "SELECT ts FROM loyalty_purchase WHERE member_id=? AND returned<amount ORDER BY ts DESC LIMIT 1",
            (m["id"],),
        ).fetchone()
        cap = self.config.limit
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        for limit, start in (
            (self.config.daily_limit, midnight),
            (self.config.monthly_limit, midnight.replace(day=1)),
        ):
            if limit:
                issued = self.conn.execute(
                    "SELECT coalesce(sum(points),0) FROM loyalty_movement WHERE member_id=? AND kind='purchase' AND ts>=?",
                    (m["id"], int(start.timestamp())),
                ).fetchone()[0]
                cap = min(cap, max(0, limit - issued))
        award = evaluate(
            self.config,
            amount,
            self.now,
            self.zone,
            self.scope[1],
            m["tier"],
            m["purchases"] + 1,
            birthday=m["birthday_month"] == local.month,
            inactive_days=max(0, (self.now - last[0]) // _DAY) if last else 0,
            skus=skus,
            cap=cap,
        )
        return dict(
            **award,
            member_id=m["id"],
            version=m["version"],
            program_version=self.version,
            held=self.held,
        )

    def _by_id(self, member_id: str) -> Row:
        row = self.conn.execute(
            f"SELECT * FROM loyalty_member WHERE {_SCOPE} AND id=?",
            (*self.host, member_id),
        ).fetchone()
        if not row:
            raise Refusal(404, "not_found")
        m = dict(row)
        self._refresh(m)
        return m

    def _totals(self, m: Row, spend: int, count: int) -> None:
        self.conn.execute(
            "UPDATE loyalty_member SET spend=spend+?,purchases=purchases+? WHERE id=?",
            (spend, count, m["id"]),
        )
        m["spend"] += spend
        m["purchases"] += count
        self._tier(m)

    def purchase(
        self, customer_id: str, amount: int, skus: list[str] | None = None
    ) -> Row:
        """Record the original decision and at most one referral per membership."""
        _require(amount > 0)
        preview = self.preview(customer_id, amount, skus)
        if not preview["member_id"]:
            return preview
        m = self._required(customer_id)
        _require(
            not self.conn.execute(
                "SELECT 1 FROM loyalty_purchase WHERE id=?", (self.op,)
            ).fetchone()
        )
        seq = self._post(m, "purchase", preview["points"], self.op, preview["detail"])
        referral = None
        if (
            m["referrer_id"]
            and self.config.referral_points
            and not self.conn.execute(
                "SELECT 1 FROM loyalty_purchase WHERE member_id=? LIMIT 1", (m["id"],)
            ).fetchone()
        ):
            ref = self._by_id(m["referrer_id"])
            if (
                ref["active"]
                and not self.conn.execute(
                    """SELECT 1 FROM loyalty_link l JOIN portal_request p ON p.customer_id=l.customer_id WHERE l.member_id=? LIMIT 1""",
                    (ref["id"],),
                ).fetchone()
            ):
                referral = self._post(
                    ref,
                    "referral",
                    min(self.config.referral_points, self.config.limit),
                    self.op,
                    {},
                )
        self.conn.execute(
            """INSERT INTO loyalty_purchase(id,organization_id,branch_id,host_branch_id,member_id,ts,seq,referral_seq,amount)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                self.op,
                *self.scope,
                self.host[1],
                m["id"],
                self.now,
                seq,
                referral,
                amount,
            ),
        )
        self._totals(m, amount, 1)
        return dict(
            member_id=m["id"],
            points=preview["points"],
            version=m["version"],
            program_version=self.version,
            held=self.held,
        )

    def _expired(self, seq: int) -> int:
        row = self.conn.execute(
            "SELECT expired FROM loyalty_lot WHERE seq=?", (seq,)
        ).fetchone()
        return int(row[0]) if row else 0

    def refund(self, purchase_id: str, cumulative_amount: int) -> Row:
        """Reprice the retained amount using the original policy and event time."""
        p = self.conn.execute(
            f"SELECT * FROM loyalty_purchase WHERE {_SCOPE} AND id=?",
            (*self.scope, purchase_id),
        ).fetchone()
        if not p:
            return dict(points=0, member_id=None)
        _require(p["returned"] < cumulative_amount <= p["amount"])
        m = self._by_id(p["member_id"])
        orig = self.conn.execute(
            """SELECT l.*,p.config FROM loyalty_movement l JOIN loyalty_program p
            ON p.organization_id=l.organization_id AND p.branch_id=l.host_branch_id AND p.version=l.version
            WHERE l.seq=?""",
            (p["seq"],),
        ).fetchone()
        detail = json.loads(orig["detail"])
        retained = p["amount"] - cumulative_amount
        award = evaluate(
            Program.model_validate_json(orig["config"]),
            retained,
            p["ts"],
            self.zone,
            self.scope[1],
            detail["tier"],
            detail["ordinal"],
            permitted=detail["permitted"],
            cap=detail["cap"],
        )
        expired = self._expired(p["seq"])
        debit = max(0, orig["points"] - award["points"] - expired - p["revoked"])
        self._post(
            m,
            "refund",
            -debit,
            purchase_id,
            dict(**award["detail"], expired=expired, returned=cumulative_amount),
            preferred=p["seq"],
            version=orig["version"],
        )
        self.conn.execute(
            "UPDATE loyalty_purchase SET returned=?,revoked=revoked+? WHERE id=?",
            (cumulative_amount, debit, purchase_id),
        )
        self._totals(m, p["returned"] - cumulative_amount, -1 if not retained else 0)
        if not retained and p["referral_seq"]:
            ref = self.conn.execute(
                "SELECT * FROM loyalty_movement WHERE seq=?", (p["referral_seq"],)
            ).fetchone()
            beneficiary = self._by_id(ref["member_id"])
            amount = ref["points"] - self._expired(ref["seq"])
            self._post(
                beneficiary,
                "refund",
                -amount,
                purchase_id,
                dict(referral=True),
                preferred=ref["seq"],
                version=orig["version"],
            )
        return dict(member_id=m["id"], points=-debit)

    def visit(self, customer_id: str, seq: int) -> Row:
        """Grant at most one verified visit incentive per local day."""
        if not self.config.visit_points:
            return dict(points=0)
        m = self._member(customer_id)
        if not m:
            return dict(points=0)
        day = datetime.fromtimestamp(self.now, ZoneInfo(self.zone)).date().isoformat()
        if self.conn.execute(
            "SELECT 1 FROM loyalty_movement WHERE member_id=? AND kind='visit' AND source_id=?",
            (m["id"], day),
        ).fetchone():
            return dict(points=0)
        self._refresh(m)
        points = min(self.config.visit_points, self.config.limit)
        self._post(m, "visit", points, day, dict(seq=seq))
        return dict(points=points)

    def adjust(self, customer_id: str, points: int) -> Row:
        """Apply a nonzero approved correction without spending into debt."""
        m = self._required(customer_id)
        self._refresh(m)
        _require(0 < abs(points) <= 1000000 and (points > 0 or m["balance"] >= -points))
        self._post(m, "adjustment", points, self.op, {})
        return dict(member_id=m["id"], points=points)

    def redeem(self, customer_id: str, reward_id: str, version: int) -> Row:
        """Validate balance, inventory and category at final confirmation."""
        m = self._required(customer_id)
        self._refresh(m)
        _require(not self.held)
        _require(version == m["version"], "stale_version")
        reward = next((r for r in self.config.rewards if r.id == reward_id), None)
        if not reward:
            raise Refusal(404, "not_found")
        _require(
            reward.tier in (None, m["tier"])
            and reward.stock > 0
            and m["balance"] >= reward.cost
        )
        coupon_id = None
        expires = None
        if reward.kind == "coupon":
            _require(
                not self.conn.execute(
                    """SELECT 1 FROM loyalty_redemption WHERE member_id=? AND branch_id=? AND expires>?
                AND used IS NULL AND reversed IS NULL LIMIT 1 OFFSET 49""",
                    (m["id"], self.scope[1], self.now),
                ).fetchone()
            )
            coupon_id = uuid4().hex
            expires = self.now + reward.days * _DAY
        update = self.conn.execute(
            """INSERT INTO loyalty_inventory VALUES(?,?,?,1)
            ON CONFLICT(organization_id,branch_id,reward_id) DO UPDATE SET claimed=claimed+1 WHERE claimed<?""",
            (*self.host, reward.id, reward.stock),
        )
        _require(update.rowcount)
        self.conn.execute(
            """INSERT INTO loyalty_redemption(id,organization_id,branch_id,host_branch_id,member_id,reward_id,name,cost,kind,ts,coupon_id,expires)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                self.op,
                *self.scope,
                self.host[1],
                m["id"],
                reward.id,
                reward.name,
                reward.cost,
                reward.kind,
                self.now,
                coupon_id,
                expires,
            ),
        )
        self._post(m, "redemption", -reward.cost, self.op, dict(reward_id=reward.id))
        return dict(
            member_id=m["id"],
            redemption_id=self.op,
            reward_id=reward.id,
            cost=reward.cost,
            coupon_id=coupon_id,
        )

    def use(self, customer_id: str, coupon_id: str) -> Row:
        """Spend an issued coupon once, including after catalog changes."""
        m = self._required(customer_id)
        _require(not self.held)
        row = self.conn.execute(
            """UPDATE loyalty_redemption SET used=? WHERE member_id=? AND branch_id=? AND coupon_id=?
            AND expires>? AND used IS NULL AND reversed IS NULL RETURNING reward_id,cost""",
            (self.op, m["id"], self.scope[1], coupon_id, self.now),
        ).fetchone()
        _require(row)
        return dict(row, member_id=m["id"])

    def reverse(self, redemption_id: str) -> Row:
        """Restore stock and only the originally unexpired point allocations."""
        r = self.conn.execute(
            f"""UPDATE loyalty_redemption SET reversed=? WHERE {_SCOPE} AND id=?
            AND used IS NULL AND reversed IS NULL RETURNING *""",
            (self.op, *self.scope, redemption_id),
        ).fetchone()
        _require(r)
        m = self._by_id(r["member_id"])
        self.conn.execute(
            f"UPDATE loyalty_inventory SET claimed=claimed-1 WHERE {_SCOPE} AND reward_id=?",
            (*self.host, r["reward_id"]),
        )
        orig = self.conn.execute(
            """SELECT seq,version FROM loyalty_movement WHERE member_id=?
            AND kind='redemption' AND operation_id=?""",
            (m["id"], redemption_id),
        ).fetchone()
        restored = 0
        for seq, used, expiry in self.conn.execute(
            """SELECT a.lot,a.points,l.expires FROM loyalty_allocation a
            JOIN loyalty_lot l ON l.seq=a.lot WHERE a.debit=? ORDER BY a.lot""",
            (orig["seq"],),
        ):
            points = used if expiry > self.now else 0
            self._post(
                m,
                "reversal",
                points,
                f"{redemption_id}:{seq}",
                dict(lot=seq),
                expires=expiry,
                version=orig["version"],
            )
            restored += points
        return dict(member_id=m["id"], points=restored, cost=r["cost"])

    def outstanding(self) -> Row:
        """Measure active liabilities excluding expired but unswept lots."""
        lots = self.conn.execute(
            """SELECT coalesce(sum(l.remaining),0),coalesce(sum(CASE WHEN l.expires<=? THEN l.remaining ELSE 0 END),0)
            FROM loyalty_member m JOIN loyalty_lot l ON l.member_id=m.id WHERE m.organization_id=? AND m.branch_id=? AND m.active=1 AND l.remaining>0 AND l.expires>?""",
            (self.now + 30 * _DAY, *self.host, self.now),
        ).fetchone()
        debt = self.conn.execute(
            f"SELECT coalesce(sum(-balance),0) FROM loyalty_member WHERE {_SCOPE} AND active=1 AND balance<0",
            self.host,
        ).fetchone()[0]
        return dict(available=lots[0], expiring=lots[1], debt=debt)

    def reconcile(self) -> Row:
        """Independently compare member projections and stock with durable facts."""
        mismatches = self.conn.execute(
            f"""SELECT count(*) FROM loyalty_member m WHERE {_SCOPE} AND (
            m.balance!=(SELECT coalesce(sum(points),0) FROM loyalty_movement WHERE member_id=m.id)
            OR max(m.balance,0)!=(SELECT coalesce(sum(remaining),0) FROM loyalty_lot WHERE member_id=m.id)
            OR m.spend!=(SELECT coalesce(sum(amount-returned),0) FROM loyalty_purchase WHERE member_id=m.id)
            OR m.purchases!=(SELECT count(*) FROM loyalty_purchase WHERE member_id=m.id AND returned<amount)
            )""",
            self.host,
        ).fetchone()[0]
        stock = self.conn.execute(
            f"""WITH inventory AS (
            SELECT reward_id,claimed AS n FROM loyalty_inventory WHERE {_SCOPE}
            UNION ALL SELECT reward_id,-count(*) FROM loyalty_redemption
            WHERE organization_id=? AND host_branch_id=? AND reversed IS NULL GROUP BY reward_id
            UNION ALL SELECT a.reward_id,-count(*) FROM campaign_award a JOIN campaign c ON c.id=a.campaign
            WHERE c.org=? AND c.host=? AND a.state!='corrected' GROUP BY a.reward_id)
            SELECT count(*) FROM (SELECT reward_id FROM inventory GROUP BY reward_id HAVING sum(n)!=0)""",
            (*self.host, *self.host, *self.host),
        ).fetchone()[0]
        local = self.conn.execute(
            f"""WITH totals AS (
                SELECT member_id,spend,purchases FROM loyalty_branch_totals WHERE {_SCOPE}
                UNION ALL
                SELECT p.member_id,-sum(p.amount-p.returned),-sum(p.amount>p.returned)
                FROM loyalty_movement m JOIN loyalty_purchase p ON p.id=m.operation_id
                WHERE m.organization_id=? AND m.branch_id=? AND m.kind='purchase'
                GROUP BY p.member_id)
            SELECT count(*) FROM (SELECT member_id FROM totals GROUP BY member_id
                HAVING sum(spend)!=0 OR sum(purchases)!=0)""",
            (*self.scope, *self.scope),
        ).fetchone()[0]
        movements = self.conn.execute(
            """SELECT count(*) FROM loyalty_movement m
            WHERE m.organization_id=? AND m.branch_id=? AND (
             (m.kind='purchase' AND NOT EXISTS(
                SELECT 1 FROM loyalty_purchase p WHERE p.id=m.operation_id
                AND p.member_id=m.member_id AND p.branch_id=m.branch_id AND p.seq=m.seq))
             OR (m.kind='redemption' AND (
                NOT EXISTS(SELECT 1 FROM loyalty_redemption r WHERE r.id=m.operation_id
                  AND r.member_id=m.member_id AND r.branch_id=m.branch_id AND r.cost=-m.points)
                OR -m.points!=(SELECT coalesce(sum(a.points),0) FROM loyalty_allocation a
                  JOIN loyalty_lot l ON l.seq=a.lot WHERE a.debit=m.seq AND l.member_id=m.member_id)))
             OR (m.points>0 AND m.kind!='reversal' AND NOT EXISTS(
                SELECT 1 FROM loyalty_lot l WHERE l.seq=m.seq AND l.member_id=m.member_id
                AND l.remaining+l.expired<=m.points AND l.expires=json_extract(m.detail,'$.expires')))
            )""",
            self.scope,
        ).fetchone()[0]
        return dict(mismatches=mismatches + stock + local + movements)
