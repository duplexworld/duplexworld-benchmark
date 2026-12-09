# review, the placement audit's 3D rules in their own module: where a street thing stands on the drawn city
"""The placement audit's 3D fixes  for the street things,
applied by ``build.build_things`` on the walk network (``walk.bin``'s grid of 0.5 m cells):

| rule | what |
|---|---|
| signal at a corner | a signal stands on the pavement or median at the end of the crossing nearest its OSM node (the corner), within 25 m of it and never within 3 m of the map's clip edge; else on the nearest such cell |
| a hand's width into the road | a thing within 0.75 m of a pavement, plaza or median but on a road, crossing or empty cell stands on the nearest of them |
| shelters face their street | a bus shelter faces its own street (its record's ``on_street``, within 40 m) |
| shelters back from the kerb | and stands back so the front of its 2 m deep box is at least half a metre from the road |

The 2D map's own data rules (trees, hydrants, stop signs, shelters in the roadbed, people, cars) are applied before
the release is frozen (``src/map2d/placement.py``); these act on the drawn 3D surfaces only."""
from __future__ import annotations

import math

import numpy as np
from shapely.geometry import Point

SIGNAL_REACH_M = 25.0      # a pole stays within this of its junction node
CLIP_EDGE_M = 3.0          # nor nearer than this to the map's clip edge (where the far side has no surface)
CROSSING_END_OUT_M = 0.8   # the corner: this far past the end of the crossing's long side
CORNER_SEARCH_M = 3.0      # and the nearest pole cell within this of there
SNAP_M = 0.75              # a thing this near a pavement but on the road stands on the pavement
SHELTER_STREET_M = 40.0    # a shelter's own street within this
SHELTER_FRONT_M = 1.5      # the box's front from its centre (2 m deep, half a metre to spare)
SHELTER_STEP_M = 0.25      # stepping back this much at a time
SHELTER_BEHIND_M = 1.0     # while the cell this far behind the new spot is still walkable
SHELTER_STEPS = 8


class WalkCells:
    """The walk network's grid of cells (``walk``: the index's ``walk`` entry with its ``codes`` and ``cell``)."""

    def __init__(self, grid: np.ndarray, walk: dict):
        self.grid, self.walk = grid, walk
        self.codes, self.cell = walk["codes"], float(walk["cell"])

    def code_at(self, x: float, z: float) -> int:
        i, k = int((x - self.walk["x0"]) / self.cell), int((z - self.walk["z0"]) / self.cell)
        g = self.grid
        return int(g[k, i]) if 0 <= i < g.shape[1] and 0 <= k < g.shape[0] else self.codes["none"]

    def codes_of(self, *names: str) -> np.ndarray:
        return np.array([self.codes[n] for n in names], dtype=np.uint8)

    def nearest(self, x: float, z: float, reach: float = 25.0, codes=None, ok=None):
        """The centre of the nearest pavement cell (or of one of ``codes``, passing ``ok(x, z)``) within ``reach``
 metres, or None."""
        grid, walk, cell = self.grid, self.walk, self.cell
        n = int(math.ceil(reach / cell))
        i0, k0 = int((x - walk["x0"]) / cell), int((z - walk["z0"]) / cell)
        sub = grid[max(0, k0 - n): k0 + n + 1, max(0, i0 - n): i0 + n + 1]
        want = np.isin(sub, codes) if codes is not None else (sub == self.codes["pavement"])
        ks, iz = np.nonzero(want)
        if not len(ks):
            return None
        cx = walk["x0"] + (iz + max(0, i0 - n) + 0.5) * cell
        cz = walk["z0"] + (ks + max(0, k0 - n) + 0.5) * cell
        d2 = (cx - x) ** 2 + (cz - z) ** 2
        for j in np.argsort(d2):
            if d2[j] > reach * reach:
                return None
            if ok is None or ok(float(cx[j]), float(cz[j])):
                return float(cx[j]), float(cz[j])
        return None


def street_key(name: str | None) -> str:
    """A street's name as NYC writes it in different datasets ("8 AVENUE", "WEST 42 STREET") in Centerline's form
 ("8 AVE", "W 42 ST"), to match a bus shelter's on_street to its street."""
    words = (name or "").upper().replace(".", " ").split()
    sub = {"AVENUE": "AVE", "AV": "AVE", "STREET": "ST", "WEST": "W", "EAST": "E", "PLACE": "PL", "PLAZA": "PLZ",
           "BOULEVARD": "BLVD", "DRIVE": "DR", "CIRCLE": "CIR", "1ST": "1", "2ND": "2", "3RD": "3"}
    out = [sub.get(w, w) for w in words]
    out = [w[:-2] if w[:-2].isdigit() and w[-2:] in ("ST", "ND", "RD", "TH") else w for w in out]
    key = " ".join(out)
    return "AVE OF THE AMERICAS" if key == "6 AVE" else key  # Centerline's own name for 6th Avenue


class ThingPlacer:
    """The 3D rules on the drawn city: the walk network's cells, the street centrelines (``lines`` with their
 Centerline ``labels``, an STRtree ``tree`` of them), the crossings (``crossings``, ``ctree``) and the map's clip
 edge (``edge``, the area's boundary)."""

    def __init__(self, cells: WalkCells, lines, labels, tree, crossings, ctree, edge):
        self.cells, self.lines, self.labels, self.tree = cells, lines, labels, tree
        self.crossings, self.ctree, self.edge = crossings, ctree, edge
        self.STAND = cells.codes_of("pavement", "plaza", "pedestrian_plaza", "median")
        self.POLE = cells.codes_of("pavement", "plaza", "median")
        self.counts = {"signals_moved_to_corners": 0, "signals_at_a_crossing_end": 0, "snapped_off_the_road": 0,
                       "shelters_facing_on_street": 0}

    def off_edge(self, x: float, z: float) -> bool:
        return self.edge.distance(Point(x, z)) > CLIP_EDGE_M

    def corner_of(self, x: float, z: float):
        """The pavement or median cell beside the end of the crossing nearest the node, or None."""
        best = None
        for i in self.ctree.query(Point(x, z).buffer(SIGNAL_REACH_M)):
            c = self.crossings[int(i)]
            if c.distance(Point(x, z)) > SIGNAL_REACH_M:
                continue
            rect = c.minimum_rotated_rectangle
            r = np.asarray(rect.exterior.coords)[:4]
            e1, e2 = r[1] - r[0], r[2] - r[1]
            across = e1 if np.hypot(*e1) >= np.hypot(*e2) else e2      # the way across the road: its long side
            centre = r.mean(0)
            u = across / (np.hypot(*across) or 1.0)
            half = np.hypot(*across) / 2
            for sgn in (1, -1):
                end = centre + sgn * u * (half + CROSSING_END_OUT_M)
                spot = self.cells.nearest(float(end[0]), float(end[1]), CORNER_SEARCH_M, self.POLE, self.off_edge)
                if spot is None:
                    continue
                d = math.hypot(spot[0] - x, spot[1] - z)
                if d > SIGNAL_REACH_M:  # a pole stays within 25 m of its junction node, as before
                    continue
                if best is None or d < best[0]:
                    best = (d, spot)
        return best[1] if best else None

    def signal(self, x: float, z: float):
        """Where a signal's pole stands (its node's corner), or None when no pole cell is in reach."""
        spot = self.corner_of(x, z)
        if spot is not None:
            self.counts["signals_at_a_crossing_end"] += 1
        elif self.cells.code_at(x, z) != self.cells.codes["pavement"] or not self.off_edge(x, z):
            spot = self.cells.nearest(x, z, SIGNAL_REACH_M, self.POLE, self.off_edge)
            if spot is None:
                return None
        if spot is not None:
            self.counts["signals_moved_to_corners"] += 1
            return spot
        return x, z

    def snap(self, kind: str, x: float, z: float) -> tuple[float, float]:
        """A thing (not a stop sign) a hand's width into the road (the 0.5 m cell takes the road's code at the kerb):
 onto the pavement."""
        c = self.cells.codes
        if kind != "stop" and self.cells.code_at(x, z) in (c["road"], c["none"], c["crosswalk"]):
            spot = self.cells.nearest(x, z, SNAP_M, self.STAND)
            if spot is not None:
                self.counts["snapped_off_the_road"] += 1
                return spot
        return x, z

    def street_of(self, kind: str, x: float, z: float, on_street: str | None):
        """The street a thing faces: the nearest centreline, or for a bus shelter its own street (``on_street``)."""
        line = self.lines[int(self.tree.nearest(Point(x, z)))]
        if kind == "bus_shelter":
            key = street_key(on_street)
            near = [int(i) for i in self.tree.query(Point(x, z).buffer(SHELTER_STREET_M)) if self.labels[int(i)] == key]
            if near:
                line = min((self.lines[i] for i in near), key=lambda g: g.distance(Point(x, z)))
                self.counts["shelters_facing_on_street"] += 1
        return line

    def shelter_back(self, x: float, z: float, rx: float, rz: float) -> tuple[float, float]:
        """A shelter facing (rx, rz) steps back from the kerb until the front of its box is off the road."""
        c = self.cells.codes
        for _ in range(SHELTER_STEPS):
            fx, fz = x + rx * SHELTER_FRONT_M, z + rz * SHELTER_FRONT_M
            if self.cells.code_at(fx, fz) not in (c["road"], c["crosswalk"]):
                break
            bx, bz = x - rx * SHELTER_STEP_M, z - rz * SHELTER_STEP_M
            if self.cells.code_at(bx - rx * SHELTER_BEHIND_M, bz - rz * SHELTER_BEHIND_M) < 10:
                break
            x, z = bx, bz
        return x, z
