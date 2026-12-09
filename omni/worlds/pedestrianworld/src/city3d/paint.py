# the lane paint of the real Midtown: lane lines, stop lines, one-way arrows, red bus lanes with BUS ONLY, green bike lanes with the bike symbol, from the frozen 2D map's lanes
"""``build_paint(M, H, out)`` paints the 2D map's lanes (the frozen release: each street piece's ``section``, its
``lane_line``, ``bus_lane`` and ``bike_lane`` features) on the 3D roads, three merged files per 200 m tile:

| file | layer | what |
|---|---|---|
| ``paint.bin`` | ``real-paint`` | double yellow centre lines on two-way streets, dashed white lines between lanes (3 m on, 9 m off), solid white edges beside parking, bus and bike lanes, stop lines at signalled crossings, an arrow in each lane of a one-way street |
| ``buslanes.bin`` | ``real-bus-lanes`` | DOT's bus lanes, terracotta red where DOT says red, with BUS ONLY in the lane |
| ``bikelanes.bin`` | ``real-bike-lanes`` | DOT's bike lanes in green with the bike symbol; a protected lane's buffer hatched in white |

The 2D map lays each street's lanes out from its centreline as if it ran down the middle of its roadbed; here each
piece's lanes are fitted to the roadbed as drawn (its two kerbs measured across it at a quarter, a half and three
quarters of its length, the bands stretched or shifted between them), so a lane at the kerb is at the kerb.
Everything is then clipped to the drawn roadbed less the crossings, the medians and the car-free plazas, so no paint
lies on a pavement, a zebra or a plaza, and draped on the ground a hair above the road. The letters and the bike symbol are
shapes made here (a small block font, circles and bars), no textures. Unlit, light baked as everything else."""
from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.affinity import rotate, scale, translate
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box

try:  # the 3D build runs with src/ on its path (scripts/build_city3d.py), the harness as the pedestrianworld package
    from street_ids import StreetPieceIds
except ImportError:  # pragma: no cover
    from ..street_ids import StreetPieceIds
from .mesh import Meshes, as_geom, polygons, srgb, union

WHITE, YELLOW = srgb("#e9e6dc"), srgb("#e2b93b")
BUS_RED = srgb("#a5503c")  # terracotta, as NYC paints its bus lanes
GREEN, GREEN_DARK = srgb("#4f8f55"), srgb("#3f7546")
LIFT = {"fill": 0.012, "line": 0.022, "mark": 0.03}  # above the road: fills under lines under markings
DASH, GAP = 3.0, 9.0   # NYC's broken lane line: 10 ft painted, 30 ft gap

# a block font of 3 by 5 cells, enough for BUS ONLY: each letter's filled cells, row 0 at the top
FONT = {
    "B": ["XX.", "X.X", "XX.", "X.X", "XX."], "U": ["X.X", "X.X", "X.X", "X.X", "XXX"],
    "S": ["XXX", "X..", "XXX", "..X", "XXX"], "O": ["XXX", "X.X", "X.X", "X.X", "XXX"],
    "N": ["X.X", "XXX", "XXX", "X.X", "X.X"], "L": ["X..", "X..", "X..", "X..", "XXX"],
    "Y": ["X.X", "X.X", ".X.", ".X.", ".X."],
}


def word(text: str, cell_w: float, cell_h: float):
    """A word as one shape in a local frame: x across the lane (left to right as read), y along it (y grows toward
 the reader, so the word reads from a car coming up the lane)."""
    cells = []
    x = 0.0
    for ch in text:
        rows = FONT.get(ch)
        if rows:
            for r, row in enumerate(rows):
                for c, on in enumerate(row):
                    if on == "X":
                        cells.append(box(x + c * cell_w, r * cell_h, x + (c + 1) * cell_w, (r + 1) * cell_h))
            x += 4 * cell_w
        else:
            x += 2 * cell_w
    g = union(cells)
    return translate(g, -x / 2 + cell_w / 2, -2.5 * cell_h)


def bike_symbol(size: float = 1.6):
    """The bike lane's rider-less bicycle: two wheels and a frame, about ``size`` metres long, local frame as word."""
    r = size * 0.2
    wheel = lambda cx: Point(cx, 0).buffer(r, 12).difference(Point(cx, 0).buffer(r * 0.72, 12))  # noqa: E731
    a, b = -size * 0.32, size * 0.32
    frame = union([LineString([(a, 0), (-size * 0.05, -size * 0.25), (b * 0.7, -size * 0.25), (b, 0)]).buffer(0.05),
                   LineString([(-size * 0.05, -size * 0.25), (0.02, 0)]).buffer(0.05),
                   LineString([(b * 0.7, -size * 0.25), (b * 0.85, -size * 0.4)]).buffer(0.05)])
    g = union([wheel(a), wheel(b), frame])
    return rotate(g, 90, origin=(0, 0))  # the bike along the lane


def arrow(length: float = 4.0, width: float = 0.9):
    """A straight-ahead arrow along +y (local frame), its head at +y."""
    shaft = box(-0.12, -length / 2, 0.12, length / 2 - 1.3)
    head = Polygon([(-width / 2, length / 2 - 1.3), (width / 2, length / 2 - 1.3), (0, length / 2)])
    return union([shaft, head])


def place(shape, at, along):
    """A local-frame shape (y along the lane) set at a point with the lane's unit direction ``along`` (x, z)."""
    ang = math.degrees(math.atan2(along[1], along[0])) - 90.0
    return translate(rotate(shape, ang, origin=(0, 0)), at[0], at[1])


def along_at(line, t: float, ahead: float = 1.0, behind: float = 0.0):
    """The point ``t`` metres along a line and the line's unit direction there, from ``behind`` metres back to
 ``ahead`` metres on (each held to the line's ends): (point, (dx, dz) as an array)."""
    c = line.interpolate(t)
    q = line.interpolate(min(line.length, t + ahead))
    r = line.interpolate(max(0.0, t - behind)) if behind else c
    d = np.array([q.x - r.x, q.y - r.y])
    return c, d / (np.hypot(*d) or 1.0)


def dashes(line: LineString, on: float = DASH, off: float = GAP) -> list:
    out, s, L = [], off / 2, line.length
    while s < L:
        e = min(L, s + on)
        if e - s > 0.3:
            out.append(shapely.ops.substring(line, s, e))
        s += on + off
    return out


def strip(line, width: float):
    return line.buffer(width / 2, cap_style="flat", join_style="mitre", mitre_limit=2.0)


def fit_streets(M, road) -> dict:
    """Each painted street piece (by the id the 2D map's lanes name it with, ``of``) with its painted stretch and the
 map from the 2D map's offsets to offsets between the drawn kerbs: {id: (core, offset -> offset, scale, props)}."""
    import shapely.ops

    out = {}
    piece_id = StreetPieceIds()  # the release's own naming of its street pieces (src/street_ids.py)
    shapely.prepare(road)
    for f in M.of("street"):
        p = f["properties"]
        sid = piece_id(p.get("id"))
        if not p.get("section") or p.get("paint_to_m") is None:
            continue
        line = as_geom(f["geometry"])
        W = float(p.get("width_m") or 0)
        if W <= 0 or line.length < 2:
            continue
        lefts, rights = [], []
        for frac in (0.25, 0.5, 0.75):
            c, d = along_at(line, frac * line.length, 0.5, 0.5)
            n = np.array([-d[1], d[0]])  # right of the line (x east, z south)
            probe = LineString([(c.x - n[0] * W, c.y - n[1] * W), (c.x + n[0] * W, c.y + n[1] * W)])
            cut = probe.intersection(road)
            parts = [g for g in getattr(cut, "geoms", [cut]) if g.geom_type == "LineString" and not g.is_empty]
            here = [g for g in parts if g.distance(c) < 0.6]
            if not here:
                continue
            xs = [float((np.array(pt) - np.array([c.x, c.y])) @ n) for pt in here[0].coords]
            lefts.append(min(xs))
            rights.append(max(xs))
        kl, kr = (float(np.median(lefts)), float(np.median(rights))) if lefts else (-W / 2, W / 2)
        if not (0.5 * W <= kr - kl <= 1.5 * W):
            kl, kr = -W / 2, W / 2
        core = shapely.ops.substring(line, p["paint_from_m"], p["paint_to_m"])
        k = (kr - kl) / W
        out[sid] = (core, (lambda o, kl=kl, W=W, k=k: kl + (o + W / 2) * k), k, p)
    return out


def build_paint(M, H, out, tile_m: float = 200.0) -> dict:
    """The three paint layers' merged meshes and their counts."""
    import shapely.ops  # noqa: F401  (substring)

    road = union([as_geom(f["geometry"]) for f in M.of("area", "road")])
    holes = [as_geom(f["geometry"]).buffer(0.3) for f in M.of("area", "crossing")]
    holes += [as_geom(f["geometry"]) for f in M.of("area", "pedestrian_plaza")]
    holes += [as_geom(f["geometry"]) for f in M.of("area", "median")]
    paintable = road.difference(union(holes)) if holes else road
    shapely.prepare(paintable)
    layers = {k: Meshes(tile_m) for k in ("paint", "bus", "bike")}
    counts = {k: 0 for k in ("centre", "divider", "edge", "stop", "arrow", "bus_lane", "bus_only", "bike_lane",
                             "bike_symbol", "buffer_hatch", "fitted")}
    fits = fit_streets(M, road)
    counts["fitted"] = len(fits)

    def refit(f):
        """A lane feature's line on its street's lanes as fitted to the drawn roadbed, and the width scale."""
        p = f["properties"]
        fit = fits.get(p.get("of"))
        line = as_geom(f["geometry"])
        if fit is None:
            return line, 1.0
        core, mp, k, _sp = fit
        if p.get("offset_m") is not None:
            # shapely's left is the plan's right: x east and z south turn its axes over
            return core.offset_curve(mp(float(p["offset_m"]))), k
        # a stop line: each end moved to its fitted offset across the street
        pts = []
        for x, z in line.coords:
            c, d = along_at(core, core.project(Point(x, z)), 0.5, 0.5)
            n = np.array([-d[1], d[0]])
            o = float((np.array([x, z]) - np.array([c.x, c.y])) @ n)
            pts.append(tuple(np.array([c.x, c.y]) + n * mp(o)))
        return LineString(pts), k

    def drape(layer: str, g, lift: str, colour) -> None:
        g = g.intersection(paintable) if not paintable.contains(g) else g
        for p in polygons(g):
            if p.area < 0.02:
                continue
            layers[layer].drape(p, H, LIFT[lift], colour, cell=8.0)

    for f in M.of("lane_line"):
        p = f["properties"]
        sub = p.get("lane_line")
        line, _k = refit(f)
        if line.length < 0.5:
            continue
        if sub == "centre":
            for off in (-0.13, 0.13):
                drape("paint", strip(line.offset_curve(off), 0.11), "line", YELLOW)
        elif sub == "divider":
            for d in dashes(line):
                drape("paint", strip(d, 0.13), "line", WHITE)
        elif sub == "edge":
            drape("paint", strip(line, 0.13), "line", WHITE)
        elif sub == "stop":
            drape("paint", strip(line, 0.6), "mark", WHITE)
        counts[sub] = counts.get(sub, 0) + 1

    # one-way arrows: in each lane of a one-way piece, 14 m before its paint ends (and again mid-block when long)
    for core, mp, _k, p in fits.values():
        if p.get("trafdir") not in ("FT", "TF"):
            continue
        L = core.length
        s = 1 if p["trafdir"] == "FT" else -1
        spots = [L - 14.0 if s > 0 else 14.0] + ([L / 2] if L > 110 else [])
        for band in p["section"]:
            if band["use"] != "travel":
                continue
            mid = mp((band["from"] + band["to"]) / 2)
            for t in spots:
                if not (3 < t < L - 3):
                    continue
                c, d = along_at(core, t)
                at = (c.x - d[1] * mid, c.y + d[0] * mid)  # right of the line by the lane's offset
                drape("paint", place(arrow(), at, tuple(d * s)), "mark", WHITE)
                counts["arrow"] += 1

    fitted = []  # each bus and bike lane where it is painted, for the hover card's records
    for f in M.of("bus_lane"):
        p = f["properties"]
        line, k = refit(f)
        fitted.append((f, line))
        if line.length < 2:
            continue
        w = float(p.get("width_m") or 3.4) * k
        red = bool(p.get("red"))
        if red:  # DOT's red lanes are painted; its lanes with no colour carry only their words
            drape("bus", strip(line, w - 0.2), "fill", BUS_RED)
        counts["bus_lane"] += 1
        # BUS ONLY every 45 m, read by a driver coming up the lane (the lane's direction: dir along the piece)
        sgn = 1 if (p.get("dir") or 1) > 0 else -1
        L = line.length
        cell = min(0.42, (w - 0.7) / 15.0)  # ONLY is 15 cells wide: the word fits its lane with a margin
        for t in np.arange(12.0, L - 6.0, 45.0):
            c, d = along_at(line, t)
            d = d * sgn
            for k, text in enumerate(("BUS", "ONLY")):  # BUS nearer the driver, ONLY beyond, read as he comes up
                at = (c.x + d[0] * (k * 4.2), c.y + d[1] * (k * 4.2))
                # the font's rows run down its local y and place turns local x to the driver's left: both flipped
                drape("bus", place(scale(word(text, cell, 0.75), -1, -1, origin=(0, 0)), at, tuple(d)), "mark", WHITE)
            counts["bus_only"] += 1

    for f in M.of("bike_lane"):
        p = f["properties"]
        line, k = refit(f)
        fitted.append((f, line))
        if line.length < 2:
            continue
        kind = p.get("bike_lane")
        w = float(p.get("width_m") or 0) * k
        if kind in ("protected", "painted") and w > 0:
            drape("bike", strip(line, w - 0.15), "fill", GREEN)
            counts["bike_lane"] += 1
        sgn = 1 if (p.get("dir") or 1) > 0 else -1
        L = line.length
        for t in np.arange(10.0, L - 4.0, 40.0):
            c, d = along_at(line, t)
            d = d * sgn
            drape("bike", place(bike_symbol(1.5 if w > 1.5 or kind == "shared" else 1.2), (c.x, c.y), tuple(d)), "mark",
                  WHITE)
            counts["bike_symbol"] += 1

    # a protected lane's buffer, hatched: the section's buffer bands, diagonal white bars every 2.5 m
    for line, mp, _k, p in fits.values():
        if line.length < 3:
            continue
        for band in p["section"]:
            if band["use"] != "buffer":
                continue
            lo, hi = mp(band["from"]), mp(band["to"])
            area = strip(line.offset_curve((lo + hi) / 2), hi - lo)  # shapely's left: the plan's right
            bars = []
            for t in np.arange(1.0, line.length - 0.5, 2.5):
                c, d = along_at(line, t, 0.5)
                n = np.array([-d[1], d[0]])
                m = np.array([c.x, c.y]) + n * (lo + hi) / 2
                e1, e2 = m - n * (hi - lo) - d * 0.6, m + n * (hi - lo) + d * 0.6
                bars.append(LineString([tuple(e1), tuple(e2)]).buffer(0.09, cap_style="flat"))
            drape("bike", union(bars).intersection(area), "line", WHITE)
            counts["buffer_hatch"] += 1

    files = {"paint": "paint.bin", "bus": "buslanes.bin", "bike": "bikelanes.bin"}
    info = {}
    for k, m in layers.items():
        if not m.pos:
            continue
        i = m.write(out / files[k])
        i.update(tile_m=m.tile_m)
        info[k] = i
    return {"layers": info, "counts": counts, "fitted": fitted}
