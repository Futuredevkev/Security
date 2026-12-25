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

from .config import MESSAGES, Responder, Rule, SecurityAlertsConfig
from .policy import Clock, on_duty

Record = dict[str, Any]

# Doubling waits cover an outage of about three minutes
NOTIFICATION_ATTEMPTS = 8
# From here on, an incident nobody was told about moves on to the voice call
DEGRADED_ATTEMPTS = 3
# Incidents that a person may need to look at again after recordings expire
RECORDED = ("intrusion", "glass_shatter", "audio_critical")
# Jobs that are safe to run again after an interruption
REPLAYABLE = "('verify','off','evidence')"
# Messages for the people who follow if the ones on duty do not answer
BACKUP = "id LIKE '%:backup:%'"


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
            and not actor.startswith(("admin/", "responder/", "telegram/", "sip/"))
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
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, incident TEXT, channel TEXT, due REAL, status TEXT, attempts INTEGER, started REAL, dry INTEGER);
        CREATE INDEX IF NOT EXISTS pending ON jobs(channel,status,due);
        CREATE INDEX IF NOT EXISTS deliveries ON jobs(incident);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS seen(key TEXT PRIMARY KEY,ts REAL);
        """)
        # Only rows past the configured retention may ever be deleted
        expired = "FALSE"
        if config.retention_days is not None:
            expired = f"OLD.ts < unixepoch() - {config.retention_days * 86400}"
        self.db.executescript(f"""
        BEGIN;
        DROP TRIGGER IF EXISTS permanent;
        CREATE TRIGGER permanent BEFORE DELETE ON journal WHEN NOT ({expired}) BEGIN SELECT RAISE(ABORT,'append only'); END;
        COMMIT;
        """)
        # Incidents whose notification was cut off by the previous shutdown
        self.interrupted: set[str] = set()
        # Set by the service, which knows when a recording is complete
        self.evidence_delay = 0.0
        with self.transaction():
            for job in self.rows(
                f"SELECT * FROM jobs WHERE status='running' AND channel NOT IN {REPLAYABLE}"
            ):
                self.audit(job["incident"], "uncertain", job=job["id"])
                if job["channel"] in MESSAGES and not job["dry"]:
                    self.interrupted.add(job["incident"])
            self.db.execute(
                f"UPDATE jobs SET status=CASE WHEN channel IN {REPLAYABLE} THEN 'pending' ELSE 'uncertain' END WHERE status='running'"
            )
            for job in self.rows("SELECT * FROM jobs WHERE status='pending'"):
                channel = job["channel"]
                enabled = (
                    channel in ("verify", "preview")
                    or (channel == "evidence" and config.preserve_video)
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
            self.db.execute(
                f"UPDATE jobs SET status='cancelled' WHERE incident=? AND {BACKUP} AND status='pending'",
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
        primary, backup = on_duty(self.config, self.clock(), item["camera"])
        data.update(
            verdict,
            duty={
                "primary": [person.name for person in primary],
                "backup": [person.name for person in backup],
            },
        )
        voice = self.config.voice
        if voice:
            # Other contacts still get a call when nobody on duty answers
            calls = [
                voice.contacts.index(person.voice_contact)
                for person in (*primary, *backup)
                if person.voice_contact
            ]
            rest = [n for n in range(len(voice.contacts)) if n not in calls]
            data["calls"] = calls + rest
        self.db.execute("UPDATE incidents SET data=? WHERE id=?", (json.dumps(data), i))
        self.transition(i, "notified")
        targets = self._targets(primary)
        if not targets:
            if self.config.telegram:
                targets = [
                    ("telegram", str(chat))
                    for chat in self.config.telegram.allowed_chat_ids
                ]
            if self.config.email:
                targets.append(("email", ""))
            if self.config.push:
                targets += [("push", f"#{user}") for user in self.config.push.users]
            for channel in ("sms", "whatsapp"):
                account = getattr(self.config, channel)
                if account:
                    # Numbers stay out of the journal and the API
                    targets += [
                        (channel, f"#{n}") for n in range(len(account.recipients))
                    ]
        for channel, index in targets:
            self.enqueue(i, channel, index=index)
        for channel, index in self._targets(backup):
            if (channel, index) not in targets:
                self.enqueue(
                    i, channel, self.config.backup_after_seconds, f"backup:{index}"
                )
        if self.config.webhook:
            self.enqueue(i, "webhook")
        elif not targets:
            self.enqueue(i, "preview")
        if (
            self.config.preserve_video
            and not self.config.dry_run
            and item["category"] in RECORDED
        ):
            self.enqueue(i, "evidence", self.evidence_delay)
        if voice and item["category"] in RECORDED:
            immediate = voice.immediate_critical and item["severity"] == "critical"
            self.enqueue(
                i,
                "voice",
                0 if immediate else self.config.ack_timeout_seconds,
                str(data["calls"][0]),
            )

    def _targets(self, people: list[Responder]) -> list[tuple[str, str]]:
        """List the messages that reach these people, without repeating a chat."""
        found = []
        for person in people:
            if self.config.telegram and person.telegram_chat_id:
                found.append(("telegram", str(person.telegram_chat_id)))
            for channel in ("push", "whatsapp", "sms", "email"):
                if getattr(self.config, channel) and getattr(person, channel):
                    found.append((channel, person.name))
        return list(dict.fromkeys(found))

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

    def label(self, i: str, label: str, cause: str | None, actor: str) -> None:
        """Record what an incident turned out to be, without reopening it."""
        with self.transaction():
            item = self.get(i)
            if item["category"] == "test" or item["state"] not in (
                "resolved",
                "false_alarm",
            ):
                raise ValueError("Close the incident first")
            self.db.execute(
                "UPDATE incidents SET data=json_set(data,'$.label',?,'$.cause',?) WHERE id=?",
                (label, cause, i),
            )
            self.audit(i, "labelled", actor, label=label, cause=cause)

    def stayed(self, rule: Rule, event: str, seconds: float) -> None:
        """Keep how long the first detection of an incident remained."""
        with self.transaction():
            self.db.execute(
                """UPDATE incidents SET data=json_set(data,'$.stay',?)
                WHERE scope=? AND created>? AND json_extract(data,'$.event')=?""",
                (
                    round(seconds, 1),
                    f"{rule.camera}/{rule.zone or ''}/{rule.kind}",
                    self.clock() - 2 * 86400,
                    event,
                ),
            )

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
            if channel == "evidence" and self.get(i)["state"] == "false_alarm":
                self.cancel(job, "expired_or_closed")
                return None
            if channel not in ("verify", "off", "evidence"):
                # Calls are already bounded by the contact list, so a burst of
                # ordinary messages must not hold them back
                if (
                    channel != "voice"
                    and self.rows(
                        "SELECT count(*) AS n FROM journal WHERE action='dispatch' AND ts>? AND json_extract(detail,'$.channel')<>'voice'",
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
        if not voice:
            return
        current = int(job["id"].split(":")[-1])
        calls = self.get(job["incident"]).get("calls") or range(len(voice.contacts))
        following = list(calls)[list(calls).index(current) + 1 :]
        if following:
            self.enqueue(
                job["incident"], "voice", voice.fallback_seconds, str(following[0])
            )

    def postpone(self, job: Record, seconds: float) -> None:
        """Look again later without using up an attempt."""
        self.db.execute(
            "UPDATE jobs SET status='pending',due=?,attempts=? WHERE id=?",
            (self.clock() + seconds, job["attempts"], job["id"]),
        )

    def finish(self, job: Record, ok: bool) -> str | None:
        """Retry transient failures with bounded jitter and never replay a call.

        Returns "undelivered" or "unattended" when this result means that a
        person has to find out about the incident some other way.
        """
        channel = job["channel"]
        i = job["incident"]
        # claim() returns the row as it was before counting this attempt
        attempt = job["attempts"] + 1
        limit = 4
        if channel in ("clip", "evidence"):
            limit = 9
        elif channel in MESSAGES:
            limit = NOTIFICATION_ATTEMPTS
        retry = (
            not ok
            and channel not in ("voice", "on")
            and (attempt < limit or channel == "off")
        )
        status = "pending" if retry else ("sent" if ok else "failed")
        delay = 2 ** min(attempt, 6) + random.random()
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
        if channel in MESSAGES and not ok:
            return self._unreached(i, attempt)
        if channel == "voice":
            return self._unanswered(i)
        if channel == "evidence" and status == "failed":
            self.audit(i, "unsaved")
            return "unsaved"
        return None

    def _unreached(self, i: str, attempt: int) -> str | None:
        """Move on to a call once every message is failing, then give up aloud."""
        state = self.delivery(i)
        if state == "failed" or attempt >= DEGRADED_ATTEMPTS:
            hurried = self.db.execute(
                f"UPDATE jobs SET due=min(due,?) WHERE incident=? AND {BACKUP} AND status='pending'",
                (self.clock(), i),
            ).rowcount
            if state == "failed" and hurried:
                return None
        if state == "failed":
            self.audit(i, "undelivered")
            return "undelivered"
        if (
            state == "retrying"
            and attempt >= DEGRADED_ATTEMPTS
            and self.once(f"degraded/{i}")
        ):
            self.audit(i, "delivery_degraded")
            self.db.execute(
                "UPDATE jobs SET due=min(due,?) WHERE incident=? AND channel='voice' AND status='pending'",
                (self.clock(), i),
            )
        return None

    def _unanswered(self, i: str) -> str | None:
        """Report an escalation that ran out of operators without a decision."""
        if self.get(i)["state"] != "escalated" or self.rows(
            "SELECT id FROM jobs WHERE incident=? AND channel='voice' AND status IN ('pending','running')",
            i,
        ):
            return None
        self.audit(i, "unattended")
        return "unattended"

    def delivery(self, i: str) -> str:
        """Summarize what is known about telling a person.

        The incident state "notified" only means that messages were scheduled.
        """
        jobs = self.rows(
            f"SELECT channel,status,attempts,dry FROM jobs WHERE incident=? AND channel IN {('preview', *MESSAGES)} AND NOT ({BACKUP} AND status IN ('pending','cancelled') AND attempts=0)",
            i,
        )
        if not jobs:
            return "none"
        if any(job["dry"] or job["channel"] == "preview" for job in jobs):
            return "simulated"
        found = {job["status"] for job in jobs}
        if "sent" in found:
            return "partial" if found - {"sent"} else "sent"
        if "uncertain" in found:
            return "uncertain"
        if found & {"pending", "running"}:
            waiting = [j for j in jobs if j["status"] in ("pending", "running")]
            tried = min(job["attempts"] for job in waiting)
            return "retrying" if tried or "failed" in found else "scheduled"
        return "failed" if "failed" in found else "cancelled"

    def recording(self, i: str) -> str:
        """Tell how saving the incident's video is going."""
        jobs = self.rows(
            "SELECT status FROM jobs WHERE incident=? AND channel='evidence'", i
        )
        return jobs[0]["status"] if jobs else "none"

    def unresolved(self, problem: str) -> int:
        """Count incidents with a delivery problem that nobody has taken yet."""
        return int(
            self.rows(
                "SELECT count(*) AS n FROM incidents WHERE state IN ('notified','escalated') AND id IN (SELECT incident FROM journal WHERE action=?)",
                problem,
            )[0]["n"]
        )

    def purge(self) -> int:
        """Delete closed incidents and journal rows past the retention period."""
        if self.config.retention_days is None:
            return 0
        cutoff = time.time() - self.config.retention_days * 86400
        closed = "SELECT id FROM incidents WHERE created<? AND state IN ('resolved','false_alarm')"
        with self.transaction():
            self.db.execute(f"DELETE FROM jobs WHERE incident IN ({closed})", (cutoff,))
            gone = self.db.execute(
                f"DELETE FROM journal WHERE ts<? AND (incident='' OR incident IN ({closed}) OR incident NOT IN (SELECT id FROM incidents))",
                (cutoff, cutoff),
            ).rowcount
            self.db.execute(
                "DELETE FROM incidents WHERE created<? AND state IN ('resolved','false_alarm') AND id NOT IN (SELECT incident FROM journal)",
                (cutoff,),
            )
            self.db.execute("DELETE FROM seen WHERE ts<?", (cutoff,))
        return gone
