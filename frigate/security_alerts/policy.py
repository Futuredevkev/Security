"""Time, presence, audio and health policies without external I/O."""

import time
from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from .config import Mode, Responder, Rule, Schedule, SecurityAlertsConfig, Shift

Clock = Callable[[], float]
_MODE: TypeAdapter[Mode] = TypeAdapter(Mode)


def covers(entry: Schedule | Shift, local: datetime) -> bool:
    """Match a weekly period, including the tail of an overnight one."""
    hour = local.strftime("%H:%M")
    day = local.weekday()
    if entry.start < entry.end:
        match = entry.start <= hour < entry.end
    else:
        match = hour >= entry.start or hour < entry.end
        if hour < entry.end:
            day = (day - 1) % 7
    return match and day in entry.days


def on_duty(
    config: SecurityAlertsConfig, now: float, camera: str = "system"
) -> tuple[list[Responder], list[Responder]]:
    """List who attends a camera now, and who follows if nobody answers."""
    local = datetime.fromtimestamp(now, ZoneInfo(config.timezone))
    current = [
        shift
        for shift in config.shifts
        if covers(shift, local)
        and (not shift.cameras or camera == "system" or camera in shift.cameras)
    ]
    primary = {name for shift in current for name in shift.primary}
    backup = {name for shift in current for name in shift.backup} - primary
    return (
        [person for person in config.responders if person.name in primary],
        [person for person in config.responders if person.name in backup],
    )


class SecurityPolicyEngine:
    def __init__(self, config: SecurityAlertsConfig, clock: Clock = time.time) -> None:
        self.config = config
        self.clock = clock
        self.zone = ZoneInfo(config.timezone)
        self.motion: dict[str, float] = {}
        self.faces: dict[tuple[str, str], tuple[str, float, float]] = {}
        self.active: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
        # Stays that already raised an alarm, and how long each one lasted
        self.staying: dict[tuple[str, int], float] = {}
        self.left: list[tuple[Rule, str, float]] = []

    def mode(self, override: dict[str, Any] | None = None) -> Mode:
        """Use local wall time, including the previous day's overnight tail."""
        now = self.clock()
        if override and now < override["until"]:
            return _MODE.validate_python(override["mode"])
        local = datetime.fromtimestamp(now, self.zone)
        if local.date() in self.config.holidays:
            return self.config.holidays[local.date()]
        for entry in self.config.schedules:
            if covers(entry, local):
                return entry.mode
        return self.config.base_mode

    def authorized(self, rule: Rule, event: dict[str, Any]) -> tuple[str, float] | None:
        """Require both face evidence and a matching confirmed sub-label."""
        face = self.faces.get((rule.camera, event["id"]))
        sub = event.get("sub_label")
        if (
            rule.kind != "intrusion"
            or rule.kind in self.config.never_suppress
            or not face
            or not isinstance(sub, list)
            or len(sub) != 2
        ):
            return None
        name, score, seen = face
        if (
            name == sub[0]
            and name in self.config.authorized_faces
            and self.clock() - seen < 60
            and isinstance(sub[1], (int, float))
            and self.config.confidence <= min(score, sub[1]) <= 1
        ):
            return name, min(score, sub[1])
        return None

    def ingest(self, topic: str, payload: Any) -> list[Rule]:
        """Track continuous zone occupancy and correlate audio with recent activity."""
        now = self.clock()
        if topic == "tracked_object_update" and payload.get("type") == "face":
            self.faces[payload["camera"], payload["id"]] = (
                payload.get("name"),
                float(payload["score"]),
                now,
            )
        elif topic == "events":
            event = payload["after"]
            camera = event["camera"]
            if event["label"] != "person" or event.get("false_positive"):
                return []
            self.motion[camera] = now
            for i, rule in enumerate(self.config.rules):
                if camera != rule.camera or rule.kind != "intrusion":
                    continue
                key = (event["id"], i)
                if payload["type"] == "end" or (
                    rule.zone and rule.zone not in event["current_zones"]
                ):
                    self.active.pop(key, None)
                    if key in self.staying:
                        started = self.staying.pop(key)
                        self.left.append((rule, event["id"], now - started))
                else:
                    self.active[key] = (self.active.get(key, (now,))[0], event)
        elif payload == "ON":
            camera, _, sensor = topic.partition("/")
            if sensor == "motion":
                self.motion[camera] = now
            kind = {
                "audio/glass": "glass_shatter",
                "audio/shatter": "glass_shatter",
                "audio/yell": "audio_critical",
            }.get(sensor)
            return [
                r
                for r in self.config.rules
                if r.camera == camera
                and r.kind == kind
                and (
                    not r.correlation_seconds
                    or now - self.motion.get(camera, float("-inf"))
                    <= r.correlation_seconds
                )
            ]
        return []

    def ready(self) -> list[tuple[Rule, dict[str, Any]]]:
        """Emit once per continuous stay, even if no new frame event arrives."""
        now = self.clock()
        self.faces = {k: v for k, v in self.faces.items() if now - v[2] < 60}
        # An end that never arrived would otherwise stay in memory
        self.staying = {k: v for k, v in self.staying.items() if now - v < 86400}
        result = []
        for key, (start, event) in list(self.active.items()):
            rule = self.config.rules[key[1]]
            if now - start >= rule.min_duration_seconds:
                result.append((rule, event))
                self.staying.setdefault(key, start)
                del self.active[key]
        return result


class CameraHealthWatchdog:
    def __init__(self, threshold: int, clock: Clock = time.time) -> None:
        self.threshold = threshold
        self.clock = clock
        self.since: dict[str, float] = {}
        self.failed: set[str] = set()
        self.status: dict[str, bool] = {}

    def sample(self, key: str, healthy: bool) -> str | None:
        """Debounce outages and emit a single recovery per incident."""
        now = self.clock()
        self.status[key] = healthy
        if healthy:
            self.since.pop(key, None)
            if key in self.failed:
                self.failed.remove(key)
                return key.split("_")[0] + "_recovered"
        elif (
            now - self.since.setdefault(key, now) >= self.threshold
            and key not in self.failed
        ):
            self.failed.add(key)
            return key
        return None
