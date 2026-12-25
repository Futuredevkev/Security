"""Install or update the commercial services on Debian or Ubuntu, step by step.

Needs Python alone. Every release lives in its own folder, and a release that
does not answer is replaced by the previous one together with its data.
"""

import argparse
import hashlib
import http.client
import json
import locale
import os
import re
import secrets
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

ROOT = Path("/opt/commerce")
CONFIG = Path("/etc/commerce")
DATA = Path("/var/lib/commerce")
VIDEO_COPIES = Path("/var/backups/commerce-video")
UNITS = Path("/etc/systemd/system")
DATABASE = DATA / "store.db"
CURRENT = ROOT / "current"
SERVICES = (
    "commercial-callbacks.service",
    "commercial-portal.service",
    "commercial.service",
)
TIMERS = ("commercial-backup.timer", "video-backup.timer")
JOBS = ("commercial-backup.service", "video-backup.service")
MAX_BYTES = 512 * 1024**2
_ORIGIN = re.compile(r"https://[a-z0-9.-]{1,253}(:[0-9]{1,5})?")

TEXTS = {
    "en": {
        "origin": "HTTPS address of the staff app, such as https://admin.shop.lan: ",
        "portal": "HTTPS address of the customer portal, empty for none: ",
        "disk": "Folder on another disk for the copies, empty for none: ",
        "video": "Folder with the recorder databases, empty for none: ",
        "checking": "Checking this computer",
        "unpacking": "Preparing the new release",
        "saving": "Stopping the services and saving the data",
        "starting": "Starting and checking the services",
        "copying": "Making and checking the first copy",
        "recorder": "Starting and checking the recorder",
        "undoing": "The new release did not answer. Going back to the previous one",
        "undone": "Nothing changed. The previous release is running again.",
        "removed": "The services were removed. Settings and data were kept.",
        "kept": "The data written by the failed release is in {path}",
        "done": "Installed and answering.",
        "copy_failed": "Installed, but the first copy failed. Check the copy folders.",
        "next": "Next: put an HTTPS gateway in front of 127.0.0.1:8765 and open the staff app. The setup token is in {path}. Store a copy of that folder away from this computer.",
        "same_disk": "The copies stay on this computer only. Add another disk.",
    },
    "es": {
        "origin": "Dirección HTTPS de la administración, por ejemplo https://admin.tienda.lan: ",
        "portal": "Dirección HTTPS del portal de clientes, vacío si no se usa: ",
        "disk": "Carpeta en otro disco para las copias, vacío si no hay: ",
        "video": "Carpeta con las bases del grabador, vacío si no hay: ",
        "checking": "Revisando esta computadora",
        "unpacking": "Preparando la versión nueva",
        "saving": "Deteniendo los servicios y guardando los datos",
        "starting": "Iniciando y comprobando los servicios",
        "copying": "Haciendo y comprobando la primera copia",
        "recorder": "Iniciando y comprobando el grabador",
        "undoing": "La versión nueva no respondió. Volviendo a la anterior",
        "undone": "No cambió nada. La versión anterior está funcionando otra vez.",
        "removed": "Se quitaron los servicios. La configuración y los datos se conservaron.",
        "kept": "Los datos que escribió la versión fallida están en {path}",
        "done": "Instalado y respondiendo.",
        "copy_failed": "Instalado, pero falló la primera copia. Revisá las carpetas de copias.",
        "next": "Falta: poner una puerta de enlace HTTPS delante de 127.0.0.1:8765 y abrir la administración. El código de alta está en {path}. Guardá una copia de esa carpeta fuera de esta computadora.",
        "same_disk": "Las copias quedan solo en esta computadora. Agregá otro disco.",
    },
}


class InstallError(Exception):
    """A step that stops the installation with a readable reason."""


def run(*command: str | Path, check: bool = True, folder: Path | None = None) -> int:
    """Run one command and keep its output for the technician."""
    code = subprocess.run(
        [str(part) for part in command], check=False, cwd=folder
    ).returncode
    if check and code:
        raise InstallError(f"Command failed: {shlex.join(map(str, command))}")
    return code


def read_release(path: Path, expected: str) -> dict[str, bytes]:
    """Check the archive against its published digest before using anything."""
    data = path.read_bytes()
    if not secrets.compare_digest(hashlib.sha256(data).hexdigest(), expected.lower()):
        raise InstallError("The archive does not match --sha256")
    files = {}
    with zipfile.ZipFile(path) as archive:
        if sum(info.file_size for info in archive.infolist()) > MAX_BYTES:
            raise InstallError("Unexpected archive size")
        for info in archive.infolist():
            name = PurePosixPath(info.filename)
            if (
                info.is_dir()
                or name.is_absolute()
                or ".." in name.parts
                or "\\" in info.filename
                or info.external_attr >> 28 == 0xA
            ):
                raise InstallError("Unexpected path in the archive")
            files[str(name)] = archive.read(info)
    if not re.fullmatch(rb"[0-9a-f]{40}\n?", files.get("REVISION", b"")):
        raise InstallError("The archive names no revision")
    return files


def unpack(files: dict[str, bytes], wheels: Path | None) -> Path:
    """Build a complete release beside the running one."""
    target = ROOT / "releases" / files["REVISION"].decode().strip()[:12]
    if (target / ".complete").exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        # Only an interrupted run of this program leaves an incomplete folder
        shutil.rmtree(target)
    for name, data in files.items():
        file = target / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    run(sys.executable, "-m", "venv", target / ".venv")
    source = ["--no-index", "--find-links", str(wheels)] if wheels else []
    run(
        *(target / ".venv/bin/python", "-m", "pip", "install", "--quiet"),
        *source,
        *("-r", target / "commercial/requirements.txt"),
    )
    (target / ".complete").touch()
    return target


def private_file(path: Path, text: str) -> None:
    """Create a file only root writes and only the service reads."""
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640),
        "w",
        encoding="utf-8",
    ) as file:
        file.write(text)
    shutil.chown(path, "root", "commerce")


def video_databases(folder: Path) -> list[Path]:
    """Find the recorder databases that hold events and incidents."""
    names = ("frigate.db", "security-alerts.db")
    found = [folder / name for name in names if (folder / name).is_file()]
    if not found or re.search(r"\s", str(folder)):
        raise InstallError("No recorder database in that folder")
    return found


def configure(
    origin: str, portal: str | None, disk: Path | None, video: Path | None
) -> None:
    """Write the first settings with new secrets. Existing ones never change."""
    copies: dict[str, object] = {"folder": str(DATA / "copies")}
    if disk:
        copies["copy_to"] = str(disk)
    if video:
        copies["video_folder"] = str(VIDEO_COPIES)
    shared: dict[str, object] = {
        "origin": origin,
        "database": str(DATABASE),
        "customers": True,
        "sales": True,
    }
    if portal:
        shared["portal_origin"] = portal
    private = {
        **shared,
        "secret": secrets.token_urlsafe(48),
        "setup_token": secrets.token_urlsafe(36),
        "backup": copies,
        "owner_summary": {"hour": 8},
    }
    if portal:
        customer = {**shared, "secret": secrets.token_urlsafe(48)}
        private_file(CONFIG / "portal.json", json.dumps(customer, indent=2) + "\n")
    if video:
        words = [f"--sqlite {file}" for file in video_databases(video)]
        words.append(f"--to {VIDEO_COPIES}")
        if disk:
            words.append(f"--copy-to {disk}")
        private_file(
            CONFIG / "video-backup.env", f'VIDEO_BACKUP_ARGS="{" ".join(words)}"\n'
        )
    if disk:
        extra = UNITS / "commercial-backup.service.d"
        extra.mkdir(exist_ok=True)
        # The dash lets the job start and report the disk as missing
        (extra / "disk.conf").write_text(
            f"[Service]\nReadWritePaths=-{disk}\n", encoding="utf-8"
        )
    # Written last, because its presence means that this step finished
    private_file(CONFIG / "private.json", json.dumps(private, indent=2) + "\n")


def schema() -> int | None:
    """Read the data version without changing the file."""
    if not DATABASE.exists():
        return None
    with closing(sqlite3.connect(f"{DATABASE.as_uri()}?mode=ro", uri=True)) as conn:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


def answers(port: int, origin: str, path: str) -> bool:
    """Ask one local service for a page the way the gateway would."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path, headers={"Host": urlsplit(origin).netloc})
        return conn.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def start(units: list[str]) -> None:
    """Start what is configured and require an answer from each page."""
    settings = json.loads((CONFIG / "private.json").read_text(encoding="utf-8"))
    checks = [("commercial.service", 8765, settings["origin"], "/api/v1/status")]
    if settings.get("portal_origin") and (CONFIG / "portal.json").exists():
        checks.append(
            ("commercial-portal.service", 8766, settings["portal_origin"], "/")
        )
    for unit, port, origin, path in checks:
        run("systemctl", "enable", "--quiet", unit)
        run("systemctl", "restart", unit)
        deadline = time.monotonic() + 60
        while not answers(port, origin, path):
            if time.monotonic() > deadline:
                raise InstallError(f"{unit} did not answer")
            time.sleep(1)
    extra = []
    if settings.get("callback_origin"):
        extra.append("commercial-callbacks.service")
    if settings.get("backup"):
        extra.append("commercial-backup.timer")
    if (CONFIG / "video-backup.env").exists():
        extra.append("video-backup.timer")
    for unit in extra:
        if unit in units:
            run("systemctl", "enable", "--quiet", unit)
            run("systemctl", "restart", unit)
    # A service that stops right after its first answer is not working
    time.sleep(3)
    for unit, *_ in checks:
        run("systemctl", "is-active", "--quiet", unit)


def switch(release: Path) -> None:
    """Point to another release in one step."""
    partial = ROOT / "current.new"
    partial.unlink(missing_ok=True)
    partial.symlink_to(release)
    partial.replace(CURRENT)


def stop() -> None:
    """Stop everything that writes, including a copy in progress."""
    for unit in (*TIMERS, *SERVICES, *JOBS):
        run("systemctl", "stop", "--quiet", unit, check=False)


def update(release: Path, texts: dict[str, str]) -> bool:
    """Replace the running release, or put everything back when it fails."""
    units = sorted(
        file
        for file in (release / "commercial/deployment").iterdir()
        if file.suffix in (".service", ".timer")
    )
    before = {
        file.name: (UNITS / file.name).read_bytes()
        if (UNITS / file.name).exists()
        else None
        for file in units
    }
    previous = CURRENT.resolve() if CURRENT.exists() else None
    replaced = previous is not None or before["commercial.service"] is not None
    print("·", texts["saving"], flush=True)
    stop()
    version = schema()
    saved: Path | None = None
    try:
        if version is not None:
            folder = DATA / "updates" / time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            run(
                *(release / ".venv/bin/python", "-B", "-m", "commercial.backup"),
                *("--sqlite", DATABASE, "--to", folder),
                folder=release,
            )
            (saved,) = folder.glob("store-*.db")
        print("·", texts["starting"], flush=True)
        for file in units:
            shutil.copyfile(file, UNITS / file.name)
        switch(release)
        run("systemctl", "daemon-reload")
        start([file.name for file in units])
        return True
    except (InstallError, OSError, ValueError, KeyError) as exc:
        print(exc, file=sys.stderr)
    print("·", texts["undoing"], flush=True)
    stop()
    if saved and schema() != version:
        # The previous release cannot read the new version, so its data returns
        failed = saved.parent / "failed"
        failed.mkdir(mode=0o700)
        for suffix in ("", "-wal", "-shm"):
            file = DATABASE.with_name(DATABASE.name + suffix)
            if file.exists():
                file.replace(failed / file.name)
        shutil.copyfile(saved, DATABASE)
        DATABASE.chmod(0o600)
        shutil.chown(DATABASE, "commerce", "commerce")
        print(texts["kept"].format(path=failed))
    for name, data in before.items():
        if data is None:
            run("systemctl", "disable", "--quiet", name, check=False)
            (UNITS / name).unlink(missing_ok=True)
        else:
            (UNITS / name).write_bytes(data)
    if previous:
        switch(previous)
    else:
        CURRENT.unlink(missing_ok=True)
    run("systemctl", "daemon-reload")
    if replaced:
        start([name for name, data in before.items() if data is not None])
    print(texts["undone" if replaced else "removed"])
    return False


def ask(args: argparse.Namespace, texts: dict[str, str]) -> None:
    """Complete missing answers on a terminal and check all of them."""
    if sys.stdin.isatty() and args.origin is None:
        args.origin = input(texts["origin"]).strip()
        args.portal_origin = input(texts["portal"]).strip() or None
        args.copy_to = Path(p) if (p := input(texts["disk"]).strip()) else None
        args.video_config = Path(p) if (p := input(texts["video"]).strip()) else None
    for origin in (args.origin, args.portal_origin):
        if origin is not None and not _ORIGIN.fullmatch(origin):
            raise InstallError("Use an HTTPS address without a path")
    if args.origin is None:
        raise InstallError("Give --origin")
    if (
        args.portal_origin
        and urlsplit(args.portal_origin).hostname == urlsplit(args.origin).hostname
    ):
        raise InstallError("The portal needs its own host name")
    if args.copy_to:
        folder = args.copy_to
        if (
            not folder.is_absolute()
            or not folder.is_dir()
            or re.search(r"[\s%$\"'\\]", str(folder))
        ):
            raise InstallError("The folder on the other disk does not exist")
        if folder.stat().st_dev == DATA.parent.stat().st_dev:
            raise InstallError("That folder is on the same disk")
    if args.video_config:
        video_databases(args.video_config)


def main() -> None:
    """Install, update or start the recorder that shares this computer."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("--sha256", required=True, help="digest printed by package.py")
    parser.add_argument("--origin")
    parser.add_argument("--portal-origin")
    parser.add_argument("--copy-to", type=Path, help="folder on another disk")
    parser.add_argument("--video-config", type=Path, help="recorder database folder")
    parser.add_argument("--video-compose", type=Path, help="recorder compose file")
    parser.add_argument("--wheels", type=Path, help="install packages without Internet")
    parser.add_argument("--language", choices=sorted(TEXTS))
    args = parser.parse_args()
    language = args.language or (
        "es" if (locale.getlocale()[0] or "").startswith("es") else "en"
    )
    texts = TEXTS[language]
    try:
        print("·", texts["checking"], flush=True)
        if sys.version_info < (3, 11):  # noqa: UP036
            raise InstallError("Python 3.11 or later required")
        if (
            sys.platform != "linux"
            or not Path("/run/systemd/system").is_dir()
            or os.geteuid() != 0
        ):
            raise InstallError("Run as root on Linux with systemd")
        files = read_release(args.release, args.sha256)
        first = not (CONFIG / "private.json").exists()
        if first:
            ask(args, texts)
        if shutil.disk_usage(ROOT.parent).free < 1024**3:
            raise InstallError("Less than 1 GiB free")
        if run("id", "--user", "commerce", check=False):
            run(
                *("useradd", "--system", "--user-group", "--no-create-home"),
                *("--home-dir", DATA, "--shell", "/usr/sbin/nologin", "commerce"),
            )
        CONFIG.mkdir(mode=0o750, exist_ok=True)
        shutil.chown(CONFIG, "root", "commerce")
        DATA.mkdir(mode=0o700, exist_ok=True)
        shutil.chown(DATA, "commerce", "commerce")
        print("·", texts["unpacking"], flush=True)
        os.umask(0o022)
        release = unpack(files, args.wheels)
        if first:
            configure(args.origin, args.portal_origin, args.copy_to, args.video_config)
        if not update(release, texts):
            raise SystemExit(1)
        settings = json.loads((CONFIG / "private.json").read_text(encoding="utf-8"))
        good = True
        if settings.get("backup"):
            print("·", texts["copying"], flush=True)
            jobs = ["commercial-backup.service"]
            if (CONFIG / "video-backup.env").exists():
                jobs.append("video-backup.service")
            for job in jobs:
                good = run("systemctl", "start", job, check=False) == 0 and good
        if args.video_compose:
            print("·", texts["recorder"], flush=True)
            compose = ("docker", "compose", "-f", args.video_compose)
            run(*compose, "config", "--quiet")
            run(*compose, "up", "--detach", "--wait", "--wait-timeout", "420")
    except (InstallError, OSError, ValueError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"{exc}\n")
    print(texts["done" if good else "copy_failed"])
    if first:
        print(texts["next"].format(path=CONFIG))
        if not args.copy_to:
            print(texts["same_disk"])
    if not good:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
