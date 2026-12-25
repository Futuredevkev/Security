"""Use the synthetic portal fixture in Chromium without a listening server."""

from __future__ import annotations

import base64
import json
import secrets
import sys
import time
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr

from commercial.contact_preferences import VerificationDelivery
from commercial.loyalty import Loyalty
from commercial.models import PrivateKeyring, PushSettings
from commercial.portal import create_app as create_portal_app
from commercial.reward_push import write_push_credentials_file
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import command, launch
from commercial.tests.test_portal import PORTAL, PortalFixture


def seed_pages(fixture: PortalFixture) -> None:
    """Provide a second page of each listing in the disposable portal database."""
    with fixture.db.transaction(write=True) as conn:
        customer, member = conn.execute(
            "SELECT customer_id,member_id FROM loyalty_link"
        ).fetchone()
        now = int(time.time())
        for _ in range(51):
            Loyalty(
                conn,
                fixture.org,
                fixture.branch_id,
                fixture.identity["id"],
                now,
                uuid4().hex,
            ).adjust(customer, 1)
        # Only listing projections are needed. Do not replay real sales or shifts.
        for index in range(26):
            actor, register = uuid4().hex, uuid4().hex
            conn.execute(
                """INSERT INTO users(id,organization_id,username,password_hash,role,branch_id)
                VALUES(?,?,?,'unused','cashier',?)""",
                (actor, fixture.org, f"operator{index}", fixture.branch_id),
            )
            conn.execute(
                "INSERT INTO registers(id,organization_id,branch_id,name) VALUES(?,?,?,?)",
                (register, fixture.org, fixture.branch_id, f"Desk {index}"),
            )
            conn.execute(
                """INSERT INTO sales_shift(organization_id,branch_id,register_id,id,
                actor_id,opened,currency,timezone,opening,expected)
                VALUES(?,?,?,?,?,?,'UYU','America/Montevideo',0,0)""",
                (fixture.org, fixture.branch_id, register, uuid4().hex, actor, now),
            )
            conn.execute(
                """INSERT INTO sales_entry(seq,organization_id,branch_id,id,actor_id,
                action,ts,day,timezone,currency,member_id,amount,payments,items)
                VALUES(?,?,?,?,?,'purchase',?,date(?,'unixepoch'),'UTC','UYU',?,?,'{}','[]')""",
                (
                    100 + index,
                    fixture.org,
                    fixture.branch_id,
                    uuid4().hex,
                    actor,
                    now,
                    now,
                    member,
                    100 + index,
                ),
            )


def _seed_walkin_winner(fixture: PortalFixture) -> str:
    """Enroll a walk-in winner with no phone and no portal account and post one purchase."""
    res = fixture.staff.post(
        ROOT + "customers/write",
        json=dict(
            action="enroll",
            branch_id=fixture.branch_id,
            name="Walkin Winner",
            language="es-UY",
            consent=True,
            visits=False,
        ),
        headers={"Idempotency-Key": str(uuid4())},
    )
    if res.status_code != 200:
        raise RuntimeError(f"Walk-in enroll failed: {res.text}")
    data = res.json()
    cust_id = str(data["id"])
    qr_code = str(data["code"])
    with fixture.db.transaction(write=True) as conn:
        Loyalty(
            conn,
            fixture.org,
            fixture.branch_id,
            None,
            int(time.time()),
            uuid4().hex,
        ).join(cust_id, segmentation=True)
    preview = fixture.staff_action("preview", amount=45000, code=qr_code)
    fixture.staff_action(
        "purchase",
        amount=45000,
        expected_points=preview["points"],
        code=qr_code,
        version=preview["version"],
        program_version=1,
        payments={"cash": 45000},
    )
    return cust_id


def _seed_portal_purchase(fixture: PortalFixture, portal_number: str) -> None:
    """Post one qualifying purchase for a joined portal customer."""
    with fixture.db.transaction(write=True) as conn:
        row = conn.execute(
            """SELECT l.member_id FROM portal_account pa
               JOIN loyalty_link l ON l.customer_id=pa.customer_id
               WHERE pa.number=?""",
            (portal_number,),
        ).fetchone()
        if row is None:
            raise RuntimeError("Portal member not found")
        member_id = str(row["member_id"])
        now = int(time.time())
        seq_row = conn.execute(
            "SELECT coalesce(max(seq), 0) FROM sales_entry"
        ).fetchone()
        next_seq = int(seq_row[0]) + 1
        conn.execute(
            """INSERT INTO sales_entry(seq,organization_id,branch_id,id,actor_id,
            action,ts,day,timezone,currency,member_id,amount,payments,items)
            VALUES(?,?,?,?,?,'purchase',?,date(?,'unixepoch'),'UTC','UYU',?,?,'{}','[]')""",
            (
                next_seq,
                fixture.org,
                fixture.branch_id,
                uuid4().hex,
                fixture.identity["id"],
                now,
                now,
                member_id,
                60000,
            ),
        )


def main() -> None:
    """Keep one disposable branch and ASGI session for each test."""
    member_mode = "--member-experience" in sys.argv[1:]
    fixture = PortalFixture()
    latest_otp: dict[str, str | None] = {"code": None}

    def capture_verification(delivery: VerificationDelivery) -> None:
        latest_otp["code"] = delivery.code

    try:
        fixture.setUp()
        if member_mode:
            keyring = PrivateKeyring(
                active_key_id="k1",
                keys={
                    "k1": SecretStr(
                        base64.b64encode(secrets.token_bytes(32)).decode("ascii")
                    )
                },
            )
            photos_dir = fixture.settings.database.parent / "e2e_portal_photos"
            vapid_path = fixture.settings.database.parent / "e2e_push_vapid.json"
            write_push_credentials_file(vapid_path, credential_id="v1")
            push_settings = PushSettings(
                enabled=True,
                maturity="locally_tested",
                subject="mailto:e2e@example.test",
                credentials_file=vapid_path,
            )
            fixture.config = fixture.config.model_copy(
                update=dict(
                    private_profiles=True,
                    private_keyring=keyring,
                    private_photos_dir=photos_dir,
                    push=push_settings,
                )
            )
            fixture.staff = fixture.login(settings=fixture.config)
            fixture.portal = fixture.enterContext(
                TestClient(
                    create_portal_app(
                        fixture.config, verification_sender=capture_verification
                    ),
                    base_url=PORTAL,
                    headers={"Origin": PORTAL},
                )
            )
        fixture.prepare()
        cid = launch(fixture)
        fixture.change(
            "users",
            username="manager",
            role="manager",
            password=PASSWORD,
            branch_id=fixture.branch_id,
        )
        manager = fixture.connect(fixture.config)

        if member_mode:
            _seed_walkin_winner(fixture)
            invite_b = fixture.staff_action("invite")["code"]
            print(
                json.dumps(
                    {
                        "code": fixture.invitation,
                        "code_b": invite_b,
                        "org": fixture.org,
                        "cid": cid,
                    }
                ),
                flush=True,
            )
        else:
            print(
                json.dumps({"code": fixture.invitation, "org": fixture.org}),
                flush=True,
            )

        for line in sys.stdin:
            request = json.loads(line)
            if "control" in request:
                ctrl = request["control"]
                if ctrl == "last_otp":
                    print(json.dumps({"code": latest_otp["code"]}), flush=True)
                elif ctrl == "seed_winner_and_close":
                    _seed_portal_purchase(fixture, str(request["number"]))
                    with patch("commercial.campaigns.time") as clock:
                        clock.time.return_value = int(time.time()) + 86400
                        command(fixture, "close", id=cid, version=3)
                    print(json.dumps({"closed": True}), flush=True)
                else:
                    print(json.dumps({"error": "unknown_control"}), flush=True)
                continue

            client = manager if request.get("staff") else fixture.portal
            client.cookies.clear()
            client.headers.pop("Origin", None)
            content: bytes | str | None
            if request.get("body_b64") is not None:
                content = base64.b64decode(request["body_b64"])
            else:
                content = request.get("body")
            response = client.request(
                request["method"],
                request["path"],
                content=content,
                headers=request["headers"],
            )
            if (
                not member_mode
                and response.status_code == 200
                and request["path"] == "/api/v1/account"
                and json.loads(request["body"] or "{}").get("action") == "join"
            ):
                seed_pages(fixture)
            if (
                not member_mode
                and response.status_code == 200
                and request["path"] == "/api/v1/account"
                and json.loads(request["body"] or "{}").get("action") == "claim"
            ):
                # Advance only the owner's close clock after the synthetic tickets.
                with patch("commercial.campaigns.time") as clock:
                    clock.time.return_value = int(time.time()) + 86400
                    command(fixture, "close", id=cid, version=3)

            ctype = response.headers.get("content-type", "")
            is_binary = ctype.startswith("image/")
            print(
                json.dumps(
                    {
                        "status": response.status_code,
                        "headers": dict(response.headers),
                        "body": None if is_binary else response.text,
                        "body_b64": (
                            base64.b64encode(response.content).decode("ascii")
                            if is_binary
                            else None
                        ),
                    }
                ),
                flush=True,
            )
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
