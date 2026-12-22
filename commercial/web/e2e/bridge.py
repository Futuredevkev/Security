"""Serve Playwright's intercepted API requests through an isolated ASGI client."""

import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from fastapi.testclient import TestClient

from commercial.api import create_app
from commercial.db import Database
from commercial.insights.service_capacity import QueueSample
from commercial.models import Forecast, Settings
from commercial.mqtt import MqttSettings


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
                "customers": True,
                "sales": True,
                "team": True,
                "synthetic_assistance": True,
                "insights": {"allow_export": True},
            }
        )
        with TestClient(create_app(settings), base_url=settings.origin) as client:
            print("ready", flush=True)
            for line in sys.stdin:
                request: dict[str, Any] = json.loads(line)
                client.cookies.clear()
                response = client.request(
                    request["method"],
                    request["path"],
                    content=request["body"],
                    headers=request["headers"],
                )
                if (
                    request["path"] == "/api/v1/branches"
                    and request["method"] == "POST"
                    and response.status_code == 200
                    and response.json()["name"] == "Centro"
                ):
                    branch = response.json()["id"]
                    settings.forecasts[branch] = Forecast(hour=10)
                    settings.queues[branch] = QueueSample(
                        end=int(time.time()),
                        stations=1,
                        waiting=10,
                        arrivals=[7] * 3,
                        served=[5] * 3,
                        abandoned=[1] * 3,
                        capacity=60,
                        complete=True,
                    )
                    settings.campaign_outcomes.append(branch)
                if (
                    request["path"] == "/api/v1/installations"
                    and request["method"] == "POST"
                    and response.status_code == 200
                    and response.json()["name"] == "Synthetic"
                ):
                    # Provision an offline fixture only. No broker is started.
                    device = response.json()["id"]
                    org = response.json()["organization_id"]
                    settings.mqtt = MqttSettings.model_validate(
                        dict(
                            organization_id=org,
                            installation_id=device,
                            host="example.test",
                            topic_prefix="test",
                            cameras=["door"],
                            username="test",
                            password="test",
                        )
                    )
                    with Database(settings.database).transaction(write=True) as conn:
                        conn.execute(
                            "INSERT INTO access_revision VALUES(?,?,?,1,'','past','A','B','Archive',0,0,0,0)",
                            (org, device, "a" * 32),
                        )
                        conn.execute(
                            "INSERT INTO flow_bucket(organization_id,installation_id,access_id,version,ts,entries,exits) VALUES(?,?,?,1,?,4,3)",
                            (org, device, "a" * 32, int(time.time()) // 300 * 300),
                        )
                if (
                    request["path"] == "/api/v1/installations"
                    and request["method"] == "POST"
                    and response.status_code == 200
                    and response.json()["name"] == "Rates"
                ):
                    source = (
                        response.json()["organization_id"],
                        response.json()["id"],
                        "b" * 32,
                    )
                    start = int(time.time()) // 3600 * 3600 - 10800
                    with Database(settings.database).transaction(write=True) as conn:
                        conn.execute(
                            "INSERT INTO access_revision VALUES(?,?,?,1,'','door','A','B','Gate',1,0,0,1)",
                            source,
                        )
                        conn.executemany(
                            """INSERT INTO flow_bucket(organization_id,installation_id,
                            access_id,version,ts,entries,samples,dwell_seconds)
                            VALUES(?,?,?,1,?,?,5,30)""",
                            [
                                (
                                    *source,
                                    start + 300 * i,
                                    2 if i < 12 else 6 if i < 24 else 0,
                                )
                                for i in range(36)
                            ],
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
