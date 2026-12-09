# the real Midtown's walk graph for the moving crowd: a line along each pavement, joined round the corners, across the real crossings and to the building doors and bus shelters
"""``build_walknet(M, fits, cells, network)`` lays the graph the moving crowd walks (``web/src/real/crowd.js`` reads
``walknet.json``), from the frozen map's street centrelines and the walk network's raster (``build_walk``), so a
person walks where the map has pavement:

| piece | how |
|---|---|
| pavement lines | along each side of every street piece, a line down the middle of the pavement there: every 3 m the raster is probed out from the drawn kerb (``paint.fit_streets``) for the pavement (or plaza) beside it, and the line runs half way across it (no more than 2.5 m in, so a plaza's people keep near the street), its half width kept for each point; a line breaks where there is no pavement (a building to the kerb, a crossing, a driveway). (N26) Where the pavement beyond the kerb is too narrow for a line and the roadbed inside the kerb is a car-free plaza (Broadway beside Greeley Square), the line runs down the middle of the plaza from the kerb's side of the street to the pavement's far edge |
| corners | the ends of two lines within 14 m of each other with pavement all the way between them are joined (round a corner, along a street from piece to piece) |
| crossings | every zebra of the road network (its slot, so the crossing knows its signal and the traffic knows who is on it) is crossed from the pavement line nearest each of its two ends, along its longest axis; the parts of one crossing over a median (zebras end to end, in line) are one crossing, from pavement to pavement, with each part's slot and span |
| mapped crossings | (N26) every other crossing the map has (an OSM crossing no zebra claims: over a street the map has no centreline for, as W 32nd Street on the seam of two area polygons, or a second crossing on a link that claims only its nearest) is crossed the same way; it has no slot of its own; ``light`` names the zebra whose walk signal it keeps when the link under it claims one, and ``across`` the road it crosses |
| islands | (N26) a crossing's end with no pavement line in reach that lands on a traffic island (a piece of ground, pavement, plaza, park or median, of at most ``ISLAND_MAX_M2``, enclosing nothing larger than ``ISLAND_HOLE_M2`` and bordered by road for ``ISLAND_ROAD_SHARE`` of its edge: not a block's pavement) ends there; the island's ways join its middle (the ground nearest its centre, on pavement where it has some) to each crossing end on it and to the nearest point of each pavement line on it, along its ground (the shortest way over its cells, kept off its edges; no longer than ``ISLAND_WAY_M``, and over a bare median no more than ``REFUGE_M``, the refuge between two crossings: a median is not a way to walk along), so Columbus Circle's island and its monument, and the refuges between its crossings, are walked |
| doors | each building with a wall of 6 m or more facing a pavement line within 6 m gets a door at that wall's middle (the map has no entrances; the task doors are the map's own), joined to the line; people go in and come out there |
| shelters | each bus shelter is joined to the pavement line by its kerb; people wait there and board the buses that stop at it |
| parks | (N26) each park of ``PARK_MIN_M2`` or more has a place on the pavement line within ``PARK_REACH_M`` of it, the line's point nearest its middle (a node, as a shelter's), so a walk can end beside it (Greeley Square) |

(N26) The mapped crossings, the crossings that end on an island and the islands' ways are the walker's: they carry
``crowd: false``, and the moving crowd, which steps onto a crossing only on its own walk signal, keeps off them.

There are no subway stairs: the map leaves the MTA's subway entrances out (their terms are not checked). Plan metres,
x east, z south."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
import shapely
from shapely.geometry import Point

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
SHELTER_REACH_M = 9.0
PARK_MIN_M2 = 300.0  # N26: a park this large or larger is a place to walk to
PARK_REACH_M = 8.0   # N26: from the pavement line point within this of it, nearest its middle
PAVE = ("pavement", "plaza", "pedestrian_plaza")
GROUND = ("pavement", "plaza", "pedestrian_plaza", "park", "median")  # N26: what an island is made of
MAPPED_MIN_M = 3.0   # N26: a mapped crossing shorter than this along its axis is a sliver, not a crossing
ACROSS_REACH_M = 100.0  # N26: a mapped crossing with no link under it crosses the nearest street within this running across it
ISLAND_LAND_M = 4.0  # N26: a crossing's end lands on the first ground this far beyond its kerb end
ISLAND_MAX_M2 = 8000.0  # N26: an island is a piece of ground no larger than this
ISLAND_HOLE_M2 = 300.0  # N26: and encloses nothing larger than this (a block's ring of pavement, round its buildings, is not one)
ISLAND_ROAD_SHARE = 0.75  # N26: and is bordered by road for at least this share of its edge (a pavement by buildings is not one)
ISLAND_CLEAR_M = 1.0  # N26: an island's ways keep this far off its edges where they can
ISLAND_WAY_M = 60.0  # N26: an island's way is no longer than this
REFUGE_M = 8.0       # N26: and runs no more than this over a bare median (a refuge between crossings, not a way along it)


class Raster:
    """The walk network's cells: what lies at a point, vectorised."""

    def __init__(self, grid: np.ndarray, walk: dict, under: np.ndarray | None = None):
        self.g, self.w = grid, walk
        self.x0, self.z0, self.cell = walk["x0"], walk["z0"], float(walk["cell"])
        self.pave = np.array([walk["codes"][k] for k in PAVE], dtype=np.uint8)
        self.cross = walk["codes"]["crosswalk"]
        self.park = walk["codes"]["park"]
        self.carfree = walk["codes"]["pedestrian_plaza"]
        self.road = walk["codes"]["road"]
        self.median = walk["codes"]["median"]
        # N26: ground, the walkable cells that are not road: pavement, plaza, park, median, and a crossing's cells over
        # them (what lay there before the crossings were drawn, build_walk's ``under``)
        gc = np.array([walk["codes"][k] for k in GROUND], dtype=np.uint8)
        self.ground_mask = np.isin(grid, gc)
        if under is not None:
            self.ground_mask |= (grid == self.cross) & np.isin(under, gc)

    def ij(self, x: float, z: float) -> tuple[int, int]:
        return int((x - self.x0) / self.cell), int((z - self.z0) / self.cell)

    def xz(self, i: int, k: int) -> tuple[float, float]:
        return self.x0 + (i + 0.5) * self.cell, self.z0 + (k + 0.5) * self.cell

    def on_ground(self, xs, zs) -> np.ndarray:
        i = ((np.asarray(xs) - self.x0) / self.cell).astype(int)
        k = ((np.asarray(zs) - self.z0) / self.cell).astype(int)
        ok = (i >= 0) & (k >= 0) & (i < self.g.shape[1]) & (k < self.g.shape[0])
        out = np.zeros(i.shape, dtype=bool)
        out[ok] = self.ground_mask[k[ok], i[ok]]
        return out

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
            ok[on] &= (o == own) | (o == 0) | (o == -1)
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


def ground_parts(mask: np.ndarray) -> tuple[np.ndarray, list[int]]:
    """N26: the connected pieces of a mask (cells touching at a side or a corner): a label for each cell (0 none, else
 the piece's number) and each piece's cell count, by its runs along the rows joined to the overlapping runs of the
 row before."""
    H, W = mask.shape
    parent: list[int] = [0]
    runs_of = []  # per row: (starts, ends, labels)
    prev = (np.zeros(0, int), np.zeros(0, int), [])

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for k in range(H):
        d = np.diff(np.concatenate(([0], mask[k].view(np.uint8).astype(np.int8), [0])))
        st, en = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
        labs = []
        ps, pe, pl = prev
        j = 0
        for a, b in zip(st.tolist(), en.tolist()):
            lab = 0
            while j < len(ps) and pe[j] < a:  # (runs before this one, not touching it even at a corner)
                j += 1
            m = j
            while m < len(ps) and ps[m] <= b:  # (touching: overlapping or meeting at a corner)
                r = find(pl[m])
                if lab == 0:
                    lab = r
                elif r != lab:
                    parent[max(r, lab)] = min(r, lab)
                    lab = min(r, lab)
                m += 1
            if lab == 0:
                lab = len(parent)
                parent.append(lab)
            labs.append(lab)
        runs_of.append((st, en, labs))
        prev = (st, en, labs)
    roots = [find(a) for a in range(len(parent))]
    renum = {r: n for n, r in enumerate(sorted(set(roots)))}
    label = np.zeros((H, W), dtype=np.int32)
    sizes = [0] * len(renum)
    for k, (st, en, labs) in enumerate(runs_of):
        for a, b, lab in zip(st.tolist(), en.tolist(), labs):
            n = renum[roots[lab]]
            label[k, a:b] = n
            sizes[n] += b - a
    return label, sizes


def ground_way(R: Raster, inside: np.ndarray, i0: int, k0: int, src: tuple[int, int], dsts: list[tuple[int, int]]) -> list:
    """N26: the shortest ways over an island's cells (``inside``, a window of the raster from cell (i0, k0)) from one
 cell to each of others, kept off the island's edges (a cell within ``ISLAND_CLEAR_M`` of one costs three times as
 much, a park's twice: the paved ways first), each simplified to the fewest points whose straight ways stay on it."""
    import heapq
    h, w = inside.shape
    r = max(1, int(round(ISLAND_CLEAR_M / R.cell)))
    inner = inside.copy()
    for di in range(-r, r + 1):
        for dk in range(-r, r + 1):
            sh = np.zeros_like(inside)
            sh[max(0, dk):h + min(0, dk), max(0, di):w + min(0, di)] = inside[max(0, -dk):h + min(0, -dk), max(0, -di):w + min(0, -di)]
            inner &= sh
    park = R.g[k0:k0 + h, i0:i0 + w] == R.park
    cost = np.where(inner, 1.0, 3.0) * np.where(park, 2.0, 1.0)
    dist = np.full(inside.shape, np.inf)
    back = np.full(inside.shape + (2,), -1, dtype=np.int32)
    si, sk = src[0] - i0, src[1] - k0
    dist[sk, si] = 0.0
    heap = [(0.0, si, sk)]
    steps = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0), (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142)]
    while heap:
        d, i, k = heapq.heappop(heap)
        if d > dist[k, i]:
            continue
        for di, dk, L in steps:
            ii, kk = i + di, k + dk
            if 0 <= ii < w and 0 <= kk < h and inside[kk, ii]:
                nd = d + L * 0.5 * (cost[k, i] + cost[kk, ii])
                if nd < dist[kk, ii] - 1e-9:
                    dist[kk, ii] = nd
                    back[kk, ii] = (i, k)
                    heapq.heappush(heap, (nd, ii, kk))

    def straight(a, b, on) -> bool:
        n = max(2, int(math.dist(a, b) / 0.25) + 1)
        t = np.linspace(0, 1, n)
        for off in (-0.4, 0.0, 0.4):  # (the way and a body's width either side of it)
            dx, dz = b[0] - a[0], b[1] - a[1]
            L = math.hypot(dx, dz) or 1.0
            ox, oz = -dz / L * off, dx / L * off
            ii = ((a[0] + ox + dx * t - R.x0) / R.cell).astype(int) - i0
            kk = ((a[1] + oz + dz * t - R.z0) / R.cell).astype(int) - k0
            ok = (ii >= 0) & (kk >= 0) & (ii < w) & (kk < h)
            if not ok.all() or not on[kk, ii].all():
                return False
        return True
    out = []
    for dst in dsts:
        di, dk = dst[0] - i0, dst[1] - k0
        if not np.isfinite(dist[dk, di]):
            out.append(None)
            continue
        cells = [(di, dk)]
        while cells[-1] != (si, sk):
            i, k = back[cells[-1][1], cells[-1][0]]
            cells.append((int(i), int(k)))
        pts = [R.xz(i + i0, k + k0) for i, k in reversed(cells)]
        # (pulled straight over the cells it keeps to: off a park's lawn when the way found kept off it)
        on = inside if any(park[k, i] for i, k in cells) else inside & ~park
        keep = [pts[0]]
        a = 0
        while a < len(pts) - 1:
            b = len(pts) - 1
            while b > a + 1 and not straight(pts[a], pts[b], on):
                b -= 1
            keep.append(pts[b])
            a = b
        out.append([[round(x, 2), round(z, 2)] for x, z in keep])
    return out


def islands(R: Raster, lines: list, crossings: list, node) -> tuple[list, list]:
    """N26: the crossings' ends that land on ground with no pavement line in reach (``("I", [x, z])``) are kept where the
 ground is an island (no larger than ``ISLAND_MAX_M2``, enclosing nothing larger than ``ISLAND_HOLE_M2``, with two
 crossings or a crossing and a pavement line on it): each becomes a node, joined to the island's middle by a way over its ground, as is the nearest point of each
 pavement line on it. Other crossings with such an end are dropped, as before N26. Returns the islands' middle nodes
 and their ways ({hub, to: ("N", node) or ("L", line, point), pts, hw})."""
    want = [(ci, si) for ci, c in enumerate(crossings) for si, e in enumerate(c["ends"]) if e[0] == "I"]
    if not want:
        return [], []
    label, sizes = ground_parts(R.ground_mask)
    H, W = label.shape

    def lab_at(x: float, z: float) -> int:
        i, k = R.ij(x, z)
        return int(label[k, i]) if 0 <= k < H and 0 <= i < W else 0
    by = defaultdict(list)
    for ci, si in want:
        by[lab_at(*crossings[ci]["ends"][si][1])].append((ci, si))
    on_lab = defaultdict(list)  # a piece of ground -> the pavement line points on it
    for li, ln in enumerate(lines):
        for j, (x, z) in enumerate(ln["pts"]):
            lab = lab_at(x, z)
            if lab in by:
                on_lab[lab].append((li, j))
    drop, hubs, ways = set(), [], []
    reach = int(200.0 / R.cell)
    for lab in sorted(by):
        ends = by[lab]
        ok = lab > 0 and sizes[lab] * R.cell ** 2 <= ISLAND_MAX_M2
        if ok:
            ci0, si0 = ends[0]
            ic, kc = R.ij(*crossings[ci0]["ends"][si0][1])
            i0, k0 = max(0, ic - reach), max(0, kc - reach)
            win = label[k0:min(H, kc + reach), i0:min(W, ic + reach)] == lab
            kk, ii = np.nonzero(win)
            # (an island lies inside the window: one that reaches its edge is the city's pavement, not an island)
            ok = (len(kk) == sizes[lab] and kk.min() > 0 and ii.min() > 0 and kk.max() < win.shape[0] - 1
                  and ii.max() < win.shape[1] - 1)
        if ok:  # (what it encloses: the holes of its outline)
            boxes = []
            for k in np.unique(kk):
                row = win[k].view(np.uint8).astype(np.int8)
                d = np.diff(np.concatenate(([0], row, [0])))
                boxes += [shapely.box(a, k, b, k + 1) for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1))]
            shape = shapely.union_all(boxes)
            holes = sum(shapely.Polygon(r).area for g in getattr(shape, "geoms", [shape]) for r in g.interiors)
            ok = holes * R.cell ** 2 <= ISLAND_HOLE_M2
        if ok:  # (what borders it: road, a crossing over the road, or else buildings and open ground)
            a0, a1, b0, b1 = kk.min(), kk.max() + 1, ii.min(), ii.max() + 1
            sub = win[max(0, a0 - 1):a1 + 1, max(0, b0 - 1):b1 + 1]
            gk, gi = k0 + max(0, a0 - 1), i0 + max(0, b0 - 1)
            codes = R.g[gk:gk + sub.shape[0], gi:gi + sub.shape[1]]
            road = (codes == R.road) | (codes == R.cross)
            edge_road = edge_land = 0
            for dk, di in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                me = sub[max(0, -dk):sub.shape[0] - max(0, dk), max(0, -di):sub.shape[1] - max(0, di)]
                nb = sub[max(0, dk):sub.shape[0] - max(0, -dk), max(0, di):sub.shape[1] - max(0, -di)]
                rd = road[max(0, dk):sub.shape[0] - max(0, -dk), max(0, di):sub.shape[1] - max(0, -di)]
                edge = me & ~nb
                edge_road += int((edge & rd).sum())
                edge_land += int((edge & ~rd).sum())
            ok = edge_road >= ISLAND_ROAD_SHARE * max(1, edge_road + edge_land)
        if ok:
            ok = len({ci for ci, _ in ends}) + (1 if on_lab[lab] else 0) >= 2
        if not ok:
            drop.update(ci for ci, _ in ends)
            continue
        # the island's own window, a cell round it
        a0, a1, b0, b1 = kk.min() - 1, kk.max() + 2, ii.min() - 1, ii.max() + 2
        inside = win[a0:a1, b0:b1]
        wi0, wk0 = i0 + b0, k0 + a0
        # its middle: the cell nearest its centre, well inside it, on pavement where it has some
        r = max(1, int(round(ISLAND_CLEAR_M / R.cell)))
        inner = inside.copy()
        h, w = inside.shape
        for di in range(-r, r + 1):
            for dk in range(-r, r + 1):
                sh = np.zeros_like(inside)
                sh[max(0, dk):h + min(0, dk), max(0, di):w + min(0, di)] = inside[max(0, -dk):h + min(0, -dk), max(0, -di):w + min(0, -di)]
                inner &= sh
        here = R.g[wk0:wk0 + h, wi0:wi0 + w]
        paved = inner & (here != R.park) & (here != R.median)
        grassed = inner & (here == R.park)
        pick = paved if paved.any() else grassed if grassed.any() else inner if inner.any() else inside
        ck, cii = np.nonzero(inside)
        cz, cx = ck.mean(), cii.mean()
        pk, pi = np.nonzero(pick)
        m = int(np.argmin((pk - cz) ** 2 + (pi - cx) ** 2))
        hub_cell = (int(pi[m]) + wi0, int(pk[m]) + wk0)
        hub = node(*R.xz(*hub_cell))
        hubs.append(hub)

        def cell_on(x: float, z: float) -> tuple[int, int]:
            i, k = R.ij(x, z)
            if 0 <= i - wi0 < w and 0 <= k - wk0 < h and inside[k - wk0, i - wi0]:
                return (i, k)
            n = int(np.argmin((ck + wk0 - k) ** 2 + (cii + wi0 - i) ** 2))
            return (int(cii[n]) + wi0, int(ck[n]) + wk0)
        targets = [("N", ci, si, cell_on(*crossings[ci]["ends"][si][1])) for ci, si in ends]
        hx, hz = R.xz(*hub_cell)
        for li in sorted({li for li, _ in on_lab[lab]}):
            j = min((j for l2, j in on_lab[lab] if l2 == li), key=lambda j: math.dist(lines[li]["pts"][j], (hx, hz)))
            targets.append(("L", li, j, cell_on(*lines[li]["pts"][j])))
        got = ground_way(R, inside, wi0, wk0, hub_cell, [t[3] for t in targets])
        for t, pts in zip(targets, got):
            if pts is not None:  # (no longer than ISLAND_WAY_M, nor more than REFUGE_M over a bare median)
                L = sum(math.dist(pts[q], pts[q + 1]) for q in range(len(pts) - 1))
                bare = 0.0
                for q in range(len(pts) - 1):
                    n = max(2, int(math.dist(pts[q], pts[q + 1]) / 0.25) + 1)
                    tt = np.linspace(0.0, 1.0, n)
                    on = R.codes(pts[q][0] + (pts[q + 1][0] - pts[q][0]) * tt, pts[q][1] + (pts[q + 1][1] - pts[q][1]) * tt) == R.median
                    bare += math.dist(pts[q], pts[q + 1]) * float(on.mean())
                if L > ISLAND_WAY_M or bare > REFUGE_M:
                    pts = None
            if pts is None:
                if t[0] == "N":
                    drop.add(t[1])
                continue
            hw = []
            for x, z in pts:  # (half its clear width there, as a pavement line's)
                clear = ISLAND_CLEAR_M * 3
                for ang in np.arange(0, np.pi, np.pi / 4):
                    d = np.array([math.cos(ang), math.sin(ang)])
                    for sgn in (1, -1):
                        for st in np.arange(0.25, ISLAND_CLEAR_M * 3, 0.25):
                            q = np.array([x, z]) + sgn * d * st
                            i, k = R.ij(*q)
                            if not (0 <= i - wi0 < w and 0 <= k - wk0 < h and inside[k - wk0, i - wi0]):
                                clear = min(clear, st)
                                break
                hw.append(round(max(0.1, min(INTO_M, clear - KERB_CLEAR_M)), 2))
            if t[0] == "N":
                _n, ci, si, _c = t
                end = node(*crossings[ci]["ends"][si][1])
                crossings[ci]["ends"][si] = ("N", end)
                ways.append({"hub": hub, "to": ("N", end), "pts": pts, "hw": hw})
            else:
                ways.append({"hub": hub, "to": ("L", t[1], t[2]), "pts": pts, "hw": hw})
    crossings[:] = [c for ci, c in enumerate(crossings) if ci not in drop]
    ways = [w for w in ways if w["to"][0] == "L" or any(e == w["to"] for c in crossings for e in c["ends"])]
    return hubs, ways


def mapped_crossings(M, network: dict) -> list[dict]:
    """N26: the map's crossings no zebra claims, each as one crossing part (its pieces that touch, as one): the ends of
 its longest axis, and ``light``, the zebra whose walk signal it keeps (the one the link under it claims at its
 nearer end), or None where no link runs under it; and ``across``, the road it crosses (the link's, or the nearest
 street within ``ACROSS_REACH_M`` running across its axis)."""
    from shapely.geometry import LineString
    from .mesh import union
    zebra_rings = defaultdict(list)
    # each zebra's middle and the road it crosses, for a mapped crossing with no zebra on its link
    zebra_mid = [(z["slot"], tuple(np.asarray(z["rings"][0], dtype=float).mean(axis=0)), z.get("across"))
                 for z in network["zebras"] if z]
    for z in network["zebras"]:
        zebra_rings[z.get("id")].append(shapely.geometry.Polygon(z["rings"][0]).buffer(0.05))
    from .network import road_key
    links = [(LineString(L["pts"]), L) for L in network["links"] if len(L["pts"]) >= 2]
    tree = shapely.STRtree([g for g, _ in links])
    streets = [(g, f["properties"]["name"]) for f in M.of("street") if f["properties"].get("name")
               for g in [as_geom(f["geometry"])] if g.geom_type == "LineString" and g.length > 1.0]
    street_tree = shapely.STRtree([g for g, _ in streets])
    out = []
    for f in M.of("area", "crossing"):
        fid = f["properties"].get("id")
        rest = [q for q in polygons(as_geom(f["geometry"]))
                if not any(r.contains(q.representative_point()) for r in zebra_rings.get(fid, ()))]
        groups: list[list] = []  # (the pieces of one crossing that touch, cut apart by an area's edge, are one)
        for q in rest:
            near = [g for g in groups if any(q.distance(o) < 0.5 for o in g)]
            for g in near:
                groups.remove(g)
            groups.append([q] + [o for g in near for o in g])
        for g in groups:
            hull = shapely.convex_hull(union(g))
            if hull.geom_type != "Polygon":
                continue
            ring = np.asarray(hull.exterior.coords)[:-1]
            c = ring.mean(axis=0)
            _u, _s, vt = np.linalg.svd(ring - c)
            ax = vt[0]
            proj = (ring - c) @ ax
            if proj.max() - proj.min() < MAPPED_MIN_M:
                continue
            light, across = None, None
            for k in sorted(int(k) for k in tree.query(hull, predicate="intersects")):
                line, L = links[k]
                across = across or L.get("road")
                sl = L.get("cwOut") if line.project(Point(*c)) < line.length / 2 else L.get("cwIn")
                if sl:
                    light = int(sl)
                    break
            if across is None:  # (no link under it: the nearest street running across its axis, as W 32nd Street)
                mid = Point(*c)
                best = None
                for k in sorted(int(k) for k in street_tree.query(mid.buffer(ACROSS_REACH_M), predicate="intersects")):
                    g, name = streets[k]
                    d = g.distance(mid)
                    q = g.interpolate(g.project(mid))
                    q2 = g.interpolate(min(g.length, g.project(mid) + 1.0))
                    q1 = g.interpolate(max(0.0, g.project(mid) - 1.0))
                    v = np.array([q2.x - q1.x, q2.y - q1.y])
                    if np.hypot(*v) < 1e-6 or abs(float(v @ ax)) / np.hypot(*v) > 0.7 or q is None:
                        continue
                    if best is None or d < best[0]:
                        best = (d, name)
                across = road_key(best[1]) if best else None
            if light is None:
                # no zebra on the link's end under it: the light of the nearest zebra within 15 m across
                # the same road (its junction's signal), so a walker waits for the walk here as at the zebra beside it
                near = [(math.dist(zc, c), sl) for sl, zc, za in zebra_mid if za == across and math.dist(zc, c) < 15.0]
                light = min(near)[1] if near else None
            out.append({"slot": None, "light": light, "across": across, "a": c + ax * proj.min(), "b": c + ax * proj.max(),
                        "ax": ax})
    return out


def pavement_lines(M, fits, R: Raster, piece_ids) -> list[dict]:
    """Each street piece's two pavement lines, as runs of points with their half widths."""
    lines = []
    for f in M.of("street"):
        p = f["properties"]
        sid = piece_ids(p.get("id"))
        line = as_geom(f["geometry"])
        L = line.length
        if L < 8.0:
            continue
        W = float(p.get("width_m") or 9.0)
        fit = fits.get(sid)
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
            if fit is not None:
                kerb = float(np.clip(fit[1](side * W / 2), -W / 2 - 1.0, W / 2 + 1.0))
            steps = np.arange(0.25, REACH_M, PROBE_M)
            offs = kerb + side * steps  # offsets right of the line, outward from the kerb
            px = cs[:, 0][:, None] + nrm[:, 0][:, None] * offs[None, :]
            pz = cs[:, 1][:, None] + nrm[:, 1][:, None] * offs[None, :]
            pave = R.is_pave(px.ravel(), pz.ravel()).reshape(px.shape)
            # N26: and in from the kerb, toward the line: a car-free plaza on the old roadbed
            ins = np.arange(0.25, max(0.3, abs(kerb)), PROBE_M)
            qx = cs[:, 0][:, None] + nrm[:, 0][:, None] * (kerb - side * ins)[None, :]
            qz = cs[:, 1][:, None] + nrm[:, 1][:, None] * (kerb - side * ins)[None, :]
            carfree = (R.codes(qx.ravel(), qz.ravel()) == R.carfree).reshape(qx.shape)
            inpave = R.is_pave(qx.ravel(), qz.ravel()).reshape(qx.shape)
            offs_at, hws = [], []
            for j in range(n):
                row = pave[j]
                first = int(np.argmax(row)) if row.any() else -1
                run = (int(np.argmin(row[first:])) if not row[first:].all() else len(row) - first) if first >= 0 else 0
                depth = run * PROBE_M
                if (first < 0 or steps[first] > 2.5 or depth < MIN_DEPTH_M) and carfree[j, 0]:
                    # N26: no pavement beyond the kerb wide enough for a line, and the roadbed inside it a car-free
                    # plaza (Broadway beside Greeley Square): the line runs down the middle of the plaza there, from
                    # the kerb's side of the line to the far edge of the pavement beyond the kerb
                    inner = (int(np.argmin(inpave[j])) if not inpave[j].all() else len(ins)) * PROBE_M
                    outer = depth if first == 0 else 0.0
                    if inner + outer >= MIN_DEPTH_M:
                        offs_at.append(kerb + side * (outer - inner) / 2)
                        hws.append(round(max(0.1, float(min((inner + outer) / 2, INTO_M) - KERB_CLEAR_M)), 2))
                        continue
                if first < 0 or steps[first] > 2.5:  # no pavement within 2.5 m of the kerb: a building, a crossing
                    offs_at.append(None)
                    hws.append(0.0)
                    continue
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


def build_walknet(M, fits: dict, grid: np.ndarray, walk: dict, network: dict, doors_of_tasks: list, piece_ids,
                  under: np.ndarray | None = None) -> dict:
    """The walk graph as ``walknet.json`` holds it: nodes, edges (pavement, corner, crossing, door, shelter), doors,
 shelters, and its counts. ``under`` (N26): the walk raster's cells before the crossings were drawn on it."""
    R = Raster(grid, walk, under)
    R.own_crossings(network["zebras"])
    lines = pavement_lines(M, fits, R, piece_ids)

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

    def chain(parts: list) -> list[list[dict]]:
        """The parts of one crossing over a median: parallel, an end of each within 4 m of an end of the other (found
 through 4 m buckets of their ends), in the order of their first part. (N26: a mapped crossing's part is chained
 only over the road, never across ground between them: two crossings either side of an island each land on it.)"""
        chain_of = list(range(len(parts)))

        def root(i):
            while chain_of[i] != i:
                chain_of[i] = chain_of[chain_of[i]]
                i = chain_of[i]
            return i
        end_bucket = defaultdict(set)
        for i, p in enumerate(parts):
            for e in (p["a"], p["b"]):
                end_bucket[(int(e[0] // 4.0), int(e[1] // 4.0))].add(i)
        for i, p in enumerate(parts):
            near = set()
            for e in (p["a"], p["b"]):
                bx, bz = int(e[0] // 4.0), int(e[1] // 4.0)
                for dx in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        near |= end_bucket.get((bx + dx, bz + dz), set())
            for j in sorted(near):
                if j <= i:
                    continue
                q = parts[j]
                if abs(float(p["ax"] @ q["ax"])) < 0.8:
                    continue
                d, e, f = min((math.dist(e, f), e, f) for e in (p["a"], p["b"]) for f in (q["a"], q["b"]))
                if d < 4.0:
                    if (p["slot"] is None or q["slot"] is None) and R.on_ground([(e[0] + f[0]) / 2], [(e[1] + f[1]) / 2])[0]:
                        continue
                    chain_of[root(j)] = root(i)
        chains = defaultdict(list)
        for i in range(len(parts)):
            chains[root(i)].append(parts[i])
        return list(chains.values())

    def land(k, out):
        """N26: where a crossing's end with no pavement line in reach lands on ground (a median, an island), the way
 from its kerb end over crossing or ground cells only; None over the road."""
        for t in np.arange(0.0, ISLAND_LAND_M + 1e-9, 0.25):
            q = k + out * t
            if R.on_ground([q[0]], [q[1]])[0]:
                q2 = q + out * 0.5
                q = q2 if R.on_ground([q2[0]], [q2[1]])[0] else q
                n = max(2, int(t / 0.2) + 2)
                tt = np.linspace(0.0, 1.0, n)
                xs, zs = k[0] + (q[0] - k[0]) * tt, k[1] + (q[1] - k[1]) * tt
                ok = (R.codes(xs, zs) == R.cross) | R.on_ground(xs, zs)
                return [round(float(q[0]), 2), round(float(q[1]), 2)] if ok.all() else None
        return None

    def crossing_of(members: list[dict]) -> dict | None:
        ax = members[0]["ax"]
        pts = np.array([e for m in members for e in (m["a"], m["b"])])
        proj = pts @ ax
        a, b = pts[int(np.argmin(proj))] - ax * 1.0, pts[int(np.argmax(proj))] + ax * 1.0
        # each end joins the nearest line point from which the way to its kerb end passes over no other crossing
        own = members[0]["slot"] if len(members) == 1 else None
        # each end joins a line point on its own side of the crossing (before, the far end could take the
        # near end's point, and the crossing was dropped as "both ends on one line")
        mid = (a + b) / 2

        def mine(q, k) -> bool:
            return float((np.asarray(q, dtype=float) - mid) @ (k - mid)) > 0
        ends = [attach(k[0], k[1], CROSS_END_M, lambda q, k=k: mine(q, k) and R.clear(q, list(k), allow_cross=True, own=own, band=CROSS_BAND_M))
                for k in (a, b)]
        # at a tight corner the way from the pavement line to this crossing's kerb end runs over the
        # corner of the crossing beside it (the two grown crossings overlap there): an end that finds no line over its
        # own crossing's cells alone may reach one over any crossing's cells. 29 of the task zone's 108 zebras had no
        # walk crossing without it and the next rule (every corner of Madison Avenue and 47th Street among them)
        relaxed = [False, False]
        for i, k in enumerate((a, b)):
            if ends[i] is None and own is not None:
                ends[i] = attach(k[0], k[1], CROSS_END_M, lambda q, k=k: mine(q, k) and R.clear(q, list(k), allow_cross=True, band=CROSS_BAND_M))
                relaxed[i] = ends[i] is not None
        # N26: an end with no line in reach may land on an island (kept below if it is one)
        ends = [("L",) + e if e is not None else (("I", land(k, out)) if land(k, out) else None)
                for e, k, out in zip(ends, (a, b), (-ax, ax))]
        # both ends on one line is a crossing only when they are apart along it (a line that runs on round
        # a car-free corner or a plaza reaches both kerbs; before, such a crossing was dropped)
        same = ends[0] and ends[1] and ends[0][0] == "L" and ends[1][0] == "L" and ends[0][1] == ends[1][1] \
            and abs(ends[0][2] - ends[1][2]) < 2
        if None in ends or same:
            for m in members:  # why a zebra is not walked, for the index's counts
                if m["slot"] is not None:
                    near = [near_points(k[0], k[1], 30.0)[:1] for k in (a, b)]
                    why[m["slot"]] = ("no pavement line in reach of an end" if None in ends else "both ends on one line") + (
                        f" (nearest line points {[round(q[0][0], 1) if q else None for q in near]} m; ends "
                        f"{[e[0] if e else None for e in ends]}; kerbs {[[round(float(v), 1) for v in k] for k in (a, b)]})")
            return None
        # the parts in the order walked from end a, each with how far along the crossing it starts and ends
        along = sorted(((float((m["a"] - a) @ ax), float((m["b"] - a) @ ax), m["slot"]) for m in members), key=lambda t: t[:2])
        c = {"slots": [sl for _p, _q, sl in along if sl is not None],
             "spans": [[round(p, 2), round(q, 2)] for p, q, sl in along if sl is not None],
             "ends": ends, "kerbs": [a.tolist(), b.tolist()], "relaxed": relaxed}
        if not c["slots"]:
            c["light"] = next((m["light"] for m in members if m.get("light")), None)
            c["across"] = next((m["across"] for m in members if m.get("across")), None)
        return c

    crossings, failed, walked = [], [], []
    why: dict = {}  # zebra slot -> why it is not walked
    for members in chain(parts):
        c = crossing_of(members)
        (crossings.append(c), walked.extend(members)) if c else failed.extend(members)
    # N26: then the map's other crossings (no zebra of their own: no slot, the light of the zebra their link claims),
    # chained with each other and with the zebras not walked above; none in line with a zebra already walked
    def beside(p: dict, q: dict) -> bool:
        if abs(float(p["ax"] @ q["ax"])) < 0.8:
            return False
        if min(math.dist(e, f) for e in (p["a"], p["b"]) for f in (q["a"], q["b"])) < 4.0:
            return True
        return shapely.geometry.LineString([p["a"], p["b"]]).distance(shapely.geometry.LineString([q["a"], q["b"]])) < 2.0
    by_cell = defaultdict(list)
    for q in walked:
        for e in (q["a"], q["b"], (q["a"] + q["b"]) / 2):
            by_cell[(int(e[0] // 20.0), int(e[1] // 20.0))].append(q)
    mapped = []
    for p in mapped_crossings(M, network):
        c0 = (p["a"] + p["b"]) / 2
        near = [q for dx in (-1, 0, 1) for dz in (-1, 0, 1)
                for q in by_cell.get((int(c0[0] // 20.0) + dx, int(c0[1] // 20.0) + dz), ())]
        if not any(beside(p, q) for q in near):
            mapped.append(p)
    for members in chain(failed + mapped):
        if all(m["slot"] is not None for m in members):
            continue  # (zebras alone, walked or not above as they were)
        c = crossing_of(members)
        if c:
            crossings.append(c)

    # ---- N26: islands: the ground a crossing's end lands on with no pavement line in reach --------------------------
    _hubs, island_ways = islands(R, lines, crossings, node)
    for c in crossings:
        for e in c["ends"]:
            if e[0] == "L":
                splits[e[1]].add(e[2])
    for w in island_ways:
        if w["to"][0] == "L":
            splits[w["to"][1]].add(w["to"][2])

    # ---- doors: a wall facing a pavement line, and the map's task doors ------------------------------------------------
    doors = []
    for f in M.of("footprint"):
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
    for d in doors_of_tasks:
        x, z = d["at"][0] + d["normal"][0] * 1.2, d["at"][1] + d["normal"][1] * 1.2
        hit = attach(x, z, 15.0)
        if hit:
            doors.append({"x": round(x, 2), "z": round(z, 2), "line": hit, "building": d.get("building"),
                          "task": d.get("place_id"), "size": 4000})
            splits[hit[0]].add(hit[1])

    # ---- shelters: by the kerb ---------------------------------------------------------------------------------------
    shelters = []
    for f in M.of("marker", "bus_shelter"):
        x, z = f["geometry"]["coordinates"]
        hit = attach(x, z, SHELTER_REACH_M)
        if hit:
            shelters.append({"id": f["properties"].get("id"), "x": x, "z": z, "line": hit})
            splits[hit[0]].add(hit[1])

    # ---- N26: parks: the point of a pavement line beside each park nearest its middle, a place to walk to -------------
    parks = []
    for f in M.of("area", "park"):
        g = as_geom(f["geometry"])
        if g.area < PARK_MIN_M2:
            continue
        mid = g.centroid if g.contains(g.centroid) else g.representative_point()
        best = None
        for _d, li, j in near_points(mid.x, mid.y, math.sqrt(g.area) + PARK_REACH_M):
            q = lines[li]["pts"][j]
            if g.distance(Point(q)) <= PARK_REACH_M:
                best = (li, j)
                break
        if best:
            parks.append({"name": f["properties"].get("name"), "line": best, "x": lines[best[0]]["pts"][best[1]][0],
                          "z": lines[best[0]]["pts"][best[1]][1], "size": round(g.area)})
            splits[best[0]].add(best[1])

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
    def end_node(e) -> int:
        return point_of[(e[1], e[2])] if e[0] == "L" else e[1]
    for c in crossings:
        a, b = end_node(c["ends"][0]), end_node(c["ends"][1])
        # from the pavement line to the crossing's kerb end, over it, and on to the line on the far side (N26: or
        # from the island it lands on, the way checked as it landed)
        ka, kb = [round(v, 2) for v in c["kerbs"][0]], [round(v, 2) for v in c["kerbs"][1]]
        own = c["slots"][0] if len(c["slots"]) == 1 else None
        rel = c.get("relaxed") or [False, False]

        def walkable_way(o0, o1, o2) -> bool:
            return bool((c["ends"][0][0] != "L" or R.clear(nodes[a], ka, allow_cross=True, own=o0, band=CROSS_BAND_M))
                        and R.clear(ka, kb, allow_cross=True, own=o1)
                        and (c["ends"][1][0] != "L" or R.clear(kb, nodes[b], allow_cross=True, own=o2, band=CROSS_BAND_M)))
        # over its own crossing's cells; else (a tight corner, crossings overlapping) over any crossing's
        if (walkable_way(None if rel[0] else own, None if any(rel) else own, None if rel[1] else own)
                or (own is not None and walkable_way(None, None, None))):
            # the spans measured from the first kerb end, the walk from the line's point
            lead = math.dist(nodes[a], ka)
            edges.append({"a": a, "b": b, "kind": "cross", "slots": c["slots"],
                          "spans": [[round(p + lead, 2), round(q + lead, 2)] for p, q in c["spans"]],
                          "pts": [nodes[a], ka, kb, nodes[b]], "hw": [1.0, 1.2, 1.2, 1.0],
                          **({"light": c["light"]} if c.get("light") else {}),
                          **({"across": c["across"]} if c.get("across") else {}),
                          # (N26: the walker's, not the crowd's: the crowd steps onto a crossing only on its own walk
                          # signal, and keeps off the islands; web/src/real/crowd.js)
                          **({"crowd": False} if not c["slots"] or "N" in (c["ends"][0][0], c["ends"][1][0]) else {})})
        else:
            for sl in c["slots"]:
                why[sl] = "the way from the pavement line to the kerb, or across, is not clear"
    # N26: an island's ways, from its middle to each crossing end and pavement line on it
    for w in island_ways:
        b = end_node(w["to"])
        pts = [list(nodes[w["hub"]])] + w["pts"][1:-1] + [list(nodes[b])]
        edges.append({"a": w["hub"], "b": b, "kind": "pave", "pts": pts, "hw": w["hw"], "street": None, "island": True, "crowd": False})
    door_list = []
    for d in doors:
        n = node(d["x"], d["z"])
        a = point_of[tuple(d["line"])]
        edges.append({"a": a, "b": n, "kind": "door", "pts": [nodes[a], nodes[n]], "hw": [0.5, 0.5]})
        door_list.append({"node": n, "x": d["x"], "z": d["z"], "building": d["building"], "size": d["size"],
                          **({"task": d["task"]} if d.get("task") else {})})
    shelter_list = []
    for sh in shelters:
        a = point_of[tuple(sh["line"])]
        shelter_list.append({"id": sh["id"], "node": a, "x": round(sh["x"], 2), "z": round(sh["z"], 2)})
    park_list = [{"name": pk["name"], "node": point_of[tuple(pk["line"])], "x": pk["x"], "z": pk["z"], "size": pk["size"]}
                 for pk in parks]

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
    park_list = [dict(s, node=renum[s["node"]]) for s in park_list if s["node"] in renum]
    counts = {"nodes": len(out_nodes), "edges": len(kept), "lines": len(lines),
              "pavement_m": round(sum(e["len"] for e in kept if e["kind"] == "pave")),
              "crossings": sum(e["kind"] == "cross" for e in kept), "corners": sum(e["kind"] == "corner" for e in kept),
              "doors": len(door_list), "shelters": len(shelter_list), "parts": len(keep),
              "crossings_mapped": sum(e["kind"] == "cross" and not e["slots"] for e in kept),
              "island_ways": sum(bool(e.get("island")) for e in kept),
              "zebras_crossed": len({sl for e in kept if e["kind"] == "cross" for sl in e["slots"]}), "zebras": len(network["zebras"])}
    counts["parks"] = len(park_list)
    # every zebra no crossing walks, with why (a zebra walked as part of a longer crossing is walked)
    walked_slots = {sl for e in kept if e["kind"] == "cross" for sl in e["slots"]}
    counts["unwalked_zebras"] = [{"slot": z["slot"], "why": why.get(z["slot"], "dropped with a piece under 300 m")}
                                 for z in network["zebras"] if z["slot"] not in walked_slots]
    return {"nodes": out_nodes, "edges": kept, "doors": door_list, "shelters": shelter_list, "parks": park_list,
            "counts": counts}
