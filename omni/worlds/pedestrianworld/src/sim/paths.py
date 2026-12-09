# the original Midtown world's machine paths from world.yaml, each with its environment override
"""The world's machine paths (config/world.yaml paths), each overridable by its environment variable."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Optional


def world_path(world: Any, key: str) -> Optional[Path]:
    """paths.<key>: the environment variable when set, else the configured path (relative to the world folder);
 None when neither names anything."""
    spec = (world.section("paths") or {}).get(key) or {}
    value = os.environ.get(spec.get("env") or "", "").strip() or str(spec.get("path") or "").strip()
    if not value:
        return None
    p = Path(value).expanduser()
    return p if p.is_absolute() else world.path(value)


def node_binary(world: Any) -> Optional[str]:
    """Node for the sidecar: paths.node, else the node on PATH."""
    configured = world_path(world, "node")
    return str(configured) if configured else shutil.which("node")


def web_ready(web: Path) -> list[str]:
    """What the city still needs before it can run (empty when it is ready)."""
    missing = []
    if not (web / "node_modules" / "@playwright" / "test").is_dir():
        missing.append("web/node_modules (npm ci)")
    if not (web / "dist" / "index.html").is_file():
        missing.append("web/dist (npx vite build)")
    return missing


def dist_stale(web: Path, world_yaml: Optional[Path] = None) -> list[str]:
    """ Why
 the built page is out of date (empty when it is current): its real/index.json differs from public's, or it was
 built before public/real/index.json or before config/world.yaml last changed (the walking speed and the crowd
 rules are built into the page). Rebuild with ``npx vite build`` in web/."""
    out = []
    built, pub = web / "dist" / "real" / "index.json", web / "public" / "real" / "index.json"
    page = web / "dist" / "index.html"
    if not built.is_file() or not page.is_file():
        return ["web/dist is not built (npx vite build)"]
    t = min(page.stat().st_mtime, built.stat().st_mtime)
    if pub.is_file():
        if built.read_bytes() != pub.read_bytes():
            out.append("web/dist/real/index.json differs from web/public/real/index.json")
        elif pub.stat().st_mtime > t + 1.0:
            out.append("web/dist was built before web/public/real/index.json last changed")
    if world_yaml is not None and world_yaml.is_file() and world_yaml.stat().st_mtime > t + 1.0:
        out.append("web/dist was built before config/world.yaml last changed (its settings, the walking speed among them)")
    return out

