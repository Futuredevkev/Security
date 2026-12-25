"""Staff inbox and store chat, with a local HTTPS server in place of Telegram."""

import http.server
import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from commercial import staff_notices
from commercial.models import TelegramSettings
from commercial.service import Service
from commercial.staff_notices import Reply
from commercial.store import Row
from commercial.tests.test_api import ROOT
from commercial.tests.test_orders import RULES, OrdersFixture
from commercial.tests.test_reward_sms import LocalHttpsSmsServer, _generate_loopback_pki

TOKEN = "123456789:" + "synthetic_token_" * 2


class TestStaffNotices(OrdersFixture):
    def setUp(self) -> None:
        super().setUp()
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        token = Path(root.name) / "telegram-token"
        token.write_text(TOKEN + "\n", encoding="utf-8")
        self.chat = TelegramSettings(token_file=token, chats={self.branch_id: "-1001"})
        self.service = Service(self.config.model_copy(update={"telegram": self.chat}))
        self.order("configure", self.owner_session, rules=RULES)

    def inbox(self, client: TestClient, **fields: Any) -> Row:
        response = client.post(
            ROOT + "staff/notices", json={"action": "list", **fields}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return dict(response.json())

    def returned(self) -> str:
        sent = self.sent()
        desk = dict(client=self.desk, register_id=self.register)
        self.order("claim", id=sent["id"], version=2, **desk)
        self.order("return", id=sent["id"], version=3, return_reason="stock", **desk)
        return str(sent["id"])

    def queue(self, now: int) -> None:
        with self.service.store(write=True) as store:
            staff_notices.record(
                store.conn,
                chats=self.chat,
                org=self.org,
                branch=self.branch_id,
                event="sale.disputed",
                audience=staff_notices.RESPONSIBLE,
                subject=uuid4().hex,
                occurrence="1",
                reason="",
                now=now,
            )

    def states(self) -> list[str]:
        with self.db.transaction() as conn:
            return [
                str(row[0])
                for row in conn.execute("SELECT telegram FROM staff_notice ORDER BY ts")
            ]

    def test_returned_order_reaches_only_its_seller(self) -> None:
        order_id = self.returned()
        found = self.inbox(self.seller)
        self.assertEqual(found["unread"], 1)
        item = found["items"][0]
        self.assertEqual(
            (item["event"], item["subject"], item["reason"], item["unread"]),
            ("order.returned", order_id, "stock", True),
        )
        for other in (self.desk, self.owner_session):
            self.assertEqual(self.inbox(other)["items"], [])
            # A worker cannot acknowledge the notice of another one
            self.inbox(other, action="read", ids=[item["id"]])
        self.assertEqual(self.inbox(self.seller)["unread"], 1)
        for _ in range(2):
            self.inbox(self.seller, action="read", ids=[item["id"]])
        found = self.inbox(self.seller)
        self.assertEqual((found["unread"], len(found["items"])), (0, 1))
        self.assertEqual(self.states(), ["off"])

    def test_responsible_staff_and_retention(self) -> None:
        now = int(time.time())
        self.queue(now)
        self.assertEqual(self.inbox(self.owner_session)["unread"], 1)
        self.assertEqual(self.inbox(self.desk)["unread"], 0)
        self.assertEqual(self.inbox(self.seller)["unread"], 0)
        self.queue(now + staff_notices.KEEP_SECONDS + 1)
        self.assertEqual(len(self.states()), 1)

    def test_chat_retries_only_what_was_not_sent(self) -> None:
        now = int(time.time())
        replies: list[Reply] = []
        texts: list[tuple[str, str]] = []

        def send(_: TelegramSettings, chat: str, text: str) -> Reply:
            texts.append((chat, text))
            return replies.pop(0)

        def deliver(at: int) -> bool:
            return staff_notices.deliver(self.service, now=at, send=send)

        self.queue(now)
        replies[:] = [Reply("retry", 90), Reply("sent")]
        self.assertTrue(deliver(now))
        self.assertFalse(deliver(now + 89))
        self.assertTrue(deliver(now + 90))
        self.assertEqual(self.states(), ["sent"])
        self.assertEqual({chat for chat, _ in texts}, {"-1001"})
        self.assertNotIn(self.branch_id, texts[0][1])

        self.queue(now + 100)
        replies[:] = [Reply("uncertain")]
        self.assertTrue(deliver(now + 100))
        self.assertFalse(deliver(now + 2000))
        self.assertEqual(self.states(), ["sent", "uncertain"])

        # A message from before a long outage is not sent late
        self.queue(now + 200)
        self.assertFalse(deliver(now + 200 + staff_notices.CHAT_SECONDS + 1))
        self.assertEqual(self.states()[-1], "expired")
        self.assertEqual(self.inbox(self.owner_session)["chat_failed"], 2)

        # The process stopped between sending and saving the result
        self.queue(now + 300)
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE staff_notice SET telegram='sending' WHERE telegram='queued'"
            )
        self.assertFalse(deliver(now + 300))
        self.assertEqual(self.states()[-1], "uncertain")
        self.assertEqual(replies, [])


class TestTelegramRequest(unittest.TestCase):
    def test_replies_over_tls(self) -> None:
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        ca, cert, key, _ = _generate_loopback_pki(Path(root.name))
        script: list[tuple[int, Row]] = []
        seen: list[tuple[str, Row]] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                """Keep the token in the path out of the test output."""

            def do_POST(self) -> None:
                size = int(self.headers["Content-Length"])
                seen.append((self.path, json.loads(self.rfile.read(size))))
                status, body = script.pop(0)
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = LocalHttpsSmsServer(cert, key)
        server._server.RequestHandlerClass = Handler
        server.start()
        self.addCleanup(server.stop)
        token = Path(root.name) / "token"
        token.write_text(TOKEN, encoding="utf-8")
        settings = TelegramSettings(
            token_file=token,
            chats={"0" * 32: "5"},
            api_base_url=server.base_url,
            ca_file=ca,
            timeout_seconds=3,
        )
        script[:] = [
            (200, {"ok": True}),
            (200, {"ok": False}),
            (429, {"parameters": {"retry_after": 7}}),
            (403, {"ok": False}),
            (502, {}),
        ]
        replies = [
            staff_notices.send_telegram(settings, "5", "Aviso") for _ in script[:]
        ]
        self.assertEqual(
            replies,
            [
                Reply("sent"),
                Reply("uncertain"),
                Reply("retry", 7),
                Reply("failed"),
                Reply("uncertain"),
            ],
        )
        self.assertEqual(
            seen[0], (f"/bot{TOKEN}/sendMessage", {"chat_id": "5", "text": "Aviso"})
        )
        # Nobody sends to the real service before the owner approves it
        public = settings.model_copy(
            update={"api_base_url": "https://api.telegram.org"}
        )
        self.assertEqual(
            staff_notices.send_telegram(public, "5", "Aviso"), Reply("failed")
        )
        token.write_text("not a token", encoding="utf-8")
        self.assertEqual(
            staff_notices.send_telegram(settings, "5", "Aviso"), Reply("failed")
        )


if __name__ == "__main__":
    unittest.main()
