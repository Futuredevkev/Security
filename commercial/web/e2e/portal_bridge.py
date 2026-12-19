"""Use the synthetic portal fixture in Chromium without a listening server."""

import json
import sys
import time
from uuid import uuid4

from commercial.loyalty import Loyalty
from commercial.tests.test_portal import PortalFixture


def main() -> None:
    """Keep one disposable branch and ASGI session for each test."""
    fixture = PortalFixture()
    try:
        fixture.setUp()
        fixture.prepare()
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
                # Exercise a real second page on the disposable one-member fixture.
                with fixture.db.transaction(write=True) as conn:
                    customer = conn.execute(
                        "SELECT customer_id FROM portal_account"
                    ).fetchone()[0]
                    for _ in range(51):
                        Loyalty(
                            conn,
                            fixture.org,
                            fixture.branch_id,
                            fixture.identity["id"],
                            int(time.time()),
                            uuid4().hex,
                        ).adjust(customer, 1)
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
