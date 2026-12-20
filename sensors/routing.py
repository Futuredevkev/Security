"""Correlate committed observations without creating a parallel alert engine."""

from collections import Counter

from frigate.security_alerts.store import IncidentRepository, Record

from .contract import Rulebook, Signal

LIMIT = 256


class Router:
    def __init__(self, repo: IncidentRepository, loss: Counter[str]):
        self.repo = repo
        self.db = repo.db
        self.loss = loss

    def route(self, row: Record) -> None:
        """Attach a durable reading to a local incident and its evidence."""
        r = self.repo
        signal = Signal.model_validate_json(row["payload"])
        video = signal.capability == "video" and signal.state == "active"
        window = Rulebook.model_validate_json(
            r.rows("SELECT body FROM policies WHERE version=?", row["version"])[0][
                "body"
            ]
        ).window
        nearby = []
        if (
            row["verdict"] == "live"
            and row["priority"] != "critical"
            and signal.state in ("active", "open", "held_open", "forced", "alarm")
        ):
            nearby = r.rows(
                """SELECT a.* FROM readings a JOIN incidents i ON i.id=a.incident
                WHERE area=? AND observed BETWEEN ? AND ? AND verdict='live'
                AND abs(i.created-?)<=?
                AND priority!='critical' AND i.state IN ('notified','escalated')
                AND i.id NOT IN (SELECT id FROM frozen)
                AND json_extract(a.payload,'$.state') IN ('active','open','held_open','forced','alarm')
                AND (a.capability='video' OR ?) ORDER BY a.n DESC LIMIT 64""",
                row["area"],
                row["observed"] - window,
                row["observed"] + window,
                row["received"],
                window,
                video,
            )
        match = next(
            (
                a
                for a in nearby
                if video
                or not r.rows(
                    "SELECT 1 FROM readings WHERE incident=? AND capability!='video'",
                    a["incident"],
                )
            ),
            None,
        )
        key = row["identity"]
        if match:
            incident = match["incident"]
        else:
            incident = r.detect(
                row["device"],
                row["area"],
                row["capability"],
                row["priority"],
                key,
                verify=False,
            )
            if incident is None:
                incident = r.rows(
                    "SELECT id FROM incidents WHERE json_extract(data,'$.event')=?", key
                )[0]["id"]
        with r.transaction():
            if r.get(incident)["state"] == "verifying":
                self.db.execute(
                    "UPDATE jobs SET status='sent' WHERE incident=? AND channel='verify'",
                    (incident,),
                )
                r.notify(incident, {"basis": "telemetry"})
                self.bound_preview(incident, "")
            if video:
                for target in {incident, *(a["incident"] for a in nearby)}:
                    self.db.execute(
                        "INSERT OR IGNORE INTO evidence VALUES(?,?)", (target, row["n"])
                    )
            else:
                for a in nearby:
                    self.db.execute(
                        "INSERT OR IGNORE INTO evidence VALUES(?,?)", (incident, a["n"])
                    )
            if match:
                r.audit(incident, "correlated", identity=key)
            self.db.execute(
                "UPDATE readings SET incident=? WHERE n=?", (incident, row["n"])
            )

    def bound_preview(self, incident: str, index: str) -> None:
        """Keep the incident and record lost delivery coverage on overflow."""
        if (
            self.repo.rows(
                "SELECT count(*) n FROM jobs WHERE status='pending' AND channel='preview'"
            )[0]["n"]
            > LIMIT
        ):
            self.repo.cancel(
                {"id": f"{incident}:preview:{index}", "incident": incident},
                "queue_full",
            )
            self.loss["queue"] += 1
