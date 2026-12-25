"""Copy the databases on a schedule, prove each copy restores and report failures.

One run copies the commercial database and its encrypted photos, or any other
SQLite files given with --sqlite. Private keys and settings are never copied.
"""

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path

from pydantic import ValidationError

from .db import Database, DatabaseBusy, InvalidDatabase
from .models import BackupSettings, Settings
from .store import Row

logger = logging.getLogger(__name__)

STATUS = "status.json"
_STAMP = r"-\d{8}T\d{6}Z\.(?:db|zip)"
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


class BackupError(Exception):
    """A copy could not be completed. The text is a stable reason code."""


def _device(path: Path) -> int:
    return path.stat().st_dev


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_status(folder: Path) -> Row:
    """Return the last attempt and success recorded in a folder, if readable."""
    try:
        data = json.loads((folder / STATUS).read_text(encoding="utf-8"))
        attempt, success, error = data["attempt"], data["success"], data["error"]
    except (OSError, ValueError, KeyError, TypeError):
        return {"attempt": None, "success": None, "error": None}
    return {
        "attempt": attempt if isinstance(attempt, int) else None,
        "success": success if isinstance(success, int) else None,
        "error": error if isinstance(error, str) else None,
    }


def _write_status(folder: Path, status: Row) -> None:
    partial = folder / (STATUS + ".tmp")
    partial.write_text(json.dumps(status), encoding="utf-8")
    # Only times and a reason code, so another local account may read it
    partial.chmod(0o644)
    partial.replace(folder / STATUS)


def _copy_commercial(source: Path, target: Path) -> None:
    Database(source).backup(target)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        Database(target).restore(Path(folder) / "rehearsal.db")


def _copy_sqlite(source: Path, target: Path) -> None:
    """Copy a live database that another program owns and check the result."""
    partial = target.with_suffix(".tmp")
    try:
        with (
            closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as left,
            closing(sqlite3.connect(partial)) as right,
        ):
            left.execute("PRAGMA busy_timeout = 10000")
            # A single step keeps the copy consistent under constant writes
            left.backup(right)
            right.execute("PRAGMA journal_mode = DELETE")
            if right.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
                raise BackupError("damaged")
            if not right.execute("SELECT count(*) FROM sqlite_schema").fetchone()[0]:
                raise BackupError("damaged")
        partial.chmod(0o600)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def _copy_photos(source: Path, target: Path) -> None:
    """Pack the encrypted files as they are. Reading them needs the keys."""
    partial = target.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED) as archive:
            for file in sorted(source.rglob("*")):
                if file.is_symlink() or not file.is_file() or file.suffix == ".tmp":
                    continue
                try:
                    archive.write(file, file.relative_to(source).as_posix())
                except FileNotFoundError:
                    # Erased by its customer while the copy was running
                    continue
        with zipfile.ZipFile(partial) as archive:
            if archive.testzip() is not None:
                raise BackupError("damaged")
        partial.chmod(0o600)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def _copy_out(files: list[Path], folder: Path) -> None:
    """Put the copies on another disk and read them back."""
    if not folder.is_dir():
        raise BackupError("external_missing")
    # An unmounted disk leaves an ordinary empty folder on the main one
    if _device(folder) == _device(files[0].parent):
        raise BackupError("external_missing")
    if shutil.disk_usage(folder).free < sum(file.stat().st_size for file in files):
        raise BackupError("external_space")
    try:
        for file in files:
            partial = folder / (file.name + ".tmp")
            try:
                with file.open("rb") as left, partial.open("wb") as right:
                    shutil.copyfileobj(left, right, 1024**2)
                    right.flush()
                    os.fsync(right.fileno())
                if _digest(partial) != _digest(file):
                    raise BackupError("external_damaged")
                partial.replace(folder / file.name)
            finally:
                partial.unlink(missing_ok=True)
    except OSError as exc:
        raise BackupError("external_failed") from exc


def _prune(folder: Path, stems: list[str], keep: int) -> None:
    """Remove the oldest copies of this job and nothing else."""
    for stem in stems:
        own = re.compile(re.escape(stem) + _STAMP)
        copies = sorted(
            file
            for file in folder.iterdir()
            if own.fullmatch(file.name) and file.is_file() and not file.is_symlink()
        )
        for file in copies[:-keep]:
            file.unlink()


def _size(source: Path) -> int:
    if source.is_dir():
        return sum(f.stat().st_size for f in source.rglob("*") if f.is_file())
    # Changes still in the log become part of the copy
    log = source.with_name(source.name + "-wal")
    return source.stat().st_size + (log.stat().st_size if log.exists() else 0)


def run(
    jobs: Sequence[tuple[str, Path, Callable[[Path, Path], None]]],
    *,
    folder: Path,
    copy_to: Path | None,
    keep: int,
    reserve_mb: int,
    now: int,
) -> Row:
    """Make every copy or report the first reason why it was not possible."""
    if not folder.is_dir():
        folder.mkdir(parents=True)
        # The copies stay private, and the status has to be reachable
        folder.chmod(0o755)
    status = {**read_status(folder), "attempt": now, "error": None}
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
    stems = [name for name, _, _ in jobs]
    try:
        if any(not source.exists() for _, source, _ in jobs):
            raise BackupError("source_missing")
        # The rehearsal needs room for a second copy
        needed = 2 * sum(_size(source) for _, source, _ in jobs)
        if shutil.disk_usage(folder).free < needed + reserve_mb * 1024**2:
            raise BackupError("space")
        files = []
        for name, source, copy in jobs:
            target = folder / (
                f"{name}-{stamp}.{'zip' if copy is _copy_photos else 'db'}"
            )
            if target.exists():
                raise BackupError("repeated")
            copy(source, target)
            files.append(target)
        _prune(folder, stems, keep)
        if copy_to is not None:
            _copy_out(files, copy_to)
            _prune(copy_to, stems, keep)
        status["success"] = now
    except BackupError as exc:
        status["error"] = str(exc)
    except InvalidDatabase:
        status["error"] = "damaged"
    except (OSError, sqlite3.Error, DatabaseBusy, TimeoutError) as exc:
        logger.error("Copy failed (%s)", type(exc).__name__)
        status["error"] = "failed"
    _write_status(folder, status)
    return status


def _judge(folder: Path, max_age_hours: int, now: int) -> Row:
    status = read_status(folder)
    success = status["success"]
    late = success is None or now - success > max_age_hours * 3600
    return {
        "last_success": success,
        "error": status["error"],
        "state": "failed" if status["error"] else "late" if late else "ok",
    }


def health(settings: BackupSettings | None, now: int) -> Row:
    """Summarize the copies for the owner without revealing any path."""
    if settings is None:
        return {"configured": False}
    report: Row = {
        "configured": True,
        "external": settings.copy_to is not None,
        "commercial": _judge(settings.folder, settings.max_age_hours, now),
    }
    if settings.video_folder is not None:
        report["video"] = _judge(settings.video_folder, settings.max_age_hours, now)
    return report


def main() -> None:
    """Copy the configured commercial data, or other SQLite files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path, nargs="?")
    parser.add_argument(
        "--sqlite",
        type=Path,
        action="append",
        default=[],
        help="copy this database instead of the commercial one, repeatable",
    )
    parser.add_argument("--to", type=Path, help="folder for the --sqlite copies")
    parser.add_argument("--copy-to", type=Path, help="folder on another disk")
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()
    if bool(args.settings) == bool(args.sqlite) or bool(args.sqlite) != bool(args.to):
        parser.error("Give the settings file, or --sqlite with --to")
    if not 1 <= args.keep <= 365:
        parser.error("Keep between 1 and 365 copies")
    if os.name == "posix":
        os.umask(0o077)
    jobs: list[tuple[str, Path, Callable[[Path, Path], None]]]
    if args.settings:
        try:
            settings = Settings.model_validate_json(args.settings.read_bytes())
        except (OSError, ValidationError):
            parser.error("Unreadable or invalid commercial configuration")
        if settings.backup is None:
            parser.error("Add a backup section to the settings file")
        jobs = [("commercial", settings.database, _copy_commercial)]
        if settings.private_photos_dir and settings.private_photos_dir.is_dir():
            jobs.append(("photos", settings.private_photos_dir, _copy_photos))
        folder, copy_to = settings.backup.folder, settings.backup.copy_to
        keep, reserve = settings.backup.keep, settings.min_free_mb
    else:
        jobs = [(file.stem, file.absolute(), _copy_sqlite) for file in args.sqlite]
        names = [name for name, _, _ in jobs]
        if len(set(names)) != len(names) or not all(map(_NAME.fullmatch, names)):
            parser.error("Each database needs a distinct plain file name")
        folder, copy_to, keep, reserve = args.to, args.copy_to, args.keep, 256
    status = run(
        jobs,
        folder=folder,
        copy_to=copy_to,
        keep=keep,
        reserve_mb=reserve,
        now=int(time.time()),
    )
    if status["error"]:
        parser.exit(1, f"Copy incomplete ({status['error']})\n")
    print("Copied and checked:", ", ".join(name for name, _, _ in jobs))


if __name__ == "__main__":
    main()
