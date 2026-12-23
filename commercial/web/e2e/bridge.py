"""Serve Playwright's intercepted API requests through an isolated ASGI client."""

import base64
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from fastapi.testclient import TestClient

from commercial import campaigns as commercial_campaigns
from commercial.api import create_app
from commercial.contact_preferences import NOTICE_VERSIONS
from commercial.db import Database
from commercial.insights.service_capacity import QueueSample
from commercial.models import Forecast, Settings
from commercial.mqtt import MqttSettings
from commercial.private_crypto import (
    PURPOSE_PROFILE,
    PURPOSE_VERIFICATION,
    CipherEnvelope,
    resolve_cipher,
    verification_mac_input,
)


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
                "private_profiles": True,
                "private_keyring": {
                    "active_key_id": "k1",
                    "keys": {
                        "k1": base64.b64encode(b"K" * 32).decode("ascii"),
                    },
                },
                "private_photos_dir": Path(folder).resolve() / "photos",
                "sales": True,
                "team": True,
                "synthetic_assistance": True,
                "insights": {"allow_export": True},
            }
        )
        clock_offset = 0

        class _CampaignClock:
            @staticmethod
            def time() -> float:
                return time.time() + clock_offset

        setattr(commercial_campaigns, "time", _CampaignClock)
        with TestClient(create_app(settings), base_url=settings.origin) as client:
            print("ready", flush=True)
            for line in sys.stdin:
                request: dict[str, Any] = json.loads(line)
                client.cookies.clear()
                content: bytes | str | None = (
                    base64.b64decode(request["body_b64"])
                    if request.get("body_b64") is not None
                    else request["body"]
                )
                response = client.request(
                    request["method"],
                    request["path"],
                    content=content,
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
                if (
                    request["path"] == "/api/v1/sales/write"
                    and request["method"] == "POST"
                    and response.status_code == 200
                    and isinstance(request.get("body"), str)
                    and '"PREMIOS-P2"' in request["body"]
                ):
                    # Synthetic E2E fixture helper: advance campaign clock past close window
                    # without mutating immutable campaign/sales rows, and simulate portal phone
                    # verification + WhatsApp award consent for Winner Uno.
                    payload = json.loads(request["body"])
                    branch_id = payload["branch_id"]
                    clock_offset = 3 * 86400
                    with Database(settings.database).transaction(write=True) as conn:
                        camp = conn.execute(
                            "SELECT org FROM campaign WHERE branch=? ORDER BY rowid DESC LIMIT 1",
                            (branch_id,),
                        ).fetchone()
                        if camp is not None:
                            org_id = str(camp["org"])
                            winner = conn.execute(
                                """SELECT p.organization_id, p.branch_id, p.customer_id,
                                          p.enc_version, p.key_id, p.nonce, p.ciphertext,
                                          p.phone_version
                                   FROM customer_private_profile p
                                   JOIN customer c
                                     ON c.organization_id=p.organization_id
                                    AND c.branch_id=p.branch_id
                                    AND c.id=p.customer_id
                                   WHERE p.organization_id=? AND p.branch_id=?
                                     AND c.name='Winner Uno'""",
                                (org_id, branch_id),
                            ).fetchone()
                            if winner is not None:
                                now_ts = int(time.time())
                                cipher = resolve_cipher(settings)
                                decrypted = cipher.decrypt_json(
                                    CipherEnvelope(
                                        enc_version=int(winner["enc_version"]),
                                        key_id=str(winner["key_id"]),
                                        nonce=bytes(winner["nonce"]),
                                        ciphertext=bytes(winner["ciphertext"]),
                                    ),
                                    org_id=org_id,
                                    branch_id=branch_id,
                                    customer_id=str(winner["customer_id"]),
                                    record_type="profile",
                                    purpose=PURPOSE_PROFILE,
                                )
                                phone_val = decrypted.get("phone")
                                if isinstance(phone_val, str):
                                    mac_kid, mac_hex = cipher.mac_hex(
                                        verification_mac_input(
                                            org_id,
                                            branch_id,
                                            str(winner["customer_id"]),
                                            "phone",
                                            int(winner["phone_version"]),
                                            phone_val,
                                        ),
                                        purpose=PURPOSE_VERIFICATION,
                                    )
                                    conn.execute(
                                        """UPDATE customer_private_profile
                                           SET assisted_pending=0
                                           WHERE organization_id=? AND branch_id=?
                                             AND customer_id=?""",
                                        (
                                            org_id,
                                            branch_id,
                                            str(winner["customer_id"]),
                                        ),
                                    )
                                    conn.execute(
                                        """INSERT OR REPLACE INTO customer_contact_verification (
                                               organization_id, branch_id, customer_id,
                                               destination_type, destination_version,
                                               key_id, dest_hmac, method, verified_ts,
                                               revalidation_required, revoked_ts,
                                               revoked_reason, updated_ts
                                           ) VALUES (?, ?, ?, 'phone', ?, ?, ?, 'whatsapp', ?, 0, NULL, NULL, ?)""",
                                        (
                                            org_id,
                                            branch_id,
                                            str(winner["customer_id"]),
                                            int(winner["phone_version"]),
                                            mac_kid,
                                            mac_hex,
                                            now_ts,
                                            now_ts,
                                        ),
                                    )
                                    conn.execute(
                                        """INSERT OR REPLACE INTO customer_contact_consent (
                                               organization_id, branch_id, customer_id,
                                               purpose, channel, granted, notice_version,
                                               version, revalidation_required, source,
                                               updated_ts
                                           ) VALUES (?, ?, ?, 'award_available', 'whatsapp', 1, ?, 1, 0, 'portal', ?)""",
                                        (
                                            org_id,
                                            branch_id,
                                            str(winner["customer_id"]),
                                            NOTICE_VERSIONS["award_available"],
                                            now_ts,
                                        ),
                                    )
                ctype = response.headers.get("content-type", "").lower()
                is_binary = ctype.startswith("image/")
                print(
                    json.dumps(
                        {
                            "status": response.status_code,
                            "headers": dict(response.headers),
                            **(
                                {
                                    "body_b64": base64.b64encode(
                                        response.content
                                    ).decode("ascii")
                                }
                                if is_binary
                                else {"body": response.text}
                            ),
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    main()
