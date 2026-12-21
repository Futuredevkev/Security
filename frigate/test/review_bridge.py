"""Drive isolated review API requests from the production bundle over stdin."""

import json
import os
import sys
from types import SimpleNamespace

from frigate.api import security_alerts
from frigate.test.test_security_chat import SecurityChat


def main() -> None:
    """Keep the synthetic administrator session inside this disposable process."""
    case = SecurityChat()
    try:
        case.setUp()
        case.app.include_router(security_alerts.router)
        folder = case.lab.root
        case.config.cameras["front"].zones["gate"] = SimpleNamespace(enabled=True)
        hour = int(case.lab.now // 3600 - 1) * 3600
        settings = folder / "review.json"
        settings.write_text(
            json.dumps(
                dict(
                    generation="lab",
                    views=dict(front="gate"),
                    synthetic=True,
                    days=60,
                    hours=dict(
                        front=dict(
                            zone="gate",
                            source="activity",
                            revision=1,
                            stamp=hour,
                            values=[50, 10, 10, None, 10, 10],
                            verified=True,
                        )
                    ),
                )
            )
        )
        os.environ["FRIGATE_REVIEW_POLICY"] = str(settings)
        os.environ["FRIGATE_SECURITY_CHAT_LOCKS"] = str(folder)
        print("ready", flush=True)
        for line in sys.stdin:
            item = json.loads(line)
            assert item["path"] in ("/chat/security", "/security-alerts/learning")
            (folder / "healthy").touch()
            reply = case.client.post(item["path"], json=item["body"])
            print(
                json.dumps(dict(status=reply.status_code, json=reply.json())),
                flush=True,
            )
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
