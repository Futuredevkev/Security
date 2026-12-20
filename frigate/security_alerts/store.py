"""Transactional incident state, pending work and append-only evidence."""

import json
import random
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from .config import SecurityAlertsConfig
from .policy import Clock

Record = dict[str, Any]


class EscalationStateMachine:
    transitions = {
        "detected": {"verifying"},
        "verifying": {"notified", "resolved"},
        "notified": {
            "escalated",
            "acknowledged",
            "confirmed_threat",
            "false_alarm",
            "resolved",
        },
        "escalated": {"acknowledged", "confirmed_threat", "false_alarm", "resolved"},
        "acknowledged": {"confirmed_threat", "false_alarm", "resolved"},
        "confirmed_threat": {"resolved"},
        "false_alarm": {"resolved"},
        "resolved": set(),
    }

    @classmethod
    def check(cls, source: str, target: str, actor: str) -> None:
        """Reject state jumps and machine confirmations."""
        if target not in cls.transitions.get(source, set()) or (
            target == "confirmed_threat"
            and not actor.startswith(("admin/", "telegram/", "sip/"))
        ):
            raise ValueError("Invalid transition")


class IncidentRepository:
    def __init__(
        self, path: str, config: SecurityAlertsConfig, clock: Clock = time.time
    ) -> None:
        self.config = config
        self.clock = clock
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS incidents(id TEXT PRIMARY KEY, scope TEXT, created REAL, state TEXT, data TEXT);
        CREATE INDEX IF NOT EXISTS incident_time ON incidents(created);
        CREATE INDEX IF NOT EXISTS grouped ON incidents(scope,created);
        CREATE TABLE IF NOT EXISTS journal(seq INTEGER PRIMARY KEY, ts REAL, incident TEXT, action TEXT, actor TEXT, detail TEXT);
        CREATE INDEX IF NOT EXISTS frequency ON journal(action,ts);
        CREATE INDEX IF NOT EXISTS history ON journal(incident,seq);
        CREATE TRIGGER IF NOT EXISTS immutable BEFORE UPDATE ON journal BEGIN SELECT RAISE(ABORT,'append only'); END;
        CREATE TRIGGER IF NOT EXISTS permanent BEFORE DELETE ON journal BEGIN SELECT RAISE(ABORT,'append only'); END;
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, incident TEXT, channel TEXT, due REAL, status TEXT, attempts INTEGER, started REAL, dry INTEGER);
        CREATE INDEX IF NOT EXISTS pending ON jobs(channel,status,due);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS seen(key TEXT PRIMARY KEY,ts REAL);
        """)
        with self.transaction():
            for job in self.rows(
                "SELECT * FROM jobs WHERE status='running' AND channel NOT IN ('verify','off')"
            ):
                self.audit(job["incident"], "uncertain", job=job["id"])
            self.db.execute(
                "UPDATE jobs SET status=CASE WHEN channel IN ('verify','off') THEN 'pending' ELSE 'uncertain' END WHERE status='running'"
            )
            for job in self.rows("SELECT * FROM jobs WHERE status='pending'"):
                channel = job["channel"]
                enabled = (
                    channel in ("verify", "preview")
                    or (channel == "clip" and config.telegram and config.public_url)
                    or getattr(config, channel, None)
                    or (channel in ("on", "off") and config.relay)
                )
                if job["dry"] != config.dry_run or not enabled:
                    self.cancel(job, "configuration_changed")
                    if channel == "verify":
                        self.transition(job["incident"], "resolved")
            if self.load("simulation") != config.dry_run:
                self.db.execute(
                    "DELETE FROM settings WHERE key='override' OR key LIKE 'mute/%'"
                )
                self.save("simulation", config.dry_run)

    def cancel(self, job: Record, reason: str) -> None:
        """Cancel unsafe work, retaining an audit trail."""
        self.db.execute("UPDATE jobs SET status='cancelled' WHERE id=?", (job["id"],))
        self.audit(job["incident"], "cancelled", job=job["id"], reason=reason)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Commit state, journal entries and outbox changes together."""
        with self.lock, self.db:
            yield

    def rows(self, sql: str, *args: Any) -> list[Record]:
        """Materialize rows under the connection lock."""
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def save(self, key: str, value: Any) -> None:
        """Persist a named deadline or cursor."""
        self.db.execute("REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value)))

    def load(self, key: str, default: Any = None) -> Any:
        """Read durable runtime settings."""
        rows = self.rows("SELECT value FROM settings WHERE key=?", key)
        return json.loads(rows[0]["value"]) if rows else default

    def audit(self, i: str, action: str, actor: str = "system", **detail: Any) -> None:
        """Append an attributable decision without storing transport credentials."""
        self.db.execute(
            "INSERT INTO journal(ts,incident,action,actor,detail) VALUES(?,?,?,?,?)",
            (self.clock(), i, action, actor, json.dumps(detail)),
        )

    def once(self, key: str) -> bool:
        """Deduplicate event and callback identities."""
        return bool(
            self.db.execute(
                "INSERT OR IGNORE INTO seen VALUES(?,?)", (key, self.clock())
            ).rowcount
        )

    def enqueue(self, i: str, channel: str, delay: float = 0, index: str = "") -> None:
        """Use stable delivery IDs across retries."""
        self.db.execute(
            "INSERT OR IGNORE INTO jobs VALUES(?,?,?,?,'pending',0,NULL,?)",
            (
                f"{i}:{channel}:{index}",
                i,
                channel,
                self.clock() + delay,
                self.config.dry_run,
            ),
        )

    def get(self, i: str) -> Record:
        """Fetch the incident without media bytes."""
        rows = self.rows("SELECT * FROM incidents WHERE id=?", i)
        if not rows:
            raise KeyError(i)
        row = rows[0]
        row.update(json.loads(row.pop("data")))
        return row

    def transition(self, i: str, state: str, actor: str = "system") -> None:
        """Apply a validated transition within a transaction."""
        item = self.get(i)
        EscalationStateMachine.check(item["state"], state, actor)
        self.db.execute("UPDATE incidents SET state=? WHERE id=?", (state, i))
        self.audit(i, state, actor, event=item["event"])
        if state not in ("verifying", "notified", "escalated"):
            self.db.execute(
                "UPDATE jobs SET status='cancelled' WHERE incident=? AND channel='voice' AND status='pending'",
                (i,),
            )

    def detect(
        self,
        camera: str,
        zone: str,
        category: str,
        severity: str,
        event: str = "",
        verify: bool = True,
        actor: str = "system",
        *,
        rule_revision: str = "",
        correlation: int = 0,
        dwell: int = 0,
    ) -> str | None:
        """Group repeated signals and persist verification before dispatch."""
        now = self.clock()
        scope = f"{camera}/{zone}/{category}"
        with self.transaction():
            if event and not self.once(f"{scope}/{event}"):
                return None
            if (
                category in ("intrusion", "audio_critical", "glass_shatter")
                and self.load(f"mute/{camera}/{zone}", 0) > now
            ):
                self.audit("", "silenced", scope=scope, event=event)
                return None
            if category in ("intrusion", "audio_critical", "glass_shatter", "test"):
                matches = self.rows(
                    "SELECT id FROM incidents WHERE scope=? AND created>? AND state NOT IN ('false_alarm','resolved') AND json_extract(data,'$.dry_run')=? ORDER BY created DESC LIMIT 1",
                    scope,
                    now - self.config.cooldown_seconds,
                    self.config.dry_run,
                )
                if matches:
                    self.audit(matches[0]["id"], "grouped", event=event)
                    return str(matches[0]["id"])
            i = uuid.uuid4().hex
            data = dict(
                camera=camera,
                zone=zone,
                category=category,
                severity=severity,
                event=event,
                verify=verify,
                dry_run=self.config.dry_run,
            )
            if rule_revision:
                data.update(
                    ruleRevision=rule_revision,
                    correlationSeconds=correlation,
                    dwellSeconds=dwell,
                )
            self.db.execute(
                "INSERT INTO incidents VALUES(?,?,?,'detected',?)",
                (i, scope, now, json.dumps(data)),
            )
            self.audit(i, "detected", actor, event=event)
            self.transition(i, "verifying")
            self.enqueue(i, "verify")
            return i

    def notify(self, i: str, verdict: Record) -> None:
        """Atomically schedule independent channels and the operator deadline."""
        item = self.get(i)
        data = json.loads(
            self.rows("SELECT data FROM incidents WHERE id=?", i)[0]["data"]
        )
        data.update(verdict)
        self.db.execute("UPDATE incidents SET data=? WHERE id=?", (json.dumps(data), i))
        self.transition(i, "notified")
        channels = [
            name
            for name in ("telegram", "email", "webhook")
            if getattr(self.config, name)
        ]
        for channel in channels or ["preview"]:
            if channel == "telegram" and self.config.telegram:
                for chat in self.config.telegram.allowed_chat_ids:
                    self.enqueue(i, channel, index=str(chat))
            else:
                self.enqueue(i, channel)
        voice = self.config.voice
        if voice and item["category"] in (
            "intrusion",
            "glass_shatter",
            "audio_critical",
        ):
            immediate = voice.immediate_critical and item["severity"] == "critical"
            self.enqueue(
                i, "voice", 0 if immediate else self.config.ack_timeout_seconds, "0"
            )

    def action(self, i: str, action: str, actor: str, key: str = "") -> None:
        """Serialize human actions with timer claims."""
        with self.transaction():
            if key and not self.once("callback/" + key):
                return
            item = self.get(i)
            if item["dry_run"] != self.config.dry_run:
                raise ValueError("Incompatible simulation mode")
            if action == "silence":
                self.save(f"mute/{item['camera']}/{item['zone']}", self.clock() + 900)
                self.audit(i, action, actor)
            elif action == "deterrence":
                if (
                    not self.config.relay
                    or item["state"]
                    not in ("notified", "escalated", "confirmed_threat", "acknowledged")
                    or item["dry_run"] != self.config.dry_run
                ):
                    raise ValueError("Actuator unavailable")
                self.enqueue(i, "on")
                self.audit(i, action, actor)
            else:
                state = {
                    "ack": "acknowledged",
                    "confirm_threat": "confirmed_threat",
                    "false_alarm": "false_alarm",
                    "resolve": "resolved",
                }.get(action)
                if not state:
                    raise ValueError("Unsupported action")
                if state != item["state"]:
                    self.transition(i, state, actor)

    def claim(self, channel: str) -> Record | None:
        """Reserve one job and persist the dispatch boundary before I/O."""
        with self.transaction():
            now = self.clock()
            rows = self.rows(
                "SELECT * FROM jobs WHERE channel=? AND status='pending' AND due<=? ORDER BY due LIMIT 1",
                channel,
                now,
            )
            if not rows:
                return None
            job = rows[0]
            i = job["incident"]
            if channel == "voice" and (
                not self.config.voice
                or int(job["id"].split(":")[-1]) >= len(self.config.voice.contacts)
            ):
                self.cancel(job, "operator_unavailable")
                return None
            if channel == "clip" and not self.config.public_url:
                self.cancel(job, "no_public_url")
                return None
            if channel == "on" and (
                now - job["due"] > 10
                or self.get(i)["state"] in ("false_alarm", "resolved")
            ):
                self.cancel(job, "expired_or_closed")
                return None
            if channel not in ("verify", "off"):
                if (
                    self.rows(
                        "SELECT count(*) AS n FROM journal WHERE action='dispatch' AND ts>?",
                        now - 60,
                    )[0]["n"]
                    >= self.config.per_minute
                ):
                    return None
                self.audit(i, "dispatch", channel=channel, job=job["id"])
            if channel == "voice":
                if self.get(i)["state"] == "notified":
                    self.transition(i, "escalated")
                if self.get(i)["state"] != "escalated":
                    raise ValueError("Stale escalation")
                self.fallback(job)
            if channel == "on" and self.config.relay:
                self.enqueue(i, "off", self.config.relay.max_duration_seconds)
            self.db.execute(
                "UPDATE jobs SET status='running',attempts=attempts+1,started=? WHERE id=?",
                (now, job["id"]),
            )
            return job

    def fallback(self, job: Record) -> None:
        """Schedule the next operator before a potentially interrupted call."""
        voice = self.config.voice
        index = int(job["id"].split(":")[-1]) + 1
        if voice and index < len(voice.contacts):
            self.enqueue(job["incident"], "voice", voice.fallback_seconds, str(index))

    def finish(self, job: Record, ok: bool) -> None:
        """Retry transient failures with bounded jitter and never replay a call."""
        channel = job["channel"]
        retry = (
            not ok
            and channel not in ("voice", "on")
            and (job["attempts"] < (8 if channel == "clip" else 3) or channel == "off")
        )
        status = "pending" if retry else ("sent" if ok else "failed")
        delay = 2 ** min(job["attempts"], 6) + random.random()
        self.db.execute(
            "UPDATE jobs SET status=?,due=? WHERE id=?",
            (status, self.clock() + delay, job["id"]),
        )
        self.audit(job["incident"], status, channel=channel, job=job["id"])
        if channel == "voice" and not ok:
            self.db.execute(
                "UPDATE jobs SET due=? WHERE incident=? AND channel='voice' AND status='pending'",
                (self.clock(), job["incident"]),
            )
