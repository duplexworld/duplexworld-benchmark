# the road signs over the whole map: street name blades, ONE WAY, no turn and speed limit signs, placed at build time
"""The road signs layer's data (``web/src/real/layers/signs.js`` draws it), built over the road network already
built (``data/network/``, C06), the frozen release's road lines and footprints (the checked copy, ``release.py``),
the street things (``data/things.json``) and OpenStreetMap's building addresses (the Geofabrik extract as
``tools/citymap`` read it, ``paths.region_work``/``osm/buildings.ndjson``). Written beside the network:

| file | what |
|---|---|
| ``signs/<i>_<k>.json`` | the signed junctions whose centre lies in that 2048 m block: each post and what it carries; and the speed limit signs standing in it (``limits``: x, z, the junction's y, the way it faces, mph, size, why, link) |

and the index's ``signs`` entry (the blocks, the counts, the sources with their sha256, the folder's own sha256).

**Which junctions.** Every junction of the network where at least two differently named streets a car can use meet
(``CAR_CLASSES``: not a freeway, a ramp (``*_link``) or a road without a name), whether it has a signal, a stop sign
or neither. A junction any freeway or ramp link touches is skipped whole, and so is one on a bridge, a deck, in a
tunnel or on a road the level solver lifted (its posts would stand on the ground under it). A street that only
changes its name going straight on (two arms, nearly opposite) is no junction.

**Where the posts stand (fixed rules, no randomness).** The arms of the junction are its named car streets leaving
it, one per street and way (a two-way street's two links are one arm). A post stands at each corner between two
arms next to each other round the junction: the point behind both kerbs, ``SETBACK`` metres behind each (the
prototype's rule at Kearny and Bush, made general: along each arm by the other's half width over the sine of the
angle between them). Between two arms nearly in line (a T's far side) it stands on the bisector behind the kerb.
A street's half width is the road as the tiles draw it (the release's ``road_width_m``, or a C02 roadway's
``width_m``); a link with none has its lanes and a 2.4 m parking strip a side (the prototype's rule). On a pavement too narrow for that it
stands nearer the kerb (``NARROW_SETBACKS``). A post is moved
along the kerb (along either arm, away from the junction, in quarter metres up to ``SHIFT_MAX``, the nearer first)
until it stands off every drawn road (``KERB_CLEAR`` past its edge), outside every footprint (``WALL_CLEAR`` from its
walls, the blades' ends outside too) and ``POLE_CLEAR`` from every street thing and every post already placed;
a corner with no such spot gets no post (counted).

**What each post carries.** Two street name blades (the two streets whose arms make its corner; on a T's far side
the through street and the stem), the street carrying more lanes through the junction on the lower blade. Each
blade is parallel to its street there and shows the hundred block at each end (below). ONE WAY (MUTCD R6-1) on the
two far corners as each other street's drivers come up, for a street whose every link there is one way, its arrow
the way the street runs. No left or right turn (R3-1, R3-2) on the far right corner of an approach whose left or
right exists in the street layout (a link leaving the junction that way) but has no move in the network to it; its
``cause`` says why the network has none: ``oncoming`` (the traffic engine's rule, no left turn across a road's own
stream coming the other way, ``network.make_moves``) or ``build`` (the network's other passes). Signs below the
blades stack down from ``STACK_TOP``; one that would hang lower than ``LOWEST`` moves to the near right corner, or
is left out (counted).

**Block numbers.** OpenStreetMap's ``addr:housenumber`` and ``addr:street`` on buildings (ODbL), matched by street
name (both normalised: ``street_key``) to the stretch of the street beyond each arm: the arm's own link and the
links that carry the same street straight on, to ``BLOCK_REACH_M``, buildings whose centre lies within
``ADDRESS_LATERAL_M`` of it. The number is the hundred (rounded down) most common among the ``NEAREST`` addresses
nearest the junction along it (the nearest's on a tie): the block that starts at the junction. No address there, no number: the blade shows the name alone (never a guess). DataSF's
Assessor roll as fetched (``data/open``, ``data/region``) has no addresses (its query took no ``property_location``),
so it gives none.

**Speed limit signs.** MUTCD R2-1 (white, SPEED LIMIT over the number in mph) beside the road, built
after the junctions' posts and kept clear of them by the same ``Placer``. The limit is the network's own: each link's
``mph`` (OSM ``maxspeed``, else the California Vehicle Code default by class, ``network.DEFAULT_MPH``), shown rounded
to a whole number as the car's screen shows it (``shown_mph``). Signed links are the car streets (``car_link``, not
``service``: no driveways or parking aisles) and the freeways' main lines (``motorway``, never a ramp), not raised
(a bridge, a deck, a tunnel or a road the level solver lifted: the post would stand on the ground under it). Each
link's way on is its straight move's link (``straight_on``: the best lined up of the moves the network types
``straight``), so the signs follow a drive. Fixed rules, no randomness, per direction of travel:

- **a change of limit**: where the limit on the link leaving a junction differs from the straight-on link coming in,
 a sign just past the junction (``LIMIT_FIRST`` metres on, then along the kerb up to ``LIMIT_SEARCH`` more);
- **a repeat**: every ``LIMIT_SPACING`` metres (400 m on a street, ``FREEWAY_SPACING`` on a freeway) of driving since
 the last sign, counted through the straight-on links, the next one at the first room after that; a street a driver
 turns onto starts the count at nought (no sign at every T).

The post stands on the right of the travel direction, the plate's near edge ``LIMIT_EDGES`` behind the kerb (MUTCD
2A.19's 2 ft on a street, 12 ft from the travelled way on a freeway, else nearer on a narrow pavement), facing the
drivers coming up; the plate's size by the road (MUTCD 2009 Table 2B-1: 24 x 30 in on a one lane way, 30 x 36 in on
more lanes, 36 x 48 in on an expressway, 48 x 60 in on a freeway), its bottom 7 ft up (MUTCD 2A.18). A sign with no
room on its stretch waits for the next link (a change of limit then signs at the next junction), counted.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import shutil
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import shapely

from . import geom as G

FORMAT = "californiaworld-signs/2"  # (2: each block's "limits", the speed limit signs)
# the streets a car uses that get blades (OSM's highway classes on the network's links); freeways and ramps never
CAR_CLASSES = {"residential", "tertiary", "secondary", "primary", "unclassified", "trunk", "living_street", "service", None}
FREEWAY = {"motorway", "motorway_link"}
PARKING = 2.4           # a link's parking strip a side where the map gives no road width (the prototype's rule)
SETBACK = 0.7           # a post stands this far behind the kerb (the prototype's)
NARROW_SETBACKS = (0.5, 0.35)  # (and on a pavement too narrow for that, nearer the kerb: these, in turn)
KERB_CLEAR = 0.3        # and at least this far off any drawn road's edge
WALL_CLEAR = 0.3        # and this far from a footprint's walls
POLE_CLEAR = 0.5        # and this far from a street thing or another post
BLADE_HALF = 0.56       # half a blade's length (1.12 m): its ends kept out of the footprints too
SHIFT_STEP, SHIFT_MAX = 0.25, 6.0
CORNER_MAX = 35.0       # a corner whose post would stand further than this from the junction (a sharp fork) has none
ARM_JOIN = math.cos(math.radians(25))  # two links of one street this close in direction are one arm
STRAIGHT_GAP = math.radians(160)       # two arms this far apart or more are in line (a T's far side)
NARROW_GAP = math.radians(20)          # and closer than this make no corner
NAME_CHANGE = -0.87     # two arms only, nearly opposite (150 degrees): a street changing its name, no junction
# the moves as the network types them (network.py U_TURN_DOT, STRAIGHT_DOT, OPPOSED_DOT)
U_TURN_DOT, STRAIGHT_DOT, OPPOSED_DOT = -0.6, 0.82, 0.7
# the plates (metres, real life, MUTCD 2009; the blades as San Francisco's, about 42 x 9 in)
ONE_WAY_H, NO_TURN_H, GAP = 0.305, 0.762, 0.055
STACK_TOP = 2.775       # the top of the first sign under the blades (the prototype's first ONE WAY, centred at 2.62 m)
LOWEST = 1.8            # no sign's bottom lower than this (MUTCD 2A.18's 7 ft, less the foot it allows a second sign)
BLOCK_REACH_M = 120.0   # the street beyond a junction read for its addresses
NEAREST = 3             # the addresses nearest the junction along it that decide its hundred
ADDRESS_LATERAL_M = 45.0
# the speed limit signs (MUTCD R2-1; see the docstring)
LIMIT_SPACING = 400.0   # a street's repeat: metres of driving since the last sign
FREEWAY_SPACING = 1600.0  # a freeway's (about a mile)
LIMIT_FIRST = 20.0      # a sign's first try, metres along the link from the junction (past the corner post and the crossing)
LIMIT_SEARCH = 36.0     # and further along the kerb, up to this many metres more
LIMIT_STEP = 1.0
LIMIT_END = 3.0         # never nearer the link's far end than this
LIMIT_EDGES = (0.6, 0.45, 0.3)   # the plate's near edge behind the kerb (a street), in turn
FREEWAY_EDGES = (3.6, 2.4, 1.2)  # and from the travelled way's edge (a freeway)
LIMIT_SIZES = ((0.610, 0.762), (0.762, 0.914), (0.914, 1.219), (1.219, 1.524))  # (w, h) m: one lane, more, expressway, freeway
LIMIT_BOTTOM = 2.13     # the plate's bottom over the ground (7 ft)
LIMIT_CLASSES = (CAR_CLASSES - {"service"}) | {"motorway"}
# the stop and yield signs and the signal poles from the network (control_things)
CONTROL_KINDS = ("signal", "stop_sign", "give_way")
CONTROL_HALF = 0.4      # half a stop or yield plate's width (30 in R1-1), and a signal head's
CONTROL_BACK = 8.0      # metres before the stop line a sign may stand when the line itself has no room
CONTROL_FAR = 6.0       # and metres further on past the cross road's kerb a far side signal pole may stand
CONTROL_STEP = 0.5

# USPS Publication 28, Appendix C1: the street suffixes' standard abbreviations (the ones the map's names use), as
# MUTCD 2009 2D.43 allows on street name signs
SUFFIX = {
    "ALLEY": "ALY", "ANNEX": "ANX", "ARCADE": "ARC", "AVENUE": "AVE", "AV": "AVE", "BEACH": "BCH", "BEND": "BND",
    "BLUFF": "BLF", "BOULEVARD": "BLVD", "BRANCH": "BR", "BRIDGE": "BRG", "BROOK": "BRK", "BYPASS": "BYP",
    "CANYON": "CYN", "CAUSEWAY": "CSWY", "CENTER": "CTR", "CENTRE": "CTR", "CIRCLE": "CIR", "CLIFF": "CLF", "CLUB": "CLB",
    "COMMON": "CMN", "COMMONS": "CMNS", "CORNER": "COR", "COURSE": "CRSE", "COURT": "CT", "COURTS": "CTS", "COVE": "CV",
    "CREEK": "CRK", "CRESCENT": "CRES", "CREST": "CRST", "CROSSING": "XING", "DALE": "DL", "DRIVE": "DR",
    "ESTATES": "ESTS", "EXPRESSWAY": "EXPY", "EXTENSION": "EXT", "FREEWAY": "FWY", "GARDENS": "GDNS",
    "GATEWAY": "GTWY", "GLEN": "GLN", "GREEN": "GRN", "GROVE": "GRV", "HARBOR": "HBR", "HEIGHTS": "HTS",
    "HIGHWAY": "HWY", "HILL": "HL", "HILLS": "HLS", "HOLLOW": "HOLW", "ISLAND": "IS", "JUNCTION": "JCT", "KNOLL": "KNL",
    "LAKE": "LK", "LANDING": "LNDG", "LANE": "LN", "MANOR": "MNR", "MEADOW": "MDW", "MEADOWS": "MDWS",
    "MOUNTAIN": "MTN", "PARKWAY": "PKWY", "PLACE": "PL", "PLAZA": "PLZ", "POINT": "PT", "PORT": "PRT",
    "RANCH": "RNCH", "RIDGE": "RDG", "ROAD": "RD", "SQUARE": "SQ", "STREET": "ST", "TERRACE": "TER", "TRAIL": "TRL",
    "TURNPIKE": "TPKE", "VALLEY": "VLY", "VIEW": "VW", "VILLAGE": "VLG", "VISTA": "VIS",
}
DIRECTION = {"NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W", "NORTHEAST": "NE", "NORTHWEST": "NW",
             "SOUTHEAST": "SE", "SOUTHWEST": "SW"}
WORDS = {"JUNIOR": "JR", "SAINT": "ST"}


def display_name(name: str) -> str:
    """A street's name as its blade shows it: capitals, the suffix (and a direction after it) abbreviated (USPS)."""
    t = re.sub(r"[.,]", "", str(name or "")).upper().split()
    if not t:
        return ""
    t = [WORDS.get(w, w) if i > 0 else w for i, w in enumerate(t)]
    if len(t) >= 2 and t[-1] in DIRECTION and t[-2] in SUFFIX:
        t[-1] = DIRECTION[t[-1]]
        t[-2] = SUFFIX[t[-2]]
    elif len(t) >= 2 and t[-1] in SUFFIX:
        t[-1] = SUFFIX[t[-1]]
    return " ".join(t)


def street_key(name: str) -> str:
    """The name addresses and links are matched by: the blade's name with a leading direction and SAINT shortened too."""
    t = display_name(name).split()
    if len(t) >= 2 and t[0] in DIRECTION:
        t[0] = DIRECTION[t[0]]
    if len(t) >= 2 and t[0] == "SAINT":
        t[0] = "ST"
    return " ".join(t)


def house_number(s: str):
    m = re.match(r"\s*(\d{1,6})", s or "")
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------------------------------------- geometry helpers
def unit(v):
    n = math.hypot(v[0], v[1]) or 1.0
    return (v[0] / n, v[1] / n)


def seg_dist(px, pz, ax, az, bx, bz) -> float:
    dx, dz = bx - ax, bz - az
    L = dx * dx + dz * dz
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / L))
    return math.hypot(px - ax - t * dx, pz - az - t * dz)


class Hash:
    """A grid of cells over the plan, each holding what touches it (a segment with its reach, a point)."""

    def __init__(self, cell: float):
        self.cell, self.cells = cell, defaultdict(list)

    def key(self, x, z):
        return (int(math.floor(x / self.cell)), int(math.floor(z / self.cell)))

    def add_box(self, x0, z0, x1, z1, item):
        c = self.cell
        for i in range(int(math.floor(x0 / c)), int(math.floor(x1 / c)) + 1):
            for k in range(int(math.floor(z0 / c)), int(math.floor(z1 / c)) + 1):
                self.cells[(i, k)].append(item)

    def at(self, x, z):
        return self.cells.get(self.key(x, z), ())


# ------------------------------------------------------------------------------------------------------- the inputs
def read_network(net_dir: Path, blocks: list) -> tuple[dict, dict]:
    links, nodes = {}, {}
    for b in blocks:
        doc = json.loads((net_dir / b["file"]).read_text())
        for L in doc["links"]:
            links.setdefault(L["index"], L)
        for n in doc["nodes"]:
            nodes.setdefault(n["id"], n)
    return links, nodes


def read_release(mapfile: Path, levels: dict, log=print) -> dict:
    """The drawn roads (each line's segments with its half width, those not raised), the C02 road outlines, every
 footprint, and each road line's half width by its seq (the release's line number, as the network's ``seqs``)."""
    roads = Hash(16.0)
    half_of: dict = {}
    footprints = []
    t0 = time.time()
    n_lines = 0
    with gzip.open(mapfile, "rt") as f:
        for seq, line in enumerate(f, 1):
            if seq == 1:
                continue
            if '"kind":"footprint"' in line:
                g = json.loads(line)["geometry"]
                polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"] if g["type"] == "MultiPolygon" else []
                for rings in polys:
                    if rings and len(rings[0]) >= 4:
                        footprints.append(shapely.Polygon(rings[0], rings[1:]))
                continue
            if '"kind":"street"' not in line and '"kind":"roadway"' not in line:
                continue
            feat = json.loads(line)
            p, g = feat["properties"], feat["geometry"]
            if p.get("kind") not in ("street", "roadway") or g["type"] != "LineString":
                continue
            if not G.drawn_as_road(p):
                continue
            hw = G.road_width(p) / 2
            half_of[seq] = hw
            L = levels.get(str(seq))
            raised = bool(p.get("bridge") or p.get("tunnel")) or (L is not None and (L["bridge"] or L["tunnel"] or
                     max((a - b for a, b in zip(L["y"], L["base"])), default=0.0) > 1.5))
            if raised:
                continue
            c = g["coordinates"]
            r = hw + KERB_CLEAR
            for (ax, az), (bx, bz) in zip(c, c[1:]):
                roads.add_box(min(ax, bx) - r, min(az, bz) - r, max(ax, bx) + r, max(az, bz) + r, (ax, az, bx, bz, hw))
            n_lines += 1
    log(f"signs: release read, {n_lines} drawn road lines, {len(footprints)} footprints ({time.time() - t0:.0f} s)")
    return {"roads": roads, "half_of": half_of, "footprints": footprints}


def read_addresses(buildings: Path, log=print) -> dict:
    """OSM's building addresses (``addr:housenumber``, ``addr:street``, as citymap joined them), by street key: arrays
 of the buildings' centres and house numbers."""
    by = defaultdict(list)
    t0 = time.time()
    n = 0
    with open(buildings) as f:
        for line in f:
            if '"address"' not in line:
                continue
            p = json.loads(line)["properties"]
            a = p.get("address")
            if not a or " " not in a:
                continue
            hn, street = a.split(" ", 1)
            num = house_number(hn)
            key = street_key(street)
            if num is None or not key or not hn[:1].isdigit():
                continue
            by[key].append((p["cx"], p["cz"], num))
            n += 1
    out = {k: np.array(v, dtype=np.float64) for k, v in by.items()}
    log(f"signs: {n} building addresses on {len(out)} streets ({time.time() - t0:.0f} s)")
    return out


# --------------------------------------------------------------------------------------------------------- the build
def half_width(L: dict, half_of: dict) -> float:
    """A link's road half width as the tiles draw it (its lines' widest), else its lanes and a parking strip."""
    hw = [half_of[s] for s in L.get("seqs") or [] if s in half_of]
    if hw:
        return max(hw)
    return max(abs(q["lat"]) + (q.get("width") or 3.2) / 2 for q in L["lanes"]) + PARKING


def car_link(L: dict) -> bool:
    return bool(L["name"]) and L["cls"] in CAR_CLASSES


def raised_link(L: dict) -> bool:
    return bool(L.get("bridge") or L.get("tunnel") or L.get("deck")) or any(
        (d is not None and not (isinstance(d, float) and math.isnan(d)) and d > 1.5) for d in (L.get("dy") or []))


def outward(L: dict, node: int) -> list:
    """A link's points from the junction outward."""
    return L["pts"] if L["from"] == node else L["pts"][::-1]


class Arm:
    __slots__ = ("name", "key", "d", "links", "hw", "lanes", "angle", "pts", "number", "oneway_in")

    def __init__(self, name, d, L, hw):
        self.name, self.key, self.d, self.links, self.hw = name, street_key(name), d, [L], hw
        self.lanes = len(L["lanes"])
        self.angle = math.atan2(d[1], d[0])
        self.pts, self.number = None, None


def arms_of(node, into, outof, half_of):
    arms: list[Arm] = []
    for L in sorted(outof + into, key=lambda q: q["index"]):
        if not car_link(L):
            continue
        d = tuple(L["dirStart"]) if L["from"] == node["id"] else (-L["dirEnd"][0], -L["dirEnd"][1])
        name = display_name(L["name"])
        hw = half_width(L, half_of)
        for a in arms:
            if a.name == name and a.d[0] * d[0] + a.d[1] * d[1] > ARM_JOIN:
                a.links.append(L)
                a.hw = max(a.hw, hw)
                a.lanes += len(L["lanes"])
                break
        else:
            arms.append(Arm(name, unit(d), L, hw))
    arms.sort(key=lambda a: a.angle)
    return arms


def widen(node, arms, roads: Hash) -> None:
    """An arm's half width as widest road drawn along it (the map draws some streets twice, a city's line and OSM's
 roadway): every drawn line within a metre of the arm's line, 6 m out, and running its way."""
    for a in arms:
        px, pz = node["x"] + 6.0 * a.d[0], node["z"] + 6.0 * a.d[1]
        for (ax, az, bx, bz, hw) in roads.at(px, pz):
            u = unit((bx - ax, bz - az))
            if abs(u[0] * a.d[0] + u[1] * a.d[1]) > 0.9 and seg_dist(px, pz, ax, az, bx, bz) < 1.0:
                a.hw = max(a.hw, hw)


def corners_of(node, arms, setback=SETBACK):
    """Each corner between two arms next to each other round the junction: (point, arm a, arm b, bisector), the post
 ``setback`` metres behind both kerbs."""
    out = []
    n = len(arms)
    for i in range(n):
        a, b = arms[i], arms[(i + 1) % n]
        if n == 1:
            break
        g = (b.angle - a.angle) % (2 * math.pi)
        if g < NARROW_GAP:
            continue
        mid = a.angle + g / 2
        m = (math.cos(mid), math.sin(mid))
        if g < STRAIGHT_GAP:
            s = math.sin(g)
            ua, ub = (b.hw + setback) / s, (a.hw + setback) / s
            x = node["x"] + ua * a.d[0] + ub * b.d[0]
            z = node["z"] + ua * a.d[1] + ub * b.d[1]
        else:
            r = (max(a.hw, b.hw) + setback) / max(math.sin(g / 2), 0.7)
            x, z = node["x"] + r * m[0], node["z"] + r * m[1]
        if math.hypot(x - node["x"], z - node["z"]) > CORNER_MAX:
            continue
        out.append({"x": x, "z": z, "a": a, "b": b, "m": m, "gap": g, "i": i})
    return out


class Placer:
    """Where a post may stand: off the drawn roads, out of the footprints, clear of the poles and other posts."""

    def __init__(self, roads: Hash, footprints: list, things: dict):
        self.roads = roads
        self.tree = shapely.STRtree(footprints)
        self.fp = footprints
        self.poles = Hash(2.0)
        for kind, items in things.items():
            for q in items:
                self.poles.add_box(q[0], q[2], q[0], q[2], (q[0], q[2]))
        self.why = Counter()

    def ok(self, x, z, dirs, half=BLADE_HALF) -> bool:
        for (ax, az, bx, bz, hw) in self.roads.at(x, z):
            if seg_dist(x, z, ax, az, bx, bz) < hw + KERB_CLEAR:
                self.why["road"] += 1
                return False
        c = self.poles.cell
        i, k = self.poles.key(x, z)
        for di in (-1, 0, 1):
            for dk in (-1, 0, 1):
                for (px, pz) in self.poles.cells.get((i + di, k + dk), ()):
                    if abs(px - x) < POLE_CLEAR and abs(pz - z) < POLE_CLEAR and math.hypot(px - x, pz - z) < POLE_CLEAR:
                        self.why["pole"] += 1
                        return False
        if len(self.tree.query(shapely.Point(x, z), predicate="dwithin", distance=WALL_CLEAR)):
            self.why["footprint"] += 1
            return False
        for d in dirs:
            for s in (1, -1):
                if len(self.tree.query(shapely.Point(x + s * half * d[0], z + s * half * d[1]), predicate="intersects")):
                    self.why["blade in a footprint"] += 1
                    return False
        _ = c
        return True

    def place(self, corner, dirs):
        """The corner's point, or the nearest along its kerbs that is clear; (x, z, shifted metres) or None."""
        x, z = corner["x"], corner["z"]
        if self.ok(x, z, dirs):
            return x, z, 0.0
        da, db = corner["a"].d, corner["b"].d
        t = SHIFT_STEP
        while t <= SHIFT_MAX + 1e-9:
            for d in (da, db):
                px, pz = x + t * d[0], z + t * d[1]
                if self.ok(px, pz, dirs):
                    return px, pz, t
            t += SHIFT_STEP
        return None

    def taken(self, x, z):
        self.poles.add_box(x, z, x, z, (x, z))


def block_stretch(node_id, arm, nodes, links_from, signed, cap=BLOCK_REACH_M):
    """The street beyond an arm: its link, then the links carrying the same street straight on (through the junctions
 of alleys and of other streets, which in San Francisco do not change the hundred), to ``cap`` metres; points from
 the junction outward."""
    L = arm.links[0]
    pts = list(outward(L, node_id))
    far = L["to"] if L["from"] == node_id else L["from"]
    total = L["len"]
    seen = {L["index"]}
    d = unit((pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])) if len(pts) >= 2 else arm.d
    while total < cap:
        nxt = None
        for M in links_from.get(far, ()):
            if M["index"] in seen or display_name(M["name"]) != arm.name:
                continue
            q = outward(M, far)
            e = unit((q[1][0] - q[0][0], q[1][1] - q[0][1]))
            if e[0] * d[0] + e[1] * d[1] > STRAIGHT_DOT:
                nxt = (M, q)
                break
        if not nxt:
            break
        M, q = nxt
        seen.add(M["index"])
        pts += q[1:]
        total += M["len"]
        far = M["to"] if M["from"] == far else M["from"]
        d = unit((q[-1][0] - q[-2][0], q[-1][1] - q[-2][1]))
    return pts


def hundred(pts, addr):
    """The most common hundred among the addresses along a stretch (rounded down; the lower on a tie), or None."""
    if addr is None or len(pts) < 2:
        return None
    P = np.asarray(pts, dtype=np.float64)
    x0, z0 = P.min(0) - ADDRESS_LATERAL_M
    x1, z1 = P.max(0) + ADDRESS_LATERAL_M
    m = (addr[:, 0] >= x0) & (addr[:, 0] <= x1) & (addr[:, 1] >= z0) & (addr[:, 1] <= z1)
    if not m.any():
        return None
    A = addr[m]
    A_ = A[:, :2]
    a, b = P[:-1], P[1:]
    ab = b - a
    seg_len = np.hypot(ab[:, 0], ab[:, 1])
    cum = np.concatenate([[0.0], np.cumsum(seg_len)])
    total = cum[-1]
    L2 = np.maximum(seg_len ** 2, 1e-9)
    # each address against each segment: the nearest point, its distance and its metres along
    t = np.clip(((A_[:, None, :] - a[None]) * ab[None]).sum(-1) / L2[None], 0, 1)
    near = a[None] + t[..., None] * ab[None]
    dist = np.hypot(*(A_[:, None, :] - near).transpose(2, 0, 1))
    j = dist.argmin(1)
    s = cum[j] + t[np.arange(len(A)), j] * seg_len[j]
    dmin = dist[np.arange(len(A)), j]
    keep = (dmin <= ADDRESS_LATERAL_M) & (s >= 1.0) & (s <= total - 1.0)
    if not keep.any():
        return None
    order = np.argsort(s[keep], kind="stable")[:NEAREST]
    near = [int(n) // 100 * 100 for n in A[keep, 2][order]]
    c = Counter(near)
    best = max(c.values())
    return next(h for h in near if c[h] == best)


def shown_mph(mph) -> int:
    """The number a speed limit sign shows: the link's mph to a whole number, as the car's screen rounds it."""
    return int(math.floor(float(mph) + 0.5))


def limit_link(L: dict) -> bool:
    """A link that gets speed limit signs: a named car street (not a service way) or a freeway's main line, not raised."""
    if L["cls"] not in LIMIT_CLASSES or not (L["name"] or L["cls"] == "motorway"):
        return False
    return not raised_link(L)


def point_at(pts, s):
    """The point s metres along a polyline and its direction there: (x, z, dx, dz)."""
    for (ax, az), (bx, bz) in zip(pts, pts[1:]):
        seg = math.hypot(bx - ax, bz - az)
        if seg > 0 and s <= seg:
            t = s / seg
            return ax + t * (bx - ax), az + t * (bz - az), (bx - ax) / seg, (bz - az) / seg
        s -= seg
    (ax, az), (bx, bz) = pts[-2], pts[-1]
    d = unit((bx - ax, bz - az))
    return bx, bz, d[0], d[1]


def straight_chains(links: dict) -> tuple[dict, dict]:
    """Each link's way on (its straight move's link, the best lined up; the lower index on a tie) and its way in (of
 the links whose way on it is, the best lined up): a drive's chain of links through the junctions, one each way."""
    nxt = {}
    for L in links.values():
        best = None
        ex, ez = L["dirEnd"]
        for m in L["moves"]:
            M = links.get(m["to"])
            if M is None or m.get("type") != "straight" or m.get("uturn"):
                continue
            key = (-(ex * M["dirStart"][0] + ez * M["dirStart"][1]), M["index"])
            if best is None or key < best[0]:
                best = (key, M["index"])
        if best:
            nxt[L["index"]] = best[1]
    prev = {}
    for i in sorted(nxt):
        L, M = links[i], links[nxt[i]]
        key = (-(L["dirEnd"][0] * M["dirStart"][0] + L["dirEnd"][1] * M["dirStart"][1]), i)
        if M["index"] not in prev or key < prev[M["index"]][0]:
            prev[M["index"]] = (key, i)
    prev = {k: v[1] for k, v in prev.items()}
    nxt = {i: j for i, j in nxt.items() if prev.get(j) == i}
    return nxt, prev


def limit_signs(links: dict, nodes: dict, placer: "Placer", roads: "Hash", half_of: dict) -> tuple[list, Counter]:
    """Every speed limit sign (the rules in the docstring): a list of dicts (x, z, y, n the way it faces, mph, size,
 why "c" a change or "r" a repeat, link) and the counts."""
    nxt, prev = straight_chains(links)
    counts = Counter()
    out = []

    def place(L, s0, s1):
        """The first spot on L's right between s0 and s1 metres along with room for the plate, or None."""
        pts = L["pts"]
        fw = L["cls"] == "motorway"
        size = 3 if fw else 2 if L["cls"] == "trunk" else 1 if len(L["lanes"]) >= 2 else 0
        w, _h = LIMIT_SIZES[size]
        base = half_width(L, half_of)
        s = s0
        while s <= s1 + 1e-9:
            x, z, dx, dz = point_at(pts, s)
            hw = base
            for (ax, az, bx, bz, h) in roads.at(x, z):
                u = unit((bx - ax, bz - az))
                if abs(u[0] * dx + u[1] * dz) > 0.9 and seg_dist(x, z, ax, az, bx, bz) < 1.0:
                    hw = max(hw, h)
            r = (-dz, dx)
            for edge in (FREEWAY_EDGES if fw else LIMIT_EDGES):
                off = hw + edge + w / 2
                px, pz = x + off * r[0], z + off * r[1]
                if placer.ok(px, pz, [r], half=w / 2):
                    return px, pz, dx, dz, size, s
            s += LIMIT_STEP
        return None

    def walk(start):
        gap, why, P = 0.0, None, None
        i = start
        while i is not None and i not in seen:
            seen.add(i)
            L = links[i]
            spacing = FREEWAY_SPACING if L["cls"] == "motorway" else LIMIT_SPACING
            if P is not None and shown_mph(P["mph"]) != shown_mph(L["mph"]):
                why = "c"
            if why is None and gap >= spacing:
                why = "r"
            last = -gap  # (the last sign, metres along this link)
            if limit_link(L):
                s0 = LIMIT_FIRST if why else max(LIMIT_FIRST, last + spacing)
                while s0 <= L["len"] - LIMIT_END:
                    spot = place(L, s0, min(s0 + LIMIT_SEARCH, L["len"] - LIMIT_END))
                    if spot is None:
                        counts["speed limit tries with no room"] += 1
                        if why == "c":
                            counts["speed limit changes signed further on"] += 1
                        why = why or "r"
                        break
                    px, pz, dx, dz, size, s = spot
                    placer.taken(px, pz)
                    n = nodes.get(L["from"]) or {}
                    out.append({"x": px, "z": pz, "y": n.get("y", 0.0), "n": (-dx, -dz), "mph": shown_mph(L["mph"]),
                                "size": size, "why": why or "r", "link": L["index"], "s": s})
                    counts["speed limit signs"] += 1
                    counts[f"speed limit signs ({'a change' if why == 'c' else 'a repeat'})"] += 1
                    counts["speed limit signs on a freeway"] += L["cls"] == "motorway"
                    last, why = s, None
                    s0 = last + spacing
            gap = L["len"] - last
            if why is None and gap >= spacing:
                why = "r"
            P = L
            i = nxt.get(i)

    seen: set = set()
    for i in sorted(links):
        if i not in prev:
            walk(i)
    for i in sorted(links):  # (a loop of links with no start: from its lowest index)
        if i not in seen:
            walk(i)
    return out, counts


def road_half(roads: "Hash", x, z, dx, dz, base):
    """The drawn road's half width at a point of a link: its own, or the widest drawn line lying along it there."""
    hw = base
    for (ax, az, bx, bz, h) in roads.at(x, z):
        u = unit((bx - ax, bz - az))
        if abs(u[0] * dx + u[1] * dz) > 0.9 and seg_dist(x, z, ax, az, bx, bz) < 1.0:
            hw = max(hw, h)
    return hw


def y_at(L: dict, s: float) -> float:
    """The link's road height s metres along (its points' heights, interpolated)."""
    pts, ys = L["pts"], L["y"]
    acc = 0.0
    for i in range(len(pts) - 1):
        seg = math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        if s <= acc + seg and seg > 0:
            t = (s - acc) / seg
            return ys[i] + t * (ys[i + 1] - ys[i])
        acc += seg
    return ys[-1]


def yaw_of(nx, nz) -> float:
    """A things model's yaw (its +z turned to face (sin, cos)) facing (nx, nz)."""
    return round(math.atan2(nx, nz), 3)


def control_things(links: dict, nodes: dict, placer: "Placer", roads: "Hash", half_of: dict, kerb: float) -> tuple[dict, Counter]:
    """The stop signs, yield signs and traffic signals from the network the car obeys (each link's ``stopSign`` and
 ``giveWay``, each signalled node), in place of the map's points (whose OSM and DataSF positions sit on the
 junction's middle or a street's centre line with no way to tell which approach they stop). Fixed rules
 (CONTROL_* below):

 - a stop or yield sign (MUTCD R1-1, R1-2) for each approach so marked: at its stop line (the link's ``sStop``),
 else up to ``CONTROL_BACK`` metres before it, on the driver's right, the plate's near edge ``LIMIT_EDGES``
 behind the kerb (MUTCD 2A.19), facing the drivers coming up;
 - a signal pole for each approach to a signalled junction (any road but a freeway's main line): on the far right
 corner (MUTCD 4D.11, the far side head a driver sees from the stop line), past the cross street's kerb and
 behind the approach's own right kerb, its head facing the approach; where the far side has no room, on the
 near right corner at the stop line;
 - none on a raised road (a bridge, a deck, a tunnel, a road the level solver lifted: the post would stand on the
 ground under it). Each stands on the road's height there plus the kerb."""
    into = defaultdict(list)
    for L in links.values():
        into[L["to"]].append(L)
    out = {"stop_sign": [], "give_way": [], "signal": []}
    counts = Counter()

    def put(kind, x, z, y, nx, nz):
        placer.taken(x, z)
        out[kind].append([round(x, 2), round(y + kerb, 2), round(z, 2), yaw_of(nx, nz)])

    def kerbside(L, s_hi, s_lo, half):
        """The first spot on L's right from s_hi back to s_lo with room: (x, z, y, dx, dz) or None."""
        base = half_width(L, half_of)
        s = s_hi
        while s >= s_lo - 1e-9:
            x, z, dx, dz = point_at(L["pts"], max(0.0, s))
            hw = road_half(roads, x, z, dx, dz, base)
            r = (-dz, dx)
            for edge in LIMIT_EDGES:
                off = hw + edge + half
                px, pz = x + off * r[0], z + off * r[1]
                if placer.ok(px, pz, [r], half=half):
                    return px, pz, y_at(L, max(0.0, s)), dx, dz
            s -= CONTROL_STEP
        return None

    for i in sorted(links):
        L = links[i]
        kind = "stop_sign" if L.get("stopSign") else "give_way" if L.get("giveWay") else None
        if kind is None or L["cls"] == "motorway":
            continue
        if raised_link(L):
            counts[f"{kind} approaches raised (none)"] += 1
            continue
        s = min(L["sStop"], L["len"])
        spot = kerbside(L, s, max(0.0, s - CONTROL_BACK), CONTROL_HALF)
        if spot is None:
            counts[f"{kind} approaches with no room"] += 1
            continue
        x, z, y, dx, dz = spot
        put(kind, x, z, y, -dx, -dz)
        counts[f"{kind}s"] += 1
    for nid in sorted(nodes):
        node = nodes[nid]
        if node["control"] != "signal":
            continue
        ins = [L for L in into[nid] if L["cls"] != "motorway" and len(L["pts"]) >= 2]
        for L in sorted(ins, key=lambda q: q["index"]):
            if raised_link(L):
                counts["signal approaches raised (none)"] += 1
                continue
            ex, ez = L["dirEnd"]
            r = (-ez, ex)
            # the far side: past the widest cross road's kerb, behind the way on's right kerb
            cross, ahead = 0.0, half_width(L, half_of)
            for m in node_links(nid, links, into):
                if m is L:
                    continue
                md = m["dirEnd"] if m["to"] == nid else m["dirStart"]
                dot = abs(md[0] * ex + md[1] * ez)
                if dot < 0.6:
                    cross = max(cross, half_width(m, half_of))
                elif m["from"] == nid and md[0] * ex + md[1] * ez > 0.8:
                    ahead = half_width(m, half_of)
            spot = None
            if cross > 0:
                for t in np.arange(0.0, CONTROL_FAR + 1e-9, CONTROL_STEP):
                    for edge in LIMIT_EDGES:
                        a, b = cross + 0.6 + t, ahead + edge + CONTROL_HALF
                        px, pz = node["x"] + a * ex + b * r[0], node["z"] + a * ez + b * r[1]
                        if placer.ok(px, pz, [r], half=CONTROL_HALF):
                            spot = (px, pz)
                            break
                    if spot:
                        break
            if spot:
                put("signal", spot[0], spot[1], node["y"], -ex, -ez)
                counts["signal poles (far right corner)"] += 1
                continue
            s = min(L["sStop"], L["len"])
            near = kerbside(L, s, max(0.0, s - CONTROL_BACK), CONTROL_HALF)
            if near is None:
                counts["signal approaches with no room"] += 1
                continue
            x, z, y, dx, dz = near
            put("signal", x, z, y, -dx, -dz)
            counts["signal poles (near right, at the stop line)"] += 1
    return out, counts


def node_links(nid, links, into, _cache={}):
    """Every link at a junction, either way (cached per links dict)."""
    key = id(links)
    if _cache.get("key") != key:
        at = defaultdict(list)
        for L in links.values():
            at[L["from"]].append(L)
            at[L["to"]].append(L)
        _cache.clear()
        _cache.update(key=key, at=at)
    return _cache["at"].get(nid, [])


def build_signs(data: Path, index: dict, mapfile: Path, buildings: Path, log=print) -> dict:
    """Every signed junction's posts and signs into ``data/signs/``; returns the index's ``signs`` entry."""
    t0 = time.time()
    info = index["network"]
    links, nodes = read_network(data / info["dir"], info["blocks"])
    levels = json.loads((data / "levels.json").read_text()) if (data / "levels.json").is_file() else {}
    rel = read_release(mapfile, levels, log)
    addresses = read_addresses(buildings, log) if buildings.is_file() else {}
    things = json.loads((data / index["things"]["file"]).read_text())["kinds"] if index.get("things") else {}
    into, outof = defaultdict(list), defaultdict(list)
    for L in links.values():
        into[L["to"]].append(L)
        outof[L["from"]].append(L)
    links_from = defaultdict(list)  # (every link at a junction, either way: the street carried on beyond it)
    for L in links.values():
        links_from[L["from"]].append(L)
        links_from[L["to"]].append(L)
    counts = Counter()
    skipped = Counter()
    # pass 1: the junctions signed and their arms
    jobs = []
    for nid in sorted(nodes):
        node = nodes[nid]
        here = into[nid] + outof[nid]
        if not here:
            continue
        stop = any(L.get("stopSign") for L in into[nid])
        control = "signal" if node["control"] == "signal" else "stop" if stop else "none"
        if any(L["cls"] in FREEWAY for L in here):
            skipped[f"freeway or ramp ({control})"] += 1
            continue
        if any(raised_link(L) for L in here):
            skipped[f"raised, bridge or tunnel ({control})"] += 1
            continue
        arms = arms_of(node, into[nid], outof[nid], rel["half_of"])
        widen(node, arms, rel["roads"])
        names = {a.name for a in arms}
        if len(names) < 2:
            skipped[f"fewer than two named car streets ({control})"] += 1
            continue
        if len(arms) == 2 and arms[0].d[0] * arms[1].d[0] + arms[0].d[1] * arms[1].d[1] < NAME_CHANGE:
            skipped[f"a name change going straight on ({control})"] += 1
            continue
        jobs.append((node, arms, control))
    signed = {node["id"] for node, _a, _c in jobs}
    log(f"signs: {len(jobs)} junctions to sign of {len(nodes)} ({time.time() - t0:.0f} s)")
    # the block numbers of every arm
    for node, arms, _c in jobs:
        for a in arms:
            a.number = hundred(block_stretch(node["id"], a, nodes, links_from, signed), addresses.get(a.key))
    log(f"signs: block numbers matched ({time.time() - t0:.0f} s)")
    # the stop and yield signs and the signal poles from the network (control_things), in place of the map's points;
    # the other street things kept as they are, and clear of all of them
    placer = Placer(rel["roads"], rel["footprints"], {k: v for k, v in things.items() if k not in CONTROL_KINDS})
    controls, ccounts = control_things(links, nodes, placer, rel["roads"], rel["half_of"], float(index.get("kerb_m", 0.15)))
    counts.update(ccounts)
    if index.get("things"):
        tdoc = json.loads((data / index["things"]["file"]).read_text())
        tdoc["kinds"].update(controls)
        (data / index["things"]["file"]).write_text(json.dumps(tdoc, separators=(",", ":")))
        index["things"]["counts"] = {k: len(v) for k, v in tdoc["kinds"].items()}
        index["things"]["controls"] = "src/city3d/signs.py control_things (from the network)"
    log(f"signs: controls from the network {dict(ccounts)} ({time.time() - t0:.0f} s)")
    grid = index["grid"]
    by_block = defaultdict(list)
    for node, arms, control in jobs:
        nid = node["id"]
        # the junction's streets, the one carrying more lanes first (the lower blade), then by name
        lanes = Counter()
        for a in arms:
            lanes[a.name] += a.lanes
        streets = sorted(lanes, key=lambda s: (-lanes[s], s))
        sidx = {s: i for i, s in enumerate(streets)}
        st_links = {s: [L for a in arms if a.name == s for L in a.links] for s in streets}
        oneway = {s: all(not L["two_way"] for L in st_links[s]) for s in streets}
        # a one-way street's way at the junction: its links' travel
        way = {}
        for s in streets:
            if not oneway[s]:
                continue
            ins = [L for L in st_links[s] if L["to"] == nid]
            L = ins[0] if ins else st_links[s][0]
            way[s] = tuple(L["dirEnd"]) if ins else tuple(L["dirStart"])
        posts = []
        narrow = [{c["i"]: c for c in corners_of(node, arms, sb)} for sb in NARROW_SETBACKS]
        for c in corners_of(node, arms):
            two = [c["a"], c["b"]] if c["a"].name != c["b"].name else [c["a"]]
            if len(two) == 1:
                # (a T's far side, or a bend of one street: the street the corner faces across too)
                other = [q for q in arms if q.name != c["a"].name]
                if other:
                    two.append(max(other, key=lambda q: -(q.d[0] * c["m"][0] + q.d[1] * c["m"][1])))
            two.sort(key=lambda q: sidx[q.name])
            dirs = [q.d for q in two]
            spot = placer.place(c, dirs)
            for alt in narrow:
                if spot is not None:
                    break
                if c["i"] in alt:
                    spot = placer.place(alt[c["i"]], dirs)
                    counts["posts nearer the kerb (a narrow pavement)"] += spot is not None
            if spot is None:
                counts["corners with no room"] += 1
                continue
            x, z, moved = spot
            placer.taken(x, z)
            counts["posts moved along the kerb"] += moved > 0
            blades = []
            for q in two:
                d = q.d
                plus = max((r for r in arms if r.name == q.name), key=lambda r: r.d[0] * d[0] + r.d[1] * d[1])
                minus = min((r for r in arms if r.name == q.name), key=lambda r: r.d[0] * d[0] + r.d[1] * d[1])
                n_plus = plus.number if plus.d[0] * d[0] + plus.d[1] * d[1] > 0.5 else None
                n_minus = minus.number if minus.d[0] * d[0] + minus.d[1] * d[1] < -0.5 else None
                blades.append([sidx[q.name], round(d[0], 3), round(d[1], 3), n_plus, n_minus])
            posts.append({"x": x, "z": z, "blades": blades, "signs": [], "low": STACK_TOP})
        if not posts:
            counts["junctions with no post"] += 1
            continue

        def stack(p, h):
            """The centre height of the next sign of height h under the blades on a post, or None if too low."""
            top = p["low"]
            if top - h < LOWEST:
                return None
            p["low"] = top - h - GAP
            return round(top - h / 2, 3)

        # ONE WAY: a one-way street's sign on the far corners as each other street's drivers come up (MUTCD 2B.40)
        for s in streets:
            if not oneway[s]:
                continue
            for e in sorted(into[nid], key=lambda q: q["index"]):
                if not car_link(e) or display_name(e["name"]) == s:
                    continue
                ex, ez = e["dirEnd"]
                n = (-ex, -ez)
                r = (n[1], -n[0])
                right = 1 if r[0] * way[s][0] + r[1] * way[s][1] > 0 else 0
                for p in posts:
                    if (p["x"] - node["x"]) * ex + (p["z"] - node["z"]) * ez <= 0:
                        continue
                    y = stack(p, ONE_WAY_H)
                    if y is None:
                        counts["one way signs with no room"] += 1
                        continue
                    p["signs"].append(["o", round(n[0], 3), round(n[1], 3), y, right, sidx[s]])
                    counts["one way signs"] += 1
        # no turn: an approach's left or right onto a link leaving the junction with no move to it
        for e in sorted(into[nid], key=lambda q: q["index"]):
            if not car_link(e):
                continue
            ex, ez = e["dirEnd"]
            moves = {m["to"] for m in e["moves"]}
            kinds = {}
            for f in outof[nid]:
                if not car_link(f) or f["index"] in moves:
                    continue
                sx, sz = f["dirStart"]
                dot = ex * sx + ez * sz
                if dot < U_TURN_DOT or dot > STRAIGHT_DOT:
                    continue
                kind = "r" if ex * sz - ez * sx > 0 else "l"
                if any(m for m in e["moves"] if links[m["to"]]["dirStart"][0] * sx + links[m["to"]]["dirStart"][1] * sz > 0.97):
                    continue  # (the same way is taken by another link: that turn exists)
                opposed = kind == "l" and any(g is not e and g["name"] == e["name"] and g["dirEnd"][0] * ex + g["dirEnd"][1] * ez < -OPPOSED_DOT
                                              for g in into[nid])
                kinds.setdefault(kind, "oncoming" if opposed else "build")
            for kind, cause in sorted(kinds.items()):
                right_of = (-ez, ex)
                rel_ = [(p, (p["x"] - node["x"]) * ex + (p["z"] - node["z"]) * ez, (p["x"] - node["x"]) * right_of[0] + (p["z"] - node["z"]) * right_of[1]) for p in posts]
                far = [p for p, ahead, side in rel_ if ahead > 0 and side > 0]
                near = [p for p, ahead, side in rel_ if ahead <= 0 and side > 0]
                put = False
                for p in far + near:
                    y = stack(p, NO_TURN_H)
                    if y is None:
                        continue
                    p["signs"].append(["t", round(-ex, 3), round(-ez, 3), y, kind, cause, sidx.get(display_name(e["name"]), -1)])
                    counts[f"no {'left' if kind == 'l' else 'right'} turn signs ({cause})"] += 1
                    counts["no turn signs on the near right corner"] += p in near
                    put = True
                    break
                if not put:
                    counts["no turn signs with no room"] += 1
        counts["junctions signed"] += 1
        counts[f"junctions signed ({control})"] += 1
        counts["posts"] += len(posts)
        for p in posts:
            for b in p["blades"]:
                counts["blades"] += 1
                counts["blades with block numbers"] += b[3] is not None or b[4] is not None
                counts["blades with both block numbers"] += b[3] is not None and b[4] is not None
        key = (int(math.floor((node["x"] - grid["x0"]) / grid["block"])), int(math.floor((node["z"] - grid["z0"]) / grid["block"])))
        by_block[key].append({"id": nid, "x": round(node["x"], 2), "z": round(node["z"], 2), "y": round(node["y"], 2),
                              "control": control, "streets": [[s, int(oneway[s])] for s in streets],
                              "posts": [[round(p["x"], 2), round(p["z"], 2), p["blades"], p["signs"]] for p in posts]})
    log(f"signs: {counts['junctions signed']} junctions, {counts['posts']} posts ({time.time() - t0:.0f} s); "
        f"placement refusals {dict(placer.why)}")
    # the speed limit signs (MUTCD R2-1), after the junctions' posts and clear of them
    limits, lcounts = limit_signs(links, nodes, placer, rel["roads"], rel["half_of"])
    counts.update(lcounts)
    by_limits = defaultdict(list)
    for q in limits:
        key = (int(math.floor((q["x"] - grid["x0"]) / grid["block"])), int(math.floor((q["z"] - grid["z0"]) / grid["block"])))
        by_limits[key].append([round(q["x"], 2), round(q["z"], 2), round(q["y"], 2), round(q["n"][0], 3), round(q["n"][1], 3),
                               q["mph"], q["size"], q["why"], q["link"]])
    log(f"signs: {len(limits)} speed limit signs ({time.time() - t0:.0f} s)")
    out_dir = data / "signs"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir()
    blocks = []
    for key in sorted(set(by_block) | set(by_limits)):
        f = f"{key[0]}_{key[1]}.json"
        doc = {"format": FORMAT, "block": list(key), "junctions": by_block.get(key, []), "limits": by_limits.get(key, [])}
        (out_dir / f).write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False))
        blocks.append({"t": list(key), "file": f, "junctions": len(by_block.get(key, [])), "limits": len(by_limits.get(key, [])),
                       "bytes": (out_dir / f).stat().st_size})
    sha = hashlib.sha256()
    for f in sorted(out_dir.glob("*.json")):
        sha.update(f.name.encode())
        sha.update(f.read_bytes())
    entry = {"dir": "signs", "format": FORMAT, "blocks": blocks, "counts": dict(sorted(counts.items())),
             "limit_mph": sorted({q["mph"] for q in limits}),
             "skipped": dict(sorted(skipped.items())), "placement_refusals": dict(placer.why),
             "sources": {"network": info.get("sha256"), "release": mapfile.name,
                         "addresses": {"file": str(buildings.name), "bytes": buildings.stat().st_size if buildings.is_file() else None,
                                       "streets": len(addresses), "licence": "ODbL 1.0, OpenStreetMap contributors (Geofabrik extract)"},
                         "things": index.get("things", {}).get("file")},
             "bytes": sum(b["bytes"] for b in blocks), "sha256": sha.hexdigest(), "built_s": round(time.time() - t0, 1)}
    log(f"signs: {len(blocks)} block files, {entry['bytes'] / 1e6:.1f} MB; {json.dumps(entry['counts'])}")
    return entry
