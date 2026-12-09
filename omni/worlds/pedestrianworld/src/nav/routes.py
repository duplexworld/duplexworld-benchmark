# ported from the original Midtown world/src/nav/routes.py at commit 54db5cd (git show); imports renamed, logic unchanged
# walking routes on the real Midtown: the walk network with every crossing, two or three route options, the turns, where the walker is along his route
"""``WalkRoutes(walknet, network)`` is the walk network a navigation app on the walker's phone would route on, built
from the 3D build's own files (``public/real/walknet.json``, the moving crowd's graph, and ``network.json``, the road
network's zebras):

| piece | how |
|---|---|
| pavements, corners, crossings | the crowd's graph as it is: a line down each pavement with its half width at each point, the corners joining them, the crossings it walks |
| every other zebra | the crowd crosses only some of the map's zebras (``walknet.py``: from the pavement point whose way to the kerb crosses no other crossing; 370 of 728 at ); a walker crosses at any of them, so each other zebra is a crossing here, across its road (perpendicular to the road's ``dir``), each end joined to the nearest pavement line within ``ATTACH_M`` (the line split there), or to the next part's end over a median within ``MEDIAN_M`` |

Routes are found with Dijkstra's algorithm (credited in CREDITS.md). ``options(a, b)`` gives two or three that differ
("the fastest, one along a named avenue, one through a plaza or Grand Central's passage, or one
avoiding busy crossings"):

| option | what it minimises |
|---|---|
| ``fastest`` | the metres (time is metres at the walker's pace, ``PACE``, 100 m a minute: he crosses on any light, the cars wait for him) |
| ``along`` | the metres, a named avenue or crosstown street's pavement counting ``ALONG_DISCOUNT`` of its length: the named way that takes the route furthest from the fastest one, within ``ALONG_MAX`` of its length |
| ``quiet`` | the metres plus ``BUSY_PENALTY_M`` for each crossing of a busy road (``BUSY_LANES`` or more travel lanes across, both ways counted) |

An option kept is no more than ``SAME_SHARE`` the same metres as one before it. Each route has its metres, minutes,
crossings, the streets it runs along, a polyline with the pavement's half width at each point (the 2D map's band) and
its steps: each turn onto another street, each road crossed, the arrival. ``Progress`` follows the walker along a
route: how far along, how far off it, the next step and the metres to it. Plan metres, x east, z south.
"""
from __future__ import annotations

import heapq
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

PACE = 100 / 60       # m/s: 100 m a minute (measured), the real Midtown walker's pace (web/src/real/layers/walker.js REAL_PACE)
HEADING_SLACK_M = 8.0     # merge  the heading only chooses among segments this close to the nearest one
ATTACH_M = 8.0        # a zebra's end joins the pavement line within this
MEDIAN_M = 6.0        # two zebra parts' ends within this are one crossing over a median
ALONG_DISCOUNT = 0.55  # the "along" option: a metre along the named way costs this much
ALONG_MAX = 1.35      # and its route is at most this many times the fastest's length
ALONG_SHARE = 0.35    # and at least this share of it runs along the named way
BUSY_LANES = 4        # a road with this many travel lanes across, or more, is a busy crossing
BUSY_PENALTY_M = 250.0
SAME_SHARE = 0.8      # an option sharing more than this of its metres with one before it is not offered
TURN_DEG = 45.0       # a change of heading this large where the street changes is a turn
IRREGULAR_STREETS = ("Broadway",)   # option A: streets that meet the 29 degree grid at 20 to 60 degrees, not 90
IRREGULAR_TURN_DEG = 25.0            # option A: the bend onto or off such a street that is a turn (Broadway meets W 46th Street at about 40 degrees)
FOLD_M = 15.0         # a stretch of a street shorter than this is part of the way round a corner
TURN_BEHIND_M = 3.0   # a turn stays the next one until he is this far past its turning point (the bracket)
CONNECTOR_M = 4.0     # a pavement piece shorter than this is part of a corner, not a piece the walker walks along
DIR_M = 4.0           # a piece's heading is read over this many metres from its end
CROSS_CHORD = True    # (N29) a crossing's heading, for the turn onto it, is read kerb to kerb
MAIN_STREET_M = 60.0  # a street the route runs along for this long is one of the streets it is "by"
BACK_M = 30.0         # the walker's progress is looked for from this far behind where it stood
AHEAD_M = 120.0       # and to this far ahead of it
FORWARD_M = 8.0       # it moves on only to a point no more than this behind it
ON_LINE_M = 30.0      # and only when he stands within this of the route (SPEECH-379: 15 -> 30 so a street crossing does not freeze his progress and read as off the route)
HEADING_PENALTY_M = 30.0  # (SPEECH-379, standard map-matching) a route segment running 180 deg against his heading costs this much more to match than one he is walking along, so just past a 90 deg turn his progress moves onto the segment he actually took, not the pre-turn segment still nearest by distance alone
CELL = 10.0
START_REACH_M = 8.0    # a route starts on the walk line he stands on within this (the walker's own START_M), at his foot
STREET_REACH_M = 12.0  # get_gps: the street he is on is the pavement line within this
# (the blocker tasks) the walk graph's known gaps: pavement line ends a few metres from the corner they reach
# on the ground (the walk raster's pavement is whole there), so a route and the walker could not go on from one to the
# other. Lexington Avenue's west pavement between E 45th and E 44th Streets ended 3.9 m short of the E 45th Street
# corner: from that corner it could not be walked at all, and every way south went down the east side
GAP_JOINS = [((-51.93, 24.72), (-49.75, 21.46))]
KERB_CLEAR_M = 0.6    # the crowd keeps this far in from the kerb and the wall (src/city3d/walknet.py), so a pavement is
                      # its walk line's half width plus this, each side

def spoken(name: Optional[str]) -> str:
    """A street name as a person says it: ``E 46th St`` is E 46th Street, ``Lexington Ave`` Lexington Avenue."""
    if not name:
        return "the street"
    words = str(name).split()
    tail = {"St": "Street", "Ave": "Avenue", "Pl": "Place", "Blvd": "Boulevard", "Sq": "Square"}
    if words and words[-1] in tail:
        words[-1] = tail[words[-1]]
    return " ".join(words)


def _proj(p, a, b):
    dx, dz = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dz * dz
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / l2))
    q = (a[0] + t * dx, a[1] + t * dz)
    return t, q, math.dist(p, q)


def _seg_dist(p, q, r, s) -> float:
    """The least distance between segments pq and rs (0 when they cross)."""
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    d1, d2, d3, d4 = cross(r, s, p), cross(r, s, q), cross(p, q, r), cross(p, q, s)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return 0.0
    return min(_proj(p, r, s)[2], _proj(q, r, s)[2], _proj(r, p, q)[2], _proj(s, p, q)[2])


def bearing(a, b) -> float:
    """Compass degrees from a to b (x east, z south: north is -z)."""
    return math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360


def turn_between(h0: float, h1: float) -> float:
    """Signed degrees from heading h0 to h1, right positive."""
    return (h1 - h0 + 540) % 360 - 180


@dataclass
class Edge:
    a: int
    b: int
    kind: str                 # pave, corner, cross (the crowd's crossing), zebra (one more crossing), zebra_end (its end
                              # joined to a pavement line), median (two zebra parts over a median), door
    pts: list
    hw: list
    length: float
    street: Optional[str] = None   # a pavement's street
    across: Optional[str] = None   # a crossing's road
    lanes: int = 0                 # a crossing's travel lanes across (both ways)
    signal: Optional[bool] = None  # a crossing at a signalled junction
    slot: Optional[int] = None     # a crossing's zebra slot (its walk signal, web/src/real/signals.js)


@dataclass
class Step:
    kind: str          # start, turn, cross, arrive
    text: str          # what a navigation app says ("Turn left onto E 46th Street")
    at: list           # [x, z]
    along_m: float     # metres from the route's start
    street: Optional[str] = None
    node: Optional[int] = None   # a turn's or crossing's turning point: the walk graph's node there


@dataclass
class Route:
    option: str        # fastest, along, quiet
    name: str          # "the fastest way", "along Lexington Avenue", "the quiet way"
    edges: list
    metres: float
    pts: list          # the polyline, start to end
    hw: list           # the pavement's half width at each point (a crossing's: its zebra's)
    cum: list          # metres from the start at each point
    steps: list = field(default_factory=list)
    crossings: int = 0
    busy: int = 0
    streets: list = field(default_factory=list)   # [name, metres] along the way, in order
    via: Optional[str] = None                      # the named way of an ``along`` option

    @property
    def minutes(self) -> float:
        return self.metres / PACE / 60.0

    def summary(self) -> dict:
        """What the assistant's tools say about it."""
        main = list(dict.fromkeys(s for s, m in self.streets if m >= MAIN_STREET_M))[:4]  # (a street in pieces is one)
        return {"option": self.option, "name": self.name, "minutes": round(self.minutes), "metres": round(self.metres),
                "crossings": self.crossings, "busy_crossings": self.busy, "via": [spoken(s) for s in main]}


class WalkRoutes:
    def __init__(self, walknet: dict, network: dict, doors: Optional[list] = None):
        self.nodes: list[list[float]] = [list(n) for n in walknet["nodes"]]
        zebras = network.get("zebras") or []
        by_slot = {z["slot"]: z for z in zebras}
        lanes = self._lanes_across(network)
        signalled = {n["id"]: n.get("control") == "signal" for n in network.get("nodes") or []}
        edges: list[Edge] = []
        for e in walknet["edges"]:
            ed = Edge(e["a"], e["b"], e["kind"], [list(p) for p in e["pts"]], list(e.get("hw") or [1.0] * len(e["pts"])),
                      float(e.get("len") or 0.0), street=e.get("street"))
            if e["kind"] == "cross":
                ed.across = e.get("across")  # (N26: a mapped crossing with no zebra of its own names its road)
                parts = [by_slot.get(s) for s in e.get("slots") or []]
                parts = [z for z in parts if z]
                if not parts and e.get("light") in by_slot:
                    # (N29: a mapped crossing with no zebra of its own keeps its ``light`` zebra's walk signal, so the
                    #  walker waits for that light and the record keeps it, as Herald Square's crossing 1)
                    parts = [by_slot[e["light"]]]
                if parts:
                    ed.slot = parts[0]["slot"]
                    ed.across = (e.get("across") if not e.get("slots") else None) or parts[0].get("across")
                    ed.lanes = max(lanes.get((z.get("node"), z.get("across")), 0) for z in parts)
                    ed.signal = any(signalled.get(z.get("node"), False) for z in parts)
            edges.append(ed)
        crossed = {s for e in walknet["edges"] if e["kind"] == "cross" for s in e.get("slots") or []}
        self.edges = edges
        self.added = self._add_zebras([z for z in zebras if z["slot"] not in crossed], lanes, signalled)
        self.doors_attached = self._attach_doors(doors or [])
        self.joined = self._join_gaps(GAP_JOINS)
        self.adj: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for i, e in enumerate(self.edges):
            self.adj[e.a].append((e.b, i))
            self.adj[e.b].append((e.a, i))
        self._grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for k, (x, z) in enumerate(self.nodes):
            self._grid[(int(x // CELL), int(z // CELL))].append(k)
        self.closed: set[int] = set()   # edges a closure shuts (close): no route goes along them

    def close(self, strips: list) -> set:
        """Shut every edge a closure strip cuts (a strip: ax, az, bx, bz, half_width, as the city's close takes it),
 so routes go round the closed blocks as the walker must. Returns the edges shut."""
        for ax, az, bx, bz, hw in strips:
            for i, e in enumerate(self.edges):
                if any(_seg_dist((ax, az), (bx, bz), e.pts[k], e.pts[k + 1]) <= hw + 0.3 for k in range(len(e.pts) - 1)):
                    self.closed.add(i)
        return set(self.closed)

    def _join_gaps(self, joins: list) -> int:
        """ The walk graph's known gaps, each joined by a short corner piece between its two nodes (the
 nodes nearest the two points, each within 1 m). Returns how many were joined."""
        n = 0
        for p, q in joins:
            a, b = (min(range(len(self.nodes)), key=lambda k: math.dist(self.nodes[k], pt)) for pt in (p, q))
            if a == b or math.dist(self.nodes[a], p) > 1.0 or math.dist(self.nodes[b], q) > 1.0:
                continue
            pa, pb = list(self.nodes[a]), list(self.nodes[b])
            self.edges.append(Edge(a, b, "corner", [pa, pb], [1.0, 1.0], math.dist(pa, pb)))
            n += 1
        return n

    @classmethod
    def from_folder(cls, folder: Path) -> "WalkRoutes":
        folder = Path(folder)
        # (the doors added by hand, config/places_added.yaml, are not in the walk graph the crowd walks;
        #  each is joined to its pavement line here, as the build joins the benchmark's doors there)
        index = folder / "index.json"
        added = [d["entrance"] for d in json.loads(index.read_text()).get("doors") or [] if d.get("added")] if index.is_file() else []
        return cls(json.loads((folder / "walknet.json").read_text()), json.loads((folder / "network.json").read_text()), doors=added)

    def _attach_doors(self, doors: list) -> int:
        """ Each door point joined to the nearest pavement line within ``ATTACH_M``: the line split at the
 point of it nearest the door, a new node there, so a route to the door ends in front of it, not at the graph's
 nearest corner, which could be 30 m on. The split line keeps its street; a route along it is as long and turns
 where it did. Returns how many were joined."""
        n = 0
        for door in doors:
            best = None
            for ei, e in enumerate(self.edges):
                if e.kind != "pave":
                    continue
                for k in range(len(e.pts) - 1):
                    t, q, d = _proj(tuple(door), e.pts[k], e.pts[k + 1])
                    if d <= ATTACH_M and (best is None or d < best[3] - 1e-9):
                        best = (ei, k, t, d, q)
            if best is None:
                continue
            ei, k, t, _, q = best
            e = self.edges[ei]
            q = [round(q[0], 2), round(q[1], 2)]
            if math.dist(q, e.pts[0]) < 1.0 or math.dist(q, e.pts[-1]) < 1.0:
                continue   # (a node of the graph is already there)
            nid = len(self.nodes)
            self.nodes.append(q)
            w = e.hw[min(k, len(e.hw) - 1)]
            p1, h1 = [list(p) for p in e.pts[:k + 1]] + [q], list(e.hw[:k + 1]) + [w]
            p2, h2 = [q] + [list(p) for p in e.pts[k + 1:]], [w] + list(e.hw[k + 1:])
            length = lambda p: sum(math.dist(p[i], p[i + 1]) for i in range(len(p) - 1))  # noqa: E731
            self.edges[ei] = Edge(e.a, nid, e.kind, p1, h1[:len(p1)], length(p1), street=e.street)
            self.edges.append(Edge(nid, e.b, e.kind, p2, h2[:len(p2)], length(p2), street=e.street))
            n += 1
        return n

    # ------------------------------------------------------------------ building
    @staticmethod
    def _lanes_across(network: dict) -> dict:
        """(node id, road) -> the travel lanes of that road at that junction, both ways counted: on a two-way road the
 most of its links arriving there plus the most leaving (one per direction of travel, network.py); on a one-way
 road its links arriving and leaving carry the same lanes, so the larger."""
        arrive: dict = defaultdict(int)
        leave: dict = defaultdict(int)
        two_way: set = set()
        for link in network.get("links") or []:
            n = sum(1 for ln in link.get("lanes") or [] if ln.get("use") in ("travel", "bus"))
            road = link.get("road")
            arrive[(link["to"], road)] = max(arrive[(link["to"], road)], n)
            leave[(link["from"], road)] = max(leave[(link["from"], road)], n)
            if link.get("two_way"):
                two_way.update({(link["to"], road), (link["from"], road)})
        return {k: (arrive.get(k, 0) + leave.get(k, 0)) if k in two_way else max(arrive.get(k, 0), leave.get(k, 0))
                for k in set(arrive) | set(leave)}

    def _add_zebras(self, zebras: list, lanes: dict, signalled: dict) -> int:
        # every pavement and corner segment in a grid, to find the nearest point of a line
        seg: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
        for ei, e in enumerate(self.edges):
            if e.kind not in ("pave", "corner"):
                continue
            for k in range(len(e.pts) - 1):
                (x0, z0), (x1, z1) = e.pts[k], e.pts[k + 1]
                for i in range(int(min(x0, x1) // CELL) - 1, int(max(x0, x1) // CELL) + 2):
                    for j in range(int(min(z0, z1) // CELL) - 1, int(max(z0, z1) // CELL) + 2):
                        seg[(i, j)].append((ei, k))

        def nearest_on(p):
            best = None
            for ei, k in set(seg.get((int(p[0] // CELL), int(p[1] // CELL)), [])):
                e = self.edges[ei]
                t, q, d = _proj(p, e.pts[k], e.pts[k + 1])
                if d <= ATTACH_M and (best is None or d < best[3] - 1e-9 or (abs(d - best[3]) < 1e-9 and (ei, k) < best[:2])):
                    best = (ei, k, t, d, q)
            return best

        ends = []  # (zebra, a, b)
        for z in zebras:
            ring = z["rings"][0][:-1] if z["rings"][0][0] == z["rings"][0][-1] else z["rings"][0]
            cx = sum(p[0] for p in ring) / len(ring)
            cz = sum(p[1] for p in ring) / len(ring)
            ax, az = z["dir"][1], -z["dir"][0]  # across the road: perpendicular to its direction
            pr = [(p[0] - cx) * ax + (p[1] - cz) * az for p in ring]
            ends.append((z, [cx + ax * min(pr), cz + az * min(pr)], [cx + ax * max(pr), cz + az * max(pr)]))
        # each end: attached to a pavement line (split there), or to another part's end over a median
        splits: dict[int, list] = defaultdict(list)   # edge -> [(k, t, point, node id)]
        end_node: dict[tuple[int, int], int] = {}
        for zi, (z, a, b) in enumerate(ends):
            for side, p in ((0, a), (1, b)):
                hit = nearest_on(p)
                nid = len(self.nodes)
                self.nodes.append([round(p[0], 2), round(p[1], 2)])
                end_node[(zi, side)] = nid
                if hit:
                    ei, k, t, d, q = hit
                    sid = len(self.nodes)
                    self.nodes.append([round(q[0], 2), round(q[1], 2)])
                    splits[ei].append((k, t, sid))
                    self.edges.append(Edge(nid, sid, "zebra_end", [list(p), list(q)], [1.0, 1.0], d))
        added = 0
        for zi, (z, a, b) in enumerate(ends):
            n = lanes.get((z.get("node"), z.get("across")), 0)
            self.edges.append(Edge(end_node[(zi, 0)], end_node[(zi, 1)], "zebra", [list(a), list(b)],
                                   [z.get("width", 3.0) / 2] * 2, math.dist(a, b), across=z.get("across"), lanes=n,
                                   signal=signalled.get(z.get("node"), False), slot=z["slot"]))
            added += 1
        for i, (zi, sa) in enumerate(list(end_node)):
            for (zj, sb) in list(end_node)[i + 1:]:
                if zi == zj:
                    continue
                pa, pb = self.nodes[end_node[(zi, sa)]], self.nodes[end_node[(zj, sb)]]
                if math.dist(pa, pb) <= MEDIAN_M:
                    self.edges.append(Edge(end_node[(zi, sa)], end_node[(zj, sb)], "median", [pa, pb], [1.0, 1.0], math.dist(pa, pb)))
        # split the pavement lines where the zebras' ends join them
        for ei, cuts in splits.items():
            e = self.edges[ei]
            cuts.sort()
            pts, hw, start, out = [e.pts[0]], [e.hw[0]], e.a, []
            k_at = 0
            for k, t, nid in cuts:
                while k_at < k:
                    k_at += 1
                    pts.append(e.pts[k_at])
                    hw.append(e.hw[min(k_at, len(e.hw) - 1)])
                q = self.nodes[nid]
                w = e.hw[k] + t * (e.hw[min(k + 1, len(e.hw) - 1)] - e.hw[k])
                pts.append(q)
                hw.append(w)
                out.append((start, nid, pts, hw))
                start, pts, hw = nid, [q], [w]
            for kk in range(k_at + 1, len(e.pts)):
                pts.append(e.pts[kk])
                hw.append(e.hw[min(kk, len(e.hw) - 1)])
            out.append((start, e.b, pts, hw))
            first = True
            for a, b, p, h in out:
                piece = Edge(a, b, e.kind, p, h, sum(math.dist(p[i], p[i + 1]) for i in range(len(p) - 1)), street=e.street)
                if first:
                    self.edges[ei] = piece
                    first = False
                else:
                    self.edges.append(piece)
        return added

    # ------------------------------------------------------------------ finding
    def street_at(self, x: float, z: float, reach: float = STREET_REACH_M) -> Optional[str]:
        """(get_gps): the street whose pavement line is nearest, within ``reach`` metres, else None."""
        if not hasattr(self, "_pave"):
            self._pave: dict = defaultdict(list)
            for e in self.edges:
                if e.kind == "pave" and e.street:
                    for k in range(len(e.pts) - 1):
                        (x0, z0), (x1, z1) = e.pts[k], e.pts[k + 1]
                        for i in range(int(min(x0, x1) // CELL) - 1, int(max(x0, x1) // CELL) + 2):
                            for j in range(int(min(z0, z1) // CELL) - 1, int(max(z0, z1) // CELL) + 2):
                                self._pave[(i, j)].append((e.street, e.pts[k], e.pts[k + 1]))
        best = None
        for i in range(int((x - reach) // CELL), int((x + reach) // CELL) + 1):
            for j in range(int((z - reach) // CELL), int((z + reach) // CELL) + 1):
                for name, a, b in self._pave.get((i, j), []):
                    d = _proj((x, z), a, b)[2]
                    if d <= reach and (best is None or d < best[0] - 1e-9 or (abs(d - best[0]) < 1e-9 and name < best[1])):
                        best = (d, name)
        return best[1] if best else None

    def nearest_node(self, x: float, z: float) -> int:
        best, bd, r = None, float("inf"), 1
        while best is None or r <= 4:
            for i in range(int(x // CELL) - r, int(x // CELL) + r + 1):
                for j in range(int(z // CELL) - r, int(z // CELL) + r + 1):
                    for k in self._grid.get((i, j), []):
                        if not self.adj.get(k):
                            continue
                        d = math.dist(self.nodes[k], (x, z))
                        if d < bd - 1e-9 or (abs(d - bd) < 1e-9 and k < best):
                            best, bd = k, d
            r += 1
            if r > 60:
                break
        if best is None:
            raise ValueError(f"no walk network near {x:.1f}, {z:.1f}")
        return best

    def on_line(self, x: float, z: float, reach: float = START_REACH_M) -> Optional[tuple]:
        """The walk line he stands on (a pavement line or a crossing, as ``walking.StraightOn`` finds it): (edge, its
 segment, the point on it nearest him, metres off it), the nearest within ``reach``; None when none is."""
        best = None
        for i, e in enumerate(self.edges):
            if e.kind not in ("pave", "cross", "zebra"):
                continue
            for k in range(len(e.pts) - 1):
                _, q, d = _proj((x, z), e.pts[k], e.pts[k + 1])
                if d <= reach and (best is None or d < best[3] - 1e-9):
                    best = (i, k, q, d)
        return best

    def _sources(self, a: tuple, cost: Callable[[Edge], float]) -> dict:
        """Where a route from ``a`` can begin (text_l1_1: never the nearest node of the graph, which was across
 Lexington Avenue or behind him): the two ends of the walk line he stands on, each with the cost and the
 points of the way to it along the line from his foot; with no line near, the nearest node."""
        hit = self.on_line(*a)
        if hit is None:
            n = self.nearest_node(*a)
            return {n: (0.0, [list(self.nodes[n])], None)}
        i, k, q, _ = hit
        e = self.edges[i]
        q = [round(q[0], 2), round(q[1], 2)]
        back = [q] + [list(p) for p in e.pts[k::-1]]          # to e.a
        fwd = [q] + [list(p) for p in e.pts[k + 1:]]           # to e.b
        out = {}
        for node, pts in ((e.a, back), (e.b, fwd)):
            m = sum(math.dist(pts[j], pts[j + 1]) for j in range(len(pts) - 1))
            c = cost(e) * (m / e.length if e.length > 0 else 0.0)
            if node not in out or c < out[node][0]:
                out[node] = (c, pts, i)
        return out

    def _dijkstra(self, s, t: int, cost: Callable[[Edge], float]) -> Optional[list[int]]:
        """The cheapest path to ``t`` from ``s``: a node, or {node: starting cost} (a route begun on a line, its two
 ends). With several sources, ``self._from`` is the one the path begins at."""
        starts = s if isinstance(s, dict) else {s: 0.0}
        dist, prev = dict(starts), {}
        pq = [(c, n) for n, c in sorted(starts.items())]
        heapq.heapify(pq)
        while pq:
            c, u = heapq.heappop(pq)
            if u == t:
                break
            if c > dist[u]:
                continue
            for v, i in self.adj[u]:
                if i in self.closed:
                    continue
                nc = c + cost(self.edges[i])
                if nc < dist.get(v, float("inf")) - 1e-9:
                    dist[v], prev[v] = nc, (u, i)
                    heapq.heappush(pq, (nc, v))
        if t not in starts and t not in prev:
            return None
        path, u = [], t
        while u in prev:
            u, i = prev[u]
            path.append(i)
        self._from = u
        return path[::-1]

    def route(self, a: tuple, b: tuple, option: str = "fastest", *, cost: Optional[Callable[[Edge], float]] = None,
              name: Optional[str] = None, via: Optional[str] = None) -> Optional[Route]:
        cost = cost or (lambda e: e.length)
        src, t = self._sources(a, cost), self.nearest_node(*b)
        path = self._dijkstra({n: c for n, (c, _, _) in src.items()}, t, cost)
        if path is None:
            return None
        s = self._from
        return self._make(path, s, a, b, option, name or "the fastest way", via, lead_pts=src[s][1], lead_edge=src[s][2])

    def _make(self, path: list[int], s: int, a: tuple, b: tuple, option: str, name: str, via: Optional[str],
              lead_pts: Optional[list] = None, lead_edge: Optional[int] = None) -> Route:
        pts, hw, node = [list(p) for p in (lead_pts or [self.nodes[s]])], [1.0], s
        if lead_edge is not None:  # (the way from his foot along his own line to where the graph's path begins)
            e0 = self.edges[lead_edge]
            w0 = e0.hw[0] + (KERB_CLEAR_M if e0.kind in ("pave", "corner") else 0.0)
            pts = [p for j, p in enumerate(pts) if j == 0 or math.dist(p, pts[j - 1]) > 1e-6]
            hw = [w0] * len(pts)
        for i in path:
            e = self.edges[i]
            p, h = (e.pts, e.hw) if e.a == node else (e.pts[::-1], e.hw[::-1])
            if e.kind in ("pave", "corner"):
                # (the walk graph's half width is the band people keep to; the pavement is KERB_CLEAR_M wider each side)
                h = [w + KERB_CLEAR_M for w in h]
            if hw == [1.0] and len(pts) == 1 and lead_edge is None:
                hw = [h[0]]
            for q, w in zip(p[1:], h[1:]):
                if math.dist(q, pts[-1]) > 1e-6:
                    pts.append(list(q))
                    hw.append(w)
            node = e.b if e.a == node else e.a
        # the first and last metres: from the door to the walk graph and from it to the door (across a forecourt or a
        # plaza the graph has no line through), straight
        lead = 0.0
        if math.dist(a, pts[0]) > 0.5:
            lead = math.dist(a, pts[0])
            pts.insert(0, [round(a[0], 2), round(a[1], 2)])
            hw.insert(0, hw[0])
        on_line = sum(math.dist(lead_pts[j], lead_pts[j + 1]) for j in range(len(lead_pts) - 1)) if lead_edge is not None else 0.0
        if math.dist(b, pts[-1]) > 0.5:
            pts.append([round(b[0], 2), round(b[1], 2)])
            hw.append(hw[-1])
        cum = [0.0]
        for k in range(1, len(pts)):
            cum.append(cum[-1] + math.dist(pts[k - 1], pts[k]))
        r = Route(option=option, name=name, edges=path, metres=cum[-1], pts=pts, hw=hw, cum=cum, via=via)
        streets: list = []
        for i in path:
            e = self.edges[i]
            if e.kind == "pave" and e.street:
                if streets and streets[-1][0] == e.street:
                    streets[-1][1] += e.length
                else:
                    streets.append([e.street, e.length])
        r.streets = [[s_, round(m)] for s_, m in streets]
        crossings = [self.edges[i] for i in path if self.edges[i].kind in ("cross", "zebra")]
        r.crossings = len(crossings)
        r.busy = sum(1 for e in crossings if e.lanes >= BUSY_LANES)
        r.steps = self._steps(r, s, lead, lead_edge, on_line)
        return r

    def _steps(self, r: Route, s: int, lead: float, lead_edge: Optional[int] = None, on_line: float = 0.0) -> list:
        """The route as the walker takes it: a
 run of long pieces (a pavement line, a crossing), each turn a change of heading of ``TURN_DEG`` or more where
 one long piece ends and the next begins, at its turning point: the end of the piece he is on, the pavement's
 corner at the crossing (or a crossing's far kerb). "Turn right onto E 46th Street"; "Turn right and cross
 Lexington Avenue" when the next piece is a crossing; a crossing straight ahead is "Cross..." (he walks on
 across it); the start and the arrival. A pavement piece shorter than ``CONNECTOR_M`` is part of a corner."""
        pieces: list = []    # [kind, name, start metres, end metres, node at its start, node at its end]
        along, node = lead + on_line, s
        if lead_edge is not None and on_line > 0.0:  # (the stretch of his own line to the graph's path: its first piece)
            e0 = self.edges[lead_edge]
            pieces.append(["cross" if e0.kind in ("cross", "zebra") else "pave", e0.across if e0.kind in ("cross", "zebra") else e0.street,
                           lead, along, None, s])
        for i in r.edges:
            e = self.edges[i]
            nxt = e.b if e.a == node else e.a
            long_ = e.kind in ("cross", "zebra") or (e.kind == "pave" and e.length >= CONNECTOR_M)
            if long_:
                kind = "cross" if e.kind in ("cross", "zebra") else "pave"
                name = e.across if kind == "cross" else e.street
                same = pieces and pieces[-1][0] == "pave" == kind and pieces[-1][1] == name and pieces[-1][5] == node
                if same and abs(turn_between(self._dir(r, pieces[-1][3], -1), self._dir(r, along, 1))) < TURN_DEG:
                    pieces[-1][3], pieces[-1][5] = along + e.length, nxt
                else:
                    pieces.append([kind, name, along, along + e.length, node, nxt])
            along += e.length
            node = nxt
        # (the way he sets off, in plain words a person would use, never a compass bearing, SPEECH-379: "Start walking
        #  along Lexington Avenue"; the assistant turns him to face it with get_gps turn_to_face if he is not already.
        #  text_l1_1's routes began behind him and said only "Start along Lexington Avenue".)
        head = "Start walking"
        steps = [Step("start", f"{head} along {spoken(pieces[0][1])}" if pieces and pieces[0][0] == "pave" else head,
                      list(r.pts[0]), 0.0, pieces[0][1] if pieces else None)]
        for prev, cur in zip(pieces, pieces[1:]):
            # (N29: a crossing's way is its whole span, kerb to kerb: its first metres can be the short join from the
            #  pavement line to the zebra's end, sideways, which made Herald Square's crossing of 33rd Street, straight
            #  on from 6th Avenue, a "turn right", and a walker told to turn right went along 33rd Street instead)
            into = (bearing(self.point_at(r, cur[2]), self.point_at(r, cur[3])) if cur[0] == "cross" and CROSS_CHORD
                    else self._dir(r, cur[2], 1))
            turn = turn_between(self._dir(r, prev[3], -1), into)
            at = self.point_at(r, prev[3])
            # option A: onto or off Broadway a bend of 25 degrees or more is a turn (the grid rule's 45 never named Broadway's junctions)
            thr = IRREGULAR_TURN_DEG if (prev[1] != cur[1] and (prev[1] in IRREGULAR_STREETS or cur[1] in IRREGULAR_STREETS)) else TURN_DEG
            if abs(turn) >= thr:
                side = "right" if turn > 0 else "left"
                text = f"Turn {side} and cross {spoken(cur[1])}" if cur[0] == "cross" else f"Turn {side} onto {spoken(cur[1])}"
                last = steps[-1]
                if prev[0] == "cross" and last.kind == "turn" and abs(last.along_m - prev[2]) <= FOLD_M and " then " not in last.text:
                    # (text_l1_1: a turn onto a crossing is one manoeuvre; he stops at its far kerb, and the turn
                    # there is part of it, made where he stands: "Turn right and cross Lexington Avenue, then turn
                    # left at the far kerb")
                    last.text += f", then turn {side} at the far kerb"
                steps.append(Step("turn", text, at, round(prev[3], 1), cur[1], node=prev[5]))
            else:
                last = steps[-1]
                if prev[0] == "cross" and last.kind == "turn" and abs(last.along_m - prev[2]) <= FOLD_M and " then " not in last.text:
                    # (and when the way goes straight on there, he is told so, since he stops at the far kerb)
                    last.text += ", then walk on at the far kerb"
                if cur[0] == "cross":
                    steps.append(Step("cross", f"Cross {spoken(cur[1])}", at, round(prev[3], 1), cur[1], node=prev[5]))
        steps.append(Step("arrive", "Arrive", list(r.pts[-1]), round(r.metres, 1)))
        steps.sort(key=lambda s: (s.along_m, {"start": 0, "cross": 1, "turn": 2, "arrive": 3}[s.kind]))
        return steps

    def _dir(self, r: Route, m: float, way: int) -> float:
        """The route's heading just after (way 1) or just before (way -1) the point m metres along it."""
        p, q = (self.point_at(r, m), self.point_at(r, m + DIR_M)) if way > 0 else (self.point_at(r, m - DIR_M), self.point_at(r, m))
        return bearing(p, q) if math.dist(p, q) > 0.1 else 0.0

    # ------------------------------------------------------------------ along a route
    @staticmethod
    def point_at(r: Route, m: float) -> list:
        m = max(0.0, min(r.metres, m))
        for k in range(1, len(r.cum)):
            if r.cum[k] >= m:
                seg = r.cum[k] - r.cum[k - 1]
                t = 0.0 if seg <= 0 else (m - r.cum[k - 1]) / seg
                return [round(r.pts[k - 1][0] + t * (r.pts[k][0] - r.pts[k - 1][0]), 2),
                        round(r.pts[k - 1][1] + t * (r.pts[k][1] - r.pts[k - 1][1]), 2)]
        return list(r.pts[-1])

    @classmethod
    def heading_at(cls, r: Route, m: float, span: float = 4.0) -> float:
        p, q = cls.point_at(r, m - span), cls.point_at(r, m + span)
        return bearing(p, q) if math.dist(p, q) > 0.1 else 0.0

    # ------------------------------------------------------------------ the options
    def options(self, a: tuple, b: tuple) -> list[Route]:
        """Two or three routes that differ (see the module's docstring), the fastest first."""
        fast = self.route(a, b, "fastest", name="the fastest way")
        if fast is None:
            return []
        out = [fast]
        # along a named way: the avenue or crosstown street that takes the route furthest from the fastest one
        names = sorted({e.street for e in self.edges if e.kind == "pave" and e.street and self._near_box(e, a, b)})
        best = None
        for nm in names:
            r = self.route(a, b, "along", cost=self._along(nm), name=f"along {spoken(nm)}", via=nm)
            if r is None or r.metres > ALONG_MAX * fast.metres:
                continue
            on = sum(m for s_, m in r.streets if s_ == nm)
            if on < ALONG_SHARE * r.metres:
                continue
            share = self.shared(r, fast)
            key = (round(share, 3), not self._major(nm), r.metres, nm)
            if best is None or key < best[0]:
                best = (key, r)
        if best is not None and best[0][0] <= SAME_SHARE:
            out.append(best[1])
        quiet = self.route(a, b, "quiet", cost=self._quiet, name="the quiet way")
        if quiet is not None and quiet.busy < fast.busy and all(self.shared(quiet, o) <= SAME_SHARE for o in out):
            out.append(quiet)
        return out

    @staticmethod
    def _along(nm: str) -> Callable[[Edge], float]:
        return lambda e: e.length * (ALONG_DISCOUNT if e.kind == "pave" and e.street == nm else 1.0)

    @staticmethod
    def _quiet(e: Edge) -> float:
        return e.length + (BUSY_PENALTY_M if e.kind in ("cross", "zebra") and e.lanes >= BUSY_LANES else 0.0)

    def again(self, r: Route, a: tuple, b: tuple) -> Optional[Route]:
        """The same kind of route from a new start (a pick made a little later, or the way found again after he left
 it): the fastest again, along the same named street, or the quiet way; never another street."""
        if r.option == "along" and r.via:
            return self.route(a, b, "along", cost=self._along(r.via), name=r.name, via=r.via)
        if r.option == "quiet":
            return self.route(a, b, "quiet", cost=self._quiet, name=r.name)
        return self.route(a, b, r.option, name=r.name)

    @staticmethod
    def _major(name: str) -> bool:
        return name.endswith(" Ave") or name in ("E 42nd St", "W 42nd St", "E 57th St", "W 57th St", "W 34th St", "E 34th St",
                                                   "E 23rd St", "W 23rd St", "E 14th St", "W 14th St", "Broadway")

    def _near_box(self, e: Edge, a: tuple, b: tuple, grow: float = 150.0) -> bool:
        x0, x1 = min(a[0], b[0]) - grow, max(a[0], b[0]) + grow
        z0, z1 = min(a[1], b[1]) - grow, max(a[1], b[1]) + grow
        return any(x0 <= p[0] <= x1 and z0 <= p[1] <= z1 for p in e.pts[:: max(1, len(e.pts) // 3)])

    def shared(self, r: Route, other: Route) -> float:
        """The share of ``r``'s metres on edges ``other`` also walks."""
        mine = set(r.edges)
        both = sum(self.edges[i].length for i in mine & set(other.edges))
        return both / max(1e-9, sum(self.edges[i].length for i in mine))


@dataclass
class Progress:
    """Where the walker is along a route, kept moving forward (a projection never jumps back more than a few metres)."""
    route: Route
    along_m: float = 0.0
    off_m: float = 0.0

    def update(self, x: float, z: float, heading: Optional[float] = None) -> dict:
        r, cands = self.route, []   # merge
        lo = max(0.0, self.along_m - BACK_M)
        for k in range(1, len(r.pts)):
            if r.cum[k] < lo:
                continue
            t, q, d = _proj((x, z), r.pts[k - 1], r.pts[k])
            m = r.cum[k - 1] + t * (r.cum[k] - r.cum[k - 1])
            # (SPEECH-379, standard map-matching: score a segment by distance AND how well its direction agrees with
            #  his heading. Just past a 90 deg turn the pre-turn segment is still nearest by distance, so distance alone
            #  sticks his progress at the corner; the heading term moves it onto the segment he is actually walking.)
            score = d
            if heading is not None and r.cum[k] - r.cum[k - 1] > 1.0:
                score += HEADING_PENALTY_M * abs(turn_between(heading, bearing(r.pts[k - 1], r.pts[k]))) / 180.0
            cands.append((score, d, m))   # merge: the heading chooses only among near segments (the original Midtown world)
            if r.cum[k - 1] > self.along_m + AHEAD_M:
                break
        best = None   # merge: the best score among the segments within HEADING_SLACK_M of the nearest (the original Midtown world)
        if cands:
            near = min(c[1] for c in cands) + HEADING_SLACK_M
            for c in cands:
                if c[1] <= near and (best is None or c[0] < best[0] - 1e-9):
                    best = c
        if best is not None:
            _, self.off_m, m = best
            if m >= self.along_m - FORWARD_M and self.off_m < ON_LINE_M:
                self.along_m = max(self.along_m, m)
        return self.status()

    def next_step(self, kinds: tuple = ("turn", "cross", "arrive"), behind: float = 1.0) -> Optional[Step]:
        """The next step of these kinds; one passed by less than ``behind`` metres is still the next (a turn is the
 next until he is past its turning point by the bracket: the project's walk mode, src/nav/walking.py)."""
        for s in self.route.steps:
            if s.kind in kinds and s.along_m > self.along_m - behind:
                return s
        return self.route.steps[-1] if "arrive" in kinds else None

    def status(self) -> dict:
        nxt, turn = self.next_step(behind=-1.0), self.next_step(("turn",), behind=TURN_BEHIND_M)
        if turn is not None and nxt is not None and turn.along_m < nxt.along_m:
            # (text_l1_1: past a turn's point by less than the bracket, the next step was already the one after it,
            # "next, turn left onto Lexington Avenue in 17 m, then turn right ... in -0.2 m": the turn not yet made comes first)
            nxt = turn
        left = max(0.0, self.route.metres - self.along_m)
        return {"route": self.route.option, "along_m": round(self.along_m, 1), "off_route_m": round(self.off_m, 1),
                "remaining_m": round(left), "remaining_min": round(left / PACE / 60.0, 1),
                "next": nxt.text if nxt else None, "next_in_m": round(max(0.0, nxt.along_m - self.along_m)) if nxt else None,
                "next_street": nxt.street if nxt else None, "next_at_m": nxt.along_m if nxt else None,
                # the next turn, whatever comes before it (a crossing): a phone calls a turn from further off
                "turn": turn.text if turn else None, "turn_in_m": round(turn.along_m - self.along_m, 1) if turn else None,
                "turn_street": turn.street if turn else None, "turn_at_m": turn.along_m if turn else None,
                "turn_node": turn.node if turn else None}
