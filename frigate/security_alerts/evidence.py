"""Keep the recording of an incident beyond normal recording retention."""

import asyncio
import os

from frigate.config import FrigateConfig
from frigate.jobs.export import ExportJob, get_export_job, start_export_job
from frigate.models import Export, Recordings
from frigate.types import JobStatusTypesEnum
from frigate.util.recording_coverage import recording_overlap
from frigate.util.services import get_video_properties

from .store import Record

PREFIX = "incident_"
SECONDS_BEFORE = 30
SECONDS_AFTER = 60


class EvidenceError(Exception):
    """The recording could not be saved this time."""


class RecordingEvidence:
    """Save incident video through the recorder's own export queue."""

    def __init__(self, config: FrigateConfig) -> None:
        self.config = config
        self.limit = config.security_alerts.evidence_max_mb * 1024**2

    @staticmethod
    def key(incident: str) -> str:
        """Derive the export from the incident, so retries never duplicate it."""
        return PREFIX + incident[:16]

    def available(self, incident: str) -> str | None:
        """Return the export of an incident while its file is still listed."""
        key = self.key(incident)
        found = Export.get_or_none(
            (Export.id == key) & (Export.in_progress == False)  # noqa: E712
        )
        return key if found else None

    def used(self) -> int:
        """Measure what saved incidents occupy on disk."""
        total = 0
        for row in Export.select(Export.video_path).where(Export.id.startswith(PREFIX)):
            try:
                total += os.path.getsize(row.video_path)
            except OSError:
                continue
        return total

    def save(self, item: Record) -> bool:
        """Queue the export once and return whether its file is complete."""
        key = self.key(item["id"])
        job = get_export_job(self.config, key)
        if job and job.status in (
            JobStatusTypesEnum.queued,
            JobStatusTypesEnum.running,
        ):
            return False
        export = Export.get_or_none(Export.id == key)
        if export:
            # A restart marks an interrupted export as complete, readable or not
            if export.in_progress or not self.readable(export.video_path):
                raise EvidenceError("Export incomplete")
            return True
        if job and job.status == JobStatusTypesEnum.failed:
            # Finished jobs stay listed for a few seconds
            raise EvidenceError("Export failed")
        if self.used() >= self.limit:
            raise EvidenceError("Evidence storage limit reached")
        start = item["created"] - SECONDS_BEFORE
        end = item["created"] + SECONDS_AFTER
        if (
            not Recordings.select()
            .where(
                recording_overlap(start, end) & (Recordings.camera == item["camera"])
            )
            .exists()
        ):
            raise EvidenceError("No recording")
        start_export_job(
            self.config,
            ExportJob(
                id=key,
                camera=item["camera"],
                name=f"{item['category']} {item['camera']} {item['id'][:8]}",
                request_start_time=int(start),
                request_end_time=int(end),
            ),
        )
        return False

    def readable(self, path: str) -> bool:
        """Check that the saved file opens as a video."""
        found = asyncio.run(get_video_properties(self.config.ffmpeg, path))
        return bool(found.get("width"))
