"""Optional supervised local outbox worker for authorized reward notices.

Starts only when host configuration enables ``Settings.reward_dispatcher``, and
even then remains idle until an organization owner explicitly enables and
unpauses dispatch policy (defaulting to rehearsal mode).
"""

from __future__ import annotations

import logging
import secrets
import sqlite3
from collections.abc import Mapping
from threading import Event, Thread

from .contact_preferences import ExternalChannel
from .db import DatabaseBusy, InvalidDatabase
from .reward_notices import (
    MAX_BATCH_SIZE,
    NoticeTransport,
    PollCursor,
    dispatch_batch,
    poll_accepted_dispatches,
    reconcile_unknown_dispatches,
)
from .runtime import Runtime

logger = logging.getLogger(__name__)

# About four minutes. An SMS normally arrives in seconds, and each poll is one
# request to the provider for every message still on its way
ACCEPTED_POLL_TICKS = 240


class RewardDispatcher:
    """Process due reward notices in bounded short-lock batches with clean shutdown."""

    def __init__(
        self,
        runtime: Runtime,
        *,
        transports: Mapping[ExternalChannel, NoticeTransport] | None = None,
        rehearsal_transport: NoticeTransport | None = None,
    ):
        self.runtime = runtime
        self.transports = transports
        self.rehearsal_transport = rehearsal_transport
        self.worker_id = f"dispatcher-{secrets.token_hex(6)}"
        self.stop_signal = Event()
        self.worker = Thread(target=self._run, name="reward-dispatcher", daemon=True)

    @property
    def running(self) -> bool:
        """Report whether the optional supervised worker thread is active."""
        return self.worker.is_alive()

    def start(self) -> None:
        """Start only on an enabled commercial deployment with reward_dispatcher=True."""
        settings = self.runtime.service.settings
        if settings.sales and settings.customers and settings.reward_dispatcher:
            self.worker.start()

    def stop(self) -> None:
        """Leave queued notices durable for the next process within a bounded deadline."""
        self.stop_signal.set()
        if self.worker.is_alive():
            self.worker.join(3)
            if self.worker.is_alive():
                logger.warning("Reward dispatcher shutdown deadline reached")

    def _run(self) -> None:
        delay = 1.0
        ticks = 0
        unknown, accepted = PollCursor(), PollCursor()
        while not self.stop_signal.wait(delay):
            try:
                if not self.runtime.space_available():
                    delay = 10.0
                    continue
                processed = dispatch_batch(
                    self.runtime.service,
                    transports=self.transports,
                    rehearsal_transport=self.rehearsal_transport,
                    worker_id=self.worker_id,
                    max_batch=MAX_BATCH_SIZE,
                )
                ticks += 1
                if ticks % 15 == 0 and self.transports:
                    reconcile_unknown_dispatches(
                        self.runtime.service,
                        transports=self.transports,
                        cursor=unknown,
                    )
                if ticks % ACCEPTED_POLL_TICKS == 0:
                    poll_accepted_dispatches(
                        self.runtime.service,
                        transports=self.transports,
                        cursor=accepted,
                    )
            except (DatabaseBusy, InvalidDatabase, sqlite3.Error, OSError) as exc:
                delay = min(30.0, max(1.0, delay * 2.0))
                logger.warning("Reward dispatch postponed (%s)", type(exc).__name__)
            else:
                delay = 0.2 if processed == MAX_BATCH_SIZE else 1.0
