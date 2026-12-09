# the real Midtown's road network for moving traffic: links per direction with their lanes, junctions, turns, stop lines, crossings, signal groups and bus stops, from the frozen 2D map
"""``build_network(M, fits, area, grid_deg)`` turns the frozen 2D map's street centrelines (the frozen release) into the road
network the page's traffic drives (``web/src/real/roadnet.js`` reads ``network.json``):

| piece | how |
|---|---|
| links | one per direction of travel of each drivable centreline piece (``trafdir``: FT along the line, TF against it, TW both), so a one-way street is driven one way only; pieces that only pass a point (no junction, no crossing, no control there) are joined into one link |
| lanes | the 2D map's lanes across the piece (``section``: travel and bus bands with their direction), fitted between the kerbs as drawn (``paint.fit_streets``, so a car drives where its lane is painted), kerb side first; a piece the 2D map gave no lanes gets its centreline's lane count over its width |
| junctions | where centreline ends meet (within 1.5 m, on the same level); ends of a dual carriageway or a bow tie closer than 24 m by a short piece are one junction |
| turns | for each lane, OSM ``turn:lanes`` where the way is tagged and its lanes match ours, else the usual: left from the left lane, right from the kerb-side lane, straight from any; no U-turns, and no left turn across a stream of the same road coming the other way (it would need a gap the signals do not give) |
| crossings | every part of an OSM crossing on a link is a zebra (OSM maps some junctions' four as one way round them); one in the middle of a piece splits it there, so every zebra is at a link's end (``cwIn`` before the junction ahead, ``cwOut`` after the one behind) |
| stop lines | the 2D map's stop lines (``lane_line`` ``stop``) where it has them, else 1.2 m before the zebra; with no zebra, where the crossing road's kerb begins |
| control | a junction with an OSM signal within 20 m is signalled (``web/src/real/signals.js`` times it), its approaches grouped by road (the street's name without its E or W), the avenue the major group; an approach within 25 m of an OSM stop sign stops, then goes; Columbus Circle is a roundabout (the circle's own links go on, an entry gives way); any other junction gives way and takes turns |
| levels | the centreline's ``level``: 13 the ground, 17 above it (Park Avenue's viaduct, Tudor City Place's bridge), driven ``VIADUCT_M`` over the ground, a ``mixed`` piece a ramp between its two ends; 9 (the tunnels) is not driven |
| closed | a piece in a car-free pedestrian plaza is never driven; nor are driveways, alleys and paths |
| bus stops | each bus shelter of the map on the link whose kerb lane runs past it, on that side |

Everything is in plan metres (x east, z south). Offsets across a link are metres to the right of its travel."""
from __future__ import annotations

import math
import re
from collections import defaultdict

import numpy as np
import shapely
from shapely.geometry import LineString, Point

try:  # the 3D build runs with src/ on its path (scripts/build_city3d.py), the harness as the pedestrianworld package
    from street_ids import StreetPieceIds
except ImportError:  # pragma: no cover
    from ..street_ids import StreetPieceIds

from .mesh import as_geom, polygons

DRIVE_TYPES = {"1", "2", "3", "9"}   # NYC Centerline rw_type: street, highway, bridge, ramp
SNAP_M = 1.5          # centreline ends closer than this are one point
CLUSTER_M = 24.0      # junctions joined by a piece shorter than this are one junction (a dual carriageway, a bow tie)
SIGNAL_M = 20.0       # an OSM signal this close to a junction controls it
EDGE_SIGNAL_M = 25.0  # a junction this close to the map's edge keeps its OSM signal with one road
STOP_SIGN_M = 25.0    # an OSM stop sign this close to an approach's end stops it
VIADUCT_M = 6.5       # level 17 is driven this far over the ground (Park Avenue's viaduct round Grand Central)
STOP_BACK = 1.2       # a stop line stands this far before its zebra (config map2d.lanes.stop_back_m)
CLEAR_MIN = 3.0       # with no zebra, the stop line this far before the crossing road's kerb
LANE_DEFAULT_M = 3.2  # a lane, where the map gives a piece no lanes
LANE_MIN_M = 2.8      # lanes closer than this, middle to middle, are joined into one
KERB_SIDE_M = 1.6     # a lane's middle at least this far from the kerb beside it (half a bus, 1.28 m, and a little)
SHELTER_M = 9.0       # a bus shelter this close to a link's kerb lane is its stop
BUS_HALF = 6.1        # half a city bus (web/src/traffic/kinds.js: 12.2 m)
ROUNDABOUT = "Columbus Cir"
EXIT_M = 30.0         # a link ending this close to the map's edge with nowhere to go on is an exit
RING_LANES = (3.3, -0.2)   # Columbus Circle's two lanes, metres right of its centreline (kerb side first)
RING_LANE_M = 3.5
MID_BLOCK_M = 28.0    # a crossing further than this from both ends of its piece is mid-block: the piece splits there


def road_key(name: str) -> str:
    """A street's name without its E or W and its viaduct: the two sides of an avenue are one road."""
    n = re.sub(r"^(E|W)\s+", "", (name or "").strip())
    return re.sub(r"\s+Viaduct$", "", n)


def level_of(p: dict) -> str:
    lv = str(p.get("level") or "13")
    return "E" if lv == "17" else "G" if lv == "13" else "M" if lv == "mixed" else "U"


class Pt:
    """A union-find over points, by index."""

    def __init__(self):
        self.parent: list[int] = []

    def add(self) -> int:
        self.parent.append(len(self.parent))
        return len(self.parent) - 1

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, a: int, b: int) -> None:
        a, b = self.find(a), self.find(b)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def unit(v) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    n = float(np.hypot(*v))
    return v / n if n > 1e-9 else np.array([1.0, 0.0])


def end_dir(line: LineString, at_end: bool, reach: float = 6.0) -> np.ndarray:
    """The line's unit direction over its last (or first) ``reach`` metres, in its own direction."""
    L = line.length
    if at_end:
        a, b = line.interpolate(max(0.0, L - reach)), line.interpolate(L)
    else:
        a, b = line.interpolate(0.0), line.interpolate(min(L, reach))
    return unit((b.x - a.x, b.y - a.y))


def parse_hours(text: str | None) -> list[list[float]]:
    """DOT's bus lane hours as [start, end) spans in hours of the day; "24 Hours" (or nothing) is all day."""
    if not text or "24" in text:
        return [[0.0, 24.0]]
    spans = []
    for part in re.split(r"[/,]", text):
        m = re.findall(r"(\d{1,2})\s*(AM|PM)", part.upper())
        if len(m) == 2:
            h = [(int(a) % 12) + (12 if b == "PM" else 0) for a, b in m]
            spans.append([float(h[0]), float(h[1]) if h[1] > h[0] else 24.0])
    return spans or [[0.0, 24.0]]


class Piece:
    """One drivable centreline piece (or a part of one, split at a crossing)."""

    def __init__(self, pid, props, line, fit):
        self.pid, self.p, self.line, self.fit = pid, props, line, fit
        self.name = props.get("name") or ""
        self.road = road_key(self.name)
        self.trafdir = props.get("trafdir")
        self.level = level_of(props)
        self.ends = [None, None]  # point ids of its start and end

    def offset(self, o: float) -> float:
        """A 2D-map offset (metres right of the line) as fitted between the drawn kerbs."""
        return self.fit[1](o) if self.fit else o

    def half_width(self) -> float:
        if self.fit:
            return 0.5 * abs(self.fit[1](float(self.p.get("width_m") or 9) / 2) - self.fit[1](-float(self.p.get("width_m") or 9) / 2))
        return float(self.p.get("width_m") or 9.0) / 2


def lanes_for(piece: Piece, along: bool, bus_hours: dict) -> list[dict]:
    """The lanes driven one way of a piece, kerb side first: lat metres right of travel, use, hours, width."""
    sgn = 1 if along else -1
    want = 1 if along else -1
    if piece.name == ROUNDABOUT:
        # the circle's pieces lay their lanes out each its own way (as offset as 13 m, 2 to 5 of them), so a car going
        # round would jump between them: two lanes, the same all the way round, either side of the centreline
        return [{"lat": lat, "width": RING_LANE_M, "use": "travel"} for lat in RING_LANES]
    out = []
    section = piece.p.get("section") or []
    for band in section:
        if band["use"] not in ("travel", "bus") or int(band.get("dir") or 0) != want:
            continue
        a, b = piece.offset(band["from"]), piece.offset(band["to"])
        lane = {"lat": round(sgn * (a + b) / 2, 3), "width": round(abs(b - a), 2), "use": band["use"]}
        if band["use"] == "bus":
            lane["hours"] = bus_hours.get((piece.pid.split("#")[0], want), [[0.0, 24.0]])
        out.append(lane)
    if not out:
        W = float(piece.p.get("width_m") or 9.0)
        n = int(piece.p.get("lanes") or max(1, round(W / LANE_DEFAULT_M)))
        if piece.trafdir == "TW":
            k = max(1, n // 2)
            w = (W / 2) / k
            out = [{"lat": round((i + 0.5) * w, 3), "width": round(w, 2), "use": "travel"} for i in range(k)]
        else:
            w = W / max(1, n)
            out = [{"lat": round(-W / 2 + (i + 0.5) * w, 3), "width": round(w, 2), "use": "travel"} for i in range(n)]
    out.sort(key=lambda q: -q["lat"])  # kerb side (most to the right) first
    # lanes laid out beyond the street's own width (a section the 2D map fitted to a roadway beside this one): laid
    # again evenly over the roadway its direction may use, the whole of it one way, its right half two way
    W = float(piece.p.get("width_m") or 9.0)
    # the kerbs as drawn (never more than a metre past the street's own width: a roadbed drawn as one with the next
    # roadway's), right of travel
    kl, kr = sorted((sgn * max(-W / 2 - 1.0, piece.offset(-W / 2)), sgn * min(W / 2 + 1.0, piece.offset(W / 2))))
    lo, hi = (max(0.0, kl), kr) if piece.trafdir == "TW" else (kl, kr)
    if any(q["lat"] > hi + 0.6 or q["lat"] < lo - 0.6 for q in out):
        w = (hi - lo) / len(out)
        out = [{**q, "lat": round(hi - (i + 0.5) * w, 3), "width": round(w, 2)} for i, q in enumerate(out)]
    # and no lane so near a kerb that a bus in it stands over the pavement: its middle at least KERB_SIDE_M in
    for q in out:
        q["lat"] = round(min(q["lat"], kr - KERB_SIDE_M), 3)
        if piece.trafdir != "TW":
            q["lat"] = round(max(q["lat"], kl + KERB_SIDE_M), 3)
    # lanes closer than a wide vehicle (a bus is 2.55 m) are one lane: the narrowest neighbours join, at their middle
    while len(out) > 1:
        gaps = [out[i]["lat"] - out[i + 1]["lat"] for i in range(len(out) - 1)]
        i = int(np.argmin(gaps))
        if gaps[i] >= LANE_MIN_M:
            break
        a, b = out[i], out[i + 1]
        # a bus lane joined with a travel lane stays a bus lane, unless it was the way's only travel lane
        others = [q for k, q in enumerate(out) if k not in (i, i + 1)]
        keep_bus = any(q["use"] == "bus" for q in (a, b)) and any(q["use"] == "travel" for q in others)
        base = next((q for q in (a, b) if q["use"] == ("bus" if keep_bus else "travel")), a)
        # two lanes of one use meet in their middle; of a bus and a travel lane the one kept stays where it is painted
        lat = (a["lat"] + b["lat"]) / 2 if a["use"] == b["use"] else base["lat"]
        out[i:i + 2] = [{**base, "lat": round(lat, 3), "width": round(a["width"] + b["width"], 2)}]
    return out


def turn_sets(piece: Piece, along: bool, lanes: list[dict]) -> list[list[str]] | None:
    """OSM ``turn:lanes`` per lane, kerb side first, when the way is one-way and tags as many lanes as we drive."""
    tag = piece.p.get("osm_turn_lanes")
    if not tag or piece.trafdir == "TW":
        return None
    parts = tag.split("|")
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
            elif t in ("through", "none", ""):
                kinds.add("straight")
            if t.startswith("slight"):
                kinds.add("straight")
        out.append(sorted(kinds or {"straight"}))
    return out


def drivable_pieces(M, fits: dict) -> tuple[list[Piece], dict]:
    """Every centreline piece a car may drive, split at the crossings in its middle, and what was left out."""
    import shapely.ops

    ids = StreetPieceIds()
    car_free = [as_geom(f["geometry"]) for f in M.of("area", "pedestrian_plaza")]
    free_tree = shapely.STRtree(car_free) if car_free else None
    crossings = [q for f in M.of("area", "crossing") for q in polygons(as_geom(f["geometry"]))]
    cross_tree = shapely.STRtree(crossings)
    left = defaultdict(int)
    out: list[Piece] = []
    for f in M.of("street"):
        p = f["properties"]
        sid = ids(p.get("id"))  # every piece in the map's order, so the names are the 2D map's own
        if p.get("trafdir") not in ("FT", "TF", "TW"):
            left["not driven (trafdir)"] += 1
            continue
        if str(p.get("rw_type")) not in DRIVE_TYPES:
            left["driveway, alley or path"] += 1
            continue
        if level_of(p) == "U":
            left["below the ground (a tunnel)"] += 1
            continue
        line = as_geom(f["geometry"])
        if line.length < 0.5:
            left["shorter than half a metre"] += 1
            continue
        mid = line.interpolate(0.5, normalized=True)
        if free_tree is not None and len(free_tree.query(mid, predicate="intersects")):
            left["in a car-free plaza"] += 1
            continue
        # a crossing in the middle of the piece splits it there, so its zebra is at a link's end
        cuts = []
        for k in cross_tree.query(line, predicate="intersects"):
            hit = line.intersection(crossings[k])
            if hit.is_empty:
                continue
            s = line.project(hit.centroid)
            if MID_BLOCK_M < s < line.length - MID_BLOCK_M:
                cuts.append(s)
        cuts = sorted(set(round(s, 2) for s in cuts))
        bounds = [0.0] + [s for i, s in enumerate(cuts) if not i or s - cuts[i - 1] > 6.0] + [line.length]
        for k in range(len(bounds) - 1):
            part = shapely.ops.substring(line, bounds[k], bounds[k + 1])
            if part.length < 0.5:
                continue
            out.append(Piece(sid if len(bounds) == 2 else f"{sid}#{k}", p, part, fits.get(sid)))
        if len(bounds) > 2:
            left["split at a crossing in its middle"] += 1
    return out, dict(left)


def build_network(M, fits: dict, area, grid_deg: float) -> dict:
    """The road network as ``network.json`` holds it (see the module's docstring), with its counts."""
    pieces, left_out = drivable_pieces(M, fits)
    bus_hours = {}
    for f in M.of("bus_lane"):
        p = f["properties"]
        bus_hours[(p.get("of"), int(p.get("dir") or 1))] = parse_hours(p.get("hours"))

    # ---- points: centreline ends, snapped, on their level ----------------------------------------------------------
    uf = Pt()
    pts: list[tuple[float, float, str]] = []
    cell: dict = defaultdict(list)
    for pc in pieces:
        for e, (x, z) in enumerate((pc.line.coords[0], pc.line.coords[-1])):
            i = uf.add()
            pts.append((x, z, pc.level))
            pc.ends[e] = i
            key = (int(x // SNAP_M), int(z // SNAP_M))
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in cell.get((key[0] + dx, key[1] + dz), []):
                        a, b = pts[j][2], pc.level
                        same = a == b or "M" in (a, b)
                        if same and math.hypot(pts[j][0] - x, pts[j][1] - z) <= SNAP_M:
                            uf.join(i, j)
            cell[key].append(i)
    at_point = defaultdict(list)  # point root -> the pieces ending there
    for pc in pieces:
        for e in (0, 1):
            at_point[uf.find(pc.ends[e])].append(pc)

    # ---- junctions: points joined by a short piece between two junctions are one -------------------------------
    junction = {r for r, ps in at_point.items() if len(ps) >= 3}
    members = {r: [r] for r in at_point}
    internal = set()
    for pc in sorted(pieces, key=lambda q: q.line.length):
        a, b = uf.find(pc.ends[0]), uf.find(pc.ends[1])
        if pc.line.length >= CLUSTER_M or pc.name == ROUNDABOUT or a == b:
            continue
        if a not in junction or b not in junction:
            continue
        ra, rb = uf.find(a), uf.find(b)
        span = [pts[m][:2] for m in members.get(ra, [ra]) + members.get(rb, [rb])]
        xs, zs = [q[0] for q in span], [q[1] for q in span]
        if max(max(xs) - min(xs), max(zs) - min(zs)) > 45.0:
            continue
        uf.join(ra, rb)
        r = uf.find(ra)
        members[r] = members.pop(ra, [ra]) + members.pop(rb, [rb]) if ra != rb else members.get(r, [r])
        internal.add(id(pc))
    nodes: dict = {}
    for pc in pieces:
        for e in (0, 1):
            r = uf.find(pc.ends[e])
            n = nodes.setdefault(r, {"pts": [], "pieces": [], "levels": set()})
            n["pts"].append(pc.line.coords[-1 if e else 0])
            if id(pc) not in internal:
                n["pieces"].append((pc, e))
            n["levels"].add(pc.level)
    for r, n in nodes.items():
        n["x"] = float(np.mean([q[0] for q in n["pts"]]))
        n["z"] = float(np.mean([q[1] for q in n["pts"]]))
        n["lift"] = VIADUCT_M if "E" in n["levels"] and "G" not in n["levels"] else 0.0

    # ---- what stands at each junction: signals, stop signs, the roundabout ------------------------------------------
    node_list = list(nodes.keys())
    node_xz = np.array([[nodes[r]["x"], nodes[r]["z"]] for r in node_list])

    def nearest_node(x, z, within):
        d = np.hypot(node_xz[:, 0] - x, node_xz[:, 1] - z)
        k = int(np.argmin(d))
        if d[k] <= within:
            return node_list[k]
        # a big junction: any of its own points this close
        for r in node_list:
            if any(math.hypot(q[0] - x, q[1] - z) <= within * 0.6 for q in nodes[r]["pts"]):
                return r
        return None

    for f in M.of("marker", "signal"):
        x, z = f["geometry"]["coordinates"]
        r = nearest_node(x, z, SIGNAL_M)
        if r is not None:
            nodes[r].setdefault("signals", []).append(f["properties"].get("id"))
    stop_signs = [(f["geometry"]["coordinates"], f["properties"].get("id")) for f in M.of("marker", "stop")]
    for r, n in nodes.items():
        n["roundabout"] = any(pc.name == ROUNDABOUT for pc, _e in n["pieces"])

    # ---- directed links ---------------------------------------------------------------------------------------------
    links = []
    for pc in pieces:
        if id(pc) in internal or uf.find(pc.ends[0]) == uf.find(pc.ends[1]):
            continue  # inside a junction, or both its ends one point: nowhere to drive
        dirs = {"FT": [True], "TF": [False], "TW": [True, False]}[pc.trafdir]
        for along in dirs:
            coords = list(pc.line.coords) if along else list(pc.line.coords)[::-1]
            a, b = (uf.find(pc.ends[0]), uf.find(pc.ends[1])) if along else (uf.find(pc.ends[1]), uf.find(pc.ends[0]))
            lanes = lanes_for(pc, along, bus_hours)
            links.append({"pieces": [pc], "along": [along], "from": a, "to": b, "pts": [list(map(float, c)) for c in coords],
                          "lanes": lanes, "turns": turn_sets(pc, along, lanes) if along or pc.trafdir == "TF" else None,
                          "name": pc.name, "road": pc.road, "two_way": pc.trafdir == "TW"})

    # crossings: each crossing feature is one zebra slot; which link ends it lies at
    # each part of a crossing feature is a zebra of its own (OSM maps some junctions' crossings as one way all round)
    cross_feats, cross_geom = [], []
    for f in M.of("area", "crossing"):
        for q in polygons(as_geom(f["geometry"])):
            cross_feats.append(f)
            cross_geom.append(q)
    cross_tree = shapely.STRtree(cross_geom)

    def zebra_near(line: LineString, at_end: bool):
        """The crossing on this line nearest its end (or start), within 35 m: (index, s0, s1) along the line."""
        L = line.length
        best = None
        for k in cross_tree.query(line, predicate="intersects"):
            hit = line.intersection(cross_geom[k])
            if hit.is_empty:
                continue
            ss = [line.project(Point(c)) for g in getattr(hit, "geoms", [hit]) for c in g.coords]
            s0, s1 = min(ss), max(ss)
            d = (L - s1) if at_end else s0
            # within 35 m of that end, and in that half of the line (a short link's other end has its own)
            if d > 35.0 or (at_end and s1 < L * 0.5) or (not at_end and s0 > L * 0.5):
                continue
            if best is None or d < best[3]:
                best = (int(k), s0, s1, d)
        return best

    # a junction is one a car merely passes when only one piece goes on each way, with no zebra or control there
    def passing(r) -> bool:
        n = nodes[r]
        if n.get("signals") or len(n["pieces"]) != 2:
            return False
        for pc, e in n["pieces"]:
            if zebra_near(pc.line, at_end=bool(e)) is not None and (
                    (e and pc.line.length - zebra_near(pc.line, True)[2] < 3.0) or (not e and zebra_near(pc.line, False)[1] < 3.0)):
                return False
            for (sx, sz), _sid in stop_signs:
                q = pc.line.coords[-1 if e else 0]
                if math.hypot(sx - q[0], sz - q[1]) < STOP_SIGN_M:
                    return False
        return True

    merged = True
    while merged:
        merged = False
        into = defaultdict(list)
        outof = defaultdict(list)
        for L in links:
            into[L["to"]].append(L)
            outof[L["from"]].append(L)
        for L in links:
            r = L["to"]
            if not passing(r):
                continue
            nxt = [f for f in outof[r] if f is not L and f["pieces"][0] is not L["pieces"][-1]]
            if len(nxt) != 1:
                continue
            f = nxt[0]
            back = [g for g in into[r] if g is not f and g["pieces"][-1] is not f["pieces"][0]]
            if len(back) != 1 or back[0] is not L or f is L:
                continue
            if [q["use"] for q in L["lanes"]] != [q["use"] for q in f["lanes"]] or L["from"] == f["to"]:
                continue
            tail = f["pts"][1:] if math.hypot(f["pts"][0][0] - L["pts"][-1][0], f["pts"][0][1] - L["pts"][-1][1]) < 0.5 else f["pts"]
            L["pts"] = L["pts"] + tail
            L["pieces"] = L["pieces"] + f["pieces"]
            L["along"] = L["along"] + f["along"]
            L["to"] = f["to"]
            L["turns"] = f["turns"]
            links.remove(f)
            merged = True
            break

    # ---- each link's line, its stops and its zebras -----------------------------------------------------------------
    stop_lines = defaultdict(list)  # (piece id, "start" | "end") -> lines
    for f in M.of("lane_line"):
        p = f["properties"]
        if p.get("lane_line") == "stop":
            stop_lines[(p.get("of"), p.get("at_end"))].append(as_geom(f["geometry"]))
    zebras: dict = {}  # crossing index -> slot record

    def painted_stop(L, line):
        """Where along the link the 2D map paints its stop line at the end ahead, or None."""
        last, along = L["pieces"][-1], L["along"][-1]
        best = None
        for sl in stop_lines.get((last.pid.split("#")[0], "end" if along else "start"), []):
            if line.distance(sl.centroid) < 15.0:
                q = min(line.project(Point(c)) for c in sl.coords)  # its nearest end: a line drawn aslant stops every lane
                best = q if best is None else max(best, q)
        return best

    def slot(k: int, node) -> int:
        z = zebras.get(k)
        if z is None:
            rings = [[[round(float(x), 2), round(float(y), 2)] for x, y in
                      np.asarray(shapely.convex_hull(cross_geom[k]).exterior.coords)[:-1]]]
            z = zebras[k] = {"slot": len(zebras) + 1, "id": cross_feats[k]["properties"].get("id"), "rings": rings,
                             "node": node, "across": None}
        return z["slot"]

    for L in links:
        line = LineString(L["pts"])
        L["line"] = line
        Ln = line.length
        L["len"] = round(Ln, 3)
        n_from, n_to = nodes[L["from"]], nodes[L["to"]]
        others = lambda n, me: [pc for pc, _e in n["pieces"] if pc not in me]  # noqa: E731
        # the end ahead
        z = zebra_near(line, at_end=True)
        if z:
            k, s0, s1, _d = z
            L["cwIn"] = slot(k, L["to"])
            if zebras[k]["across"] is None:
                zebras[k]["across"], zebras[k]["dir"] = L["road"], [round(float(v), 4) for v in end_dir(line, True)]
            zebras[k]["width"] = round(s1 - s0, 2)
            s_out = min(Ln, s1 + 0.3)
            s_stop = s0 - STOP_BACK
            painted = painted_stop(L, line)
            if painted is not None and s0 - 15.0 < painted < s0:
                s_stop = painted - 0.35
            L["zIn"] = [round(s0, 3), round(s1, 3)]
        else:
            L["cwIn"] = 0
            ow = others(n_to, L["pieces"])
            clear = 0.0 if passing(L["to"]) else max([pc.half_width() for pc in ow] or [0.0])
            s_out = max(Ln * 0.5, Ln - clear)
            s_stop = s_out - (CLEAR_MIN if clear else 0.0)
            painted = painted_stop(L, line)
            if painted is not None and s_out - 15.0 < painted <= s_out:
                s_stop = painted - 0.35
            L["zIn"] = [round(s_stop, 3), round(s_out, 3)]
        z = zebra_near(line, at_end=False)
        if z:
            k, s0, s1, _d = z
            L["cwOut"] = slot(k, L["from"])
            if zebras[k]["across"] is None:
                zebras[k]["across"], zebras[k]["dir"] = L["road"], [round(float(v), 4) for v in end_dir(line, False)]
            zebras[k]["width"] = round(s1 - s0, 2)
            s_in = max(0.0, s0 - 0.3)
            L["zOut"] = [round(s0, 3), round(s1, 3)]
        else:
            L["cwOut"] = 0
            ow = others(n_from, L["pieces"])
            s_in = 0.0 if passing(L["from"]) else min(Ln * 0.4, max([pc.half_width() for pc in ow] or [0.0]))
            L["zOut"] = [round(s_in, 3), round(s_in, 3)]
        s_stop = max(0.5, min(s_stop, s_out))
        if s_stop < s_in + 1.0:  # a short link between two junctions: its box behind gives way to its stop ahead
            s_in = max(0.0, s_stop - 1.0)
        L["sIn"], L["sStop"], L["sOut"] = round(s_in, 3), round(s_stop, 3), round(s_out, 3)
        # a stop sign at the end ahead
        end = L["pts"][-1]
        L["stopSign"] = any(math.hypot(sx - end[0], sz - end[1]) < STOP_SIGN_M and line.distance(Point(sx, sz)) < 14.0
                            for (sx, sz), _i in stop_signs) and not n_to.get("signals")
        # heights: the ground, or over it on the viaduct (a ramp between its two ends' levels)
        lv = {pc.level for pc in L["pieces"]}
        if lv == {"E"}:
            L["lift"] = [VIADUCT_M, VIADUCT_M]
        elif "E" in lv or "M" in lv:
            L["lift"] = [n_from["lift"], n_to["lift"]]
        else:
            L["lift"] = [0.0, 0.0]

    # crossings at a junction that no link end claimed (on a piece inside it): the junction's own, for the sweeps
    for pc in pieces:
        if id(pc) not in internal:
            continue
        for k in cross_tree.query(pc.line, predicate="intersects"):
            slot(int(k), uf.find(pc.ends[0]))

    # ---- moves at each junction -------------------------------------------------------------------------------------
    for i, L in enumerate(links):
        L["index"] = i
    into = defaultdict(list)
    outof = defaultdict(list)
    for L in links:
        into[L["to"]].append(L)
        outof[L["from"]].append(L)
    for L in links:
        line = L["line"]
        d_in = end_dir(line, True)
        L["dirEnd"] = [round(float(d_in[0]), 4), round(float(d_in[1]), 4)]
        L["dirStart"] = [round(float(v), 4) for v in end_dir(line, False)]
    n_moves = defaultdict(int)
    for L in links:
        r = L["to"]
        d_in = np.array(L["dirEnd"])
        moves = []
        for f in outof[r]:
            if f["pieces"][0] is L["pieces"][-1] and f is not L:
                continue  # straight back up the piece it came down: a U-turn
            d_out = np.array(f["dirStart"])
            dot = float(d_in @ d_out)
            cross = float(d_in[0] * d_out[1] - d_in[1] * d_out[0])  # > 0: a right turn (x east, z south)
            if dot < -0.6:
                continue  # a U-turn
            kind = "straight" if dot > 0.82 else "right" if cross > 0 else "left"
            if kind == "left":
                # no left turn across a stream of its own road coming the other way
                opposed = [g for g in into[r] if g is not L and g["road"] == L["road"]
                           and float(np.array(g["dirEnd"]) @ d_in) < -0.7]
                if opposed:
                    continue
            moves.append({"to": f["index"], "type": kind})
            n_moves[kind] += 1
        L["moves"] = moves

    # a link with nowhere to go on is an exit where it reaches the map's edge (cars leave the map there, as the real
    # road runs on); anywhere else it is a dead end of the data, dropped, and so is what then leads only into it
    edge = area.boundary
    alive = {L["index"] for L in links}
    while True:
        dead = set()
        for L in links:
            if L["index"] not in alive:
                continue
            outs = [m for m in L["moves"] if m["to"] in alive]
            L["exit"] = not outs and edge.distance(Point(L["pts"][-1])) < EXIT_M
            if not outs and not L["exit"]:
                dead.add(L["index"])
        if not dead:
            break
        alive -= dead
    kept = [L for L in links if L["index"] in alive]
    dropped = [[[round(p[0], 1), round(p[1], 1)] for p in L["pts"]] for L in links if L["index"] not in alive]
    renum = {L["index"]: j for j, L in enumerate(kept)}
    for L in kept:
        L["moves"] = [{"to": renum[m["to"]], "type": m["type"]} for m in L["moves"] if m["to"] in renum]
    for j, L in enumerate(kept):
        L["index"] = j
    n_moves = defaultdict(int)
    for L in kept:
        for m in L["moves"]:
            n_moves[m["type"]] += 1

    # ---- junction control and signal groups -------------------------------------------------------------------------
    used_nodes = sorted({L["to"] for L in kept} | {L["from"] for L in kept})
    node_id = {r: k for k, r in enumerate(used_nodes)}
    grid = math.radians(grid_deg)  # the street grid's turn east of true north (config city3d.grid_deg)
    uptown = np.array([math.sin(grid), -math.cos(grid)])
    out_nodes = []
    for r in used_nodes:
        n = nodes[r]
        ins = [L for L in kept if L["to"] == r]
        groups: dict = {}
        for L in ins:
            g = groups.setdefault(L["road"], {"key": L["road"], "links": [], "dirs": []})
            g["links"].append(L["index"])
            g["dirs"].append(L["dirEnd"])
        # a road that changes its name at the junction is one group: approaches from opposite sides along one line
        keys = list(groups)
        for a in keys:
            for b in keys:
                if a >= b or a not in groups or b not in groups:
                    continue
                opposite = all(float(np.array(u) @ np.array(v)) < -math.cos(math.radians(15))
                               for u in groups[a]["dirs"] for v in groups[b]["dirs"])
                if opposite:
                    groups[a]["links"] += groups[b]["links"]
                    groups[a]["dirs"] += groups[b]["dirs"]
                    del groups[b]
        glist = []
        for g in groups.values():
            d = unit(np.mean([np.array(v) * (1 if float(np.array(v) @ uptown) >= 0 else -1) for v in g["dirs"]], axis=0))
            align = abs(float(d @ uptown))
            role = "avenue" if align > math.cos(math.radians(12)) else "street" if align < math.sin(math.radians(12)) else "diagonal"
            if g["key"] in ("Broadway",):
                role = "diagonal" if role != "avenue" else role
            travel = unit(np.mean(g["dirs"], axis=0))
            one_way = all(float(np.array(v) @ travel) > 0.7 for v in g["dirs"])
            glist.append({"key": g["key"], "role": role, "links": sorted(g["links"]), "dir": [round(float(d[0]), 3), round(float(d[1]), 3)],
                          "wave": [round(float(travel[0]), 3), round(float(travel[1]), 3)] if one_way else None})
        order = {"avenue": 0, "diagonal": 1, "street": 2}
        glist.sort(key=lambda g: (order[g["role"]], g["key"]))
        control = "roundabout" if n["roundabout"] else "signal" if n.get("signals") else "yield"
        scenery = False
        if control == "signal" and len(glist) == 1 and not any(L["cwIn"] for L in kept if L["to"] == r):
            if area.boundary.distance(Point(n["x"], n["z"])) > EDGE_SIGNAL_M:
                control = "yield"  # a signal over a road with nothing to give way to: leave it
            else:
                scenery = True
        # except at the map's edge, where the roads it gave way to were cut away with the map
        # outside: it keeps its signal, cycling as a road over a crossing of its own (web/src/real/signals.js), so the
        # scenery round the walkable fence looks as the real street does; marked scenery, traffic drives through it
        # (web/src/real/layers/traffic.js), as it did when the node gave way
        for g in glist:
            for li in g["links"]:
                kept[li]["group"] = g["key"]
                kept[li]["role"] = g["role"]
        if control == "roundabout":
            for li in (L["index"] for L in ins):
                kept[li]["giveWay"] = kept[li]["name"] != ROUNDABOUT
                kept[li]["priority"] = kept[li]["name"] == ROUNDABOUT  # going round: on, without taking turns
        out_nodes.append({"id": node_id[r], "x": round(n["x"], 2), "z": round(n["z"], 2), "lift": n["lift"],
                          "control": control, "signals": n.get("signals", []), "groups": glist,
                          **({"scenery": True} if scenery else {}),
                          "zebras": sorted({z["slot"] for z in zebras.values() if z["node"] == r})})

    # ---- bus stops: each shelter on the link whose kerb lane runs past it, on that side ------------------------------
    shelters = []
    for f in M.of("marker", "bus_shelter"):
        x, z = f["geometry"]["coordinates"]
        best = None
        for L in kept:
            line = L["line"]
            if line.distance(Point(x, z)) > 25:
                continue
            s = line.project(Point(x, z))
            if not (L["zOut"][1] - 4 < s < L["sStop"] + 4):
                continue
            c = line.interpolate(s)
            d = unit(np.array(line.interpolate(min(line.length, s + 1)).coords[0]) - np.array(line.interpolate(max(0, s - 1)).coords[0]))
            right = float((x - c.x) * -d[1] + (z - c.y) * d[0])
            kerb = L["lanes"][0]["lat"]
            gap = right - kerb
            if right <= 0 or gap > SHELTER_M or gap < -1.0:
                continue
            if best is None or gap < best[2]:
                best = (L, s, gap)
        if best:
            L, s, _g = best
            # where a bus's middle stands to serve it: its 12 m body between the zebra behind and the stop line ahead
            lo, hi = L["zOut"][1] + BUS_HALF + 1.0, L["sStop"] - BUS_HALF - 0.5
            if hi < lo:
                continue
            s = min(max(s, lo), hi)
            if any(abs(q["along"] - s) < 2 * BUS_HALF + 2 for q in L.get("busStops", [])):
                continue  # one bus length after another on the same kerb: the first one serves
            L.setdefault("busStops", []).append({"id": f["properties"].get("id"), "along": round(s, 2), "x": x, "z": z})
            L["busStops"].sort(key=lambda q: q["along"])
            shelters.append({"id": f["properties"].get("id"), "link": L["index"], "along": round(s, 2), "x": x, "z": z,
                             "on": f["properties"].get("at")})
    for L in kept:
        L["busRoute"] = bool(L.get("busStops")) or any(q["use"] == "bus" for q in L["lanes"])

    out_links = []
    for L in kept:
        rec = {k: L[k] for k in ("index", "name", "road", "len", "exit", "sIn", "sStop", "sOut", "zIn", "zOut", "cwIn", "cwOut",
                                 "lanes", "moves", "dirStart", "dirEnd", "lift", "busRoute", "two_way")}
        rec["from"], rec["to"] = node_id[L["from"]], node_id[L["to"]]
        rec["pts"] = [[round(p[0], 2), round(p[1], 2)] for p in L["pts"]]
        rec["pieces"] = [pc.pid for pc in L["pieces"]]
        rec["trafdir"] = [pc.trafdir for pc in L["pieces"]]
        rec["level"] = sorted({pc.level for pc in L["pieces"]})
        for k in ("turns", "group", "role", "busStops", "stopSign", "giveWay", "priority"):
            if L.get(k) not in (None, False):
                rec[k] = L[k]
        out_links.append(rec)
    zlist = sorted(zebras.values(), key=lambda z: z["slot"])
    for z in zlist:
        z["node"] = node_id.get(z["node"])
    counts = {"links": len(out_links), "nodes": len(out_nodes), "zebras": len(zlist), "shelters": len(shelters),
              "signalled": sum(n["control"] == "signal" for n in out_nodes),
              "roundabout": sum(n["control"] == "roundabout" for n in out_nodes),
              "stop_signs": sum(1 for L in out_links if L.get("stopSign")), "moves": dict(n_moves),
              "dropped_dead_ends": len(links) - len(kept), "exits": sum(1 for L in kept if L["exit"]), "left_out": left_out,
              "three_phase": sum(1 for n in out_nodes if n["control"] == "signal" and len(n["groups"]) >= 3)}
    return {"links": out_links, "nodes": out_nodes, "zebras": zlist, "shelters": shelters, "counts": counts,
            "viaduct_m": VIADUCT_M, "dropped": dropped, "uptown": [round(float(c), 6) for c in uptown]}
