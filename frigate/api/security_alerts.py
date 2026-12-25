"""Named administrator operations for the optional security service."""

import logging
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import ValidationError
from ruamel.yaml import YAML, YAMLError

from frigate.api.auth import get_allowed_cameras_for_filter, require_role
from frigate.api.defs.tags import Tags
from frigate.api.learning import ReviewCommand, operate
from frigate.config import FrigateConfig
from frigate.security_alerts.config import (
    Mode,
    Seconds,
    SecurityAlertsConfig,
    Settings,
)
from frigate.security_alerts.feedback import Cause, Label, summarize
from frigate.security_alerts.policy import on_duty
from frigate.security_alerts.service import HEARTBEAT_FAILURES, SecurityService
from frigate.security_alerts.simulation import Situation, simulate
from frigate.security_alerts.store import Record
from frigate.security_alerts.summary import figures
from frigate.util.config import find_config_file

logger = logging.getLogger(__name__)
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


def running(request: Request) -> SecurityService:
    """Resolve the running dispatcher instance without creating new workers."""
    for comm in getattr(request.app.dispatcher, "comms", []):
        if isinstance(comm, SecurityService):
            return comm
    raise HTTPException(404, "Security alerts disabled")


def service(
    request: Request, actor: Annotated[str, Depends(operator)]
) -> SecurityService:
    """Give a named administrator full access."""
    return running(request)


@dataclass(frozen=True)
class Attendant:
    """A person allowed to work on incidents, and the cameras they may see."""

    svc: SecurityService
    actor: str
    cameras: frozenset[str] | None

    def sees(self, camera: str) -> bool:
        """Hide other cameras, and the equipment unless every camera is visible."""
        return self.cameras is None or camera in self.cameras


def is_responder(config: FrigateConfig, name: str) -> bool:
    """Tell whether an app account belongs to a configured responder."""
    return (
        config.security_alerts.enabled
        and config.auth.enabled
        and name.lower() not in ("", "anonymous", "viewer")
        and any(person.user == name for person in config.security_alerts.responders)
    )


async def attendant(
    request: Request,
    allowed: Annotated[list[str], Depends(get_allowed_cameras_for_filter)],
) -> Attendant:
    """Accept administrators and the accounts listed as responders."""
    config = request.app.frigate_config
    name = request.headers.get("remote-user", "").strip()
    if request.headers.get("remote-role") == "admin":
        actor = operator(request)
        return Attendant(running(request), actor, None)
    if not is_responder(config, name):
        raise HTTPException(403, "Incident responder required")
    complete = set(config.cameras) <= set(allowed)
    return Attendant(
        running(request),
        f"responder/{name}",
        None if complete else frozenset(allowed),
    )


Service = Annotated[SecurityService, Depends(service)]
Actor = Annotated[str, Depends(operator)]
ADMIN = [Depends(require_role(["admin"]))]
Person = Annotated[Attendant, Depends(attendant)]
IncidentId = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1000000)]


@router.post("/learning", dependencies=ADMIN)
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


def current_mode(svc: SecurityService) -> Record:
    """Describe the effective mode and who is on duty."""
    override = svc.repo.load("override")
    if override and override["until"] <= svc.clock():
        override = None
    primary, backup = on_duty(svc.config, svc.clock())
    return {
        "duty": {
            "primary": [person.name for person in primary],
            "backup": [person.name for person in backup],
        },
        "mode": svc.policy.mode(override),
        "override": override,
        "dry_run": svc.config.dry_run,
        "now": svc.clock(),
    }


@router.get("/mode")
def security_mode(person: Person) -> Record:
    """Return the effective schedule and any active temporary override.

    Administrators and incident responders only.
    """
    return current_mode(person.svc)


@router.post("/mode", dependencies=ADMIN)
def override_mode(body: Override, svc: Service, actor: Actor) -> Record:
    """Temporarily replace the schedule for up to one day."""
    value = {"mode": body.mode, "until": svc.clock() + body.ttl_seconds}
    with svc.repo.transaction():
        svc.repo.save("override", value)
        svc.repo.audit("", "override", actor, **value)
    return current_mode(svc)


@router.delete("/mode", dependencies=ADMIN)
def clear_mode(svc: Service, actor: Actor) -> Record:
    """End a temporary override and follow the schedule again."""
    with svc.repo.transaction():
        if svc.repo.load("override"):
            svc.repo.save("override", None)
            svc.repo.audit("", "override_cleared", actor)
    return current_mode(svc)


def scoped(person: Attendant) -> tuple[str, list[str]]:
    """Limit a query to the cameras this person may see."""
    if person.cameras is None:
        return "", []
    cameras = sorted(person.cameras)
    marks = ",".join("?" for _ in cameras)
    return f" AND json_extract(data,'$.camera') IN ({marks})", cameras


@router.get("/health")
def security_health(person: Person) -> Record:
    """Return latest health readings and debounced failures.

    Administrators and incident responders only.
    """
    svc = person.svc

    def visible(key: str) -> bool:
        kind, _, source = key.partition("/")
        return person.sees(source if kind.startswith("camera_") else "system")

    where, args = scoped(person)
    return {
        "signals": {k: v for k, v in svc.watch.status.copy().items() if visible(k)},
        "failed": sorted(filter(visible, svc.watch.failed.copy())),
        "open": svc.repo.rows(
            "SELECT count(*) AS n FROM incidents WHERE state NOT IN ('resolved','false_alarm')"
            + where,
            *args,
        )[0]["n"],
        "queued": svc.inbox.qsize(),
        "dropped": svc.dropped,
        "unlearned": sorted(
            name
            for name, guard in svc.guards.items()
            if not guard.references and person.sees(name)
        ),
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
    person: Person,
    limit: Limit = 25,
    offset: Offset = 0,
    status: Literal["all", "open", "closed"] = "all",
) -> list[Record]:
    """List recent incidents. Among the open ones, the unattended come first.

    Administrators and incident responders only.
    """
    svc = person.svc
    where = {
        "all": "TRUE",
        "open": "state NOT IN ('resolved','false_alarm')",
        "closed": "state IN ('resolved','false_alarm')",
    }[status]
    urgent = "state IN ('notified','escalated') DESC," if status == "open" else ""
    scope, args = scoped(person)
    items = svc.repo.rows(
        "SELECT id,scope,state,created,"
        "json_extract(data,'$.camera') AS camera,"
        "json_extract(data,'$.zone') AS zone,"
        "json_extract(data,'$.category') AS category,"
        "json_extract(data,'$.severity') AS severity "
        f"FROM incidents WHERE {where}{scope} "
        f"ORDER BY {urgent}created DESC,rowid DESC "
        "LIMIT ? OFFSET ?",
        *args,
        limit,
        offset,
    )
    for item in items:
        item["delivery"] = svc.repo.delivery(item["id"])
    return items


@router.get("/audit", dependencies=ADMIN)
def security_audit(svc: Service, limit: Limit = 25, offset: Offset = 0) -> list[Record]:
    """Include mode changes and suppressions without an incident."""
    return svc.repo.rows(
        "SELECT * FROM journal ORDER BY seq DESC LIMIT ? OFFSET ?", limit, offset
    )


def visible_incident(person: Attendant, incident_id: str) -> Record:
    """Answer the same for a missing incident and one on another camera."""
    try:
        item = person.svc.repo.get(incident_id)
    except KeyError as exc:
        raise HTTPException(404, "Incident not found") from exc
    if not person.sees(item["camera"]):
        raise HTTPException(404, "Incident not found")
    return item


@router.get("/incidents/{incident_id}", operation_id="securityIncidentDetail")
def incident_detail(incident_id: IncidentId, person: Person) -> Record:
    """Return transitions, evidence references and delivery state.

    Administrators and incident responders only.
    """
    svc = person.svc
    with svc.repo.lock:
        item = visible_incident(person, incident_id)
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
    person: Person,
) -> Record:
    """Record a human decision. Confirmation never dispatches emergency services.

    Administrators and incident responders only.
    """
    visible_incident(person, incident_id)
    if action == "deterrence" and not person.actor.startswith("admin/"):
        raise HTTPException(403, "Administrator required")
    try:
        person.svc.repo.action(incident_id, action, person.actor)
    except ValueError as exc:
        raise HTTPException(409, "Action unavailable") from exc
    return person.svc.repo.get(incident_id)


class Answer(Settings):
    """What an incident turned out to be."""

    label: Label
    cause: Cause | None = None


@router.put("/incidents/{incident_id}/label", operation_id="securityIncidentLabel")
def label_incident(incident_id: IncidentId, body: Answer, person: Person) -> Record:
    """Say or correct whether a closed incident was real. It is not reopened.

    Administrators and incident responders only.
    """
    visible_incident(person, incident_id)
    try:
        person.svc.repo.label(
            incident_id,
            body.label,
            body.cause if body.label == "false_alarm" else None,
            person.actor,
        )
    except ValueError as exc:
        raise HTTPException(409, "Close the incident first") from exc
    return person.svc.repo.get(incident_id)


@router.get("/feedback", dependencies=ADMIN)
def feedback(svc: Service) -> Record:
    """Count false alarms for each rule and suggest changes. Nothing is applied."""
    return summarize(svc.repo, svc.config)


@router.get("/summary", dependencies=ADMIN)
def daily_summary(svc: Service) -> Record:
    """Count the incidents and equipment problems of the last 24 hours."""
    return figures(svc.repo, svc.watch.failed.copy())


@router.post(
    "/test-notification",
    operation_id="securityTestNotification",
    dependencies=ADMIN,
)
def test_notification(svc: Service, actor: Actor) -> Record:
    """Queue a rate-limited test without voice escalation."""
    return {
        "id": svc.repo.detect("system", "", "test", "low", verify=False, actor=actor),
        "dry_run": svc.config.dry_run,
    }


class Draft(Settings):
    """Settings that may be unfinished, and a situation to try them on."""

    settings: dict[str, Any]
    case: Situation | None = None


def problems(exc: ValidationError) -> list[Record]:
    """Describe mistakes without echoing the rejected values."""
    return [
        {
            "field": ".".join(map(str, error["loc"])),
            "message": error["msg"].removeprefix("Value error, "),
        }
        for error in exc.errors(include_input=False, include_url=False)
    ]


@router.get("/settings", dependencies=ADMIN)
def saved_settings(request: Request, _: Actor) -> Record:
    """Return the saved settings, which apply after the next restart.

    Secrets are references to environment variables, never their values.
    """
    config: FrigateConfig = request.app.frigate_config
    current = config.security_alerts
    saved = current
    try:
        with open(find_config_file()) as file:
            raw = YAML(typ="safe").load(file) or {}
        saved = SecurityAlertsConfig.model_validate(raw.get("security_alerts") or {})
    except (OSError, YAMLError, ValidationError) as exc:
        logger.warning("Saved security settings unavailable (%s)", type(exc).__name__)
    return {
        "settings": saved.model_dump(mode="json"),
        "restart_required": saved != current,
        "running": current.enabled,
        "cameras": [
            {"name": name, "zones": list(camera.zones)}
            for name, camera in config.cameras.items()
        ],
    }


@router.post("/simulate", operation_id="securitySimulate", dependencies=ADMIN)
def simulation(request: Request, body: Draft, _: Actor) -> Record:
    """Check a draft and explain who it would tell. Nothing is saved or sent."""
    try:
        # A draft without its secrets can still be tried
        config = SecurityAlertsConfig.model_validate(
            {**body.settings, "enabled": False}
        )
    except ValidationError as exc:
        return {"problems": problems(exc), "outcome": None}
    found: list[Record] = []
    if body.settings.get("enabled"):
        try:
            ready = SecurityAlertsConfig.model_validate(body.settings)
            request.app.frigate_config.check_security_alerts(ready)
        except ValidationError as exc:
            found = problems(exc)
        except ValueError as exc:
            found = [{"field": "", "message": str(exc)}]
    return {
        "problems": found,
        "outcome": simulate(config, body.case) if body.case else None,
    }
