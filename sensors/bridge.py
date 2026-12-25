"""Optional, serialized Frigate integration with isolated preview stores."""

import json
import queue
import sqlite3
import threading
import uuid
from contextlib import closing
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, TypeAdapter, model_validator

from frigate.security_alerts.config import Name
from frigate.security_alerts.policy import Clock

from .contract import METRICS, Device, Rulebook, Signal, Site, Strict
from .lab import Lab, Role


class Installation(Strict):
    site: Site
    mode: Literal["simulation", "monitor"]
    users: dict[Name, Role] = Field(min_length=1, max_length=120)
    devices: dict[Name, Device] = Field(min_length=1, max_length=64)
    cameras: dict[Name, Name] = Field(default_factory=dict)
    rules: Rulebook = Field(default_factory=lambda: Rulebook(version="initial"))

    @model_validator(mode="after")
    def _validate(self) -> Self:
        sources = {d.gateway for d in self.devices.values()}
        if self.mode == "simulation" and self.cameras:
            raise ValueError("Simulation cannot subscribe to cameras")
        if (
            sources.intersection(
                self.users.keys() - {u for u, r in self.users.items() if r == "gateway"}
            )
            or "internal" in sources | self.users.keys()
        ):
            raise ValueError("Reserved identity")
        if len(set(self.cameras.values())) != len(self.cameras):
            raise ValueError("Ambiguous camera mapping")
        for name, device in self.devices.items():
            if device.profile.protocol != "json":
                raise ValueError("Unknown adapter")
            if name in self.cameras.values():
                if device.gateway != "nvr" or device.profile.capabilities != {"video"}:
                    raise ValueError("Invalid video source")
            elif device.gateway == "nvr" or (
                self.mode == "monitor"
                and (
                    "video" in device.profile.capabilities
                    or self.users.get(device.gateway) != "gateway"
                )
            ):
                raise ValueError("Invalid gateway")
        if not set(self.cameras.values()) <= self.devices.keys():
            raise ValueError("Unknown camera device")
        if "nvr" in self.users:
            raise ValueError("Reserved gateway")
        return self


class Station:
    def __init__(self, root: Path, config: Installation, clock: Clock):
        self.config = config
        self.lock = threading.RLock()
        self.tokens: dict[str, tuple[Role, str, float]] = {}
        path = root / f"{config.mode}-{config.site.installation}.db"
        fresh = not path.exists()
        binding = {"mode": config.mode, "cameras": config.cameras}
        if not fresh:
            # Validate the store before Lab can resume any incomplete routing.
            with closing(
                sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            ) as db:
                row = db.execute(
                    "SELECT value FROM settings WHERE key='binding'"
                ).fetchone()
                if not row or json.loads(row[0]) != binding:
                    raise ValueError("Store binding mismatch")
        self.lab = Lab(path, config.site, clock)
        try:
            lab = self.lab
            if fresh:
                with lab.repo.transaction():
                    lab.repo.save("binding", binding)
            existing = {
                r["id"]: Device.model_validate_json(r["profile"])
                for r in lab.repo.rows("SELECT * FROM devices WHERE retired=0")
            }
            if any(config.devices.get(k) != v for k, v in existing.items()):
                raise ValueError("Device identity changed")
            for name, device in config.devices.items():
                if name not in existing:
                    lab.register(
                        self.token("internal", "installer"), name, device, confirm=True
                    )
            if lab.rules != config.rules:
                lab.configure(
                    self.token("internal", "supervisor"), config.rules, confirm=True
                )
        except (ValueError, PermissionError, OverflowError, sqlite3.Error):
            self.lab.close()
            raise

    def token(self, actor: str, role: Role) -> str:
        """Translate a validated principal into a short-lived local grant."""
        previous, value, until = self.tokens.get(actor, (role, "", 0))
        now = self.lab.clock()
        if previous != role or now >= until or now < until - 3500:
            value = self.lab._issue(actor, role, 3600, "frigate")
            self.tokens[actor] = role, value, now + 3500
        return value

    def submit(self, frame: Signal, gateway: str, retained: bool = False) -> str:
        """Pass through the normal topic, device and capability checks."""
        return self.lab.receive(
            self.token(gateway, "gateway"),
            f"lab/{gateway}/{frame.device}",
            frame.model_dump_json().encode(),
            retained=retained,
        )

    def generate(self, device: str, capability: str, state: str, utc: float) -> str:
        """Sequence a local simulation or mapped motion edge across restarts."""
        source = self.config.devices[device].gateway
        seq = self.lab.repo.rows("SELECT coalesce(max(n),0)+1 AS seq FROM readings")[0][
            "seq"
        ]
        value = None
        unit = None
        if capability in METRICS and state in ("normal", "alarm"):
            unit, low, high, lower, upper = METRICS[capability]
            value = (
                (low if lower is not None else high)
                if state == "alarm"
                else (
                    (lower if lower is not None else low)
                    + (upper if upper is not None else high)
                )
                / 2
            )
        return self.submit(
            Signal(
                version=1,
                device=device,
                event=uuid.uuid4().hex,
                capability=capability,
                epoch=0,
                sequence=seq,
                utc=utc,
                quality="synced",
                state=state if value is None else None,
                unit=unit,
                value=value,
            ),
            source,
        )


class Bridge:
    def __init__(self, root: Path, cameras: set[str], clock: Clock):
        self.clock = clock
        self.stations: dict[str, Station] = {}
        self.routes: dict[str, tuple[Station, str]] = {}
        self.queue: queue.Queue[tuple[Station, str, str, float]] = queue.Queue(256)
        with (root / "sensors.json").open("rb") as manifest:
            raw = manifest.read(262145)
        if len(raw) > 262144:
            raise ValueError("Manifest too large")
        configs = TypeAdapter(list[Installation]).validate_json(raw)
        if not 1 <= len(configs) <= 8:
            raise ValueError("Invalid installation count")
        for config in configs:
            for actor, role in config.users.items():
                if role == "gateway" and any(
                    other is not config and actor in other.users for other in configs
                ):
                    raise ValueError("Gateway identity must be installation-specific")
        try:
            for config in configs:
                key = config.site.installation
                if (
                    key in self.stations
                    or not config.cameras.keys() <= cameras
                    or self.routes.keys() & config.cameras.keys()
                ):
                    raise ValueError("Invalid installation or camera mapping")
                station = Station(root, config, clock)
                self.stations[key] = station
                for camera, device in config.cameras.items():
                    self.routes[camera] = (station, device)
        except (ValueError, OSError, OverflowError, sqlite3.Error):
            self.close()
            raise

    def motion(self, topic: str, payload: object) -> None:
        """Enqueue only configured edges without doing I/O on the publisher."""
        route = self.routes.get(topic.removesuffix("/motion"))
        if (
            route
            and topic.endswith("/motion")
            and isinstance(payload, str)
            and payload in ("ON", "OFF")
        ):
            station, device = route
            try:
                self.queue.put_nowait(
                    (
                        station,
                        device,
                        "active" if payload == "ON" else "clear",
                        self.clock(),
                    )
                )
            except queue.Full:
                station.lab.loss["motion_queue"] += 1

    def work(self) -> None:
        """Run bounded correlation and preview work outside the dispatcher."""
        for _ in range(32):
            try:
                station, device, state, utc = self.queue.get_nowait()
            except queue.Empty:
                break
            with station.lock:
                try:
                    station.generate(device, "video", state, utc)
                except (ValueError, PermissionError, OverflowError, sqlite3.Error):
                    station.lab.loss["motion"] += 1
        for station in self.stations.values():
            with station.lock:
                try:
                    station.lab.drain()
                    station.lab.tick(available=True)
                except sqlite3.Error:
                    station.lab.loss["worker"] += 1

    def close(self) -> None:
        """Release only the dedicated sensor stores."""
        for station in self.stations.values():
            with station.lock:
                station.lab.close()
