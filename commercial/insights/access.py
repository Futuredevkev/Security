"""Owner-managed access revisions bound to a private source grant."""

import time
from typing import Self
from uuid import uuid4

from pydantic import Field, model_validator

from ..models import Identifier, Input, Name
from ..store import Row, Store


class Access(Input):
    """An ordered outside and inside pair on a primary camera."""

    installation_id: Identifier
    access_id: Identifier | None = None
    version: int = Field(ge=0, lt=2**63 - 1)
    name: Name
    camera: Name
    outside: Name
    inside: Name
    enabled: bool
    calibration: bool

    @model_validator(mode="after")
    def validate_pair(self) -> Self:
        """Reject self transitions and blind updates."""
        if self.outside == self.inside or bool(self.version) != bool(self.access_id):
            raise ValueError("Invalid mapping")
        return self


def revise(
    store: Store, org: str, branch: str, source: str, body: Access
) -> Row | None:
    """Close the previous revision without rewriting historical associations."""
    key = (org, body.installation_id)
    access = body.access_id or uuid4().hex
    if (
        body.access_id
        and not store.conn.execute(
            """UPDATE access_revision SET current=0 WHERE organization_id=? AND installation_id=?
        AND access_id=? AND version=? AND current=1""",
            (*key, access, body.version),
        ).rowcount
    ):
        return None
    store.conn.execute(
        """INSERT INTO access_revision
        (organization_id,installation_id,access_id,version,source,camera,outside,inside,name,enabled,calibration,effective)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            *key,
            access,
            body.version + 1,
            source,
            body.camera,
            body.outside,
            body.inside,
            body.name,
            body.enabled,
            body.calibration,
            time.time(),
        ),
    )
    store.conn.execute(
        "UPDATE occupancy SET valid=0 WHERE organization_id=? AND installation_id=?",
        key,
    )
    return dict(id=access, branch_id=branch, version=body.version + 1)
