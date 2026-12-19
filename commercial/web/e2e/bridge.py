"""Serve Playwright's intercepted API requests through an isolated ASGI client."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from fastapi.testclient import TestClient

from commercial.api import create_app
from commercial.models import Settings


def main() -> None:
    """Keep the application lifespan and temporary database scoped to one test."""
    with TemporaryDirectory() as folder:
        settings = Settings.model_validate(
            {
                "origin": "https://admin.test",
                "database": Path(folder).resolve() / "test.db",
                "secret": "x" * 32,
                "setup_token": "t" * 32,
                "min_free_mb": 1,
            }
        )
        with TestClient(create_app(settings), base_url=settings.origin) as client:
            for line in sys.stdin:
                request: dict[str, Any] = json.loads(line)
                client.cookies.clear()
                response = client.request(
                    request["method"],
                    request["path"],
                    content=request["body"],
                    headers=request["headers"],
                )
                print(
                    json.dumps(
                        {
                            "status": response.status_code,
                            "headers": dict(response.headers),
                            "body": response.text,
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    main()
