"""Owner controls over explicitly installed branch analysis sources."""

import json
from typing import Literal

from pydantic import Field

from ..models import Identifier, Input, Settings
from ..order_rules import require
from ..service import Service, Session
from ..store import Row, Store


class Change(Input):
    """One explicit setting change, separate from staff questions."""

    branch_id: Identifier
    module: Literal["forecast", "capacity", "outcomes", "rates"]
    paused: bool
    version: int = Field(ge=0, lt=2**53)


def installed(settings: Settings, branch: str) -> list[str]:
    """A deployment must already provide each data source."""
    return [
        name
        for name, allowed in (
            ("forecast", branch in settings.forecasts),
            ("capacity", branch in settings.queues),
            ("outcomes", branch in settings.campaign_outcomes and settings.customers),
            ("rates", settings.insights is not None),
        )
        if allowed
    ]


def controls(store: Store, org: str, branch: str, names: list[str]) -> Row:
    """Fetch at most four owner decisions by the branch primary key."""
    states: Row = {name: dict(version=0, paused=False) for name in names}
    if states:
        for module, paused, version in store.conn.execute(
            "SELECT module,paused,version FROM analysis_policy WHERE organization_id=? AND branch_id=?",
            (org, branch),
        ):
            if module in states:
                states[module] = dict(version=version, paused=bool(paused))
    return states


def change(service: Service, session: Session, body: Change, key: str) -> Row:
    """Commit a pause or resumption with its audit and retry receipt."""
    with service.store(write=True) as store:
        actor = service.actor(store, session, write=True)
        org = actor["organization_id"]
        branch = body.branch_id
        names = installed(service.settings, branch)
        require(
            service.settings.sales
            and actor["role"] == "owner"
            and actor["branch_id"] in (None, branch)
            and body.module in names
            and store.find("branches", org, branch),
            403,
        )
        fingerprint = service.customer_fingerprint(body)
        prior = store.previous(actor, key)
        if prior:
            require(prior["fingerprint"] == fingerprint, 409)
            return dict(json.loads(prior["result"]))
        current = controls(store, org, branch, names)[body.module]
        require(
            current["version"] == body.version and current["paused"] != body.paused, 409
        )
        store.conn.execute(
            """INSERT INTO analysis_policy VALUES(?,?,?,?,?)
            ON CONFLICT(organization_id,branch_id,module) DO UPDATE SET paused=excluded.paused,version=excluded.version""",
            (org, branch, body.module, int(body.paused), body.version + 1),
        )
        store.audit(
            actor,
            "pauseAnalysis" if body.paused else "resumeAnalysis",
            body.module,
            branch,
        )
        result = dict(version=body.version + 1, paused=body.paused)
        store.remember(actor, key, fingerprint, json.dumps(result))
        return result
