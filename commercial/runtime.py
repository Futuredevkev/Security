"""Coordinate the optional observer outside NVR and database lifecycles."""

import logging
import shutil
import sqlite3
import time
from threading import Lock

from . import backup
from .db import DatabaseBusy, InvalidDatabase
from .insights.engine import Engine
from .mqtt import Adapter
from .service import Refusal, Service, Session
from .store import Row

logger = logging.getLogger(__name__)


class Runtime:
    """Serialize adapter state changes after committed owner commands."""

    def __init__(self, service: Service):
        self.service = service
        self.engine: Engine | None = None
        self.adapter: Adapter | None = None
        self.lock = Lock()
        self.failed = False

    def _available_mb(self) -> int:
        return shutil.disk_usage(self.service.settings.database.parent).free // 1024**2

    def space_available(self) -> bool:
        """Stop new admin writes before exhausting the configured disk reserve."""
        return self._available_mb() >= self.service.settings.min_free_mb

    def covered(self) -> bool:
        """Allow verification only after the consumer has handled known losses."""
        adapter = self.adapter
        engine = self.engine
        if not adapter or not engine:
            return False
        status = adapter.status()
        return (
            status.get("state") == "online"
            and not status.get("loss_pending")
            and not engine.gap
        )

    def reconcile(self) -> None:
        """Follow the latest committed grant, including after restart or retry."""
        source = self.service.settings.mqtt
        if not source:
            return
        with self.lock:
            try:
                with self.service.store() as store:
                    if not store.find(
                        "installations", source.organization_id, source.installation_id
                    ):
                        raise InvalidDatabase("Unknown MQTT installation")
                    enabled = store.enabled(
                        source.organization_id,
                        source.installation_id,
                        self.service.source_id,
                    )
            except (DatabaseBusy, InvalidDatabase, sqlite3.Error, OSError):
                self._stop()
                raise
            if enabled and self.adapter is None:
                adapter = Adapter(source)
                limits = self.service.settings.insights
                if limits:
                    self.engine = Engine(self.service, self.space_available)
                    adapter.sink = self.engine.tick
                    adapter.poll_seconds = min(0.2, limits.wait_ms / 1000)
                try:
                    adapter.start()
                except (OSError, ValueError):
                    self.failed = True
                    logger.error("Commercial observer failed to initialize")
                else:
                    self.failed = False
                    self.adapter = adapter
            elif not enabled:
                self._stop()

    def _stop(self) -> None:
        self.engine = None
        if self.adapter:
            self.adapter.stop()
            self.adapter = None
        self.failed = False

    def stop(self) -> None:
        """Release the optional adapter on shutdown."""
        with self.lock:
            self._stop()

    def health(self, session: Session) -> Row:
        """Reveal diagnostics only to administrators of the corresponding scope."""
        with self.lock, self.service.store() as store:
            actor = self.service.actor(store, session)
            if actor["role"] not in {"admin", "owner"}:
                raise Refusal(403, "forbidden")
            source = self.service.settings.mqtt
            status: Row = {"state": "disabled", "configured": False, "enabled": False}
            if source and source.organization_id == actor["organization_id"]:
                enabled = store.enabled(
                    source.organization_id,
                    source.installation_id,
                    self.service.source_id,
                )
                status.update(
                    configured=True,
                    installation_id=source.installation_id,
                    enabled=enabled,
                )
                if self.adapter:
                    status.update(self.adapter.status())
                elif self.failed:
                    status.update(state="stopped", failures=1)
            settings = self.service.settings
            return {
                "ready": self.space_available(),
                "backup": backup.health(settings.backup, int(time.time())),
                "mqtt": status,
                "storage": {
                    "free_mb": self._available_mb(),
                    "reserve_mb": settings.min_free_mb,
                    "database_mb": round(settings.database.stat().st_size / 1024**2, 2),
                },
            }
