# what stands in front of the user when a walk cannot go on, so the user says it as a person would
"""When the walker cannot walk on, the user used to say one line for every case, "I can't go any further this way."
In p3_e1 the user stood facing across E 45th Street: straight ahead was a building, and after "turn around" it was the
road with no crossing, and the agent never learned which. A person on the pavement would say what they see.

``what_is_ahead`` looks a few metres along the walker's heading on the frozen 2D map and answers one word:

- ``building``: a building wall is right in front;
- ``road``: the pavement ends at the kerb and the road is in front, with no crossing here;
- ``edge``: the walkable area ends here (the fence of ``config/world.yaml`` ``city3d.zones.walkable``; no task route
 goes there, see ``scripts/check_route_scope.py``);
- ``kerb``: a crossing starts right in front (fw_e3: the walk ended at a corner's kerb and the user said "I can't go
 any further this way"); the user says the corner line, as at any corner stop;
- ``end``: none of these (the old line stays).

The line names no street, no compass word and no turn: only what the user sees, as in the video the agent gets.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

import yaml

ROOT = Path(__file__).resolve().parents[2]

LINES = {
    "building": "There's a building right in front of me, I can't walk this way.",
    "road": "I'm at the edge of the pavement, there's just road straight in front of me.",   # ped_e09: "and no crossing here" was false with a crossing a few metres to the side, and the agent believed it
    "edge": "The pavement ends here, I can't go any further this way.",
    "kerb": "Okay, I'm at the corner.",
}
PROBE_M = (1.5, 3.0, 5.0)
FACADE_M = 20.0   # a building wall this near straight ahead, with nothing walkable before it on the walk graph, is "a building in front" (p3_e1: 16.5 m)

_fence: Optional[list] = None


def walkable_fence() -> list:
    """The walkable fence in plan metres (as scripts/validate_task_zone.py reads the task zone)."""
    global _fence
    if _fence is None:
        from pedestrianworld.city3d.zones import zones

        cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
        release = cfg["city3d"]["release"]
        frame = json.loads((ROOT / "releases" / release / "manifest.json").read_text())["map"]["frame"]
        _fence = [tuple(p) for p in zones(cfg, frame)["walkable"]["xz"]]
    return _fence


def inside_convex(pt: tuple, poly: list) -> bool:
    sides = [(bx - ax) * (pt[1] - az) - (bz - az) * (pt[0] - ax) for (ax, az), (bx, bz) in zip(poly, poly[1:] + poly[:1])]
    return all(s >= -1e-9 for s in sides) or all(s <= 1e-9 for s in sides)


def in_ring(x: float, z: float, ring: list) -> bool:
    hit = False
    for (ax, az), (bx, bz) in zip(ring, ring[1:] + ring[:1]):
        if (az > z) != (bz > z) and x < ax + (z - az) * (bx - ax) / ((bz - az) or 1e-12):
            hit = not hit
    return hit


def _near(ring: list, x: float, z: float, r: float = 12.0) -> bool:
    return any(abs(q[0] - x) < 80 and abs(q[1] - z) < 80 for q in ring[:: max(1, len(ring) // 8)]) and \
        min(q[0] for q in ring) - r <= x <= max(q[0] for q in ring) + r and min(q[1] for q in ring) - r <= z <= max(q[1] for q in ring) + r


def what_is_ahead(citymap: Any, x: float, z: float, heading_deg: float) -> str:
    """One of building, road, edge, end (see the module's words). Never raises: a failure answers ``end``."""
    try:
        dx, dz = math.sin(math.radians(heading_deg)), -math.cos(math.radians(heading_deg))
        fence = walkable_fence()
        feet = [r for r in citymap.feet if _near(r, x, z)]
        roads = [r for k in ("road",) for r in citymap.areas.get(k, []) if _near(r, x, z)]
        walk = [r for k in ("pavement", "crossing", "plaza", "pedestrian_plaza", "median", "park") for r in citymap.areas.get(k, []) if _near(r, x, z)]
        cross = [r for r in citymap.areas.get("crossing", []) if _near(r, x, z)]
        for d in PROBE_M:
            px, pz = x + d * dx, z + d * dz
            if not inside_convex((px, pz), fence):
                return "edge"
            if any(in_ring(px, pz, r) for r in feet):
                return "building"
            if any(in_ring(px, pz, r) for r in cross):
                return "kerb"
            if any(in_ring(px, pz, r) for r in walk):
                continue
            if any(in_ring(px, pz, r) for r in roads):
                return "road"
        hit = citymap.facade_hit(x, z, heading_deg, max_m=FACADE_M)   # a wall a few metres on, across the pavement
        if hit is not None:
            return "building"
        return "end"
    except Exception:  # noqa: BLE001 - a line must never stop the call
        return "end"


def line_for(citymap: Any, where: dict, fallback: str) -> tuple:
    """(the user's line, the word) for a walk that could not go on from ``where`` ({x, z, heading})."""
    k = what_is_ahead(citymap, float(where["x"]), float(where["z"]), float(where.get("heading") or 0.0))
    return LINES.get(k, fallback), k
