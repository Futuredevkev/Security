"""Stage an unsigned commercial rehearsal archive from a trusted clean build."""

import argparse
import hashlib
import io
import re
import subprocess
import zipfile
from pathlib import Path, PurePosixPath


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
                    "commercial/deployment/commercial.service",
                }
            ):
                files[name] = source.read(name)
    for folder in ("commercial/web/dist", "commercial/web/portal/dist"):
        dist = build / folder
        for item in dist.rglob("*"):
            if item.is_symlink() or not item.resolve().is_relative_to(build.resolve()):
                raise ValueError("Unexpected build link")
            if item.is_dir():
                continue
            name = item.relative_to(dist).as_posix()
            if name not in {"index.html", "qr-license.txt"} and not re.fullmatch(
                r"assets/[\w.-]+\.(js|css|woff2)", name
            ):
                raise ValueError("Unexpected build artifact")
            files[f"{folder}/{name}"] = item.read_bytes()
        if f"{folder}/index.html" not in files:
            raise ValueError("Missing staff or portal build")
        html = files[f"{folder}/index.html"].decode()
        assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)
        if not assets or any(folder + asset not in files for asset in assets):
            raise ValueError("Missing entry assets")
    if "commercial/web/dist/qr-license.txt" not in files:
        raise ValueError("Missing QR notice")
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
