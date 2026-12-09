# the harness fingerprint and the batch lock: which code a California call ran on, in one short hash
"""What code a call ran on, in one short hash, and a lock so a paid batch never mixes versions.

In plain words: every call writes ``record/harness.json`` (the fingerprint, its parts, the task file's sha256) before it
starts, and a batch sets ``CALIFORNIAWORLD_HARNESS_LOCK`` to the fingerprint it began with: a call whose code differs
refuses to start, before any billed call is made.

The same idea is used by Pedestrian World.

The fingerprint covers what changes a call's behaviour, each part a hash of its files (their paths relative to the part's
folder and their bytes, so the same code in another folder gives the same fingerprint):

- ``world_src``: the world's Python (``src/**/*.py``) and the two entry scripts (``scripts/run_drive.py``,
 ``scripts/check_task.py``);
- ``world_config``: ``config/world.yaml``, the world's prompts (``prompts/**``) and its tools (``tools/*/*/tools.json``);
- ``page``: the built page the calls draw with (``index.html`` and ``assets/*`` in config ``paths.city3d_page``, or
 ``CALIFORNIAWORLD_CITY3D_PAGE``); its tiles and models are not in it (the chunk a call cuts is kept by its own hash);
- ``web_src``: the page's source (``web/src/**``, config ``paths.web`` or ``CALIFORNIAWORLD_WEB``);
- ``harness``: the shared harness's Python (``harness/src/tau2/**/*.py``);
- ``harness_prompts``: the shared harness's generic prompts and tools (``harness/prompts/**``, ``harness/tools/**``), which
 every call's prompts are composed from.

The harness is found as ``CALIFORNIAWORLD_HARNESS`` (its root folder) if set, else as ``harness/`` in one of the world's
parent folders (the world inside Duplex World-Omni's ``worlds/``), else where the installed ``tau2`` package lives (found,
not imported). Task files are not in the fingerprint: a call records its task file's own sha256 beside it.

Usage: ``python src/californiaworld/harness_version.py`` prints the fingerprint and its parts; ``--short`` the fingerprint.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

import yaml

ROOT = Path(__file__).resolve().parents[2]
LOCK_ENV = "CALIFORNIAWORLD_HARNESS_LOCK"
HARNESS_ENV = "CALIFORNIAWORLD_HARNESS"
ENTRY_SCRIPTS = ("scripts/run_drive.py", "scripts/check_task.py")


def _tree(base: Path, files) -> str:
    """A short hash of these files under ``base``: each one's path relative to base, then its bytes."""
    h = hashlib.sha256()
    for f in sorted(set(files)):
        if f.is_file() and "__pycache__" not in f.parts and "node_modules" not in f.parts:
            h.update(f.relative_to(base).as_posix().encode())
            h.update(b"\0")
            h.update(f.read_bytes())
            h.update(b"\0")
    return h.hexdigest()[:12]


def _configured(root: Path, key: str, env: str) -> Path:
    """A path from ``config/world.yaml`` ``paths``, with its environment override, relative to the world's root."""
    cfg = yaml.safe_load((root / "config" / "world.yaml").read_text(encoding="utf-8")) or {}
    p = Path(os.environ.get(env) or (cfg.get("paths") or {}).get(key) or key)
    return p if p.is_absolute() else root / p


def find_harness(root: Path = ROOT) -> Optional[Path]:
    """The shared harness's root folder (the one with ``src/tau2``), or None where there is none."""
    if os.environ.get(HARNESS_ENV):
        return Path(os.environ[HARNESS_ENV])
    for parent in root.resolve().parents:
        if (parent / "harness" / "src" / "tau2").is_dir():
            return parent / "harness"
    try:
        spec = importlib.util.find_spec("tau2")   # (a top-level package: found, its code not run)
    except (ImportError, ValueError):
        spec = None
    if spec and spec.origin:
        return Path(spec.origin).resolve().parents[2]
    return None


def parts(root: Path = ROOT, harness: Optional[Path] = None) -> dict:
    """Each part's short hash (see the module's docstring); ``none`` for a part that is not there."""
    root = Path(root)
    harness = harness if harness is not None else find_harness(root)
    page = _configured(root, "city3d_page", "CALIFORNIAWORLD_CITY3D_PAGE")
    web = _configured(root, "web", "CALIFORNIAWORLD_WEB")
    out = {
        "world_src": _tree(root, [*(root / "src").rglob("*.py"), *(root / s for s in ENTRY_SCRIPTS)]),
        "world_config": _tree(root, [root / "config" / "world.yaml", *(root / "prompts").rglob("*"),
                                     *(root / "tools").glob("*/*/tools.json")]),
        "page": _tree(page, [page / "index.html", *(page / "assets").glob("*")]) if (page / "index.html").is_file() else "none",
        "web_src": _tree(web, (web / "src").rglob("*")) if (web / "src").is_dir() else "none",
        "harness": "none",
        "harness_prompts": "none",
    }
    if harness is not None and (harness / "src" / "tau2").is_dir():
        out["harness"] = _tree(harness, (harness / "src" / "tau2").rglob("*.py"))
        out["harness_prompts"] = _tree(harness, [*(harness / "prompts").rglob("*"), *(harness / "tools").rglob("*")])
    return out


def fingerprint(root: Path = ROOT, harness: Optional[Path] = None) -> tuple:
    """(the fingerprint, its parts): a short hash of the parts."""
    p = parts(root, harness)
    return hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()[:12], p


def check_lock(fp: str) -> Optional[str]:
    """The refusal, when a batch lock is set and this code is not the code the batch began with; else None."""
    want = os.environ.get(LOCK_ENV, "").strip()
    if want and want != fp:
        return (f"the code changed since the batch was locked: {LOCK_ENV} is {want}, this code is {fp}. Finish or stop "
                f"the batch, then lock a new one on this code (scripts/harness_lock.py lock)")
    return None


def begin(task_file: Path, root: Path = ROOT) -> dict:
    """At a call's start, before its record is made: what goes into ``record/harness.json``. Refuses (SystemExit) when
 a batch lock is set and differs from this code's fingerprint, so a refused call makes no record and no billed call."""
    fp, p = fingerprint(root)
    refusal = check_lock(fp)
    if refusal:
        raise SystemExit(refusal)
    task_file = Path(task_file)
    return {"fingerprint": fp, "parts": p,
            "task": {"file": task_file.name, "sha256": hashlib.sha256(task_file.read_bytes()).hexdigest() if task_file.is_file() else None},
            "lock": os.environ.get(LOCK_ENV, "").strip() or None,
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


if __name__ == "__main__":
    _fp, _p = fingerprint()
    print(_fp if "--short" in sys.argv else json.dumps({"fingerprint": _fp, "parts": _p}, indent=1))
