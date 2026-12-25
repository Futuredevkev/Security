"""Notices for staff: an inbox in the app and an optional store chat on Telegram.

Each notice says what happened and where to look. It never carries customer data,
so the store chat is safe to share among workers. Only the daily summary has
amounts, and it goes to the owner alone.
"""

import http.client
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import Event, Thread
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import Field

from . import backup, owner_summary
from .db import DatabaseBusy, InvalidDatabase
from .models import Identifier, Input, TelegramSettings
from .service import Service, Session
from .store import Row
from .transport import build_ssl_context, decode_json_object, maturity_refusal

logger = logging.getLogger(__name__)

EventName = Literal[
    "order.returned",
    "sale.disputed",
    "reward.attention",
    "backup.attention",
    "summary.daily",
]
Outcome = Literal["sent", "retry", "failed", "uncertain"]

RESPONSIBLE = "responsible"
OWNER = "owner"
KEEP_SECONDS = 30 * 86400
# After this time a chat message would only confuse, for example after an outage
CHAT_SECONDS = 3600
LEASE_SECONDS = 120
MAX_ATTEMPTS = 5
_MAX_REPLY = 65536
_ATTENTION = ("permanent_rejected", "expired", "unknown_outcome")
_TOKEN = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,80}")
_TEXT: dict[str, dict[str, str]] = {
    "es": {
        "order.returned": "Se devolvió un pedido al vendedor. Revisalo en Ventas, Pedidos.",
        "sale.disputed": "Un vendedor no está de acuerdo con una venta asignada. Revisalo en Ventas, Pedidos.",
        "reward.attention": "No se pudo confirmar el aviso de un premio. Revisalo en Ventas, Campañas.",
        "backup.attention": "Falta una copia de seguridad reciente. Revisalo en Estado del sistema.",
    },
    "en": {
        "order.returned": "An order was returned to its seller. Check it in Sales, Orders.",
        "sale.disputed": "A seller disputes an assigned sale. Check it in Sales, Orders.",
        "reward.attention": "A reward notice could not be confirmed. Check it in Sales, Campaigns.",
        "backup.attention": "A recent backup is missing. Check it in System health.",
    },
}


class Command(Input):
    """List the notices of the signed-in worker or mark some of them as read."""

    action: Literal["list", "read"]
    ids: list[Identifier] = Field(default_factory=list, max_length=50)


def record(
    conn: sqlite3.Connection,
    *,
    chats: TelegramSettings | None,
    org: str,
    branch: str,
    event: EventName,
    audience: str,
    subject: str,
    occurrence: str,
    reason: str,
    now: int,
) -> None:
    """Add one notice in the transaction of its cause. Repeating it does nothing."""
    conn.execute("DELETE FROM staff_notice WHERE ts<?", (now - KEEP_SECONDS,))
    chat = chats and (
        chats.owner_chat if event == "summary.daily" else chats.chats.get(branch)
    )
    conn.execute(
        """INSERT INTO staff_notice VALUES(?,?,?,?,?,?,?,?,?,?,0,?)
        ON CONFLICT(event,subject,occurrence,audience) DO NOTHING""",
        (
            uuid4().hex,
            org,
            branch,
            event,
            audience,
            subject,
            occurrence,
            reason,
            now,
            "queued" if chat else "off",
            now,
        ),
    )


def collect_rewards(service: Service, now: int) -> None:
    """Tell the owner about reward notices that ended without a sure delivery."""
    marks = ",".join("?" for _ in _ATTENTION)
    query = f"""SELECT n.id, n.organization_id, n.branch_id, n.state, n.reason
        FROM reward_notice n
        WHERE n.state IN ({marks}) AND n.updated_ts>? AND NOT EXISTS(
            SELECT 1 FROM staff_notice s WHERE s.event='reward.attention'
            AND s.subject=n.id AND s.occurrence=n.state)
        LIMIT 50"""
    params = (*_ATTENTION, now - 86400)
    with service.store() as store:
        if store.conn.execute(query, params).fetchone() is None:
            return
    with service.store(write=True) as store:
        for row in store.conn.execute(query, params).fetchall():
            record(
                store.conn,
                chats=service.settings.telegram,
                org=row["organization_id"],
                branch=row["branch_id"],
                event="reward.attention",
                audience=OWNER,
                subject=row["id"],
                occurrence=row["state"],
                reason=row["state"],
                now=now,
            )


def collect_backups(service: Service, now: int) -> None:
    """Tell each owner once when scheduled copies fail or stop arriving."""
    report = backup.health(service.settings.backup, now)
    for name in ("commercial", "video"):
        state = report.get(name)
        if state is None or state["state"] == "ok":
            continue
        # The same missing copy is one problem until another copy succeeds
        occurrence = str(state["last_success"] or 0)
        query = """SELECT o.id AS org, min(b.id) AS branch FROM organizations o
            JOIN branches b ON b.organization_id=o.id
            WHERE NOT EXISTS(SELECT 1 FROM staff_notice s
                WHERE s.event='backup.attention' AND s.organization_id=o.id
                AND s.subject=o.id||? AND s.occurrence=?)
            GROUP BY o.id"""
        params = (":" + name, occurrence)
        with service.store() as store:
            if store.conn.execute(query, params).fetchone() is None:
                continue
        with service.store(write=True) as store:
            for row in store.conn.execute(query, params).fetchall():
                record(
                    store.conn,
                    chats=service.settings.telegram,
                    org=row["org"],
                    branch=row["branch"],
                    event="backup.attention",
                    audience=OWNER,
                    subject=f"{row['org']}:{name}",
                    occurrence=occurrence,
                    reason=state["error"] or state["state"],
                    now=now,
                )


def collect_summaries(service: Service, now: int) -> None:
    """Leave one notice for each branch once the chosen hour has passed."""
    settings = service.settings
    if settings.owner_summary is None or not settings.sales:
        return
    with service.store() as store:
        organizations = store.conn.execute(
            "SELECT id,timezone FROM organizations"
        ).fetchall()
    for org in organizations:
        zone = ZoneInfo(org["timezone"])
        local = datetime.fromtimestamp(now, zone)
        if local.hour < settings.owner_summary.hour:
            continue
        today = local.replace(hour=0, minute=0, second=0, microsecond=0)
        # Midnight by midnight, because some days do not last 24 hours
        start = today - timedelta(days=1)
        day = start.date().isoformat()
        query = """SELECT b.id FROM branches b WHERE b.organization_id=?
            AND NOT EXISTS(SELECT 1 FROM staff_notice s WHERE s.event='summary.daily'
                AND s.subject=b.id AND s.occurrence=?) ORDER BY b.id"""
        found = []
        with service.store() as store:
            for (branch,) in store.conn.execute(query, (org["id"], day)).fetchall():
                data = owner_summary.figures(
                    store.conn,
                    (org["id"], branch),
                    day,
                    int(start.timestamp()),
                    int(today.timestamp()),
                    bool(settings.portal_origin),
                )
                if data:
                    found.append((branch, data))
        if not found:
            continue
        with service.store(write=True) as store:
            for branch, data in found:
                record(
                    store.conn,
                    chats=settings.telegram,
                    org=org["id"],
                    branch=branch,
                    event="summary.daily",
                    audience=OWNER,
                    subject=branch,
                    occurrence=day,
                    reason=json.dumps(data),
                    now=now,
                )


def execute(service: Service, session: Session, cmd: Command) -> Row:
    """Read or acknowledge only the notices addressed to this worker."""
    with service.store(write=cmd.action == "read") as store:
        actor = service.actor(store, session, write=True, allow_seller=True)
        role = actor["role"]
        audiences = [actor["id"]]
        if role in ("owner", "manager"):
            audiences.append(RESPONSIBLE)
        if role == "owner":
            audiences.append(OWNER)
        marks = ",".join("?" for _ in audiences)
        scope = f"""s.organization_id=? AND (? IS NULL OR s.branch_id=?)
            AND s.audience IN ({marks})"""
        params = (
            actor["organization_id"],
            actor["branch_id"],
            actor["branch_id"],
            *audiences,
        )
        if cmd.action == "read":
            for target in cmd.ids:
                store.conn.execute(
                    f"""INSERT OR IGNORE INTO staff_notice_read
                    SELECT s.id,? FROM staff_notice s WHERE s.id=? AND {scope}""",
                    (actor["id"], target, *params),
                )
            return {}
        unread = """NOT EXISTS(SELECT 1 FROM staff_notice_read r
            WHERE r.notice_id=s.id AND r.user_id=?)"""
        items = store.conn.execute(
            f"""SELECT s.id,s.branch_id,b.name AS branch_name,s.event,s.subject,
                s.reason,s.ts,{unread} AS unread
            FROM staff_notice s JOIN branches b ON b.id=s.branch_id
            WHERE {scope} ORDER BY unread DESC,s.ts DESC,s.id LIMIT 50""",
            (actor["id"], *params),
        ).fetchall()
        count = store.conn.execute(
            f"SELECT count(*) FROM staff_notice s WHERE {scope} AND {unread}",
            (*params, actor["id"]),
        ).fetchone()[0]
        failed = 0
        if role == "owner":
            failed = store.conn.execute(
                """SELECT count(*) FROM staff_notice WHERE organization_id=?
                AND telegram IN ('failed','uncertain','expired') AND ts>?""",
                (actor["organization_id"], int(time.time()) - 86400),
            ).fetchone()[0]
        return {
            "items": [{**dict(row), "unread": bool(row["unread"])} for row in items],
            "unread": count,
            "chat_failed": failed,
        }


@dataclass(frozen=True, slots=True)
class Reply:
    """What is known about one chat message."""

    outcome: Outcome
    delay: int = 0


def send_telegram(settings: TelegramSettings, chat: str, text: str) -> Reply:
    """Send one message and never repeat it when the result is uncertain."""
    url = urlsplit(settings.api_base_url)
    host = url.hostname or ""
    if maturity_refusal(settings.maturity, host):
        return Reply("failed")
    try:
        token = settings.token_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return Reply("retry")
    if not _TOKEN.fullmatch(token):
        return Reply("failed")
    try:
        context = build_ssl_context(settings.ca_file)
    except OSError:
        return Reply("retry")
    conn = http.client.HTTPSConnection(
        host, url.port or 443, timeout=settings.timeout_seconds, context=context
    )
    try:
        try:
            conn.connect()
        except OSError:
            return Reply("retry")
        try:
            conn.request(
                "POST",
                f"/bot{token}/sendMessage",
                json.dumps({"chat_id": chat, "text": text}),
                {"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            body = decode_json_object(response.read(_MAX_REPLY))
        except (OSError, http.client.HTTPException):
            return Reply("uncertain")
    finally:
        conn.close()
    if response.status == 200 and body and body.get("ok") is True:
        return Reply("sent")
    if response.status == 429:
        details = body.get("parameters") if body else None
        wait = details.get("retry_after") if isinstance(details, dict) else None
        return Reply("retry", min(wait, 3600) if isinstance(wait, int) else 60)
    if 400 <= response.status < 500:
        return Reply("failed")
    return Reply("uncertain")


def deliver(
    service: Service,
    *,
    now: int,
    send: Callable[[TelegramSettings, str, str], Reply] = send_telegram,
) -> bool:
    """Send at most one queued message without holding the database meanwhile."""
    settings = service.settings.telegram
    if settings is None:
        return False
    with service.store() as store:
        if not store.conn.execute(
            """SELECT 1 FROM staff_notice
            WHERE telegram IN ('queued','sending') AND next_ts<=? LIMIT 1""",
            (now,),
        ).fetchone():
            return False
    with service.store(write=True) as store:
        sql = store.conn.execute
        # The process stopped while sending, so the message may have arrived
        sql(
            """UPDATE staff_notice SET telegram='uncertain'
            WHERE telegram='sending' AND next_ts<=?""",
            (now,),
        )
        sql(
            "UPDATE staff_notice SET telegram='expired' WHERE telegram='queued' AND ts<?",
            (now - CHAT_SECONDS,),
        )
        row = sql(
            """UPDATE staff_notice SET telegram='sending',attempts=attempts+1,next_ts=?
            WHERE id=(SELECT id FROM staff_notice WHERE telegram='queued'
                AND next_ts<=? ORDER BY ts,id LIMIT 1)
            RETURNING id,branch_id,event,reason,attempts,
                (SELECT name FROM branches b WHERE b.id=branch_id) AS branch_name""",
            (now + LEASE_SECONDS, now),
        ).fetchone()
    if row is None:
        return False
    if row["event"] == "summary.daily":
        chat = settings.owner_chat
        text = owner_summary.text(
            row["branch_name"], json.loads(row["reason"]), settings.language
        )
    else:
        chat = settings.chats.get(row["branch_id"])
        text = _TEXT[settings.language][row["event"]]
    reply = send(settings, chat, text) if chat else Reply("failed")
    state: str = reply.outcome
    if state == "retry":
        state = "queued" if row["attempts"] < MAX_ATTEMPTS else "failed"
    if state in ("failed", "uncertain"):
        logger.warning("Store chat message not confirmed (%s)", state)
    with service.store(write=True) as store:
        store.conn.execute(
            """UPDATE staff_notice SET telegram=?,next_ts=?
            WHERE id=? AND telegram='sending'""",
            (state, now + (reply.delay or 30 * 2 ** row["attempts"]), row["id"]),
        )
    return True


class Notifier:
    """Collect reward trouble and send store chat messages in the background."""

    def __init__(self, service: Service, space_available: Callable[[], bool]):
        self._service = service
        self._space = space_available
        self._stop = Event()
        self._thread = Thread(target=self._run, name="staff-notices", daemon=True)

    def start(self) -> None:
        """Run only where the store sells or schedules copies."""
        if self._service.settings.sales or self._service.settings.backup:
            self._thread.start()

    def stop(self) -> None:
        """Leave queued messages for the next process."""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(3)

    def _run(self) -> None:
        delay = 5.0
        while not self._stop.wait(delay):
            delay = 5.0
            try:
                if not self._space():
                    delay = 30.0
                    continue
                now = int(time.time())
                collect_rewards(self._service, now)
                collect_backups(self._service, now)
                collect_summaries(self._service, now)
                # Telegram allows about one message per second in a chat
                if deliver(self._service, now=now):
                    delay = 1.5
            except (DatabaseBusy, InvalidDatabase, sqlite3.Error, OSError) as exc:
                delay = 30.0
                logger.warning("Staff notices postponed (%s)", type(exc).__name__)
