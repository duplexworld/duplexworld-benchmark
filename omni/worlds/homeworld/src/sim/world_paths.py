# HomeWorld's machine paths, read from config/world.yaml `paths`, each overridden by its environment variable
"""Machine paths (the AI2-THOR interpreter, its home, key files, the spend ledger, ffmpeg, the demo folder).

Imported by the harness process (``homeworld.sim.world_paths``) and, as a top-level module, by the AI2-THOR sidecar
and the probes, which run in the homeworld env (Python 3.10): so it needs only PyYAML.
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

WORLD_ROOT = Path(__file__).resolve().parents[2]


def _paths() -> dict:
    cfg = yaml.safe_load((WORLD_ROOT / "config" / "world.yaml").read_text(encoding="utf-8")) or {}
    return cfg.get("paths") or {}


def machine_path(key: str) -> Path:
    """The path named ``key``: its environment variable when set, else ``config/world.yaml`` (a relative path is taken
 from the world folder)."""
    entry = _paths().get(key)
    if not isinstance(entry, dict) or "path" not in entry:
        raise KeyError(f"config/world.yaml has no paths.{key}")
    raw = os.environ.get(entry.get("env") or "") or str(entry["path"])
    p = Path(os.path.expanduser(raw))
    return p if p.is_absolute() else WORLD_ROOT / p


def env_name(key: str) -> str:
    """The environment variable that overrides ``paths.<key>``."""
    return str((_paths().get(key) or {}).get("env") or "")
