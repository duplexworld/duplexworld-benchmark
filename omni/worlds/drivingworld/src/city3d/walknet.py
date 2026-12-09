# C06, the downtowns' walk graphs for the moving crowd: a line along each pavement, joined round the corners, across the crossings and to the building doors
"""Copied from NYC World, tag N13-moving-life (commit 5b96ada), src/city3d/walknet.py; adapted for California (C06):
the streets are the downtown's (C02's DataSF and OSM lines, the region's OSM edges), their kerbs where C04 draws them
(half the road's width from the line, ``geom.road_width``), the raster is the downtown's walk network
(``walk.build_one``), the crossings the road network's zebras there, the doors on the footprints the map has; no bus
shelters (California's moving traffic has no buses), no task doors (no tasks name a door yet).

``build_walknet(streets, footprints, grid, walk, zebras)`` lays the graph the moving crowd walks
(``web/src/real/crowd.js`` reads ``walknet/<downtown>.json``), from the frozen map's street centrelines and the walk
network's raster, so a person walks where the map has pavement:

| piece | how |
|---|---|
| pavement lines | along each side of every street piece, a line down the middle of the pavement there: every 3 m the raster is probed out from the kerb (half the road's width from its line) for the pavement (or plaza) beside it, and the line runs half way across it (no more than 2.5 m in, so a plaza's people keep near the street), its half width kept for each point; a line breaks where there is no pavement (a building to the kerb, a crossing, a driveway) |
| corners | the ends of two lines within 14 m of each other with pavement all the way between them are joined (round a corner, along a street from piece to piece) |
| crossings | every zebra of the road network (its slot, so the crossing knows its signal and the traffic knows who is on it) is crossed from the pavement line nearest each of its two ends, along its longest axis; the parts of one crossing over a median (zebras end to end, in line) are one crossing, from pavement to pavement, with each part's slot and span |
| doors | each building with a wall of 6 m or more facing a pavement line within 6 m gets a door at that wall's middle (the map has no entrances), joined to the line; people go in and come out there |

Plan metres, x east, z south."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
import shapely
from shapely.geometry import Point

from . import geom as G
from .mesh import as_geom, polygons

STATION_M = 3.0      # a pavement line's points, this far apart along its street
PROBE_M = 0.5        # the raster is probed this far apart out from the kerb
REACH_M = 9.0        # and no further out than this
INTO_M = 2.5         # a line runs no more than this far into its pavement (a plaza's people keep near the street)
MIN_DEPTH_M = 1.2    # a pavement narrower than this carries no line
KERB_CLEAR_M = 0.6   # people keep this far in from the kerb (a bus's side stands close to it) and from the wall
CORNER_M = 14.0      # line ends closer than this, with pavement all the way, are joined
CROSS_END_M = 12.0   # a crossing's end joins the pavement line within this
CROSS_BAND_M = 0.5   # a crossing is walked within this either side of its line (web/src/real/crowd.js CROSS_OFF)
DOOR_WALL_M = 6.0    # a wall at least this long can hold a door
DOOR_REACH_M = 6.0   # and a door joins a pavement line within this
PAVE = ("pavement", "plaza", "pedestrian_plaza")
# C08 (knot 5): the ground a turning vehicle's body sweeps through a junction, as the
# traffic engine draws its turns (web/src/traffic/sim.js turnCurve, web/src/real/roadnet.js turnControl), where it cuts
# over a pavement's corner; the pavement lines keep clear of it (turn_sweeps)
SWEEP_L, SWEEP_W = 6.8, 2.3   # the body swept: a delivery truck's (web/src/traffic/kinds.js), the commonest long one
SWEEP_CLEAR_M = 0.6           # a pavement line's point and the people beside it keep this far from the sweep


class Raster:
    """The walk network's cells: what lies at a point, vectorised."""

    def __init__(self, grid: np.ndarray, walk: dict):
        self.g, self.w = grid, walk
        self.x0, self.z0, self.cell = walk["x0"], walk["z0"], float(walk["cell"])
        self.pave = np.array([walk["codes"][k] for k in PAVE], dtype=np.uint8)
        self.cross = walk["codes"]["crosswalk"]

    def codes(self, xs, zs) -> np.ndarray:
        i = ((np.asarray(xs) - self.x0) / self.cell).astype(int)
        k = ((np.asarray(zs) - self.z0) / self.cell).astype(int)
        ok = (i >= 0) & (k >= 0) & (i < self.g.shape[1]) & (k < self.g.shape[0])
        out = np.zeros(i.shape, dtype=np.uint8)
        out[ok] = self.g[k[ok], i[ok]]
        return out

    def is_pave(self, xs, zs) -> np.ndarray:
        return np.isin(self.codes(xs, zs), self.pave)

    def clear(self, a, b, allow_cross: bool = False, own: int | None = None, band: float = 0.0) -> bool:
        """Is the straight way from a to b all pavement (and crossing, when allowed: with ``own``, that crossing's cells
 only, never another's)? With ``band``, the two ways that far either side of it too."""
        if band:
            d = np.array(b, dtype=float) - np.array(a, dtype=float)
            n = np.array([-d[1], d[0]]) / (np.hypot(*d) or 1.0) * band
            return all(self.clear(list(np.array(a) + k * n), list(np.array(b) + k * n), allow_cross, own) for k in (-1, 0, 1))
        n = max(2, int(math.dist(a, b) / 0.2) + 1)
        t = np.linspace(0, 1, n)
        xs, zs = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        c = self.codes(xs, zs)
        on = c == self.cross
        ok = np.isin(c, self.pave) | (on if allow_cross else False)
        if own is not None and allow_cross and self.owner is not None:
            o = self.owner_at(xs[on], zs[on])
            ok[on] &= (o == own) | (o == 0)
        return bool(ok.all())

    owner = None

    def own_crossings(self, zebras) -> None:
        """Which zebra each crossing cell belongs to (its slot; -1 where two meet, 0 none): each zebra's ring grown a
 metre, as the walk network grows the crossings it paints."""
        from shapely.geometry import Polygon
        self.owner = np.zeros(self.g.shape, dtype=np.int32)
        for z in zebras:
            poly = Polygon(z["rings"][0]).buffer(1.0)
            x0, z0, x1, z1 = poly.bounds
            i0, i1 = max(0, int((x0 - self.x0) / self.cell)), min(self.g.shape[1] - 1, int((x1 - self.x0) / self.cell) + 1)
            k0, k1 = max(0, int((z0 - self.z0) / self.cell)), min(self.g.shape[0] - 1, int((z1 - self.z0) / self.cell) + 1)
            if i1 < i0 or k1 < k0:
                continue  # (C06: a zebra off this downtown's raster)
            xs = self.x0 + (np.arange(i0, i1 + 1) + 0.5) * self.cell
            zs = self.z0 + (np.arange(k0, k1 + 1) + 0.5) * self.cell
            XX, ZZ = np.meshgrid(xs, zs)
            inside = shapely.contains_xy(poly, XX, ZZ) & (self.g[k0:k1 + 1, i0:i1 + 1] == self.cross)
            sub = self.owner[k0:k1 + 1, i0:i1 + 1]
            sub[inside & (sub == 0)] = z["slot"]
            sub[inside & (sub > 0) & (sub != z["slot"])] = -1

    def owner_at(self, xs, zs) -> np.ndarray:
        i = ((np.asarray(xs) - self.x0) / self.cell).astype(int)
        k = ((np.asarray(zs) - self.z0) / self.cell).astype(int)
        return self.owner[k, i]


def pavement_lines(streets: list, R: Raster, sweeps=None) -> list[dict]:
    """Each street's two pavement lines, as runs of points with their half widths (C06: ``streets`` as
 (properties, line); the kerb half the road's width from its line, as C04 draws it; C08: a point within
 SWEEP_CLEAR_M of the ground turning vehicles sweep, ``sweeps``, is no line's, and the half width beside the rest keeps
 that far from it)."""
    if sweeps is not None:
        shapely.prepare(sweeps)
    lines = []
    for p, line in streets:
        L = line.length
        if L < 8.0:
            continue
        W = G.road_width(p)
        n = max(2, int(L / STATION_M) + 1)
        ts = np.linspace(0.0, L, n)
        cs = np.array([line.interpolate(t).coords[0] for t in ts])
        ahead = np.array([line.interpolate(min(L, t + 1.0)).coords[0] for t in ts])
        behind = np.array([line.interpolate(max(0.0, t - 1.0)).coords[0] for t in ts])
        d = ahead - behind
        d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        nrm = np.stack([-d[:, 1], d[:, 0]], axis=1)  # right of the line, x east and z south
        for side in (1, -1):
            kerb = side * W / 2
            steps = np.arange(0.25, REACH_M, PROBE_M)
            offs = kerb + side * steps  # offsets right of the line, outward from the kerb
            px = cs[:, 0][:, None] + nrm[:, 0][:, None] * offs[None, :]
            pz = cs[:, 1][:, None] + nrm[:, 1][:, None] * offs[None, :]
            pave = R.is_pave(px.ravel(), pz.ravel()).reshape(px.shape)
            offs_at, hws = [], []
            for j in range(n):
                row = pave[j]
                first = int(np.argmax(row)) if row.any() else -1
                if first < 0 or steps[first] > 2.5:  # no pavement within 2.5 m of the kerb: a building, a crossing
                    offs_at.append(None)
                    hws.append(0.0)
                    continue
                run = int(np.argmin(row[first:])) if not row[first:].all() else len(row) - first
                depth = run * PROBE_M
                if depth < MIN_DEPTH_M:
                    offs_at.append(None)
                    hws.append(0.0)
                    continue
                into = min(depth / 2, INTO_M)
                offs_at.append(kerb + side * (steps[first] - 0.25 + into))
                hws.append(round(max(0.1, float(min(depth / 2, INTO_M) - KERB_CLEAR_M)), 2))
            # the offsets smoothed along the street (a median of five), so the line runs straight down the pavement
            pts = []
            for j in range(n):
                if offs_at[j] is None:
                    pts.append(None)
                    continue
                near = [o for o in offs_at[max(0, j - 2): j + 3] if o is not None]
                o = float(np.median(near))
                # rounded as written, and checked so (a point a hair inside a pavement cell stays inside it)
                pts.append((round(float(cs[j, 0] + nrm[j, 0] * o), 2), round(float(cs[j, 1] + nrm[j, 1] * o), 2)))
            # runs of good points are lines (two points at least)
            run = []
            if sweeps is not None:
                for j, q in enumerate(pts):
                    if q is None:
                        continue
                    d = float(sweeps.distance(Point(q)))
                    if d < SWEEP_CLEAR_M:
                        pts[j] = None
                    elif d < hws[j] + SWEEP_CLEAR_M:
                        hws[j] = round(max(0.1, d - SWEEP_CLEAR_M), 2)
            for q, hw in zip(pts + [None], hws + [0.0]):
                # a point on pavement, and the way from the last one all pavement too (never across a crossing's
                # corner: a pavement line stays off every crossing, which only a crossing edge goes over)
                if q is not None and R.is_pave([q[0]], [q[1]])[0] and (not run or R.clear(run[-1][0], q)):
                    run.append((q, hw))
                    continue
                if len(run) >= 2:
                    lines.append({"pts": [list(map(lambda v: round(v, 2), a)) for a, _ in run],
                                  "hw": [h for _, h in run], "street": p.get("name"), "side": side})
                run = []
    return lines


def turn_sweeps(links: list, box) -> object:
    """C08: the ground the bodies of vehicles sweep inside ``box`` (x0, z0, x1, z1), as one shapely geometry (or None):
 every lane's strip SWEEP_W wide, and each turn's curve from its lane's end to the next link's lane, the engine's
 quadratic with its control point where the two ends' lines meet (or halfway), a SWEEP_L by SWEEP_W body along it."""
    from shapely.geometry import Polygon as Poly

    def shift(L, s):
        # (C08's V offsets, network.py vee_tapers, as the page reads them: web/src/real/roadnet.js shiftAt)
        out = 0.0
        for q, t in ((L.get("shiftStart"), s), (L.get("shiftEnd"), L["len"] - s)):
            if q:
                u = 1.0 if t <= q[1] else 0.0 if t >= q[1] + q[2] else 1 - (t - q[1]) / q[2]
                out += q[0] * u * u * (3 - 2 * u)
        return out

    def lane_point(L, s, lat, d):
        q = point_from(L["pts"], s, False)
        lat += shift(L, s)
        return np.array([q[0] - d[1] * lat, q[1] + d[0] * lat])

    bodies = []
    for L in links:
        e = L["pts"][-1]
        if not (box[0] - 30 <= e[0] <= box[2] + 30 and box[1] - 30 <= e[1] <= box[3] + 30):
            continue
        # (and every lane's own strip, its vehicles' width: where the map's pavement runs into a lane, at a street's
        # end by a corner, a car at its line stood for the people walking a line drawn over its lane)
        line = shapely.LineString(L["pts"])
        if line.length > 0.5 and (L.get("shiftStart") or L.get("shiftEnd")):
            # (a lane offset near an end, C08's V: its strip where the engine puts it, a point a metre)
            for q in L["lanes"]:
                P = []
                for t in np.linspace(0.0, line.length, max(2, int(line.length) + 1)):
                    t = float(t)
                    a0, a1 = line.interpolate(max(0.0, t - 0.5)), line.interpolate(min(line.length, t + 0.5))
                    d = _unit(np.array([a1.x - a0.x, a1.y - a0.y]))
                    c = line.interpolate(t)
                    lat = q["lat"] + shift(L, t)
                    P.append((c.x - d[1] * lat, c.y + d[0] * lat))
                bodies.append(shapely.LineString(P).buffer(SWEEP_W / 2, cap_style="flat"))
        elif line.length > 0.5:
            for q in L["lanes"]:
                # (shapely offsets to the left for a positive distance; a lane's offset is to the right)
                lane = line.offset_curve(-q["lat"]) if abs(q["lat"]) > 1e-3 else line
                if not lane.is_empty:
                    bodies.append(lane.buffer(SWEEP_W / 2, cap_style="flat"))
        a = _unit(np.subtract(L["pts"][-1], L["pts"][-2]))
        for m in L["moves"]:
            if m["type"] == "straight" or m.get("uturn"):
                continue
            F = links[m["to"]]
            b = _unit(np.subtract(F["pts"][1], F["pts"][0]))
            n = len(F["lanes"])
            for k, q in enumerate(L["lanes"]):
                # (the lane into which the engine turns it: the kerb lane for a right, the far lane for a left, or side by side)
                for to in {0 if m["type"] == "right" else n - 1, min(k, n - 1)}:
                    p0, p2 = lane_point(L, L["sOut"], q["lat"], a), lane_point(F, F["sIn"], F["lanes"][to]["lat"], b)
                    den = a[0] * b[1] - a[1] * b[0]
                    dd = float(np.hypot(*(p2 - p0)))
                    t = ((p2[0] - p0[0]) * b[1] - (p2[1] - p0[1]) * b[0]) / den if abs(den) >= 0.25 else -1
                    c = p0 + a * t if 0 <= t <= dd * 1.2 else (p0 + p2) / 2
                    for u in np.linspace(0, 1, 9):
                        x = (1 - u) ** 2 * p0 + 2 * (1 - u) * u * c + u * u * p2
                        tg = _unit(2 * (1 - u) * (c - p0) + 2 * u * (p2 - c))
                        r = np.array([-tg[1], tg[0]])
                        hl, hw = SWEEP_L / 2, SWEEP_W / 2
                        bodies.append(Poly([x + tg * hl + r * hw, x + tg * hl - r * hw, x - tg * hl - r * hw, x - tg * hl + r * hw]))
    return shapely.union_all(bodies) if bodies else None


def _unit(v) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    n = float(np.hypot(*v))
    return v / n if n > 1e-9 else np.array([1.0, 0.0])


def point_from(P: list, t: float, from_end: bool) -> tuple:
    """The point ``t`` metres along a polyline from its start (or from its end)."""
    Q = P[::-1] if from_end else P
    s = 0.0
    for i in range(1, len(Q)):
        d = math.dist(Q[i - 1], Q[i])
        if s + d >= t:
            u = (t - s) / (d or 1e-9)
            return (Q[i - 1][0] + (Q[i][0] - Q[i - 1][0]) * u, Q[i - 1][1] + (Q[i][1] - Q[i - 1][1]) * u)
        s += d
    return (float(Q[-1][0]), float(Q[-1][1]))


def build_walknet(streets: list, footprints: list, grid: np.ndarray, walk: dict, zebras: list, sweeps=None) -> dict:
    """The walk graph as ``walknet/<downtown>.json`` holds it: nodes, edges (pavement, corner, crossing, door), doors,
 and its counts (C06: ``streets`` (properties, line), ``footprints`` the map's footprint features, ``zebras`` the
 road network's in this downtown; C08: ``sweeps`` the ground turning vehicles sweep, turn_sweeps)."""
    network = {"zebras": zebras}
    R = Raster(grid, walk)
    R.own_crossings(network["zebras"])
    lines = pavement_lines(streets, R, sweeps)

    # ---- nodes: every line's points; a line's two ends are where it joins others -----------------------------------
    nodes: list[list[float]] = []
    edges: list[dict] = []
    point_of = {}  # (line, point index) -> node

    def node(x, z) -> int:
        nodes.append([round(x, 2), round(z, 2)])
        return len(nodes) - 1

    for li, ln in enumerate(lines):
        point_of[(li, 0)] = node(*ln["pts"][0])
        point_of[(li, len(ln["pts"]) - 1)] = node(*ln["pts"][-1])

    # a line may be split at an inner point (a crossing or a door joins there): its pieces between the joins
    splits = defaultdict(set)

    # every line point in 10 m buckets, to find the nearest quickly
    bucket = defaultdict(list)
    for li, ln in enumerate(lines):
        for j, (x, z) in enumerate(ln["pts"]):
            bucket[(int(x // 10), int(z // 10))].append((x, z, li, j))

    def near_points(x, z, reach) -> list[tuple[float, int, int]]:
        """The pavement line points within reach of (x, z), nearest first: (distance, line, point index)."""
        out = []
        r = int(reach // 10) + 1
        bx, bz = int(x // 10), int(z // 10)
        for i in range(bx - r, bx + r + 1):
            for k in range(bz - r, bz + r + 1):
                for px, pz, li, j in bucket.get((i, k), ()):
                    d = math.hypot(px - x, pz - z)
                    if d < reach:
                        out.append((d, li, j))
        return sorted(out)

    def attach(x, z, reach, ok=None) -> tuple[int, int] | None:
        """The pavement line point nearest (x, z) within reach (that ``ok((x, z))`` accepts): (line, point index)."""
        for _d, li, j in near_points(x, z, reach):
            if ok is None or ok(lines[li]["pts"][j]):
                return (li, j)
        return None

    # ---- crossings: each zebra of the road network along its longest axis; the parts of one crossing across a median
    # (zebras end to end, in line) are walked as one, from pavement to pavement
    parts = []
    for z in network["zebras"]:
        ring = np.asarray(z["rings"][0], dtype=float)
        c = ring.mean(axis=0)
        _u, _s, vt = np.linalg.svd(ring - c)
        ax = vt[0]
        proj = (ring - c) @ ax
        parts.append({"slot": z["slot"], "a": c + ax * proj.min(), "b": c + ax * proj.max(), "ax": ax})
    chain_of = list(range(len(parts)))

    def root(i):
        while chain_of[i] != i:
            chain_of[i] = chain_of[chain_of[i]]
            i = chain_of[i]
        return i
    for i, p in enumerate(parts):
        for j in range(i + 1, len(parts)):
            q = parts[j]
            if abs(float(p["ax"] @ q["ax"])) < 0.8:
                continue
            if min(math.dist(e, f) for e in (p["a"], p["b"]) for f in (q["a"], q["b"])) < 4.0:
                chain_of[root(j)] = root(i)
    chains = defaultdict(list)
    for i in range(len(parts)):
        chains[root(i)].append(parts[i])
    crossings = []
    for members in chains.values():
        ax = members[0]["ax"]
        pts = np.array([e for m in members for e in (m["a"], m["b"])])
        proj = pts @ ax
        a, b = pts[int(np.argmin(proj))] - ax * 1.0, pts[int(np.argmax(proj))] + ax * 1.0
        # each end joins the nearest line point from which the way to its kerb end passes over no other crossing
        own = members[0]["slot"] if len(members) == 1 else None
        ends = [attach(k[0], k[1], CROSS_END_M, lambda q, k=k: R.clear(q, list(k), allow_cross=True, own=own, band=CROSS_BAND_M))
                for k in (a, b)]
        if None in ends or ends[0][0] == ends[1][0]:
            continue
        # the parts in the order walked from end a, each with how far along the crossing it starts and ends
        along = sorted(((float((m["a"] - a) @ ax), float((m["b"] - a) @ ax), m["slot"]) for m in members))
        crossings.append({"slots": [sl for _p, _q, sl in along], "spans": [[round(p, 2), round(q, 2)] for p, q, _s in along],
                          "ends": ends, "kerbs": [a.tolist(), b.tolist()]})
        for li, j in ends:
            splits[li].add(j)

    # ---- doors: a wall facing a pavement line ---------------------------------------------------------------------------
    doors = []
    for f in footprints:
        g = as_geom(f["geometry"])
        if g.area < 150:
            continue
        best = None
        for poly in polygons(g):
            ring = np.asarray(poly.exterior.coords)
            for k in range(len(ring) - 1):
                p0, p1 = ring[k], ring[k + 1]
                Lw = float(np.hypot(*(p1 - p0)))
                if Lw < DOOR_WALL_M:
                    continue
                mid = (p0 + p1) / 2
                out = np.array([-(p1 - p0)[1], (p1 - p0)[0]]) / Lw
                if poly.contains(Point(mid + out * 0.5)):
                    out = -out
                front = mid + out * 1.2
                if not R.is_pave([front[0]], [front[1]])[0]:
                    continue
                hit = attach(front[0], front[1], DOOR_REACH_M)
                if hit is None:
                    continue
                d = math.dist(lines[hit[0]]["pts"][hit[1]], front)
                if best is None or d < best[0]:
                    best = (d, front, hit)
        if best:
            _d, front, hit = best
            doors.append({"x": round(float(front[0]), 2), "z": round(float(front[1]), 2), "line": hit,
                          "building": f["properties"].get("id"), "size": round(float(g.area))})
            splits[hit[0]].add(hit[1])

    # ---- the lines cut at their joins: pavement edges ------------------------------------------------------------------
    for li, ln in enumerate(lines):
        n = len(ln["pts"])
        cuts = sorted({0, n - 1} | splits[li])
        for j in cuts:
            if (li, j) not in point_of:
                point_of[(li, j)] = node(*ln["pts"][j])
        for a, b in zip(cuts, cuts[1:]):
            edges.append({"a": point_of[(li, a)], "b": point_of[(li, b)], "kind": "pave",
                          "pts": ln["pts"][a:b + 1], "hw": ln["hw"][a:b + 1], "street": ln["street"]})
    for c in crossings:
        (la, ja), (lb, jb) = c["ends"]
        a, b = point_of[(la, ja)], point_of[(lb, jb)]
        # from the pavement line to the crossing's kerb end, over it, and on to the line on the far side
        ka, kb = [round(v, 2) for v in c["kerbs"][0]], [round(v, 2) for v in c["kerbs"][1]]
        own = c["slots"][0] if len(c["slots"]) == 1 else None
        if (R.clear(nodes[a], ka, allow_cross=True, own=own, band=CROSS_BAND_M) and R.clear(ka, kb, allow_cross=True, own=own)
                and R.clear(kb, nodes[b], allow_cross=True, own=own, band=CROSS_BAND_M)):
            # the spans measured from the first kerb end, the walk from the line's point
            lead = math.dist(nodes[a], ka)
            edges.append({"a": a, "b": b, "kind": "cross", "slots": c["slots"],
                          "spans": [[round(p + lead, 2), round(q + lead, 2)] for p, q in c["spans"]],
                          "pts": [nodes[a], ka, kb, nodes[b]], "hw": [1.0, 1.2, 1.2, 1.0]})
    door_list = []
    for d in doors:
        n = node(d["x"], d["z"])
        a = point_of[tuple(d["line"])]
        edges.append({"a": a, "b": n, "kind": "door", "pts": [nodes[a], nodes[n]], "hw": [0.5, 0.5]})
        door_list.append({"node": n, "x": d["x"], "z": d["z"], "building": d["building"], "size": d["size"]})
    shelter_list = []  # (C06: no buses, so no shelters to wait at; the crowd reads an empty list)

    # ---- corners: line ends near one another with pavement between ------------------------------------------------------
    ends = [(point_of[(li, 0)], li) for li in range(len(lines))] + [(point_of[(li, len(ln["pts"]) - 1)], li) for li, ln in enumerate(lines)]
    xy = np.array([nodes[n] for n, _ in ends])
    corners = 0
    linked = set()
    for i, (na, la) in enumerate(ends):
        d = np.hypot(xy[:, 0] - xy[i, 0], xy[:, 1] - xy[i, 1])
        for j in np.argsort(d):
            if d[j] > CORNER_M:
                break
            nb, lb = ends[j]
            if nb == na or lb == la or (min(na, nb), max(na, nb)) in linked:
                continue
            if not R.clear(nodes[na], nodes[nb]):
                continue
            # (C08: never across the ground turning vehicles sweep)
            if sweeps is not None and sweeps.distance(shapely.LineString([nodes[na], nodes[nb]])) < SWEEP_CLEAR_M:
                continue
            linked.add((min(na, nb), max(na, nb)))
            edges.append({"a": na, "b": nb, "kind": "corner", "pts": [nodes[na], nodes[nb]], "hw": [0.8, 0.8]})
            corners += 1
    for e in edges:
        p = np.asarray(e["pts"], dtype=float)
        e["len"] = round(float(np.hypot(*np.diff(p, axis=0).T).sum()), 2)

    # ---- keep what is joined to the rest: the parts with a crossing or a door, and at least 300 m of pavement ----------
    adj = defaultdict(list)
    for k, e in enumerate(edges):
        adj[e["a"]].append(k)
        adj[e["b"]].append(k)
    comp = [-1] * len(nodes)
    sizes = []
    for s0 in range(len(nodes)):
        if comp[s0] >= 0 or not adj[s0]:
            continue
        cid = len(sizes)
        stack, metres = [s0], 0.0
        comp[s0] = cid
        while stack:
            u = stack.pop()
            for k in adj[u]:
                v = edges[k]["b"] if edges[k]["a"] == u else edges[k]["a"]
                if comp[v] < 0:
                    comp[v] = cid
                    stack.append(v)
        sizes.append(0.0)
    for e in edges:
        sizes[comp[e["a"]]] += e["len"]
    keep = {c for c, m in enumerate(sizes) if m >= 300.0}
    kept = [e for e in edges if comp[e["a"]] in keep]
    used = sorted({e["a"] for e in kept} | {e["b"] for e in kept})
    renum = {n: i for i, n in enumerate(used)}
    out_nodes = [nodes[n] for n in used]
    for e in kept:
        e["a"], e["b"] = renum[e["a"]], renum[e["b"]]
    door_list = [dict(d, node=renum[d["node"]]) for d in door_list if d["node"] in renum]
    shelter_list = [dict(s, node=renum[s["node"]]) for s in shelter_list if s["node"] in renum]
    counts = {"nodes": len(out_nodes), "edges": len(kept), "lines": len(lines),
              "pavement_m": round(sum(e["len"] for e in kept if e["kind"] == "pave")),
              "crossings": sum(e["kind"] == "cross" for e in kept), "corners": sum(e["kind"] == "corner" for e in kept),
              "doors": len(door_list), "shelters": len(shelter_list), "parts": len(keep),
              "zebras_crossed": len({sl for e in kept if e["kind"] == "cross" for sl in e["slots"]}), "zebras": len(network["zebras"])}
    return {"nodes": out_nodes, "edges": kept, "doors": door_list, "shelters": shelter_list, "counts": counts}
