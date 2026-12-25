"""Explain what a configuration would do, without saving or sending anything."""

from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import Field

from .config import Kind, Name, SecurityAlertsConfig, Settings
from .policy import SecurityPolicyEngine
from .store import IncidentRepository, Record

# Jobs that do not tell anyone about the incident
INTERNAL = ("verify", "evidence", "preview")


class Situation(Settings):
    """Something that a camera could notice at a given local time."""

    camera: Name
    zone: Name | None = None
    kind: Kind = "intrusion"
    seconds: int = Field(default=0, ge=0, le=3600)
    at: datetime


def simulate(config: SecurityAlertsConfig, case: Situation) -> Record:
    """Run the real rules and scheduling over a temporary store."""
    start = case.at.replace(tzinfo=ZoneInfo(config.timezone)).timestamp()

    def clock() -> float:
        return start

    # Dry run schedules a preview only, and here the messages are the question
    live = config.model_copy(update={"dry_run": False})
    mode = SecurityPolicyEngine(live, clock).mode()
    repo = IncidentRepository(":memory:", live, clock)
    rules = []
    with closing(repo.db):
        for number, rule in enumerate(live.rules):
            if rule.camera != case.camera or rule.kind != case.kind:
                continue
            found: Record = {"rule": number, "severity": rule.severity}
            if rule.zone and rule.zone != case.zone:
                found["result"] = "zone"
            elif mode not in rule.modes:
                found["result"] = "mode"
            elif case.seconds < rule.min_duration_seconds:
                found["result"] = "duration"
            else:
                before = len(repo.rows("SELECT id FROM incidents"))
                i = repo.detect(rule.camera, rule.zone or "", rule.kind, rule.severity)
                if i and len(repo.rows("SELECT id FROM incidents")) > before:
                    with repo.transaction():
                        repo.notify(i, {})
                    found.update(result="alert", **_plan(repo, i, start))
                else:
                    found["result"] = "grouped"
            rules.append(found)
    return {"mode": mode, "rules": rules}


def _plan(repo: IncidentRepository, i: str, start: float) -> Record:
    """List who is told, how and when, in the order it would happen."""
    config = repo.config
    chats = {
        str(person.telegram_chat_id): person.name
        for person in config.responders
        if person.telegram_chat_id
    }
    messages = []
    calls = None
    for job in repo.rows("SELECT * FROM jobs WHERE incident=? ORDER BY due,rowid", i):
        channel = job["channel"]
        if channel in INTERNAL:
            continue
        if channel == "voice" and config.voice:
            calls = {
                "after": round(job["due"] - start),
                "every": config.voice.fallback_seconds,
                "contacts": [
                    config.voice.contacts[n] for n in repo.get(i).get("calls", [])
                ],
            }
            continue
        _, _, target = job["id"].partition(f":{channel}")
        backup = target.startswith(":backup:")
        who = target.removeprefix(":backup").removeprefix(":")
        if channel == "telegram":
            who = chats.get(who, who)
        elif channel == "push":
            who = who.removeprefix("#")
        elif channel != "email" and who.startswith("#"):
            who = getattr(config, channel).recipients[int(who[1:])]
        elif channel == "email" and not who and config.email:
            who = config.email.recipient
        messages.append(
            {
                "after": round(job["due"] - start),
                "channel": channel,
                "who": who,
                "backup": backup,
            }
        )
    return {"messages": messages, "calls": calls}
