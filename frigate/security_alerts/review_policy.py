"""Operator-controlled laboratory scope, retention and recovery policy."""

import hashlib
import os
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, ValidationError, model_validator

from .config import Name, Settings
from .store import IncidentRepository


class Projection(Settings):
    """Installer-verified footprints on one camera plane."""

    area: Name
    private: list[Name] = Field(max_length=16)
    current: list[Name] = Field(max_length=16)
    proposed: Name
    redundancy: int = Field(default=1, ge=1, le=8, strict=True)
    cost_minor: int | None = Field(default=None, ge=0, le=10**12, strict=True)
    verified: bool = False


class HourSeries(Settings):
    """Installer-reviewed values for the same local hour, newest first."""

    zone: Name
    source: Literal["activity", "opening", "alarm", "traffic", "telemetry"]
    revision: int = Field(ge=1, le=2**31)
    stamp: int = Field(gt=0, le=2**37)
    minimum: int = Field(default=4, ge=4, le=10)
    values: list[int | None] = Field(default_factory=list, min_length=1, max_length=13)
    rule_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{16}$")
    reviewed_weeks: list[bool] = Field(
        default_factory=list, min_length=1, max_length=13
    )
    verified: bool = False

    @model_validator(mode="after")
    def verify_source(self) -> Self:
        """Accept exactly one source for a reviewed hour."""
        if self.rule_revision:
            if self.source != "alarm" or not self.reviewed_weeks or self.values:
                raise ValueError("Invalid incident reference")
        elif not self.values or self.reviewed_weeks:
            raise ValueError("Invalid aggregate reference")
        return self


class AreaBinding(Settings):
    """Verified association between a camera zone and its monitor station."""

    site: Name
    zone: Name
    partition: Name
    sensor_zone: Name
    verified: bool = False
    opportunity_device: Name | None = None
    opportunity_capability: Literal["contact", "pir"] = "contact"
    opportunity_seconds: int = Field(default=30, ge=1, le=120, strict=True)


class ReviewPolicy(Settings):
    """One deployment generation, isolated camera views and bounded disk use."""

    hours: dict[Name, HourSeries] = Field(default_factory=dict, max_length=16)
    bindings: dict[Name, AreaBinding] = Field(default_factory=dict, max_length=16)
    plans: dict[Name, Projection] = Field(default_factory=dict, max_length=16)
    capture: dict[Name, Name] = Field(default_factory=dict, max_length=16)
    samples: dict[Name, Name] = Field(default_factory=dict, max_length=16)
    generation: Name
    views: dict[Name, Name] = Field(min_length=1, max_length=16)
    days: int = Field(default=14, ge=1, le=90, strict=True)
    kib: int = Field(default=512, ge=64, le=1024, strict=True)
    synthetic: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validate_capture(self) -> Self:
        """Require a separate, exact opt-in for the sampled zone."""
        if self.capture and (
            self.synthetic
            or any(
                name not in self.views or self.samples.get(name) != zone
                for name, zone in self.capture.items()
            )
        ):
            raise ValueError("Invalid capture authorization")
        return self

    def capture_permit(self, name: str) -> str:
        """Bind retained features to a generation, zone and private exclusions."""
        if name not in self.capture:
            return ""
        private = self.plans[name].private if name in self.plans else []
        return hashlib.sha256(
            repr(
                (self.generation, name, self.views[name], self.capture[name], private)
            ).encode()
        ).hexdigest()

    def digest(self) -> str:
        """Identify policy changes without logging the underlying observations."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def keys(self) -> set[str]:
        """Return only the configured, versioned scopes."""
        return {f"learning/1/{camera}/{view}" for camera, view in self.views.items()}


def policy() -> ReviewPolicy | None:
    """Load only an explicitly configured local policy, failing closed."""
    location = os.getenv("FRIGATE_REVIEW_POLICY", "")
    if not location or not Path(location).is_absolute():
        return None
    try:
        with Path(location).open("rb") as file:
            data = file.read(8193)
        if len(data) <= 8192:
            return ReviewPolicy.model_validate_json(data, strict=True)
    except (OSError, ValidationError):
        return None
    return None


def _database_identity(repo: IncidentRepository) -> str | None:
    """Detect a copied database without retaining its path or host identifiers."""
    path = repo.rows("PRAGMA database_list")[0]["file"]
    if not path:
        return "memory"
    try:
        info = Path(path).stat()
    except OSError:
        return None
    return hashlib.sha256(f"{info.st_dev}:{info.st_ino}:{path}".encode()).hexdigest()


def maintain(repo: IncidentRepository, config: ReviewPolicy) -> None:
    """Expire reviews and dependent artifacts without replaying approvals."""
    cutoff = repo.clock() - config.days * 86400
    allowed = config.keys()
    with repo.transaction():
        prior = repo.load("review_generation")
        identity = _database_identity(repo)
        if identity is None:
            raise BlockingIOError("Review storage unavailable")
        relocated = repo.load("review_database") != identity
        changed = prior != config.generation or relocated
        digest = config.digest()
        if repo.load("review_policy") != digest:
            repo.save("review_policy", digest)
            repo.audit(
                "",
                "state_policy",
                digest=digest,
                days=config.days,
                kib=config.kib,
                generation=config.generation,
            )
        for row in repo.rows(
            "SELECT key,length(value) AS bytes FROM settings WHERE key GLOB 'learning/1/*' LIMIT 33"
        ):
            key = row["key"]
            if key not in allowed:
                repo.db.execute("DELETE FROM settings WHERE key=?", (key,))
                repo.audit("", "state_removed", view=key)
                continue
            state = repo.load(key)
            expired = {
                k
                for k, r in state["reviews"].items()
                if (
                    r.get("origin") == "sample"
                    and r.get("permit") != config.capture_permit(key.split("/")[2])
                )
                or r["stamp"] <= cutoff
                or r["stamp"] > repo.clock()
                or (
                    not config.synthetic and r.get("origin", "synthetic") == "synthetic"
                )
            }
            # Reducing a quota cannot authorize deleting unexpired evidence.
            oversized = row["bytes"] > config.kib * 1024
            quarantine = changed or (
                oversized
                and (
                    not state.get("paused")
                    or any(
                        model["status"] in ("approved", "active", "retired")
                        for model in state["models"].values()
                    )
                )
            )
            if not expired and not quarantine:
                continue
            if expired or changed:
                state.pop("image", None)
            expired_stamps = [state["reviews"][k]["stamp"] for k in expired]
            for k in expired:
                del state["reviews"][k]
            for version, item in list(state["models"].items()):
                if changed or any(t > item["cutoff"] for t in expired_stamps):
                    item.pop("monitor", None)
                if expired.intersection(item["manifest"]):
                    del state["models"][version]
                    for pointer in ("active", "previous"):
                        if state[pointer] == version:
                            state[pointer] = None
                elif quarantine and item["status"] in ("approved", "active", "retired"):
                    item["status"] = "shadow"
                    item["parent"] = None
            if quarantine:
                state.update(active=None, previous=None, paused=True)
            state["revision"] += 1
            repo.save(key, state)
            repo.audit(
                "",
                "state_maintenance",
                view=key,
                expired=len(expired),
                recovered=changed,
                relocated=relocated,
                oversized=oversized,
            )
        if changed:
            repo.save("review_generation", config.generation)
            repo.save("review_database", identity)
