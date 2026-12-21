"""Smoke test the camera-only application without optional packages."""

import subprocess
import sys
from unittest import TestCase


class CameraOnly(TestCase):
    def test_import_without_optional_domains(self) -> None:
        """Use a fresh interpreter so loaded bridge modules cannot mask a dependency."""
        subprocess.run(
            [
                sys.executable,
                "-c",
                """
import sys
from types import SimpleNamespace

sys.modules["commercial"] = None
sys.modules["sensors"] = None
from frigate.api import fastapi_app, security_chat

request = SimpleNamespace(app=SimpleNamespace(dispatcher=SimpleNamespace(comms=[])))
result = {}
security_chat._sensors(request, result, lambda: None)
assert result == {"sensorStatus": "absent"}
assert sys.modules["commercial"] is None and sys.modules["sensors"] is None
""",
            ],
            check=True,
            timeout=120,
        )
