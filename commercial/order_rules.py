"""Local order policy and independently reviewable credit proposals."""

import hashlib
import json
import sqlite3
from typing import Annotated, Literal

from pydantic import Field

from .models import Input
from .sales_inputs import Credit, Positive
from .service import Refusal
from .store import Row

Sku = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{1,48}$")]
Level = Literal["organization", "business", "branch", "register"]


class Rules(Input):
    """Only the branch can supply the local unit price list."""

    orders: bool | None = None
    attribution: bool | None = None
    discount: int | None = Field(default=None, ge=0, le=10000)
    prices: dict[Sku, Positive] = Field(default_factory=dict, max_length=100)


def require(condition: object, status: int = 409) -> None:
    """Keep failed lookups opaque."""
    if not condition:
        raise Refusal(status, "forbidden" if status == 403 else "conflict")


def policy(
    conn: sqlite3.Connection, org: str, branch: str, register: str | None
) -> Row:
    """Apply explicit parent prohibitions and discount caps."""
    business = conn.execute(
        "SELECT business_id FROM branches WHERE organization_id=? AND id=?",
        (org, branch),
    ).fetchone()
    require(business, 403)
    scopes = {"organization": org, "business": business[0], "branch": branch}
    if register:
        require(
            conn.execute(
                "SELECT 1 FROM registers WHERE branch_id=? AND id=?", (branch, register)
            ).fetchone(),
            403,
        )
        scopes["register"] = register
    values: Row = {"orders": False, "attribution": False, "discount": 0, "prices": {}}
    origins: Row = {}
    layers: Row = {}
    for level, scope in scopes.items():
        row = conn.execute(
            "SELECT version,rules FROM order_policy WHERE org=? AND scope=? ORDER BY version DESC LIMIT 1",
            (org, scope),
        ).fetchone()
        rules = json.loads(row[1]) if row else {}
        layers[level] = dict(scope=scope, version=row[0] if row else 0, rules=rules)
        for key, value in rules.items():
            if value is None or key == "prices" and level != "branch":
                continue
            if key not in origins or value < values[key]:
                values[key] = value
                origins[key] = level
    return dict(
        **values,
        origins=origins,
        layers=layers,
        stamp=hashlib.sha256(json.dumps(layers, sort_keys=True).encode()).hexdigest(),
    )


def validate_staff(conn: sqlite3.Connection, branch: str, credit: Credit) -> None:
    """Check every participant at the time of the action."""
    for user in credit.shares:
        require(
            conn.execute(
                "SELECT 1 FROM users WHERE id=? AND branch_id=? AND active=1",
                (user, branch),
            ).fetchone(),
            403,
        )


def allocate(amount: int, credit: Credit) -> dict[str, int]:
    """Allocate remaining minor units by largest remainder then stable ID."""
    shares = credit.shares
    result = {user: amount * bp // 10000 for user, bp in shares.items()}
    priority = sorted(shares, key=lambda u: (-(amount * shares[u] % 10000), u))
    for user in priority[: amount - sum(result.values())]:
        result[user] += 1
    return result


def event(
    conn: sqlite3.Connection,
    subject: str,
    version: int,
    user: str,
    now: int,
    action: str,
    evidence: Row,
) -> None:
    """Append immutable evidence without payment or membership data."""
    if "credit" in evidence:
        # Project only current participants and unresolved supervisor reviews.
        conn.execute("DELETE FROM credit_inbox WHERE sale=?", (subject,))
        recipients = list(evidence["credit"]["shares"])
        if (
            evidence["credit"]["mode"] == "pending"
            or "dispute" in evidence["responses"].values()
        ):
            recipients.append("review")
        conn.executemany(
            "INSERT INTO credit_inbox VALUES(?,?,?,?)",
            [(subject, evidence["branch"], recipient, now) for recipient in recipients],
        )
    conn.execute(
        "INSERT INTO order_event VALUES(?,?,?,?,?,?)",
        (subject, version, user, now, action, json.dumps(evidence)),
    )


def attribution(
    conn: sqlite3.Connection,
    sale: str,
    user: str,
    now: int,
    amount: int,
    credit: Credit,
    source: str,
    stamp: str,
    **proof: object,
) -> None:
    """Keep the sale as the sole economic authority."""
    event(
        conn,
        sale,
        1,
        user,
        now,
        "proposal",
        dict(
            source=source,
            policy=stamp,
            credit=credit.model_dump(),
            allocated=allocate(amount, credit),
            responses={},
            **proof,
        ),
    )
