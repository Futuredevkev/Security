"""Smoke test the camera-only application without optional packages."""

import ast
import subprocess
import sys
from pathlib import Path
from unittest import TestCase


class CameraOnly(TestCase):
    def test_runtime_boundary(self) -> None:
        """Check deferred imports as well as modules reached during startup."""
        root = Path(__file__).resolve().parents[1]
        for path in [root.parent / "local_ai.py", *root.rglob("*.py")]:
            if "test" in path.relative_to(root.parent).parts:
                continue
            for node in ast.walk(ast.parse(path.read_bytes())):
                if isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                elif isinstance(node, ast.Import):
                    names = [item.name for item in node.names]
                else:
                    continue
                for name in names:
                    self.assertNotEqual(name.split(".")[0], "commercial", path)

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
