"""Use the synthetic portal fixture in Chromium without a listening server."""

import json
import sys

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
