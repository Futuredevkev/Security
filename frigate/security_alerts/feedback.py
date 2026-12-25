"""Summarize what people said about past incidents, rule by rule.

Suggestions are arithmetic on those answers. A person decides whether to use
them, in the same settings page and with the same checks as any other change.
"""

import json
from collections import Counter
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from .config import Rule, SecurityAlertsConfig
from .store import IncidentRepository, Record

Label = Literal["real", "false_alarm"]
Cause = Literal["authorized", "animal", "light", "object", "noise", "other"]

DAYS = 30
# With fewer answers a suggestion would only repeat a coincidence
MIN_ANSWERS = 5
MIN_AVOIDED = 3
# Without confirmed incidents to compare with, stay careful
MAX_SECONDS_UNPROVEN = 10


def _duration(rule: Rule, false: list[Record], real: list[Record]) -> Record | None:
    """Find the shortest stay that drops most false alarms and no real one."""
    if rule.kind != "intrusion":
        return None
    stays = sorted(item["stay"] for item in false if item.get("stay") is not None)
    if any(item.get("stay") is None for item in real):
        # Unknown for a real one, so nobody can say that it would survive
        return None
    # Half of the shortest real stay leaves room for a quicker intruder
    limit = min(
        [item["stay"] / 2 for item in real], default=float(MAX_SECONDS_UNPROVEN)
    )
    avoided = [stay for stay in stays if stay + 1 <= limit]
    if len(avoided) < max(MIN_AVOIDED, len(false) * 0.3):
        return None
    seconds = int(avoided[-1]) + 1
    if seconds <= rule.min_duration_seconds:
        return None
    return {
        "code": "duration",
        "seconds": seconds,
        "avoided": len(avoided),
        "false_alarm": len(false),
        "real": len(real),
    }


def _hours(false: list[Record], zone: ZoneInfo) -> Record | None:
    """Notice allowed people who always come at the same time."""
    hours = [
        datetime.fromtimestamp(item["created"], zone).hour
        for item in false
        if item["cause"] == "authorized"
    ]
    if len(hours) < MIN_AVOIDED:
        return None
    # The three-hour window, across midnight too, that holds the most
    start, held = max(
        ((h, sum((hour - h) % 24 < 3 for hour in hours)) for h in range(24)),
        key=lambda pair: pair[1],
    )
    if held < 0.75 * len(hours):
        return None
    return {
        "code": "schedule",
        "start": f"{start:02}:00",
        "end": f"{(start + 3) % 24:02}:00",
        "count": held,
    }


def _advise(
    rule: Rule, false: list[Record], real: list[Record], zone: ZoneInfo
) -> list[Record]:
    if len(false) + len(real) < MIN_ANSWERS or len(false) < MIN_AVOIDED:
        return []
    causes = Counter(item["cause"] for item in false)
    found = [_duration(rule, false, real), _hours(false, zone)]
    if rule.kind == "intrusion" and not rule.zone and len(false) > len(real):
        found.append({"code": "zone"})
    if causes["animal"] + causes["light"] + causes["object"] >= MIN_AVOIDED:
        found.append({"code": "camera"})
    if rule.kind != "intrusion" and causes["noise"] >= MIN_AVOIDED:
        found.append({"code": "sound"})
    return [advice for advice in found if advice]


def summarize(repo: IncidentRepository, config: SecurityAlertsConfig) -> Record:
    """Count answers for each running rule since it last changed."""
    rows = repo.rows(
        """SELECT i.id,i.created,i.state,i.data,
            EXISTS(SELECT 1 FROM journal j WHERE j.incident=i.id
                AND j.action='confirmed_threat') AS confirmed,
            EXISTS(SELECT 1 FROM journal j WHERE j.incident=i.id
                AND j.action='false_alarm') AS dismissed
        FROM incidents i WHERE i.created>?
            AND json_extract(i.data,'$.ruleRevision') IS NOT NULL
            AND json_extract(i.data,'$.dry_run')=?""",
        repo.clock() - DAYS * 86400,
        config.dry_run,
    )
    groups: dict[str, list[Record]] = {}
    for row in rows:
        data = json.loads(row["data"])
        label = data.get("label") or (
            "false_alarm" if row["dismissed"] else "real" if row["confirmed"] else None
        )
        groups.setdefault(data["ruleRevision"], []).append(
            {
                "created": row["created"],
                "label": label,
                "cause": data.get("cause"),
                "stay": data.get("stay"),
            }
        )
    zone = ZoneInfo(config.timezone)
    rules = []
    for rule in config.rules:
        items = groups.get(rule.revision, [])
        false = [item for item in items if item["label"] == "false_alarm"]
        real = [item for item in items if item["label"] == "real"]
        rules.append(
            {
                "camera": rule.camera,
                "zone": rule.zone,
                "kind": rule.kind,
                "min_duration_seconds": rule.min_duration_seconds,
                "total": len(items),
                "real": len(real),
                "false_alarm": len(false),
                "causes": Counter(item["cause"] for item in false if item["cause"]),
                "advice": _advise(rule, false, real, zone),
            }
        )
    return {"days": DAYS, "needed": MIN_ANSWERS, "rules": rules}
