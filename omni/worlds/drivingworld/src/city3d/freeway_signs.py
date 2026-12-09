# the freeway overhead guide signs (exit, advance and fork signs) on the highway tasks' stretches, from the road network and OpenStreetMap's exit tags
"""``build_freeway_signs(data, index, mapfile, pbf)`` places real overhead freeway guide signs on the stretches the
highway tasks drive, and writes them to ``data/freeway_signs.json`` (one small file; the index's ``freeway_signs``
entry). ``web/src/real/layers/freeway_signs.js`` draws them. Rolled out from the US-101 exit 408 sample of
(``worlds/trial-board/samples/freeway-signs-101/``).

**In plain words.** Where a freeway splits (an exit, or a fork between two freeways), a real driver sees big green
signs hung over the road: one at about 1 mile and one at about 1/2 mile before the split ("advance" signs, with the
distance and a down arrow over each lane that goes that way), and one at the split itself ("exit direction" sign,
with an arrow slanting off the way the ramp leaves). This module finds every split on the chosen stretches in the
road network the car drives, reads what the sign says from OpenStreetMap's tags on the ramp (the exit number, the
place names, the route shields), and works out where each sign hangs.

| piece | how |
|---|---|
| stretches | ``CORRIDORS``: US 101 through San Francisco (the Central, James Lick and Bayshore Freeways, to the county line), I-80 from US 101 over the Bay Bridge (the Yerba Buena Island tunnel included) to the toll plaza, and the MacArthur Maze in Oakland (I-80, I-580, I-880); a split is on a stretch when its approach link carries one of the stretch's routes (OSM ``ref``) and its junction lies in the stretch's box |
| splits | a network junction where a freeway link (``motorway``) has two or more ways on, each a freeway or a ramp: an **exit** (one ramp, one freeway) or a **fork** (two freeways, or two ramps) |
| exit number | the ramp's ``junction:ref``, else the split node's ``ref`` (``highway=motorway_junction``); ``noref=yes`` is an unnumbered exit; else none, and the gap is listed |
| names | the ramp's ``destination`` (each ``;`` a line), else ``destination:street``, else the node's ``exit_to``; for a freeway branch its ``destination``, else the approach's ``destination:lanes`` over the lanes that go that way; else no names and the gap listed (never a name made up). Long words shortened as MUTCD Table 1A-2 does (Street St, Avenue Ave, Boulevard Blvd) |
| shields | the ramp's ``destination:ref`` (``I 80 East``); for a freeway branch its ``destination:ref``, else its own ``ref`` with the direction OSM's route relation gives the way (a member's role ``west``, or ``forward`` in a relation tagged ``direction``); where OSM gives none (I-80 between US 101 and the bridge is in a relation with no direction) the shield shows no direction and the gap is listed |
| lanes | the traffic engine's own gore rule (``web/src/traffic/sim.js goreLanes``, ported here as ``gore_lanes``): for an exit, the lanes that serve the ramp and of those the ones that serve only the ramp (EXIT ONLY); for a fork, the approach's ``destination:lanes`` matched to each branch where OSM has them, else the lanes split by side (marked estimated). Lanes count from the kerb (0 the right-hand lane), as the car's ``lane`` does |
| where | the exit direction sign over the lanes ``GORE_BACK_M`` before the split (MUTCD 2E.36: overhead near the theoretical gore); advance signs about 1 mile and 1/2 mile back along the freeway the split is on (MUTCD 2E.33), each moved at most ``SLIDE`` to stand at least 800 ft (244 m) from any other sign over the same carriageway (MUTCD 2E.30); where neither fits, one at about 1/4 mile; never in a tunnel nor under another deck; the distance it shows is the real one rounded to the nearest 1/4 mile |
| height | its bottom ``CLEAR_M`` (5.3 m) over the road at that point (the network's heights: a bridge, a deck or a raised road at its own height), MUTCD's 17 ft minimum vertical clearance (2A.18) plus a margin |

The letter sizes are drawn in the layer (``freeway_signs.js``), MUTCD 2009 Table 2E-4's overhead column (the
destination's capitals 20 in, its lower case 15 in, the exit plaque's words 10 in and numerals 15 in, the distance's
numerals 18 in, its fraction and words 12 in, EXIT ONLY 12 in, route shields 36 in).

Everything is in plan metres (x east, z south, y up). Nothing here fetches anything: it reads the road network
(``data/network/``), the frozen release (its features' OSM ids, refs and headings) and the Geofabrik extract already
on disk (``data/region/``, for the tags the release does not keep), with pyosmium."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

FORMAT = "californiaworld-freeway-signs/1"
MILE = 1609.344
FT = 0.3048
GORE_BACK_M = 30.0        # the exit direction sign this far before the split (over the lanes, near the gore)
GORE_TRIES_M = (30.0, 60.0, 90.0, 120.0, 150.0)  # (and further back, where another road over it is in the way)
SPACING_M = 800 * FT      # MUTCD 2E.30: guide signs at least 800 ft apart
SLIDE = 0.18              # an advance sign may move this share of its distance either way to find room
CLEAR_M = 5.3             # the panel's bottom over the road (MUTCD 2A.18 17 ft = 5.18 m, plus a margin)
OVERHEAD_ROOM_M = 9.0     # a point with another road this little over it (a deck above) gets no sign
SIGHT_M = 120.0           # and none with another road crossing over the carriageway this far before it (the driver
SIGHT_STEP_M = 10.0       #  could not see it past the flyover; checked every SIGHT_STEP_M metres)
SIGHT_ROOM_M = 25.0       # (a road over it this high or lower blocks the view)
SIDE_ROOM_M = 9.0         # (another road over it: within this sideways)
ADVANCE = (("1/2", 0.5 * MILE), ("1", MILE))  # the advance signs, nearest first
QUARTER = ("1/4", 0.25 * MILE)

# the stretches (plan boxes x0, z0, x1, z1 and the routes; the frame is the release's, origin by Union Square)
CORRIDORS = [
    {"id": "us101-sf", "routes": ["US 101"], "box": [-2500.0, 1000.0, 2500.0, 10000.0],
     "what": "US 101 through San Francisco, north and south: the Central, James Lick and Bayshore Freeways, the exits into SoMa and downtown"},
    {"id": "i80-bay-bridge", "routes": ["I 80"], "box": [-500.0, -5000.0, 9000.0, 3000.0],
     "what": "I-80 from US 101 over the Bay Bridge to the toll plaza, both ways, the Yerba Buena Island tunnel approach included"},
    {"id": "macarthur-maze", "routes": ["I 80", "I 580", "I 880"], "box": [8500.0, -6000.0, 11800.0, -2400.0],
     "what": "the MacArthur Maze, Oakland: the forks of I-80, I-580 and I-880"},
]

ABBREV = [("Street", "St"), ("Avenue", "Ave"), ("Boulevard", "Blvd"), ("Road", "Rd"), ("Drive", "Dr"),
          ("Parkway", "Pkwy"), ("Expressway", "Expwy"), ("Freeway", "Fwy"), ("Highway", "Hwy"), ("Place", "Pl"),
          ("North", "N"), ("South", "S"), ("East", "E"), ("West", "W")]
SHIELD = re.compile(r"^\s*(I|US|CA|SR)[\s-]*(\d+[A-Z]?)\s*(North|South|East|West|N|S|E|W)?\s*$", re.I)


# ------------------------------------------------------------------------------------------------------- reading
def read_network(net_dir: Path) -> tuple[dict, dict]:
    links, nodes = {}, {}
    for f in sorted(net_dir.glob("*.json")):
        doc = json.loads(f.read_text())
        for L in doc["links"]:
            links.setdefault(L["index"], L)
        for n in doc["nodes"]:
            nodes.setdefault(n["id"], n)
    return links, nodes


def read_release(mapfile: Path, seqs: set) -> dict:
    """The release's features by their number (``seq``, as ``release.split`` counts them: the first feature after the
 header is 1), only those asked."""
    out = {}
    with gzip.open(mapfile, "rt", encoding="utf-8") as f:
        f.readline()  # (the header)
        for seq, line in enumerate(f, 1):
            if seq in seqs:
                d = json.loads(line)
                out[seq] = {"p": d.get("properties") or {}, "c": (d.get("geometry") or {}).get("coordinates") or []}
    return out


ROUTE_NETS = {"US:I": "I", "US:US": "US", "US:CA": "CA"}
CARDINAL = {"north": "North", "south": "South", "east": "East", "west": "West"}
OPPOSITE = {"North": "South", "South": "North", "East": "West", "West": "East"}


def read_osm_tags(pbf: Path) -> tuple[dict, dict, dict]:
    """Every freeway and ramp way's tags and every motorway_junction node's, by OSM id, and each way's signed
 direction on each route it carries (OSM's route relations: a member's role ``north``.. ``west``, or ``forward``
 and ``backward`` in a relation tagged ``direction``), as {way id: {"I 80": "West"}} (the extract, offline)."""
    import osmium
    ways, nodes, dirs = {}, {}, defaultdict(dict)
    flt = osmium.filter.TagFilter(("highway", "motorway"), ("highway", "motorway_link"), ("highway", "motorway_junction"))
    for o in osmium.FileProcessor(str(pbf), osmium.osm.NODE | osmium.osm.WAY).with_filter(flt):
        if o.is_way():
            ways[o.id] = dict(o.tags)
        elif o.is_node():
            nodes[o.id] = dict(o.tags)
    for o in osmium.FileProcessor(str(pbf), osmium.osm.RELATION).with_filter(osmium.filter.TagFilter(("route", "road"))):
        t = dict(o.tags)
        net = ROUTE_NETS.get(t.get("network", ""))
        if not net or not t.get("ref"):
            continue
        rdir = CARDINAL.get(str(t.get("direction", "")).lower())
        for m in o.members:
            if m.type != "w":
                continue
            role = str(m.role).lower()
            d = CARDINAL.get(role) or (rdir if role == "forward" else OPPOSITE.get(rdir) if role == "backward" else None)
            if d:
                dirs[m.ref][f"{net} {t['ref']}"] = d
    return ways, nodes, dict(dirs)


# ------------------------------------------------------------------------------------------------------- geometry
def seg_lengths(pts):
    return [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]


def at(L: dict, s: float) -> dict:
    """Link L's point s metres along it: x, z, its height y, the way it runs (dx, dz)."""
    pts, ys = L["pts"], L["y"]
    s = max(0.0, min(s, L["len"]))
    acc = 0.0
    for k, seg in enumerate(seg_lengths(pts)):
        if seg > 0 and (s <= acc + seg or k == len(pts) - 2):
            t = min(1.0, max(0.0, (s - acc) / seg))
            a, b = pts[k], pts[k + 1]
            return {"x": a[0] + t * (b[0] - a[0]), "z": a[1] + t * (b[1] - a[1]), "y": ys[k] + t * (ys[k + 1] - ys[k]),
                    "dx": (b[0] - a[0]) / seg, "dz": (b[1] - a[1]) / seg}
        acc += seg
    a, b = pts[-2], pts[-1]
    seg = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    return {"x": b[0], "z": b[1], "y": ys[-1], "dx": (b[0] - a[0]) / seg, "dz": (b[1] - a[1]) / seg}


def first_dir(L):
    (ax, az), (bx, bz) = L["pts"][0], L["pts"][1]
    d = math.hypot(bx - ax, bz - az) or 1.0
    return (bx - ax) / d, (bz - az) / d


def last_dir(L):
    (ax, az), (bx, bz) = L["pts"][-2], L["pts"][-1]
    d = math.hypot(bx - ax, bz - az) or 1.0
    return (bx - ax) / d, (bz - az) / d


def in_box(b, x, z):
    return b[0] <= x <= b[2] and b[1] <= z <= b[3]


# ------------------------------------------------------------------------------------------------------- the rules
def is_ramp(L) -> bool:
    return str(L.get("cls", "")).endswith("_link")


def gore_lanes(e: dict, ramp: dict, through: dict) -> dict:
    """``web/src/traffic/sim.js goreLanes``, ported: the lanes of freeway link e that serve the ramp at its gore (exit)
 and of those the ones that serve only it (only), kerb side first; which side the ramp leaves on."""
    n = len(e["lanes"])
    ex, ez = last_dir(e)

    def side_of(T):
        sx, sz = first_dir(T)
        return ex * sz - ez * sx
    right = side_of(ramp) >= side_of(through)
    tag = "right" if right else "left"
    turns = e.get("turns")
    exit_ = [l for l, t in enumerate(turns) if tag in t] if turns else []
    if not exit_:
        exit_ = [0 if right else n - 1]
    outer = sorted(exit_, key=lambda l: l if right else -l)
    drop = max(0, n - len(through["lanes"]))
    only = sorted(l for k, l in enumerate(outer[:min(drop, len(outer))]) if l == (k if right else n - 1 - k))
    return {"exit": sorted(exit_), "only": only, "side": "right" if right else "left"}


def short_name(name: str) -> str:
    """A destination as the sign prints it: MUTCD Table 1A-2's abbreviations for the street words (never the first
 word, so "North Beach" stays), mixed case as OSM writes it."""
    words = name.split()
    out = []
    for i, w in enumerate(words):
        rep = next((b for a, b in ABBREV if w == a), None)
        out.append(rep if rep and i > 0 and (rep not in ("N", "S", "E", "W") or i == len(words) - 1) else w)
    return " ".join(out)


def shield_of(text: str, default_dir: str | None = None):
    """``I 80 East`` -> {net: I, num: 80, dir: East}; None if it is not a route number."""
    m = SHIELD.match(text or "")
    if not m:
        return None
    net = m.group(1).upper()
    net = "CA" if net == "SR" else net
    d = m.group(3)
    d = {"N": "North", "S": "South", "E": "East", "W": "West"}.get((d or "").upper(), (d or "").title()) or default_dir
    return {"net": net, "num": m.group(2).upper(), "dir": d}


def split_list(v):
    """OSM's ``;`` list, without the ``none`` OSM writes for a lane with no destination."""
    return [q.strip() for q in str(v).split(";") if q.strip() and q.strip().lower() != "none"] if v else []


# ------------------------------------------------------------------------------------------------------- the build
class Tags:
    """A network link's OSM: its release features (by seq) and the full OSM tags of each one's way."""

    def __init__(self, release: dict, ways: dict, onodes: dict, junctions: list | None = None, dirs: dict | None = None):
        self.release, self.ways, self.onodes, self.junctions, self.dirs = release, ways, onodes, junctions or [], dirs or {}

    def feature(self, L: dict, end: bool):
        """The release feature of link L at its end (end=True) or its start, the nearest by its own ends."""
        px, pz = L["pts"][-1] if end else L["pts"][0]
        best, bd = None, 1e18
        for s in L["seqs"]:
            f = self.release.get(s)
            if not f or len(f["c"]) < 2:
                continue
            q = f["c"][-1] if end else f["c"][0]
            d = math.hypot(q[0] - px, q[1] - pz)
            if d < bd:
                best, bd = f, d
        return best

    def way(self, L: dict, end: bool) -> dict:
        f = self.feature(L, end)
        if not f:
            return {}
        oid = str(f["p"].get("osm_id", ""))
        tags = dict(self.ways.get(int(oid.split("/")[1]), {})) if oid.startswith("way/") else {}
        return {"_props": f["p"], "_osm_id": oid, **tags}

    def refs(self, L: dict, end: bool = True) -> list:
        w = self.way(L, end)
        return split_list(w.get("ref") or w.get("_props", {}).get("ref"))


def corridor_of(e: dict, node: dict, tags: Tags):
    refs = set(tags.refs(e, True))
    for c in CORRIDORS:
        if in_box(c["box"], node["x"], node["z"]) and refs & set(c["routes"]):
            return c
    return None


def branch_text(T: dict, e: dict, lanes: list, tags: Tags, gaps: list, ctx: str) -> dict:
    """What a branch's panel says: its shields, its lines of names, where each came from."""
    w = tags.way(T, False)
    p = w.get("_props", {})
    shields, lines, src = [], [], {}
    if is_ramp(T):
        for r in split_list(w.get("destination:ref")):
            s = shield_of(r)
            if s:
                shields.append(s)
        if shields:
            src["shields"] = "destination:ref"
        names = split_list(w.get("destination")) or split_list(w.get("destination:street"))
        if names:
            src["lines"] = "destination" if w.get("destination") else "destination:street"
        else:
            fn = tags.onodes.get(int(str(p.get("from_node", 0)) or 0), {})
            names = split_list(fn.get("exit_to") or fn.get("destination"))
            if names:
                src["lines"] = "exit_to (the split node)"
        lines = names
    else:
        # (a freeway branch: its destination:ref where OSM has one, else its ref with the direction its route relation
        # gives the way; with neither, the shield without a direction, never a guess)
        oid = str(w.get("_osm_id", ""))
        wdirs = tags.dirs.get(int(oid.split("/")[1]), {}) if oid.startswith("way/") else {}
        for r in split_list(w.get("destination:ref")):
            s = shield_of(r)
            if s:
                s["dir"] = s["dir"] or wdirs.get(f"{s['net']} {s['num']}")  # (a route the way itself carries)
                shields.append(s)
        if shields:
            src["shields"] = "destination:ref"
        else:
            for r in tags.refs(T, False):
                s = shield_of(r)
                if s:
                    s["dir"] = s["dir"] or wdirs.get(f"{s['net']} {s['num']}")
                    shields.append(s)
                    if not s["dir"]:
                        gaps.append(f"{ctx}: no signed direction in OSM for {r} on way {oid} (the shield shows none)")
            if shields:
                src["shields"] = "ref, the direction from OSM's route relation"
        names = split_list(w.get("destination"))
        if names:
            src["lines"] = "destination"
        else:
            ew = tags.way(e, True)
            dl = (ew.get("destination:lanes") or "").split("|")
            n = len(e["lanes"])
            if len(dl) == n:  # (OSM's lanes run left to right; ours from the kerb)
                seen = []
                for l in lanes:
                    for q in split_list(dl[n - 1 - l]):
                        if q not in seen:
                            seen.append(q)
                names = seen
                if names:
                    src["lines"] = "destination:lanes (the approach, over this branch's lanes)"
        lines = names
    if not lines:
        gaps.append(f"{ctx}: no destination names in OSM for {'the ramp' if is_ramp(T) else 'the freeway branch'} (way {w.get('_osm_id', '?')})")
    return {"shields": shields[:3], "lines": [short_name(q) for q in lines[:3]], "raw_lines": lines, "sources": src,
            "osm_way": w.get("_osm_id")}


def read_junctions(nodes_ndjson: Path) -> list:
    """OSM's motorway_junction nodes as tools/citymap read them (plan x, z and the node's id)."""
    out = []
    if nodes_ndjson.is_file():
        with open(nodes_ndjson, encoding="utf-8") as f:
            for line in f:
                if "motorway_junction" not in line:
                    continue
                d = json.loads(line)
                (x, z), oid = d["geometry"]["coordinates"][:2], d["properties"]["osm_id"]
                out.append((x, z, int(oid.split("/")[1])))
    return out


JUNCTION_M = 30.0  # an OSM motorway_junction node this near a split is its node


def exit_number(T: dict, node: dict, tags: Tags, junctions: list):
    """The exit's number: the ramp's junction:ref, else the ref of OSM's motorway_junction node at the split."""
    w = tags.way(T, False)
    if w.get("junction:ref"):
        return w["junction:ref"], "junction:ref (the ramp)"
    near = sorted((math.hypot(x - node["x"], z - node["z"]), oid) for x, z, oid in junctions
                  if abs(x - node["x"]) < JUNCTION_M and abs(z - node["z"]) < JUNCTION_M)
    near = [q for q in near if q[0] < JUNCTION_M]
    if near:
        nd = tags.onodes.get(near[0][1], {})
        if nd.get("ref"):
            return nd["ref"], f"ref (the motorway_junction node {near[0][1]})"
        if nd.get("noref") == "yes":
            return None, f"noref=yes (an unnumbered exit, node {near[0][1]})"
    if w.get("junction:noref") == "yes":
        return None, "junction:noref=yes (an unnumbered exit)"
    return None, None


def fork_lanes(e: dict, branches: list, tags: Tags) -> tuple[list, str]:
    """A fork's lanes for each branch: from the approach's destination:lanes where they match the branches' names or
 refs, else split by side (the branch furthest left takes the left lanes); and how they were found."""
    n = len(e["lanes"])
    ew = tags.way(e, True)
    ex, ez = last_dir(e)
    order = sorted(range(len(branches)), key=lambda i: -(ex * first_dir(branches[i]["T"])[1] - ez * first_dir(branches[i]["T"])[0]))
    # (order: rightmost first, by the cross product as gore_lanes reads a side)
    for key in ("destination:lanes", "destination:ref:lanes"):
        dl = (ew.get(key) or "").split("|")
        if len(dl) != n:
            continue
        got = [[] for _ in branches]
        for l in range(n):
            lane_names = set(split_list(dl[n - 1 - l]))
            for i, b in enumerate(branches):
                t = b["text"]
                names = set(t["raw_lines"]) | {f"{s['net']} {s['num']}" for s in t["shields"]}
                if lane_names & names or any(any(q.startswith(nm) for nm in names) for q in lane_names):
                    got[i].append(l)
        if all(got) and len({l for g in got for l in g}) == n:
            return got, f"OSM {key} on the approach"
    k = len(branches)
    per = [n // k + (1 if i < n % k else 0) for i in range(k)]
    got, start = [None] * k, 0
    for rank, i in enumerate(order):
        got[i] = list(range(start, start + per[rank]))
        start += per[rank]
    return got, "estimated: the lanes split by side (no destination:lanes on the approach)"


def build_splits(links: dict, nodes: dict, tags: Tags, log=print) -> tuple[list, list]:
    """Every split on the stretches: its approach link, branches (link, lanes, text, exit number) and kind."""
    splits, gaps = [], []
    for e in sorted(links.values(), key=lambda L: L["index"]):
        if e["cls"] != "motorway":
            continue
        moves = [m for m in e["moves"] if not m.get("uturn") and m["to"] in links]
        targets = [links[m["to"]] for m in moves]
        if len(targets) < 2 or any(T["cls"] not in ("motorway", "motorway_link") for T in targets):
            continue
        node = nodes.get(e["to"])
        if node is None:
            continue
        corr = corridor_of(e, node, tags)
        if corr is None:
            continue
        ramps = [T for T in targets if is_ramp(T)]
        thr = [T for T in targets if not is_ramp(T)]
        ctx = f"split at node {e['to']} ({corr['id']}, link {e['index']} {e['name'] or e['road']})"
        branches = [{"T": T} for T in targets]
        if len(ramps) == 1 and len(thr) >= 1:
            through = max(thr, key=lambda T: (len(T["lanes"]), T["index"] == min(t["index"] for t in thr)))
            g = gore_lanes(e, ramps[0], through)
            n = len(e["lanes"])
            for b in branches:
                if b["T"] is ramps[0]:
                    b.update(role="exit", lanes=g["exit"], only=g["only"], side=g["side"])
                else:
                    b.update(role="through", lanes=[l for l in range(n) if l not in g["only"]], only=[], side=None)
            kind, lane_src = "exit", "the traffic engine's gore rule (turn:lanes in the network)"
        else:
            kind = "fork"
        for b in branches:
            b["text"] = branch_text(b["T"], e, b.get("lanes") or [], tags, gaps, ctx)
            num, nsrc = exit_number(b["T"], node, tags, tags.junctions) if is_ramp(b["T"]) else (None, None)
            b["exit"], b["exit_source"] = num, nsrc
            if is_ramp(b["T"]) and nsrc is None:
                gaps.append(f"{ctx}: no exit number in OSM for the ramp (way {b['text']['osm_way']})")
        blank = [b for b in branches if b.get("role") == "exit" and not b["exit"] and not b["text"]["lines"] and not b["text"]["shields"]]
        if blank:
            gaps.append(f"{ctx}: the ramp has no exit number, no names and no route in OSM: no sign (nothing true to print)")
            continue
        if kind == "fork":
            same = {json.dumps(b["text"]["shields"], sort_keys=True) for b in branches}
            if len(same) == 1 and not any(b["text"]["lines"] for b in branches):
                gaps.append(f"{ctx}: a lane split with one route and no names on any branch (a toll plaza's lane groups): no guide sign")
                continue
            got, lane_src = fork_lanes(e, branches, tags)
            ex, ez = last_dir(e)
            for b, ls in zip(branches, got):
                sx, sz = first_dir(b["T"])
                b.update(role="branch", lanes=ls, only=[], side="right" if ex * sz - ez * sx >= 0 else "left")
        for b in branches:
            if b["role"] == "through":
                b["text"]["lines"] = b["text"]["lines"][:2]  # (a pull-through sign carries the route and two places)
        major = kind == "fork" or any(s["net"] in ("I", "US") for b in branches if b["role"] == "exit" for s in b["text"]["shields"])
        splits.append({"e": e, "node": node, "corridor": corr["id"], "kind": kind, "major": major,
                       "branches": branches, "lane_source": lane_src, "ctx": ctx})
    log(f"freeway signs: {len(splits)} splits on the stretches ({Counter(s['kind'] for s in splits)})")
    return splits, gaps


def ways_in(links: dict) -> dict:
    into = defaultdict(list)
    for L in links.values():
        for m in L["moves"]:
            if not m.get("uturn"):
                into[m["to"]].append(L)
    return into


def walk_back(links: dict, into: dict, e: dict, s0: float, d: float, tags: Tags):
    """The point d metres back along the freeway from link e's point s0, following the same road (else the same
 route) back through its junctions: (link, s), or None where the freeway ends or splits ambiguously."""
    L, s = e, s0
    refs = set(tags.refs(e, True))
    seen = set()
    while d > s:
        d -= s
        seen.add(L["index"])
        cands = [P for P in into.get(L["index"], []) if P["cls"] == "motorway" and P["index"] not in seen]
        if not cands:
            return None
        same = [P for P in cands if P["road"] == L["road"]] or [P for P in cands if set(tags.refs(P, True)) & refs]
        if not same:
            return None
        L = max(same, key=lambda P: (len(P["lanes"]), -P["index"]))
        s = L["len"]
    return L, s - d


class Overheads:
    """Points where a sign may not hang: another road over it (a deck above, a flyover), or in a tunnel."""

    def __init__(self, links: dict):
        self.cells = defaultdict(list)
        for L in links.values():
            if L["cls"] not in ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "secondary") and not L.get("bridge") and not L.get("deck"):
                continue
            for (x, z), y in zip(L["pts"], L["y"]):
                self.cells[(int(x // 50), int(z // 50))].append((x, z, y, L["index"]))
        self.links = links

    def over(self, L: dict, p: dict, room: float):
        cx, cz = int(p["x"] // 50), int(p["z"] // 50)
        for i in (-1, 0, 1):
            for k in (-1, 0, 1):
                for x, z, y, li in self.cells.get((cx + i, cz + k), []):
                    if li != L["index"] and math.hypot(x - p["x"], z - p["z"]) < SIDE_ROOM_M and 1.0 < y - p["y"] < room:
                        return li, y - p["y"]
        return None

    def blocked(self, L: dict, p: dict, sight=None) -> str | None:
        """Why no sign may hang at link L's point p: a tunnel, a road just over it, or (``sight``, a function giving
 the point d metres before it) a road crossing over the carriageway in the SIGHT_M before it."""
        if L.get("tunnel"):
            return "in a tunnel"
        hit = self.over(L, p, OVERHEAD_ROOM_M)
        if hit:
            return f"another road {hit[1]:.1f} m over it (link {hit[0]})"
        if sight is not None:
            d = SIGHT_STEP_M
            while d <= SIGHT_M:
                q = sight(d)
                if q is None:
                    break
                Lq, pq = q
                if Lq.get("tunnel"):
                    return f"a tunnel {d:.0f} m before it hides it"
                hit = self.over(Lq, pq, SIGHT_ROOM_M)
                if hit:
                    return f"a road over the freeway {d:.0f} m before it hides it (link {hit[0]})"
                d += SIGHT_STEP_M
        return None


def nearest_quarter(m: float) -> str:
    q = max(1, round(m / (0.25 * MILE)))
    whole, frac = divmod(q, 4)
    f = {0: "", 1: "1/4", 2: "1/2", 3: "3/4"}[frac]
    return (f"{whole} {f}".strip() if whole else f) or "1/4"


def place_signs(links: dict, splits: list, tags: Tags, log=print) -> tuple[list, list]:
    into = ways_in(links)
    over = Overheads(links)
    signs, gaps = [], []
    taken = []  # (x, z, dx, dz) of each sign placed

    def sight_of(L, s):
        def before(d):
            b = walk_back(links, into, L, s, d, tags)
            return (b[0], at(b[0], b[1])) if b else None
        return before

    def free(p):
        return all(math.hypot(p["x"] - x, p["z"] - z) >= SPACING_M or p["dx"] * dx + p["dz"] * dz < 0.5 for x, z, dx, dz in taken)

    def make(sp, L, s, role, dist_m, label):
        p = at(L, s)
        n = len(L["lanes"])
        ne = len(sp["e"]["lanes"])
        panels = []
        for b in sp["branches"]:
            if role != "gore" and sp["kind"] == "exit" and b["role"] == "through" and not sp["major"]:
                continue  # (a plain exit: one panel over its lanes; a pull-through only at a major split)
            if role == "gore" and sp["kind"] == "exit" and b["role"] == "through" and not sp["major"]:
                continue
            # (the lanes at this point: kerb-side counts kept on the branch's side; clipped to the lanes here)
            if b["side"] == "left" and b["role"] != "through":
                ls = [n - 1 - (ne - 1 - l) for l in b["lanes"]]
                only = [n - 1 - (ne - 1 - l) for l in b["only"]]
            else:
                ls, only = list(b["lanes"]), list(b["only"])
            ls = [l for l in ls if 0 <= l < n] or ([0] if b["side"] != "left" else [n - 1])
            only = [l for l in only if 0 <= l < n]
            arrow = ("diag-" + (b["side"] or "right")) if role == "gore" and b["role"] in ("exit",) else "down"
            panels.append({"role": b["role"], "exit": b["exit"], "left": b["side"] == "left" and b["role"] == "exit",
                           "shields": b["text"]["shields"], "lines": b["text"]["lines"], "lanes": sorted(ls), "only": sorted(only),
                           "arrow": arrow, "distance": None if role == "gore" else f"{label} MILE" if label != "1" else "1 MILE",
                           "to_link": b["T"]["index"], "sources": {**b["text"]["sources"], **({"exit": b["exit_source"]} if b["exit_source"] else {})}})
        if not panels:
            return None
        # (rightmost panel first along the truss, kerb lanes first)
        panels.sort(key=lambda q: min(q["lanes"]))
        lanes = [{"lat": q["lat"], "width": q["width"]} for q in L["lanes"]]
        return {"id": f"fs{len(signs) + 1}", "corridor": sp["corridor"], "kind": sp["kind"], "role": role, "link": L["index"],
                "s": round(s, 1), "x": round(p["x"], 2), "z": round(p["z"], 2), "y": round(p["y"], 2),
                "dir": [round(p["dx"], 4), round(p["dz"], 4)], "lanes": lanes, "bridge": bool(L.get("bridge")), "deck": L.get("deck"),
                "dist_m": round(dist_m, 1), "split_node": sp["node"]["id"], "split_link": sp["e"]["index"],
                "road": sp["e"]["name"] or sp["e"]["road"], "route": tags.refs(sp["e"], True), "panels": panels}

    # the exit direction signs first (every split has one), then the 1/2 mile signs, then the 1 mile ones
    for sp in splits:
        e = sp["e"]
        why, got = None, None
        for back_m in GORE_TRIES_M:  # (near the gore; moved back, never more than 150 m, where a road over it is in the way)
            back = walk_back(links, into, e, e["len"], back_m, tags) if back_m > e["len"] else (e, e["len"] - back_m)
            if not back:
                continue
            L, s1 = back
            p = at(L, s1)
            why = over.blocked(L, p, sight_of(L, s1))
            if not why:
                got = (L, s1, back_m)
                break
        if got is None:
            # (a flyover hides every place near the gore: the sign at the first one, seen only once under it)
            for back_m in GORE_TRIES_M:
                back = walk_back(links, into, e, e["len"], back_m, tags)
                if back and not over.blocked(back[0], at(*back)):
                    got = (back[0], back[1], back_m)
                    gaps.append(f"{sp['ctx']}: the exit direction sign is hidden by a road over the freeway until close (every place up to 150 m before the split has one in the {SIGHT_M:.0f} m before it)")
                    break
        if got is None:
            gaps.append(f"{sp['ctx']}: no exit direction sign ({why or 'the freeway starts just before the split'})")
            continue
        L, s1, back_m = got
        p = at(L, s1)
        sg = make(sp, L, s1, "gore", back_m, None)
        if sg:
            signs.append(sg)
            taken.append((p["x"], p["z"], p["dx"], p["dz"]))
    for label, d in ADVANCE:
        for sp in splits:
            e = sp["e"]
            got = None
            tries = sorted({0.0} | {k * 20.0 * sgn for k in range(1, int(d * SLIDE / 20) + 1) for sgn in (1, -1)}, key=abs)
            for dd in tries:
                back = walk_back(links, into, e, e["len"], d + dd, tags)
                if not back:
                    continue
                L, s = back
                p = at(L, s)
                if not free(p) or over.blocked(L, p, sight_of(L, s)):
                    continue
                got = (L, s, d + dd, p)
                break
            if got is None and label == "1/2":
                for dd in sorted({0.0} | {k * 20.0 * sgn for k in range(1, 5) for sgn in (1, -1)}, key=abs):
                    back = walk_back(links, into, e, e["len"], QUARTER[1] + dd, tags)
                    if not back:
                        continue
                    L, s = back
                    p = at(L, s)
                    if not free(p) or over.blocked(L, p, sight_of(L, s)):
                        continue
                    got = (L, s, QUARTER[1] + dd, p)
                    break
            if got is None:
                gaps.append(f"{sp['ctx']}: no room for the {label} mile advance sign (another sign within 800 ft, a tunnel, a deck over it, or the freeway's start)")
                continue
            L, s, dist, p = got
            sa = make(sp, L, s, "advance", dist, nearest_quarter(dist))
            if sa:
                signs.append(sa)
                taken.append((p["x"], p["z"], p["dx"], p["dz"]))
    log(f"freeway signs: {len(signs)} placed ({Counter(q['role'] for q in signs)}), {len(gaps)} gaps")
    return signs, gaps


LEFT_BACK_M = 60.0  # the ramp's point this far back from the merge says which side it comes in on


def back_point(L: dict, d: float):
    """The point d metres back from link L's end, along its line."""
    pts = L["pts"]
    for (ax, az), (bx, bz) in zip(pts[::-1], pts[-2::-1]):
        seg = math.hypot(bx - ax, bz - az)
        if seg > 0 and d <= seg:
            t = d / seg
            return ax + t * (bx - ax), az + t * (bz - az)
        d -= seg
    return pts[0]


def ramp_origin(R: dict, links: dict, into: dict) -> dict:
    """Where a ramp comes from: back along its ramps to the first road that is not one; a city street (an on-ramp) or
 another freeway (a connector)."""
    L, seen = R, set()
    for _ in range(12):
        seen.add(L["index"])
        ps = [P for P in into.get(L["index"], []) if P["index"] not in seen]
        if not ps:
            return {"from": None, "kind": "on-ramp that no road of the network leads onto (no car can take it)"}
        non = [P for P in ps if not is_ramp(P)]
        if non:
            P = non[0]
            kind = "connector from another freeway" if P["cls"] in ("motorway", "trunk") else "on-ramp from a city street"
            return {"from": sorted({q["name"] or q["road"] for q in non}), "kind": kind}
        L = ps[0]
    return {"from": None, "kind": "on-ramp (a long chain of ramps)"}


def left_entrances(links: dict, nodes: dict, tags: Tags) -> list:
    """Every ramp that joins a freeway from the left on the stretches (task H5): a merge where a ramp and a freeway
 link come into one freeway link and the ramp, LEFT_BACK_M before the merge, lies left of the freeway's left edge
 (the freeway's own lanes' offsets; right of travel is (-dz, dx) in plan). Each one with how far left it lies and
 the lanes of the freeway beyond it feeds."""
    into = ways_in(links)
    out = []
    for M in links.values():
        if M["cls"] != "motorway":
            continue
        ins = into.get(M["index"], [])
        ramps = [P for P in ins if is_ramp(P)]
        thr = [P for P in ins if P["cls"] == "motorway"]
        if not ramps or not thr:
            continue
        node = nodes.get(M["from"])
        if node is None:
            continue
        corr = [c["id"] for c in CORRIDORS if in_box(c["box"], node["x"], node["z"])]
        if not corr:
            continue
        F = max(thr, key=lambda P: len(P["lanes"]))
        fx, fz = last_dir(F)
        bx, bz = F["pts"][-1]
        left_edge = min(q["lat"] - q["width"] / 2 for q in F["lanes"])
        if len(F["lanes"]) < 2:
            continue  # (a toll plaza's lane groups joining: not an entrance)
        for R in ramps:
            px, pz = back_point(R, LEFT_BACK_M)
            lat = (px - bx) * (-fz) + (pz - bz) * fx  # (metres right of the freeway's line)
            if lat < left_edge:
                w = tags.way(R, True)
                out.append({"corridor": corr[0], "node": node["id"], "x": round(node["x"], 1), "z": round(node["z"], 1),
                            "y": round(node["y"], 1), "freeway": F["name"] or F["road"], "route": tags.refs(F, True),
                            "ramp_link": R["index"], "ramp_osm": w.get("_osm_id"), "ramp_destination": w.get("destination"),
                            "merge_link": M["index"], "lanes_before": len(F["lanes"]), "lanes_after": len(M["lanes"]),
                            "left_of_left_edge_m": round(left_edge - lat, 1), **ramp_origin(R, links, into)})
    return out


def build_freeway_signs(data: Path, index: dict, mapfile: Path, pbf: Path, junctions: Path, frame=None, log=print) -> dict:
    """data/freeway_signs.json and the index's entry for it (the counts, the gaps, the sources, its sha256)."""
    t0 = time.time()
    links, nodes = read_network(data / index["network"]["dir"])
    fw = [L for L in links.values() if L["cls"] in ("motorway", "motorway_link")]
    seqs = {s for L in fw for s in L["seqs"]}
    release = read_release(mapfile, seqs)
    ways, onodes, dirs = read_osm_tags(pbf)
    tags = Tags(release, ways, onodes, read_junctions(junctions), dirs)
    splits, gaps1 = build_splits(links, nodes, tags, log)
    signs, gaps2 = place_signs(links, splits, tags, log)
    lefts = left_entrances(links, nodes, tags)
    if frame is not None:
        for q in lefts:
            q["lon"], q["lat"] = [round(v, 6) for v in frame.lonlat(q["x"], q["z"])]
    doc = {"format": FORMAT, "corridors": CORRIDORS, "signs": signs,
           "splits": [{"node": sp["node"]["id"], "corridor": sp["corridor"], "kind": sp["kind"], "major": sp["major"],
                       "link": sp["e"]["index"], "road": sp["e"]["name"] or sp["e"]["road"], "route": tags.refs(sp["e"], True),
                       "x": round(sp["node"]["x"], 1), "z": round(sp["node"]["z"], 1), "lane_source": sp["lane_source"],
                       "branches": [{"to_link": b["T"]["index"], "role": b["role"], "exit": b["exit"], "lanes": b["lanes"], "only": b["only"],
                                     "side": b["side"], **{k: b["text"][k] for k in ("shields", "lines", "sources", "osm_way")}} for b in sp["branches"]]}
                      for sp in splits],
           "gaps": gaps1 + gaps2, "left_entrances": lefts,
           "source": {"map": "OpenStreetMap contributors (ODbL), Geofabrik Northern California extract " + pbf.name,
                      "network": index["network"].get("sha256"), "release": mapfile.name,
                      "design": "US MUTCD 2009 (FHWA, public domain): Table 2E-4 letter sizes, 2E.30 spacing, 2E.33 advance signs, 2E.36 exit direction signs"}}
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
    f = data / "freeway_signs.json"
    tmp = f.with_suffix(".json.part")
    tmp.write_text(text)
    tmp.replace(f)
    counts = {"splits": len(splits), "signs": len(signs), "panels": sum(len(q["panels"]) for q in signs),
              "by_corridor": dict(Counter(q["corridor"] for q in signs)), "by_role": dict(Counter(q["role"] for q in signs)),
              "gaps": len(doc["gaps"]), "left_entrances": len(lefts)}
    return {"file": "freeway_signs.json", "format": FORMAT, "counts": counts, "bytes": f.stat().st_size,
            "sha256": hashlib.sha256(text.encode()).hexdigest(), "built_s": round(time.time() - t0, 1)}
