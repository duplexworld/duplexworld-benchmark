# the ideal route of a task and its level measures (decision points, decision windows, distance, time), from the street network the car drives on
"""``$PY scripts/oracle_route.py <scenario id or yaml> [...] [--json out.json]``

Reads a scenario (config/scenarios/<id>.yaml): its start (drive.start x, z, heading) and its legs. A leg ends at a
stage's place: ``evaluation.stages[k].oracle_route`` ({x, z} or {place: <name in route/places.json>}; ``arrive: true`` when the
stage ends by pulling in at a place, the default for a named place),
else the drive's destination for the last stage. Finds the quickest route over the network tiles
(experiments/world/city3d/data/network, link to link along each link's allowed moves, cost = length / speed limit)
and measures what sets a driving task's level (docs/LEVELS.md):

- decision points: every place the driver must be told something to stay on the route: a left or right turn at a
 junction, a freeway exit or fork taken (the move onto a ramp or a split), and the final pull-in;
- decision window: for each decision, the seconds of travel from the decision before it (or the start) to it, capped
 at the sign's reading distance when the decision has a sign (``--read-m``, default 120 m on freeways, 60 m in town),
 the time the agent has to see it and speak;
- distance and minutes at the limit, per leg and in total.

Read only; it touches no record and runs no call."""
from __future__ import annotations

import argparse
import heapq
import json
import math
import sys
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
NET = ROOT / "experiments/world/city3d/data/network"
PLACES = ROOT / "experiments/world/city3d/data/route/places.json"
GRID = (-16384.0, -8192.0, 2048.0)
MPS = 0.44704


@lru_cache(maxsize=None)
def tile(i: int, j: int) -> dict:
    f = NET / f"{i}_{j}.json"
    if not f.exists():
        return {}
    d = json.loads(f.read_text())
    L = d["links"]
    return {ln["index"]: ln for ln in (L.values() if isinstance(L, dict) else L)}


class Net:
    """The links of every tile in a box; links are global (``index``), a link crossing tiles appears in each."""

    def __init__(self, box):
        x0, z0, b = GRID
        self.links: dict[int, dict] = {}
        for i in range(int((box[0] - x0) // b), int((box[2] - x0) // b) + 1):
            for j in range(int((box[1] - z0) // b), int((box[3] - z0) // b) + 1):
                for k, ln in tile(i, j).items():
                    if ln.get("pts") and len(ln["pts"]) >= 2:
                        self.links.setdefault(k, ln)

    def nearest(self, x, z, heading=None):
        best, bd = None, 1e18
        hv = None if heading is None else (math.sin(math.radians(heading)), -math.cos(math.radians(heading)))
        for k, ln in self.links.items():
            p = ln["pts"]
            for (ax, az), (bx, bz) in zip(p, p[1:]):
                dx, dz = bx - ax, bz - az
                L2 = dx * dx + dz * dz or 1.0
                t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / L2))
                d = math.hypot(x - ax - t * dx, z - az - t * dz)
                if hv is not None:
                    c = (dx * hv[0] + dz * hv[1]) / math.sqrt(L2)
                    if c < 0.5:
                        d += 1e6  # wrong direction of travel
                if d < bd:
                    bd, best = d, k
        return best, bd

    def project(self, k, x, z):
        """Metres along link k to the point nearest (x, z)."""
        p, run, best, bs = self.links[k]["pts"], 0.0, 1e18, 0.0
        for (ax, az), (bx, bz) in zip(p, p[1:]):
            dx, dz = bx - ax, bz - az
            L = math.hypot(dx, dz) or 1e-6
            t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / (L * L)))
            d = math.hypot(x - ax - t * dx, z - az - t * dz)
            if d < best:
                best, bs = d, run + t * L
            run += L
        scale = self.links[k]["len"] / run if run else 1.0
        return bs * scale

    def secs(self, k):
        ln = self.links[k]
        return ln["len"] / max(5.0, float(ln.get("mph") or 25.0)) / MPS

    def route(self, a: int, goal_xz, radius=25.0, s0=0.0):
        """Quickest path from link a (s0 m along it) until a link passes within ``radius`` of the goal point."""
        gx, gz = goal_xz
        def dist_to(k):
            p = self.links[k]["pts"]; best = 1e18
            for (ax, az), (bx, bz) in zip(p, p[1:]):
                dx, dz = bx - ax, bz - az; L2 = dx * dx + dz * dz or 1.0
                t = max(0.0, min(1.0, ((gx - ax) * dx + (gz - az) * dz) / L2))
                best = min(best, math.hypot(gx - ax - t * dx, gz - az - t * dz))
            return best
        def near_goal(k):
            return dist_to(k) <= radius
        if near_goal(a) and self.project(a, gx, gz) >= s0 - 1.0:
            return [a]  # the leg ends further along the link the car is on
        dist, prev, pq = {a: 0.0}, {a: None}, [(0.0, a)]
        while pq:
            d, k = heapq.heappop(pq)
            if d > dist.get(k, 1e18):
                continue
            if near_goal(k):
                path = []
                while k is not None:
                    path.append(k); k = prev[k]
                return path[::-1]
            for mv in self.links[k].get("moves") or []:
                n = mv["to"]
                if n not in self.links:
                    continue
                nd = d + self.secs(n) + (8.0 if mv.get("type") in ("left", "right") else 0.0)
                if nd < dist.get(n, 1e18):
                    dist[n], prev[n] = nd, k
                    heapq.heappush(pq, (nd, n))
        return None


def move_type(net, a, b):
    for mv in net.links[a].get("moves") or []:
        if mv["to"] == b:
            return mv.get("type")
    return None


def is_fw(ln):
    return str(ln.get("cls") or "").startswith(("motorway", "trunk"))


def measure(net, path, s0=0.0, s1=None, read_fw=120.0, read_town=60.0):
    """Decision points along one leg's path, with their windows; the leg starts s0 m into its first link and ends s1 m
 into its last."""
    out, since_m, since_s, metres, secs = [], 0.0, 0.0, 0.0, 0.0
    if len(path) == 1:
        m = max(0.0, (s1 if s1 is not None else net.links[path[0]]["len"]) - s0)
        return out, m, m / max(5.0, float(net.links[path[0]].get("mph") or 25.0)) / MPS
    for i, (a, b) in enumerate(zip(path, path[1:])):
        la, lb = net.links[a], net.links[b]
        part = la["len"] - (s0 if i == 0 else 0.0)
        ps = part / max(5.0, float(la.get("mph") or 25.0)) / MPS
        metres += part; secs += ps; since_m += part; since_s += ps
        t = move_type(net, a, b)
        kind = None
        if t in ("left", "right") and not (is_fw(la) and is_fw(lb)):
            kind = f"turn {t}"
        elif (is_fw(la) and (lb.get("exit") or str(lb.get("cls")).endswith("_link")) and not str(la.get("cls")).endswith("_link")):
            kind = "exit"
        elif is_fw(la) and len(la.get("moves") or []) > 1:
            kind = "fork"
        if kind:
            mph = float(la.get("mph") or 25.0)
            read = read_fw if is_fw(la) else read_town
            win = min(since_s, read / (mph * MPS))
            out.append({"kind": kind, "onto": lb.get("road") or lb.get("name"), "from": la.get("road") or la.get("name"),
                        "at_m": round(metres), "window_s": round(win, 1), "since_prev_s": round(since_s, 1)})
            since_m, since_s = 0.0, 0.0
    last = net.links[path[-1]]
    tail = s1 if s1 is not None else last["len"] / 2
    metres += tail; secs += tail / max(5.0, float(last.get("mph") or 25.0)) / MPS
    return out, metres, secs


def legs_of(sc: dict):
    names = {p["name"].lower(): p["xz"] for p in places()}
    stages = (sc.get("evaluation") or {}).get("stages") or []
    goals = []
    for st in stages:
        g = st.get("oracle_route")
        if not g:
            continue
        if "place" in g:
            xz = names.get(g["place"].lower())
            if not xz:
                raise SystemExit(f"no place called {g['place']!r} in route/places.json")
            goals.append((st["id"], tuple(xz), g.get("arrive", True)))
        else:
            goals.append((st["id"], (g["x"], g["z"]), g.get("arrive", False)))
    d = sc["drive"]
    if not goals and d.get("destination_xz"):
        goals.append(("dest", tuple(d["destination_xz"]), True))
    return goals


@lru_cache(maxsize=1)
def _places():
    p = json.loads(PLACES.read_text())
    out = []
    for v in p.values():
        if isinstance(v, list):
            out.extend(x for x in v if isinstance(x, dict) and "name" in x and "xz" in x)
    return out


def places():
    return _places()


def run(sc_path: Path, args) -> dict:
    sc = yaml.safe_load(sc_path.read_text())
    st = sc["drive"]["start"]
    goals = legs_of(sc)
    pts = [(st["x"], st["z"])] + [g for _, g, _ in goals]
    pad = 2500
    box = (min(p[0] for p in pts) - pad, min(p[1] for p in pts) - pad, max(p[0] for p in pts) + pad, max(p[1] for p in pts) + pad)
    net = Net(box)
    cur, off = net.nearest(st["x"], st["z"], st.get("heading"))
    s0 = net.project(cur, st["x"], st["z"])
    res = {"task": sc_path.stem, "start_off_m": round(off, 1), "legs": []}
    for sid, g, arrive in goals:
        path = net.route(cur, g, s0=s0)
        if not path:
            res["legs"].append({"stage": sid, "error": "no route"}); break
        s1 = net.project(path[-1], *g)
        dec, m, s = measure(net, path, s0, s1, args.read_fw, args.read_town)
        s0 = s1
        if arrive:
            dec.append({"kind": "pull in", "onto": None, "at_m": round(m), "window_s": None})
        res["legs"].append({"stage": sid, "metres": round(m), "minutes": round(s / 60, 2), "decisions": dec,
                            "roads": [net.links[k].get("road") for k in path if net.links[k].get("road")][:: max(1, len(path) // 12)]})
        cur = path[-1]
    legs = [l for l in res["legs"] if "metres" in l]
    alld = [d for l in legs for d in l["decisions"]]
    wins = [d["window_s"] for d in alld if d["window_s"] is not None]
    res["total"] = {"metres": sum(l["metres"] for l in legs), "minutes": round(sum(l["minutes"] for l in legs), 2),
                    "decision_points": len(alld), "tightest_window_s": min(wins) if wins else None,
                    "windows_under_5s": sum(w < 5 for w in wins), "windows_5_to_10s": sum(5 <= w < 10 for w in wins)}
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenarios", nargs="+")
    ap.add_argument("--read-fw", type=float, default=120.0)
    ap.add_argument("--read-town", type=float, default=60.0)
    ap.add_argument("--json")
    a = ap.parse_args()
    out = []
    for s in a.scenarios:
        p = Path(s) if s.endswith(".yaml") else ROOT / "config/scenarios" / f"{s}.yaml"
        r = run(p, a)
        out.append(r)
        t = r["total"]
        print(f"{r['task']}: {t['metres']} m, {t['minutes']} min, {t['decision_points']} decision points, tightest window "
              f"{t['tightest_window_s']} s ({t['windows_under_5s']} under 5 s, {t['windows_5_to_10s']} at 5 to 10 s); start {r['start_off_m']} m off the network")
        for l in r["legs"]:
            if "error" in l:
                print(f"  {l['stage']}: {l['error']}"); continue
            print(f"  {l['stage']}: {l['metres']} m, {l['minutes']} min: " + "; ".join(
                f"{d['kind']}{' onto ' + str(d['onto']) if d['onto'] else ''} ({d['window_s']} s)" for d in l["decisions"]))
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    sys.exit(main())
