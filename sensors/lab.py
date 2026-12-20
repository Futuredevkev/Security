"""Single-writer, offline integration for synthetic installations."""

import hashlib
import secrets
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import TypeAdapter

from frigate.security_alerts.config import Name, SecurityAlertsConfig
from frigate.security_alerts.policy import Clock, SecurityPolicyEngine
from frigate.security_alerts.store import IncidentRepository, Record

from .contract import CRITICAL, Adapter, Device, JsonPanel, Rulebook, Signal, Site
from .routing import LIMIT, Router
from .storage import copy_database, initialize

Role = Literal["gateway", "installer", "operator", "supervisor", "auditor", "owner"]
READ = ("operator", "supervisor", "auditor", "owner")
NAME = TypeAdapter(Name)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Lab:
    def __init__(
        self,
        path: Path,
        site: Site,
        clock: Clock = time.time,
        adapters: dict[str, Adapter] | None = None,
    ):
        initialize(path.resolve(), site)
        self.site = site
        self.clock = clock
        self.adapters = adapters or {"json": JsonPanel()}
        self.loss: Counter[str] = Counter()
        self.repo = IncidentRepository(str(path), SecurityAlertsConfig(), clock)
        self.db = self.repo.db
        self.router = Router(self.repo, self.loss)
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS escalation_due ON incidents(state,created)"
        )
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA max_page_count=32768")
        self.rules = Rulebook.model_validate_json(
            self.repo.load("rules", Rulebook(version="initial").model_dump_json())
        )
        self.policy = SecurityPolicyEngine(self.rules.schedule, clock)
        with self.repo.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO policies VALUES(?,?)",
                ("initial", Rulebook(version="initial").model_dump_json()),
            )
        self.drain()

    def close(self) -> None:
        """Release the local file."""
        self.db.close()

    def _issue(self, actor: str, role: Role, ttl: int, by: str) -> str:
        NAME.validate_python(actor)
        TypeAdapter(Role).validate_python(role)
        if not 1 <= ttl <= 86400:
            raise ValueError("Invalid lifetime")
        token = secrets.token_urlsafe(32)
        with self.repo.transaction():
            if (
                not self.repo.rows("SELECT 1 FROM grants WHERE actor=?", actor)
                and self.repo.rows("SELECT count(*) n FROM grants")[0]["n"] >= LIMIT
            ):
                raise OverflowError
            self.db.execute(
                "REPLACE INTO grants VALUES(?,?,?,?)",
                (actor, role, _digest(token), self.clock() + ttl),
            )
            self.repo.audit("", "grant", by, subject=actor, role=role)
        return token

    def bootstrap(self) -> str:
        """Provision the first owner in an isolated trusted process."""
        if self.repo.rows("SELECT 1 FROM grants"):
            raise PermissionError
        return self._issue("owner", "owner", 86400, "system")

    def _auth(self, token: str, *roles: str) -> str:
        rows = self.repo.rows(
            "SELECT * FROM grants WHERE digest=? AND expires>?",
            _digest(token),
            self.clock(),
        )
        if not rows or rows[0]["role"] not in roles:
            self.loss["denied"] += 1
            raise PermissionError
        return str(rows[0]["actor"])

    def grant(
        self, token: str, actor: str, role: Role, *, confirm: bool, ttl: int = 3600
    ) -> str:
        """Issue or rotate an installation-local credential."""
        by = self._auth(token, "owner")
        if confirm is not True or actor == "owner" and role != "owner":
            raise PermissionError
        return self._issue(actor, role, ttl, by)

    def revoke(self, token: str, actor: str, *, confirm: bool) -> None:
        """Invalidate a simulated identity immediately."""
        by = self._auth(token, "owner")
        if confirm is not True or actor == by:
            raise PermissionError
        with self.repo.transaction():
            if not self.db.execute(
                "DELETE FROM grants WHERE actor=?", (actor,)
            ).rowcount:
                raise KeyError
            self.repo.audit("", "revoked", by, subject=actor)

    def register(self, token: str, name: str, device: Device, *, confirm: bool) -> None:
        """Commission a device under a permanent internal ID."""
        by = self._auth(token, "installer")
        NAME.validate_python(name)
        if confirm is not True or device.profile.protocol not in self.adapters:
            raise ValueError("Unconfirmed or unsupported device")
        with self.repo.transaction():
            if self.repo.rows("SELECT count(*) n FROM devices")[0]["n"] >= LIMIT:
                raise OverflowError
            self.db.execute(
                "INSERT INTO devices(id,profile) VALUES(?,?)",
                (name, device.model_dump_json()),
            )
            self.repo.audit("", "commission", by, device=name)

    def _device(self, name: str) -> Device:
        rows = self.repo.rows(
            "SELECT profile FROM devices WHERE id=? AND retired=0", name
        )
        if not rows:
            raise PermissionError
        return Device.model_validate_json(rows[0]["profile"])

    def service(
        self, token: str, name: str, *, confirm: bool, minutes: int = 0
    ) -> None:
        """Set a bounded maintenance interval or retire the ID permanently."""
        by = self._auth(token, "installer")
        self._device(name)
        if confirm is not True or not 0 <= minutes <= 60:
            raise ValueError
        with self.repo.transaction():
            if minutes:
                self.repo.save("test/" + name, self.clock() + 60 * minutes)
            else:
                self.db.execute("UPDATE devices SET retired=1 WHERE id=?", (name,))
            self.repo.audit(
                "",
                "maintenance" if minutes else "retired",
                by,
                device=name,
                minutes=minutes,
            )

    def configure(self, token: str, rules: Rulebook, *, confirm: bool) -> None:
        """Activate an immutable rule revision, including a previous one."""
        by = self._auth(token, "supervisor")
        if confirm is not True:
            raise PermissionError
        body = rules.model_dump_json()
        checked = Rulebook.model_validate_json(body)
        with self.repo.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO policies VALUES(?,?)", (rules.version, body)
            )
            if (
                self.repo.rows(
                    "SELECT body FROM policies WHERE version=?", rules.version
                )[0]["body"]
                != body
            ):
                raise ValueError("Version conflict")
            self.repo.save("rules", body)
            self.repo.audit("", "rules", by, version=rules.version)
        self.rules = checked
        self.policy = SecurityPolicyEngine(checked.schedule, self.clock)

    def receive(
        self, token: str, topic: str, payload: bytes, *, retained: bool = False
    ) -> str:
        """Accept only exact registered topics, recording coverage failures."""
        try:
            result = self._receive(token, topic, payload, retained)
            self.drain()
            return result
        except sqlite3.Error:
            self.loss["storage"] += 1
            raise
        except (ValueError, PermissionError, OverflowError):
            self.loss["rejected"] += 1
            raise

    def _receive(self, token: str, topic: str, payload: bytes, retained: bool) -> str:
        gateway = self._auth(token, "gateway")
        name = topic.rsplit("/", 1)[-1]
        if len(topic) > 140 or len(payload) > 2048 or topic != f"lab/{gateway}/{name}":
            raise ValueError("Invalid envelope")
        device = self._device(name)
        if gateway != device.gateway:
            raise PermissionError
        adapter = self.adapters.get(device.profile.protocol)
        if adapter is None:
            raise PermissionError
        frame = adapter.decode(payload)
        if frame.device != name or frame.capability not in device.profile.capabilities:
            raise PermissionError
        now = self.clock()
        key = f"{gateway}/{frame.event}"
        with self.repo.transaction():
            quota = self.repo.rows("SELECT * FROM quota WHERE source=?", gateway)
            count = (
                quota[0]["count"] + 1 if quota and quota[0]["second"] == int(now) else 1
            )
            if count > 64:
                raise OverflowError("Source limit")
            self.db.execute(
                "REPLACE INTO quota VALUES(?,?,?)", (gateway, int(now), count)
            )
            previous = self.repo.rows(
                "SELECT payload FROM readings WHERE identity=?", key
            )
            if previous:
                if previous[0]["payload"] != frame.model_dump_json():
                    raise ValueError("Identity conflict")
                return "duplicate"
            return self._record(frame, device, key, now, retained)

    def _record(
        self, f: Signal, d: Device, key: str, now: float, retained: bool
    ) -> str:
        old = self.repo.rows(
            "SELECT r.* FROM current c JOIN readings r USING(n) WHERE c.device=? AND c.capability=?",
            f.device,
            f.capability,
        )
        late = bool(old and (f.epoch, f.sequence) <= (old[0]["epoch"], old[0]["seq"]))
        reliable = f.quality == "synced" and abs(now - f.utc) <= self.rules.supervision
        critical = f.capability in CRITICAL and f.state == "alarm"
        testing = self.repo.load("test/" + f.device, 0) > now
        verdict = (
            "retained"
            if retained
            else "late"
            if late
            else "maintenance"
            if testing
            else "live"
            if reliable
            else "clock"
        )
        mode = self.policy.mode()
        priority = "critical" if critical else "none"
        if (
            not critical
            and f.abnormal()
            and verdict not in ("retained", "late", "maintenance")
        ):
            priority = self.rules.zones.get(
                d.zone, "medium" if mode == "disarmed" else "high"
            )
        area = f"{d.partition}/{d.zone}"
        cursor = self.db.execute(
            "INSERT INTO readings VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                f.device,
                f.capability,
                area,
                f.epoch,
                f.sequence,
                now,
                f.utc if reliable else now,
                f.model_dump_json(),
                verdict,
                priority,
                self.rules.version,
                None if priority != "none" else "",
            ),
        )
        if not late and not retained:
            self.db.execute(
                "REPLACE INTO current VALUES(?,?,?)",
                (f.device, f.capability, cursor.lastrowid),
            )
        self.repo.audit(
            "",
            "reading",
            d.gateway,
            identity=key,
            verdict=verdict,
            mode=mode,
            priority=priority,
        )
        return verdict

    def drain(self) -> None:
        """Resume durable routing after interruption using repository deduplication."""
        for row in self.repo.rows(
            "SELECT * FROM readings WHERE incident IS NULL ORDER BY n LIMIT ?", LIMIT
        ):
            self.router.route(row)

    def decide(
        self,
        token: str,
        incident: str,
        action: Literal["assign", "acknowledged", "resolved", "escalated"],
        detail: str = "",
    ) -> None:
        """Require a live operator and a coded reason for closure."""
        actor = self._auth(token, "operator", "supervisor")
        with self.repo.transaction():
            item = self.repo.get(incident)
            if self.repo.rows("SELECT 1 FROM frozen WHERE id=?", incident):
                raise PermissionError
            if action == "assign":
                if item["state"] == "resolved" or not self.repo.rows(
                    "SELECT 1 FROM grants WHERE actor=? AND role IN ('operator','supervisor') AND expires>?",
                    detail,
                    self.clock(),
                ):
                    raise ValueError
                self.repo.save("assigned/" + incident, detail)
                self.repo.audit(incident, "assigned", actor, target=detail)
                return
            if action == "resolved":
                if detail not in ("inspected", "false_alarm", "transferred"):
                    raise ValueError
                self.repo.audit(incident, "reason", actor, reason=detail)
            if action not in ("resolved", "acknowledged", "escalated"):
                raise PermissionError
            self.repo.transition(incident, action, actor)
            self.db.execute(
                "UPDATE jobs SET status='cancelled' WHERE incident=? AND status='pending' AND channel='preview'",
                (incident,),
            )
            if action == "escalated":
                self.repo.enqueue(incident, "preview", index="supervisor")
                self.router.bound_preview(incident, "supervisor")

    def tick(self, *, available: bool) -> str:
        """Advance simulated timers and attempt one preview without network I/O."""
        now = self.clock()
        r = self.repo
        with r.transaction():
            for expired in r.rows(
                "SELECT * FROM jobs WHERE status='pending' AND channel='preview' AND incident IN (SELECT id FROM incidents WHERE created<?) LIMIT ?",
                now - 120,
                LIMIT,
            ):
                r.cancel(expired, "expired")
            for item in r.rows(
                "SELECT id FROM incidents WHERE state='notified' AND id NOT IN (SELECT id FROM frozen) AND created<=? LIMIT ?",
                now - r.config.ack_timeout_seconds,
                LIMIT,
            ):
                i = item["id"]
                r.transition(i, "escalated")
                self.db.execute(
                    "UPDATE jobs SET status='cancelled' WHERE incident=? AND channel='preview' AND status='pending'",
                    (i,),
                )
                if r.get(i)["created"] >= now - 120:
                    r.enqueue(i, "preview", index="supervisor")
                    self.router.bound_preview(i, "supervisor")
        job = r.claim("preview")
        if not job:
            return "idle"
        with r.transaction():
            r.finish(job, available)
        return str(r.rows("SELECT status FROM jobs WHERE id=?", job["id"])[0]["status"])

    def status(self, token: str, area: str | None = None) -> Record:
        """Return scoped health, freshness, queue lag and recent incident causes."""
        self._auth(token, *READ, "installer")
        now = self.clock()
        devices = []
        for reg in self.repo.rows("SELECT * FROM devices WHERE retired=0"):
            d = Device.model_validate_json(reg["profile"])
            if area and area != f"{d.partition}/{d.zone}":
                continue
            samples = {
                row["capability"]: row
                for row in self.repo.rows(
                    "SELECT current.capability,received,payload,verdict FROM readings JOIN current USING(n) WHERE current.device=?",
                    reg["id"],
                )
            }
            for cap in sorted(d.profile.capabilities):
                row = samples.get(cap)
                age = now - row["received"] if row else None
                sample = Signal.model_validate_json(row["payload"]) if row else None
                availability = "unknown"
                if age is not None and sample:
                    availability = (
                        "online"
                        if 0 <= age <= self.rules.supervision
                        and sample.state != "offline"
                        else "offline"
                    )
                devices.append(
                    dict(
                        device=reg["id"],
                        area=f"{d.partition}/{d.zone}",
                        capability=cap,
                        age=age,
                        availability=availability,
                        state=sample.state if sample else None,
                        verdict=row["verdict"] if row else None,
                        source_utc=sample.utc if sample else None,
                        quality=sample.quality if sample else None,
                        value=sample.value if sample else None,
                        unit=sample.unit if sample else None,
                    )
                )
        queue = self.repo.rows(
            "SELECT count(*) depth,min(due) oldest FROM jobs WHERE status='pending'"
        )[0]
        return dict(
            site=self.site.key,
            devices=devices,
            loss=dict(self.loss),
            depth=queue["depth"],
            lag=max(0, now - (queue["oldest"] or now)),
        )

    def timeline(
        self, token: str, area: str | None = None, *, export: bool = False
    ) -> list[Record]:
        """Reauthorize each read or export of synthetic references."""
        actor = self._auth(token, *(("auditor", "owner") if export else READ))
        with self.repo.transaction():
            if export:
                self.repo.audit("", "export", actor)
            return self.repo.rows(
                """SELECT (SELECT site FROM owner) AS site,a.identity,a.area,a.device,a.capability,json_extract(a.payload,'$.state') AS signal,json_extract(a.payload,'$.value') AS value,json_extract(a.payload,'$.unit') AS unit,a.received,a.observed,a.verdict,a.priority,a.version,a.incident,i.state,
                EXISTS(SELECT 1 FROM evidence v WHERE v.incident=i.id) AS video
                FROM readings a LEFT JOIN incidents i ON i.id=a.incident WHERE (? IS NULL OR a.area=?) ORDER BY a.n DESC LIMIT 200""",
                area,
                area,
            )

    def diagnostics(self, token: str) -> Record:
        """Report durable work and coverage counters without payloads."""
        self._auth(token, *READ, "installer")
        return dict(
            pending_routing=self.repo.rows(
                "SELECT count(*) n FROM readings WHERE incident IS NULL"
            )[0]["n"],
            jobs=self.repo.rows(
                "SELECT status,count(*) n,sum(max(0,attempts-1)) retries FROM jobs WHERE channel='preview' GROUP BY status"
            ),
            coverage=self.repo.rows(
                "SELECT verdict,count(*) n,max(abs(received-json_extract(payload,'$.utc'))) skew FROM readings GROUP BY verdict"
            ),
            expired=self.repo.rows(
                "SELECT count(*) n FROM journal WHERE action='cancelled' AND json_extract(detail,'$.reason')='expired'"
            )[0]["n"],
            loss=dict(self.loss),
        )

    def history(self, token: str, incident: str) -> list[Record]:
        """Read the incident journal without exposing transport data."""
        self._auth(token, *READ)
        self.repo.get(incident)
        return self.repo.rows(
            "SELECT * FROM journal WHERE incident=? ORDER BY seq DESC LIMIT 200",
            incident,
        )

    def evidence(self, token: str, incident: str) -> list[Record]:
        """Resolve only scoped synthetic video IDs, never media URLs."""
        actor = self._auth(token, "operator", "supervisor")
        self.repo.get(incident)
        with self.repo.transaction():
            self.repo.audit(incident, "evidence", actor)
            return self.repo.rows(
                "SELECT identity,observed FROM evidence JOIN readings USING(n) WHERE evidence.incident=? LIMIT 64",
                incident,
            )

    def backup(self, token: str, target: Path) -> None:
        """Save a dedicated consistent lab snapshot."""
        actor = self._auth(token, "owner")
        with self.repo.transaction():
            self.repo.audit("", "backup_requested", actor)
        copy_database(self.db, target)
