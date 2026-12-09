# C04, the real levels of raised roads: bridges, flyovers and viaducts over what they cross, decks
"""The 2D map gives every road its ground height at each vertex (``elev_m``, USGS 3DEP under the road), with a bridge
or a tunnel running straight between its ends. That is right where a road is on the ground or on an embankment
(3DEP keeps earthworks), and wrong in the middle of a flyover or a viaduct, whose deck the bare-earth model does not
see. ``solve`` raises them, from rules (our own; the map has no deck heights):

- a bridge (or a road on a higher OSM ``layer``) stands at least ``clearance_m`` over each road it crosses, the lower
 one solved first (layers in order, so a stack of flyovers stacks);
- a bridge over water (3DEP reads the bay at 0 m) stands at least ``water_deck_m`` over it;
- where two decks are stacked (``deck`` upper and lower) the upper one stands ``deck_gap_m`` over the lower;
- a bridge whose published profile is known (``bridges.Plan.pin``: the Bay Bridge, the San Mateo-Hayward and
 Dumbarton bridges, the historic bridges) is pinned to it: its deck vertices take the published heights exactly
 and no other rule moves them;
- and from wherever a rule lifts a road, it falls back to its ground no steeper than ``max_grade``, along the road
 and on into the roads joined to it (the ramps), so a flyover rises and falls as one.

C11 (stage 3): a crossing near the raised road's own piece's end counts (it was
skipped with those at a junction), and ``joined`` gives the streets joined to every solved road's ends, which the build
solves too, so a raised road's end falls to the street over the street's first link instead of meeting it with a step.

Tunnels keep the map's straight line between their portals (through the hill). The result is each solved road's
vertices every 10 m with its height ``y`` and its ground ``base``; a road nothing lifted is draped on the ground.
"""
from __future__ import annotations

import heapq
import math

import numpy as np
import shapely
import shapely.ops
from shapely.geometry import LineString, Point

from .geom import along
from .release import layer_of

STEP = 10.0
NEAR_M = 2.5  # C11: a road this near a raised road's line, without a drawn crossing, passes under it
NEAR_DEG = 20.0  # C11: if it runs across it there at this angle or more (ours)


def _angle(a: LineString, sa: float, b: LineString, sb: float) -> float:
    """C11: the angle (degrees, 0 to 90) between two lines' headings at s along each."""
    def head(line, s):
        p, q = line.interpolate(max(0.0, s - 2.0)), line.interpolate(min(line.length, s + 2.0))
        return np.array([q.x - p.x, q.y - p.y])
    u, w = head(a, sa), head(b, sb)
    c = abs(float(u @ w)) / max(1e-9, float(np.hypot(*u) * np.hypot(*w)))
    return float(np.degrees(np.arccos(min(1.0, c))))


def densify(coords: np.ndarray, elev: np.ndarray, step: float = STEP) -> tuple[np.ndarray, np.ndarray]:
    """Vertices no more than ``step`` apart, the heights linear between the map's."""
    out_p, out_e = [coords[:1]], [elev[:1]]
    for a, b, ea, eb in zip(coords[:-1], coords[1:], elev[:-1], elev[1:]):
        d = float(np.hypot(*(b - a)))
        n = max(1, int(math.ceil(d / step)))
        t = (np.arange(1, n + 1) / n)[:, None]
        out_p.append(a + (b - a) * t)
        out_e.append(ea + (eb - ea) * t[:, 0])
    return np.concatenate(out_p), np.concatenate(out_e)


def _elev(coords, elev) -> np.ndarray:
    e = np.asarray(elev if elev is not None else [0.0] * len(coords), dtype=np.float64)
    if len(e) != len(coords):
        e = np.full(len(coords), float(np.mean(e)) if len(e) else 0.0)
    return e


def solve(roads: list, lines: list, dem, c3: dict, log=print, pin=None, snap=None, floor=None) -> dict:
    """``roads`` the (seq, feature) the solver raises; ``lines`` every road as (seq, kind, coords, layer, bridge,
 tunnel, elev_m) for what they cross; ``pin(seq, xz)`` the published deck heights of a road's vertices (NaN where
 none), or None; ``floor(seq, xz)`` heights a road's vertices stand at least at (-inf where none), or None;
 ``snap(seq, xz)`` a deck road's vertices laid on its bridge's line and its published width (C05,
 ``bridges.Plan.snap``), or None. Returns {seq: {"xz", "y", "base", "bridge", "tunnel", "deck", "layer", "pinned",
 "width"}} (width None but where a bridge publishes it)."""
    clearance, water_deck = float(c3["clearance_m"]), float(c3["water_deck_m"])
    gap, grade = float(c3["deck_gap_m"]), float(c3["max_grade"])
    feats = []
    for seq, f in roads:
        p = f["properties"]
        c = np.asarray(f["geometry"]["coordinates"], dtype=np.float64)
        if len(c) < 2:
            continue
        xz, base = densify(c, _elev(c, p.get("elev_m")))
        width = None
        if snap is not None:
            xz, width = snap(seq, xz)
        feats.append({"seq": seq, "xz": xz, "base": base, "bridge": bool(p.get("bridge")), "width": width,
                      "tunnel": bool(p.get("tunnel")), "deck": p.get("deck"), "layer": layer_of(p)})
    # one vertex graph over every solved road; ends that meet (within half a metre) are one node
    starts = np.cumsum([0] + [len(f["xz"]) for f in feats])
    N = int(starts[-1])
    XZ = np.concatenate([f["xz"] for f in feats])
    base = np.concatenate([f["base"] for f in feats])
    val = base.copy()
    pinned = np.full(N, np.nan)
    if pin is not None:
        for j, f in enumerate(feats):
            pinned[starts[j]:starts[j + 1]] = pin(f["seq"], f["xz"])
    fixed = np.isfinite(pinned)
    least = np.full(N, -np.inf)
    if floor is not None:
        for j, f in enumerate(feats):
            least[starts[j]:starts[j + 1]] = floor(f["seq"], f["xz"])
    val[fixed] = pinned[fixed]
    nbr: list[list] = [[] for _ in range(N)]
    for j, f in enumerate(feats):
        s = starts[j]
        d = np.hypot(*np.diff(f["xz"], axis=0).T)
        for i, dd in enumerate(d):
            nbr[s + i].append((s + i + 1, float(dd)))
            nbr[s + i + 1].append((s + i, float(dd)))
    ends: dict = {}
    for j, f in enumerate(feats):
        for v in (starts[j], starts[j + 1] - 1):
            key = (round(XZ[v, 0] * 2), round(XZ[v, 1] * 2))
            ends.setdefault(key, []).append(int(v))
    for vs in ends.values():
        for a in vs:
            for b in vs:
                if a != b:
                    nbr[a].append((b, 0.0))

    def at(j: int, s_along: float) -> float:
        f = feats[j]
        return float(np.interp(s_along, along(f["xz"]), val[starts[j]:starts[j + 1]]))

    # what each solved road crosses: every road line, by an STR tree
    geoms, info = [], []
    solved_of = {f["seq"]: j for j, f in enumerate(feats)}
    for seq, kind, coords, layer, bridge, tun, elev in lines:
        c = np.asarray(coords, dtype=np.float64)
        if len(c) < 2:
            continue
        geoms.append(LineString(c))
        info.append((seq, layer, bridge, tun, _elev(c, elev)))
    tree = shapely.STRtree(geoms)
    raised = [j for j, f in enumerate(feats) if not f["tunnel"] and (f["bridge"] or f["layer"] > 0)]
    has_pin = {j for j in range(len(feats)) if fixed[starts[j]:starts[j + 1]].any()
               or np.isfinite(least[starts[j]:starts[j + 1]]).any()}
    order = sorted(raised, key=lambda j: feats[j]["layer"])
    # bridges over water
    bridge_v = np.concatenate([np.arange(starts[j], starts[j + 1]) for j in raised]) if raised else np.zeros(0, int)
    wet = np.zeros(N, dtype=bool)
    if len(bridge_v):
        g = dem.sample(XZ[bridge_v, 0], XZ[bridge_v, 1])
        wet[bridge_v[g <= 0.05]] = True
    upper = [j for j, f in enumerate(feats) if f["deck"] == "upper"]
    lower = np.concatenate([np.arange(starts[j], starts[j + 1]) for j, f in enumerate(feats) if f["deck"] == "lower"] or [np.zeros(0, int)])
    crossings = 0
    for rnd in range(3):
        lb = val.copy()
        lb[wet] = np.maximum(lb[wet], water_deck)
        for j in order:
            f = feats[j]
            line = LineString(f["xz"])
            # (C11: and a road passing within NEAR_M of it, not drawn crossing: the two lines a metre or two apart at the
            # point one runs under the other, I-280 over Selby Street, 1.9 m apart, so no clearance was ever given)
            for q in tree.query(line.buffer(NEAR_M)):
                seq, layer, bridge, tun, elev = info[q]
                if seq == f["seq"] or tun:
                    continue
                if not (layer < f["layer"] or (layer == f["layer"] and f["bridge"] and not bridge)):
                    continue
                other = geoms[q]
                cut = line.intersection(other)
                pts = [cut] if isinstance(cut, Point) else [g for g in getattr(cut, "geoms", []) if isinstance(g, Point)]
                pairs = [(pt, pt) for pt in pts]
                if not pts and cut.is_empty and line.distance(other) < NEAR_M:
                    pa, pb = shapely.ops.nearest_points(line, other)
                    # (only one that runs across it there, NEAR_DEG and more: never one beside it, a frontage road, a
                    # converging slip road, a street's second drawing)
                    if _angle(line, line.project(pa), other, other.project(pb)) >= NEAR_DEG:
                        pairs = [(pa, pb)]
                for pt, po in pairs:
                    s = line.project(pt)
                    so = other.project(po)
                    # (two roads that meet end to end are a junction, not a crossing: skipped; C11: but a crossing near
                    # only one of the two roads' ends is a crossing still, a piece of one ending just at the other:
                    # I-280's viaduct over Selby Street, where Selby's piece ends under it, was skipped so, 2 m over it)
                    near_end = s < 2 or s > line.length - 2
                    other_end = so < 2 or so > other.length - 2
                    if near_end and other_end:
                        continue
                    if seq in solved_of:
                        y_other = at(solved_of[seq], so)
                    else:
                        y_other = float(np.interp(so, along(np.asarray(other.coords)), elev))
                    seg = along(f["xz"])
                    i = int(np.searchsorted(seg, s))
                    for v in (starts[j] + max(0, i - 1), starts[j] + min(len(seg) - 1, i)):
                        lb[v] = max(lb[v], y_other + clearance)
                    crossings += 1 if rnd == 0 else 0
        if len(lower):
            for j in upper:
                vs = np.arange(starts[j], starts[j + 1])
                d = np.hypot(XZ[vs, 0][:, None] - XZ[lower, 0][None, :], XZ[vs, 1][:, None] - XZ[lower, 1][None, :])
                near = d.argmin(1)
                # not a real bridge's deck (C05): its published profile sets its gap
                ok = (d[np.arange(len(vs)), near] < 25.0) & ~fixed[vs] & ~np.isfinite(least[vs])
                lb[vs[ok]] = np.maximum(lb[vs[ok]], val[lower[near[ok]]] + gap)
        lb = np.maximum(lb, least)
        lb[fixed] = pinned[fixed]
        src = (lb > val + 1e-3) | (fixed & (rnd == 0))
        val = np.maximum(val, lb)
        val[fixed] = pinned[fixed]
        # fall back to the ground no steeper than the grade, along each road and into the roads joined to it
        heap = [(-val[v], int(v)) for v in np.flatnonzero(src)]
        heapq.heapify(heap)
        while heap:
            nv, u = heapq.heappop(heap)
            if -nv < val[u] - 1e-9:
                continue
            for w, d in nbr[u]:
                cand = val[u] - grade * d
                if cand > val[w] + 1e-3 and not fixed[w]:
                    val[w] = cand
                    heapq.heappush(heap, (-cand, w))
        log(f"levels round {rnd + 1}: {int(src.sum())} vertices lifted by a rule")
    out = {}
    for j, f in enumerate(feats):
        y = val[starts[j]:starts[j + 1]]
        if not (f["bridge"] or f["tunnel"] or j in has_pin) and float((y - f["base"]).max()) < 0.05:
            continue
        out[f["seq"]] = {"xz": f["xz"], "y": y.copy(), "base": f["base"], "bridge": f["bridge"],
                         "tunnel": f["tunnel"], "deck": f["deck"], "layer": f["layer"],
                         "pinned": fixed[starts[j]:starts[j + 1]].copy(), "width": f["width"]}
    log(f"levels: {len(out)} of {len(feats)} roads raised or bridged, {crossings} crossings under bridges")
    return out


JOINED_M = 120.0  # C11: how far out from a solved road's end its joined streets join the solver (one link or two)


def joined(lines: list, roads: list, reach: float = JOINED_M) -> list:
    """C11: the streets joined to the solved roads' ends (within half a metre), and on from those up to ``reach``
 metres out, as (seq, feature) with the properties the solver reads: solved with them, a raised road's end falls to
 the ground along the street it meets (no steeper than the grade) rather than meeting it with a step. A street the
 solver lifts nothing stays on the ground (``solve`` leaves it out)."""
    solved = {seq for seq, _ in roads}
    key = lambda q: (round(float(q[0]) * 2), round(float(q[1]) * 2))  # noqa: E731
    by_end: dict = {}
    for i, (seq, kind, coords, layer, bridge, tun, elev) in enumerate(lines):
        if kind == "street" and seq not in solved and not tun and len(coords) >= 2:
            for q in (coords[0], coords[-1]):
                by_end.setdefault(key(q), []).append(i)
    frontier = []
    for seq, f in roads:
        p = f.get("properties") or {}
        if p.get("tunnel"):
            continue
        c = f["geometry"]["coordinates"]
        if len(c) >= 2:
            frontier += [(key(c[0]), 0.0), (key(c[-1]), 0.0)]
    picked: dict = {}
    while frontier:
        k, dist = frontier.pop()
        for i in by_end.get(k, []):
            seq, kind, coords, layer, bridge, tun, elev = lines[i]
            if seq in picked:
                continue
            picked[seq] = i
            length = float(np.hypot(*np.diff(np.asarray(coords, dtype=float), axis=0).T).sum())
            if dist + length < reach:
                for q in (coords[0], coords[-1]):
                    if key(q) != k:
                        frontier.append((key(q), dist + length))
    out = []
    for seq, i in picked.items():
        _, kind, coords, layer, bridge, tun, elev = lines[i]
        out.append((seq, {"geometry": {"coordinates": coords},
                          "properties": {"kind": kind, "elev_m": elev, "layer": layer, "bridge": bridge, "tunnel": tun}}))
    return out
