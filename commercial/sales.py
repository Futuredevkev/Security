"""Authorized staff commands for cash shifts, purchases and loyalty."""

import json
import time
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import intelligence, orders, portal_access, sales_reports
from . import sales_inputs as s
from .loyalty import Loyalty
from .order_rules import policy
from .service import Refusal, Service, Session
from .store import Row, Store

_SCOPE = "organization_id=? AND branch_id=?"
_REGISTER = {"open", "close", "cash", "purchase", "request", "redeem", "use"}
_ADMIN = {"publish", "share", "link", "link_preview", "simulate", "program"}
_OWNER = {"assign", "resume", "export", "rights", "hold", "unlink", "reopen_closure"}
_MANAGER = {
    "approve",
    "reject",
    "activate",
    "physical",
    "closures",
    "requests",
    "brief",
    "report",
    "ranking",
    "reconcile",
    "segment",
}
_CLIENT = {
    "rights",
    "ranking",
    "hold",
    "program",
    "publish",
    "share",
    "simulate",
    "join",
    "account",
    "preview",
    "redeem",
    "use",
    "link",
    "link_preview",
    "unlink",
    "segment",
    "activate",
    "physical",
    "invite",
    "closures",
    "reopen_closure",
}


def _require(condition: object, status: int = 409, code: str = "conflict") -> None:
    if not condition:
        raise Refusal(status, code)


_FROZEN_ALLOWED = {
    "overview",
    "history",
    "reconcile",
    "report",
    "status",
    "resume",
    "requests",
    "closures",
    "export",
    "rights",
}


def _authorize(
    service: Service, store: Store, session: Session, body: s.Read | s.Write
) -> tuple[Row, bool, bool]:
    """Validate current staff grants, scope and freeze state in the active transaction."""
    _require(service.settings.sales, 403, "forbidden")
    actor = service.actor(store, session, write=True)
    user = actor["id"]
    role = actor["role"]
    org = actor["organization_id"]
    branch = body.branch_id
    register = body.register_id
    _require(not actor["branch_id"] or actor["branch_id"] == branch, 403, "forbidden")
    _require(store.find("branches", org, branch), 404, "not_found")
    if register:
        reg = store.find("registers", org, register)
        _require(reg and reg["branch_id"] == branch, 403, "forbidden")
    if role == "cashier" or body.action in _REGISTER:
        _require(register, 403, "forbidden")
    if body.action in _OWNER:
        _require(role == "owner", 403, "forbidden")
    if body.action in _ADMIN:
        _require(role in ("owner", "admin"), 403, "forbidden")
    if body.action in _MANAGER:
        _require(role != "cashier", 403, "forbidden")
    if body.action in _CLIENT or isinstance(body, s.Purchase) and body.code:
        _require(service.settings.customers, 403, "forbidden")
    if body.action in {"activate", "invite"}:
        _require(service.settings.portal_origin, 403, "forbidden")
    if role == "cashier":
        operate = True
    elif body.action in _REGISTER or body.action == "overview":
        operate = bool(
            store.conn.execute(
                f"SELECT 1 FROM sales_assignment WHERE {_SCOPE} AND actor_id=?",
                (org, branch, user),
            ).fetchone()
        )
    else:
        operate = False
    if body.action in _REGISTER and body.action != "close":
        _require(operate, 403, "forbidden")
    frozen = bool(
        store.conn.execute(
            "SELECT 1 FROM sales_freeze WHERE organization_id=?", (org,)
        ).fetchone()
    )
    if frozen and body.action not in _FROZEN_ALLOWED:
        raise Refusal(409, "frozen")
    return actor, operate, frozen


class Counter:
    """Validate effective grants and use the caller's single SQLite transaction."""

    def __init__(
        self, service: Service, store: Store, session: Session, body: s.Read | s.Write
    ):
        self.actor, self.operate, self.frozen = _authorize(
            service, store, session, body
        )
        self.user = self.actor["id"]
        self.role = self.actor["role"]
        self.org = self.actor["organization_id"]
        self.branch = body.branch_id
        self.scope = (self.org, self.branch)
        self.store = store
        self.conn = store.conn
        self.customers = bool(service.settings.customers)
        self.portal = bool(service.settings.portal_origin)
        self.insights = bool(
            service.settings.insights and service.settings.insights.business_hour == 0
        )
        self.sql = self.conn.execute
        self.register = body.register_id
        self.action = body.action
        self.id = uuid4().hex
        self.ts = int(time.time())
        self.currency, self.zone = self.sql(
            "SELECT currency,timezone FROM organizations WHERE id=?", (self.org,)
        ).fetchone()
        self.day = (
            datetime.fromtimestamp(self.ts, ZoneInfo(self.zone)).date().isoformat()
        )
        self.loyalty = Loyalty(self.conn, *self.scope, self.user, self.ts, self.id)
        self.shift = self.sql(
            f"SELECT id,actor_id,opening,expected,opened,currency,timezone FROM sales_shift WHERE {_SCOPE} AND register_id=? AND closed IS NULL",
            (*self.scope, self.register),
        ).fetchone()
        self.shift_id: str | None = None
        self.amount = 0
        self.target: str | None = None
        self.member: str | None = None
        self.reason: str | None = None
        self.reference: str | None = None
        self.payments = s.Payments()
        self.items: list[s.Item] = []
        self.cash = 0

    def _shift(self, own: bool = True) -> str:
        _require(self.shift, 409, "shift_required")
        if own:
            _require(
                self.shift["actor_id"] == self.user and self.operate, 403, "forbidden"
            )
        self.shift_id = str(self.shift["id"])
        return self.shift_id

    def _customer(self, code: str) -> Row:
        presented = (
            portal_access.resolve(self.conn, *self.scope, code) if self.portal else None
        )
        lookup = "id=?" if presented else "digest=?"
        row = self.sql(
            f"""SELECT id,name FROM customer WHERE {_SCOPE} AND active=1
          AND {lookup} AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=customer.id)""",
            (*self.scope, presented or portal_access.digest(code)),
        ).fetchone()
        if not row:
            raise Refusal(404, "not_found")
        return dict(row)

    def receipt(self, key: str, fingerprint: str | None = None) -> Row | None:
        """Validate current access before releasing a durable result."""
        row = self.sql(
            """SELECT e.id,e.action,e.actor_id,e.register_id,k.fingerprint,k.result
          FROM sales_receipt_key k JOIN sales_entry e ON e.id=k.operation_id
          WHERE k.organization_id=? AND k.key=? AND k.branch_id=?""",
            (self.org, key, self.branch),
        ).fetchone()
        if not row:
            return None
        if self.role == "cashier":
            _require(
                row["actor_id"] == self.user and self.register == row["register_id"],
                403,
                "forbidden",
            )
        if fingerprint is None:
            return dict(id=row["id"], action=row["action"])
        _require(fingerprint == row["fingerprint"])
        return dict(json.loads(row["result"]))

    def view(self, body: s.Read) -> Row:
        """Return a bounded branch view or a credential-specific preview."""
        if isinstance(body, s.Status):
            result = self.receipt(body.key.lower())
            if not result:
                raise Refusal(404, "not_found")
            return result
        if isinstance(body, s.Info):
            if body.action == "overview":
                shift = dict(self.shift) if self.shift else None
                if shift and self.role == "cashier" and shift["actor_id"] != self.user:
                    raise Refusal(403, "forbidden")
                flags = policy(self.conn, self.org, self.branch, self.register)
                open_shift_requests = (
                    int(
                        self.sql(
                            """SELECT count(*) FROM sales_request r
                            JOIN sales_entry e ON r.id=e.id
                            WHERE r.organization_id=? AND r.branch_id=?
                            AND r.resolved IS NULL AND r.kind IN ('refund','void')
                            AND e.shift_id=?""",
                            (*self.scope, shift["id"]),
                        ).fetchone()[0]
                    )
                    if shift
                    else 0
                )
                pending_reviews = 0
                if self.role != "cashier":
                    pending_reviews = int(
                        self.sql(
                            "SELECT count(*) FROM sales_request WHERE organization_id=? AND branch_id=? AND resolved IS NULL",
                            self.scope,
                        ).fetchone()[0]
                    ) + int(
                        self.sql(
                            """SELECT count(*) FROM pos_batch
                            WHERE organization_id=? AND branch_id=? AND active=1
                              AND json_extract(state, '$.status') IN ('conflict', 'paused')""",
                            self.scope,
                        ).fetchone()[0]
                    )
                    if self.customers and self.portal:
                        pending_reviews += int(
                            self.sql(
                                "SELECT count(*) FROM portal_request WHERE organization_id=? AND branch_id=?",
                                self.scope,
                            ).fetchone()[0]
                        )
                pending_orders = 0
                if self.role in ("owner", "manager"):
                    pending_orders = int(
                        self.sql(
                            "SELECT count(*) FROM credit_inbox WHERE branch=? AND recipient='review'",
                            (self.branch,),
                        ).fetchone()[0]
                    )
                    if flags["orders"]:
                        pending_orders += int(
                            self.sql(
                                "SELECT count(*) FROM mobile_order WHERE org=? AND branch=? AND state='sent' AND expires>?",
                                (*self.scope, self.ts),
                            ).fetchone()[0]
                        )
                elif flags["orders"] or flags["attribution"]:
                    for row in self.sql(
                        """SELECT o.evidence
                        FROM credit_inbox c
                        JOIN order_event o ON o.subject=c.sale
                          AND o.version=(SELECT max(version) FROM order_event WHERE subject=c.sale)
                        WHERE c.branch=? AND c.recipient=?
                        ORDER BY c.ts DESC LIMIT 50""",
                        (self.branch, self.user),
                    ):
                        ev = json.loads(row["evidence"])
                        if (
                            self.user in ev["credit"]["shares"]
                            and self.user not in ev["responses"]
                        ):
                            pending_orders += 1
                    if flags["orders"] and shift:
                        pending_orders += int(
                            self.sql(
                                "SELECT count(*) FROM mobile_order WHERE org=? AND branch=? AND state='sent' AND expires>?",
                                (*self.scope, self.ts),
                            ).fetchone()[0]
                        )
                return dict(
                    shift=shift,
                    open_shift_requests=open_shift_requests,
                    pending_reviews=pending_reviews,
                    pending_orders=pending_orders,
                    frozen=self.frozen,
                    can_operate=self.operate,
                    **{k: True for k in ("orders", "attribution") if flags[k]},
                    **(
                        {"campaigns": True}
                        if self.role == "manager"
                        and self.sql(
                            "SELECT 1 FROM campaign WHERE org=? AND branch=? LIMIT 1",
                            self.scope,
                        ).fetchone()
                        else {}
                    ),
                )
            if body.action == "program":
                return self.loyalty.program()
            if body.action == "reconcile":
                return sales_reports.check(
                    self.conn, self.scope, self.loyalty, self.frozen
                )
            items = self.sql(
                """SELECT e.id,r.kind,e.amount,e.target,e.reason,e.actor_id,e.register_id,e.shift_id,e.ts,e.currency,e.payments,
                CASE WHEN r.kind IN ('refund','void')
                    THEN EXISTS(SELECT 1 FROM sales_shift s WHERE s.id=e.shift_id AND s.closed IS NULL)
                    ELSE 1
                END AS shift_open,
                CASE WHEN r.kind IN ('refund','void','reverse')
                    THEN (
                        SELECT count(*) FROM sales_request sr
                        JOIN sales_entry se ON se.id=sr.id
                        WHERE sr.organization_id=r.organization_id
                          AND sr.branch_id=r.branch_id
                          AND sr.resolved IS NULL
                          AND se.target=e.target
                    )
                    ELSE 1
                END AS target_pending_count
                FROM sales_request r JOIN sales_entry e ON r.id=e.id
                WHERE r.organization_id=? AND r.branch_id=? AND r.resolved IS NULL AND r.id>? ORDER BY r.id LIMIT 51""",
                (*self.scope, body.after or ""),
            ).fetchall()
            import_alerts = [
                dict(
                    register_id=row["register_id"],
                    register_name=row["register_name"],
                    batch_id=row["batch_id"],
                    status=row["status"],
                    posted=int(row["posted"] or 0),
                    count=int(row["count"] or 0),
                    conflict_reference=row["conflict_reference"],
                )
                for row in self.sql(
                    """SELECT b.register_id, reg.name AS register_name,
                    json_extract(b.state, '$.id') AS batch_id,
                    json_extract(b.state, '$.status') AS status,
                    json_extract(b.state, '$.posted') AS posted,
                    json_extract(b.state, '$.count') AS count,
                    json_extract(b.state, '$.conflict_reference') AS conflict_reference
                    FROM pos_batch b
                    JOIN registers reg ON reg.organization_id=b.organization_id AND reg.id=b.register_id
                    WHERE b.organization_id=? AND b.branch_id=? AND b.active=1
                      AND json_extract(b.state, '$.status') IN ('conflict', 'paused')
                    ORDER BY b.seq DESC LIMIT 25""",
                    self.scope,
                )
            ]
            visible_requests = items[:50]
            return dict(
                items=[
                    dict(
                        i,
                        shift_open=bool(i["shift_open"]),
                        target_pending_count=int(i["target_pending_count"]),
                    )
                    for i in visible_requests
                ],
                import_alerts=import_alerts,
                staff_names=self.store.usernames(
                    self.org, {str(i["actor_id"]) for i in visible_requests}
                ),
                next=items[49]["id"] if len(items) > 50 else None,
            )
        if isinstance(body, s.Rights):
            return sales_reports.subject(self.conn, self.scope, body)
        if isinstance(body, s.Closures):
            return portal_access.requests(self.conn, *self.scope, body.after or "")
        if isinstance(body, s.History):
            condition = ""
            args: list[object] = [*self.scope, body.before or 2**63 - 1]
            if self.role == "cashier":
                condition = " AND register_id=? AND actor_id=?"
                args.extend((self.register, self.user))
            rows = self.sql(
                f"""SELECT seq,id,action,ts,amount,reference,register_id,actor_id,reason,currency,refunded,target,cash,payments,shift_id,items,
               (SELECT kind FROM sales_request WHERE id=sales_entry.id) AS kind,
               (SELECT expected FROM sales_shift WHERE id=shift_id AND action='close') AS expected,
               (SELECT declared FROM sales_shift WHERE id=shift_id AND action='close') AS declared,
               CASE WHEN action IN ('purchase','redeem') THEN (
                   SELECT count(*) FROM sales_request sr
                   JOIN sales_entry se ON se.id=sr.id
                   WHERE sr.organization_id=sales_entry.organization_id
                     AND sr.branch_id=sales_entry.branch_id
                     AND sr.resolved IS NULL
                     AND se.target=sales_entry.id
               ) ELSE 0 END AS pending_requests,
               CASE WHEN action='purchase' THEN (
                   SELECT coalesce(sum(se.amount),0) FROM sales_request sr
                   JOIN sales_entry se ON se.id=sr.id
                   WHERE sr.organization_id=sales_entry.organization_id
                     AND sr.branch_id=sales_entry.branch_id
                     AND sr.resolved IS NULL
                     AND sr.kind IN ('refund','void')
                     AND se.target=sales_entry.id
               ) ELSE 0 END AS pending_refund_amount
               FROM sales_entry WHERE {_SCOPE} AND seq<? {condition} ORDER BY seq DESC LIMIT 51""",
                args,
            ).fetchall()
            return dict(
                items=[
                    dict(
                        i,
                        items=json.loads(i["items"]),
                        payments=json.loads(i["payments"]),
                        pending_requests=int(i["pending_requests"]),
                        pending_refund_amount=int(i["pending_refund_amount"]),
                    )
                    for i in rows[:50]
                ],
                next=rows[49]["seq"] if len(rows) > 50 else None,
            )
        if isinstance(body, s.LinkPreview):
            return self.loyalty.link_preview(body.host_branch_id, body.host_customer_id)
        if isinstance(body, s.Simulate):
            return self.loyalty.simulate(body.config, body.amount)
        if isinstance(body, s.Brief):
            return intelligence.summarize(
                self.conn,
                self.scope,
                self.currency,
                self.zone,
                self.day,
                body,
                self.customers,
            )
        if isinstance(body, (s.Report, s.Ranking)):
            return sales_reports.report(
                self.conn,
                self.scope,
                self.currency,
                self.zone,
                body,
                self.loyalty,
                self.insights,
            )
        customer = self._customer(body.code)
        account = self.loyalty.account(
            customer["id"], body.before if isinstance(body, s.Account) else None
        )
        if isinstance(body, s.Account):
            if self.role == "cashier":
                account = {
                    k: v
                    for k, v in account.items()
                    if k
                    in {
                        "version",
                        "balance",
                        "tier",
                        "coupons",
                        "available",
                        "debt",
                        "program_version",
                        "rewards",
                        "held",
                        "pending",
                    }
                }
            return {**account, "customer_id": customer["id"], "name": customer["name"]}
        preview = (
            self.loyalty.preview(
                customer["id"], body.amount, [i.sku for i in body.items]
            )
            if account
            else {}
        )
        return dict(
            customer_id=customer["id"],
            name=customer["name"],
            balance=account.get("available", 0),
            resulting_balance=0
            if account.get("held")
            else max(0, account.get("balance", 0) + preview.get("points", 0)),
            points=preview.get("points", 0),
            version=preview.get("version", 0),
            program_version=preview.get("program_version", 0),
            held=account.get("held", False),
        )

    def _sale(self, body: s.Purchase) -> Row:
        self._shift()
        _require(
            self.shift["currency"] == self.currency
            and self.shift["timezone"] == self.zone
        )
        self.amount = body.amount
        self.items = body.items
        self.reference = body.reference.upper() if body.reference else None
        if not self.reference and not body.acknowledge:
            duplicate = self.sql(
                """SELECT 1 FROM sales_entry WHERE register_id=? AND action='purchase'
                AND amount=? AND ts>=? LIMIT 1""",
                (self.register, self.amount, self.ts - 60),
            ).fetchone()
            _require(not duplicate, 409, "possible_duplicate")
        self.payments = body.payments
        self.cash = self.payments.cash
        points = 0
        if body.code:
            customer = self._customer(body.code)
            preview = self.loyalty.preview(
                customer["id"], body.amount, [i.sku for i in body.items]
            )
            _require(preview.get("member_id"), 409, "membership_required")
            _require(
                (preview["version"], preview["program_version"], preview["points"])
                == (body.version, body.program_version, body.expected_points),
                409,
                "stale_version",
            )
            result = self.loyalty.purchase(
                customer["id"], body.amount, [i.sku for i in body.items]
            )
            self.member = result["member_id"]
            points = result["points"]
            _require(self.member and points == preview["points"])
        self._aggregate(self.day, self.amount, 1)
        return dict(points=points, held=bool(body.code and result.get("held")))

    def _aggregate(self, day: str, delta: int, count: int) -> None:
        # Refund cash belongs to today. Restate the ticket cohort on its original day.
        self.sql(
            """INSERT INTO sales_day(organization_id,branch_id,currency,day,gross,refunds,tickets,identified)
           VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET
           gross=gross+excluded.gross,refunds=refunds+excluded.refunds,
           tickets=tickets+excluded.tickets,identified=identified+excluded.identified""",
            (
                *self.scope,
                self.currency,
                self.day,
                max(delta, 0),
                max(-delta, 0),
                int(delta > 0),
                int(bool(self.member) and delta > 0),
            ),
        )
        self.sql(
            f"UPDATE sales_day SET remaining=remaining+?,valid=valid+? WHERE {_SCOPE} AND currency=? AND day=?",
            (delta, count, *self.scope, self.currency, day),
        )
        if self.member:
            self.sql(
                """INSERT INTO sales_cohort VALUES(?,?,?,?,?,?,?)
            ON CONFLICT DO UPDATE SET tickets=tickets+excluded.tickets,spend=spend+excluded.spend""",
                (*self.scope, self.currency, day, self.member, count, delta),
            )

    def _request(self, body: s.RequestChange) -> Row:
        self._shift()
        self.reason = body.reason
        self.amount = body.amount
        self.target = body.target
        if body.kind == "adjust":
            _require(
                body.amount and abs(body.amount) <= 1000000 and not body.payments,
                422,
                "invalid_input",
            )
            row = self.sql(
                f"SELECT member_id FROM loyalty_link WHERE {_SCOPE} AND customer_id=?",
                (*self.scope, body.target),
            ).fetchone()
            _require(row, 404, "not_found")
            self.target = row[0]
        else:
            source = self._source(
                body.target, "redeem" if body.kind == "reverse" else "purchase"
            )
            _require(source["currency"] == self.shift["currency"] == self.currency)
            if body.kind == "reverse":
                _require(not body.amount and not body.payments, 422, "invalid_input")
            else:
                if body.kind == "void":
                    _require(
                        not source["refunded"] and body.amount in (0, source["amount"])
                    )
                    self.amount = source["amount"]
                _require(0 < self.amount <= source["amount"] - source["refunded"])
                _require(
                    body.payments or self.amount == source["amount"],
                    422,
                    "invalid_input",
                )
                self.payments = body.payments or s.Payments.model_validate_json(
                    source["payments"]
                )
                _require(self.payments.total() == self.amount, 422, "invalid_input")
                self._check_channels(source)
        return {}

    def _check_channels(self, source: Row) -> None:
        remaining = s.Payments.model_validate_json(source["payments"]).model_dump()
        for row in self.sql(
            f"SELECT payments FROM sales_entry WHERE {_SCOPE} AND target=? AND action IN ('void','refund')",
            (*self.scope, source["id"]),
        ):
            for method, value in json.loads(row[0]).items():
                remaining[method] -= value
        _require(
            all(
                value <= remaining[method]
                for method, value in self.payments.model_dump().items()
            )
        )

    def _source(self, target: str, action: str) -> Row:
        row = self.sql(
            f"SELECT * FROM sales_entry WHERE {_SCOPE} AND id=? AND action=?",
            (*self.scope, target, action),
        ).fetchone()
        if not row:
            raise Refusal(404, "not_found")
        return dict(row)

    def _decide(self, body: s.Decision) -> Row:
        request = self._source(body.target, "request")
        kind = self.sql(
            "SELECT kind FROM sales_request WHERE id=? AND resolved IS NULL",
            (body.target,),
        ).fetchone()
        _require(kind)
        _require(request["actor_id"] != self.user, 403, "forbidden")
        self.target = body.target
        self.register = request["register_id"]
        self.reason = request["reason"]
        if body.action == "reject":
            return {}
        self.action = kind[0]
        self.target = request["target"]
        self.amount = request["amount"]
        if self.action == "adjust":
            link = self.sql(
                f"SELECT customer_id FROM loyalty_link WHERE {_SCOPE} AND member_id=?",
                (*self.scope, self.target),
            ).fetchone()
            _require(link)
            return self.loyalty.adjust(link[0], self.amount)
        original = self._source(
            request["target"], "redeem" if self.action == "reverse" else "purchase"
        )
        _require(original["actor_id"] != self.user, 403, "forbidden")
        if self.action == "reverse":
            return self.loyalty.reverse(original["id"])
        origin_shift = self.sql(
            f"SELECT closed FROM sales_shift WHERE {_SCOPE} AND id=?",
            (*self.scope, request["shift_id"]),
        ).fetchone()
        if origin_shift and origin_shift["closed"] is not None:
            raise Refusal(409, "shift_closed")
        self.shift = self.sql(
            f"SELECT * FROM sales_shift WHERE {_SCOPE} AND register_id=? AND closed IS NULL",
            (*self.scope, self.register),
        ).fetchone()
        self._shift(False)
        _require(self.currency == self.shift["currency"] == original["currency"])
        _require(self.shift_id == request["shift_id"])
        self.amount = -self.amount
        self.payments = s.Payments.model_validate_json(request["payments"])
        self._check_channels(original)
        self.cash = -self.payments.cash
        total = original["refunded"] - self.amount
        _require(total <= original["amount"])
        self.sql("UPDATE sales_entry SET refunded=? WHERE id=?", (total, self.target))
        self.member = original["member_id"]
        self._aggregate(original["day"], self.amount, -int(total == original["amount"]))
        return self.loyalty.refund(original["id"], total) if self.member else {}

    def apply(self, body: s.Write) -> Row:
        """Apply domain state before appending the durable receipt."""
        if isinstance(body, s.Assign):
            user = self.sql(
                "SELECT branch_id FROM users WHERE organization_id=? AND id=? AND active=1 AND presale=0",
                (self.org, body.target),
            ).fetchone()
            _require(user and user[0] in (None, self.branch), 403, "forbidden")
            self.target = body.target
            self.amount = int(body.enabled)
            self.sql(
                f"DELETE FROM sales_assignment WHERE {_SCOPE} AND actor_id=?",
                (*self.scope, self.target),
            )
            if body.enabled:
                self.sql(
                    "INSERT INTO sales_assignment VALUES(?,?,?)",
                    (*self.scope, self.target),
                )
        elif isinstance(body, s.Open):
            self.amount = body.opening
            self.shift_id = self.id
            self.sql(
                """INSERT INTO sales_shift(organization_id,branch_id,register_id,id,actor_id,opened,currency,timezone,opening,expected)
              VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    *self.scope,
                    self.register,
                    self.id,
                    self.user,
                    self.ts,
                    self.currency,
                    self.zone,
                    self.amount,
                    self.amount,
                ),
            )
        elif isinstance(body, s.Close):
            self._shift(False)
            own = self.shift["actor_id"] == self.user
            _require(own or self.role != "cashier", 403, "forbidden")
            _require(
                not self.sql(
                    "SELECT 1 FROM pos_batch WHERE register_id=? AND active=1",
                    (self.register,),
                ).fetchone(),
                409,
                "pending_import",
            )
            self.amount = body.declared
            self.currency = self.shift["currency"]
            self.reason = body.reason
            difference = self.amount - self.shift["expected"]
            _require((own and not difference) or self.reason, 422, "invalid_input")
            self.sql(
                "UPDATE sales_shift SET closed=?,declared=? WHERE id=?",
                (self.ts, self.amount, self.shift_id),
            )
            return dict(difference=difference)
        elif isinstance(body, s.Cash):
            self._shift()
            _require(body.amount, 422, "invalid_input")
            self.currency = self.shift["currency"]
            self.reason = body.reason
            self.cash = self.amount = body.amount
        elif isinstance(body, s.Purchase):
            return self._sale(body)
        elif isinstance(body, s.RequestChange):
            return self._request(body)
        elif isinstance(body, s.Decision):
            return self._decide(body)
        elif isinstance(body, s.Activate):
            return dict(
                code=portal_access.activate(
                    self.conn, *self.scope, body.customer_id, body.action == "physical"
                )
            )
        elif isinstance(body, s.ReopenClosure):
            self.reason = body.reason
            portal_access.reopen_closure(self.conn, *self.scope, body.customer_id)
            return {}
        elif isinstance(body, s.Invite):
            return dict(code=portal_access.invite(self.conn, *self.scope))
        elif isinstance(body, s.Publish):
            return self.loyalty.publish(
                body.version, body.config, body.start, body.draft
            )
        elif isinstance(body, s.Share):
            return self.loyalty.share(body.host_branch_id)
        elif isinstance(body, s.Hold):
            self.reason = body.reason
            self.amount = int(body.enabled)
            self.loyalty.hold(body.enabled)
        elif isinstance(body, s.Resume):
            _require(self.frozen)
            self.reason = body.reason
            # Require an audited clean check in every affected branch after restore.
            _require(
                not self.sql(
                    """SELECT 1 FROM branches b LEFT JOIN sales_check c ON b.id=c.branch_id
             WHERE b.organization_id=? AND (c.verified IS NULL OR c.errors<>0 OR
             c.verified<>(SELECT COALESCE(max(seq),0) FROM sales_entry WHERE organization_id=b.organization_id AND branch_id=b.id)) LIMIT 1""",
                    (self.org,),
                ).fetchone()
            )
            _require(
                not self.sql(
                    """SELECT 1 FROM sales_outbox q JOIN sales_entry e ON e.id=q.id
                WHERE q.failed=1 AND e.organization_id=? LIMIT 1""",
                    (self.org,),
                ).fetchone()
            )
            self.sql("DELETE FROM sales_freeze WHERE organization_id=?", (self.org,))
        else:
            customer = self._customer(body.code)["id"]
            if isinstance(body, (s.Join, s.Link)):
                _require(body.consent, 422, "invalid_input")
                if isinstance(body, s.Join):
                    self.loyalty.join(customer, body.referrer_id, body.segmentation)
                else:
                    self.loyalty.link(
                        customer,
                        body.host_branch_id,
                        body.host_customer_id,
                        body.segmentation,
                    )
            elif isinstance(body, s.Unlink):
                self.target = customer
                self.reason = body.reason
                return self.loyalty.unlink(customer)
            elif isinstance(body, s.Segment):
                return self.loyalty.segment(customer, body.segmentation)
            else:
                self._shift()
                if isinstance(body, s.Redeem):
                    _require(
                        body.program_version == self.loyalty.version,
                        409,
                        "stale_version",
                    )
                    result = self.loyalty.redeem(customer, body.reward_id, body.version)
                    reward = body.reward_id
                    self.amount = result["cost"]
                else:
                    result = self.loyalty.use(customer, body.coupon_id)
                    reward = body.coupon_id
                self.member = result["member_id"]
                portal_access.consume(
                    self.conn,
                    *self.scope,
                    customer,
                    reward,
                    self.amount,
                    self.register or "",
                    body.authorization,
                    portal_enabled=self.portal,
                )
                return result
        return {}

    def journal(self, body: s.Write, key: str, fingerprint: str, result: Row) -> None:
        """Append the sealed operation, cash effect, audit source and verification job."""
        if self.cash:
            _require(
                self.sql(
                    "UPDATE sales_shift SET expected=expected+? WHERE id=? AND closed IS NULL AND expected+? BETWEEN 0 AND 9007199254740991",
                    (self.cash, self.shift_id, self.cash),
                ).rowcount
            )
        self.sql(
            f"""INSERT INTO sales_entry VALUES(
            (SELECT coalesce(max(seq),0)+1 FROM sales_entry WHERE {_SCOPE}),
            ?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?)""",
            (
                *self.scope,
                *self.scope,
                self.id,
                self.register,
                self.user,
                self.shift_id,
                self.action,
                self.ts,
                self.day,
                self.zone,
                self.currency,
                self.member,
                self.amount,
                self.cash,
                self.payments.model_dump_json(),
                json.dumps([i.model_dump() for i in self.items]),
                self.reference,
                self.target,
                self.reason,
            ),
        )
        if isinstance(body, s.RequestChange):
            self.sql(
                "INSERT INTO sales_request VALUES(?,?,?,?,NULL)",
                (self.id, *self.scope, body.kind),
            )
        if isinstance(body, s.Decision):
            _require(
                self.sql(
                    "UPDATE sales_request SET resolved=? WHERE id=? AND resolved IS NULL",
                    (self.id, body.target),
                ).rowcount
            )
        self.sql(
            "INSERT INTO sales_receipt_key VALUES(?,?,?,?,?,?)",
            (*self.scope, key, self.id, fingerprint, json.dumps(result)),
        )
        self.sql("INSERT INTO sales_outbox(id,ts) VALUES(?,?)", (self.id, self.ts))


def write(service: Service, session: Session, body: s.Write, key: str) -> Row:
    """Use a durable key even when the operator changes or loses their session."""
    with service.store(write=True) as store:
        counter = Counter(service, store, session, body)
        return record(service, store, counter, body, key)


def record(
    service: Service,
    store: Store,
    counter: Counter,
    body: s.Write,
    key: str,
    pos: Row | None = None,
) -> Row:
    """Commit the same register effects within a caller-owned transaction."""
    fingerprint = service.customer_fingerprint(body)
    previous = counter.receipt(key, fingerprint)
    if previous:
        return previous
    reply = counter.apply(body)
    result = {
        k: v
        for k, v in reply.items()
        if k
        in {
            "points",
            "difference",
            "cost",
            "redemption_id",
            "coupon_id",
            "version",
            "segmentation",
            "held",
        }
    }
    result.update(id=counter.id, action=counter.action)
    counter.journal(body, key, fingerprint, result)
    if isinstance(body, s.Purchase):
        orders.convert(
            store, counter.actor, body, counter.id, counter.shift_id, counter.ts, pos
        )
    store.audit(counter.actor, "sales." + counter.action, counter.id, body.branch_id)
    if "code" in reply:
        result["code"] = reply["code"]
    return result


def read(service: Service, session: Session, body: s.Read) -> Row:
    """Keep longer reports outside the writer and recheck grants before release."""
    large = body.action in {"brief", "ranking", "report", "export", "reconcile"}
    with service.store(write=not large) as store:
        counter = Counter(service, store, session, body)
        result = counter.view(body)
        if not large:
            store.audit(
                counter.actor, "sales." + body.action, body.branch_id, body.branch_id
            )
            return result
    with service.store(write=True) as store:
        actor, _, _ = _authorize(service, store, session, body)
        org = actor["organization_id"]
        scope = (org, body.branch_id)
        if body.action == "ranking":
            sales_reports.release_ranking(store.conn, scope, result)
        if body.action == "reconcile":
            store.conn.execute(
                """INSERT INTO sales_check VALUES(?,?,?,?,?) ON CONFLICT DO UPDATE SET
            checked=excluded.checked,verified=excluded.verified,errors=excluded.errors""",
                (*scope, int(time.time()), result["verified"], result["mismatches"]),
            )
            if result["mismatches"]:
                store.conn.execute(
                    "INSERT OR IGNORE INTO sales_freeze VALUES(?)", (org,)
                )
                result["frozen"] = True
        store.audit(
            actor,
            "sales." + body.action,
            result["digest"] if isinstance(body, s.Brief) else body.branch_id,
            body.branch_id,
        )
    return result
