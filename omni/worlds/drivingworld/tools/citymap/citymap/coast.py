# the sea as polygons, from OSM's coastline clipped to a box (land on the left of each coastline way)
"""OSM draws the coastline as ways with the land on their left and the water on their right. Joined end to end
(by node id) and clipped to a box, each piece of coast runs from one edge of the box to another; walking from a
piece's exit clockwise round the box's edge to the next piece's entry, again and again, closes the water's outline.
Closed rings of coast inside the box are islands, holes in the water. Plan metres, x east, z south (so clockwise in
the usual map sense, north up, is the direction the walk takes).

The box walk is copied from California World's src/californiaworld/water.py, where it was written for
the Bay Bridge map; joining is by node id here.
"""
from __future__ import annotations


def _close(ring):
    ring = [tuple(p) for p in ring]
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    return ring


def _in_ring(p, ring) -> bool:
    x, z = p
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, zi = ring[i]
        xj, zj = ring[j]
        if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / (zj - zi) + xi:
            inside = not inside
        j = i
    return inside


def join_by_nodes(ways: list[tuple[list[int], list[tuple]]]) -> list[list[tuple]]:
    """Chains of points from ways given as (node ids, points), joined where one ends at the node another starts."""
    starts = {}
    for i, (ids, _) in enumerate(ways):
        starts.setdefault(ids[0], []).append(i)
    used = [False] * len(ways)
    chains = []
    for i in range(len(ways)):
        if used[i]:
            continue
        used[i] = True
        ids, pts = ways[i]
        chain_ids, chain = list(ids), list(pts)
        grew = True
        while grew and chain_ids[0] != chain_ids[-1]:
            grew = False
            for j in starts.get(chain_ids[-1], []):
                if not used[j]:
                    used[j] = True
                    chain_ids += ways[j][0][1:]
                    chain += ways[j][1][1:]
                    grew = True
                    break
        chains.append((chain_ids, chain))
    # join chains whose end meets another chain's start (a chain begun in the middle of a line)
    changed = True
    while changed:
        changed = False
        by_start = {c[0][0]: k for k, c in enumerate(chains) if c is not None and c[0][0] != c[0][-1]}
        for k, c in enumerate(chains):
            if c is None or c[0][0] == c[0][-1]:
                continue
            j = by_start.get(c[0][-1])
            if j is not None and j != k and chains[j] is not None:
                chains[k] = (c[0] + chains[j][0][1:], c[1] + chains[j][1][1:])
                chains[j] = None
                changed = True
                break
    return [c[1] for c in chains if c is not None]


class _Box:
    def __init__(self, x0, z0, x1, z1):
        self.x0, self.z0, self.x1, self.z1 = x0, z0, x1, z1
        self.w, self.h = x1 - x0, z1 - z0
        self.per = 2 * (self.w + self.h)

    def inside(self, p):
        return self.x0 < p[0] < self.x1 and self.z0 < p[1] < self.z1

    def param(self, p):
        """Distance along the edge, clockwise on the map (north up) from the north-west corner: north edge west to
 east, east edge north to south, south edge east to west, west edge south to north. North is small z."""
        x, z = p
        e = 1e-6
        if abs(z - self.z0) < e:
            return x - self.x0
        if abs(x - self.x1) < e:
            return self.w + (z - self.z0)
        if abs(z - self.z1) < e:
            return self.w + self.h + (self.x1 - x)
        return 2 * self.w + self.h + (self.z1 - z)

    def corners_between(self, s0, s1):
        """The box corners passed walking clockwise from edge position s0 to s1."""
        cs = [(self.w, (self.x1, self.z0)), (self.w + self.h, (self.x1, self.z1)),
              (2 * self.w + self.h, (self.x0, self.z1)), (self.per, (self.x0, self.z0))]
        span = (s1 - s0) % self.per
        out = []
        for s, c in cs + [(s + self.per, c) for s, c in cs]:
            d = s - s0
            if 0 < d < span:
                out.append((d, c))
        return [c for _, c in sorted(out)]

    def clip_segment(self, a, b):
        """Liang-Barsky: the part of segment a-b inside the box as (t0, t1), or None."""
        dx, dz = b[0] - a[0], b[1] - a[1]
        t0, t1 = 0.0, 1.0
        for p, q in ((-dx, a[0] - self.x0), (dx, self.x1 - a[0]), (-dz, a[1] - self.z0), (dz, self.z1 - a[1])):
            if p == 0:
                if q < 0:
                    return None
                continue
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return None
        return t0, t1


def _pieces(chain, box: _Box):
    """The parts of a chain inside the box, each [points] with its entry and exit on the box's edge."""
    out, cur = [], None
    for a, b in zip(chain, chain[1:]):
        c = box.clip_segment(a, b)
        if c is None:
            continue
        t0, t1 = c
        pa = (a[0] + t0 * (b[0] - a[0]), a[1] + t0 * (b[1] - a[1]))
        pb = (a[0] + t1 * (b[0] - a[0]), a[1] + t1 * (b[1] - a[1]))
        if cur is None:
            cur = [pa]  # entering (t0 > 0) or starting inside (an incomplete chain)
            cur_in = t0 > 0 or not box.inside(a)
        cur.append(pb)
        if t1 < 1:  # leaving
            out.append((cur, cur_in, True))
            cur = None
    if cur is not None:
        out.append((cur, cur_in, False))
    return out


def sea(chains: list[list[tuple]], box_xz) -> tuple[list[list[list[tuple]]], dict]:
    """Water polygons ([outer ring, hole, ...], plan metres) inside box_xz = (x0, z0, x1, z1)."""
    box = _Box(*box_xz)
    islands, pieces, broken = [], [], 0
    for ch in chains:
        if ch[0] == ch[-1] and all(box.inside(p) for p in ch):
            islands.append(ch)
            continue
        if ch[0] == ch[-1] and box.inside(ch[0]):
            # a closed coast that crosses the box's edge: start it outside, so it enters and leaves whole
            k = next(i for i, p in enumerate(ch) if not box.inside(p))
            ch = ch[k:-1] + ch[:k + 1]
        for pts, entered, left in _pieces(ch, box):
            if entered and left:
                pieces.append(pts)
            else:
                broken += 1
    polys = []
    if broken and not pieces:
        raise ValueError(f"{broken} pieces of coast end inside the box and none crosses it: the sea cannot be drawn")
    if pieces:
        entries = sorted((box.param(p[0]), i) for i, p in enumerate(pieces))
        used = set()
        for start in range(len(pieces)):
            if start in used:
                continue
            ring, i = [], start
            while i not in used:
                used.add(i)
                ring += pieces[i]
                s_exit = box.param(pieces[i][-1])
                # the next entry clockwise from this exit
                nxt = min(entries, key=lambda e: (e[0] - s_exit) % box.per or box.per)
                ring += box.corners_between(s_exit, nxt[0])
                i = nxt[1]
            polys.append([_close(ring)])
    else:
        x0, z0, x1, z1 = box_xz
        polys.append([_close([(x0, z0), (x1, z0), (x1, z1), (x0, z1)])])
    for isl in islands:
        for poly in polys:
            if _in_ring(isl[0], poly[0]):
                poly.append(_close(isl))
                break
    return polys, {"coast_chains": len(chains), "islands": len(islands), "pieces": len(pieces),
                   "broken_pieces": broken}


