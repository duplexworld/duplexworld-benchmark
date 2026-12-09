# one task's walk map data (web/walkmap/README.md): the start, the stops with their doors, the oracle legs, roadblocks, cues and the user's lines, as one JSON
"""Usage: ``.venv-map/bin/python web/walkmap/tools/build_task.py <task.yaml> [--out web/walkmap/data/task_<id>.json]``

**In plain words.** A task file says where the user starts, which three doors they want and in what order. This
script asks the world's own sat-nav (``scripts/oracle_route.py``, read-only, on the built walk graph) how a sensible
person would walk each leg, and writes the start, the stops, the legs as lines and what the user says along the way
into one small JSON, so the walk map can play the task before anyone runs it. Like a dry run of a guided tour with
the route already pencilled on the map.

Offline: reads the task, ``config/places.yaml`` (through the task), the built city and the walk map's base. Any
Python with numpy and pyyaml (``.venv-map``).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
WORLD = HERE.parents[2]
sys.path.insert(0, str(WORLD / "scripts"))
import oracle_route  # noqa: E402  (the world's own oracle, read-only)

BASE = HERE.parent / "data" / "base.json"


def r1(v) -> float:
    return round(float(v), 1)


def street_dir(base: dict, name: str, at) -> list:
    """The unit direction of the named street's centre line nearest to ``at`` (plan x, z)."""
    best = None
    for s in base["streets"]:
        if s["n"] != name:
            continue
        p = s["p"]
        for i in range(0, len(p) - 2, 2):
            ax, az, bx, bz = p[i], p[i + 1], p[i + 2], p[i + 3]
            dx, dz = bx - ax, bz - az
            L2 = dx * dx + dz * dz or 1.0
            t = max(0.0, min(1.0, ((at[0] - ax) * dx + (at[1] - az) * dz) / L2))
            d = math.dist(at, (ax + t * dx, az + t * dz))
            if best is None or d < best[0]:
                L = math.sqrt(L2)
                best = (d, [round(dx / L, 4), round(dz / L, 4)])
    return best[1] if best else [1.0, 0.0]


def task_payload(task_path: Path) -> dict:
    task = yaml.safe_load(Path(task_path).read_text())
    base = json.loads(BASE.read_text()) if BASE.exists() else {"streets": []}
    orc = oracle_route.oracle(task)
    places = {p["id"]: p for p in task["places"]}
    stages = task.get("stages") or []
    stops = []
    for n, st in enumerate(stages, 1):
        p = places[st["stop"]]
        normal = None
        for q in base.get("places", []):
            if q["id"] == p.get("ref"):
                normal = q.get("normal")
        stops.append({"n": n, "stage": st["id"], "id": p["id"], "name": p["name"], "kind": p["kind"].split(" ")[0],
                      "address": p.get("address"), "side": p.get("side"), "frontage": p.get("frontage"),
                      "door": [r1(c) for c in p["door"]["xz"]], "stand": [r1(c) for c in p["stand"]["xz"]],
                      "building": p.get("building"),
                      "normal": normal, "limit_s": st.get("limit_s"), "request": st.get("request"),
                      "stage_name": st.get("name")})
    legs = []
    for L in orc["legs"]:
        legs.append({"stage": L["stage"], "to": L["to"], "metres": L["metres"], "n_turns": L["n_turns"],
                     "turns": L.get("turns"), "crossings": L.get("crossings"), "steps": L.get("steps"),
                     "orient": L.get("orient"), "limit_s": L.get("limit_s"),
                     "poly": [c for xz in L["polyline"] for c in xz],
                     "roadblock_seen_at": L.get("roadblock_seen_at")})
    roadblocks = []
    for r in task.get("roadblocks") or []:
        at = r.get("_closed_xz") or r["at"].get("xz")
        roadblocks.append({"id": r["id"], "stage": r["stage"], "what": r.get("what"), "street": r.get("street"),
                           "side": r.get("side"), "at": [r1(c) for c in at], "length_m": r.get("length_m", 20),
                           "dir": street_dir(base, r.get("street"), at)})
    cues = []
    for c in task.get("cues") or []:
        cues.append({"id": c["id"], "type": c.get("type"), "stage": c.get("stage"), "says": c.get("says"),
                     "body": c.get("body"), "title": c.get("title"), "app": c.get("app"),
                     "delay_s": c.get("delay_s"), "user_says": c.get("user_says"), "at": c.get("at"),
                     "show_s": c.get("show_s"), "oracle_say": c.get("oracle_say"),
                     "oracle": c.get("oracle") if isinstance(c.get("oracle"), list) else None})
    st = task["start"]
    at_stop = task.get("at_stop") or {}
    return {
        "kind": "task", "v": 1, "id": task["id"], "title": task.get("title"), "level": task.get("level"),
        "card": task.get("card"),
        "start": {"xz": [r1(c) for c in st["xz"]], "heading": oracle_route.heading_deg(st["facing"]),
                  "on": st.get("on"), "facing": st.get("facing")},
        "stops": stops, "legs": legs, "roadblocks": roadblocks, "cues": cues,
        "lines": {"opening": task.get("opening"), "thanks": at_stop.get("thanks")},
        "pace_mps": round(oracle_route.world_pace(), 3),
        "total": orc.get("total"),
        "source": {"task": str(Path(task_path).relative_to(WORLD)) if str(task_path).startswith(str(WORLD)) else str(task_path),
                   "oracle": "scripts/oracle_route.py on web/public/real (the built walk graph)"},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("--out")
    a = ap.parse_args()
    data = task_payload(Path(a.task).resolve())
    out = Path(a.out) if a.out else HERE.parent / "data" / f"task_{data['id']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    print(f"wrote {out}: {len(data['legs'])} legs, {sum(l['metres'] for l in data['legs']):.0f} m, "
          f"{len(data['roadblocks'])} roadblocks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
