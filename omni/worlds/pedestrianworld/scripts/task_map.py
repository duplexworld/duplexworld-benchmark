# every task keeps its map: a small picture of the planned route and the route itself as data, beside the task file
"""Usage: ``python scripts/task_map.py <task.yaml or id>...`` (harness Python, offline). For each task writes

- ``config/scenarios/maps/<id>.png``: the whole walk on the map (start, the three stops, each stage's planned route
 in its own colour, the closed pavements), about 700 px wide;
- ``config/scenarios/maps/<id>.route.json``: per stage the planned route's points (plan metres), its metres, turns,
 crossings, signals, the facing at its start, the time limit, the shortest possible metres and how many routes tie
 for it (within 2 m), and the task's totals (manoeuvres = turns + crossings + facing demands).

In plain words: the picture is what the route looks like; the json is the same route as numbers, so a metric (the
metres the user walked against the shortest) can be computed later without re-planning. Both come from
``scripts/oracle_route.py`` on the frozen walk graph, so they change only when the task or the map changes.
"""
from __future__ import annotations

import heapq
import json
import math
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
OUT = ROOT / "config" / "scenarios" / "maps"
TIE_M = 2.0


def shortest_and_ties(walk, src: int, dst: int) -> tuple:
    def dij(s):
        d = {s: 0.0}
        q = [(0.0, s)]
        while q:
            c, v = heapq.heappop(q)
            if c > d.get(v, math.inf):
                continue
            for w, k in walk.adj.get(v, ()):
                nc = c + walk.pieces[k][2]
                if nc < d.get(w, math.inf):
                    d[w] = nc
                    heapq.heappush(q, (nc, w))
        return d
    ds, dt = dij(src), dij(dst)
    best = ds.get(dst, math.inf)
    order = sorted((v for v in ds if ds[v] + dt.get(v, math.inf) <= best + TIE_M), key=lambda v: ds[v])
    n = {src: 1}
    for u in order:
        for w, k in walk.adj.get(u, ()):
            if ds[u] + walk.pieces[k][2] + dt.get(w, math.inf) <= best + TIE_M and ds.get(w, math.inf) > ds[u]:
                n[w] = n.get(w, 0) + n.get(u, 0)
    return best, n.get(dst, 0)


_GRID = None


def region_of(xz, walk) -> str:
    """ the map region of a point: an avenue band (Times Square west of 6th; 6th to 5th;
 5th to Madison; Madison to Park; Park to Lexington; Lexington to 3rd) by a street band (south 42nd to 45th, north 45th to 49th)."""
    global _GRID
    if _GRID is None:
        net = json.loads((ROOT / "web" / "public" / "real" / "network.json").read_text())
        up, ea = walk.up, walk.east
        avs, sts = {}, {}
        for n in net["nodes"]:
            for g in n.get("groups") or []:
                key, role = g.get("key"), g.get("role")
                if role == "avenue":
                    avs.setdefault(key, []).append(n["x"] * ea[0] + n["z"] * ea[1])
                elif role == "street":
                    sts.setdefault(key, []).append(n["x"] * up[0] + n["z"] * up[1])
        mean = lambda v: sum(v) / len(v)  # noqa: E731
        A = {k: mean(v) for k, v in avs.items()}
        S = {k: mean(v) for k, v in sts.items()}
        _GRID = (A, S, up, ea)
    A, S, up, ea = _GRID
    e_ = xz[0] * ea[0] + xz[1] * ea[1]
    u_ = xz[0] * up[0] + xz[1] * up[1]
    bands = [("Times Square", "Ave of the Americas"), ("6th to 5th", "5th Ave"), ("5th to Madison", "Madison Ave"), ("Madison to Park", "Park Ave"),
             ("Park to Lexington", "Lexington Ave"), ("Lexington to 3rd", "3rd Ave"), ("east of 3rd", None)]
    band = next((b for b, edge in bands if edge is None or (edge in A and e_ < A[edge])), "east of 3rd")
    half = "north (45th to 49th)" if "45th St" in S and u_ > S["45th St"] else "south (42nd to 45th)"
    return f"{band}, {half}"


def one(path: Path, walk) -> dict:
    import oracle_route as O
    from route_map import draw_route_map

    task = yaml.safe_load(path.read_text())
    o = O.oracle(task, walk)
    frame = walk.index["frame"]
    places = {p["id"]: p for p in task["places"]}
    OUT.mkdir(parents=True, exist_ok=True)
    draw_route_map(path, OUT / f"{task['id']}.png", width_in=6.0, dpi=115)
    cur = walk.snap(O.xz_of(task["start"], frame), kinds=("pave",))
    legs = []
    for st, leg in zip(task["stages"], o["legs"]):
        p = places[leg["to"]]
        door = walk.snap(O.xz_of(p["stand"], frame), p["frontage"])
        short_m, ties = shortest_and_ties(walk, cur["vertex"], door["vertex"])
        cur = door
        legs.append({"stage": st["id"], "to": p.get("name") or leg["to"], "metres": leg["metres"], "shortest_m": round(short_m, 1),
                     "tied_routes": ties, "turns": leg["n_turns"], "crossings": leg["n_crossings"], "signals": leg["signals"],
                     "start_facing": leg.get("orient"), "limit_s": leg["limit_s"], "roadblock_seen_at": leg.get("roadblock_seen_at"),
                     "polyline": leg["polyline"]})
    facing = sum(1 for l in legs if l["start_facing"] not in (None, "ahead"))
    tot = {"metres": round(sum(l["metres"] for l in legs), 1), "turns": sum(l["turns"] for l in legs),
           "crossings": sum(l["crossings"] for l in legs), "signals": sum(l["signals"] for l in legs), "facing_demands": facing}
    tot["manoeuvres"] = tot["turns"] + tot["crossings"] + facing
    regions = {"start": region_of(O.xz_of(task["start"], frame), walk)}
    for st in task["stages"]:
        regions[st["id"]] = region_of(tuple(O.xz_of(places[st["stop"]]["door"], frame)), walk)
    rec = {"id": task["id"], "level": task.get("level"), "title": task.get("title"), "opening": task.get("opening"), "regions": regions,
           "map_png": f"{task['id']}.png", "totals": tot, "stages": legs,
           "made_by": "scripts/task_map.py from scripts/oracle_route.py on the frozen walk graph"}
    (OUT / f"{task['id']}.route.json").write_text(json.dumps(rec, indent=1) + "\n")
    return rec


def main(argv) -> int:
    from tau2.worlds import activate, load_world

    activate(load_world(ROOT))
    import oracle_route as O

    walk = O.Walk()
    for a in argv:
        p = Path(a)
        if not p.suffix:
            p = ROOT / "config" / "scenarios" / f"{a}.yaml"
        r = one(p, walk)
        t = r["totals"]
        print(f"  regions: {r['regions']}")
        print(f"{r['id']}: {r['level']}, {t['metres']} m, {t['manoeuvres']} manoeuvres ({t['turns']} turns, {t['crossings']} crossings, "
              f"{t['facing_demands']} facing), turns per stop {'/'.join(str(l['turns']) for l in r['stages'])}, maps/{r['map_png']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
