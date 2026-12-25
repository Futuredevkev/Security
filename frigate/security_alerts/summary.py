"""The last 24 hours in a few lines, for the owner of the store."""

from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import SecurityAlertsConfig
from .store import IncidentRepository, Record

DAY = 86400
# Equipment trouble is told apart from what somebody has to look at
EQUIPMENT = {
    "camera_offline": ("cámara sin conexión", "camera offline"),
    "camera_obscured": ("cámara tapada", "camera covered"),
    "camera_blurred": ("cámara borrosa", "camera blurred"),
    "camera_moved": ("cámara movida", "camera moved"),
    "disk_low": ("poco espacio en disco", "low disk space"),
    "mqtt_offline": ("conexión interna caída", "internal connection down"),
    "wan_offline": ("sin internet", "no internet"),
    "unexpected_restart": ("reinicio inesperado", "unexpected restart"),
}
_TEXT = {
    "es": {
        "title": "Resumen de seguridad, {when}",
        "none": "Sin incidentes en las últimas 24 horas",
        "incidents": "Incidentes en las últimas 24 horas: {count}",
        "false_alarm": "Falsas alarmas: {count}",
        "open": "Siguen abiertos: {count}",
        "unattended": "Nadie los atendió: {count}",
        "undelivered": "Sin aviso confirmado: {count}",
        "equipment": "Problemas de equipos: {count}",
        "cameras": "Cámaras con problemas: {names}",
        "failed": "Ahora fallan: {names}",
        "healthy": "Los equipos vigilados responden",
    },
    "en": {
        "title": "Security summary, {when}",
        "none": "No incidents in the last 24 hours",
        "incidents": "Incidents in the last 24 hours: {count}",
        "false_alarm": "False alarms: {count}",
        "open": "Still open: {count}",
        "unattended": "Nobody attended: {count}",
        "undelivered": "Without a confirmed message: {count}",
        "equipment": "Equipment problems: {count}",
        "cameras": "Cameras with problems: {names}",
        "failed": "Failing now: {names}",
        "healthy": "The watched equipment answers",
    },
}


def figures(repo: IncidentRepository, failed: set[str]) -> Record:
    """Count what happened, what is still open and which equipment fails."""
    now = repo.clock()
    rows = repo.rows(
        """SELECT i.state,json_extract(i.data,'$.category') AS category,
            json_extract(i.data,'$.camera') AS camera,
            json_extract(i.data,'$.label') AS label,
            EXISTS(SELECT 1 FROM journal j WHERE j.incident=i.id
                AND j.action='unattended') AS unattended,
            EXISTS(SELECT 1 FROM journal j WHERE j.incident=i.id
                AND j.action='undelivered') AS undelivered
        FROM incidents i WHERE i.created>?""",
        now - DAY,
    )
    rows = [row for row in rows if row["category"] != "test"]
    incidents = [row for row in rows if row["category"] not in EQUIPMENT]
    equipment = [row for row in rows if row["category"] in EQUIPMENT]
    # An old incident that nobody closed matters as much as one of today
    waiting = repo.rows(
        """SELECT count(*) AS n FROM incidents
        WHERE state NOT IN ('resolved','false_alarm')
        AND json_extract(data,'$.category')<>'test'"""
    )
    return {
        "now": now,
        "incidents": len(incidents),
        "categories": Counter(row["category"] for row in incidents),
        "false_alarm": sum(
            (row["label"] or row["state"]) == "false_alarm" for row in incidents
        ),
        "open": waiting[0]["n"],
        "unattended": sum(row["unattended"] for row in rows),
        "undelivered": sum(row["undelivered"] for row in rows),
        "equipment": len(equipment),
        "cameras": sorted(
            {row["camera"] for row in equipment if row["camera"] != "system"}
        ),
        "failed": sorted(failed),
    }


def text(data: Record, config: SecurityAlertsConfig) -> str:
    """Write the summary as a short message."""
    words = _TEXT[config.language]
    when = datetime.fromtimestamp(data["now"], ZoneInfo(config.timezone))
    lines = [
        words["title"].format(when=when.strftime("%d/%m %H:%M")),
        words["incidents" if data["incidents"] else "none"].format(
            count=data["incidents"]
        ),
    ]
    for key in ("false_alarm", "open", "unattended", "undelivered", "equipment"):
        if data[key]:
            lines.append(words[key].format(count=data[key]))
    if data["cameras"]:
        lines.append(words["cameras"].format(names=", ".join(data["cameras"])))
    names = []
    for key in data["failed"]:
        kind, _, source = key.partition("/")
        known = EQUIPMENT.get(kind)
        name = known[0 if config.language == "es" else 1] if known else kind
        names.append(f"{name} ({source})" if source else name)
    lines.append(words["failed" if names else "healthy"].format(names=", ".join(names)))
    return "\n".join(lines)


def due(repo: IncidentRepository, config: SecurityAlertsConfig) -> Record | None:
    """Return the delivery state of today when something is left to send."""
    if not config.summary:
        return None
    now = repo.clock()
    local = datetime.fromtimestamp(now, ZoneInfo(config.timezone))
    hour, minute = map(int, config.summary.time.split(":"))
    late = (local.hour - hour) * 60 + local.minute - minute
    # After a long outage in the morning, tomorrow's summary is enough
    if not 0 <= late < 360:
        return None
    day = local.date().isoformat()
    state: Record = repo.load("summary", {})
    if state.get("day") != day:
        state = {"day": day, "done": [], "tries": 0, "next": 0}
    wanted = [name for name in ("telegram", "email") if getattr(config.summary, name)]
    if state["tries"] >= 5 or state["next"] > now or set(wanted) <= set(state["done"]):
        return None
    return {**state, "left": [name for name in wanted if name not in state["done"]]}


def record(repo: IncidentRepository, state: Record, sent: list[str]) -> None:
    """Remember what left, and wait longer after each failure."""
    tries = state["tries"] + 1
    saved = {
        "day": state["day"],
        "done": state["done"] + sent,
        "tries": tries,
        "next": repo.clock() + 60 * 2**tries,
    }
    with repo.transaction():
        repo.save("summary", saved)
        repo.audit("", "summary", day=saved["day"], sent=sent, tries=tries)
