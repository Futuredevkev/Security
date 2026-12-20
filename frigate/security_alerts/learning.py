"""Offline review and shadow evaluation for one authorized camera view."""

import hashlib
import json
import re
from collections.abc import Callable
from statistics import median
from threading import BoundedSemaphore

import cv2
import numpy as np

from frigate.util.classification_input import resize_classification_image
from local_ai import Health

from .store import IncidentRepository, Record

_SLOT = BoundedSemaphore(1)
_LABELS = ("closed", "open", "unknown")
_DECISIONS = {
    "correct",
    "false_positive",
    "omission",
    "wrong_label",
    "uncertain",
    "sensor_failure",
    "insufficient",
    "revoked",
}


def features(crop: np.ndarray) -> list[int]:
    """Reduce an authorized BGR state crop without retaining the frame."""
    if (
        crop.dtype != np.uint8
        or crop.ndim != 3
        or crop.shape[2] != 3
        or not 0 < crop.size <= 25000000
    ):
        raise ValueError("Invalid crop")
    gray = cv2.cvtColor(resize_classification_image(crop), cv2.COLOR_BGR2GRAY)
    return [int(x) for x in cv2.resize(gray, (8, 8), interpolation=cv2.INTER_AREA).flat]


def _digest(data: Record) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _predict(model: Record, x: list[int]) -> str:
    distances = sorted(
        (sum(abs(a - b) for a, b in zip(x, center, strict=True)) / 64, label)
        for label, center in model["centers"].items()
    )
    if distances[0][0] > model["radius"] or distances[1][0] - distances[0][0] < 8:
        return "unknown"
    return str(distances[0][1])


def _score(model: Record | None, rows: list[Record]) -> Record:
    matrix = {label: dict.fromkeys(_LABELS, 0) for label in _LABELS}
    for row in rows:
        prediction = _predict(model, row["x"]) if model else "unknown"
        matrix[row["label"]][prediction] += 1
    return dict(
        matrix=matrix,
        by_class={
            k: dict(
                precision=matrix[k][k] / predicted
                if (predicted := sum(matrix[j][k] for j in matrix))
                else None,
                sensitivity=matrix[k][k] / actual
                if (actual := sum(matrix[k].values()))
                else None,
            )
            for k in matrix
        },
        coverage=1 - sum(r["unknown"] for r in matrix.values()) / len(rows),
        correct=sum(matrix[k][k] for k in matrix),
        unsafe=sum(matrix[k][j] for k in matrix for j in _LABELS[:2] if k != j),
        samples=len(rows),
    )


class StateLab:
    """Use the named installation's incident repository, never its output jobs."""

    def __init__(
        self,
        repo: IncidentRepository,
        camera: str,
        view: str,
        actor: str,
        health: Callable[[], Health],
        authorize: Callable[[], None] | None = None,
        expected: int | None = None,
        quota: int = 1048576,
    ):
        if (
            not repo.config.dry_run
            or not re.fullmatch(r"admin/[^/]{1,64}", actor)
            or not all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v) for v in (camera, view))
        ):
            raise PermissionError
        self.repo = repo
        self.camera = camera
        self.key = f"learning/1/{camera}/{view}"
        self.actor = actor
        self.health = health
        self.authorize = authorize
        self.expected = expected
        self.quota = quota

    def snapshot(self) -> Record:
        """Read the versioned lab state without creating a job."""
        state: Record = self.repo.load(
            self.key,
            dict(revision=0, reviews={}, models={}, active=None, previous=None),
        )

        return state

    def _save(self, state: Record, action: str, **detail: object) -> None:
        if not self.repo.config.dry_run:
            raise PermissionError
        if self.authorize:
            self.authorize()
        if self.expected is not None and state["revision"] != self.expected:
            raise BlockingIOError("Stale revision")
        state["revision"] += 1
        if len(json.dumps(state)) > self.quota:
            raise OverflowError("View quota reached")
        self.repo.save(self.key, state)
        self.repo.audit(
            "", action, self.actor, view=self.key, revision=state["revision"], **detail
        )

    def review(
        self,
        sequence: str,
        stamp: int,
        decision: str,
        label: str,
        reason: str,
        crop: np.ndarray | None = None,
        *,
        retained: list[int] | None = None,
        permit: str = "",
        geometry: str = "",
        light: str = "",
        position: str = "",
        origin: str = "synthetic",
        rule: str = "",
        model: str = "",
    ) -> None:
        """Record one adjudicated sequence or omission window, invalidating dependent versions."""
        if (
            decision not in _DECISIONS
            or label not in _LABELS
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sequence)
            or not reason.strip()
            or len(reason) > 120
            or not 0 < stamp <= self.repo.clock()
        ):
            raise ValueError("Invalid review")
        usable = decision in {"correct", "false_positive", "wrong_label", "omission"}
        x = (features(crop) if crop is not None else retained) if usable else None
        with self.repo.transaction():
            state = self.snapshot()
            reviews = state["reviews"]
            prior = reviews.get(sequence)
            if (
                origin == "sample"
                and not prior
                and (
                    not permit
                    or not geometry
                    or any(
                        abs(r["stamp"] - stamp) < 120
                        for r in reviews.values()
                        if r["origin"] == "sample"
                    )
                )
            ):
                raise ValueError("Independent sequence required")
            if prior and prior["stamp"] != stamp:
                raise ValueError("Sequence time changed")
            if prior:
                for version, m in state["models"].items():
                    if stamp > m["cutoff"]:
                        m.pop("monitor", None)
                    if sequence in m["manifest"]:
                        m.update(status="revoked", artifact=None)
                        m.pop("monitor", None)
                        for field in ("active", "previous"):
                            if state[field] == version:
                                state[field] = None
            elif len(reviews) >= 256:
                raise OverflowError("Review quota reached")
            reviews[sequence] = dict(
                stamp=stamp,
                decision=decision,
                label=label,
                x=x,
                author=self.actor,
                origin=origin,
                rule=rule,
                model=model,
                reviewed=self.repo.clock(),
                **(
                    {
                        field: (prior[field] if prior else value)
                        for field, value in dict(
                            permit=permit,
                            geometry=geometry,
                            light=light,
                            position=position,
                        ).items()
                    }
                    if origin == "sample"
                    else {}
                ),
            )
            self._save(
                state,
                "state_review",
                sequence=sequence,
                decision=decision,
                label=label,
                reason=reason,
                origin=origin,
                rule=rule,
                model=model,
                stamp=stamp,
                supersedes=prior["decision"] if prior else None,
            )

    def control(self, action: str) -> None:
        """Pause, resume or remove all derived data from this view."""
        with self.repo.transaction():
            state = self.snapshot()
            if action == "purge":
                state = dict(
                    revision=state["revision"],
                    reviews={},
                    models={},
                    active=None,
                    previous=None,
                    paused=True,
                )
            elif action in ("pause", "resume"):
                state["paused"] = action == "pause"
            elif action == "retire" and state["active"]:
                state["models"][state["active"]]["status"] = "retired"
                state.update(active=None, previous=None)
            else:
                raise ValueError("Invalid control")
            self._save(state, "state_" + action)

    def _check(self) -> None:
        state = self.snapshot()
        if (
            not self.health().ready()
            or state.get("paused")
            or state.get("image", {}).get("frozen")
        ):
            raise InterruptedError("Paused by recording health policy")

    def train(self, train_end: int, validation_end: int) -> str:
        """Fit a robust prototype per state and score on strictly later sequences."""
        if not _SLOT.acquire(False):
            raise BlockingIOError
        try:
            self._check()
            state = self.snapshot()
            if len(state["models"]) >= 8:
                raise OverflowError("Version quota reached")
            manifest = {k: r for k, r in state["reviews"].items() if r["x"] is not None}
            sources = {
                (
                    r["origin"],
                    r.get("geometry"),
                    r.get("position"),
                    r.get("light"),
                    r.get("permit"),
                )
                for r in manifest.values()
            }
            if len(sources) != 1:
                raise ValueError("Mixed training sources")
            groups: list[list[Record]] = [[], [], []]
            for row in manifest.values():
                stamp = row["stamp"]
                if min(abs(stamp - train_end), abs(stamp - validation_end)) < 60:
                    raise ValueError("Sequence guard interval")
                groups[int(stamp >= train_end) + int(stamp >= validation_end)].append(
                    row
                )
            train, valid, test = groups
            if train_end >= validation_end or any(
                sum(r["label"] == label for r in group) < 2
                for group in groups
                for label in _LABELS
            ):
                raise ValueError("Need independent examples of each state")
            # A losing candidate consumes its test window too. Revising labels
            # or deleting a dependent version must not reopen that holdout.
            evaluated = max(
                [
                    state.get("evaluatedThrough", 0),
                    *(m["cutoff"] for m in state["models"].values()),
                ]
            )
            if any(row["stamp"] <= evaluated for row in test):
                raise ValueError("Fresh holdout required")
            centers = {
                label: [
                    median(column)
                    for column in zip(*(r["x"] for r in train if r["label"] == label))
                ]
                for label in _LABELS[:2]
            }
            self._check()
            candidates = [
                dict(centers=centers, radius=r, format=1, view=self.key)
                for r in (12, 24, 48)
            ]

            def rank(model: Record) -> tuple[int, int]:
                score = _score(model, valid)
                return -score["unsafe"], score["correct"]

            artifact = max(candidates, key=rank)
            self._check()
            current = state["active"]
            baseline = self._artifact(state, current) if current else None
            if current and (
                not baseline
                or any(r["stamp"] <= state["models"][current]["cutoff"] for r in test)
            ):
                raise ValueError("Fresh holdout required")
            reference = _score(baseline, test)
            score = _score(artifact, test)
            passed = (
                score["unsafe"] <= reference["unsafe"]
                and score["correct"] > reference["correct"]
            )
            version = _digest(
                dict(
                    manifest=manifest,
                    train=train_end,
                    validation=validation_end,
                    artifact=artifact,
                )
            )
            if version in state["models"]:
                raise ValueError("Already evaluated")
            state["evaluatedThrough"] = max(r["stamp"] for r in test)
            state["models"][version] = dict(
                status="shadow" if passed else "rejected",
                manifest=list(manifest),
                artifact=artifact,
                checksum=_digest(artifact),
                score=score,
                reference=reference,
                parent=current,
                cutoff=max(r["stamp"] for r in test),
                train_end=train_end,
                validation_end=validation_end,
                license="local-review-only"
                if next(iter(sources))[0] == "sample"
                else "synthetic-only",
                source=next(iter(sources))[0],
                lighting=test[0].get("light"),
                position=test[0].get("position"),
                artifactBytes=len(json.dumps(artifact)),
            )
            self._check()
            with self.repo.transaction():
                if self.snapshot()["revision"] != state["revision"]:
                    raise BlockingIOError
                self._save(state, "state_evaluation", version=version, passed=passed)
            return version
        finally:
            _SLOT.release()

    def _artifact(self, state: Record, version: str) -> Record | None:
        item = state["models"].get(version, {})
        model: Record = item.get("artifact") or {}
        if not isinstance(model, dict) or model.get("format") != 1:
            return None
        if model.get("view") != self.key:
            return None
        # Rebuild the original training identity, including labels and split
        # boundaries. Checking the artifact alone cannot detect a stale restore.
        try:
            manifest = {k: state["reviews"][k] for k in item["manifest"]}
            actual = _digest(
                dict(
                    manifest=manifest,
                    train=item["train_end"],
                    validation=item["validation_end"],
                    artifact=model,
                )
            )
        except (KeyError, TypeError, ValueError):
            return None
        if actual != version or _digest(model) != item.get("checksum"):
            return None
        return model

    def change(self, version: str, action: str) -> None:
        """Require separate approval and activation and preserve one rollback target."""
        with self.repo.transaction():
            state = self.snapshot()
            if state.get("paused") and action != "rollback":
                raise InterruptedError
            item = state["models"][version]
            current = state["active"]
            if not self._artifact(state, version):
                raise ValueError("Incompatible artifact")
            if (
                action == "approve"
                and item["status"] == "shadow"
                and current == item["parent"]
            ):
                item["status"] = "approved"
            elif (
                action == "activate"
                and item["status"] == "approved"
                and current == item["parent"]
            ) or (
                action == "rollback"
                and version == state["previous"]
                and item["status"] == "retired"
            ):
                if current:
                    state["models"][current]["status"] = "retired"
                state.update(
                    previous=current if action == "activate" else None, active=version
                )
                item["status"] = "active"
            else:
                raise ValueError("Invalid promotion")
            self._save(state, "state_" + action, version=version)

    def monitor(self) -> Record:
        """Compare subsequent human reviews and quarantine a degraded lab model."""
        self._check()
        state = self.snapshot()
        version = state["active"]
        if not version:
            return dict(status="inactive")
        item = state["models"][version]
        model = self._artifact(state, version)
        previous = state["previous"]
        baseline = self._artifact(state, previous) if previous else None
        rows = sorted(
            (
                r
                for r in state["reviews"].values()
                if r["x"] is not None and r["stamp"] > item["cutoff"]
            ),
            key=lambda r: r["stamp"],
        )[-48:]
        if not model:
            report: Record = dict(status="incompatible")
        elif len(rows) < 6 or any(
            not any(r["label"] == k for r in rows) for k in _LABELS
        ):
            return dict(status="learning", samples=len(rows))
        else:
            current = _score(model, rows)
            reference = _score(baseline, rows)
            drift = item["score"]["coverage"] - current["coverage"]
            degraded = (
                current["unsafe"] > reference["unsafe"]
                or current["correct"] < reference["correct"]
                or drift > 0.25
            )
            report = dict(
                status="regressed" if degraded else "stable",
                coverage_drop=drift,
                current=current,
                reference=reference,
            )
        self._check()
        with self.repo.transaction():
            if self.snapshot()["revision"] != state["revision"]:
                raise BlockingIOError
            if item.get("monitor") == report:
                return report
            item["monitor"] = report
            if report["status"] != "stable":
                item["status"] = "quarantined"
                state.update(active=previous if baseline else None, previous=None)
                if baseline:
                    state["models"][previous]["status"] = "active"
            self._save(state, "state_monitor", version=version, status=report["status"])
        return report

    def predict(self, crop: np.ndarray) -> str:
        """Return only a lab state, falling back to a compatible predecessor."""
        state = self.snapshot()
        if (
            state.get("paused")
            or state.get("image", {}).get("frozen")
            or not self.repo.config.dry_run
        ):
            return "unknown"
        for key in ("active", "previous"):
            model = self._artifact(state, state[key])
            if model:
                return _predict(model, features(crop))
        return "unknown"
