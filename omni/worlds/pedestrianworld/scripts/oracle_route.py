# the oracle walk of a Pedestrian world task on the real walk graph: legs, turns, crossings, lengths, time limits
"""Usage:
``python scripts/oracle_route.py <task.yaml> [--json out.json]`` the task's oracle legs (offline): the task's
``start`` (``xz`` or ``lonlat``, and ``facing``), ``places`` (each with ``frontage``, the street its door opens on, and
``stand``, the point on that pavement in front of the door; the next leg starts where the walker stopped, facing the
way it walked in), ``stages`` (each with its ``stop``, a place id) and
``roadblocks`` (each with its ``stage``, ``street``, ``at`` and ``length_m``)
``python scripts/oracle_route.py --survey [--json out.json]`` turn counts between door pairs in the task zone

Any Python with numpy and pyyaml (``.venv-map`` or the harness's). Reads the built city (``web/public/real``:
``walknet.json``, ``network.json``, ``index.json``; ``PEDESTRIANWORLD_CITY3D_DATA`` overrides the folder), never
the 3D build's code.

**In plain words.** A sat-nav for the task writer. Given where the user starts and the named doors of the stops,
it walks the real pavement network (the crowd's own walk graph: pavement lines, corners, the mapped crossings) and
says how a sensible person would go: the turns, the roads crossed, the signals waited at, the metres, and from
those the time each leg is allowed. A roadblock closes one stretch of pavement; the oracle walks the planned way
until the barrier comes into view, then goes round it, as a walker would.

The route prefers fewer turns: each turn costs as much as ``TURN_PENALTY_M`` metres of walking, so of two ways of
nearly the same length it takes the one a person would describe in fewer words. A turn is a change between the four
grid directions (uptown, downtown, east, west; the grid is turned 29 degrees), counted after short jogs (under
``JOG_M``) are folded into the walk round them. A crossing is one mapped crossing walked; it is signalled when its
zebra belongs to a junction with signals.

The time limit of a leg (``limit_s``): ``LIMIT_BASE_S`` for the talk at its start, plus ``LIMIT_FACTOR`` times the
oracle's walking time at ``PACE`` (the world's walking pace, ``world_pace``: 100/60 m/s times ``settings.walk_speed_factor``), plus ``PER_MANOEUVRE_S`` for each turn and crossing (an
instruction and its reply), plus ``PER_SIGNAL_S`` for each signalled crossing (the signal plan's 90 s cycle: the
longest wait for the walk is about 45 s), rounded up to 30 s.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import random
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_task_zone import check as zone_check, hard_zone, inside, task_zone  # noqa: E402  # option A: hard_zone

IRREGULAR_STREETS = ("Broadway",)   # option A: streets that meet the 29 degree grid at other angles
IRREGULAR_TURN_DEG = 25.0   # and the bend that counts as a turn there
TURN_PENALTY_M = 60.0   # a turn costs this many metres of walking when choosing the way
JOG_M = 4.5             # a run shorter than this (a corner's rounding, a crossing's jog) is not a turn of its own
SEG_MIN_M = 2.0         # a piece shorter than this keeps the direction before it
BASE_WALK_MS = 100 / 60  # m/s, the walker's own pace (1.67) before the world's speed setting


def world_pace() -> float:
    """ The walker's pace in a call, m/s: the base pace times ``config/world.yaml``
 ``settings.walk_speed_factor`` (3 5.0 m/s); the one place the speed is set."""
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
    return BASE_WALK_MS * float(((cfg.get("settings") or {}).get("walk_speed_factor")) or 1.0)


PACE = world_pace()      # m/s
LIMIT_BASE_S = 60
LIMIT_FACTOR = 1.5
PER_MANOEUVRE_S = 20
PER_SIGNAL_S = 45
SEEN_M = 50.0           # a roadblock comes into view this far before the walker reaches it # 50 m, was 25 
DIRS = ("uptown", "downtown", "east", "west")


def data_dir() -> Path:
    env = os.environ.get("PEDESTRIANWORLD_CITY3D_DATA", "").strip()
    return Path(env) if env else ROOT / "web" / "public" / "real"


class Walk:
    """The walk graph as pieces between points (every point of every edge is a vertex)."""

    def __init__(self, folder: Path | None = None):
        folder = folder or data_dir()
        w = json.loads((folder / "walknet.json").read_text())
        net = json.loads((folder / "network.json").read_text())
        self.index = json.loads((folder / "index.json").read_text())
        self.up = tuple(net["uptown"])
        self.east = (-self.up[1], self.up[0])
        if self.east[0] < 0:
            self.east = (-self.east[0], -self.east[1])
        control = {n["id"]: n.get("control") for n in net["nodes"]}
        self.slot_signal = {z["slot"]: control.get(z["node"]) == "signal" for z in net["zebras"]}
        self.slot_across = {z["slot"]: z.get("across") for z in net["zebras"]}
        # the control of each zebra's junction (signal, yield, stop, none...), for the --survey listing
        self.slot_control = {z["slot"]: control.get(z["node"]) for z in net["zebras"]}
        self.xy = [tuple(p) for p in w["nodes"]]
        self.edges = w["edges"]
        self.adj: dict[int, list] = {}
        self.pieces = []  # (a, b, length, edge index)
        self.inherit: set = set()  # pieces that keep the walking direction before them
        for ei, e in enumerate(self.edges):
            ids = [e["a"]]
            for p in e["pts"][1:-1]:
                self.xy.append(tuple(p))
                ids.append(len(self.xy) - 1)
            ids.append(e["b"])
            along, total = 0.0, sum(math.dist(self.xy[a], self.xy[b]) for a, b in zip(ids, ids[1:]))
            for a, b in zip(ids, ids[1:]):
                d = math.dist(self.xy[a], self.xy[b])
                k = self._link(a, b, ei)
                # a pavement line's first and last JOG_M lead to a corner or a crossing: a step to the zebra, no turn
                if e["kind"] == "pave" and (along < JOG_M or along + d > total - JOG_M):
                    self.inherit.add(k)
                along += d

    def _link(self, a: int, b: int, ei: int, like: int | None = None) -> int:
        d = math.dist(self.xy[a], self.xy[b])
        k = len(self.pieces)
        self.pieces.append((a, b, d, ei))
        self.adj.setdefault(a, []).append((b, k))
        self.adj.setdefault(b, []).append((a, k))
        if like is not None and like in self.inherit:
            self.inherit.add(k)
        return k

    def cls(self, a: int, b: int, k: int | None = None):
        """The grid direction of walking from vertex a to b (0 uptown, 1 downtown, 2 east, 3 west), or None when the
 piece keeps the direction before it: a corner's rounding, a door's step, a piece under SEG_MIN_M. A crossing
 counts as one straight walk across the road, from its first point to its last (its jogs to the zebra are
 not turns)."""
        if k is None:
            k = self.piece_between(a, b)
        e = self.edges[self.pieces[k][3]]
        if e["kind"] in ("corner", "door") or k in self.inherit:
            return None
        (x0, z0), (x1, z1) = self.xy[a], self.xy[b]
        if e["kind"] == "cross":
            p, q = e["pts"][0], e["pts"][-1]
            if math.dist(self.xy[a], q) + math.dist(self.xy[b], p) < math.dist(self.xy[a], p) + math.dist(self.xy[b], q):
                p, q = q, p
            (x0, z0), (x1, z1) = p, q
        d = math.hypot(x1 - x0, z1 - z0)
        if d < SEG_MIN_M:
            return None
        u = ((x1 - x0) * self.up[0] + (z1 - z0) * self.up[1]) / d
        v = ((x1 - x0) * self.east[0] + (z1 - z0) * self.east[1]) / d
        return max(range(4), key=lambda i: (u, -u, v, -v)[i])

    def snap(self, xz, street: str | None = None, kinds=("pave",)) -> dict:
        """The nearest point of the graph to ``xz`` (on ``street``'s pavement when given), split into a new vertex."""
        best = None
        for k, (a, b, d, ei) in enumerate(self.pieces):
            e = self.edges[ei]
            if e["kind"] not in kinds or (street and e.get("street") != street) or d == 0:
                continue
            (x0, z0), (x1, z1) = self.xy[a], self.xy[b]
            t = max(0.0, min(1.0, ((xz[0] - x0) * (x1 - x0) + (xz[1] - z0) * (z1 - z0)) / (d * d)))
            p = (x0 + t * (x1 - x0), z0 + t * (z1 - z0))
            dd = math.dist(p, xz)
            if best is None or dd < best[0]:
                best = (dd, k, t, p)
        if best is None:
            raise ValueError(f"no pavement on {street!r}")
        dd, k, t, p = best
        a, b, d, ei = self.pieces[k]
        if t < 1e-6:
            v = a
        elif t > 1 - 1e-6:
            v = b
        else:
            self.xy.append(p)
            v = len(self.xy) - 1
            self._link(a, v, ei, like=k)
            self._link(v, b, ei, like=k)
        return {"vertex": v, "xz": [round(p[0], 2), round(p[1], 2)], "off_m": round(dd, 2), "edge": ei}

    def closed_pieces(self, edges: set) -> set:
        return {k for k, (_, _, _, ei) in enumerate(self.pieces) if ei in edges}

    def route(self, src: int, dst: int, closed: set = frozenset(), first=None) -> list:
        """The vertices of the way from src to dst that costs least (metres plus TURN_PENALTY_M a turn)."""
        start = (src, first)
        best = {start: 0.0}
        back = {}
        # the heap holds (cost, vertex, heading or -1, tie counter) so an equal-cost tie never compares None with an int
        q = [(0.0, src, -1 if first is None else first)]
        while q:
            c, v, h = heapq.heappop(q)
            h = None if h == -1 else h
            if c > best.get((v, h), math.inf) + 1e-9:
                continue
            if v == dst:
                out, s = [], (v, h)
                while s in back:
                    out.append(s[0])
                    s = back[s]
                out.append(src)
                return out[::-1]
            for w, k in self.adj.get(v, ()):
                if k in closed:
                    continue
                d = self.pieces[k][2]
                n = self.cls(v, w, k)
                nh = h if n is None else n
                pen = 0.0
                if h is not None and n is not None and n != h:
                    pen = TURN_PENALTY_M * (2 if {n, h} in ({0, 1}, {2, 3}) else 1)
                nc = c + d + pen
                if nc < best.get((w, nh), math.inf) - 1e-9:
                    best[(w, nh)] = nc
                    back[(w, nh)] = (v, h)
                    heapq.heappush(q, (nc, w, -1 if nh is None else nh))
        raise ValueError("no way between the two points")

    def cls_any(self, path: list):
        """The grid direction of a short way from its first point to its last."""
        (x0, z0), (x1, z1) = self.xy[path[0]], self.xy[path[-1]]
        d = math.hypot(x1 - x0, z1 - z0)
        if d == 0:
            return None
        u = ((x1 - x0) * self.up[0] + (z1 - z0) * self.up[1]) / d
        v = ((x1 - x0) * self.east[0] + (z1 - z0) * self.east[1]) / d
        return max(range(4), key=lambda i: (u, -u, v, -v)[i])

    def piece_between(self, a: int, b: int) -> int:
        return next(k for w, k in self.adj[a] if w == b)

    def _split_irregular(self, merged: list) -> list:
        """ option A: the four grid directions make a bend onto Broadway (20 to 60 degrees off the grid) part of the street
 before it, so a turn onto Broadway was never counted. A run that holds a stretch of an IRREGULAR_STREETS street (15 m or more) and a stretch
 of another street (15 m or more) whose headings differ by IRREGULAR_TURN_DEG or more is split between them; each part then carries its own
 heading vector (a sixth item) and turns are measured between those. A route on no irregular street is returned as it was."""
        out = []
        for r in merged:
            groups = []   # [label, metres, first vertex, last vertex]
            for a, b, label, d in r[4]:
                lab = label if label and not label.startswith("across") else None
                if lab is not None and groups and groups[-1][0] == lab or lab is None and groups:
                    groups[-1][1] += d
                    groups[-1][3] = b
                else:
                    groups.append([lab, d, a, b])
            if not any(g[0] in IRREGULAR_STREETS and g[1] >= 15.0 for g in groups) or len(groups) < 2:
                out.append(r)
                continue
            parts = []   # absorb groups under 15 m into the one before
            for g in groups:
                if parts and (g[1] < 15.0 or g[0] == parts[-1][0]):
                    parts[-1][1] += g[1]
                    parts[-1][3] = g[3]
                else:
                    parts.append(list(g))
            if len(parts) < 2:
                out.append(r)
                continue
            def vec_of(g):
                (x0, z0), (x1, z1) = self.xy[g[2]], self.xy[g[3]]
                n = math.hypot(x1 - x0, z1 - z0) or 1.0
                return ((x1 - x0) / n, (z1 - z0) / n)
            keep = [parts[0]]
            for g in parts[1:]:
                u, v = vec_of(keep[-1]), vec_of(g)
                if math.degrees(math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1])))) >= IRREGULAR_TURN_DEG and (g[0] in IRREGULAR_STREETS or keep[-1][0] in IRREGULAR_STREETS):
                    keep.append(g)
                else:
                    keep[-1][1] += g[1]
                    keep[-1][3] = g[3]
            if len(keep) < 2:
                out.append(r)
                continue
            for j, g in enumerate(keep):
                labs = {g[0]: g[1]} if g[0] else {}
                out.append([r[0] if j == 0 else self.cls_any([g[2], g[3]]) if self.cls_any([g[2], g[3]]) is not None else r[0], g[1], labs, g[2], [], vec_of(g)])
        return out

    def describe(self, path: list, facing: float | None = None) -> dict:
        """Metres, turns (left, right, around), crossings and the spoken steps of a way."""
        runs = []   # [dir, metres, {label: metres}, first vertex]
        crossings = []
        seen = set()
        for a, b in zip(path, path[1:]):
            k = self.piece_between(a, b)
            ei = self.pieces[k][3]
            e = self.edges[ei]
            d = self.pieces[k][2]
            label = e.get("street")
            if e["kind"] == "cross":
                slot = (e.get("slots") or [None])[0]
                across = e.get("across") or self.slot_across.get(slot)
                label = f"across {across}" if across else "across"
                if ei not in seen:
                    seen.add(ei)
                    here = [round(c, 1) for c in self.xy[a]]
                    last = crossings[-1] if crossings else None
                    if last and last["across"] == across and math.dist(last["at"], here) < 40:
                        last["parts"] += 1   # the far half of a road with a median: one road crossed
                        last["signal"] = last["signal"] or bool(self.slot_signal.get(slot))
                    else:
                        crossings.append({"edge": ei, "signal": bool(self.slot_signal.get(slot)), "across": across,
                                          "at": here, "parts": 1})
            c = self.cls(a, b, k)
            if runs and (c is None or runs[-1][0] == c or runs[-1][0] is None):
                if runs[-1][0] is None:
                    runs[-1][0] = c
                runs[-1][1] += d
            else:
                runs.append([c, d, {}, a, []])
            runs[-1][4].append((a, b, label, d))   # option A: the pieces of each run, to split it at an irregular street
            if label:
                runs[-1][2][label] = runs[-1][2].get(label, 0.0) + d
        merged = []
        for r in runs:
            if merged and (r[1] < JOG_M or r[0] is None or merged[-1][0] == r[0]):
                merged[-1][1] += r[1]
                for lab, m in r[2].items():
                    merged[-1][2][lab] = merged[-1][2].get(lab, 0.0) + m
                merged[-1][4].extend(r[4])
                continue
            merged.append(r)
        if merged and merged[0][0] is None:   # a way of a few metres with no direction of its own
            if len(merged) == 1:
                merged[0][0] = 0 if self.cls_any(path) is None else self.cls_any(path)
            else:
                merged[1][1] += merged[0][1]
                merged[1][4][:0] = merged[0][4]
                merged.pop(0)
        if len(merged) > 1 and merged[0][1] < JOG_M:
            merged[1][1] += merged[0][1]
            merged[1][4][:0] = merged[0][4]
            merged.pop(0)
        merged = self._split_irregular(merged)   # option A
        for r in merged:
            labs = r[2]
            streets = {k: v for k, v in labs.items() if not k.startswith("across") and v >= 8.0}
            r[2] = max(streets, key=streets.get) if streets else (max(labs, key=labs.get) if labs else None)
        vec = {0: self.up, 1: (-self.up[0], -self.up[1]), 2: self.east, 3: (-self.east[0], -self.east[1])}
        turns, steps = [], []
        for i, r in enumerate(merged):
            if i:
                p = merged[i - 1][5] if len(merged[i - 1]) > 5 else vec[merged[i - 1][0]]   # option A: an irregular run's own heading
                q = r[5] if len(r) > 5 else vec[r[0]]
                cr = p[0] * q[1] - p[1] * q[0]
                dot = p[0] * q[0] + p[1] * q[1]
                kind = "around" if dot < -0.5 else ("right" if cr > 0 else "left")
                turns.append({"turn": kind, "at": [round(c, 1) for c in self.xy[r[3]]], "onto": r[2]})
            steps.append(f"{DIRS[r[0]]} {round(r[1])} m" + ((f" {r[2]}" if r[2].startswith("across") else f" along {r[2]}") if r[2] else ""))
        orient = None
        if facing is not None and merged:
            want = merged[0][5] if len(merged[0]) > 5 else vec[merged[0][0]]
            hd = (math.sin(math.radians(facing)), -math.cos(math.radians(facing)))  # degrees from true north, clockwise
            dot = hd[0] * want[0] + hd[1] * want[1]
            cr = hd[0] * want[1] - hd[1] * want[0]
            orient = "ahead" if dot > 0.7 else ("around" if dot < -0.7 else ("right" if cr > 0 else "left"))
        metres = sum(math.dist(self.xy[a], self.xy[b]) for a, b in zip(path, path[1:]))
        return {"metres": round(metres, 1), "turns": turns, "n_turns": len(turns), "crossings": crossings,
                "n_crossings": len(crossings), "signals": sum(c["signal"] for c in crossings),
                "orient": orient, "steps": steps}


def limit_s(metres: float, manoeuvres: int, signals: int) -> int:
    raw = LIMIT_BASE_S + LIMIT_FACTOR * metres / PACE + PER_MANOEUVRE_S * manoeuvres + PER_SIGNAL_S * signals
    return int(math.ceil(raw / 30.0) * 30)


def xz_of(place: dict, frame: dict):
    if "xz" in place:
        return tuple(place["xz"])
    o, k = frame["origin"], frame["m_per_deg"]
    lon, lat = place["lonlat"]
    return (lon - o["lon"]) * k["lon"], -(lat - o["lat"]) * k["lat"]


def heading_deg(facing) -> float:
    words = {"north": 0, "east": 90, "south": 180, "west": 270, "uptown": 29, "downtown": 209,
             "crosstown east": 119, "crosstown west": 299}
    return float(words[facing]) if isinstance(facing, str) else float(facing)


def oracle(task: dict, walk: Walk | None = None) -> dict:
    walk = walk or Walk()
    frame = walk.index["frame"]
    start = task["start"]
    places = {p["id"]: p for p in task["places"]}
    legs_in = task.get("legs") or [{"stage": st["id"], "to": st["stop"]} for st in task["stages"]]
    cur = walk.snap(xz_of(start, frame), kinds=("pave",))
    facing = heading_deg(start["facing"])
    out_legs, path_all = [], []
    known: set = set()   # pavement closed by a roadblock already met: avoided on every later leg
    for leg in legs_in:
        p = places[leg["to"]]
        door = walk.snap(xz_of(p["stand"], frame), p["frontage"])
        plan = walk.route(cur["vertex"], door["vertex"], known)
        info = {"stage": leg["stage"], "to": leg["to"], "door_snap": door}
        path = plan
        rb = [r for r in task.get("roadblocks") or [] if r["stage"] == leg["stage"]]
        if rb:
            closed_edges, closed = set(), set(known)
            for r in rb:
                s = walk.snap(xz_of(r["at"], frame), r["street"])
                closed_edges.add(s["edge"])
                half = float(r.get("length_m", 1e9)) / 2
                for k, (a, b, d, ei) in enumerate(walk.pieces):
                    if ei != s["edge"]:
                        continue
                    mid = ((walk.xy[a][0] + walk.xy[b][0]) / 2, (walk.xy[a][1] + walk.xy[b][1]) / 2)
                    if math.dist(mid, s["xz"]) <= half:
                        closed.add(k)
                r["_closed_xz"] = s["xz"]
            on_plan = [i for i, (a, b) in enumerate(zip(plan, plan[1:])) if walk.piece_between(a, b) in closed]
            info["planned"] = walk.describe(plan, facing)
            if on_plan:
                hit = on_plan[0]
                back_m, j = 0.0, hit
                while j > 0 and back_m < SEEN_M:
                    back_m += math.dist(walk.xy[plan[j - 1]], walk.xy[plan[j]])
                    j -= 1
                prefix = plan[: j + 1]
                h = None
                for a, b in zip(prefix, prefix[1:]):
                    h = walk.cls(a, b) if walk.cls(a, b) is not None else h
                rest = walk.route(prefix[-1], door["vertex"], closed, first=h)
                path = prefix + rest[1:]
                info["roadblock_seen_at"] = [round(c, 1) for c in walk.xy[prefix[-1]]]
                info["hindsight"] = walk.describe(walk.route(cur["vertex"], door["vertex"], closed), facing)
            else:
                info["roadblock_note"] = "the planned way does not meet the roadblock"
            info["roadblock_edges"] = sorted(closed_edges)
            known |= closed
        d = walk.describe(path, facing)
        d["manoeuvres"] = d["n_turns"] + d["n_crossings"] + (0 if d["orient"] in (None, "ahead") else 1)
        d["limit_s"] = limit_s(d["metres"], d["manoeuvres"], d["signals"])
        d["polyline"] = [[round(c, 1) for c in walk.xy[v]] for v in path]
        info.update(d)
        out_legs.append(info)
        path_all += path
        cur = door
        # arrival itself ends a stop: the walker stays where it stopped, facing the way it walked
        # in, so the next leg starts there and its first turn from that facing is counted
        last = [walk.cls(a, b) for a, b in zip(path, path[1:]) if walk.cls(a, b) is not None]
        vec = {0: walk.up, 1: (-walk.up[0], -walk.up[1]), 2: walk.east, 3: (-walk.east[0], -walk.east[1])}[last[-1]]
        facing = math.degrees(math.atan2(vec[0], -vec[1])) % 360
        # a place may still give an ``exit`` pose (a point on the pavement and a facing) for a stop the user leaves
        # from somewhere else; no task does
        if p.get("exit"):
            cur = walk.snap(xz_of(p["exit"], frame), p["frontage"])
            facing = heading_deg(p["exit"]["facing"])
    total = {"metres": round(sum(l["metres"] for l in out_legs), 1),
             "turns": sum(l["n_turns"] for l in out_legs),
             "crossings": sum(l["n_crossings"] for l in out_legs),
             "signals": sum(l["signals"] for l in out_legs),
             "manoeuvres": sum(l["manoeuvres"] for l in out_legs),
             "limit_s": sum(l["limit_s"] for l in out_legs)}
    # every place of the task against the task zone (the zone check's own rule, one stop at a time)
    zone, fr = task_zone()
    pts = {"start": start}
    for pid, p in places.items():
        pts[f"{pid} door"] = p["door"]
        pts[f"{pid} stand"] = p["stand"]
    for r in task.get("roadblocks") or []:
        pts[f"roadblock {r['id']}"] = r["at"]
    # option A: a Hard task's places are checked against the Hard zone (the task's level rides on each point)
    bad = zone_check([{"id": k, "start": v, "destination": v, "level": task.get("level")} for k, v in pts.items()], zone, fr, hard_zone()[0])
    return {"legs": out_legs, "total": total, "zone_failures": bad}


def unsignalled_crossings(walk: "Walk") -> list:
    """ every mapped crossing of the walk graph whose junction has no walk light, with the road it crosses, its middle
 point, its control and whether it lies in the task zone . Sorted by road then position."""
    zone, _frame = task_zone()
    out = []
    for ei, e in enumerate(walk.edges):
        if e["kind"] != "cross":
            continue
        slot = (e.get("slots") or [None])[0]
        if slot is None or walk.slot_signal.get(slot):
            continue
        pts = e["pts"]
        mid = [round((pts[0][0] + pts[-1][0]) / 2, 1), round((pts[0][1] + pts[-1][1]) / 2, 1)]
        out.append({"edge": ei, "slot": slot, "across": e.get("across") or walk.slot_across.get(slot), "control": walk.slot_control.get(slot),
                    "mid": mid, "length_m": round(math.dist(pts[0], pts[-1]), 1), "in_zone": bool(inside(tuple(mid), zone))})
    return sorted(out, key=lambda r: (str(r["across"]), r["mid"]))


def survey(n_pairs: int = 600, seed: int = 1) -> dict:
    """Turns and metres of the oracle way between building doors in the task zone (random pairs), and of three-leg
 tours, with and without one roadblock on the way."""
    walk = Walk()
    zone, frame = task_zone()
    doors = [d for d in json.loads((data_dir() / "walknet.json").read_text())["doors"] if inside((d["x"], d["z"]), zone)]
    rng = random.Random(seed)
    legs = []
    for _ in range(n_pairs):
        a, b = rng.sample(doors, 2)
        try:
            p = walk.route(a["node"], b["node"])
        except ValueError:
            continue
        d = walk.describe(p)
        row = {"metres": d["metres"], "turns": d["n_turns"], "crossings": d["n_crossings"]}
        # one roadblock: the pavement piece in the middle of the way, if it is a pavement
        mids = [walk.piece_between(x, y) for x, y in zip(p, p[1:])]
        pave = [k for k in mids if walk.edges[walk.pieces[k][3]]["kind"] == "pave"]
        if len(pave) > 4:
            ei = walk.pieces[pave[len(pave) // 2]][3]
            closed = walk.closed_pieces({ei})
            try:
                q = walk.route(a["node"], b["node"], closed)
                dq = walk.describe(q)
                row.update(rb_turns=dq["n_turns"], rb_metres=dq["metres"], rb_crossings=dq["n_crossings"])
            except ValueError:
                pass
        legs.append(row)
    return {"doors_in_zone": len(doors), "legs": legs, "unsignalled": unsignalled_crossings(walk)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("task", nargs="?")
    ap.add_argument("--survey", action="store_true")
    ap.add_argument("--pairs", type=int, default=600)
    ap.add_argument("--json")
    a = ap.parse_args()
    if a.survey:
        res = survey(a.pairs)
        legs = res["legs"]
        from collections import Counter
        print(f"doors in the task zone: {res['doors_in_zone']}; legs: {len(legs)}")
        print("turns per leg:", sorted(Counter(l["turns"] for l in legs).items()))
        rb = [l for l in legs if "rb_turns" in l]
        print("turns per leg with one roadblock mid-way:", sorted(Counter(l["rb_turns"] for l in rb).items()))
        print("added turns by the roadblock:", sorted(Counter(l["rb_turns"] - l["turns"] for l in rb).items()))
        ms = sorted(l["metres"] for l in legs)
        print("metres per leg: min %.0f, median %.0f, max %.0f" % (ms[0], ms[len(ms) // 2], ms[-1]))
        # the unsignalled crossings (no walk light), the ones P07 can use
        un = res["unsignalled"]
        zn = [u for u in un if u["in_zone"]]
        print(f"unsignalled crossings: {len(un)} in the walk graph, {len(zn)} in the task zone (edge, road crossed, control, middle point, length):")
        for u in zn:
            print(f"  edge {u['edge']:5d}  across {str(u['across']):18s} {str(u['control']):8s} at ({u['mid'][0]}, {u['mid'][1]})  {u['length_m']} m")
    else:
        task = yaml.safe_load(Path(a.task).read_text())
        res = oracle(task)
        for l in res["legs"]:
            print(f"{l['stage']} to {l['to']}: {l['metres']:.0f} m, {l['n_turns']} turns "
                  f"({', '.join(t['turn'] for t in l['turns'])}), {l['n_crossings']} crossings ({l['signals']} signalled), "
                  f"start {l['orient']}, {l['manoeuvres']} manoeuvres, limit {l['limit_s']} s")
            print("   ", "; ".join(l["steps"]))
            if "planned" in l:
                print(f"    planned without the roadblock: {l['planned']['metres']:.0f} m, {l['planned']['n_turns']} turns; "
                      f"knowing it from the start: {l['hindsight']['metres']:.0f} m, {l['hindsight']['n_turns']} turns")
        print("total:", res["total"])
        print("zone:", "every place in the task zone" if not res["zone_failures"] else res["zone_failures"])
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
