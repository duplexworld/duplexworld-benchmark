# the universal viewer's world readers, keyed by world, and the world of a call folder
"""One small reader per world turns that world's record files into the viewer's call record (``tau2.viewer``). No
world changes its record format for the viewer; a new world adds a reader here."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

WORLDS = ("computeruseworld", "homeworld", "pedestrianworld")


def detect(call_dir: Path) -> Optional[str]:
    """The world of a call folder: a world's name in its path, else what its record holds."""
    for parts in (Path(call_dir).resolve().parts, Path(call_dir).parts):  # the real folder first, then the link
        for w in WORLDS:
            if any(w in p.lower() for p in parts):
                return w
    rec = Path(call_dir) / "record"
    if any(rec.glob("artifacts/*/sim_*/calc")) or Path(call_dir).name == "calc":
        return "computeruseworld"
    if (rec / "walk.json").is_file() or (rec / "stages.json").is_file():
        return "homeworld"
    return None


def reader(world: str) -> Callable[[Path], dict]:
    if world == "computeruseworld":
        from tau2.viewer.readers.computeruseworld import read
    elif world == "homeworld":
        from tau2.viewer.readers.homeworld import read
    elif world == "pedestrianworld":
        from tau2.viewer.readers.pedestrianworld import read
    else:
        raise ValueError("no viewer reader for world %r (known: %s)" % (world, ", ".join(WORLDS)))
    return read
