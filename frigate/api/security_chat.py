"""Bounded local reads for the administrator Chat page."""

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum
from math import isfinite
from pathlib import Path
from statistics import median
from threading import BoundedSemaphore
from typing import Any, TypeGuard, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException, Request
from joserfc import jwt
from joserfc.errors import JoseError
from peewee import DatabaseError
from pydantic import BaseModel, ConfigDict, Field

from frigate.api import SENSORS_INSTALLED, security_alerts
from frigate.api.media_auth import check_camera_access
from frigate.const import RECORD_DIR
from frigate.models import Event, Recordings
from local_ai import Domain, Failure, Health, Plan, Planner, Scope

if SENSORS_INSTALLED:
    from frigate.api import sensor_console

logger = logging.getLogger(__name__)
Row = dict[str, Any]
# Hold a slot until the worker actually returns, even if the HTTP task exits.
_READERS = BoundedSemaphore(2)


class Question(BaseModel):
    """No transcript, free-form tool arguments or client grants."""

    model_config = ConfigDict(extra="forbid", strict=True)
    question: str = Field(default="", max_length=256)
    timezone: str = Field(default="UTC", max_length=64, pattern=r"^[A-Za-z0-9_+/-]+$")
    revision: str = Field(default="", max_length=64)
    conversation: str = Field(default="new", pattern=r"^[a-zA-Z0-9-]{1,48}$")
    anchor: str = Field(default="", max_length=64, pattern=r"^[a-zA-Z0-9_.-]*$")
    night: bool = False


class Read(StrEnum):
    EVENTS = "events"
    HEALTH = "health"
    ALARMS = "alarms"
    SENSORS = "sensors"
    SIMILAR = "similar"
    QUALITY = "quality"
    PATTERNS = "patterns"
    STORAGE = "storage"
    COVERAGE = "coverageMatrix"
    IMAGE = "imageHealth"
    PLAN = "placement"
    CLARIFY = "clarify"


def _normalize(text: str) -> str:
    return " ".join(
        re.findall(
            "[a-z0-9]+",
            unicodedata.normalize("NFKD", text.lower())
            .encode("ascii", "ignore")
            .decode(),
        )
    )


def interpret(question: str, cameras: Row) -> tuple[Read, list[str], str]:
    """Resolve only supported requests and unambiguous camera or zone names."""
    q = _normalize(question)
    all_names = sorted(cameras)
    unclear: tuple[Read, list[str], str] = (Read.CLARIFY, [], "")
    if re.search(
        r"\b(no|not|never|don|except|sin|excepto|ventas?|sales|arm|disarm|open|close|abri|apaga|desarma|arma|enciende|send|call|llama|vigila|track|who|quien|ignore|ignora|stop|delete|borra|disable|yesterday|ayer|tomorrow|manana)\b",
        q,
    ):
        return unclear
    if q in ("salud de imagen", "image health"):
        return Read.IMAGE, all_names, ""
    if q in ("ubicacion propuesta", "proposed placement"):
        return Read.PLAN, all_names, ""
    if q in ("cobertura por zona", "zone coverage"):
        return Read.COVERAGE, all_names, ""
    if q in ("incidentes recurrentes", "recurring incidents"):
        return Read.PATTERNS, all_names, ""
    if q in ("presion de almacenamiento", "storage pressure"):
        return Read.STORAGE, all_names, ""
    # Unsupported hours must not silently broaden a request.
    hours = re.findall(r"\b[0-9]+\b", q)
    if hours and (
        hours not in (["22", "6"], ["22", "00", "06", "00"], ["22", "06"])
        or not ("anoche" in q or "last night" in q)
    ):
        return unclear
    for kind, pattern in [
        (Read.QUALITY, r"false alarms?|falsas? alarmas?|alarmas? falsas?"),
        (Read.SIMILAR, r"similar|parecidos?|similares"),
        (Read.SENSORS, r"sensores?|sensors?|panel"),
        (Read.ALARMS, r"alarmas?|alarms?|incidentes?|incidents?|timeline|cronologia"),
        (
            Read.HEALTH,
            r"recording|recordings|record|grabando|grabacion|grabaciones|cameras?|camaras?|zones?|zonas?|health",
        ),
        (
            Read.EVENTS,
            r"events?|eventos?|anoche|last night|only|solo|detecciones|detections",
        ),
    ]:
        if re.search(rf"\b({pattern})\b", q):
            break
    else:
        return unclear
    matches = [(name, "") for name in all_names if f" {_normalize(name)} " in f" {q} "]
    matches += [
        (name, z)
        for name in all_names
        for z in cameras[name].zones
        if f" {_normalize(z)} " in f" {q} "
    ]
    if kind in (Read.ALARMS, Read.SENSORS, Read.QUALITY, Read.SIMILAR):
        if matches or re.search(r"\b(only|solo|anoche|last night)\b", q):
            return unclear
        return kind, all_names, ""
    if len(matches) == 1:
        name, zone = matches[0]
        return kind, [name], zone
    if matches or re.search(r"\b(only|solo|en|at|in|from the|entrada|deposito)\b", q):
        return unclear
    return kind, all_names, ""


def session_revision(request: Request, review: str = "") -> str:
    """Check live authority and return an opaque binding to this session."""
    actor = security_alerts.operator(request)
    config = request.app.frigate_config
    token = request.headers.get("authorization", "").removeprefix(
        "Bearer "
    ) or request.cookies.get(config.auth.cookie_name, "")
    try:
        claims = jwt.decode(token, request.app.jwt_token, algorithms=["HS256"]).claims
        session = request.app.user_sessions.get(request.headers["remote-user"])
        if (
            not session
            or session[0] != "admin"
            or claims["sub"] != request.headers["remote-user"]
            or int(claims["exp"]) <= time.time()
            or int(claims["iat"]) < (session[1] or 0)
        ):
            raise HTTPException(403)
    except (JoseError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(403) from exc
    cameras = {
        name: sorted(cam.zones)
        for name, cam in config.cameras.items()
        if check_camera_access("admin", name, config)
    }
    if len(cameras) != len(config.cameras):
        raise HTTPException(403)
    return hashlib.sha256(
        json.dumps(
            [
                actor,
                token,
                session,
                cameras,
                sensor_console.visible_sites(request) if SENSORS_INSTALLED else [],
                review,
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def _continuity(edges: dict[float, int], start: float, end: float) -> Row:
    """Measure union and overlap of finalized recordings from distinct views."""
    active = 0
    last = start
    missing = redundant = longest = running = 0.0
    recovered = None
    for stamp in sorted(set(edges) | {end}):
        duration = stamp - last
        if not active:
            missing += duration
            running += duration
            longest = max(longest, running)
        elif active >= 2:
            redundant += duration
        active += edges.get(stamp, 0)
        if active and running and stamp < end:
            recovered = stamp
            running = 0
        last = stamp
    return dict(
        missingSeconds=round(missing, 3),
        longestGapSeconds=round(longest, 3),
        trailingGapSeconds=round(running, 3),
        lastResumed=recovered,
        redundantSeconds=round(redundant, 3),
    )


def _coverage(
    name: str, start: float, end: float, edges: dict[float, int] | None = None
) -> Row:
    # Peewee stubs retain the model type after tuples() and dicts().
    segments = cast(
        list[tuple[float, float]],
        list(
            Recordings.select(Recordings.start_time, Recordings.end_time)
            .where(
                Recordings.camera == name,
                Recordings.stream_type == "main",
                Recordings.start_time < end,
                Recordings.end_time > start,
            )
            .order_by(Recordings.start_time)
            .limit(5001)
            .tuples()
        ),
    )
    result = dict(
        camera=name,
        segments=min(len(segments), 5000),
        limited=len(segments) > 5000,
        missingSeconds=None,
    )
    if result["limited"] or end <= start:
        return result
    cursor = start
    points: dict[float, int] = {}
    for left, right in segments:
        if not _metric(left) or not _metric(right) or right <= left:
            return result
        left = max(left, cursor)
        right = min(right, end)
        if right <= left:
            continue
        points[left] = points.get(left, 0) + 1
        points[right] = points.get(right, 0) - 1
        cursor = right
    if edges is not None:
        edges.update(points)
    stats = _continuity(points, start, end)
    del stats["redundantSeconds"]
    return {**result, **stats}


def _zone_events(
    camera: str, start: float, end: float
) -> tuple[dict[str, float], bool]:
    """Find recent object evidence without exposing event or subject identifiers."""
    events = list(
        Event.select(
            Event.start_time,
            Event.zones,
            Event.false_positive,
            Event.data["type"].cast("text").alias("kind"),
        )
        .where(
            Event.camera == camera, Event.start_time >= start, Event.start_time < end
        )
        .order_by(Event.start_time.desc())
        .limit(257)
        .tuples()
    )
    latest: dict[str, float] = {}
    for stamp, zones, rejected, kind in cast(
        list[tuple[float, object, bool, str]], events[:256]
    ):
        if rejected is not False or kind != "object" or not isinstance(zones, list):
            continue
        for zone in zones:
            if isinstance(zone, str):
                latest.setdefault(zone, stamp)
    return latest, len(events) > 256


def _area_recordings(
    rows: list[Row], timelines: dict[str, dict[float, int]], start: float, end: float
) -> None:
    """Combine only the returned views of the same verified monitor area."""
    groups: dict[tuple[str, str], list[Row]] = {}
    for row in rows:
        if "site" in row:
            groups.setdefault((row["site"], row["area"]), []).append(row)
    for group in groups.values():
        if any(row["missingSeconds"] is None for row in group):
            continue
        points: dict[float, int] = {}
        for row in group:
            for stamp, delta in timelines[row["camera"]].items():
                points[stamp] = points.get(stamp, 0) + delta
        stats = _continuity(points, start, end)
        for row in group:
            row.update(
                areaViews=len(group),
                areaMissingSeconds=stats["missingSeconds"],
                redundantSeconds=stats["redundantSeconds"],
                areaLastResumed=stats["lastResumed"],
                areaTrailingSeconds=stats["trailingGapSeconds"],
            )


def _events(request: Request, body: Question, result: Row) -> None:
    names = result["cameras"]
    start, end = result["start"], result["end"] or result["cutoff"]
    query = Event.select(
        Event.id,
        Event.camera,
        Event.label,
        Event.start_time,
        Event.zones,
        Event.has_clip,
    ).where(Event.camera.in_(names), Event.start_time < end)
    if result["kind"] == Read.SIMILAR:
        context = request.app.embeddings
        if not request.app.frigate_config.semantic_search.enabled or context is None:
            result["status"] = "index"
            return
        if not body.anchor or not query.where(Event.id == body.anchor).exists():
            result["status"] = "anchor"
            return
        # search_thumbnail generates embeddings on a miss. Never do that here.
        vector = context.db.execute_sql(
            "SELECT thumbnail_embedding FROM vec_thumbnails WHERE id=?", [body.anchor]
        ).fetchone()
        if not vector:
            result["status"] = "index"
            return
        hits = context.db.execute_sql(
            "SELECT id,distance FROM vec_thumbnails WHERE thumbnail_embedding MATCH ? AND k=100",
            [vector[0]],
        ).fetchall()
        scores = {key: distance for key, distance in hits if key != body.anchor}
        rows = sorted(
            cast(list[Row], list(query.where(Event.id.in_(list(scores))).dicts())),
            key=lambda row: scores[row["id"]],
        )
        result["start"] = None
        result["anchor"] = body.anchor
        result["limited"] = len(hits) >= 100
    else:
        query = query.where(Event.start_time >= start)
        if result["zone"]:
            query = query.where(
                Event.zones.cast("text").contains(json.dumps(result["zone"]))
            )
        rows = cast(
            list[Row],
            list(query.order_by(Event.start_time.desc(), Event.id).limit(31).dicts()),
        )
    result["limited"] |= len(rows) > 30
    for row in rows[:30]:
        if re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", row["id"]) and (
            not result["zone"] or result["zone"] in row["zones"]
        ):
            result["rows"].append(
                dict(
                    event=row["id"],
                    camera=row["camera"],
                    label=row["label"],
                    observed=row["start_time"],
                    clip=row["has_clip"],
                    zones=", ".join(row["zones"])[:256],
                )
            )


def _battery(device: Row, timeline: list[Row]) -> Row:
    """Use only a contiguous run of live samples from the current device and area."""
    from sensors.contract import METRICS

    unknown = dict(batteryPct=None, batteryLowMinutes=None)
    value = device.get("value")
    if (
        device.get("quality") != "synced"
        or device.get("availability") != "online"
        or device.get("verdict") != "live"
        or device.get("unit") != "percent"
        or not _metric(value)
        or value > 100
    ):
        return unknown
    samples: list[tuple[float, float]] = []
    version = None
    for entry in timeline[:200]:
        if entry["device"] != device["device"] or entry["capability"] != "battery":
            continue
        observed = entry["observed"]
        level = entry["value"]
        if (
            entry["area"] != device["area"]
            or entry["verdict"] != "live"
            or entry["unit"] != "percent"
            or not _metric(observed)
            or not _metric(level)
            or level > 100
        ):
            break
        if not samples:
            version = entry["version"]
            if observed != device.get("source_utc") or level != value:
                break
        elif (
            version != entry["version"]
            or not 0 < samples[-1][0] - observed <= 3600
            or level < samples[-1][1]
        ):
            break
        samples.append((observed, level))
        if len(samples) == 12:
            break
    limit = METRICS["battery"][3]
    minutes = None
    if limit is not None and value <= limit:
        minutes = 0.0
    elif (
        limit is not None
        and len(samples) >= 5
        and samples[0][0] - samples[-1][0] >= 3600
    ):
        rate = median(
            (b[1] - a[1]) / (a[0] - b[0]) for a, b in zip(samples, samples[1:])
        )
        if rate > 0 and (value - limit) / rate <= 86400:
            minutes = round((value - limit) / rate / 60, 1)
    return dict(batteryPct=value, batteryLowMinutes=minutes)


def _sensors(request: Request, result: Row, check: Callable[[], None]) -> None:
    sites = sensor_console.visible_sites(request) if SENSORS_INSTALLED else []
    if not sites:
        result["sensorStatus"] = (
            "denied"
            if any(getattr(c, "sensors", None) for c in request.app.dispatcher.comms)
            else "absent"
        )
        return
    for site in sites:
        check()
        status = sensor_console.sensor_status(request, site["id"])
        source = dict(site=site["id"], mode=site["mode"])
        if result["kind"] == Read.SENSORS:
            result["rows"].append(
                dict(**source, queueDepth=status["depth"], queueLag=status["lag"])
            )
        if result["kind"] == Read.SENSORS or site["role"] != "installer":
            result["rows"].extend(
                {
                    **source,
                    **(
                        _battery(d, status["timeline"])
                        if d["capability"] == "battery"
                        else {}
                    ),
                    **{
                        key: d[key]
                        for key in (
                            "device",
                            "area",
                            "capability",
                            "availability",
                            "age",
                            "state",
                        )
                    },
                }
                for d in status["devices"][:32]
                if result["kind"] == Read.SENSORS
                or d["availability"] == "offline"
                or d["state"] in ("fault", "tamper", "offline")
            )
            result["limited"] |= len(status["devices"]) > 32
        if result["kind"] == Read.ALARMS:
            if site["role"] == "installer":
                result["sensorStatus"] = "denied"
                continue
            for case in status["cases"][:10]:
                result["rows"].append(
                    dict(
                        **source,
                        incident=case["id"],
                        area=case["area"],
                        rule=case["cause"],
                        state=case["state"],
                        observed=case["created"],
                        motion=bool(case["video"]),
                    )
                )
            result["limited"] |= len(status["cases"]) > 10
        previous: dict[tuple[str, str], str] = {}
        for entry in reversed(status["timeline"][:20]):
            key = entry["device"], entry["capability"]
            signal = entry["signal"]
            conflict = (
                entry["verdict"] == "late"
                and key in previous
                and previous[key] != signal
            )
            if entry["verdict"] == "live":
                previous[key] = signal
            result["rows"].append(
                {
                    **source,
                    "conflict": conflict,
                    **{
                        key: entry[key]
                        for key in (
                            "incident",
                            "device",
                            "area",
                            "observed",
                            "received",
                            "signal",
                            "verdict",
                            "version",
                        )
                    },
                }
            )
        result["limited"] |= len(status["timeline"]) > 20


def _metric(value: object) -> TypeGuard[float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 <= value <= 2**53
        and isfinite(value)
    )


def _since_restart(history: list[Row]) -> list[Row]:
    """Limit trend calculation to the latest uninterrupted uptime sequence."""
    samples = history[-30:]
    last = None
    for i in reversed(range(len(samples))):
        item = samples[i]
        service = item.get("service") if isinstance(item, dict) else None
        uptime = service.get("uptime") if isinstance(service, dict) else None
        if last is not None and (not _metric(uptime) or uptime > last):
            return samples[i + 1 :]
        last = uptime if _metric(uptime) else None
    return samples


def _detector_trend(history: list[Row], key: str, pid: object) -> Row:
    """Estimate process memory pressure only for a single continuous PID."""
    points: list[tuple[float, float]] = []
    for item in history:
        service = item.get("service") if isinstance(item, dict) else None
        detectors = item.get("detectors") if isinstance(item, dict) else None
        detector = detectors.get(key) if isinstance(detectors, dict) else None
        if (
            not isinstance(detector, dict)
            or not isinstance(service, dict)
            or detector.get("pid") != pid
        ):
            points.clear()
            continue
        stamp = service.get("last_updated")
        value = detector.get("mem")
        if isinstance(value, str) and re.fullmatch(
            r"[0-9]{1,3}(?:[.][0-9]{1,4})?", value
        ):
            value = float(value)
        if not _metric(stamp) or not _metric(value) or value > 100:
            points.clear()
            continue
        if points and not 0 < stamp - points[-1][0] <= 120:
            points.clear()
        points.append((stamp, value))
    memory = points[-1][1] if points else None
    minutes = None
    if memory is not None and _metric(pid) and pid > 0 and len(points) >= 5:
        slope = median(
            (b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(points, points[1:])
        )
        if memory >= 90:
            minutes = 0.0
        elif slope > 0 and (90 - memory) / slope <= 3600:
            minutes = round((90 - memory) / slope / 60, 1)
    return dict(memoryPct=memory, memoryPressureMinutes=minutes)


def _storage(history: list[Row], result: Row, now: float) -> None:
    points: list[tuple[float, float, float]] = []
    history = _since_restart(history)
    for item in history:
        service = item.get("service") if isinstance(item, dict) else None
        storage = service.get("storage") if isinstance(service, dict) else None
        disk = storage.get(RECORD_DIR) if isinstance(storage, dict) else None
        if not isinstance(disk, dict) or not isinstance(service, dict):
            points.clear()
            continue
        stamp, free, total = (
            service.get("last_updated"),
            disk.get("free"),
            disk.get("total"),
        )
        if (
            not _metric(stamp)
            or not _metric(free)
            or not _metric(total)
            or not 0 <= free <= total
            or total <= 0
        ):
            points.clear()
            continue
        if points and (
            not 0 < stamp - points[-1][0] <= 120
            or free > points[-1][1]
            or total != points[-1][2]
        ):
            points.clear()
        points.append((stamp, free, total))
    if not points or not 0 <= now - points[-1][0] <= 120:
        result["status"] = "unknown"
        return
    stamp, free, total = points[-1]
    reserve = total / 10
    slopes = [(a[1] - b[1]) / (b[0] - a[0]) for a, b in zip(points, points[1:])]
    rate = median(slopes) if len(slopes) >= 4 else 0
    errors = [
        abs((median(slopes[:i]) - slopes[i]) * (points[i + 1][0] - points[i][0]))
        for i in range(4, len(slopes))
    ]
    minutes = (
        0
        if free <= reserve
        else round((free - reserve) / rate / 60, 1)
        if rate > 0
        else None
    )
    result["rows"].append(
        dict(
            start=points[0][0],
            end=stamp,
            total=len(points),
            freeMiB=free,
            pressureMinutes=minutes,
            freeMaeMiB=round(sum(errors) / len(errors), 2) if errors else None,
            full=free == 0,
            retentionUnmet=history[-1]["service"].get("retention_unmet"),
        )
    )
    detectors = history[-1].get("detectors")
    if isinstance(detectors, dict):
        for key in sorted(detectors)[:8]:
            detector = detectors[key]
            if isinstance(detector, dict):
                heat = detector.get("temperature")
                result["rows"].append(
                    dict(
                        detector=key,
                        updated=stamp,
                        temperatureC=heat if _metric(heat) else None,
                        **_detector_trend(history, key, detector.get("pid")),
                    )
                )


def _recorded_rate(
    camera: str, hour: int, end: datetime, count: int, check: Callable[[], None]
) -> float | None:
    # Only normalize complete comparable local hours, never substitute uptime.
    if hour == end.hour and (end.minute or end.second or end.microsecond):
        return None
    for offset in range(7):
        check()
        start = (end - timedelta(days=offset + int(hour >= end.hour))).replace(
            hour=hour, minute=0, second=0, microsecond=0
        )
        stop = start + timedelta(hours=1)
        if (
            stop.timestamp() - start.timestamp() != 3600
            or start.replace(fold=1).timestamp() != start.timestamp()
        ):
            return None
        if (
            _coverage(camera, start.timestamp(), stop.timestamp())["missingSeconds"]
            != 0
        ):
            return None
    return round(count / 7, 3)


def _evidence(case: Row, result: Row) -> str | None:
    event = case.get("event")
    valid = (
        event
        and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", event)
        and Event.select()
        .where(
            Event.id == event,
            Event.camera == case["camera"],
            Event.camera.in_(result["cameras"]),
        )
        .exists()
    )
    return str(event) if valid else None


def _opportunities(
    signals: list[Row],
    confirmations: list[float],
    hour: int,
    split: datetime,
    end: datetime,
    seconds: int,
) -> Row:
    """Match observed edges to confirmations once, without crossing the holdout."""
    start = (split - timedelta(days=7)).timestamp()
    stop = end.timestamp()
    boundary = split.timestamp()
    versions: set[str] = set()
    edges: list[list[float]] = [[], []]
    for entry in sorted(signals, key=lambda x: x["observed"]):
        stamp = entry["observed"]
        if not start <= stamp < stop:
            continue
        if datetime.fromtimestamp(stamp, end.tzinfo).hour != hour:
            continue
        if (
            entry["verdict"] != "live"
            or abs(entry["received"] - stamp) > seconds
            or entry["received"] >= stop
            or (entry["received"] < boundary) != (stamp < boundary)
        ):
            return {}
        versions.add(entry["version"])
        if entry["signal"] not in ("open", "active"):
            continue
        bucket = edges[int(stamp >= boundary)]
        if not bucket or stamp - bucket[-1] > seconds:
            bucket.append(stamp)
    if len(versions) != 1 or any(len(group) < 2 for group in edges):
        return {}
    result: Row = dict(opportunitySeconds=seconds)
    for index, prefix in enumerate(("previous", "current")):
        cases = [t for t in confirmations if int(t >= boundary) == index]
        # Earliest eligible pair wins. Both lists are chronological.
        cursor = signal_first = incident_first = simultaneous = 0
        for edge in edges[index]:
            while cursor < len(cases) and cases[cursor] < edge - seconds:
                cursor += 1
            if cursor == len(cases) or cases[cursor] > edge + seconds:
                continue
            signal_first += int(edge < cases[cursor])
            incident_first += int(edge > cases[cursor])
            simultaneous += int(edge == cases[cursor])
            cursor += 1
        count = len(edges[index])
        matched = signal_first + incident_first + simultaneous
        result[prefix + "Opportunities"] = count
        result[prefix + "MatchedPct"] = round(100 * matched / count, 1)
        result[prefix + "SignalFirst"] = signal_first
        result[prefix + "IncidentFirst"] = incident_first
        result[prefix + "Simultaneous"] = simultaneous
    return result


def _alerts(
    request: Request, result: Row, now: datetime, check: Callable[[], None]
) -> None:
    try:
        svc = security_alerts.service(request, security_alerts.operator(request))
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        result["status"] = "unavailable"
        return
    repo = svc.repo
    if result["kind"] == Read.PATTERNS:
        window_start = now - timedelta(days=14)
        split = now - timedelta(days=7)
        cases = repo.rows(
            """SELECT i.id,i.created,i.data,
                (SELECT ts FROM journal WHERE incident=i.id AND action='resolved'
                 ORDER BY seq DESC LIMIT 1) AS resolved,
                (SELECT action FROM journal WHERE incident=i.id AND ts<?
                 AND action IN ('confirmed_threat','false_alarm') ORDER BY seq DESC LIMIT 1) AS decision
            FROM incidents i
            WHERE i.created>=? AND i.created<? AND i.state='resolved'
            ORDER BY i.created,i.id LIMIT 501""",
            now.timestamp(),
            window_start.timestamp(),
            now.timestamp(),
        )
        if len(cases) > 500:
            result.update(limited=True, status="unknown")
            return
        Group = tuple[str, str, str, int, bool, str]
        counts: dict[Group, list[int]] = {}
        latest: dict[Group, Row] = {}
        confirmed: dict[Group, list[float]] = {}
        revised: set[Group] = set()
        from frigate.security_alerts.review_policy import policy

        settings = policy() if svc.config.dry_run else None
        signals: dict[tuple[str, str], list[Row]] = {}
        if settings and any(b.opportunity_device for b in settings.bindings.values()):
            _area_status(request, result["cameras"][:12], check, signals)
        excluded: set[str] = set()
        if settings:
            for scope in settings.keys():
                for sequence, decision in (
                    repo.load(scope, {}).get("reviews", {}).items()
                ):
                    if (
                        decision["origin"] == "incident"
                        and decision["decision"] != "correct"
                        and 0 <= svc.clock() - decision["stamp"] < settings.days * 86400
                    ):
                        excluded.add(sequence)
        for case in cases:
            check()
            if (
                case["decision"] is None
                or case["resolved"] is None
                or case["resolved"] >= now.timestamp()
                or case["resolved"] < case["created"]
            ):
                continue
            data = json.loads(case["data"])
            if data["camera"] not in result["cameras"] or data["category"] == "test":
                continue
            local = datetime.fromtimestamp(case["created"], now.tzinfo)
            if local.date() in svc.config.holidays:
                continue
            hour = local.hour
            key = (
                data["camera"],
                data["zone"],
                data["category"],
                hour,
                data["dry_run"],
                data.get("ruleRevision", ""),
            )
            if case["id"] in excluded:
                revised.add(key)
                continue
            pair = counts.setdefault(key, [0, 0, 0, 0])
            if case["created"] < split.timestamp() and (
                case["resolved"] is None or case["resolved"] >= split.timestamp()
            ):
                revised.add(key)
            index = int(case["created"] >= split.timestamp())
            pair[index + 2] += 1
            if case["decision"] == "confirmed_threat":
                pair[index] += 1
                confirmed.setdefault(key, []).append(case["created"])
                latest[key] = data
        for key, (before, after, prior, current) in sorted(counts.items()):
            camera, zone, rule, hour, dry, revision = key
            if max(before, after) < 2:
                continue
            if len(result["rows"]) >= 20:
                result["limited"] = True
                break
            result["rows"].append(
                dict(
                    camera=camera,
                    zone=zone,
                    rule=rule,
                    localHour=hour,
                    ruleRevision=revision or None,
                    correlationSeconds=latest[key].get("correlationSeconds"),
                    dwellSeconds=latest[key].get("dwellSeconds"),
                    simulation=dry,
                    start=window_start.timestamp(),
                    split=split.timestamp(),
                    end=now.timestamp(),
                    event=_evidence(latest[key], result),
                    previousReviewed=prior,
                    currentReviewed=current,
                    previousShare=round(100 * before / prior, 1) if prior else None,
                    currentShare=round(100 * after / current, 1) if current else None,
                    previousCases=before,
                    currentCases=after,
                    previousRate=_recorded_rate(camera, hour, split, before, check)
                    if len(result["rows"]) < 4
                    else None,
                    currentRate=_recorded_rate(camera, hour, now, after, check)
                    if len(result["rows"]) < 4
                    else None,
                )
            )
            row = result["rows"][-1]
            if any(
                window_start.date() <= day <= now.date() for day in svc.config.holidays
            ):
                row.update(previousRate=None, currentRate=None)
            # A retrospective screen needs a complete, comparable holdout.
            if (
                revision
                and key not in revised
                and before >= 2
                and row["previousRate"] is not None
                and row["currentRate"] is not None
            ):
                times = confirmed[key]
                row.update(
                    repeatedInHoldout=after >= 2,
                    leadToFirstMinutes=int((times[before] - split.timestamp()) // 60)
                    if after >= 2
                    else None,
                )
                if settings and dry and (camera, zone) in signals:
                    binding = settings.bindings[camera]
                    comparison = _opportunities(
                        signals[camera, zone],
                        times,
                        hour,
                        split,
                        now,
                        binding.opportunity_seconds,
                    )
                    if comparison:
                        row.update(
                            comparison,
                            capability=binding.opportunity_capability,
                            site=binding.site,
                        )
        if not result["rows"]:
            result["status"] = "unknown"
        return
    if result["kind"] == Read.QUALITY:
        monday = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        for days in (7, 0):
            check()
            start = (monday - timedelta(days=days)).timestamp()
            end = (now - timedelta(days=days)).timestamp()
            sample = repo.rows(
                """SELECT count(*) AS total,count(decision) AS reviewed,
                coalesce(sum(decision='false_alarm'),0) AS rejected FROM (
                SELECT (SELECT action FROM journal WHERE incident=i.id AND ts<?
                AND action IN ('false_alarm','confirmed_threat') ORDER BY seq DESC LIMIT 1) AS decision
                FROM incidents i WHERE created>=? AND created<? LIMIT 1001)""",
                end,
                start,
                end,
            )[0]
            if sample["total"] > 1000:
                result["limited"] = True
                result["status"] = "unknown"
                continue
            count = sample["reviewed"]
            if not count:
                result["status"] = "unknown"
            result["rows"].append(
                dict(
                    start=start,
                    end=end,
                    **sample,
                    reviewCoverage=round(100 * count / sample["total"], 2)
                    if sample["total"]
                    else None,
                    percent=round(100 * sample["rejected"] / count, 2)
                    if count
                    else None,
                )
            )
        if result["status"] == "ok":
            previous, current = result["rows"]
            current["change"] = round(current["percent"] - previous["percent"], 2)
        return
    result["status"] = "ok"
    items = security_alerts.incidents(security_alerts.Attendant(svc, "", None), 21)
    result["limited"] |= len(items) > 20
    for item in items[:20]:
        check()
        case = repo.get(item["id"])
        result["rows"].append(
            dict(
                incident=case["id"],
                camera=case["camera"],
                zone=case["zone"],
                rule=case["category"],
                state=case["state"],
                observed=case["created"],
                simulation=case["dry_run"],
                event=_evidence(case, result),
            )
        )
        history = repo.rows(
            "SELECT incident,ts AS received,action FROM journal WHERE incident=? ORDER BY seq LIMIT 13",
            item["id"],
        )
        result["limited"] |= len(history) > 12
        result["rows"].extend(history[:12])


def _counter_minutes(
    samples: list[tuple[float, Row]], key: str, limit: int
) -> float | None:
    """Project a rising hourly counter only within its own reporting window."""
    points: list[tuple[float, int]] = []
    for stamp, camera in samples:
        count = camera.get(key)
        if not _metric(count) or type(count) is not int:
            points.clear()
            continue
        if points and count < points[-1][1]:
            points.clear()
        points.append((stamp, count))
    if points and points[-1][1] >= limit:
        return 0
    if len(points) < 5:
        return None
    slope = median((b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(points, points[1:]))
    if slope <= 0:
        return None
    minutes = (limit - points[-1][1]) / slope / 60
    return max(0.1, round(minutes, 1)) if minutes <= 60 else None


def _camera_trend(history: list[Row], name: str, now: float) -> Row:
    samples: list[tuple[float, Row]] = []
    points: list[tuple[float, float]] = []
    target = None
    for sample in _since_restart(history):
        service = sample.get("service") if isinstance(sample, dict) else None
        sources = sample.get("cameras") if isinstance(sample, dict) else None
        camera = sources.get(name) if isinstance(sources, dict) else None
        if not isinstance(service, dict) or not isinstance(camera, dict):
            points.clear()
            samples.clear()
            continue
        stamp = service.get("last_updated")
        fps = camera.get("camera_fps")
        expected = camera.get("expected_fps")
        if not (_metric(stamp) and _metric(fps) and _metric(expected) and expected > 0):
            points.clear()
            samples.clear()
            continue
        if (
            target != expected
            or samples
            and (
                not 0 < stamp - samples[-1][0] <= 120
                or camera.get("capture_pid") != samples[-1][1].get("capture_pid")
            )
        ):
            samples.clear()
        # The watchdog can survive a decoder restart and retain its counters.
        if not samples or camera.get("ffmpeg_pid") != samples[-1][1].get("ffmpeg_pid"):
            points.clear()
        samples.append((stamp, camera))
        target = expected
        points.append((stamp, fps))
    if not points or not 0 <= now - points[-1][0] <= 120 or target is None:
        return {}
    slope = (
        median((b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(points, points[1:]))
        if len(points) >= 5
        else 0
    )
    margin = points[-1][1] - target * 0.8
    return dict(
        expectedFps=target,
        trendSamples=len(points),
        reconnectMinutes=_counter_minutes(samples, "reconnects_last_hour", 11),
        stallMinutes=_counter_minutes(samples, "stalls_last_hour", 101),
        lowFpsMinutes=0
        if margin <= 0
        else max(0.1, round(-margin / slope / 60, 1))
        if slope < 0
        else None,
    )


def _area_status(
    request: Request,
    cameras: list[str],
    check: Callable[[], None],
    signals: dict[tuple[str, str], list[Row]] | None = None,
) -> dict[tuple[str, str], Row]:
    from frigate.security_alerts.review_policy import policy

    settings = policy()
    rows: dict[tuple[str, str], Row] = {}
    if not SENSORS_INSTALLED or not settings or not settings.bindings:
        return rows
    allowed = sensor_console._allowed(request)
    visible = {
        s["id"] for s in sensor_console.visible_sites(request) if s["mode"] == "monitor"
    }
    snapshots: dict[str, Row] = {}
    for name in cameras:
        binding = settings.bindings.get(name)
        if (
            not binding
            or (signals is not None and not binding.opportunity_device)
            or not binding.verified
            or settings.views.get(name) != binding.zone
            or binding.site not in visible
        ):
            continue
        station = allowed.get(binding.site)
        if not station or name not in station.config.cameras:
            continue
        check()
        site = binding.site
        if site not in snapshots:
            snapshots[site] = sensor_console.sensor_status(request, site)
        devices = snapshots[site]["devices"]
        area = f"{binding.partition}/{binding.sensor_zone}"
        if not any(
            d["device"] == station.config.cameras[name]
            and d["area"] == area
            and d["capability"] == "video"
            for d in devices
        ):
            continue
        points = [
            d
            for d in devices
            if d["area"] == area and d["capability"] not in ("video", "battery")
        ]
        if signals is not None:
            timeline = snapshots[site]["timeline"]
            if len(timeline) < 200 and any(
                d["device"] == binding.opportunity_device
                and d["capability"] == binding.opportunity_capability
                for d in points
            ):
                signals[name, binding.zone] = [
                    entry
                    for entry in timeline
                    if entry["area"] == area
                    and entry["device"] == binding.opportunity_device
                    and entry["capability"] == binding.opportunity_capability
                ]
            continue
        rows[name, binding.zone] = dict(
            site=site,
            area=area,
            expectedSignals=len(points),
            healthySignals=sum(
                d["availability"] == "online"
                and d.get("quality") == "synced"
                and d["state"] not in ("fault", "tamper", "offline")
                for d in points
            ),
            missingSignals=sum(d["availability"] == "offline" for d in points),
        )
    if settings != policy():
        raise HTTPException(403)
    return rows


def _review_summary(
    request: Request, result: Row, check: Callable[[], None]
) -> dict[tuple[str, str], Row]:
    from frigate.api.learning import _projection, current_reference
    from frigate.security_alerts.review_policy import policy

    settings = policy()
    images: dict[tuple[str, str], Row] = {}
    if not settings or not any(
        isinstance(c, security_alerts.SecurityService)
        for c in getattr(request.app.dispatcher, "comms", [])
    ):
        return images
    svc = security_alerts.service(request, security_alerts.operator(request))
    if not svc.config.dry_run:
        return images
    for name in sorted(set(settings.views) & set(svc.cameras) & set(result["cameras"])):
        check()
        if result["kind"] == Read.PLAN:
            if name in settings.plans:
                try:
                    row = _projection(
                        request.app.frigate_config.cameras[name], settings, name
                    )
                except (ValueError, KeyError):
                    result["limited"] = True
                    continue
                result["rows"].append(dict(camera=name, **row))
            continue
        if name not in settings.samples:
            continue
        key = f"learning/1/{name}/{settings.views[name]}"
        ref = current_reference(request, svc, settings, name, key)
        if not ref:
            continue
        image = svc.repo.load(key, {}).get("image")
        if image and image["at"] == ref["at"]:
            zone = settings.samples[name]
            images[name, zone] = image
            if result["kind"] == Read.IMAGE:
                result["rows"].append(
                    dict(
                        camera=name,
                        zone=zone,
                        updated=image["at"],
                        imageState=image["status"],
                        frozen=image["frozen"],
                    )
                )
    if settings != policy():
        raise HTTPException(403)
    return images


def _read(
    request: Request,
    body: Question,
    result: Row,
    now: datetime,
    check: Callable[[], None],
) -> Row:
    check()
    kind = result["kind"]
    if kind in (Read.IMAGE, Read.PLAN):
        _review_summary(request, result, check)
        if not result["rows"]:
            result["status"] = "unknown"
    if kind == Read.STORAGE:
        _storage(request.app.stats_emitter.get_stats_history(), result, now.timestamp())
    if kind in (Read.ALARMS, Read.QUALITY, Read.PATTERNS):
        _alerts(request, result, now, check)
    if kind in (Read.ALARMS, Read.SENSORS):
        _sensors(request, result, check)
    if kind in (Read.EVENTS, Read.HEALTH, Read.COVERAGE):
        images = (
            _review_summary(request, result, check) if kind == Read.COVERAGE else {}
        )
        history = (
            request.app.stats_emitter.get_stats_history() if kind == Read.HEALTH else []
        )
        stats = request.app.stats_emitter.get_latest_stats() or {}
        updated = stats.get("service", {}).get("last_updated", 0)
        result["limited"] |= len(result["cameras"]) > 12
        result["cameras"] = result["cameras"][:12]
        areas = (
            _area_status(request, result["cameras"], check)
            if kind == Read.COVERAGE
            else {}
        )
        timelines: dict[str, dict[float, int]] = {}
        for name in result["cameras"]:
            check()
            camera = request.app.frigate_config.cameras[name]
            metrics = (
                stats.get("cameras", {}).get(name, {})
                if _metric(updated) and 0 <= now.timestamp() - updated <= 120
                else {}
            )
            if kind == Read.COVERAGE:
                summary = _coverage(
                    name, result["start"], result["end"], timelines.setdefault(name, {})
                )
                missing = summary["missingSeconds"]
                zones = sorted(camera.zones)
                recent, truncated = _zone_events(name, result["start"], result["end"])
                result["limited"] |= truncated
                result["limited"] |= len(zones) > 8 or summary["limited"]
                for zone in zones[:8] or [None]:
                    sample = images.get((name, zone))
                    detected = recent.get(zone) if zone else None
                    result["coverage"].append(
                        dict(
                            **summary,
                            **areas.get((name, zone), {}),
                            zone=zone,
                            recording=camera.record.enabled,
                            signalNow=metrics["camera_fps"] > 0
                            if _metric(metrics.get("camera_fps"))
                            else None,
                            coveredPct=round(
                                100 * (1 - missing / (result["end"] - result["start"])),
                                2,
                            )
                            if missing is not None and result["end"] > result["start"]
                            else None,
                            imageState=sample["status"] if sample else None,
                            sampleTime=sample["at"] if sample else None,
                            detectionEnabled=metrics.get("detection_enabled"),
                            verifiedVision=sample["status"] == "stable"
                            and not sample["frozen"]
                            if sample
                            else None,
                            verifiedDetection=True if detected is not None else None,
                            lastZoneEvent=detected,
                            updated=updated or None,
                        )
                    )
                continue
            result["coverage"].append(
                dict(
                    **_coverage(name, result["start"], result["end"]),
                    recording=camera.record.enabled,
                    process=bool(metrics["ffmpeg_pid"])
                    if "ffmpeg_pid" in metrics
                    else None,
                    fps=metrics.get("camera_fps"),
                    quality=metrics.get("connection_quality"),
                    stalls=metrics.get("stalls_last_hour"),
                    reconnects=metrics.get("reconnects_last_hour"),
                    droppedPct=metrics.get("dropped_pct"),
                    skippedPct=metrics.get("skipped_pct"),
                    **(
                        _camera_trend(history, name, now.timestamp())
                        if isinstance(history, list)
                        else {}
                    ),
                    updated=updated or None,
                    zones=", ".join(camera.zones)[:256],
                )
            )
        if areas:
            check()
            _area_recordings(
                result["coverage"], timelines, result["start"], result["end"]
            )
    if kind in (Read.EVENTS, Read.SIMILAR):
        check()
        _events(request, body, result)
    return result


async def answer(request: Request, body: Question) -> Row:
    """Bind one read to a live session and cancel on disconnect or grant loss."""
    from frigate.security_alerts.review_policy import policy

    cancelled = False
    settings = (
        await asyncio.to_thread(policy) if os.getenv("FRIGATE_REVIEW_POLICY") else None
    )
    binding = settings.digest() if settings else ""
    revision = session_revision(request, binding)

    def check() -> None:
        if cancelled:
            raise HTTPException(499)
        if session_revision(request, binding) != revision or (
            body.revision and body.revision != revision
        ):
            raise HTTPException(403)

    check()
    if len(body.question.encode()) > 768:
        raise HTTPException(422)
    if not body.question:
        views = []
        if settings:
            for comm in request.app.dispatcher.comms:
                if (
                    isinstance(comm, security_alerts.SecurityService)
                    and comm.config.dry_run
                ):
                    views = sorted(
                        set(settings.views)
                        & set(comm.cameras)
                        & set(request.app.frigate_config.cameras)
                    )
        return dict(
            revision=revision,
            sensors=SENSORS_INSTALLED and bool(sensor_console.visible_sites(request)),
            learning=views,
        )
    config = request.app.frigate_config
    try:
        now = datetime.now(ZoneInfo(config.ui.timezone or body.timezone))
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(422) from exc
    kind, names, zone = interpret(body.question, config.cameras)
    night = bool(re.search(r"\b(anoche|last night)\b", body.question.lower())) or (
        body.night and bool(re.search(r"\b(only|solo)\b", body.question.lower()))
    )
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight - timedelta(hours=2) if night else now - timedelta(hours=1)
    end = min(now, midnight + timedelta(hours=6)) if night else now
    timed = kind in (Read.HEALTH, Read.EVENTS, Read.COVERAGE)
    result: Row = dict(
        revision=revision,
        kind=kind,
        status="clarify" if kind == Read.CLARIFY else "ok",
        night=night,
        timezone=str(now.tzinfo),
        cutoff=now.timestamp(),
        start=start.timestamp() if timed else None,
        end=end.timestamp() if timed else None,
        cameras=names,
        zone=zone,
        coverage=[],
        rows=[],
        limited=False,
        selector="off",
    )
    if kind == Read.CLARIFY:
        result["dataRevision"] = ""
        return result

    async def run() -> Row:
        # A trusted lab supervisor must continuously attest all six health
        # signals. No supervisor or no explicit opt-in means no inference.
        directory = os.getenv("FRIGATE_SECURITY_CHAT_LOCKS")
        if kind == Read.EVENTS and directory and Path(directory).is_absolute():
            scope = Scope(
                Domain.SECURITY,
                "frigate",
                "nvr",
                revision[:16],
                revision,
                body.conversation,
                revision,
            )

            def health() -> Health:
                age = time.time() - (Path(directory) / "healthy").stat().st_mtime
                ok = 0 <= age < 2
                return Health(ok, ok, ok, ok, ok, ok)

            planner = Planner(
                Domain.SECURITY,
                request.app.genai_manager.local_selector(),
                Path(directory),
                lambda s, p: (
                    s == scope
                    and session_revision(request, binding) == revision
                    and p == Plan.EVENTS
                ),
                health,
                lambda s, outcome: logger.info("Security selector %s", outcome),
                timeout=2,
            )
            try:
                await planner.probe(scope)
                # Only canonical intent travels over loopback.
                proposal = await planner.propose(
                    scope,
                    "Show security events last night"
                    if night
                    else "Show security events in the last hour",
                )
                result["selector"] = "local" if proposal == Plan.EVENTS else "fallback"
            except Failure:
                result["selector"] = "fallback"

        def query() -> Row:
            # Peewee connections are thread-local. The request middleware
            # cannot close one opened by the worker.
            if not _READERS.acquire(blocking=False):
                raise HTTPException(429)
            try:
                check()
                with Event._meta.database.connection_context():
                    return _read(request, body, result, now, check)
            finally:
                _READERS.release()

        try:
            return await asyncio.to_thread(query)
        except (DatabaseError, sqlite3.Error, KeyError, MemoryError) as exc:
            raise HTTPException(503) from exc

    task = asyncio.create_task(run())
    try:
        async with asyncio.timeout(10):
            while not task.done():
                if await request.is_disconnected():
                    raise HTTPException(499)
                check()
                await asyncio.wait([task], timeout=0.1)
            output = await task
            if settings and await asyncio.to_thread(policy) != settings:
                raise HTTPException(403)
            check()
            output["dataRevision"] = hashlib.sha256(
                json.dumps(
                    [output["rows"], output["coverage"]], sort_keys=True
                ).encode()
            ).hexdigest()[:12]
            return output
    except TimeoutError as exc:
        raise HTTPException(503) from exc
    finally:
        cancelled = True
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
