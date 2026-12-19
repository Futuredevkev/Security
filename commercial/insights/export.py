"""Owner-only aggregate downloads with a final grant check."""

import csv
from io import StringIO
from threading import Lock

from ..runtime import Runtime
from ..service import Refusal, Session
from .report import Window
from .views import authorize, report


class Exports:
    """Bound concurrent report generation per installation in the local process."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.active: set[str] = set()

    def build(self, runtime: Runtime, session: Session, window: Window) -> str:
        """Write only generated dates, fixed labels and aggregate numbers."""
        device = window.installation_id
        with runtime.service.store() as store:
            authorize(runtime.service, store, session, device, True)
        with self.lock:
            if device in self.active:
                raise Refusal(409, "conflict")
            self.active.add(device)
        try:
            result = report(runtime, session, window, True)
            output = StringIO(newline="")
            writer = csv.writer(output)
            columns = [
                "period",
                "entries",
                "exits",
                "visits",
                "visit_seconds",
                "samples",
                "dwell_seconds",
                "ambiguous",
                "incomplete",
                "late",
                "gaps",
            ]
            writer.writerow(
                [
                    "installation_id",
                    "access_id",
                    "resolution",
                    "start",
                    "end",
                    "zone",
                    "business_hour",
                    "calibration",
                    "coverage",
                    *columns,
                ]
            )
            for row in result["items"]:
                writer.writerow(
                    [
                        device,
                        window.access_id or "all",
                        window.period,
                        result["start"],
                        result["end"],
                        result["timezone"],
                        result["business_hour"],
                        window.calibration,
                        "unknown",
                        *(row[k] for k in columns),
                    ]
                )
            with runtime.service.store(write=True) as store:
                actor, installation = authorize(
                    runtime.service, store, session, device, True
                )
                store.audit(actor, "insights.export", device, installation["branch_id"])
            return output.getvalue()
        finally:
            with self.lock:
                self.active.remove(device)
