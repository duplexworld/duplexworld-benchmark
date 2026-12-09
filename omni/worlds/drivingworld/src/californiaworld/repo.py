# what the build and the release share: the code a map depends on, git in this repository, sha256
"""One place for what scripts/build_map.py, scripts/freeze_release.py and the fetch share, so they cannot drift."""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# what a build depends on: build_map.py records whether it had changes not yet committed, and freeze_release.py
# refuses to freeze a map when any of it changed since the map was built
CODE = ("src", "scripts", "tools", "config", "data/open")


def git(*args: str) -> str:
    """Run git in this repository and return its output, stripped."""
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def sha256(path: Path) -> str:
    """A file's sha256, read in 4 MB pieces."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()
