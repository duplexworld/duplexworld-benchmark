# C06, the Bay Area's road network for moving traffic: links per direction with lanes, speeds and heights, junctions, turns, stop lines, signals, stop signs, merges and crossings, cut into the 2048 m blocks
"""``build_network(S, levels, crossings, ring, parts)`` turns the frozen map's drivable roads (release
``map2d``, through ``release.split``) into the road network the page's traffic drives (``web/src/real/roadnet.js``
reads it), written as one file per 2048 m block of C04's grid (``network/<i>_<k>.json``), so the page loads only the
blocks near the focus. Modelled on NYC World's N13 builder (tag ``N13-moving-life``, commit 5b96ada,
``src/city3d/network.py``: its links per direction, junction clusters, zebra ends, stop lines, turns and dead ends),
rewritten for California's map, a region of OSM edges and C02's lines:

| piece | how |
|---|---|
| roads | every freeway, highway and ramp, and every public street a car may use (OSM's motorway to living_street classes, C02's DataSF streets open to cars, C02's roadways of those classes); not service roads, paths, busways or car-free streets |
| pieces | the region's OSM edges as the map splits them (at their junction nodes); C02's lines (no node ids) split wherever another road's vertex meets them, and the pieces of C02's lines past their part's edge left to the region's own edges there (as C03 owns them, by the middle) |
| junctions | piece ends on one OSM node, or within 1.5 m on the same level (their heights within 2.5 m); a loose end of C02's lines and one of the region's within 8 m of each other at a part's edge joined; junctions joined by a piece shorter than 24 m one junction (a dual carriageway's crossing, no wider than 45 m, their heights within 4 m), as NYC World's |
| links | one per direction of travel (the map's forward and backward lanes), pieces through a point where nothing happens joined (up to 1.5 km); the lanes as C04 draws them (the carriageway evenly split, forward lanes right of the line), kerb side first, at most 8; OSM ``turn:lanes`` of the piece that reaches the junction, where they match |
| heights | each point's height from C04's level solver (``levels.py``): a bridge, tunnel or pinned deck (C05) at its solved height, a road the solver lifted at its lift over the ground, the rest on the ground; and every point's height in metres for telling levels apart |
| speeds | a ramp's advisory speed where tagged, else OSM ``maxspeed`` (mph, a bare number km/h), else ``DEFAULT_MPH`` by class; and the speed each link's own sharpest bend allows (a side pull of 2.5 m/s2), so a loop ramp is taken slowly |
| turns | as NYC World's: straight, right, left by the angle; no U-turn but at the dead end of a two-way street; no left turn across a stream of its own road coming the other way |
| control | a junction with one of the map's signals within 20 m is signalled (its approaches grouped by road, the major road first); a stop sign stops the approach whose last 25 m it stands nearest (every approach, where it stands on the junction's own point); where a freeway or highway meets a ramp with no signal, the through road goes on and the ramp gives way; else the approaches take turns |
| crossings | in the three downtowns, every crossing the walk network paints (``walk.downtown_crossings``) is a zebra at the end of the street it lies on (one in a piece's middle splits it there), never on a freeway, ramp, bridge or a road lifted over the ground; its width is the walk across, the crossing's extent across the road |
| exits | a link with nowhere to go on ending within 30 m of the area's outline: cars leave the map there; any other one-way dead end is dropped, and so is what leads only into it |

Everything is in plan metres (x east, z south). Offsets across a link are metres to the right of its travel."""
from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
import shapely.ops
from shapely.geometry import LineString, Point, Polygon

from . import geom as G
from .levels import STEP as LEVEL_STEP
from .mesh import polygons

MPH = 0.44704
DRIVE = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link",
         "tertiary", "tertiary_link", "unclassified", "residential", "living_street"}
# the default speed where the map has no maxspeed (mph), by OSM class (decided under the delegated
# calls; the sources in): California Vehicle Code 22349(a) 65 mph on a freeway,
# 22352(a)(2)(B) 25 mph in a business or residential district; the expressways (trunk) and arterials at the value the
# map's own tags most often give them (45 and 35 mph); ramps 45 mph (ours, where no advisory is tagged)
DEFAULT_MPH = {"motorway": 65, "trunk": 45, "motorway_link": 45, "trunk_link": 45, "primary": 35, "primary_link": 35,
               "secondary": 35, "secondary_link": 35, "tertiary": 25, "tertiary_link": 25, "unclassified": 25,
               "residential": 25, "living_street": 25, None: 25}
RANK = {"motorway": 9, "trunk": 8, "primary": 6, "secondary": 5, "motorway_link": 4, "trunk_link": 4, "tertiary": 4,
        "primary_link": 3, "secondary_link": 3, "tertiary_link": 2, "unclassified": 2, "residential": 1,
        "living_street": 0, None: 1}
FAST = {"motorway", "trunk"}                       # through roads at a merge
RAMPS = {"motorway_link", "trunk_link"}
SNAP_M = 1.5           # piece ends this close, on one level, are one point
LEVEL_M = 2.5          # and on one level when their heights are this close
SEAM_M = 8.0           # a loose end of C02's lines and one of the region's this close are joined
CLUSTER_M = 24.0       # junctions joined by a piece shorter than this are one junction (NYC World's)
CLUSTER_SPAN_M = 45.0  # and no wider than this
SIGNAL_M = 20.0        # one of the map's signals this close to a junction controls it (NYC World's)
STOP_SIGN_M = 25.0     # a stop sign this close to an approach's end stops it (NYC World's)
STOP_LINE_SIDE_M = 10.0  # and this close to its line
STOP_BACK = 1.2        # a stop line stands this far before its zebra (NYC World's)
CLEAR_MIN = 3.0        # with no zebra, this far before the crossing road's side (NYC World's)
MID_BLOCK_M = 28.0     # a crossing further than this from both ends of a piece is mid-block: the piece splits there
EXIT_M = 30.0          # a link ending this close to the area's outline with nowhere to go on is an exit
MERGE_MAX_M = 1500.0   # pieces joined into one link up to this long
LANE_MIN = 2.8         # lanes closer than this are one (a bus is 2.55 m wide; NYC World's)
MERGE_BACK_M = 90.0    # a ramp's stop line pulled back at most this far to stand clear of the through road
MAX_LANES = 8          # lanes a link may have (the traffic engine keeps eight lane lists a link)
GROUND_LIFT_M = 2.0    # a road lifted more than this over the ground (a flyover, its ramps) has no zebra
CLUSTER_LEVEL_M = 4.0  # junction points joined into one stand within this of each other's height
ALL_WAY_M = 3.0        # a stop sign this close to a junction's point stops every approach
SIDE_PULL = 2.5        # m/s2 of side pull a bend's speed allows (the engine's turns too)
MIN_SEG_M = 0.05  # m: the shortest segment a link's line keeps (make_links)
CURVE_STEP_M = 15.0    # a link's bends measured over points this far apart
ZEBRA_REACH_M = 35.0   # a zebra belongs to a link end within this
KERB_GAP_M = 0.3       # a street's kerb this far past its carriageway (a roadway has none)
QUIET_ZEBRA_M = 6.0    # a point with a crossing this close is not one where nothing happens
U_TURN_DOT = -0.6      # moves sharper than this (the cosine of the angle between the ways) are U-turns
STRAIGHT_DOT = 0.82    # and gentler than this straight on (NYC World's)
OPPOSED_DOT = 0.7      # an approach of the same road this nearly opposite is its stream coming the other way
ONE_LINE_DEG = 15.0    # two roads' approaches within this of opposite lie along one line (one group)
ONE_WAY_DOT = 0.7      # a group whose approaches all run within this of its mean runs one way
# C08 : two links of opposite ways meeting at one junction in a narrow V, their lanes
# over each other near it (a dual carriageway's two one-way ways joined at one point, the Alemany interchange's San Bruno
# Avenue slip roads): each link's lanes are offset away from the other's near the junction (vee_tapers)
BEND_DEG = 40.0        # C08: a link of two or more lanes turning more than this at one of its own points (its heading over
BEND_REACH_M = 5.0     # this far either side) is cut there into two links meeting at a junction of their own (split_bends)
BEND_ROOM_M = 10.5     # if each piece keeps this much beside its ends (C11: a fire truck's 10 m and more, its size in
                       # web/src/traffic/kinds.js; C08's 6 m let a
                       # fire truck stand on a 6.3 m piece with its tail over the line behind: Stockton Street's corner)
CROSS_LEVEL_M = 2.0    # C08: two links crossing with no junction between them, their heights there this close (or both at
                       # the ground's own level), meet: a crossing the traffic gives way at (blind_crossings)
VEE_DEG = 30.0         # one link leaving a junction within this of the way another came in by forms a V with it
DOUBLE_M, DOUBLE_ALONG_M = 8.0, 20.0  # C08: two drawings of one street, within this of each other this far out (drop_doubles)
DOUBLE_REDIRECT_M = 12.0  # C11: a way into the second drawing goes into the first instead when its start is this near
VEE_STEP, VEE_FAR = 3.0, 60.0  # their lanes compared every this many metres from the junction, out to this far
VEE_ALONG = 4.0        # and the two points compared no further apart than this along the first link's way
VEE_ROOM = 0.3         # metres kept between the two links' lanes' edges
VEE_TAPER = 12.0       # the offset comes in over this many metres beyond the stretch they overlap
# C11 : where one-way links come into one junction and all go straight on into one link
# whose lanes are the sum of theirs (OSM's lanes implying an added lane: an acceleration lane), each keeps its own lanes
# of the link beyond, side by side as they lie, nobody giving way (join_lanes); and where a link's lanes go straight on
# into fewer, the lanes that end do so TAPER_END_M before its line, their cars moving over on the way (lane_tapers)
CORRIDOR_M = 2500.0    # C11: how far from a junction a road's links count as its corridor there (ours: at 1500 m
                       # Montgomery Street's 1,950 m outweighed Pine Street's 1,910 at their crossing; at 2500 m 2,921)
JOIN_POINT_M = 3.0     # a join's links end within this of the link beyond's start
JOIN_ALIGN_M = 4.0     # a join's link coming in ends with this much straight along the way on (align_end)
ALIGN_DOT = 0.9995     # (about 1.8 degrees: nearer than this it is left as it is)
POINT_LISTS = ("y", "dy")  # a link's lists kept point by point, beside its points
JOIN_LOOK_M = 25.0     # how far back from the junction the joining links' sides are compared (ours, as the four below)
JOIN_FAR_M = 250.0     # the stretch the joining links' lanes are set side by side over, at most
TAPER_END_M = 25.0     # a lane that ends does so this far before its link's line (room to finish moving over)
TAPER_MIN_M = 45.0     # on a link at least this long from its start to its line; shorter ones keep the old merge
JOIN_HOLD_PAST_M = 6.0  # a join's lane set over is held this far past the last point the links run beside each other
TAPER_START_M = 5.0    # and a lane that ends does so at least this far into its link


def unit(v) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    n = float(np.hypot(*v))
    return v / n if n > 1e-9 else np.array([1.0, 0.0])


def speed_mph(text) -> float | None:
    """OSM's maxspeed as mph: "35 mph", "40 mph;35 mph" (the first), a bare number in km/h (OSM's own unit)."""
    if text is None:
        return None
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kmh)?", str(text))
    if not m:
        return None
    v = float(m.group(1))
    return v if m.group(2) == "mph" else v / 1.609344


def link_mph(p: dict) -> tuple[float, str]:
    """A road's speed (mph) and where it came from: a ramp's advisory speed first (the sign its curve has), then its
 posted limit, then the default for its class."""
    cls = p.get("osm_highway")
    if cls in RAMPS:
        a = speed_mph(p.get("maxspeed_advisory"))
        if a:
            return a, f"osm maxspeed:advisory {p.get('maxspeed_advisory')}"
    v = speed_mph(p.get("maxspeed"))
    if v:
        return v, f"osm maxspeed {p.get('maxspeed')}"
    d = DEFAULT_MPH.get(cls, 25)
    return float(d), f"default for {cls or 'a city street'} ({d} mph)"


def drivable(p: dict) -> bool:
    if p.get("cars") is False:
        return False
    if p.get("kind") == "roadway":
        return p.get("osm_highway") in DRIVE or p.get("osm_highway") is None  # (C02's roadways: not their service ways)
    if p.get("source") == "datasf":
        return True
    return p.get("osm_highway") in DRIVE and p.get("access") not in ("private", "no")


class UF:
    def __init__(self):
        self.p: list[int] = []

    def add(self) -> int:
        self.p.append(len(self.p))
        return len(self.p) - 1

    def find(self, i: int) -> int:
        p = self.p
        while p[i] != i:
            p[i] = p[p[i]]
            i = p[i]
        return i

    def join(self, a: int, b: int) -> None:
        a, b = self.find(a), self.find(b)
        if a != b:
            self.p[max(a, b)] = min(a, b)


class Piece:
    """A stretch of one map road between two points: its line, its per-point heights, its lanes each way."""
    __slots__ = ("seq", "p", "xz", "y", "dy", "lf", "lb", "lane_w", "carriage", "mph", "mph_src", "cls", "name",
                 "ends", "group", "deck", "bridge", "tunnel", "c02", "length")

    def __init__(self, seq, p, xz, y, dy):
        self.seq, self.p, self.xz, self.y, self.dy = seq, p, xz, y, dy
        self.lf, self.lb = G.lanes_of(p)
        # the lanes and carriageway as C04 draws them (src/city3d/block.py road_items: its default lane widths, a
        # roadway's two 1.2 m shoulders)
        self.lane_w = float(p.get("lane_width_m") or (3.6 if p.get("kind") == "roadway" else 3.2))
        w = G.road_width(p)
        self.carriage = max(2.5, min(w, (self.lf + self.lb) * self.lane_w) if p.get("kind") == "street" else w - 2.4)
        self.mph, self.mph_src = link_mph(p)
        self.cls = p.get("osm_highway")
        self.name = str(p.get("name") or p.get("ref") or "")
        self.ends = [-1, -1]
        self.group = "c02" if p.get("c02") else "region"
        self.deck, self.bridge, self.tunnel = p.get("deck"), bool(p.get("bridge")), bool(p.get("tunnel"))
        self.c02 = bool(p.get("c02"))
        self.length = float(np.hypot(*np.diff(xz, axis=0).T).sum())

    @property
    def ground(self) -> bool:
        """A street at the ground, where people cross: not a freeway, ramp, bridge or tunnel, nor lifted over it."""
        return not (self.bridge or self.tunnel or self.cls in FAST or self.cls in RAMPS
                    or np.isnan(self.dy).any() or float(np.max(self.dy, initial=0.0)) > GROUND_LIFT_M)


def lanes_of_piece(pc: Piece, forward: bool, width: float | None = None) -> list[dict]:
    """The lanes driven one way of a piece, kerb side first, as metres right of travel: the carriageway split evenly
 over its lanes, the backward ones on the left of the line (``geom.markings``, the lines C04 paints)."""
    lf, lb = pc.lf, pc.lb
    n = lf + lb
    carriage = width or pc.carriage
    w = carriage / max(1, n)
    left = -n * w / 2
    if forward:
        lats = [left + (lb + lf - 1 - i + 0.5) * w for i in range(lf)]
    else:
        lats = [-(left + (i + 0.5) * w) for i in range(lb)]
    out = [{"lat": round(v, 3), "width": round(w, 2), "use": "travel"} for v in lats]
    # lanes narrower than a wide vehicle are one: the narrowest neighbours join at their middle (NYC World's); and no
    # more than MAX_LANES
    while len(out) > 1:
        gaps = [out[i]["lat"] - out[i + 1]["lat"] for i in range(len(out) - 1)]
        i = int(np.argmin(gaps))
        if gaps[i] >= LANE_MIN and len(out) <= MAX_LANES:
            break
        a, b = out[i], out[i + 1]
        out[i:i + 2] = [{"lat": round((a["lat"] + b["lat"]) / 2, 3), "width": round(a["width"] + b["width"], 2),
                         "use": "travel"}]
    return out


def turn_sets(tag, lanes: list) -> list | None:
    """OSM ``turn:lanes`` per lane, kerb side first, when it tags as many lanes as are driven (NYC World's)."""
    if not tag:
        return None
    parts = str(tag).split("|")
    if len(parts) != len(lanes):
        return None
    out = []
    for raw in reversed(parts):  # OSM lists them left to right; ours run from the kerb (the right)
        kinds = set()
        for t in (raw or "through").split(";"):
            t = t.strip()
            if t in ("left", "slight_left", "sharp_left"):
                kinds.add("left")
            elif t in ("right", "slight_right", "sharp_right"):
                kinds.add("right")
            elif t in ("through", "none", "", "merge_to_left", "merge_to_right", "reverse"):
                kinds.add("straight")
            if t.startswith("slight"):
                kinds.add("straight")
        out.append(sorted(kinds or {"straight"}))
    return out


def end_dir(xz: np.ndarray, at_end: bool, reach: float = 6.0) -> np.ndarray:
    """The line's unit direction over its last (or first) ``reach`` metres, in its own direction."""
    line = LineString(xz)
    L = line.length
    if at_end:
        a, b = line.interpolate(max(0.0, L - reach)), line.interpolate(L)
    else:
        a, b = line.interpolate(0.0), line.interpolate(min(L, reach))
    return unit((b.x - a.x, b.y - a.y))


# ---- the pieces ------------------------------------------------------------------------------------------------------
def vertex_index(coords: np.ndarray) -> np.ndarray:
    """Where each of the map's vertices lands in the level solver's densified line (``levels.densify``)."""
    d = np.hypot(*np.diff(coords, axis=0).T)
    n = np.maximum(1, np.ceil(d / LEVEL_STEP)).astype(int)
    return np.concatenate([[0], np.cumsum(n)])


def heights(coords: np.ndarray, elev, L: dict | None):
    """A road's points (the solver's line where it solved it), each point's height (m) and its lift over the ground
 for drawing (None: drawn at the height itself, a bridge, tunnel or pinned deck), and the map vertices' indices."""
    if L is None:
        e = np.asarray(elev if elev is not None and len(elev) == len(coords) else [0.0] * len(coords), dtype=float)
        return coords, e, np.zeros(len(coords)), np.arange(len(coords))
    xz, y, base = np.asarray(L["xz"], dtype=float), np.asarray(L["y"], dtype=float), np.asarray(L["base"], dtype=float)
    absolute = L["bridge"] or L["tunnel"] or (L.get("pinned") is not None and np.asarray(L["pinned"]).any())
    dy = np.full(len(xz), np.nan) if absolute else y - base
    idx = vertex_index(coords)
    if idx[-1] != len(xz) - 1:  # not the solver's densified line: take it as one stretch
        idx = np.array([0, len(xz) - 1]) if len(coords) == 2 else np.round(np.linspace(0, len(xz) - 1, len(coords))).astype(int)
    return xz, y, dy, idx


def make_pieces(S: dict, levels: dict, parts: list, part_tol: float, log=print) -> tuple[list[Piece], dict]:
    """Every drivable road as pieces between the points where roads meet (C02's lines C02's within ``part_tol`` of
 their part, config map2d.street_edge_tolerance_m, as C03 owns them)."""
    left = defaultdict(int)
    feats = []
    for seq, p, coords in S["drive"]:
        if not drivable(p):
            left["not driven (class, access or car-free)"] += 1
            continue
        c = np.asarray(coords, dtype=float)
        if c.ndim != 2 or len(c) < 2 or float(np.hypot(*np.diff(c, axis=0).T).sum()) < 0.5:
            left["shorter than half a metre"] += 1
            continue
        feats.append((seq, p, c))
    # every vertex of every road, to the decimetre: an inner vertex of a C02 line another road also has is a junction
    key = lambda q: (int(round(q[0] * 10)), int(round(q[1] * 10)))  # noqa: E731
    touch = defaultdict(int)
    for seq, p, c in feats:
        for q in {key(q) for q in c}:
            touch[q] += 1
    part_polys = [Polygon(pt["ring_xz"]).buffer(part_tol) for pt in parts]
    pieces: list[Piece] = []
    for seq, p, c in feats:
        xz, y, dy, idx = heights(c, p.get("elev_m"), levels.get(seq))
        cuts = [0, len(c) - 1]
        if not p.get("from_node"):
            cuts = sorted({0, len(c) - 1} | {i for i in range(1, len(c) - 1) if touch[key(c[i])] >= 2})
        for a, b in zip(cuts, cuts[1:]):
            ia, ib = int(idx[a]), int(idx[b])
            if ib - ia < 1:
                continue
            pc = Piece(seq, p, xz[ia:ib + 1], y[ia:ib + 1], dy[ia:ib + 1])
            if pc.length < 0.5:
                continue
            if pc.c02 and len(cuts) > 2:
                m = LineString(pc.xz).interpolate(0.5, normalized=True)
                if not any(pp.contains(m) for pp in part_polys):
                    left["C02 line past its part (the region's own road there)"] += 1
                    continue
            pieces.append(pc)
    log(f"network: {len(pieces)} pieces from {len(feats)} roads")
    return pieces, dict(left)


def split_at_crossings(pieces: list[Piece], crossings: list) -> list[Piece]:
    """A crossing in the middle of a piece splits it there, so every zebra is at a link's end (NYC World's)."""
    if not crossings:
        return pieces
    tree = shapely.STRtree(crossings)
    out = []
    for pc in pieces:
        if not pc.ground:  # (a freeway or flyover over a crossing does not cross it)
            out.append(pc)
            continue
        line = LineString(pc.xz)
        cuts = []
        for k in tree.query(line, predicate="intersects"):
            hit = line.intersection(crossings[k])
            if hit.is_empty:
                continue
            s = line.project(hit.centroid)
            if MID_BLOCK_M < s < line.length - MID_BLOCK_M:
                cuts.append(s)
        if not cuts:
            out.append(pc)
            continue
        cuts = sorted(set(round(s, 1) for s in cuts))
        bounds = [0.0] + [s for i, s in enumerate(cuts) if not i or s - cuts[i - 1] > 6.0] + [line.length]
        along = G.along(pc.xz)
        for a, b in zip(bounds, bounds[1:]):
            keep = (along > a + 1e-6) & (along < b - 1e-6)
            sa = np.array([np.interp(a, along, pc.xz[:, 0]), np.interp(a, along, pc.xz[:, 1])])
            sb = np.array([np.interp(b, along, pc.xz[:, 0]), np.interp(b, along, pc.xz[:, 1])])
            xz = np.vstack([sa, pc.xz[keep], sb])
            interp = lambda v: np.concatenate([[np.interp(a, along, v)], v[keep], [np.interp(b, along, v)]])  # noqa: E731
            # a drawn lift (dy) is a number at every point, or NaN at every point (drawn at its height)
            dy = np.full(len(xz), np.nan) if np.isnan(pc.dy).all() else interp(pc.dy)
            q = Piece(pc.seq, pc.p, xz, interp(pc.y), dy)
            if q.length >= 0.5:
                out.append(q)
    return out


# ---- the points and junctions ---------------------------------------------------------------------------------------
def join_points(pieces: list[Piece], log=print) -> tuple[UF, list]:
    uf = UF()
    pts = []  # (x, z, y, group, node id or None)
    cell = defaultdict(list)
    by_node = {}
    for pc in pieces:
        for e in (0, 1):
            j = -1 if e else 0
            x, z, y = float(pc.xz[j, 0]), float(pc.xz[j, 1]), float(pc.y[j])
            nid = pc.p.get("to_node" if e else "from_node")
            i = uf.add()
            pts.append((x, z, y, pc.group, nid))
            pc.ends[e] = i
            if nid:
                if nid in by_node:
                    uf.join(i, by_node[nid])
                else:
                    by_node[nid] = i
            k = (int(x // SNAP_M), int(z // SNAP_M))
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for o in cell.get((k[0] + dx, k[1] + dz), ()):
                        ox, oz, oy, _g, onid = pts[o]
                        if nid and onid and nid != onid:
                            continue  # two OSM nodes: OSM says they are apart (a bridge over a road's end)
                        if math.hypot(ox - x, oz - z) <= SNAP_M and abs(oy - y) <= LEVEL_M:
                            uf.join(i, o)
            cell[k].append(i)
    # seams: a loose end of C02's lines and one of the region's within SEAM_M, on one level
    deg = defaultdict(int)
    for pc in pieces:
        for e in (0, 1):
            deg[uf.find(pc.ends[e])] += 1
    loose = [i for i in range(len(pts)) if deg[uf.find(i)] == 1]
    seam_cell = defaultdict(list)
    for i in loose:
        x, z = pts[i][0], pts[i][1]
        seam_cell[(int(x // SEAM_M), int(z // SEAM_M))].append(i)
    seams = 0
    for i in loose:
        x, z, y, g, _n = pts[i]
        if g != "c02":
            continue
        best = None
        k = (int(x // SEAM_M), int(z // SEAM_M))
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for o in seam_cell.get((k[0] + dx, k[1] + dz), ()):
                    ox, oz, oy, og, _ = pts[o]
                    d = math.hypot(ox - x, oz - z)
                    if og != g and d <= SEAM_M and abs(oy - y) <= LEVEL_M and uf.find(o) != uf.find(i) and (best is None or d < best[0]):
                        best = (d, o)
        if best:
            uf.join(i, best[1])
            seams += 1
    log(f"network: {seams} seams between C02's lines and the region's joined")
    return uf, pts


# ---- the network, stage by stage --------------------------------------------------------------------------------------
def cluster_junctions(pieces: list[Piece], uf: UF, pts: list, log=print) -> tuple[list[Piece], dict]:
    """Points joined by a short piece between two junctions are one junction (NYC World's), no wider than
 CLUSTER_SPAN_M and on one level; the pieces left, and each point's pieces, its place and height."""
    at_point = defaultdict(list)
    for pc in pieces:
        for e in (0, 1):
            at_point[uf.find(pc.ends[e])].append((pc, e))
    junction = {r for r, ps in at_point.items() if len(ps) >= 3}
    members = {r: [r] for r in at_point}
    internal = set()
    for pc in sorted(pieces, key=lambda q: q.length):
        if pc.length >= CLUSTER_M:
            break
        a, b = uf.find(pc.ends[0]), uf.find(pc.ends[1])
        if a == b or a not in junction or b not in junction:
            continue
        span = [pts[m] for m in members.get(a, [a]) + members.get(b, [b])]
        xs, zs, ys = [q[0] for q in span], [q[1] for q in span], [q[2] for q in span]
        if max(max(xs) - min(xs), max(zs) - min(zs)) > CLUSTER_SPAN_M or max(ys) - min(ys) > CLUSTER_LEVEL_M:
            continue
        uf.join(a, b)
        r = uf.find(a)
        members[r] = members.pop(a, [a]) + members.pop(b, [b])
        junction.add(r)
        internal.add(id(pc))
    pieces = [pc for pc in pieces if id(pc) not in internal and uf.find(pc.ends[0]) != uf.find(pc.ends[1])]
    nodes: dict = {}
    for pc in pieces:
        for e in (0, 1):
            r = uf.find(pc.ends[e])
            n = nodes.setdefault(r, {"pts": [], "pieces": []})
            j = -1 if e else 0
            n["pts"].append((float(pc.xz[j, 0]), float(pc.xz[j, 1]), float(pc.y[j])))
            n["pieces"].append((pc, e))
    for n in nodes.values():
        a = np.array(n["pts"])
        n["x"], n["z"], n["y"] = float(a[:, 0].mean()), float(a[:, 1].mean()), float(a[:, 2].mean())
        n["ground"] = any(pc.ground for pc, _e in n["pieces"])
    log(f"network: {len(nodes)} points, {len(pieces)} pieces after junctions")
    return pieces, nodes


def mark_signals(S: dict, nodes: dict) -> int:
    """Each of the map's signals to the junction (three roads or more) nearest it within SIGNAL_M; how many were."""
    big = [r for r in nodes if len(nodes[r]["pieces"]) >= 3]
    tree = shapely.STRtree([Point(nodes[r]["x"], nodes[r]["z"]) for r in big])
    used = 0
    for seq, kind, (x, z), _props in S["controls"]:
        if kind != "signal":
            continue
        hits = tree.query(Point(x, z).buffer(SIGNAL_M), predicate="intersects")
        if not len(hits):
            continue
        r = min((big[k] for k in hits), key=lambda r: math.hypot(nodes[r]["x"] - x, nodes[r]["z"] - z))
        nodes[r].setdefault("signals", []).append(int(seq))
        used += 1
    return used


def oriented(pc: Piece, rev: bool):
    """A piece's line and attributes read in one direction (lanes forward and backward swapped)."""
    if not rev:
        return pc.xz, pc.y, pc.dy, pc.lf, pc.lb
    return pc.xz[::-1], pc.y[::-1], pc.dy[::-1], pc.lb, pc.lf


def same_road(a: Piece, ra: bool, b: Piece, rb: bool) -> bool:
    """Two pieces, read along a chain, one link: the same lanes each way, speed, class, name, width, deck and level."""
    la = (a.lb, a.lf) if ra else (a.lf, a.lb)
    lb_ = (b.lb, b.lf) if rb else (b.lf, b.lb)
    return la == lb_ and abs(a.mph - b.mph) < 0.5 and a.cls == b.cls and a.name == b.name and \
        abs(a.carriage - b.carriage) < 0.5 and a.deck == b.deck and np.isnan(a.dy).all() == np.isnan(b.dy).all()


def chain_pieces(pieces: list[Piece], nodes: dict, uf: UF, quiet) -> list:
    """Pieces through the points where nothing happens (``quiet``) joined into chains of up to MERGE_MAX_M, each a
 list of (piece, reversed) read in the chain's direction; every piece in one chain (NYC World's "passing")."""
    chains = []
    used = set()
    for pc in pieces:
        if id(pc) in used:
            continue
        # walk back to the chain's start
        start, rev = pc, False
        seen = {id(pc)}
        while True:
            r = uf.find(start.ends[1 if rev else 0])
            if not quiet(r):
                break
            (a, ea), (b, eb) = nodes[r]["pieces"]
            other, oe = (b, eb) if a is start else (a, ea)
            if id(other) in seen or id(other) in used:
                break
            orev = oe == 0  # the other piece ends at r when read toward it: reversed if it starts there
            if not same_road(other, orev, start, rev):
                break
            seen.add(id(other))
            start, rev = other, orev
        # forward from there, chain after chain (each up to MERGE_MAX_M), until the piece walked back from is in one
        while True:
            chain = [(start, rev)]
            used.add(id(start))
            total = start.length
            cur, crev = start, rev
            nxt = None
            while True:
                r = uf.find(cur.ends[0 if crev else 1])
                if not quiet(r):
                    break
                (a, ea), (b, eb) = nodes[r]["pieces"]
                other, oe = (b, eb) if a is cur else (a, ea)
                if id(other) in used:
                    break
                orev = oe == 1
                if not same_road(cur, crev, other, orev):
                    break
                if total >= MERGE_MAX_M:
                    nxt = (other, orev)  # long enough: the next chain starts here
                    break
                chain.append((other, orev))
                used.add(id(other))
                total += other.length
                cur, crev = other, orev
            chains.append(chain)
            if id(pc) in used or nxt is None:
                break
            start, rev = nxt
    assert len(used) == len(pieces), "every piece in a chain"
    return chains


def make_links(chains: list, uf: UF) -> list:
    """A link per direction of travel of each chain, with its lanes, line, heights and what the map says of it."""
    links = []
    for chain in chains:
        xs, ys, dys = [], [], []
        for k, (pc, rev) in enumerate(chain):
            xz, y, dy, _lf, _lb = oriented(pc, rev)
            s = 0 if k == 0 else 1
            xs.append(xz[s:]); ys.append(y[s:]); dys.append(dy[s:])
        xz, y, dy = np.concatenate(xs), np.concatenate(ys), np.concatenate(dys)
        # no point on top of the one before it (a piece's own repeated vertex): a segment of no length has no
        # direction, and a car standing on one would face nowhere and jump to the line's middle
        keep = [0]
        for j in range(1, len(xz)):
            if np.hypot(*(xz[j] - xz[keep[-1]])) >= MIN_SEG_M:
                keep.append(j)
            elif j == len(xz) - 1 and len(keep) > 1:
                keep[-1] = j  # (the line still ends where the chain does)
        xz, y, dy = xz[keep], y[keep], dy[keep]
        first, frev = chain[0]
        last, lrev = chain[-1]
        a = uf.find(first.ends[1 if frev else 0])
        b = uf.find(last.ends[0 if lrev else 1])
        _x, _y, _d, lf, lb = oriented(first, frev)
        ref = first  # every piece of a chain carries the same lanes, speed, class and name (same_road)
        for forward in (True, False):
            if (lf if forward else lb) <= 0:
                continue
            lanes = lanes_of_piece(ref, forward != frev)
            # OSM's turn:lanes of the piece that reaches the junction ahead (the chain's last going forward, its
            # first going back): a one-way road's own tag, a two-way road's for that direction
            endp, erev = (last, lrev) if forward else (first, frev)
            along_end = forward != erev
            tag = endp.p.get("turn_lanes") if (endp.lb == 0 or endp.lf == 0) else \
                endp.p.get("turn_lanes_forward" if along_end else "turn_lanes_backward")
            P = xz if forward else xz[::-1]
            links.append({
                "chain": chain, "forward": forward, "from": a if forward else b, "to": b if forward else a,
                "pts": P, "y": y if forward else y[::-1], "dy": dy if forward else dy[::-1], "lanes": lanes,
                "turns": turn_sets(tag, lanes),
                "name": ref.name, "cls": ref.cls, "mph": ref.mph, "mph_src": ref.mph_src,
                "two_way": lf > 0 and lb > 0, "deck": ref.deck, "bridge": any(pc.bridge for pc, _ in chain),
                "tunnel": any(pc.tunnel for pc, _ in chain), "seqs": sorted({pc.seq for pc, _ in chain}),
                "carriage": ref.carriage, "c02": ref.c02, "city": ref.p.get("city"),
                "ground": all(pc.ground for pc, _ in chain),
            })
    return links


def curve_speed(pts: np.ndarray) -> float:
    """The speed (m/s) the link's sharpest bend allows: its radius over points CURVE_STEP_M apart (three at a time,
 the circle through them), at SIDE_PULL of side pull; infinite on a straight one."""
    if len(pts) < 3:
        return math.inf
    P = G.resample(pts, CURVE_STEP_M)
    s = G.along(P)
    if s[-1] < 2 * CURVE_STEP_M:
        return math.inf
    q = np.stack([np.interp(np.arange(0, s[-1], CURVE_STEP_M), s, P[:, k]) for k in (0, 1)], 1)
    if len(q) < 3:
        return math.inf
    a, b, c = q[:-2], q[1:-1], q[2:]
    ab, bc, ca = np.hypot(*(b - a).T), np.hypot(*(c - b).T), np.hypot(*(a - c).T)
    area2 = np.abs((b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0])
    with np.errstate(divide="ignore", invalid="ignore"):
        R = np.where(area2 > 1e-6, ab * bc * ca / (2 * area2), np.inf)
    return float(math.sqrt(SIDE_PULL * float(np.min(R)))) if np.isfinite(R).any() else math.inf


def place_ends(links: list, nodes: dict, zebra_polys: list, zebra_town: list, ztree) -> dict:
    """Each link's ends: the zebra at each (on a street at the ground only), its stop line, where it leaves the box
 behind; the zebras' slots by the order they were met."""
    zebras: dict = {}

    def zebra_near(line: LineString, at_end: bool):
        L = line.length
        best = None
        for k in ztree.query(line, predicate="intersects"):
            hit = line.intersection(zebra_polys[k])
            if hit.is_empty:
                continue
            ss = [line.project(Point(c)) for g in getattr(hit, "geoms", [hit]) for c in g.coords]
            s0, s1 = min(ss), max(ss)
            d = (L - s1) if at_end else s0
            if d > ZEBRA_REACH_M or (at_end and s1 < L * 0.5) or (not at_end and s0 > L * 0.5):
                continue
            if best is None or d < best[3]:
                best = (int(k), s0, s1, d)
        return best

    def slot(k: int, node) -> int:
        z = zebras.get(k)
        if z is None:
            rings = [[[round(float(x), 2), round(float(q), 2)] for x, q in
                      np.asarray(shapely.convex_hull(zebra_polys[k]).exterior.coords)[:-1]]]
            z = zebras[k] = {"slot": len(zebras) + 1, "rings": rings, "node": node, "across": None,
                             "downtown": zebra_town[k]}
        return z["slot"]

    def across(k: int, L: dict, at_end: bool) -> None:
        """The first link to meet a zebra names the road it crosses, its direction, and its width: the walk across
 the road, the crossing's extent across the link."""
        z = zebras[k]
        if z["across"] is not None:
            return
        d = end_dir(L["pts"], at_end)
        ring = np.asarray(z["rings"][0])
        span = ring @ np.array([-d[1], d[0]])
        z["across"], z["dir"] = L["road"], [round(float(v), 4) for v in d]
        z["width"] = round(float(span.max() - span.min()), 2)

    half = lambda pc: pc.carriage / 2 + (0.0 if pc.p.get("kind") == "roadway" else KERB_GAP_M)  # noqa: E731

    def away(pc, e) -> np.ndarray:
        """A piece's direction away from the junction at its end ``e`` (0 its start), over its first END_DIR metres."""
        xz = np.asarray(pc.xz)
        return end_dir(xz if e == 0 else xz[::-1], False)

    def sharp(L: dict, n: dict, at_end: bool) -> list:
        """C08: at a point of two pieces only, the other piece when the way turns there more than BEND_DEG (a street
 drawn round a corner, two streets meeting at a bend): the lanes there end short of the corner as at any
 junction, so the two ways' turns through it do not cut across each other's lane at the corner itself."""
        mine = {id(pc) for pc, _ in L["chain"]}
        other = [(pc, e) for pc, e in n["pieces"] if id(pc) not in mine]
        if len(n["pieces"]) != 2 or len(other) != 1:
            return []
        pc, e = other[0]
        # (the way into the point and the way on out of it: the link's and the other piece's, or the other's and the link's)
        d_in, d_on = (end_dir(L["pts"], True), away(pc, e)) if at_end else (-away(pc, e), end_dir(L["pts"], False))
        return [pc] if float(d_in @ d_on) < math.cos(math.radians(BEND_DEG)) else []

    for L in links:
        line = LineString(L["pts"])
        L["line"] = line
        Ln = line.length
        L["len"] = round(Ln, 3)
        n_from, n_to = nodes[L["from"]], nodes[L["to"]]
        mine = {id(pc) for pc, _ in L["chain"]}
        others = lambda n: [pc for pc, _e in n["pieces"] if id(pc) not in mine]  # noqa: E731
        L["road"] = L["name"] or f"#{L['seqs'][0]}"  # an unnamed road (a ramp): its own map road
        street = ztree is not None and L["ground"]
        z = zebra_near(line, True) if street else None
        if z:
            k, s0, s1, _d = z
            L["cwIn"] = slot(k, L["to"])
            across(k, L, True)
            s_out = min(Ln, s1 + KERB_GAP_M)
            s_stop = s0 - STOP_BACK
            L["zIn"] = [round(s0, 3), round(s1, 3)]
        else:
            L["cwIn"] = 0
            corner = sharp(L, n_to, True)
            clear = max(half(pc) for pc in corner) if corner else 0.0 if len(n_to["pieces"]) <= 2 else max([half(pc) for pc in others(n_to)] or [0.0])
            s_out = max(Ln * 0.5, Ln - clear)
            s_stop = s_out - (CLEAR_MIN if clear else 0.0)
            L["zIn"] = [round(s_stop, 3), round(s_out, 3)]
        z = zebra_near(line, False) if street else None
        if z:
            k, s0, s1, _d = z
            L["cwOut"] = slot(k, L["from"])
            across(k, L, False)
            s_in = max(0.0, s0 - KERB_GAP_M)
            L["zOut"] = [round(s0, 3), round(s1, 3)]
        else:
            L["cwOut"] = 0
            corner = sharp(L, n_from, False)
            s_in = min(Ln * 0.4, max(half(pc) for pc in corner)) if corner else 0.0 if len(n_from["pieces"]) <= 2 else min(Ln * 0.4, max([half(pc) for pc in others(n_from)] or [0.0]))
            L["zOut"] = [round(s_in, 3), round(s_in, 3)]
        s_stop = min(s_out, max(min(0.5, s_out), s_stop))
        if s_stop < s_in + 1.0:
            s_in = max(0.0, s_stop - 1.0)
        L["sIn"], L["sStop"], L["sOut"] = round(s_in, 3), round(s_stop, 3), round(s_out, 3)
    # zebras on pieces inside a junction no link end claimed: the nearest junction at the ground's (for the sweeps)
    ground = [r for r in nodes if nodes[r]["ground"]]
    gxz = np.array([[nodes[r]["x"], nodes[r]["z"]] for r in ground]) if ground else np.zeros((0, 2))
    for i, zp in enumerate(zebra_polys):
        if i in zebras or not len(gxz):
            continue
        c = zp.centroid
        d = np.hypot(gxz[:, 0] - c.x, gxz[:, 1] - c.y)
        k = int(np.argmin(d))
        if d[k] < ZEBRA_REACH_M:
            slot(i, ground[k])
    return zebras


def mark_stop_signs(S: dict, links: list, nodes: dict) -> None:
    """Each of the map's stop signs stops the approach whose last STOP_SIGN_M it stands nearest (within
 STOP_LINE_SIDE_M), at a junction of three roads or more with no signal; one on the junction's own point (within
 ALL_WAY_M) stops every approach there."""
    for L in links:
        L["stopSign"] = False
    into = defaultdict(list)
    for L in links:
        n = nodes[L["to"]]
        if not n.get("signals") and len(n["pieces"]) >= 3:
            into[L["to"]].append(L)
    if not into:
        return
    keys = list(into)
    tree = shapely.STRtree([Point(nodes[r]["x"], nodes[r]["z"]) for r in keys])
    tails = {}
    for seq, kind, (x, z), _props in S["controls"]:
        if kind != "stop_sign":
            continue
        q = Point(x, z)
        best = None
        for k in tree.query(q.buffer(STOP_SIGN_M + CLUSTER_SPAN_M), predicate="intersects"):
            r = keys[k]
            if math.hypot(nodes[r]["x"] - x, nodes[r]["z"] - z) <= ALL_WAY_M:
                for L in into[r]:
                    L["stopSign"] = True
                best = None
                break
            for L in into[r]:
                tail = tails.get(id(L))
                if tail is None:
                    s = L["line"].length
                    tail = tails[id(L)] = shapely.ops.substring(L["line"], max(0.0, s - STOP_SIGN_M), s)
                d = tail.distance(q)
                if d <= STOP_LINE_SIDE_M and (best is None or d < best[0]):
                    best = (d, L)
        if best:
            best[1]["stopSign"] = True


def make_moves(links: list, nodes: dict) -> None:
    """The moves at each link's end (NYC World's): straight, right or left by the angle, no U-turn but round at a
 two-way street's dead end, no left turn across a stream of its own road coming the other way."""
    for i, L in enumerate(links):
        L["index"] = i
        L["dirEnd"] = [round(float(v), 4) for v in end_dir(L["pts"], True)]
        L["dirStart"] = [round(float(v), 4) for v in end_dir(L["pts"], False)]
    into, outof = defaultdict(list), defaultdict(list)
    for L in links:
        into[L["to"]].append(L)
        outof[L["from"]].append(L)
    for L in links:
        r = L["to"]
        d_in = np.array(L["dirEnd"])
        moves = []
        reverse = None
        for f in outof[r]:
            if f["chain"] is L["chain"]:
                reverse = f  # its own road back the other way
                continue
            d_out = np.array(f["dirStart"])
            dot = float(d_in @ d_out)
            cross = float(d_in[0] * d_out[1] - d_in[1] * d_out[0])  # > 0: a right turn (x east, z south)
            if dot < U_TURN_DOT:
                continue
            kind = "straight" if dot > STRAIGHT_DOT else "right" if cross > 0 else "left"
            if kind == "left" and L["name"]:
                opposed = [g for g in into[r] if g is not L and g["name"] == L["name"]
                           and float(np.array(g["dirEnd"]) @ d_in) < -OPPOSED_DOT]
                if opposed:
                    continue
            moves.append({"to": f["index"], "type": kind})
        if not moves and reverse is not None and len(nodes[r]["pieces"]) == 1:
            moves.append({"to": reverse["index"], "type": "left", "uturn": True})  # a dead-end street: round and back
        L["moves"] = moves


def prune(links: list, ring: list) -> list:
    """Exits at the outline (cars leave the map there); every other one-way dead end dropped, with what leads only
 into it; the links kept, renumbered."""
    edge = LineString(list(ring) + [ring[0]])
    inside = Polygon(ring)
    shapely.prepare(inside)
    alive = {L["index"] for L in links}
    while True:
        dead = set()
        for L in links:
            if L["index"] not in alive:
                continue
            outs = [m for m in L["moves"] if m["to"] in alive]
            q = Point(L["pts"][-1])
            L["exit"] = not outs and (not inside.contains(q) or edge.distance(q) < EXIT_M)
            if not outs and not L["exit"]:
                dead.add(L["index"])
        if not dead:
            break
        alive -= dead
    kept = [L for L in links if L["index"] in alive]
    renum = {L["index"]: j for j, L in enumerate(kept)}
    for L in kept:
        L["moves"] = [{**m, "to": renum[m["to"]]} for m in L["moves"] if m["to"] in renum]
    for j, L in enumerate(kept):
        L["index"] = j
    return kept


def join_target(ins: list, kept: list):
    """C11: the link beyond, if the links coming into a junction join there: two or more one-way links, each going only
 straight on into the same one-way link, whose lanes are the sum of theirs (an added lane, OSM's lanes); else None."""
    if len(ins) < 2:
        return None
    outs = set()
    for L in ins:
        if L["two_way"] or not L["moves"] or any(m["type"] != "straight" for m in L["moves"]):
            return None
        outs |= {m["to"] for m in L["moves"]}
    if len(outs) != 1:
        return None
    F = kept[next(iter(outs))]
    if F["two_way"] or sum(len(L["lanes"]) for L in ins) != len(F["lanes"]):
        return None
    # (and only where they meet it at a point, each ending within JOIN_POINT_M of its start: at a junction the build made
    # of several points, the ends metres apart, their lanes cannot be laid side by side)
    start = np.asarray(F["pts"][0], float)
    if any(float(np.hypot(*(np.asarray(L["pts"][-1], float) - start))) > JOIN_POINT_M for L in ins):
        return None
    return F


def junction_control(kept: list, nodes: dict, zebras: dict) -> list:
    """Each junction's approach groups (by road, the major road first) and its control: signal, merge or yield."""
    used_nodes = sorted({L["to"] for L in kept} | {L["from"] for L in kept})
    # C11: each road's length near a junction (its links' lengths, one direction counted, those with their middle within
    # CORRIDOR_M), to choose the major of two roads alike by the corridor through it, not every street of that name
    by_road: dict = defaultdict(list)
    for L in kept:
        P = L["pts"]
        m = P[len(P) // 2]
        by_road[L["road"]].append((float(m[0]), float(m[1]), L["len"] / (2.0 if L["two_way"] else 1.0)))
    by_road = {k: np.asarray(v, float) for k, v in by_road.items()}

    def corridor(road, x, z):
        a = by_road.get(road)
        if a is None:
            return 0.0
        return float(a[np.hypot(a[:, 0] - x, a[:, 1] - z) <= CORRIDOR_M, 2].sum())
    node_id = {r: k for k, r in enumerate(used_nodes)}
    ins_of = defaultdict(list)
    for L in kept:
        ins_of[L["to"]].append(L)
    zebras_at = defaultdict(set)
    for z in zebras.values():
        zebras_at[z["node"]].add(z["slot"])
    out_nodes = []
    for r in used_nodes:
        n = nodes[r]
        ins = ins_of[r]
        groups: dict = {}
        for L in ins:
            g = groups.setdefault(L["road"], {"key": L["road"], "links": [], "dirs": [], "rank": 0, "mph": 0.0})
            g["links"].append(L["index"])
            g["dirs"].append(L["dirEnd"])
            g["rank"] = max(g["rank"], RANK.get(L["cls"], 1))
            g["mph"] = max(g["mph"], L["mph"])
        # a road that changes its name at the junction is one group: approaches from opposite sides along one line
        keys = list(groups)
        for a in keys:
            for b in keys:
                if a >= b or a not in groups or b not in groups:
                    continue
                if all(float(np.array(u) @ np.array(v)) < -math.cos(math.radians(ONE_LINE_DEG))
                       for u in groups[a]["dirs"] for v in groups[b]["dirs"]):
                    groups[a]["links"] += groups[b]["links"]
                    groups[a]["dirs"] += groups[b]["dirs"]
                    groups[a]["rank"] = max(groups[a]["rank"], groups[b]["rank"])
                    groups[a]["mph"] = max(groups[a]["mph"], groups[b]["mph"])
                    del groups[b]
        glist = []
        for g in groups.values():
            ref = unit(g["dirs"][0])
            d = unit(np.mean([np.array(v) * (1 if float(np.array(v) @ ref) >= 0 else -1) for v in g["dirs"]], axis=0))
            travel = unit(np.mean(g["dirs"], axis=0))
            one_way = all(float(np.array(v) @ travel) > ONE_WAY_DOT for v in g["dirs"])
            glist.append({"key": g["key"], "rank": g["rank"], "mph": round(g["mph"], 1), "links": sorted(g["links"]),
                          "dir": [round(float(d[0]), 3), round(float(d[1]), 3)],
                          "wave": [round(float(travel[0]), 3), round(float(travel[1]), 3)] if one_way else None})
        # (C11: of two roads of one rank, the one with more approaches, then the longer road in all: its green wave
        # (src/real/signals.js, the major road's) runs along the corridor a car drives, not the short cross street;
        # before, a tie went by the name's order, and Pine Street's wave was Battery's, Montgomery's and Kearny's)
        glist.sort(key=lambda g: (-g["rank"], -len(g["links"]), -corridor(g["key"], n["x"], n["z"]), g["key"]))
        for i, g in enumerate(glist):
            g["role"] = "major" if i == 0 else "minor"
        control = "signal" if n.get("signals") and glist else "yield"
        if control == "signal" and len(glist) == 1 and not any(L["cwIn"] for L in ins):
            control = "yield"  # a signal over a road with nothing to give way to: leave it
        # C11: a join (an added lane), with no signal: every approach goes on into its own lanes, nobody gives way
        if control == "yield" and join_target(ins, kept):
            for L in ins:
                L["priority"] = True
            control = "join"
        # a freeway or highway meeting a ramp (or a smaller road) with no signal: the through road goes on, the rest give way
        if control == "yield" and len(glist) >= 2 and any(L["cls"] in FAST for L in ins):
            # the through road: the biggest class, then the most lanes, then the first link; its approaches go on
            top = min(ins, key=lambda L: (-RANK.get(L["cls"], 1), -len(L["lanes"]), L["index"]))
            for L in ins:
                if L["road"] == top["road"]:
                    L["priority"] = True
                else:
                    L["giveWay"] = True
            control = "merge"
            # a ramp waits where it is clear of the through road's lanes: OSM joins it to the through road's centre
            # line, so its last metres lie in those lanes (decided under the delegated calls)
            through = [Q for Q in ins if Q.get("priority")]
            for L in ins:
                if L.get("giveWay"):
                    L["sStop"] = round(clear_of(L, through), 3)
        for g in glist:
            for li in g["links"]:
                kept[li]["group"] = g["key"]
                kept[li]["role"] = g["role"]
        city = next((L["city"] for L in ins if L.get("city")), None)
        out_nodes.append({"id": node_id[r], "x": round(n["x"], 2), "z": round(n["z"], 2), "y": round(n["y"], 2),
                          "control": control, "signals": n.get("signals", []), "groups": glist,
                          "zebras": sorted(zebras_at[r]), "city": city})
    for L in kept:
        L["from_id"], L["to_id"] = node_id[L["from"]], node_id[L["to"]]
    for z in zebras.values():
        z["node"] = node_id.get(z["node"])
    return out_nodes


def build_network(S: dict, levels: dict, crossings: dict, ring: list, parts: list, part_tol: float, log=print) -> dict:
    """The network as {"links", "nodes", "zebras", "counts"}; ``crossings`` {downtown id: [polygons]} (the walk
 network's), ``ring`` the area's outline (plan metres), ``parts`` C02's parts (their ``ring_xz``), ``part_tol``
 how far past its part a C02 line is still C02's."""
    pieces, left_out = make_pieces(S, levels, parts, part_tol, log)
    zebra_polys, zebra_town = [], []
    for town, polys in crossings.items():
        for g in polys:
            for q in polygons(g):
                zebra_polys.append(q)
                zebra_town.append(town)
    pieces = split_at_crossings(pieces, zebra_polys)
    ztree = shapely.STRtree(zebra_polys) if zebra_polys else None
    uf, pts = join_points(pieces, log)
    pieces, nodes = cluster_junctions(pieces, uf, pts, log)
    signals_used = mark_signals(S, nodes)
    stop_pts = [q for _s, kind, q, _p in S["controls"] if kind == "stop_sign"]
    stop_tree = shapely.STRtree([Point(*q) for q in stop_pts]) if stop_pts else None

    def quiet(r) -> bool:
        """A point where nothing happens: two pieces, no signal, stop sign or crossing."""
        n = nodes[r]
        if n.get("signals") or len(n["pieces"]) != 2 or n["pieces"][0][0] is n["pieces"][1][0]:
            return False
        if stop_tree is not None and len(stop_tree.query(Point(n["x"], n["z"]).buffer(STOP_SIGN_M), predicate="intersects")):
            return False
        if ztree is not None and len(ztree.query(Point(n["x"], n["z"]).buffer(QUIET_ZEBRA_M), predicate="intersects")):
            return False  # a crossing there (a mid-block one split its piece)
        return True

    chains = chain_pieces(pieces, nodes, uf, quiet)
    log(f"network: {len(chains)} chains of pieces")
    links = make_links(chains, uf)
    log(f"network: {len(links)} directed links")
    zebras = place_ends(links, nodes, zebra_polys, zebra_town, ztree)
    mark_stop_signs(S, links, nodes)
    make_moves(links, nodes)
    kept = prune(links, ring)
    out_nodes = junction_control(kept, nodes, zebras)

    n_moves = defaultdict(int)
    for L in kept:
        for m in L["moves"]:
            n_moves["u-turn" if m.get("uturn") else m["type"]] += 1
    src = defaultdict(int)
    for L in kept:
        src["osm" if L["mph_src"].startswith("osm") else "default"] += 1
    out_links = []
    curved = 0
    for L in kept:
        rec = {k: L[k] for k in ("index", "name", "road", "len", "exit", "sIn", "sStop", "sOut", "zIn", "zOut", "cwIn",
                                 "cwOut", "lanes", "moves", "dirStart", "dirEnd", "two_way", "cls", "seqs")}
        rec["from"], rec["to"] = L["from_id"], L["to_id"]
        rec["pts"] = [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in L["pts"]]
        rec["y"] = [round(float(v), 2) for v in L["y"]]
        if not np.all(np.nan_to_num(L["dy"], nan=1.0) == 0):
            rec["dy"] = [None if math.isnan(v) else round(float(v), 2) for v in L["dy"]]
        rec["mph"] = round(L["mph"], 1)
        rec["speed"] = L["mph_src"]
        v = curve_speed(np.asarray(L["pts"]))
        if v < L["mph"] * MPH:
            rec["curve"] = round(v, 2)  # m/s, its sharpest bend's
            curved += 1
        for k in ("turns", "group", "role", "stopSign", "giveWay", "priority", "deck", "bridge", "tunnel"):
            if L.get(k) not in (None, False):
                rec[k] = L[k]
        out_links.append(rec)
    bends = split_bends(out_links, out_nodes)
    doubles = drop_doubles(out_links)
    vees = vee_tapers(out_links)
    joins = join_lanes(out_links, out_nodes)
    tapers = lane_tapers(out_links, out_nodes)
    blind = blind_crossings(out_links)
    zlist = sorted(zebras.values(), key=lambda z: z["slot"])
    counts = {"links": len(out_links), "nodes": len(out_nodes), "zebras": len(zlist), "moves": dict(n_moves),
              "signalled": sum(n["control"] == "signal" for n in out_nodes),
              "merges": sum(n["control"] == "merge" for n in out_nodes),
              "stop_signs": sum(1 for L in kept if L["stopSign"]), "exits": sum(1 for L in kept if L["exit"]),
              "dropped_dead_ends": len(links) - len(kept), "left_out": left_out, "map_signals_used": signals_used,
              "lane_km": round(sum(L["len"] * len(L["lanes"]) for L in kept) / 1000.0), "speed_sources": dict(src),
              "curve_limited": curved, "bends": bends, "vees": vees, "doubles": doubles, "blind_crossings": blind,
              "joins": joins, "tapers": tapers}
    return {"links": out_links, "nodes": out_nodes, "zebras": zlist, "counts": counts}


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


def split_bends(links: list, nodes: list) -> int:
    """C08: a link of two or more lanes that turns sharply at one of its own points (more than BEND_DEG, a street drawn
 round a corner with no junction there: Stockton Street into Market Street's side) is cut there into two links that
 meet at a junction of their own, so the traffic takes the corner as a turn (its curve, its lanes side by side, the
 paths through it kept clear of each other) rather than side by side along one line, where the bodies of two cars in
 its lanes swung into each other round the corner. The first piece keeps the link's index (everything that leads
 into the link still leads into it), the second takes a new one at the end, with the link's own end (its zebra, stop
 line, turns, moves and control); the new junction is a yield junction of one approach. Works on the records as
 written (``links`` by index, ``nodes`` by id) and returns how many links were cut."""
    cut = 0
    i = 0
    while i < len(links):
        L = links[i]
        i += 1
        if len(L["lanes"]) < 2 or L.get("bridge") or L.get("tunnel"):
            continue
        P = L["pts"]
        cum = [0.0]
        for j in range(1, len(P)):
            cum.append(cum[-1] + math.dist(P[j - 1], P[j]))
        at = None
        for k in range(1, len(P) - 1):
            if cum[k] < L["sIn"] + BEND_ROOM_M or cum[k] > L["sStop"] - BEND_ROOM_M:
                continue
            a, b = np.array(point_from(P, max(0.0, cum[k] - BEND_REACH_M), False)), np.array(P[k], dtype=float)
            c = np.array(point_from(P, min(cum[-1], cum[k] + BEND_REACH_M), False))
            u, w = b - a, c - b
            if float(np.hypot(*u)) < 1 or float(np.hypot(*w)) < 1:
                continue
            if float(unit(u) @ unit(w)) < math.cos(math.radians(BEND_DEG)):
                at = k
                break
        if at is None:
            continue
        sb = cum[at]
        # (the two pieces end and start half the carriageway short of the corner, as at any junction, so the turn's
        # curves join lanes clear of each other: ending at the corner itself, the inner lanes' turns ran backwards)
        half = max(abs(q["lat"]) + q["width"] / 2 for q in L["lanes"]) + 0.5
        if sb - half < L["sIn"] + 1.0 or sb + half > L["sStop"] - 1.0:
            continue
        new = len(links)
        node_id = len(nodes)
        d_in, d_out = end_dir(np.asarray(P[:at + 1]), True), end_dir(np.asarray(P[at:]), False)
        dot, cross = float(d_in @ d_out), float(d_in[0] * d_out[1] - d_in[1] * d_out[0])
        kind = "straight" if dot > STRAIGHT_DOT else "right" if cross > 0 else "left"
        B = {**L, "index": new, "from": node_id, "len": round(cum[-1] - sb, 3), "pts": P[at:], "y": L["y"][at:],
             "sIn": round(half, 3), "zOut": [round(half, 3), round(half, 3)], "cwOut": 0, "sStop": min(round(L["sStop"] - sb, 3), round(cum[-1] - sb, 3)),
             "sOut": min(round(L["sOut"] - sb, 3), round(cum[-1] - sb, 3)),  # (never past its end by the rounding)
             "zIn": [round(L["zIn"][0] - sb, 3), round(L["zIn"][1] - sb, 3)], "dirStart": [round(float(v), 4) for v in d_out]}
        if "dy" in L:
            B["dy"] = L["dy"][at:]
        A = {**L, "to": node_id, "len": round(sb, 3), "pts": P[:at + 1], "y": L["y"][:at + 1], "sStop": round(sb - half, 3),
             "sOut": round(sb - half, 3), "zIn": [round(sb - half, 3), round(sb - half, 3)], "cwIn": 0, "moves": [{"to": new, "type": kind}],
             "exit": False, "dirEnd": [round(float(v), 4) for v in d_in]}
        if "dy" in L:
            A["dy"] = L["dy"][:at + 1]
        for k in ("turns", "stopSign", "giveWay", "priority", "curve"):
            A.pop(k, None)
        B.pop("curve", None)
        for X in (A, B):
            v = curve_speed(np.asarray(X["pts"]))
            if v < X["mph"] * MPH:
                X["curve"] = round(v, 2)
        links[L["index"]] = A
        links.append(B)
        # the junction at the link's end now has the second piece where the link was among its approaches
        for g in nodes[L["to"]]["groups"]:
            g["links"] = sorted(new if x == L["index"] else x for x in g["links"])
        q = P[at]
        nodes.append({"id": node_id, "x": round(float(q[0]), 2), "z": round(float(q[1]), 2), "y": round(float(L["y"][at]), 2),
                      "control": "yield", "signals": [], "zebras": [], "city": nodes[L["from"]].get("city"),
                      "groups": [{"key": L.get("group", L["road"]), "rank": RANK.get(L["cls"], 1), "mph": L["mph"], "links": [L["index"]],
                                  "dir": A["dirEnd"], "wave": A["dirEnd"], "role": "major"}]})
        cut += 1
        i -= 1  # (the first piece again: it may turn sharply further back too, and the second piece is looked at in turn)
    return cut


def blind_crossings(links: list) -> int:
    """C08: links whose lines cross with no junction between them, on one level (their heights at the crossing within
 CROSS_LEVEL_M, or both at the ground's own level): a road the level solver left on the ground under or over another
 (C04's level gaps: I-980's trench through Oakland's 11th to 18th
 Streets, Revere Avenue under I-280), or two drawings that cross where the map has no shared point. The traffic
 meets there with no junction to take turns at, and two cars met in the middle and stood. Each such link gets
 ``cross``: [[metres along it, the other link's index, metres along that one, 1 if it gives way]], the lower road
 (by class, then the higher index) giving way, so one side always goes. Returns how many crossings."""
    lines = [LineString(L["pts"]) for L in links]
    tree = shapely.STRtree(lines)
    rank = lambda L: RANK.get(L["cls"], 1)  # noqa: E731

    def height(L, line, s):
        """The link's height and lift over the ground at s (its points' own, interpolated)."""
        P = L["pts"]
        cum = [0.0]
        for j in range(1, len(P)):
            cum.append(cum[-1] + math.dist(P[j - 1], P[j]))
        j = max(0, min(len(P) - 2, int(np.searchsorted(cum, s)) - 1))
        u = (s - cum[j]) / ((cum[j + 1] - cum[j]) or 1e-9)
        y = L["y"][j] * (1 - u) + L["y"][j + 1] * u
        dy = L.get("dy")
        lift = None if dy is None else (None if dy[j] is None or dy[j + 1] is None else dy[j] * (1 - u) + dy[j + 1] * u)
        return y, (0.0 if dy is None else lift)

    n = 0
    for a, la in enumerate(lines):
        A = links[a]
        for b in tree.query(la):
            b = int(b)
            if b <= a:
                continue
            B = links[b]
            if {A["from"], A["to"]} & {B["from"], B["to"]}:
                continue
            x = la.intersection(lines[b])
            if x.is_empty or x.geom_type not in ("Point", "MultiPoint"):
                continue
            for q in ([x] if x.geom_type == "Point" else list(x.geoms)):
                sa, sb = la.project(q), lines[b].project(q)
                (ya, fa), (yb, fb) = height(A, la, sa), height(B, lines[b], sb)
                ground = fa is not None and fb is not None and fa < GROUND_LIFT_M and fb < GROUND_LIFT_M
                if abs(ya - yb) > CROSS_LEVEL_M and not ground:
                    continue
                a_yields = (rank(A), -A["index"]) < (rank(B), -B["index"])
                A.setdefault("cross", []).append([round(sa, 2), B["index"], round(sb, 2), int(a_yields)])
                B.setdefault("cross", []).append([round(sb, 2), A["index"], round(sa, 2), int(not a_yields)])
                n += 1
    for L in links:
        if "cross" in L:
            L["cross"].sort()
    return n


def drop_doubles(links: list) -> int:
    """C08: where one street is drawn twice (C02's DataSF line and the region's OSM edge, at C02's part's edge: Russian
 Hill's Leavenworth Street), two two-way links of one name leave a junction side by side (within VEE_DEG, their lines
 within DOUBLE_M of each other over their first DOUBLE_ALONG_M): a car going out by one met head on a car coming in by
 the other, in the lanes the two drawings lay over each other. Traffic coming to the junction takes only the first of
 the two (the lower index) out; and the second's other direction, coming in to the junction over the first's lanes
 out, is given no traffic either (no move leads into it, and the page spawns nobody on either, ``double``): a car
 coming in by it met the cars going out by the first head on. Returns how many moves were dropped."""
    outs = defaultdict(list)
    for L in links:
        outs[L["from"]].append(L)
    dropped = 0
    for node, out in outs.items():
        for A in out:
            for B in out:
                if B["index"] <= A["index"] or not (A["two_way"] and B["two_way"]) or not A["name"] or A["name"] != B["name"]:
                    continue
                if min(A["len"], B["len"]) < DOUBLE_ALONG_M:
                    continue
                pa, pb = np.array(point_from(A["pts"], DOUBLE_ALONG_M, False)), np.array(point_from(B["pts"], DOUBLE_ALONG_M, False))
                N = np.array(A["pts"][0])
                u, w = pa - N, pb - N
                if float(np.hypot(*(pa - pb))) > DOUBLE_M or float(unit(u) @ unit(w)) < math.cos(math.radians(VEE_DEG)):
                    continue
                for L in links:
                    if L["to"] == node and any(m["to"] == A["index"] for m in L["moves"]) and any(m["to"] == B["index"] for m in L["moves"]):
                        L["moves"] = [m for m in L["moves"] if m["to"] != B["index"]]
                        dropped += 1
                # (B's other direction, back in to this junction along B: nothing leads into it)
                back = {R["index"] for R in links if R["from"] == B["to"] and R["to"] == node and R["name"] == B["name"] and R["two_way"]}
                # (C11: a link whose only way on is B's other direction, where the region's drawing of the street meets the
                # second drawing a few metres from where the first's starts, goes on into the first instead: up
                # Leavenworth Street from the south, the cars came by the second drawing and stood body to body with the
                # first's over the 82 m the two lie over each other, at the everyday traffic lever)
                first_back = [R for R in links if R["from"] == A["to"] and R["to"] == node and R["name"] == A["name"] and R["two_way"]]
                for L in links:
                    if L["index"] in back or L["index"] == B["index"]:
                        L["double"] = True
                    # (never a link's only way on: it would end there)
                    if any(m["to"] in back for m in L["moves"]) and any(m["to"] not in back and not m.get("uturn") for m in L["moves"]):
                        L["moves"] = [m for m in L["moves"] if m["to"] not in back]
                        dropped += 1
                    elif first_back and L["moves"] and all(m["to"] in back for m in L["moves"]) and L["index"] not in back \
                            and math.dist(L["pts"][-1], first_back[0]["pts"][0]) < DOUBLE_REDIRECT_M:
                        # (and it ends at the first's junction: the turns there take it in, an approach they learn)
                        L["moves"] = [{"to": first_back[0]["index"], "type": "straight"}]
                        L["to"] = first_back[0]["from"]
                        dropped += 1
    return dropped


def vee_tapers(links: list) -> int:
    """C08: where a link coming into a junction and one going out of it run back side by side in a narrow V (within
 VEE_DEG of each other), their lanes over each other near it (a car standing at one's line and one leaving by the
 other meet nose to nose, neither able to pass; or two streets drawn a few metres apart all along), each link's lanes
 are offset away from the other's over the stretch they overlap, compared every VEE_STEP metres out to VEE_FAR:
 ``shiftEnd`` [metres right of travel, how far from its end it holds, over how many metres beyond that it comes in]
 on the one coming in, ``shiftStart`` the same from its start on the one going out, half the overlap each, so they
 keep VEE_ROOM between them, as a two-way road's two directions do. The offset is the traffic's (``web/src/real/roadnet.js`` adds it to the lanes'
 points); the line, the lanes' widths and the map stay as they are. Two directions of one two-way road are not a V,
 and only one-way links are offset (one alone takes the whole overlap). Two one-way links coming into one junction
 side by side in a narrow V are set apart the same way, each by half.
 Returns how many pairs were set apart."""
    ins, outs = defaultdict(list), defaultdict(list)
    for L in links:
        ins[L["to"]].append(L)
        outs[L["from"]].append(L)
    span = lambda L: (min(q["lat"] - q["width"] / 2 for q in L["lanes"]), max(q["lat"] + q["width"] / 2 for q in L["lanes"]))  # noqa: E731
    end, start, pairs = {}, {}, 0
    for node, As in ins.items():
        for A in As:
            for B in outs.get(node, ()):
                if B["index"] == A["index"] or (A["two_way"] and B["two_way"] and A["road"] == B["road"] and A["seqs"] == B["seqs"]):
                    continue
                reach = min(A["len"], B["len"]) - 0.5
                if reach < VEE_STEP:
                    continue
                N = A["pts"][-1]
                t8 = min(8.0, reach)
                u, w = np.subtract(point_from(A["pts"], t8, True), N), np.subtract(point_from(B["pts"], t8, False), N)
                nu, nw = float(np.hypot(*u)), float(np.hypot(*w))
                if nu < 1 or nw < 1 or float(u @ w) / (nu * nw) < math.cos(math.radians(VEE_DEG)):
                    continue
                (a0, a1), (b0, b1) = span(A), span(B)
                need, upto, side = 0.0, 0.0, 0.0
                for t in np.arange(VEE_STEP, min(reach, VEE_FAR) + 1e-6, VEE_STEP):
                    t = float(t)
                    pa, pb = np.array(point_from(A["pts"], t, True)), np.array(point_from(B["pts"], t, False))
                    h = unit(pa - np.array(point_from(A["pts"], t + 1.0, True)))  # A's way toward the junction
                    r = np.array([-h[1], h[0]])                                    # and its right
                    sep, al = float((pb - pa) @ r), float((pb - pa) @ h)
                    if abs(al) > VEE_ALONG:
                        continue
                    # B runs the other way: its lanes lie at sep - lat across A's way
                    over = min(a1, sep - b0) - max(a0, sep - b1) + VEE_ROOM
                    if over > 0:
                        need, upto = max(need, over), t
                        side = side or (1.0 if sep <= 0 else -1.0)  # B on A's left: both keep right
                    elif need > 0:
                        break  # (past the stretch they overlap)
                # (only a one-way link is moved: a two-way road's two directions already keep to their own sides of its
                # line, and moving one of them would move it into its other direction; two two-way roads drawn on top
                # of each other, C02's line and the region's for one street, are left to the traffic's rules)
                movers = [(rec, L) for rec, L in ((end, A), (start, B)) if not L["two_way"]]
                if need <= 0 or not movers:
                    continue
                pairs += 1
                d = side * need / len(movers)
                for rec, L in movers:
                    # (held at most over the half of the link nearer the V, so its far end, where the traffic comes into
                    # it or leaves it by a turn, keeps its lanes where the junction there joins them; on a link shorter
                    # than the taper, the taper ends at its far end)
                    hold = min(upto, max(0.0, 0.5 * L["len"] - VEE_TAPER / 2))
                    if L["index"] not in rec or abs(d) > abs(rec[L["index"]][0]):
                        rec[L["index"]] = (round(d, 2), round(hold, 1), round(min(VEE_TAPER, max(1.0, L["len"] - hold)), 1))
    # (and two one-way links coming into one junction side by side in a narrow V, a ramp and the road it joins drawn to
    # one point: their lanes over each other for the last metres, the cars in them stood body to body short of the
    # junction; each is offset away from the other by half the overlap, so they come in side by side, as the lanes
    # beyond them lie: the I-80 on-ramp from Bryant Street joining the Bay Bridge's approach)
    for node, As in ins.items():
        for A in As:
            for B in As:
                if B["index"] <= A["index"] or A["two_way"] or B["two_way"]:
                    continue
                reach = min(A["len"], B["len"]) - 0.5
                if reach < VEE_STEP:
                    continue
                N = A["pts"][-1]
                t8 = min(8.0, reach)
                u, w = np.subtract(point_from(A["pts"], t8, True), N), np.subtract(point_from(B["pts"], t8, True), N)
                nu, nw = float(np.hypot(*u)), float(np.hypot(*w))
                if nu < 1 or nw < 1 or float(u @ w) / (nu * nw) < math.cos(math.radians(VEE_DEG)):
                    continue
                (a0, a1), (b0, b1) = span(A), span(B)
                need, upto, side = 0.0, 0.0, 0.0
                for t in np.arange(VEE_STEP, min(reach, VEE_FAR) + 1e-6, VEE_STEP):
                    t = float(t)
                    pa, pb = np.array(point_from(A["pts"], t, True)), np.array(point_from(B["pts"], t, True))
                    h = unit(pa - np.array(point_from(A["pts"], t + 1.0, True)))
                    r = np.array([-h[1], h[0]])
                    sep, al = float((pb - pa) @ r), float((pb - pa) @ h)
                    if abs(al) > VEE_ALONG:
                        continue
                    # (both run the same way: B's lanes lie at sep + lat across A's way)
                    over = min(a1, sep + b1) - max(a0, sep + b0) + VEE_ROOM
                    if over > 0:
                        need, upto = max(need, over), t
                        side = side or (1.0 if sep >= 0 else -1.0)  # B on A's right: A moves left, B right
                    elif need > 0:
                        break
                if need <= 0:
                    continue
                pairs += 1
                for L, d in ((A, -side * need / 2), (B, side * need / 2)):
                    hold = min(upto, max(0.0, 0.5 * L["len"] - VEE_TAPER / 2))
                    if L["index"] not in end or abs(d) > abs(end[L["index"]][0]):
                        end[L["index"]] = (round(d, 2), round(hold, 1), round(min(VEE_TAPER, max(1.0, L["len"] - hold)), 1))
    for L in links:
        if L["index"] in end:
            L["shiftEnd"] = list(end[L["index"]])
        if L["index"] in start:
            L["shiftStart"] = list(start[L["index"]])
    return pairs


def align_end(A: dict, d: np.ndarray) -> None:
    """C11 review: a link coming into a join ends along the way on (``d``), its last JOIN_ALIGN_M a straight piece in
 that direction, so its lanes, offset at its end square to its own line, meet the lanes beyond where they start: a
 ramp coming in at 20 degrees, its lane 9 m to the side, met its lane beyond 3.8 m off before. Each list kept point
 by point (the heights) gets the new point's value, interpolated."""
    P = np.asarray(A["pts"], float)
    seg = float(np.hypot(*(P[-1] - P[-2])))
    if seg < 1e-6 or float(unit(P[-1] - P[-2]) @ d) > ALIGN_DOT:
        return
    a = min(JOIN_ALIGN_M, 0.5 * seg)
    q = P[-1] - d * a
    t = 1.0 - a / seg  # (its place along the last segment, for the lists kept point by point)
    n = len(P)
    for key, v in list(A.items()):
        if key == "pts":
            A[key] = v[:-1] + [[round(float(q[0]), 3), round(float(q[1]), 3)]] + v[-1:]
        elif key in POINT_LISTS and isinstance(v, list) and len(v) == n:
            u, w = v[-2], v[-1]
            mid = None if u is None or w is None else round(float(u + (w - u) * t), 3)
            A[key] = v[:-1] + [mid] + v[-1:]
    A["dirEnd"] = [round(float(x), 4) for x in d]


def join_lanes(links: list, nodes: list) -> dict:
    """C11: at each join (junction_control's), each link coming in keeps its own lanes of the link beyond, side by side
 as they lie there: the rightmost one's lanes are the kerb side's, the next ones' beside them (``lane0`` on its move,
 the lane beyond its own lane 0 goes into), and its lanes are set over to them as it comes in (``shiftEnd``, as
 vee_tapers writes it, held over the stretch where it runs beside the others, out to JOIN_FAR_M): the I-80 on-ramp
 from Bryant Street, joining on the left, becomes L2854's left lane, the freeway's three its three on the right, where
 before the ramp's lane was drawn over the freeway's left one and sent across all three to the kerb.
 Returns {joins, links}."""
    join_nodes = {n["id"] for n in nodes if n.get("control") == "join"}
    by_index = {L["index"]: L for L in links}
    ins = defaultdict(list)
    for L in links:
        if L["to"] in join_nodes:
            ins[L["to"]].append(L)
    span = lambda L: max(abs(q["lat"]) + q["width"] / 2 for q in L["lanes"])  # noqa: E731
    n_links = 0
    for node, As in ins.items():
        targets = {m["to"] for A in As for m in A["moves"]}
        if len(targets) != 1:
            continue
        F = by_index[next(iter(targets))]
        if sum(len(A["lanes"]) for A in As) != len(F["lanes"]):
            continue
        P = np.asarray(F["pts"], float)
        N, d = P[0], unit(P[min(len(P) - 1, 1)] - P[0])
        r = np.array([-d[1], d[0]])  # (the right of the way on)
        side = {A["index"]: float((np.array(point_from(A["pts"], min(JOIN_LOOK_M, 0.5 * A["len"]), True)) - N) @ r) for A in As}
        order = sorted(As, key=lambda A: -side[A["index"]])  # rightmost first: the kerb side's lanes
        latF = [q["lat"] for q in F["lanes"]]
        lines = {A["index"]: LineString(A["pts"]) for A in As}
        o = 0
        for A in order:
            k = len(A["lanes"])
            for m in A["moves"]:
                m["lane0"] = o
            align_end(A, d)
            shift = float(np.mean([latF[o + i] - A["lanes"][i]["lat"] for i in range(k)]))
            # (held while it runs beside another of the join's links, their lines nearer than their half widths)
            hold, others = 0.0, [B for B in As if B is not A]
            t = 0.0
            while t <= min(JOIN_FAR_M, A["len"] - VEE_TAPER - 1.0):
                pt = Point(point_from(A["pts"], t, True))
                if any(lines[B["index"]].distance(pt) < span(A) + span(B) + VEE_ROOM for B in others):
                    hold = t + JOIN_HOLD_PAST_M
                t += VEE_STEP
            hold = min(hold, max(0.0, A["len"] - VEE_TAPER - 1.0))
            A["shiftEnd"] = [round(shift, 2), round(hold, 1), round(min(VEE_TAPER, max(1.0, A["len"] - hold)), 1)]
            o += k
            n_links += 1
    return {"joins": len(ins), "links": n_links}


def lane_tapers(links: list, nodes: list) -> dict:
    """C11: where a link's lanes all go straight on into one link with fewer (a lane drop at a junction of no length,
 OSM's lane count falling between two pieces of a road), the lanes that end do so TAPER_END_M before the link's line
 (``taper`` {lanes, end, len}: which lanes, where they end, and the stretch their cars move over in), and its move
 says which lane beyond its lane 0 goes into (``lane0``). The lanes that end are the far side's (the engine's own rule
 for straight on, a lane beyond for each lane from the kerb), except after a join whose added lanes lay on the kerb
 side: those end. A link shorter than TAPER_MIN_M from its start to its line keeps the old merge at the junction.
 Returns {tapers, short}."""
    by_index = {L["index"]: L for L in links}
    join_nodes = {n["id"] for n in nodes if n.get("control") == "join"}
    into = defaultdict(list)
    for L in links:
        into[L["to"]].append(L)
    tapers = short = 0
    for E in links:
        if not E["moves"] or any(m["type"] != "straight" for m in E["moves"]):
            continue
        targets = {m["to"] for m in E["moves"]}
        if len(targets) != 1:
            continue
        G = by_index[next(iter(targets))]
        n, m_ = len(E["lanes"]), len(G["lanes"])
        if m_ >= n or any(L is not E and any(q["to"] == G["index"] and q["type"] == "straight" for q in L["moves"]) for L in into[E["to"]]):
            continue
        if E["sStop"] - E["sIn"] < TAPER_MIN_M:
            short += 1
            continue
        # (after a join whose kerb side lanes were the added ones, those end; else the far side's)
        kerb_added = 0
        if E["from"] in join_nodes:
            feeders = sorted((L for L in into[E["from"]] if any(q["to"] == E["index"] for q in L["moves"])),
                             key=lambda L: min(q.get("lane0", 0) for q in L["moves"] if q["to"] == E["index"]))
            if feeders and len(feeders[0]["lanes"]) == n - m_ and feeders[0].get("cls") in RAMPS:
                kerb_added = n - m_
        ending = list(range(kerb_added)) if kerb_added else list(range(m_, n))
        for q in E["moves"]:
            q["lane0"] = -kerb_added
        end = max(E["sIn"] + TAPER_START_M, E["sStop"] - TAPER_END_M)
        E["taper"] = {"lanes": ending, "end": round(end, 2), "len": round(end - E["sIn"], 2)}
        tapers += 1
    return {"tapers": tapers, "short": short}


def clear_of(L: dict, through: list) -> float:
    """Where along a giving-way link a car stands clear of the through links' lanes (their half carriageway, its own
 and half a metre apart), no further back than ``MERGE_BACK_M`` from its stop line, never before its start."""
    line = L["line"]
    need = [(Q["line"], Q["carriage"] / 2 + L["carriage"] / 2 + 0.5) for Q in through]
    s = L["sStop"]
    lo = max(L["sIn"] + 1.0, s - MERGE_BACK_M)
    while s > lo and any(q.distance(line.interpolate(s)) < d for q, d in need):
        s -= 2.0
    return max(lo, s)


def write_blocks(net: dict, block_of, out: Path) -> dict:
    """The network cut into blocks: each block's file holds the links that pass through it, the junctions at their
 ends and the zebras of those; a link through several blocks is in each. Returns the index's ``network`` entry."""
    out.mkdir(parents=True, exist_ok=True)
    links_of = defaultdict(set)
    for L in net["links"]:
        P = np.asarray(L["pts"])
        dense = G.resample(P, 100.0) if len(P) >= 2 else P
        for x, z in dense:
            links_of[block_of(float(x), float(z))].add(L["index"])
    nodes = net["nodes"]
    zebras = {z["slot"]: z for z in net["zebras"]}
    # every zebra in the block it lies in too (a crossing of the walk graph whose junction no link keeps still has
    # its record, uncontrolled)
    zebras_in = defaultdict(set)
    for z in net["zebras"]:
        ring = np.asarray(z["rings"][0])
        zebras_in[block_of(float(ring[:, 0].mean()), float(ring[:, 1].mean()))].add(z["slot"])
    blocks = []
    for key in sorted(links_of):
        ls = sorted(links_of[key])
        ns = sorted({net["links"][i]["from"] for i in ls} | {net["links"][i]["to"] for i in ls})
        zs = sorted(({s for n in ns for s in nodes[n]["zebras"]} | {net["links"][i][c] for i in ls for c in ("cwIn", "cwOut")}
                     | zebras_in[key]) - {0})
        doc = {"block": list(key), "links": [net["links"][i] for i in ls], "nodes": [nodes[n] for n in ns],
               "zebras": [zebras[s] for s in zs if s in zebras]}
        f = f"{key[0]}_{key[1]}.json"
        (out / f).write_text(json.dumps(doc, separators=(",", ":"), allow_nan=False))
        blocks.append({"t": list(key), "file": f, "links": len(ls), "bytes": (out / f).stat().st_size})
    return {"dir": out.name, "blocks": blocks, "slots": len(net["zebras"]) + 1, "counts": net["counts"]}
