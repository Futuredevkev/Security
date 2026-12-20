"""Scoped commercial reporting and source diagnostics."""

from ..runtime import Runtime
from ..service import Refusal, Service, Session
from ..store import Row, Store
from .modules import controls
from .report import Window, history


def authorize(
    service: Service,
    store: Store,
    session: Session,
    installation: str,
    export: bool = False,
) -> tuple[Row, Row]:
    """Require the current commercial role and parent chain on every read."""
    actor = service.actor(store, session, write=export)
    limits = service.settings.insights
    device = store.find("installations", actor["organization_id"], installation)
    if (
        not limits
        or not device
        or actor["role"] not in {"owner", "admin", "manager"}
        or (actor["role"] == "manager" and actor["branch_id"] != device["branch_id"])
        or (export and (not limits.allow_export or actor["role"] != "owner"))
    ):
        raise Refusal(403, "forbidden")
    return actor, device


def report(
    runtime: Runtime, session: Session, window: Window, export: bool = False
) -> Row:
    """Use one snapshot for scope, calibration mode, rollups and anchors."""
    service = runtime.service
    with service.store() as store:
        actor, device = authorize(
            service, store, session, window.installation_id, export
        )
        limits = service.settings.insights
        assert limits
        org = actor["organization_id"]
        organization = store.find("organizations", org, org)
        assert organization
        selected = None
        if window.access_id:
            access = store.conn.execute(
                """SELECT name FROM access_revision WHERE organization_id=? AND installation_id=? AND access_id=? AND current=1""",
                (org, window.installation_id, window.access_id),
            ).fetchone()
            if not access:
                raise Refusal(404, "not_found")
            selected = access["name"]
        result = history(
            store.conn,
            org,
            window,
            organization["timezone"],
            limits.business_hour,
            limits.export_rows if export else 0,
            rates=bool(
                window.access_id
                and not controls(store, org, device["branch_id"], ["rates"])["rates"][
                    "paused"
                ]
            ),
        )
        if export:
            return result
        key = org, window.installation_id
        source = service.settings.mqtt
        bound = bool(source and (source.organization_id, source.installation_id) == key)
        enabled = bound and store.enabled(*key, service.source_id)
        adapter = runtime.adapter if enabled else None
        engine = runtime.engine if enabled else None
        status = adapter.status() if adapter else {}
        online = enabled and runtime.covered()
        occupancy = store.conn.execute(
            "SELECT * FROM occupancy WHERE organization_id=? AND installation_id=?", key
        ).fetchone()
        accesses = store.conn.execute(
            """SELECT access_id,version,camera,name,outside,inside,enabled,calibration,source=? AS compatible
            FROM access_revision WHERE organization_id=? AND installation_id=? AND current=1 ORDER BY name,access_id LIMIT 101 OFFSET ?""",
            (service.source_id, *key, window.access_offset),
        ).fetchall()
        live = bool(
            store.conn.execute(
                """SELECT 1 FROM access_revision WHERE organization_id=? AND installation_id=?
        AND source=? AND current=1 AND enabled=1 AND calibration=0 LIMIT 1""",
                (*key, service.source_id),
            ).fetchone()
        )
        owner = actor["role"] == "owner"
        result.update(
            device=device["name"],
            selected_access=selected,
            state=status.get("state", "disabled"),
            freshness=status.get("last_received_at"),
            degraded=not online,
            live=live,
            failures=engine.failures if engine else None,
            dropped=engine.buffer.dropped if engine else None,
            occupancy=occupancy["people"]
            if occupancy
            and occupancy["valid"]
            and online
            and live
            and not window.calibration
            else None,
            anchor_version=occupancy["version"] if occupancy else 0,
            anchor=occupancy["anchor"] if occupancy else None,
            cameras=source.cameras if owner and source and bound else [],
            export=owner and limits.allow_export,
            accesses=[
                dict(r) if owner else dict(access_id=r["access_id"], name=r["name"])
                for r in accesses[:100]
            ],
            more_accesses=len(accesses) > 100,
        )
        return result
