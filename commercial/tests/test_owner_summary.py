"""The morning summary of each branch, for the owner only."""

import json
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from commercial import staff_notices
from commercial.models import OwnerSummary, TelegramSettings
from commercial.service import Service
from commercial.staff_notices import Reply
from commercial.store import Row
from commercial.tests.test_api import ROOT
from commercial.tests.test_sales import TICKET, SalesFixture


class TestOwnerSummary(SalesFixture):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.chat = TelegramSettings(
            token_file=Path(folder.name) / "token",
            chats={self.branch_id: "-1001"},
            owner_chat="42",
        )
        self.service = Service(
            self.config.model_copy(
                update={"owner_summary": OwnerSummary(hour=8), "telegram": self.chat}
            )
        )
        with self.db.transaction() as conn:
            zone = ZoneInfo(
                conn.execute("SELECT timezone FROM organizations").fetchone()[0]
            )
        tomorrow = datetime.now(zone) + timedelta(days=1)
        self.morning = int(tomorrow.replace(hour=8, minute=5).timestamp())

    def notices(self) -> list[Row]:
        with self.db.transaction() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM staff_notice WHERE event='summary.daily'"
                )
            ]

    def test_a_day_with_a_shortage_is_told_once(self) -> None:
        self.call("purchase", **TICKET)
        # 500 to open plus 150 in cash, and 10 are missing
        self.call("close", declared=64000, reason="Count")
        staff_notices.collect_summaries(self.service, self.morning - 3600)
        self.assertEqual(self.notices(), [])
        for _ in range(2):
            staff_notices.collect_summaries(self.service, self.morning)
        (notice,) = self.notices()
        data = json.loads(notice["reason"])
        self.assertEqual(
            [(row["gross"], row["tickets"]) for row in data["sales"]], [(25000, 1)]
        )
        (cash,) = data["cash"]
        self.assertEqual(
            (cash["short"], cash["missing"], cash["over"], cash["extra"]),
            (1, 1000, 0, 0),
        )
        self.assertEqual((data["open"], data["pending"]), (0, 0))

        sent: list[tuple[str, str]] = []

        def send(_: TelegramSettings, chat: str, text: str) -> Reply:
            sent.append((chat, text))
            return Reply("sent")

        self.assertTrue(
            staff_notices.deliver(self.service, now=self.morning, send=send)
        )
        ((chat, text),) = sent
        self.assertEqual(chat, "42")
        self.assertIn("250,00 en 1 tickets", text)
        self.assertIn("Faltó dinero en 1 cajas: UYU 10,00", text)

    def test_only_the_owner_reads_it_and_an_open_register_shows(self) -> None:
        now = int(time.time())
        staff_notices.collect_summaries(self.service, self.morning)
        (notice,) = self.notices()
        self.assertEqual(json.loads(notice["reason"])["open"], 1)
        self.assertGreater(self.morning, now)
        for client, count in ((self.owner_session, 1), (self.desk, 0)):
            reply = client.post(ROOT + "staff/notices", json={"action": "list"})
            self.assertEqual(len(reply.json()["items"]), count)

    def test_quiet_branches_and_stores_without_it_stay_silent(self) -> None:
        self.call("close", declared=50000)
        two_days = self.morning + 86400
        staff_notices.collect_summaries(self.service, two_days)
        staff_notices.collect_summaries(Service(self.config), self.morning)
        self.assertEqual(self.notices(), [])

    def test_the_figures_never_reach_the_store_chat(self) -> None:
        with self.assertRaises(ValidationError):
            TelegramSettings(
                token_file=self.chat.token_file,
                chats={self.branch_id: "42"},
                owner_chat="42",
            )
