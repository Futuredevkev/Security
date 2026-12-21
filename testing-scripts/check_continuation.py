"""Compare versioned continuation texts with the received Git blobs."""

import hashlib
import json
import subprocess
from pathlib import Path

BASE = "afcf975831b908f751139e9c645688f7bb093195"
PACK = "docs/commercial-platform/continuation-pack"
ROOT = Path(__file__).resolve().parents[1]


def blob(revision: str, name: str) -> bytes:
    """Read original object bytes without checkout or archive filters."""
    return subprocess.check_output(
        ["git", "cat-file", "blob", f"{revision}:{PACK}/{name}"], cwd=ROOT
    )


def main() -> int:
    """Check the committed manifest and distinguish representation changes."""
    name = "integridad.json"
    manifest = blob(BASE, name)
    if blob("HEAD", name) != manifest:
        raise SystemExit("Original manifest changed")
    failed = False
    for name, original in json.loads(manifest).items():
        baseline = blob(BASE, name)
        current = blob("HEAD", name)
        digest = hashlib.sha256(current).hexdigest()
        state = "identical"
        if current != baseline:
            failed = True
            state = "changed since receipt"
        elif digest != original:
            state = "received Git representation differs from transfer digest"
        print(name, digest, state)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
