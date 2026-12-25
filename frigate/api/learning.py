"""Explicit administrator review operations outside the assistant tool catalog."""

import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal

import cv2
import numpy as np
from fastapi import HTTPException, Request
from peewee import DatabaseError
from pydantic import BaseModel, ConfigDict, Field

from frigate.models import Event
from frigate.security_alerts.config import Name
from frigate.security_alerts.coverage import ImageCheck, View, placement
from frigate.security_alerts.habits import WeeklyReference
from frigate.security_alerts.learning import StateLab, features
from frigate.security_alerts.review_policy import ReviewPolicy, maintain, policy
from frigate.security_alerts.service import SecurityService
from frigate.security_alerts.store import Record
from local_ai import Health

_OPERATIONS = BoundedSemaphore(1)


class ReviewCommand(BaseModel):
    """Bind each operation to a view revision."""

    model_config = ConfigDict(extra="forbid", strict=True)
    camera: Name
    session: str = Field(pattern="^[a-f0-9]{64}$")
    revision: int = Field(ge=0, le=2**53)
    action: Literal[
        "read",
        "review",
        "pause",
        "resume",
        "purge",
        "train",
        "approve",
        "activate",
        "rollback",
        "retire",
        "monitor",
        "examples",
        "calibrate",
        "sample",
        "inspect",
        "project",
        "exception",
    ]
    version: str = Field(default="", pattern="^[a-f0-9]{64}$")
    sequence: str = Field(default="", pattern="^[a-zA-Z0-9_-]{1,64}$")
    stamp: int = Field(default=0, ge=0, le=2**40)
    decision: Literal[
        "correct",
        "false_positive",
        "omission",
        "wrong_label",
        "uncertain",
        "sensor_failure",
        "insufficient",
        "revoked",
    ] = "uncertain"
    label: Literal["open", "closed", "unknown"] = "unknown"
    reason: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f]*$")
    confirmed: bool = False
    light: Literal["day", "night", "infrared"] = "day"
    position: Name = "fixed"


def _health(svc: SecurityService) -> Health:
    directory = Path(os.getenv("FRIGATE_SECURITY_CHAT_LOCKS", ""))
    try:
        ok = (
            directory.is_absolute()
            and 0 <= time.time() - (directory / "healthy").stat().st_mtime < 2
        )
    except OSError:
        ok = False
    return Health(ok and not svc.watch.failed, ok, ok, ok and svc.inbox.empty(), ok, ok)


def _examples(lab: StateLab) -> None:
    # Fixed synthetic sequences are never drawn from the alarm or chat history.
    lab._check()
    with lab.repo.transaction():
        state = lab.snapshot()
        followup = bool(state["active"])
        offset = 18 if followup else 0
        if followup:
            if set(state["reviews"]) != {f"fixture_{i}" for i in range(18)}:
                raise ValueError("Unexpected prior dataset")
            start = state["reviews"]["fixture_0"]["stamp"]
        else:
            if state["reviews"] or state["models"]:
                raise ValueError("Use an empty view")
            start = int(lab.repo.clock()) - 9600
        count = 12 if followup else 18
        for index in range(offset, offset + count):
            category = index % 3
            value = (30, 190, 115)[category] + index % 2 + (20 if followup else 0)
            state["reviews"][f"fixture_{index}"] = dict(
                stamp=start + index * 300,
                decision="correct",
                label=("closed", "open", "unknown")[category],
                x=features(np.full((48, 48, 3), value, dtype=np.uint8)),
                author=lab.actor,
                origin="synthetic",
                rule="marker-v1",
                model="",
                reviewed=lab.repo.clock(),
            )
        lab._save(state, "state_examples", count=count)


def _review(lab: StateLab, body: ReviewCommand, days: int) -> None:
    state = lab.snapshot()
    sequence = body.sequence
    prior = state["reviews"].get(sequence)
    if prior:
        stamp = prior["stamp"]
        origin = prior["origin"]
        rule = prior["rule"]
    elif not sequence and body.decision == "omission":
        stamp = body.stamp
        sequence = f"window_{stamp // 60}"
        origin = "window"
        rule = "manual"
        if sequence in state["reviews"]:
            raise ValueError("Review the existing window")
    else:
        case = lab.repo.get(sequence)
        if case["camera"] != body.camera or not case["dry_run"]:
            raise PermissionError
        stamp = int(case["created"])
        origin = "incident"
        rule = case["category"]
    if not 0 <= lab.repo.clock() - stamp < days * 86400:
        raise ValueError("Outside review window")
    lab.review(
        sequence,
        stamp,
        body.decision,
        body.label,
        body.reason,
        origin=origin,
        rule=rule,
        model=state["active"] or "",
        retained=prior.get("x") if prior else None,
    )


def _trial(
    svc: SecurityService, camera: str, zone: str, reviews: Record
) -> list[Record]:
    """Replay one fixed score gate over resolved, explicitly reviewed dry runs."""
    selected = {
        key: item
        for key, item in reviews.items()
        if item["origin"] == "incident"
        and item["decision"] in ("correct", "false_positive")
        and item["rule"] == "intrusion"
    }
    if not selected:
        return []
    # Only review IDs from the 256-entry quota enter the parameter list.
    slots = ",".join("?" for _ in selected)
    cases = svc.repo.rows(
        f"""SELECT id,created,json_extract(data,'$.event') AS event FROM incidents
        WHERE id IN ({slots}) AND state='resolved'
        AND json_extract(data,'$.camera')=? AND json_extract(data,'$.zone')=?
        AND json_extract(data,'$.category')='intrusion'
        AND json_extract(data,'$.dry_run')=1""",
        *selected,
        camera,
        zone,
    )
    decisions: dict[str, str | None] = {}
    for case in cases:
        item = selected[case["id"]]
        event = case["event"]
        if event and int(case["created"]) == item["stamp"]:
            decisions[event] = item["decision"] if event not in decisions else None
    if not decisions:
        return []
    groups: dict[tuple[str, str], Record] = {}
    try:
        events = list(
            Event.select(
                Event.id, Event.label, Event.model_hash, Event.zones, Event.data
            )
            .where(Event.camera == camera, Event.id.in_(list(decisions)))
            .limit(256)
        )
    except (DatabaseError, ValueError):
        return []
    for event in events:
        if (
            not decisions[event.id]
            or not event.model_hash
            or not isinstance(event.zones, list)
            or zone not in event.zones
        ):
            continue
        score = event.data.get("top_score") if isinstance(event.data, dict) else None
        if score is None or type(score) not in (float, int) or not 0 <= score <= 1:
            continue
        group = groups.setdefault(
            (event.label, event.model_hash),
            dict(
                label=event.label,
                model=event.model_hash,
                baseline=0,
                retained=0,
                lost=0,
                rejected=0,
                positives=0,
            ),
        )
        group["baseline"] += 1
        positive = decisions[event.id] == "correct"
        group["positives"] += int(positive)
        if score >= 0.8:
            group["retained"] += 1
        elif positive:
            group["lost"] += 1
        else:
            group["rejected"] += 1
    return [
        g
        for _, g in sorted(groups.items())
        if g["baseline"] >= 5 and 0 < g["positives"] < g["baseline"]
    ][:8]


def _projection(camera: object, settings: ReviewPolicy, name: str) -> Record:
    plan = settings.plans[name]
    if (
        not plan.verified
        or len(set(plan.current)) != len(plan.current)
        or plan.proposed in plan.current
    ):
        raise ValueError("Verify footprints")
    zones = getattr(camera, "zones")

    def polygon(key: str) -> np.ndarray:
        zone = zones[key]
        if not zone.enabled:
            raise ValueError("Disabled zone")
        return zone.contour

    mask = getattr(camera, "motion").rasterized_mask
    if mask is None or mask.size > 16000000:
        raise ValueError("Invalid mask")
    scenario = placement(
        mask.shape,
        polygon(plan.area),
        [polygon(k) for k in plan.private],
        [polygon(k) for k in plan.current],
        polygon(plan.proposed),
        plan.redundancy,
        mask,
    )
    return dict(
        area=plan.area,
        proposed=plan.proposed,
        eligible=scenario.eligible,
        before=scenario.before,
        after=scenario.after,
        singleLoss=scenario.single_loss,
        insetCoverage=scenario.inset,
        gain=round(100 * (scenario.after - scenario.before) / scenario.eligible, 2),
        required=plan.redundancy,
        cost=plan.cost_minor,
    )


def _geometry(request: Request, settings: ReviewPolicy, name: str) -> str | None:
    """Invalidate a reference when the sample or a privacy exclusion changes."""
    camera = request.app.frigate_config.cameras.get(name)
    if not camera or name not in settings.samples:
        return None
    zone = camera.zones.get(settings.samples[name])
    if not zone or not zone.enabled:
        return None
    mask = camera.motion.rasterized_mask
    if mask is None or mask.size > 16000000 or not mask.flags.c_contiguous:
        return None
    digest = hashlib.sha256(str(mask.shape).encode())
    digest.update(mask)
    private = settings.plans[name].private if name in settings.plans else []
    for key in [settings.samples[name], *private]:
        item = camera.zones.get(key)
        if item is None or len(item.contour) < 3:
            return None
        digest.update(str(item.contour.shape).encode())
        digest.update(item.contour.tobytes())
    return digest.hexdigest()


def current_reference(
    request: Request, svc: SecurityService, settings: ReviewPolicy, name: str, key: str
) -> Record | None:
    """Share freshness and geometry checks across training and read-only reports."""
    ref = svc.review_references.get(key)
    now = svc.clock()
    if (
        not ref
        or ref["policy"] != settings
        or ref["expires"] <= now
        or not 0 <= now - ref["at"] < 120
    ):
        return None
    if not ref.get("geometry") or ref["geometry"] != _geometry(request, settings, name):
        # Invalidate this reference even if the old mask is restored later.
        # Avoid deleting a concurrent replacement calibration.
        ref["expires"] = 0
        ref["guard"].frozen = True
        return None
    return ref


def _inspect(
    request: Request,
    svc: SecurityService,
    lab: StateLab,
    body: ReviewCommand,
    settings: ReviewPolicy,
) -> None:
    geometry = _geometry(request, settings, body.camera)
    if body.action in ("inspect", "sample"):
        prior = svc.review_references.get(lab.key)
        if prior and prior.get("geometry") != geometry:
            prior["expires"] = 0
            prior["guard"].frozen = True
            raise ValueError("Calibrate changed geometry")
    if not geometry:
        raise ValueError("Invalid sample configuration")
    camera = request.app.frigate_config.cameras[body.camera]
    zone = camera.zones[settings.samples[body.camera]]
    if not zone.enabled:
        raise ValueError("Disabled zone")
    mask = camera.motion.rasterized_mask
    if mask is None or mask.size > 16000000 or len(zone.contour) < 3:
        raise ValueError("Invalid sample mask")
    allowed = cv2.fillPoly(np.zeros_like(mask), [zone.contour], 255)
    allowed[mask == 0] = 0
    if body.camera in settings.plans:
        for hidden in settings.plans[body.camera].private:
            cv2.fillPoly(allowed, [camera.zones[hidden].contour], 0)
    x, y, w, h = cv2.boundingRect(allowed)
    if min(w, h) < 32:
        raise ValueError("Invalid sample area")
    signature = hashlib.sha256(
        allowed.tobytes() + settings.generation.encode()
    ).hexdigest()
    view = View(body.camera, body.position, body.light, int(signature[:12], 16))
    key = lab.key
    now = svc.clock()
    ref = svc.review_references.get(key)
    if ref and now - max(ref["at"], ref.get("lastSample", 0)) < 5:
        raise BlockingIOError
    processor = request.app.detected_frames_processor
    stamp = processor.get_current_frame_time(body.camera)
    frame = None
    if stamp and 0 <= now - stamp <= 10:
        image = processor.get_current_frame(body.camera, {})
        if image is not None and image.shape[:2] == mask.shape:
            frame = cv2.cvtColor(image[y : y + h, x : x + w], cv2.COLOR_BGR2GRAY)
            frame[allowed[y : y + h, x : x + w] == 0] = 0
    if body.action == "calibrate":
        if frame is None or not body.confirmed:
            raise ValueError("Need a current reference")
        guard = ImageCheck(view, frame)
        if guard.inspect(view, frame, stamp) != "stable":
            raise ValueError("Insufficient texture")
        ref = dict(guard=guard, expires=now + 3600, geometry=geometry)
        status = "stable"
    elif (
        not ref
        or ref["expires"] <= now
        or ref.get("policy") != settings
        or ref.get("geometry") != geometry
    ):
        raise ValueError("Calibrate first")
    else:
        guard = ref["guard"]
        status = guard.inspect(view, frame, stamp or 0)
    if body.action == "sample":
        if frame is None or status != "stable" or guard.frozen or not stamp:
            raise ValueError("Unverified view")
        if processor.get_current_frame_time(body.camera) != stamp:
            raise BlockingIOError
        lab._check()
        if f"sample_{int(stamp)}" in lab.snapshot()["reviews"]:
            raise ValueError("Already sampled")
        lab.review(
            f"sample_{int(stamp)}",
            int(stamp),
            body.decision,
            body.label,
            body.reason,
            crop=cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR),
            origin="sample",
            permit=settings.capture_permit(body.camera),
            geometry=geometry,
            position=body.position,
            light=body.light,
            rule=settings.capture[body.camera],
            model=lab.snapshot()["active"] or "",
        )
        ref["lastSample"] = now
        return
    prediction = None
    if (
        body.action == "inspect"
        and frame is not None
        and status == "stable"
        and not guard.frozen
        and body.camera in settings.capture
    ):
        state = lab.snapshot()
        model = state["models"].get(state["active"])
        if (
            model
            and model.get("source") == "sample"
            and all(
                row.get("geometry") == geometry
                and row.get("light") == body.light
                and row.get("position") == body.position
                for row in state["reviews"].values()
                if row.get("x") is not None
            )
        ):
            prediction = lab.predict(cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR))
    with svc.repo.transaction():
        state = lab.snapshot()
        state["image"] = dict(
            status=status,
            at=now,
            frozen=guard.frozen,
            prediction=prediction,
            version=state["active"] if prediction else None,
            light=body.light,
            position=body.position,
        )
        lab._save(state, "state_" + body.action, status=status)
        ref["at"] = now
        ref["policy"] = settings
        svc.review_references[key] = ref


def _alarm_count(
    lab: StateLab, zone: str, revision: str, start: int, reviews: Record
) -> int | None:
    """Count only individually reviewed intrusions in certified recorded hours."""
    from frigate.api.security_chat import _coverage

    cases = lab.repo.rows(
        """SELECT id,state,json_extract(data,'$.ruleRevision') AS revision
           FROM incidents WHERE scope=? AND created>=? AND created<?
           AND json_extract(data,'$.dry_run')=1 LIMIT 257""",
        f"{lab.camera}/{zone}/intrusion",
        start,
        start + 3600,
    )
    if len(cases) > 256:
        return None
    count = 0
    for case in cases:
        review = reviews.get(case["id"], {})
        if (
            case["revision"] != revision
            or case["state"] != "resolved"
            or review.get("origin") != "incident"
            or review.get("decision") not in ("correct", "false_positive")
        ):
            return None
        count += int(review["decision"] == "correct")
    try:
        missing = _coverage(lab.camera, start, start + 3600)["missingSeconds"]
    except DatabaseError:
        return None
    if missing != 0:
        return None
    return count


def _habit(
    request: Request, lab: StateLab, body: ReviewCommand, settings: ReviewPolicy
) -> Record | None:
    series = settings.hours.get(body.camera)
    if not series or not series.verified:
        return None
    zone = request.app.frigate_config.cameras[body.camera].zones.get(series.zone)
    if not zone or not zone.enabled:
        return None
    ref = WeeklyReference(
        lab.repo,
        body.camera,
        series.zone,
        series.source,
        series.revision,
        series.minimum,
    )
    local = datetime.fromtimestamp(series.stamp, ref.tz)
    now = lab.repo.clock()
    if local.minute or local.second or not 3600 <= now - series.stamp <= 86400:
        return None
    state = lab.snapshot()
    if state.get("paused"):
        return None
    values = list(series.values)
    if series.rule_revision:
        values = [None] * len(series.reviewed_weeks)
    rows = {}
    for i, value in enumerate(values):
        start = local - timedelta(weeks=i)
        stamp = int(start.timestamp())
        if (
            now - stamp >= settings.days * 86400
            or (start + timedelta(hours=1)).timestamp() - stamp != 3600
            or start.replace(fold=1).timestamp() != start.replace(fold=0).timestamp()
        ):
            if not i:
                return None
            continue
        if series.rule_revision and series.reviewed_weeks[i]:
            value = values[i] = _alarm_count(
                lab, series.zone, series.rule_revision, stamp, state["reviews"]
            )
        if value is not None and not 0 <= value <= 10**9:
            raise ValueError("Invalid aggregate")
        rows[start.date().isoformat()] = dict(value=value, stamp=stamp)
    tag = hashlib.sha256(
        (series.model_dump_json() + json.dumps(values)).encode()
    ).hexdigest()
    until = (
        state.get("exception", {}).get("until", 0)
        if state.get("exception", {}).get("tag") == tag
        else 0
    )
    result = ref.evaluate(
        series.stamp,
        values[0],
        dict(rows=rows, watermark=series.stamp, until=until),
    )
    if body.action == "exception":
        if (
            result["status"] != "anomaly"
            or not body.reason.strip()
            or not body.confirmed
        ):
            raise ValueError("Require an anomaly and reason")
        until = int(now) + 3600
        with lab.repo.transaction():
            if lab.snapshot()["revision"] != state["revision"]:
                raise BlockingIOError
            state["exception"] = dict(tag=tag, until=until)
            lab._save(
                state, "habit_exception", reason=body.reason, until=until, tag=tag
            )
        result["status"] = "exception"
    result.update(
        until=until or None,
        source=series.source,
        fromReviews=bool(series.rule_revision),
        minimum=series.minimum,
        zone=series.zone,
        revision=series.revision,
    )
    return result


def operate(
    request: Request, svc: SecurityService, actor: str, body: ReviewCommand
) -> Record:
    """Verify every access and return only bounded, frame-free summaries."""
    if not _OPERATIONS.acquire(blocking=False):
        raise HTTPException(429)
    try:
        return _operate(request, svc, actor, body)
    finally:
        _OPERATIONS.release()


def _operate(
    request: Request, svc: SecurityService, actor: str, body: ReviewCommand
) -> Record:
    from frigate.api.security_chat import session_revision

    settings = policy()
    if not settings or not svc.config.dry_run or body.camera not in settings.views:
        raise HTTPException(403)

    def check() -> None:
        if (
            session_revision(request, settings.digest()) != body.session
            or body.camera not in request.app.frigate_config.cameras
            or body.camera not in svc.cameras
            or settings != policy()
            or not svc.config.dry_run
        ):
            raise HTTPException(403)

    check()

    def health() -> Health:
        if body.camera in settings.samples:
            ref = current_reference(request, svc, settings, body.camera, lab.key)
            if not ref or ref["guard"].frozen:
                return Health(False, False, False, False, False)
        return _health(svc)

    lab = StateLab(
        svc.repo,
        body.camera,
        settings.views[body.camera],
        actor,
        health,
        check,
        body.revision,
        settings.kib * 1024,
    )
    action = body.action
    projection = None
    try:
        # Expired examples must not survive in a response between maintenance ticks.
        maintain(svc.repo, settings)
        state = lab.snapshot()
        if action != "read" and body.revision != state["revision"]:
            raise BlockingIOError
        if (
            action in ("approve", "activate", "purge", "rollback", "examples", "retire")
            and not body.confirmed
        ):
            raise PermissionError
        if (
            action in ("train", "monitor", "approve", "activate", "rollback")
            and body.camera in settings.capture
        ):
            geometry = _geometry(request, settings, body.camera)
            ref = current_reference(request, svc, settings, body.camera, lab.key)
            if not ref or any(
                r["origin"] == "sample"
                and r["x"] is not None
                and (
                    r["geometry"] != geometry
                    or r["light"] != ref["guard"].view.light
                    or r["position"] != ref["guard"].view.position
                )
                for r in state["reviews"].values()
            ):
                raise ValueError("Recalibrate or withdraw incompatible examples")
        if action == "exception":
            if not _habit(request, lab, body, settings):
                raise ValueError("Missing observations")
        elif action == "project":
            projection = _projection(
                request.app.frigate_config.cameras[body.camera], settings, body.camera
            )
        elif action == "sample":
            if (
                not body.confirmed
                or body.camera not in settings.capture
                or body.sequence
                or body.stamp
                or not body.reason.strip()
                or body.decision
                not in ("correct", "omission", "wrong_label", "false_positive")
            ):
                raise PermissionError
            lab._check()
            _inspect(request, svc, lab, body, settings)
        elif action in ("inspect", "calibrate"):
            if body.camera not in settings.samples:
                raise PermissionError
            _inspect(request, svc, lab, body, settings)
        elif action in ("pause", "resume", "purge", "retire"):
            lab.control(action)
            if action == "purge":
                svc.review_references.pop(lab.key, None)
        elif action == "review":
            _review(lab, body, settings.days)
        elif action == "examples":
            if not settings.synthetic:
                raise PermissionError
            _examples(lab)
        elif action == "train":
            stamps = sorted(
                {r["stamp"] for r in state["reviews"].values() if r["x"] is not None}
            )
            if len(stamps) < 18:
                raise ValueError("Insufficient examples")
            lab.train(
                *[
                    (stamps[i - 1] + stamps[i]) // 2
                    for i in (len(stamps) // 3, 2 * len(stamps) // 3)
                ]
            )
        elif action == "monitor":
            lab.monitor()
        elif action in ("approve", "activate", "rollback"):
            if action == "activate":
                lab._check()
            lab.change(body.version, action)
        state = lab.snapshot()
        cases = svc.repo.rows(
            """SELECT id,created,state FROM incidents
            WHERE created>=? AND created<=? AND json_extract(data,'$.camera')=? AND json_extract(data,'$.dry_run')=1
            ORDER BY created DESC LIMIT 25""",
            svc.clock() - settings.days * 86400,
            svc.clock(),
            body.camera,
        )
        history = svc.repo.rows(
            """SELECT ts,action,json_extract(detail,'$.revision') AS revision
               FROM (SELECT ts,action,detail FROM journal
                     WHERE incident='' ORDER BY seq DESC LIMIT 200)
               WHERE json_extract(detail,'$.view')=? LIMIT 12""",
            lab.key,
        )
        trials = (
            _trial(svc, body.camera, settings.views[body.camera], state["reviews"])
            if action == "read" and not state.get("paused")
            else []
        )
        habit = _habit(
            request, lab, body.model_copy(update={"action": "read"}), settings
        )
        image = (
            state.get("image")
            if current_reference(request, svc, settings, body.camera, lab.key)
            else None
        )
        if image and (state.get("paused") or image.get("version") != state["active"]):
            image = dict(image, prediction=None, version=None)
        check()
        return dict(
            trials=trials,
            history=history,
            camera=body.camera,
            view=settings.views[body.camera],
            revision=state["revision"],
            paused=state.get("paused", False),
            ready=health().ready(),
            synthetic=settings.synthetic,
            samples=body.camera in settings.samples,
            capture=body.camera in settings.capture,
            plans=body.camera in settings.plans,
            habit=habit,
            image=image,
            projection=projection,
            bytes=len(json.dumps(state)),
            limit=settings.kib * 1024,
            days=settings.days,
            active=state["active"],
            previous=state["previous"],
            cases=cases,
            reviews=[
                dict(
                    sequence=k,
                    **{
                        f: v
                        for f, v in r.items()
                        if f not in ("x", "author", "permit", "geometry")
                    },
                )
                for k, r in state["reviews"].items()
            ],
            models=[
                dict(
                    version=k,
                    **{
                        f: v
                        for f, v in m.items()
                        if f not in ("artifact", "manifest", "checksum")
                    },
                )
                for k, m in state["models"].items()
            ],
        )
    except PermissionError:
        raise HTTPException(403) from None
    except (BlockingIOError, ValueError, KeyError, cv2.error):
        raise HTTPException(409) from None
    except InterruptedError:
        raise HTTPException(423) from None
    except OverflowError:
        raise HTTPException(507) from None
    except sqlite3.Error:
        raise HTTPException(503) from None
