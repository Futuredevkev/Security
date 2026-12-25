"""Named administrator operations for the optional security service."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response

from frigate.api.defs.tags import Tags
from frigate.api.learning import ReviewCommand, operate
from frigate.security_alerts.config import Mode, Seconds, Settings
from frigate.security_alerts.service import HEARTBEAT_FAILURES, SecurityService
from frigate.security_alerts.store import Record

router = APIRouter(prefix="/security-alerts", tags=[Tags.notifications])


class Override(Settings):
    mode: Mode
    ttl_seconds: Seconds


def operator(request: Request) -> str:
    """Reject internal anonymous admin requests and unauthenticated proxies."""
    name = request.headers.get("remote-user", "").strip()
    if (
        request.headers.get("remote-role") != "admin"
        or name.lower() in ("", "anonymous", "viewer")
        or not request.app.frigate_config.auth.enabled
    ):
        raise HTTPException(403, "Named administrator required")
    return f"admin/{name}"


def service(
    request: Request, actor: Annotated[str, Depends(operator)]
) -> SecurityService:
    """Resolve the running dispatcher instance without creating new workers."""
    for comm in getattr(request.app.dispatcher, "comms", []):
        if isinstance(comm, SecurityService):
            return comm
    raise HTTPException(404, "Security alerts disabled")


Service = Annotated[SecurityService, Depends(service)]
Actor = Annotated[str, Depends(operator)]
IncidentId = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1000000)]


@router.post("/learning")
def review_learning(
    request: Request,
    response: Response,
    body: ReviewCommand,
    svc: Service,
    actor: Actor,
) -> Record:
    """Review local dry-run examples and manage isolated candidate versions."""
    response.headers["Cache-Control"] = "private, no-store"
    return operate(request, svc, actor, body)


@router.get("/mode")
def security_mode(svc: Service) -> Record:
    """Return the effective schedule and any active temporary override."""
    override = svc.repo.load("override")
    if override and override["until"] <= svc.clock():
        override = None
    return {
        "mode": svc.policy.mode(override),
        "override": override,
        "dry_run": svc.config.dry_run,
        "now": svc.clock(),
    }


@router.post("/mode")
def override_mode(body: Override, svc: Service, actor: Actor) -> Record:
    """Temporarily replace the schedule for up to one day."""
    value = {"mode": body.mode, "until": svc.clock() + body.ttl_seconds}
    with svc.repo.transaction():
        svc.repo.save("override", value)
        svc.repo.audit("", "override", actor, **value)
    return security_mode(svc)


@router.delete("/mode")
def clear_mode(svc: Service, actor: Actor) -> Record:
    """End a temporary override and follow the schedule again."""
    with svc.repo.transaction():
        if svc.repo.load("override"):
            svc.repo.save("override", None)
            svc.repo.audit("", "override_cleared", actor)
    return security_mode(svc)


@router.get("/health")
def security_health(svc: Service) -> Record:
    """Return latest health readings and debounced failures."""
    return {
        "signals": svc.watch.status.copy(),
        "failed": sorted(svc.watch.failed.copy()),
        "open": svc.repo.rows(
            "SELECT count(*) AS n FROM incidents WHERE state NOT IN ('resolved','false_alarm')"
        )[0]["n"],
        "queued": svc.inbox.qsize(),
        "dropped": svc.dropped,
        "undelivered": svc.repo.unresolved("undelivered"),
        "unattended": svc.repo.unresolved("unattended"),
        "heartbeat": {
            "sent": svc.heartbeat_sent,
            "failing": svc.heartbeat_failures >= HEARTBEAT_FAILURES,
        }
        if svc.config.heartbeat and not svc.config.dry_run
        else None,
    }


@router.get("/incidents")
def incidents(
    svc: Service,
    limit: Limit = 25,
    offset: Offset = 0,
    status: Literal["all", "open", "closed"] = "all",
) -> list[Record]:
    """List incidents in reverse chronological order."""
    where = {
        "all": "",
        "open": "WHERE state NOT IN ('resolved','false_alarm')",
        "closed": "WHERE state IN ('resolved','false_alarm')",
    }[status]
    items = svc.repo.rows(
        "SELECT id,scope,state,created,"
        "json_extract(data,'$.camera') AS camera,"
        "json_extract(data,'$.zone') AS zone,"
        "json_extract(data,'$.category') AS category,"
        "json_extract(data,'$.severity') AS severity "
        f"FROM incidents {where} ORDER BY created DESC,rowid DESC LIMIT ? OFFSET ?",
        limit,
        offset,
    )
    for item in items:
        item["delivery"] = svc.repo.delivery(item["id"])
    return items


@router.get("/audit")
def security_audit(svc: Service, limit: Limit = 25, offset: Offset = 0) -> list[Record]:
    """Include mode changes and suppressions without an incident."""
    return svc.repo.rows(
        "SELECT * FROM journal ORDER BY seq DESC LIMIT ? OFFSET ?", limit, offset
    )


@router.get("/incidents/{incident_id}", operation_id="securityIncidentDetail")
def incident_detail(incident_id: IncidentId, svc: Service) -> Record:
    """Return transitions, evidence references and delivery state."""
    with svc.repo.lock:
        try:
            item = svc.repo.get(incident_id)
        except KeyError as exc:
            raise HTTPException(404, "Incident not found") from exc
        item["delivery"] = svc.repo.delivery(incident_id)
        item["now"] = svc.clock()
        item["recording"] = svc.repo.recording(incident_id)
        item["export"] = (
            svc.evidence.available(incident_id)
            if svc.evidence and item["recording"] == "sent"
            else None
        )
        item["history"] = svc.repo.rows(
            "SELECT * FROM journal WHERE incident=? ORDER BY seq", incident_id
        )
        item["deliveries"] = svc.repo.rows(
            "SELECT * FROM jobs WHERE incident=?", incident_id
        )
        return item


@router.post("/incidents/{incident_id}/{action}", operation_id="securityIncidentAction")
def incident_action(
    incident_id: IncidentId,
    action: Literal[
        "ack", "false_alarm", "confirm_threat", "resolve", "silence", "deterrence"
    ],
    svc: Service,
    actor: Actor,
) -> Record:
    """Record a human decision. Confirmation never dispatches emergency services."""
    try:
        svc.repo.action(incident_id, action, actor)
    except KeyError as exc:
        raise HTTPException(404, "Incident not found") from exc
    except ValueError as exc:
        raise HTTPException(409, "Action unavailable") from exc
    return svc.repo.get(incident_id)


@router.post("/test-notification", operation_id="securityTestNotification")
def test_notification(svc: Service, actor: Actor) -> Record:
    """Queue a rate-limited test without voice escalation."""
    return {
        "id": svc.repo.detect("system", "", "test", "low", verify=False, actor=actor),
        "dry_run": svc.config.dry_run,
    }
