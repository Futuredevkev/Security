"""Incident video kept through the recorder's export queue."""

import os
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from frigate.config import FrigateConfig
from frigate.models import Export, ExportCase, Recordings
from frigate.security_alerts.evidence import EvidenceError, RecordingEvidence
from frigate.test.http_api.base_http_test import BaseTestHttp

MODULE = "frigate.security_alerts.evidence."
ITEM = {
    "id": "0123456789abcdef0123456789abcdef",
    "camera": "front_door",
    "category": "intrusion",
    "created": 1000.5,
}
KEY = "incident_0123456789abcdef"


class TestSecurityEvidence(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Export, ExportCase, Recordings])
        self.evidence = RecordingEvidence(FrigateConfig(**self.minimal_config))
        self.job = self.enterContext(patch(MODULE + "get_export_job"))
        self.job.return_value = None
        self.start = self.enterContext(patch(MODULE + "start_export_job"))

    def export(self, key: str, path: str, busy: bool = False) -> None:
        Export.create(
            id=key,
            camera="front_door",
            name=key,
            date=1000,
            video_path=path,
            thumb_path=path + ".webp",
            in_progress=busy,
        )

    def test_queues_the_surrounding_minute_and_a_half(self) -> None:
        self.insert_mock_recording("clip", 1005, 1015)
        self.assertFalse(self.evidence.save(ITEM))
        job = self.start.call_args.args[1]
        self.assertEqual((job.id, job.camera), (KEY, "front_door"))
        self.assertEqual((job.request_start_time, job.request_end_time), (970, 1060))
        self.assertLessEqual(len(job.id), Export.id.max_length)
        for status in ("queued", "running"):
            self.job.return_value = SimpleNamespace(status=status)
            self.assertFalse(self.evidence.save(ITEM))
        self.start.assert_called_once()
        self.job.return_value = SimpleNamespace(status="failed")
        with self.assertRaisesRegex(EvidenceError, "failed"):
            self.evidence.save(ITEM)

    def test_needs_a_recording_of_that_camera_and_time(self) -> None:
        self.insert_mock_recording("late", 1100, 1110)
        with self.assertRaisesRegex(EvidenceError, "No recording"):
            self.evidence.save(ITEM)
        self.insert_mock_recording("clip", 1005, 1015)
        with self.assertRaisesRegex(EvidenceError, "No recording"):
            self.evidence.save({**ITEM, "camera": "garage"})
        self.start.assert_not_called()

    def test_only_a_readable_file_counts_as_saved(self) -> None:
        self.export(KEY, "/missing/broken.mp4", busy=True)
        self.assertIsNone(self.evidence.available(ITEM["id"]))
        with self.assertRaisesRegex(EvidenceError, "incomplete"):
            self.evidence.save(ITEM)
        Export.update(in_progress=False).execute()
        with self.assertRaisesRegex(EvidenceError, "incomplete"):
            self.evidence.save(ITEM)
        with patch.object(self.evidence, "readable", return_value=True):
            self.assertTrue(self.evidence.save(ITEM))
        self.assertEqual(self.evidence.available(ITEM["id"]), KEY)

    def test_stops_at_the_storage_limit(self) -> None:
        self.insert_mock_recording("clip", 1005, 1015)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "old.mp4")
            with open(path, "wb") as file:
                file.write(b"x" * 100)
            self.export("front_door_abc", path)
            self.assertEqual(self.evidence.used(), 0)
            Export.update(id="incident_ffffffffffffffff").execute()
            self.assertEqual(self.evidence.used(), 100)
            self.evidence.limit = 100
            with self.assertRaisesRegex(EvidenceError, "limit"):
                self.evidence.save(ITEM)
            self.start.assert_not_called()
