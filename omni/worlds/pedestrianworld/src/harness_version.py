# the harness fingerprint and the batch lock
"""What code a call ran on, in one short hash, and a lock so a batch never mixes versions.

In plain words: if the code changes while a batch runs, its calls run on several versions and
nothing in a record would say which. Now every call writes ``record/harness.json`` (the fingerprint and its parts) before it starts, and a
batch runner sets ``PEDESTRIANWORLD_HARNESS_LOCK`` to the fingerprint it began with: a call whose code differs refuses to start.

The fingerprint covers what changes a call's behaviour:

- ``world_src``: the world's Python (``src/**/*.py``), the walker, the user simulator, the gate, the scorer;
- ``world_config``: ``config/world.yaml``, ``config/places.yaml`` and the prompts (``config/prompts/**``);
- ``page``: the built browser page (``web/dist``: its html, js and css; the bundle names carry content hashes);
- ``harness``: the shared harness (``harness/src/tau2/**/*.py``).

Task files are not in it: each task is pinned by its own frozen claims hash (``scripts/build_ped_claims.py``).
Usage: ``python -m pedestrianworld.harness_version`` (or ``python src/harness_version.py``) prints the fingerprint.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT.parents[1] / "harness" / "src" / "tau2"
LOCK_ENV = "PEDESTRIANWORLD_HARNESS_LOCK"


def _tree(files) -> str:
    h = hashlib.sha256()
    for f in sorted(set(files)):
        if f.is_file() and "__pycache__" not in f.parts:
            h.update(str(f.relative_to(ROOT.parents[1]) if ROOT.parents[1] in f.parents else f).encode())
            h.update(b"\0")
            h.update(f.read_bytes())
            h.update(b"\0")
    return h.hexdigest()[:12]


def parts(root: Path = ROOT) -> dict:
    cfg = root / "config"
    dist = root / "web" / "dist"
    return {
        "world_src": _tree((root / "src").rglob("*.py")),
        "world_config": _tree([cfg / "world.yaml", cfg / "places.yaml", *(cfg / "prompts").rglob("*")] if (cfg / "prompts").is_dir()
                              else [cfg / "world.yaml", cfg / "places.yaml"]),
        "page": _tree([p for p in dist.rglob("*") if p.suffix in (".html", ".js", ".css")]) if dist.is_dir() else "none",
        "harness": _tree(HARNESS.rglob("*.py")) if HARNESS.is_dir() else "none",
    }


def fingerprint(root: Path = ROOT) -> tuple:
    p = parts(root)
    fp = hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()[:12]
    return fp, p


def check_lock(fp: str) -> str | None:
    """The refusal, when a batch lock is set and this code is not the code the batch began with."""
    want = os.environ.get(LOCK_ENV, "").strip()
    if want and want != fp:
        return (f"the harness changed since the batch began: locked {want}, now {fp}. Finish or stop the batch, then start a new one "
                f"on the new code ")
    return None


if __name__ == "__main__":
    fp, p = fingerprint()
    print(fp if "--short" in sys.argv else json.dumps({"fingerprint": fp, "parts": p}, indent=1))
