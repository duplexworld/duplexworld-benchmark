# every task's oracle route stays inside the covered map, and each stage's dead-end exposure as a difficulty
"""Usage: ``python scripts/check_route_scope.py [task files...] [--json out.json] [--md out.md]`` (harness Python).

**In plain words.** The map's covered part is a fence (``city3d.zones.walkable``); past it the pavement simply ends.
Every route a task expects must lie inside it, well clear of it, and every task's places inside the task zone. This
script walks each task's oracle route (``scripts/oracle_route.py``) and reports, per stage:

- ``inside``: every point of the route is inside the walkable fence (must be yes);
- ``fence_m``: the closest the route comes to the fence. A route within one short block (``EDGE_EXPOSED_M``) of it is
 *edge-exposed*: one wrong turn walks the user to a dead end, where they say "I can't go any further, let's try to
 go the other way" (src/call/ahead.py). That is a difficulty of its own, like a start facing away;
- ``in_task_zone``: every route point is inside the task zone (a Hard task: the Hard zone, option A) widened by ``TASK_ZONE_SLACK_M`` (the boundary avenues'
 far pavements);
- ``start_ahead``: what stands in front of the user where the stage starts, facing the way they face then: a building
 or the road (no walk straight on: the agent must read the facing) or open pavement.

Exit 1 when a route leaves the fence or the widened task zone.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

EDGE_EXPOSED_M = 90.0      # about one short (street-to-street) block
TASK_ZONE_SLACK_M = 25.0


def seg_dist(p, a, b) -> float:
    vx, vz = b[0] - a[0], b[1] - a[1]
    L2 = vx * vx + vz * vz or 1e-9
    s = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vz) / L2))
    return math.hypot(p[0] - a[0] - s * vx, p[1] - a[1] - s * vz)


def poly_dist(p, poly) -> float:
    return min(seg_dist(p, a, b) for a, b in zip(poly, poly[1:] + poly[:1]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tasks", nargs="*")
    ap.add_argument("--json")
    ap.add_argument("--md")
    a = ap.parse_args()
    from tau2.worlds import activate, load_world

    activate(load_world(ROOT))
    from oracle_route import Walk, heading_deg, oracle
    from validate_task_zone import hard_zone, inside as inside_convex, task_zone
    from pedestrianworld.call import ahead as AH
    from pedestrianworld.call.hudframe import BOX
    from pedestrianworld.hud.geo import CityMap

    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
    city = CityMap(ROOT / "releases" / cfg["city3d"]["release"] / "midtown.geojson", BOX)
    fence = AH.walkable_fence()
    tz, _frame = task_zone()
    hz = hard_zone()[0]   # option A: a Hard task's route is judged against the Hard zone
    files = [Path(f) for f in a.tasks] or sorted((ROOT / "config" / "scenarios").glob("ped_*.yaml"))
    walk = Walk()
    rows, bad = [], 0
    for f in files:
        task = yaml.safe_load(f.read_text())
        if task.get("format") != "ped" or not task.get("stages"):
            continue
        try:
            o = oracle(task, walk)
        except Exception as e:  # noqa: BLE001
            rows.append({"task": task["id"], "error": f"{type(e).__name__}: {e}"})
            bad += 1
            continue
        facing = heading_deg(task["start"]["facing"])
        for leg in o["legs"]:
            pts = [tuple(p) for p in leg["polyline"]]
            inside = all(inside_convex(p, fence) for p in pts)
            fence_m = min(poly_dist(p, fence) for p in pts)
            zone_poly = hz if task.get("level") in ("Hard", "Medium") else tz   # option A; Medium may use the Hard zone
            tz_ok = all(inside_convex(p, zone_poly) or poly_dist(p, zone_poly) <= TASK_ZONE_SLACK_M for p in pts)
            start_ahead = {"end": "open pavement"}.get(k := AH.what_is_ahead(city, pts[0][0], pts[0][1], facing), k) if pts else "?"
            row = {"task": task["id"], "stage": leg["stage"], "to": leg["to"], "metres": leg["metres"], "inside": inside,
                   "fence_m": round(fence_m, 1), "edge_exposed": fence_m < EDGE_EXPOSED_M, "in_task_zone": tz_ok,
                   "start_ahead": start_ahead, "orient": leg.get("orient")}
            rows.append(row)
            bad += (not inside) + (not tz_ok)
            # the next stage starts facing the way this one walked in (oracle_route's own rule)
            if len(pts) >= 2:
                facing = math.degrees(math.atan2(pts[-1][0] - pts[-2][0], -(pts[-1][1] - pts[-2][1]))) % 360
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1))
    lines = ["| task | stage | to | m | inside fence | closest to fence (m) | edge-exposed | in task zone | in front at the start |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "error" in r:
            lines.append(f"| {r['task']} | ERROR {r['error']} | | | | | | | |")
            continue
        lines.append(f"| {r['task']} | {r['stage']} | {r['to']} | {r['metres']} | {'yes' if r['inside'] else 'NO'} | {r['fence_m']} | "
                     f"{'yes' if r['edge_exposed'] else 'no'} | {'yes' if r['in_task_zone'] else 'NO'} | {r['start_ahead']} |")
    text = "\n".join(lines)
    if a.md:
        Path(a.md).write_text(text + "\n")
    print(text)
    print(f"\n{len(rows)} stages, {bad} failures")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
