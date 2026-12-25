"""Stage an unsigned commercial rehearsal archive from a trusted clean build."""

import argparse
import hashlib
import io
import re
import subprocess
import zipfile
from pathlib import Path, PurePosixPath


def _check_assets(files: dict[str, bytes], folder: str) -> None:
    """Walk the flat Vite output, including lazy imports and CSS font URLs."""
    prefix = folder + "/assets/"
    html = files[folder + "/index.html"].decode()
    pending = re.findall(r'(?:src|href)="/assets/([\w.-]+)"', html)
    if not pending:
        raise ValueError("Missing entry assets")
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        if (
            folder == "commercial/web/portal/dist"
            and name == "sw.js"
            and f"{folder}/sw.js" in files
            and files[f"{folder}/sw.js"]
        ):
            seen.add(name)
            continue
        seen.add(name)
        path = prefix + name
        if path not in files or not files[path]:
            raise ValueError("Missing entry or lazy asset")
        if name.endswith((".js", ".css")):
            pending.extend(
                re.findall(r"[\w.-]+\.(?:js|css|woff2)\b", files[path].decode())
            )
    if any(k.startswith(prefix) and k[len(prefix) :] not in seen for k in files):
        raise ValueError("Unexpected unreferenced asset")


def collect(build: Path) -> dict[str, bytes]:
    """Read committed runtime files and both fresh Vite outputs."""
    root = Path(__file__).resolve().parents[2]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root).strip()
    tree = subprocess.check_output(
        [
            "git",
            "archive",
            "--format=zip",
            commit.decode(),
            "LICENSE",
            "commercial",
            "local_ai.py",
            "web/src/components/ui",
            "web/themes",
            "web/src/assets/fonts",
        ],
        cwd=root,
    )
    files = {"REVISION": commit + b"\n"}
    with zipfile.ZipFile(io.BytesIO(tree)) as source:
        notice = source.read("commercial/web/public/qr-license.txt")
        public = "commercial/web/portal/public/"
        portal_public = {
            name.removeprefix(public): source.read(name)
            for name in source.namelist()
            if name.startswith(public) and not name.endswith("/")
        }
        files["LICENSE"] = source.read("LICENSE")
        for name in source.namelist():
            path = PurePosixPath(name)
            if name.startswith(("commercial/web/", "web/")) and not name.endswith("/"):
                if (build / name).read_bytes() != source.read(name):
                    raise ValueError("Build inputs differ from the committed revision")
            if (
                (
                    path.parent.as_posix() in {"commercial", "commercial/insights"}
                    and path.suffix == ".py"
                    and not name.endswith("benchmark.py")
                )
                or (
                    path.parent.as_posix() == "commercial/migrations"
                    and path.suffix == ".sql"
                )
                or name
                in {
                    "local_ai.py",
                    "commercial/requirements.txt",
                    "commercial/deployment/install.py",
                }
                or (
                    path.parent.as_posix() == "commercial/deployment"
                    and path.suffix in {".service", ".timer"}
                )
            ):
                files[name] = source.read(name)
    for folder in ("commercial/web/dist", "commercial/web/portal/dist"):
        dist = build / folder
        if dist.is_symlink() or not dist.resolve().is_relative_to(build.resolve()):
            raise ValueError("Unexpected build link")
        for item in dist.rglob("*"):
            if item.is_symlink() or not item.resolve().is_relative_to(build.resolve()):
                raise ValueError("Unexpected build link")
            if item.is_dir():
                continue
            name = item.relative_to(dist).as_posix()
            allowed_root = (
                {"index.html", *portal_public}
                if folder == "commercial/web/portal/dist"
                else {"index.html", "qr-license.txt"}
            )
            if name not in allowed_root and not re.fullmatch(
                r"assets/[\w.-]+\.(js|css|woff2)", name
            ):
                raise ValueError("Unexpected build artifact")
            content = item.read_bytes()
            if name == "qr-license.txt" and content != notice:
                raise ValueError("Changed QR notice")
            if folder == "commercial/web/portal/dist" and content != portal_public.get(
                name, content
            ):
                raise ValueError("Changed portal public file")
            files[f"{folder}/{name}"] = content
        if f"{folder}/index.html" not in files:
            raise ValueError("Missing staff or portal build")
        _check_assets(files, folder)
    if "commercial/web/dist/qr-license.txt" not in files:
        raise ValueError("Missing QR notice")
    if any("commercial/web/portal/dist/" + name not in files for name in portal_public):
        raise ValueError("Missing portal public file")
    return files


def package(build: Path, output: Path) -> None:
    """Write sorted entries with fixed metadata and refuse overwrites."""
    files = collect(build)
    with zipfile.ZipFile(output, "x") as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    print(hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    package(args.build, args.output)
