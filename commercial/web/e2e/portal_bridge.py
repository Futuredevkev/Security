"""Use the synthetic portal fixture in Chromium without a listening server."""

import json
import sys
import time
from uuid import uuid4

from commercial.loyalty import Loyalty
from commercial.tests.test_campaigns import launch
from commercial.tests.test_portal import PortalFixture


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


def main() -> None:
    """Keep one disposable branch and ASGI session for each test."""
    fixture = PortalFixture()
    try:
        fixture.setUp()
        fixture.prepare()
        launch(fixture)
        print(json.dumps({"code": fixture.invitation}), flush=True)
        for line in sys.stdin:
            request = json.loads(line)
            fixture.portal.cookies.clear()
            fixture.portal.headers.pop("Origin", None)
            response = fixture.portal.request(
                request["method"],
                request["path"],
                content=request["body"],
                headers=request["headers"],
            )
            if (
                response.status_code == 200
                and request["path"] == "/api/v1/account"
                and json.loads(request["body"] or "{}").get("action") == "join"
            ):
                seed_pages(fixture)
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
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
