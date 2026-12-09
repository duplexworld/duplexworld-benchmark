# read config/world.yaml and resolve its paths, each overridable by a CALIFORNIAWORLD_* variable
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "world.yaml"

_ENV = {
    "data_open": "CALIFORNIAWORLD_DATA_OPEN",
    "experiments": "CALIFORNIAWORLD_EXPERIMENTS",
    "map_out": "CALIFORNIAWORLD_MAP_OUT",
    "data_region": "CALIFORNIAWORLD_DATA_REGION",
    "region_work": "CALIFORNIAWORLD_REGION_WORK",
    "map_python": "CALIFORNIAWORLD_MAP_PYTHON",
    "releases": "CALIFORNIAWORLD_RELEASES",
    "chrome": "CALIFORNIAWORLD_CHROME",
    "release_copy": "CALIFORNIAWORLD_RELEASE_COPY",
    "city3d_work": "CALIFORNIAWORLD_CITY3D_WORK",
    "city3d_page": "CALIFORNIAWORLD_CITY3D_PAGE",
    "web": "CALIFORNIAWORLD_WEB",
    "chunks": "CALIFORNIAWORLD_CHUNKS",
}


def load() -> dict:
    with open(CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)


def world_name(cfg: dict | None = None) -> str:
    """(aligned with the harness: the world is drivingworld in duplex-world-omni) The world's own name, from
 ``config/world.yaml`` ``world.name``: the label of its calls, its spend lines and its records. The Python package
 keeps the name ``californiaworld`` and the overrides their ``CALIFORNIAWORLD_*`` names, so nothing that imports or
 sets them changes."""
    return str(((cfg or load()).get("world") or {}).get("name") or "californiaworld")


def path(name: str, cfg: dict | None = None) -> Path:
    """A configured path: the environment override if set, else the config value, relative to the repo root."""
    cfg = cfg or load()
    value = os.environ.get(_ENV[name]) or cfg["paths"][name]
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


def optional_path(name: str, cfg: dict | None = None) -> Path | None:
    """A configured path that may be left empty (then None), with its environment override."""
    cfg = cfg or load()
    return path(name, cfg) if os.environ.get(_ENV[name]) or cfg["paths"].get(name) else None


def view_port(cfg: dict | None = None) -> int:
    """The local viewer's port: CALIFORNIAWORLD_VIEW_PORT if set, else config viewer.port."""
    cfg = cfg or load()
    return int(os.environ.get("CALIFORNIAWORLD_VIEW_PORT") or cfg["viewer"]["port"])
