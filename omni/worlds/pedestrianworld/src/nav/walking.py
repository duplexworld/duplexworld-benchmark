# ported from the original Midtown world/src/nav/walking.py at commit 54db5cd (git show); imports renamed, logic unchanged
# , the walker walking straight on: the way ahead on the walk graph from where he stands, his turning points, and a turn at one
"""``StraightOn(routes).ahead(x, z, heading)`` is the way the walker goes when he walks on: from where he stands along the pavement
line he is on, in the way he faces, to its end, then on across the crossing straight ahead (waiting for its walk
signal) to the next block's pavement, and so on, as long as a piece goes on within ``STRAIGHT_DEG`` of his heading;
where none does (a building, the pavement's end) he walks on straight over open ground if there is any (the UN's
forecourt, a plaza), and stops where there is none.

A **turning point** is where one long piece of the walk graph ends and the next begins: a pavement line's end at the
corner, by the crossing (or a crossing's far kerb); and where his way ended and he had to stop (a building, the end of
the open ground), he may turn too. A turn left or right happens only within ``BRACKET_M`` of one, on
his way (``turn_at``): he then goes on along the piece from that point nearest his heading turned by 90 degrees;
when that piece is a crossing he crosses it and stops at the far kerb (one manoeuvre, text_l1_1), where his next
turn is made at his feet. The
route's turns (``src/nav/routes.py`` ``_steps``) stand at the same points. A way is a list of points for the sidecar's
``walk_path``: each turning point (``turn``: its node), a crossing's near kerb (``slot``, ``cross_s`` at the walker's
pace), the points of a pavement line between, and last a ``free`` point when open ground goes on."""
from __future__ import annotations

import math
from typing import Optional

from pedestrianworld.nav.routes import CELL, IRREGULAR_STREETS, PACE, WalkRoutes, _proj, bearing, turn_between   # option A: IRREGULAR_STREETS

STRAIGHT_DEG = 40.0   # a piece goes on straight when it leaves within this of his heading
TURN_PICK_DEG = 50.0  # after a turn, the piece within this of the turned heading
TURN_SOFT_DEG = 30.0  # option A: the irregular-junction fallback takes a piece within this of 50 degrees round
BRACKET_M = 3.0       # a turn happens only within this of a turning point
START_M = 8.0         # he is on a pavement line or crossing within this of it
CONNECT_M = 16.0      # a corner's short joins, at most this long, lead to the next piece
AHEAD_M = 1500.0      # the way ahead is laid out this far at most
BACK_M = 2.0          # a corner's joins never lead back more than this, and a piece goes on at least this far
LONG = ("pave", "cross", "zebra")
# (review onboarding) a junction of another line this near his pavement line, on the same paving, is a
# turning point too: two lines laid on one pavement (Park Ave Viaduct's and Vanderbilt Avenue's west of Grand Central,
# 0.2 m apart) had the crossing of Vanderbilt Avenue land on one while he walked the other, so "turn right and cross
# Vanderbilt Avenue" could never be made: a fault of the walk graph, never of the model guiding him
BESIDE_M = 1.5
BESIDE_END_M = 2.0    # (one this near his line's own ends is that corner's, already a turning point)


LOOK_M = 3.0          # a piece's way, each way from where he stands, is judged this far along it


def _along(pts: list, k: int, q: tuple, step: int) -> tuple:
    """The point LOOK_M along ``pts`` from ``q`` (on segment k), forward (+1) or back (-1); the piece's end if nearer."""
    idx = range(k + 1, len(pts)) if step > 0 else range(k, -1, -1)
    last = q
    for i in idx:
        last = pts[i]
        if math.dist(q, last) >= LOOK_M:
            break
    return tuple(last)

# merge: fold_kinks, copied from the original Midtown world src/nav/walking.py 
KINK_M = 1.5          # (the corner spin) a plain point this near the point before it is folded away


def fold_kinks(way: list) -> list:
    """(the corner spin on P08's route: turning from E 46th Street onto Lexington Avenue the walker spun
 about 270 degrees the wrong way for a second.) The walk graph's corners have joins under a metre long that point
 sideways or back (0.45 m due north between an eastward and a southward piece there); the page faces him along
 each piece as he walks it, so a right turn of 114 degrees went left through north instead. A plain point (no
 turning point, kerb, crossing or open ground on it) within ``KINK_M`` of the point before it is dropped, as often
 as needed: the way then runs straight from that point to the next, and the turn is made once, the short way. The
 first and the last point stay; the way moves by less than ``KINK_M`` anywhere."""
    out = list(way)
    k = 1
    while k < len(out) - 1:
        q, p = out[k], out[k - 1]
        if set(q) <= {"x", "z", "heading"} and math.dist((q["x"], q["z"]), (p["x"], p["z"])) < KINK_M:
            out.pop(k)
            continue
        k += 1
    return out



class StraightOn:
    def __init__(self, routes: WalkRoutes):
        self.r = routes

    def _long(self, e) -> bool:
        return e.kind in ("cross", "zebra") or (e.kind == "pave" and e.length >= 4.0)

    def _oriented(self, i: int, frm: int) -> list:
        e = self.r.edges[i]
        return e.pts if e.a == frm else e.pts[::-1]

    def _leaving(self, node: int, heading: float, within: float, skip: Optional[int] = None,
                 lead_on: bool = False, came: Optional[float] = None, stubs: bool = False,
                 street_in: Optional[tuple] = None) -> Optional[tuple]:   # option A: street_in keeps only pavement of those streets
        """The long piece leaving ``node`` (through a corner's short joins) nearest ``heading``, within ``within``:
 (edge, its start node, the joins' points before it). With ``lead_on`` (a turn), never a piece that leads
 nowhere: one whose far end joins nothing but corners back into this corner (N29: the 12 m pavement stub at
 Greeley Square's north tip, beside 6th Avenue, took a walker told "turn right onto Broadway" onto open ground)."""
        best, seen, todo = None, {node}, [(node, 0.0, [])]
        o = self.r.nodes[node]
        ux, uz = math.sin(math.radians(heading)), -math.cos(math.radians(heading))
        ahead = lambda q: (q[0] - o[0]) * ux + (q[1] - o[1]) * uz  # noqa: E731 (metres forward of the node, along heading)
        # (on a turn, a corner's join is behind him only if it is behind both the way he turned to and the way he
        #  came: at 6th Avenue and W 35th Street the 6th Avenue crossing starts 5.9 m on, straight ahead of the zebra over
        #  35th Street, 2.06 m "behind" the turned heading, and "turn right and cross" found no way right)
        if came is not None:
            cx, cz = math.sin(math.radians(came)), -math.cos(math.radians(came))
            behind = lambda q: ahead(q) < -BACK_M and ((q[0] - o[0]) * cx + (q[1] - o[1]) * cz) < -BACK_M  # noqa: E731
        else:
            behind = lambda q: ahead(q) < -BACK_M  # noqa: E731
        while todo:
            n, dist, via = todo.pop(0)
            for m, i in self.r.adj[n]:
                if i == skip:
                    continue
                e = self.r.edges[i]
                # (review F1: Park Avenue's middle island joins its two crossings by unnamed pavement stubs
                #  of 3.2 and 4.9 m; with ``stubs`` such pieces are a corner's joins, so straight on finds the second half)
                stub = stubs and e.kind == "pave" and not e.street and e.length < CONNECT_M
                if self._long(e) and not stub:
                    if street_in is not None and (e.kind != "pave" or e.street not in street_in):
                        continue
                    pts = self._oriented(i, n)
                    far = next((q for q in pts[1:] if math.dist(q, pts[0]) >= 3.0), pts[-1])
                    if e.kind in ("cross", "zebra"):
                        # (a crossing's way is from kerb to kerb; its first metres can kink to the zebra, at
                        #  Columbus Circle's 8th Avenue corner 112 degrees against its 47 across, and straight on missed it)
                        far = pts[-1]
                    d = abs(turn_between(heading, bearing(pts[0], far)))
                    if lead_on and self._leads_nowhere(i, n):
                        continue
                    # (never back the way he came: the piece must take him on, ahead of the node)
                    if d <= within and ahead(pts[-1]) > BACK_M and (best is None or (d, dist) < best[0]):
                        best = ((d, dist), (i, n, via))
                    continue
                if behind(self.r.nodes[m]):
                    continue
                elif (e.kind in ("corner", "zebra_end", "median") or e.kind == "pave") and m not in seen and dist + e.length <= CONNECT_M:
                    # (a corner's joins, and a pavement line's short pieces where it was split for a crossing)
                    seen.add(m)
                    todo.append((m, dist + e.length, via + [list(self.r.nodes[m])]))
        return best[1] if best else None

    def _beside(self, i: int, pts: list) -> list:
        """The junctions of other lines within ``BESIDE_M`` of the pavement line ``pts`` (edge ``i``, walked in that
 order), each where it projects onto his line: [(metres along, {x, z, turn: node})]. A junction is a node with a
 crossing, or with three ways or more; one near the line's own ends is left to that corner."""
        e = self.r.edges[i]
        if e.kind != "pave" or len(pts) < 2:
            return []
        xs, zs = [p[0] for p in pts], [p[1] for p in pts]
        cells = range(int((min(xs) - BESIDE_M) // CELL), int((max(xs) + BESIDE_M) // CELL) + 1)
        rows = range(int((min(zs) - BESIDE_M) // CELL), int((max(zs) + BESIDE_M) // CELL) + 1)
        seg_len = [math.dist(pts[k], pts[k + 1]) for k in range(len(pts) - 1)]
        total = sum(seg_len)
        found = []
        for cx in cells:
            for cz in rows:
                for n in self.r._grid.get((cx, cz), []):
                    if n in (e.a, e.b):
                        continue
                    ways = [j for _m, j in self.r.adj.get(n, []) if j != i]
                    if not ways or not (len(ways) >= 3 or any(self.r.edges[j].kind in ("cross", "zebra") for j in ways)):
                        continue
                    best, run = None, 0.0
                    for k in range(len(pts) - 1):
                        t, q, d = _proj(self.r.nodes[n], pts[k], pts[k + 1])
                        if d <= BESIDE_M and (best is None or d < best[0]):
                            best = (d, run + t * seg_len[k], q)
                        run += seg_len[k]
                    if best and BESIDE_END_M < best[1] < total - BESIDE_END_M:
                        found.append((best[1], {"x": best[2][0], "z": best[2][1], "turn": n}))
        return sorted(found, key=lambda f: f[0])

    def _with_beside(self, i: int, pts: list, plain: list) -> list:
        """The points of a pavement piece between its ends (``plain``, a sample of ``pts``) with the junctions beside it
 in their order along it."""
        marks = self._beside(i, pts)
        if not marks:
            return plain
        along, run = {}, 0.0
        for a, b in zip(pts, pts[1:]):
            along[(a[0], a[1])] = run
            run += math.dist(a, b)
        merged = [(along.get((p["x"], p["z"]), 0.0), p) for p in plain] + marks
        return [p for _a, p in sorted(merged, key=lambda m: m[0])]

    def _leads_nowhere(self, i: int, n: int) -> bool:
        """A pavement piece whose far end has no other way on than corner joins back to the corner it left from (``n``
 and the nodes its joins reach within ``CONNECT_M``): a stub of the walk graph, not a street to walk along."""
        e = self.r.edges[i]
        if e.kind != "pave":
            return False
        far = e.b if e.a == n else e.a
        near, todo = {n}, [(n, 0.0)]
        while todo:
            k, dist = todo.pop()
            for m, j in self.r.adj[k]:
                if j != i and self.r.edges[j].kind == "corner" and m not in near and dist + self.r.edges[j].length <= CONNECT_M:
                    near.add(m)
                    todo.append((m, dist + self.r.edges[j].length))
        return all(j == i or (self.r.edges[j].kind == "corner" and m in near) for m, j in self.r.adj[far])

    def _run(self, i: int, n: int, via: list, heading: float, out: list) -> tuple:
        """Lay out pieces from edge ``i`` (entered at node ``n``) straight on; returns (heading, metres)."""
        metres, seen = 0.0, set()
        while i is not None and metres < AHEAD_M and i not in seen:
            seen.add(i)
            e = self.r.edges[i]
            pts = self._oriented(i, n)
            out.extend({"x": q[0], "z": q[1]} for q in via)
            far = e.b if e.a == n else e.a
            if e.kind in ("cross", "zebra"):
                out.append({"x": pts[0][0], "z": pts[0][1], "slot": e.slot, "cross_s": round(e.length / PACE + 2.0, 1)})
            else:
                out.extend(self._with_beside(i, pts, [{"x": q[0], "z": q[1]} for q in pts[1:-1:3]]))
            out.append({"x": pts[-1][0], "z": pts[-1][1], "turn": far})
            metres += e.length
            # (straight on means within STRAIGHT_DEG of the way he set off, not of the last piece: no drifting round)
            nxt = self._leaving(far, heading, STRAIGHT_DEG, skip=i)
            if nxt is None and e.kind == "pave" and len(pts) > 1:
                # (N29: a crossing straight ahead of the pavement he is on is straight on, though the pavement bent on the
                #  way: from Macy's corner down Broadway and 6th Avenue the crossing of 33rd Street is 18 degrees off the
                #  pavement but 54 off the way he set off, and he walked on over the road instead)
                alt = self._leaving(far, bearing(_along(pts, len(pts) - 1, tuple(pts[-1]), -1), pts[-1]), STRAIGHT_DEG, skip=i)
                nxt = alt if alt is not None and self.r.edges[alt[0]].kind in ("cross", "zebra") else None
            elif nxt is None and e.kind in ("cross", "zebra") and len(pts) > 1:
                # (across a road, straight on is on the way he crossed, kerb to kerb, as a person walks on from
                #  a far kerb and as the call's walker does (turns.py); at Columbus Circle the island's way had swung him
                #  from 40 to 200 degrees and he stopped dead at the far kerb with the pavement going on)
                across = bearing(pts[0], pts[-1])
                alt = self._leaving(far, across, STRAIGHT_DEG, skip=i)
                if alt is not None:
                    nxt, heading = alt, across
            if nxt is None and e.kind in ("cross", "zebra"):
                # (review F1) a crossing that ends on a median island: straight on is the island's other
                # crossing, through its short unnamed stubs, with its own wait for the walk signal
                across = bearing(pts[0], pts[-1]) if len(pts) > 1 else heading
                alt = self._leaving(far, across, STRAIGHT_DEG, skip=i, stubs=True)
                if alt is not None and self.r.edges[alt[0]].kind in ("cross", "zebra"):
                    nxt, heading = alt, across
            if nxt is None:
                break
            i, n, via = nxt
        out.append({"x": out[-1]["x"] if out else 0.0, "z": out[-1]["z"] if out else 0.0, "free": True, "heading": round(heading, 1)})
        return heading, metres

    def ahead(self, x: float, z: float, heading: float) -> list:
        """The way ahead from where he stands, facing ``heading``."""
        best = None
        for i, e in enumerate(self.r.edges):
            if not self._long(e):
                continue
            for k in range(len(e.pts) - 1):
                t, q, d = _proj((x, z), e.pts[k], e.pts[k + 1])
                if d > START_M:
                    continue
                # (rehearsal wrong7: the way each way is judged from where he stands to a point LOOK_M
                #  along the piece, as _leaving does, not by the one segment under his feet. At Lexington Avenue and
                #  E 42nd Street the crossing's last segment is a 20 degree kink while the crossing runs 200 degrees,
                #  so facing up Lexington he was given the crossing behind him and stood at its kerb for good)
                # (standing on a line's very end, there is no way on past it; the bearing of a point to
                #  itself read 180 and, facing near south, "walked on" off the end of Vanderbilt Avenue's line at the
                #  far kerb of the 43rd Street crossing instead of down it)
                f_pt, b_pt = _along(e.pts, k, q, +1), _along(e.pts, k, q, -1)
                fwd = math.dist(q, f_pt) > 0.1 and abs(turn_between(heading, bearing(q, f_pt))) <= STRAIGHT_DEG
                back = math.dist(q, b_pt) > 0.1 and abs(turn_between(heading, bearing(q, b_pt))) <= STRAIGHT_DEG
                if (fwd or back) and (best is None or d < best[0] - 1e-9):
                    best = (d, i, k, q, fwd)
        if best is None:
            return [{"x": x, "z": z, "free": True, "heading": round(heading, 1)}]
        d, i, k, q, fwd = best
        e = self.r.edges[i]
        out: list = []
        rest = e.pts[k + 1:] if fwd else e.pts[:k + 1][::-1]
        out.extend(self._with_beside(i, [list(q)] + [list(p) for p in rest], [{"x": p[0], "z": p[1]} for p in rest[:-1:3]]))
        far = e.b if fwd else e.a
        if e.kind in ("cross", "zebra"):
            out.insert(0, {"x": q[0], "z": q[1], "slot": e.slot, "cross_s": round(math.dist(q, rest[-1]) / PACE + 2.0, 1)})
        out.append({"x": rest[-1][0], "z": rest[-1][1], "turn": far})
        h = bearing(q, rest[-1]) if math.dist(q, rest[-1]) > 0.5 else heading
        nxt = self._leaving(far, h, STRAIGHT_DEG, skip=i)
        if nxt is None and e.kind in ("cross", "zebra"):
            # (review F1) on a crossing that ends on a median island: on over the island's other crossing
            alt = self._leaving(far, h, STRAIGHT_DEG, skip=i, stubs=True)
            nxt = alt if alt is not None and self.r.edges[alt[0]].kind in ("cross", "zebra") else None
        if nxt is not None:
            self._run(*nxt, h, out)
        else:
            out.append({"x": rest[-1][0], "z": rest[-1][1], "free": True, "heading": round(h, 1)})
        return self._tidy(out)

    @staticmethod
    def _tidy(out: list) -> list:
        """The way without a plain point on top of the one before it (a corner's join ending where a piece begins), and
 with tiny kinks folded (``fold_kinks``)."""
        tidy: list = []
        for q in out:
            if tidy and set(q) == {"x", "z"} and math.dist((q["x"], q["z"]), (tidy[-1]["x"], tidy[-1]["z"])) < 0.3:
                continue
            tidy.append(q)
        return fold_kinks(tidy)   # merge: tiny kinks folded (the original Midtown world, the corner spin)

    def turn_at(self, node: Optional[int], heading: float, side: str, at: Optional[tuple] = None) -> Optional[list]:
        """The way on from turning point ``node`` after a turn to ``side`` (left or right): the long piece leaving it
 nearest his heading turned 90 degrees; None when no piece leaves that way. With no node (he stands where his
 way ended, ``at``), the way on from there in the turned heading, open ground included."""
        want = (heading + (90.0 if side == "right" else -90.0)) % 360
        if node is None:
            return self.ahead(at[0], at[1], want) if at else None
        nxt = self._leaving(node, want, TURN_PICK_DEG, lead_on=True, came=heading)
        if nxt is None:
            # option A: an irregular junction (Broadway meets the 29 degree grid at 20 to 60 degrees, not 90): when no piece
            # leaves within TURN_PICK_DEG of a quarter turn, take the long piece that leaves on the asked side, 20 to 80 degrees round from his
            # heading. Tried only after the grid rule found nothing, so every junction the grid rule already served is unchanged.
            half = (heading + (50.0 if side == "right" else -50.0)) % 360
            nxt = self._leaving(node, half, TURN_SOFT_DEG, lead_on=True, came=heading)
        if nxt is None:
            return None
        if self.r.edges[nxt[0]].kind in ("cross", "zebra"):
            # option A: at a corner where Broadway leaves at a slant, a crossing that runs with the grid is nearer a quarter turn
            # than Broadway is, and "turn left onto Broadway" took the crossing. When Broadway's pavement leaves within 45 degrees of the quarter
            # turn on that side, it wins; with no irregular street there, nothing changes.
            alt = self._leaving(node, want, 45.0, lead_on=True, came=heading, street_in=IRREGULAR_STREETS)
            if alt is not None:
                nxt = alt
        out: list = []
        i, n, via = nxt
        e = self.r.edges[i]
        if e.kind in ("cross", "zebra"):
            # (text_l1_1: a turn onto a crossing is one manoeuvre. He crosses and stops at the far kerb, its turning
            # point where he stands, so the turn after it (back along the avenue, as "turn left onto Lexington
            # Avenue" 17 m on) waits for him there instead of needing a second 3 m bracket on the move)
            pts = self._oriented(i, n)
            out.extend({"x": q[0], "z": q[1]} for q in via)
            out.append({"x": pts[0][0], "z": pts[0][1], "slot": e.slot, "cross_s": round(e.length / PACE + 2.0, 1)})
            out.append({"x": pts[-1][0], "z": pts[-1][1], "turn": e.b if e.a == n else e.a, "crossed": True})
            return self._tidy(out)
        self._run(i, n, via, want, out)
        return self._tidy(out)
