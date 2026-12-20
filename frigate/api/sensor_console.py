"""Authenticated per-installation telemetry and incident operations."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from frigate.api.auth import allow_any_authenticated
from frigate.api.defs.tags import Tags
from frigate.api.media_auth import check_camera_access
from frigate.security_alerts.config import Name, Settings
from frigate.security_alerts.store import Record
from sensors.bridge import Station
from sensors.contract import STATES, Signal
from sensors.lab import READ


def private(response: Response) -> None:
    """Prevent shared caching of installation data."""
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(
    prefix="/sensor-console",
    tags=[Tags.notifications],
    dependencies=[Depends(allow_any_authenticated()), Depends(private)],
)


class Decision(Settings):
    action: Literal["assign", "acknowledged", "resolved", "escalated"]
    detail: Name | None = None


class Exercise(Settings):
    device: Name
    capability: Name
    state: Name


def _allowed(request: Request) -> dict[str, Station]:
    config = request.app.frigate_config
    actor = request.headers.get("remote-user", "")
    role = request.headers.get("remote-role", "")
    if (
        not config.auth.enabled
        or actor.lower() in ("", "anonymous", "viewer")
        or (role != "admin" and role not in config.auth.roles)
    ):
        return {}
    for comm in getattr(getattr(request.app, "dispatcher", None), "comms", []):
        bridge = getattr(comm, "sensors", None)
        if bridge:
            return {
                key: s
                for key, s in bridge.stations.items()
                if actor in s.config.users
                and (
                    s.config.users[actor] == "gateway"
                    or all(
                        camera in config.cameras
                        and check_camera_access(role, camera, config)
                        for camera in s.config.cameras
                    )
                )
            }
    return {}


@router.get("/sites", operation_id="visible_sites")
def visible_sites(request: Request) -> list[Record]:
    """List only installations available to this named human account."""
    actor = request.headers.get("remote-user", "")
    return [
        dict(
            id=k, site=s.config.site.key, mode=s.config.mode, role=s.config.users[actor]
        )
        for k, s in _allowed(request).items()
        if s.config.users[actor] != "gateway"
    ]


@contextmanager
def _access(
    request: Request, site: str, *roles: str
) -> Iterator[tuple[Station, str, str]]:
    station = _allowed(request).get(site)
    if station is None:
        raise HTTPException(404, "Installation unavailable")
    actor = request.headers["remote-user"]
    role = station.config.users[actor]
    if role not in roles:
        raise HTTPException(403, "Permission required")
    with station.lock:
        try:
            yield station, station.token(actor, role), actor
        except PermissionError as exc:
            raise HTTPException(403, "Permission required") from exc
        except KeyError as exc:
            raise HTTPException(404, "Resource unavailable") from exc
        except ValueError as exc:
            raise HTTPException(409, "Invalid reading or transition") from exc
        except OverflowError as exc:
            raise HTTPException(429, "Capacity reached") from exc
        except sqlite3.Error as exc:
            raise HTTPException(503, "Store unavailable") from exc


@router.get("/{site}/status", operation_id="sensor_status")
def sensor_status(request: Request, site: Name) -> Record:
    """Return freshness and recent activity with open cases independent of traffic."""
    with _access(request, site, *READ, "installer") as (s, token, actor):
        lab = s.lab
        result = lab.status(token)
        role = s.config.users[actor]
        for device in result["devices"]:
            # Motion edges do not constitute a periodic camera heartbeat.
            if (
                device["capability"] == "video"
                and device["availability"] == "offline"
                and device["state"] != "offline"
            ):
                device["availability"] = "unknown"
            if s.config.mode == "simulation":
                device["states"] = sorted(
                    STATES.get(device["capability"], {"alarm", "normal"})
                )
        result["timeline"] = lab.timeline(token) if role in READ else []
        result["cases"] = (
            lab.repo.rows("""SELECT id,state,created,json_extract(data,'$.category') AS cause,
        json_extract(data,'$.zone') AS area,json_extract(data,'$.severity') AS priority,
        json_extract(value,'$') AS assigned, EXISTS(SELECT 1 FROM evidence WHERE incident=id) AS video
        FROM incidents LEFT JOIN settings ON key='assigned/'||id
        WHERE state!='resolved' AND id NOT IN (SELECT id FROM frozen) ORDER BY created DESC LIMIT 201""")
            if role in READ
            else []
        )
        result["frozen"] = lab.repo.rows("SELECT count(*) AS total FROM frozen")[0][
            "total"
        ]
        result["operators"] = (
            [u for u, r in s.config.users.items() if r in ("operator", "supervisor")]
            if role in ("operator", "supervisor")
            else []
        )
        return result


@router.post("/{site}/simulate", operation_id="simulate_reading")
def simulate_reading(request: Request, site: Name, body: Exercise) -> str:
    """Generate one edge only in a dedicated simulation store."""
    with _access(request, site, "operator", "supervisor", "installer") as (s, _, actor):
        if s.config.mode != "simulation":
            raise PermissionError
        with s.lab.repo.transaction():
            s.lab.repo.audit("", "exercise", actor, device=body.device)
        return s.generate(body.device, body.capability, body.state, s.lab.clock())


@router.post("/{site}/readings", operation_id="sensor_reading")
def sensor_reading(
    request: Request, site: Name, body: Signal, retained: bool = False
) -> str:
    """Accept a normalized frame from an explicitly enrolled monitor gateway."""
    with _access(request, site, "gateway") as (s, _, actor):
        if s.config.mode != "monitor":
            raise PermissionError
        return s.submit(body, actor, retained)


@router.post("/{site}/incidents/{incident}", operation_id="sensor_decision")
def sensor_decision(
    request: Request, site: Name, incident: Name, body: Decision
) -> None:
    """Apply a checked decision with a current, installation-local assignee."""
    with _access(request, site, "operator", "supervisor") as (s, token, _):
        if body.action == "assign":
            target = body.detail or ""
            role = s.config.users.get(target)
            if role not in ("operator", "supervisor"):
                raise PermissionError
            s.token(target, role)
        s.lab.decide(token, incident, body.action, body.detail or "")


@router.get("/{site}/incidents/{incident}", operation_id="sensor_history")
def sensor_history(request: Request, site: Name, incident: Name) -> Record:
    """Read the journal and preview jobs without media or transport metadata."""
    with _access(request, site, *READ) as (s, token, _):
        return dict(
            history=s.lab.history(token, incident),
            readings=s.lab.repo.rows(
                "SELECT device,capability,observed,priority,verdict,version FROM readings WHERE incident=? ORDER BY n DESC LIMIT 64",
                incident,
            ),
            jobs=s.lab.repo.rows(
                "SELECT channel,status,attempts FROM jobs WHERE incident=?", incident
            ),
        )


@router.post("/{site}/incidents/{incident}/evidence", operation_id="sensor_evidence")
def sensor_evidence(request: Request, site: Name, incident: Name) -> list[Record]:
    """Audit access to authorized motion references only."""
    with _access(request, site, "operator", "supervisor") as (s, token, _):
        return s.lab.evidence(token, incident)


@router.post("/{site}/export", operation_id="sensor_export")
def sensor_export(request: Request, site: Name) -> list[Record]:
    """Audit export of up to 200 installation readings."""
    with _access(request, site, "auditor", "owner") as (s, token, _):
        return s.lab.timeline(token, export=True)
