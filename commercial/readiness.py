"""Record the reviews that take each feature from rehearsal to real use."""

import time
from typing import Literal, Self

from pydantic import Field, model_validator

from . import readiness_rules as rules
from .models import Input
from .service import Refusal, Service, Session
from .store import Row


class Command(Input):
    """List the state of every feature, or record or withdraw one review."""

    action: Literal["list", "approve", "withdraw"]
    feature: rules.Feature | None = None
    review: rules.Review | None = None
    note: str | None = Field(default=None, min_length=3, max_length=200)

    @model_validator(mode="after")
    def fields(self) -> Self:
        """Require the fields of the chosen action and nothing else."""
        given = (self.feature is not None, self.review is not None)
        if given != (self.action != "list",) * 2:
            raise ValueError("Unexpected fields")
        if (self.note is not None) != (self.action == "approve"):
            raise ValueError("Only an approval has a note")
        if self.feature and self.review not in rules.REVIEWS[self.feature]:
            raise ValueError("This feature does not need that review")
        return self


def execute(service: Service, session: Session, cmd: Command) -> Row:
    """Let the owner record reviews. Nothing here turns a feature on or off."""
    with service.store(write=cmd.action != "list") as store:
        actor = service.actor(store, session, write=True)
        if actor["role"] not in ("owner", "admin"):
            raise Refusal(403, "forbidden")
        org = actor["organization_id"]
        if cmd.action != "list":
            if actor["role"] != "owner":
                raise Refusal(403, "forbidden")
            if cmd.action == "approve":
                changed = store.conn.execute(
                    """INSERT INTO readiness_review VALUES(?,?,?,?,?,?)
                    ON CONFLICT DO NOTHING""",
                    (
                        org,
                        cmd.feature,
                        cmd.review,
                        actor["id"],
                        cmd.note,
                        int(time.time()),
                    ),
                ).rowcount
            else:
                changed = store.conn.execute(
                    """DELETE FROM readiness_review
                    WHERE organization_id=? AND feature=? AND condition=?""",
                    (org, cmd.feature, cmd.review),
                ).rowcount
            if not changed:
                raise Refusal(409, "conflict")
            store.audit(actor, "readiness." + cmd.action, f"{cmd.feature}:{cmd.review}")
        return {
            "items": rules.evaluate(store.conn, service.settings, org),
            "can_review": actor["role"] == "owner",
        }
