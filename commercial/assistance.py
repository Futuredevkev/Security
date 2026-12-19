"""Voluntary synthetic comparisons for a single presented customer QR."""

import secrets
import time
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from .customer_inputs import Change, Code
from .customers import _digest
from .models import Identifier
from .service import Refusal, Service, Session
from .store import Row, Store


def _require_yes(value: bool) -> bool:
    if not value:
        raise ValueError("Affirmative choice required")
    return value


Affirmative = Annotated[bool, AfterValidator(_require_yes)]


class Grant(Change):
    """Record a separate affirmative decision for the fixed simulation notice."""

    action: Literal["simulate_enroll"]
    code: Code
    consent: Affirmative
    notice: Literal["simulation-v1"]


class Withdraw(Change):
    """Remove the fixture even if the credential is no longer available."""

    action: Literal["simulate_remove"]


class Check(Change):
    """Accept only fixed, synthetic disturbances to the enrolled fixture."""

    action: Literal["simulate_check"]
    code: Code
    register_id: Identifier | None = None
    voluntary: Affirmative
    scenario: Literal["clear", "noise", "occluded", "other", "similar", "missing"]


Command = Annotated[Grant | Withdraw | Check, Field(discriminator="action")]


def compare(fixture: int, scenario: str) -> str:
    """Exercise a two-bit tolerance with controlled genuine and impostor probes."""
    if scenario == "missing":
        return "inconclusive"
    mask = {"clear": 0, "noise": 3, "occluded": 7, "other": 65535, "similar": 1}[
        scenario
    ]
    probe = fixture ^ mask
    return "match" if (probe ^ fixture).bit_count() <= 2 else "different"


def _check(store: Store, body: Check, now: int) -> str:
    row = store.conn.execute(
        """UPDATE synthetic_template SET attempts=attempts+1
        WHERE customer_id=? AND enrolled<=? AND expires>? AND attempts<10
        RETURNING fixture, attempts""",
        (body.id, now, now),
    ).fetchone()
    if not row:
        return "unavailable"
    if row[1] == 10:
        store.conn.execute(
            "DELETE FROM synthetic_template WHERE customer_id=?", (body.id,)
        )
    return compare(row[0], body.scenario)


def clear_disabled(service: Service) -> None:
    """Discard any leftover simulation templates when staff disable assistance."""
    if service.settings.customers and service.settings.synthetic_assistance:
        return
    with service.store() as store:
        if not store.conn.execute(
            "SELECT 1 FROM synthetic_template LIMIT 1"
        ).fetchone():
            return
    with service.store(write=True) as store:
        store.conn.execute("DELETE FROM synthetic_template")


def execute(service: Service, session: Session, body: Command, key: str) -> Row:
    """Serialize grants, checks, removal, audit and retry suppression."""
    if not (service.settings.customers and service.settings.synthetic_assistance):
        raise Refusal(403, "forbidden")
    with service.store(write=True) as store:
        actor = service.actor(store, session, write=True)
        org, branch = actor["organization_id"], body.branch_id
        role = actor["role"]
        if not (
            actor["branch_id"] in (None, branch)
            and (
                role == "manager"
                or role == "owner"
                and isinstance(body, Withdraw)
                or role == "cashier"
                and isinstance(body, Check)
                and body.register_id
            )
            and store.find("branches", org, branch)
        ):
            raise Refusal(403, "forbidden")
        if isinstance(body, Check) and body.register_id:
            register = store.find("registers", org, body.register_id)
            if not register or register["branch_id"] != branch:
                raise Refusal(403, "forbidden")
        fingerprint = service.customer_fingerprint(body)
        prior = store.previous(actor, key)
        if prior:
            if prior["fingerprint"] != fingerprint:
                raise Refusal(409, "conflict")
            # Never replay a positive comparison or imply consent is still current.
            return {"simulation": "repeat"}
        sql = store.conn.execute
        scope = (org, branch, body.id)
        row = sql(
            """SELECT version,digest FROM customer WHERE organization_id=? AND branch_id=?
            AND id=? AND active=1 AND NOT EXISTS
            (SELECT 1 FROM portal_request WHERE customer_id=customer.id)""",
            scope,
        ).fetchone()
        if not row or (
            not isinstance(body, Withdraw) and row["digest"] != _digest(body.code)
        ):
            raise Refusal(404, "not_found")
        if row["version"] != body.version:
            raise Refusal(409, "stale_version")
        now = int(time.time())
        sql(
            """DELETE FROM synthetic_template WHERE customer_id IN
            (SELECT customer_id FROM synthetic_template WHERE organization_id=? AND branch_id=?
             AND expires<=? ORDER BY expires LIMIT 32)""",
            (org, branch, now),
        )
        if isinstance(body, Check):
            outcome = _check(store, body, now)
        else:
            grant = isinstance(body, Grant)
            if grant:
                if sql(
                    "SELECT 1 FROM synthetic_template WHERE customer_id=? AND expires>?",
                    (body.id, now),
                ).fetchone():
                    raise Refusal(409, "conflict")
                sql(
                    """INSERT OR REPLACE INTO synthetic_template
                    (organization_id,branch_id,customer_id,fixture,enrolled,expires)
                    VALUES(?,?,?,?,?,?)""",
                    (*scope, secrets.randbits(16), now, now + 900),
                )
            else:
                sql("DELETE FROM synthetic_template WHERE customer_id=?", (body.id,))
            sql("UPDATE customer SET version=version+1 WHERE id=?", (body.id,))
            sql(
                """INSERT INTO customer_event
                (organization_id,branch_id,customer_id,seq,action,ts,actor_id,notice,decision)
                VALUES(?,?,?,?,?,?,?,'simulation-v1',?)""",
                (*scope, (body.version + 1) * 2, body.action, now, actor["id"], grant),
            )
            outcome = "enrolled" if grant else "removed"
        store.remember(actor, key, fingerprint, "{}")
        store.audit(actor, "simulation." + outcome, branch, branch)
        return {"simulation": outcome}
