# world.yaml and its machine paths for the 3D build, readable without the harness (from.venv-map)
"""``load`` reads ``config/world.yaml``; ``path(key, cfg)`` is a machine path (``paths.<key>``) with its environment
override, as ``pedestrianworld.sim.paths.world_path`` does for the harness. The 3D build runs in ``.venv-map`` (numpy,
shapely), which has no harness, so it reads the file itself."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load() -> dict:
    return yaml.safe_load((ROOT / "config" / "world.yaml").read_text())


def path(key: str, cfg: Optional[dict] = None) -> Path:
    spec: dict[str, Any] = ((cfg or load()).get("paths") or {}).get(key) or {}
    value = os.environ.get(spec.get("env") or "", "").strip() or str(spec.get("path") or "").strip()
    if not value:
        raise KeyError(f"paths.{key} names nothing in config/world.yaml")
    p = Path(value).expanduser()
    return p if p.is_absolute() else ROOT / p
