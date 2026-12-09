# C04, one 2048 m block of the tile grid raised into 3D: its detail tiles, its far view, its markers
"""``build_block(key)`` (run in a worker process, ``init`` first) reads the block's features (``release.split``) and
writes:

- its **detail tiles**: sixteen 512 m tiles where the map is dense (``split_buildings``, ``split_road_km``), else one
 tile of the whole block (the bay, the hills), each one file (``mesh.TileFile``) with the sections the stage has:
 ``heights`` (int16 cm, the ground every 8 m, or 16 m in a whole block), ``ground`` (the ground a little sunk under
 everything, the water, the parks, light baked in), ``roads`` (every road as its surface: C02's road and pavement
 outlines where the map has them, else ribbons from the centre line and its width, pavements a kerb high, bridges
 as decks on piers at their solved levels, tunnels as tubes, zebras), ``lanes`` (the lane lines), ``buildings``
 (every footprint and tier raised to its heights, flat roofs, colour, light baked in, as NYC World's N10);
- its **far view** (``mid/``): the ground every 64 m, the freeways, and from stage 3 the buildings merged into
 columns 32 m wide (the tall ones keep their own outline), and a coarse copy for the far tiles (``far.py``);
- and the markers whose point is in it, each with its height (stage 5 and 6).

Ground, roads, buildings, the colours and the sun follow NYC World's N10 (src/city3d/build.py at commit 9030633:
``build_ground``, ``build_roads``, ``kerb_walls``, ``build_buildings``, ``tame``), copied and grown for a region of
centre lines and tiles.
"""
from __future__ import annotations

import math
import pickle
import warnings
import zlib
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Point, Polygon, box

from . import geom as G
from .dem import DEM, Frame, Heightfield, smoothed_grid
from .mesh import Mesh, TileFile, as_geom, lattice_pieces, polygons, rings_of, shade, srgb, orient
from .release import MARGIN, read_block

SUN = np.array([-0.66, 0.32]) / math.hypot(-0.66, 0.32)  # NYC World's late-afternoon sun, across the ground
SINK = 0.35        # the ground lies this far under everything drawn on it (NYC World's)
CUT_COVER = 7.0    # a tunnel's mouth: where the hill over it is thinner than this, the ground is cut open
COLOUR = {k: srgb(v) for k, v in {
    "land": "#c3b9a6", "hill": "#b4ab86", "water": "#4f8fa6", "water_deep": "#3f7c94", "park": "#8db36a",
    "park_edge": "#9a978a", "road": "#58565d", "freeway": "#68666c", "service": "#625f66", "path": "#bf9c78",
    "pavement": "#cdc5b6", "kerb": "#a9a296", "stripe": "#f2efe6", "white": "#eeeae0", "yellow": "#e3bd45",
    "deck_side": "#9d9890", "deck_under": "#77736d", "pier": "#a8a39a", "tunnel": "#4a4648", "toll": "#6d6a70",
}.items()}
FREEWAYS = ("freeway", "highway", "ramp")
NO_MARKINGS = ("residential", "unclassified", "living_street", "service", "track", "pedestrian", "footway", None)

CTX: dict = {}


def init(ctx_file: str) -> None:
    ctx = pickle.loads(Path(ctx_file).read_bytes())
    CTX.update(ctx)
    CTX["levels"] = pickle.loads(Path(ctx["levels_file"]).read_bytes())
    CTX["dem"] = DEM(ctx["dem_paths"], Frame(*ctx["origin"]))


# ---- helpers -------------------------------------------------------------------------------------------------------
class Bins:
    """The detail tiles of a block and their sections' meshes; a point belongs to the tile it falls in."""

    def __init__(self, box_: tuple, size: float):
        self.x0, self.z0, self.x1, self.z1 = box_
        self.size = size
        self.n = int(round((self.x1 - self.x0) / size))
        self.meshes: dict = {}

    def of(self, x, z):
        """Tile index (i, k) of each point, or -1 where outside the block (arrays)."""
        x, z = np.asarray(x), np.asarray(z)
        i = np.floor((x - self.x0) / self.size).astype(int)
        k = np.floor((z - self.z0) / self.size).astype(int)
        ok = (i >= 0) & (k >= 0) & (i < self.n) & (k < self.n)
        return np.where(ok, i * self.n + k, -1)

    def mesh(self, t: int, section: str) -> Mesh:
        return self.meshes.setdefault((t, section), Mesh())

    def quads(self, section: str, mid: np.ndarray, a, b, c, d, ca, cb=None) -> None:
        t = self.of(mid[:, 0], mid[:, 1])
        for tt in np.unique(t):
            if tt < 0:
                continue
            m = t == tt
            sel = lambda v: (np.asarray(v)[m] if np.ndim(v) == 2 and len(v) == len(t) else v)
            self.mesh(int(tt), section).quads(a[m], b[m], c[m], d[m], sel(ca), None if cb is None else sel(cb))


def tame(c: np.ndarray) -> np.ndarray:
    """A wall colour kept to what a facade can be in daylight (NYC World's): OSM's "black" glass and pure "red" or
 "blue" are pulled toward a mid grey, so no tower reads as a hole in the sky."""
    lum = float(c @ np.array([0.2126, 0.7152, 0.0722]))
    grey = np.full(3, lum)
    c = grey + (c - grey) * 0.6 if np.ptp(c) > 0.5 else c
    lum = float(c @ np.array([0.2126, 0.7152, 0.0722]))
    if lum < 0.24:
        c = c + (0.24 - lum)
    if lum > 0.9:
        c = c * (0.9 / lum)
    return np.clip(c, 0, 1)


def hillshade(H: Heightfield, X, Z, d: float = 8.0, strength: float = 2.6, lo: float = 0.72, hi: float = 1.14):
    gx = (H(X + d, Z) - H(X - d, Z)) / (2 * d)
    gz = (H(X, Z + d) - H(X, Z - d)) / (2 * d)
    return np.clip(1.0 - strength * (gx * SUN[0] + gz * SUN[1]) - 0.25 * np.hypot(gx, gz), lo, hi)


def land_colour(h: np.ndarray) -> np.ndarray:
    """Low ground the town's beige, the hills the dry grass's (by height, 30 m to 250 m)."""
    t = np.clip((h - 30.0) / 220.0, 0, 1)[..., None]
    return COLOUR["land"] * (1 - t) + COLOUR["hill"] * t


def in_any(geoms: list, X: np.ndarray, Z: np.ndarray) -> np.ndarray:
    """Which points lie in any of the geometries (prepared, by bounding box first)."""
    out = np.zeros(X.shape, dtype=bool)
    for g in geoms:
        x0, z0, x1, z1 = g.bounds
        m = (X >= x0) & (X <= x1) & (Z >= z0) & (Z <= z1)
        if not m.any():
            continue
        shapely.prepare(g)
        out[m] |= shapely.contains_xy(g, X[m], Z[m])
    return out


# ---- ground --------------------------------------------------------------------------------------------------------
def ground_mesh(H: Heightfield, bx: tuple, step: float, waters: list, parks: list, sink: float = SINK,
                skirt: float = 12.0, cuts: list | None = None) -> Mesh:
    """The ground of a tile: a grid of nodes ``step`` apart, coloured land, park or water, the water's nodes sunk
 under its surface; skirts hang from the edges so neighbouring tiles at other steps leave no crack. ``cuts`` are
 the tunnels (``tunnel_cuts``): where the hill over one is thinner than ``CUT_COVER`` (its mouths), the ground is
 cut down below the road, so the road goes into the hill through an open cutting."""
    x0, z0, x1, z1 = bx
    xs = np.arange(x0, x1 + 1e-6, step)
    zs = np.arange(z0, z1 + 1e-6, step)
    X, Z = np.meshgrid(xs, zs)
    Y = H(X, Z)
    col = land_colour(Y)
    park = in_any([g for g in parks], X, Z)
    col[park] = COLOUR["park"]
    wet = np.zeros(X.shape, dtype=bool)
    for g, level, mode in waters:
        w = in_any([g], X, Z)
        if not w.any():
            continue
        wet |= w
        Y[w] = np.minimum(Y[w], (level if mode == "flat" else Y[w]) - 1.0)
    flat0 = (np.abs(Y) < 0.02) & ~wet  # 3DEP flattens open water to 0 m: the sea past the outline's own polygons
    Y[flat0] -= 1.0
    wet |= flat0
    col[wet] = COLOUR["water_deep"]
    for corridor, xz, y in cuts or []:
        inside = in_any([corridor], X, Z)
        if not inside.any():
            continue
        px, pz = X[inside], Z[inside]
        j = np.hypot(px[:, None] - xz[None, :, 0], pz[:, None] - xz[None, :, 1]).argmin(1)
        road = y[j]
        thin = Y[inside] - road < CUT_COVER
        Yi = Y[inside]
        Yi[thin] = np.minimum(Yi[thin], road[thin] - 0.6 + sink)
        Y[inside] = Yi
    f = hillshade(H, X, Z, d=step)
    f[wet] = 1.0
    col = shade(col.reshape(-1, 3), f.ravel()).reshape(col.shape)
    m = Mesh()
    grid_mesh(m, x0, z0, step, Y - sink, col, skirt=skirt)
    return m


def tunnel_cuts(roads: list, levels: dict) -> list:
    """Each tunnel of the block as (its corridor, its line, its road's heights), for ``ground_mesh`` to cut."""
    out = []
    for seq, f in roads:
        L = levels.get(seq)
        if L is None or not L["tunnel"]:
            continue
        p = f["properties"]
        hw = G.road_width(p) / 2
        out.append((shapely.LineString(L["xz"]).buffer(hw + 1.5), np.asarray(L["xz"]), np.asarray(L["y"])))
    return out


def water_surfaces(bins: Bins, tile_boxes: list, waters: list, H: Heightfield) -> None:
    for g, level, mode in waters:
        for t, tb in enumerate(tile_boxes):
            cut = shapely.clip_by_rect(g, *tb)
            if cut.is_empty or cut.area < 1.0:
                continue
            if mode == "flat":
                bins.mesh(t, "ground").cap(cut, level, COLOUR["water"])
            else:
                for piece in lattice_pieces(cut, 16.0):
                    bins.mesh(t, "ground").drape(piece, lambda x, z: H(x, z) - 0.25, 0.0, COLOUR["water"], cell=1e9)


def kerbs(bins: Bins, section: str, g, H: Heightfield, top: float, colour: np.ndarray, under: float = SINK) -> None:
    """The edge of a raised area (NYC World's kerb_walls): a strip from its top down to the sunk ground."""
    for ring in rings_of(shapely.segmentize(g, 8.0)):
        r = np.asarray(ring)
        if len(r) < 4:
            continue
        a, b = r[:-1], r[1:]
        ha, hb = H(a[:, 0], a[:, 1]), H(b[:, 0], b[:, 1])
        A0 = np.stack([a[:, 0], ha - under, a[:, 1]], -1)
        B0 = np.stack([b[:, 0], hb - under, b[:, 1]], -1)
        A1 = np.stack([a[:, 0], ha + top, a[:, 1]], -1)
        B1 = np.stack([b[:, 0], hb + top, b[:, 1]], -1)
        d = b - a
        ln = np.hypot(d[:, 0], d[:, 1]) + 1e-9
        f = 0.62 + 0.38 * (0.5 + 0.5 * ((-d[:, 1] / ln) * SUN[0] + (d[:, 0] / ln) * SUN[1]))
        bins.quads(section, (a + b) / 2, A0, B0, B1, A1, shade(np.broadcast_to(colour, (len(a), 3)), f * 0.85))


def drape_binned(bins: Bins, section: str, g, H: Heightfield, lift: float, colour, cell: float = 8.0) -> None:
    for piece in lattice_pieces(g, cell):
        c = piece.representative_point()
        t = int(bins.of(c.x, c.y))
        if t >= 0:
            bins.mesh(t, section).drape(piece, H, lift, colour, cell=1e9)


# ---- roads ---------------------------------------------------------------------------------------------------------
def road_class(p: dict) -> str:
    if p["kind"] == "roadway":
        return "freeway"
    if not G.drawn_as_road(p):
        return "path"
    if p.get("road") == "service" or p.get("osm_highway") == "service":
        return "service"
    return "road"


def road_items(streets: list, roadways: list, levels: dict) -> list[dict]:
    """Each road to draw: its line every 8 m (or the solver's every 10 m), its heights, width and pavements."""
    items = []
    for seq, f in roadways + streets:
        p = f["properties"]
        c = np.asarray(f["geometry"]["coordinates"], dtype=np.float64)
        if c.ndim != 2 or len(c) < 2:
            continue
        cls = road_class(p)
        w = G.road_width(p)
        lf, lb = G.lanes_of(p)
        lane_w = float(p.get("lane_width_m") or (3.6 if p["kind"] == "roadway" else 3.2))
        carriage = min(w, (lf + lb) * lane_w) if p["kind"] == "street" else w - 2.4
        it = {"seq": seq, "p": p, "cls": cls, "w": w, "carriage": max(carriage, 2.5), "c02": bool(p.get("c02")),
              "kind": p["kind"], "deck": p.get("deck")}
        L = levels.get(seq)
        if L is not None:
            it.update(xz=L["xz"], y=L["y"], base=L["base"], bridge=L["bridge"], tunnel=L["tunnel"], solved=True)
            it["pinned"] = L.get("pinned")
            if L.get("width"):
                it["w"] = it["carriage"] = float(L["width"])  # C05: a bridge deck's published width
        else:
            it.update(xz=G.resample(c, 8.0), solved=False, bridge=False, tunnel=False)
        it["pave"] = float(p.get("pavement_m") or 0.0) if (p["kind"] == "street" and cls in ("road",)) else 0.0
        items.append(it)
    return items


def raised(it: dict) -> bool:
    """A bridge, a tunnel, or a road the solver lifted more than 1.5 m: not on the ground for a walker."""
    return it["solved"] and (it["bridge"] or it["tunnel"] or float((it["y"] - it["base"]).max()) > 1.5)


def road_heights(it: dict, H: Heightfield, pts: np.ndarray, lift: float) -> np.ndarray:
    """Heights at points offset from a road's line (same count as its vertices): solved roads flat across at their
 level (on the ground plus their lift where they are not a bridge or tunnel), others on the ground."""
    if not it["solved"]:
        return H(pts[:, 0], pts[:, 1]) + lift
    if it["bridge"] or it["tunnel"] or (it.get("pinned") is not None and it["pinned"].any()):
        return it["y"] + lift  # a bridge, a tunnel, or a real bridge's deck at its published heights (C05)
    xz = it["xz"]
    return H(xz[:, 0], xz[:, 1]) + (it["y"] - it["base"]) + lift


def draw_roads(bins: Bins, items: list, H: Heightfield, kerb: float, nodes_trim: dict) -> dict:
    counts = {"ribbons": 0, "bridge_m": 0.0, "tunnel_m": 0.0, "piers": 0, "pavement_ribbons": 0}
    for it in items:
        xz = it["xz"]
        n = G.normals(xz)
        hw = it["w"] / 2
        mid = (xz[:-1] + xz[1:]) / 2
        if it["c02"] and it["kind"] == "street":
            pass  # C02's own road outlines are drawn instead
        else:
            col = COLOUR["freeway"] if it["cls"] == "freeway" else COLOUR[it["cls"]]
            L, R = G.ribbon(xz, -hw, hw, n)
            yL, yR = road_heights(it, H, L, 0.0), road_heights(it, H, R, 0.0)
            yC = road_heights(it, H, xz, 0.0)
            PL, PC, PR = (np.stack([q[:, 0], y, q[:, 1]], -1) for q, y in ((L, yL), (xz, yC), (R, yR)))
            bins.quads("roads", mid, PL[:-1], PL[1:], PC[1:], PC[:-1], col)
            bins.quads("roads", mid, PC[:-1], PC[1:], PR[1:], PR[:-1], col)
            counts["ribbons"] += 1
            high = it["solved"] and (it["bridge"] or float((it["y"] - H(xz[:, 0], xz[:, 1])).max()) > 1.5)
            if high and not it["tunnel"]:
                g = H(xz[:, 0], xz[:, 1])
                up = yC - g
                seg_up = (up[:-1] + up[1:]) / 2 > 1.5
                if seg_up.any():
                    t = 1.4
                    for edge, y in ((PL, yL), (PR, yR)):
                        lo = edge.copy()
                        lo[:, 1] -= t
                        bins.quads("roads", mid[seg_up], edge[:-1][seg_up], edge[1:][seg_up], lo[1:][seg_up],
                                   lo[:-1][seg_up], COLOUR["deck_side"])
                    lL, lR = PL.copy(), PR.copy()
                    lL[:, 1] -= t
                    lR[:, 1] -= t
                    bins.quads("roads", mid[seg_up], lL[:-1][seg_up], lR[:-1][seg_up], lR[1:][seg_up],
                               lL[1:][seg_up], COLOUR["deck_under"])
                    counts["bridge_m"] += float(np.hypot(*np.diff(xz, axis=0).T)[seg_up].sum())
                    # simple piers every 30 m where the deck is more than 3 m up: a square column under each edge;
                    # an upper deck's stand on the deck below it (the Bay Bridge's west span)
                    s = G.along(xz)
                    gap = float(CTX["c3"]["deck_gap_m"])
                    for sp in np.arange(15.0, s[-1] - 5, 30.0):
                        j = int(np.searchsorted(s, sp))
                        j = min(max(j, 1), len(xz) - 1)
                        if up[j] < 3.0 or (it.get("pinned") is not None and it["pinned"][j]):
                            continue  # a real bridge (C05) stands on its own piers (bridges.py)
                        q, nn = xz[j], n[j] / max(1e-6, float(np.hypot(*n[j])))
                        u = np.array([nn[1], -nn[0]])
                        if it["deck"] == "upper":
                            foot = yC[j] - gap
                        else:
                            foot = min(g[j], 0.0) - 2.0 if g[j] <= 0.05 else g[j] - SINK - 0.5
                        top = yC[j] - t
                        for side in (-1.0, 1.0):
                            c = q + nn * side * max(0.8, hw - 1.0)
                            corners = [c - u * 0.6 - nn * 0.6, c + u * 0.6 - nn * 0.6, c + u * 0.6 + nn * 0.6, c - u * 0.6 + nn * 0.6]
                            A0 = np.array([[c0[0], foot, c0[1]] for c0 in corners])
                            B0 = np.roll(A0, -1, axis=0)
                            A1, B1 = A0.copy(), B0.copy()
                            A1[:, 1] = B1[:, 1] = top
                            bins.quads("roads", np.repeat(q[None], 4, 0), A0, B0, B1, A1, COLOUR["pier"])
                        counts["piers"] += 1
            if it["tunnel"]:
                hi = 5.8
                for edge, y, side in ((L, yL, -1), (R, yR, 1)):
                    e = edge + n * (0.5 * side)
                    lo = np.stack([e[:, 0], y, e[:, 1]], -1)
                    up_ = lo.copy()
                    up_[:, 1] += hi
                    bins.quads("roads", mid, lo[:-1], lo[1:], up_[1:], up_[:-1], COLOUR["tunnel"])
                eL, eR = L - n * 0.5, R + n * 0.5
                cL = np.stack([eL[:, 0], yL + hi, eL[:, 1]], -1)
                cR = np.stack([eR[:, 0], yR + hi, eR[:, 1]], -1)
                bins.quads("roads", mid, cL[:-1], cR[:-1], cR[1:], cL[1:], COLOUR["tunnel"])
                counts["tunnel_m"] += float(np.hypot(*np.diff(xz, axis=0).T).sum())
        # pavements a kerb high, each side, stopping short of the junctions
        if it["pave"] > 0 and not it["c02"] and not it["tunnel"] and not (it["solved"] and it["bridge"]):
            t0, t1 = nodes_trim.get(it["seq"], (0.0, 0.0))
            s = G.along(xz)
            keep = ((s[:-1] + s[1:]) / 2 > t0) & ((s[:-1] + s[1:]) / 2 < s[-1] - t1)
            if keep.any():
                for side in (-1, 1):
                    a, b = G.ribbon(xz, side * hw, side * (hw + it["pave"]), n)
                    ya, yb = road_heights(it, H, a, kerb), road_heights(it, H, b, kerb)
                    Pa, Pb = np.stack([a[:, 0], ya, a[:, 1]], -1), np.stack([b[:, 0], yb, b[:, 1]], -1)
                    bins.quads("roads", mid[keep], Pa[:-1][keep], Pa[1:][keep], Pb[1:][keep], Pb[:-1][keep],
                               COLOUR["pavement"])
                    low = Pa.copy()
                    low[:, 1] -= kerb + SINK * 0.5
                    bins.quads("roads", mid[keep], low[:-1][keep], low[1:][keep], Pa[1:][keep], Pa[:-1][keep],
                               COLOUR["kerb"])
                counts["pavement_ribbons"] += 1
    return counts


def draw_lanes(bins: Bins, items: list, H: Heightfield) -> int:
    n_lines = 0
    for it in items:
        p = it["p"]
        freeway = it["cls"] == "freeway"
        if it["cls"] in ("path", "service") or it["tunnel"]:
            continue
        if p["kind"] == "street" and (p.get("road") or p.get("osm_highway")) in NO_MARKINGS and p.get("lanes_source") != "osm":
            continue
        marks = G.markings(p, it["carriage"], freeway)
        if not marks:
            continue
        xz = it["xz"]
        n = G.normals(xz)
        s = G.along(xz)
        mid = (xz[:-1] + xz[1:]) / 2
        dash = G.dashes(s)
        for off, kind in marks:
            offs = [off - 0.11, off + 0.11] if kind == "yellow2" else [off]
            col = COLOUR["yellow"] if kind.startswith("yellow") else COLOUR["white"]
            keep = dash if kind == "dash" else np.ones(len(mid), dtype=bool)
            for o in offs:
                a, b = G.ribbon(xz, o - 0.06, o + 0.06, n)
                ya, yb = road_heights(it, H, a, 0.03), road_heights(it, H, b, 0.03)
                Pa, Pb = np.stack([a[:, 0], ya, a[:, 1]], -1), np.stack([b[:, 0], yb, b[:, 1]], -1)
                bins.quads("lanes", mid[keep], Pa[:-1][keep], Pa[1:][keep], Pb[1:][keep], Pb[:-1][keep], col)
                n_lines += 1
    return n_lines


# ---- buildings -----------------------------------------------------------------------------------------------------
def draw_buildings(bins: Bins, footprints: list, parts: list, H: Heightfield, tall_m: float) -> tuple[dict, list]:
    parts_of: dict = {}
    for seq, f in parts:
        p = f["properties"]
        if p.get("footprint_id"):
            parts_of.setdefault(str(p["footprint_id"]), []).append(f)
    counts = {"footprints": 0, "parts": 0, "walls": 0, "roofs": 0, "containers": 0}
    listing = []
    # OSM maps some complexes as one building with others inside it (San Jose City Hall): the outer one is drawn
    # 0.2 m inside its outline, so walls the two share do not flicker
    geoms = [as_geom(f["geometry"]) for _, f in footprints]
    containers = set()
    if geoms:
        inner = shapely.points(np.array([g.representative_point().coords[0] if not g.is_empty else (0.0, 0.0)
                                         for g in geoms]).reshape(-1, 2))
        point_i, holder_i = shapely.STRtree(geoms).query(inner, predicate="within")
        containers = {int(h) for i, h in zip(point_i, holder_i) if h != i}

    def prism(m: Mesh, g, ground, base_y, lo, hi, wall, roof, floating=False):
        c = tame(srgb(wall or "#b8ad9c"))
        r = tame(srgb(roof)) if roof else shade(c[None], 1.08)[0]
        for ring in rings_of(g):
            counts["walls"] += m.walls(ring, base_y if not floating else ground + lo, ground + hi, c, sun=SUN,
                                       low=0.8, high=1.0)
        counts["roofs"] += m.cap(g, ground + hi, r)
        if floating:
            m.cap(g, ground + lo, shade(c[None], 0.7)[0], down=True)

    for fi, (seq, f) in enumerate(footprints):
        p = f["properties"]
        g = geoms[fi]
        if g.is_empty:
            continue
        cen = g.centroid
        t = int(bins.of(cen.x, cen.y))
        if t < 0:
            continue
        if fi in containers:
            shrunk = g.buffer(-0.2, join_style="mitre")
            if not shrunk.is_empty:
                g = shrunk
                counts["containers"] += 1
        m = bins.mesh(t, "buildings")
        polys = polygons(g)
        if not polys:
            continue
        ring = np.concatenate([np.asarray(q.exterior.coords) for q in polys])
        ground = float(H(cen.x, cen.y))
        base_y = float(H(ring[:, 0], ring[:, 1]).min()) - 0.6
        top = float(p.get("height_m") or 3.0)
        mine = parts_of.get(str(p.get("id")), []) + (parts_of.get(str(p.get("osm_id")), []) if p.get("osm_id") else [])
        cover = 0.0
        pu = None
        if mine:
            pu = shapely.union_all([as_geom(q["geometry"]) for q in mine])
            cover = g.intersection(pu).area / max(g.area, 1e-6)
        wall, roof = p.get("colour"), p.get("roof_colour")
        if cover < 0.5:
            prism(m, g, ground, base_y, 0.0, top, wall, roof)
        else:
            ground_tops = [float(q["properties"].get("height_m") or top) for q in mine
                           if (q["properties"].get("min_height_m") or 0) < 1.0]
            rest = g.difference(pu)
            if rest.area > 4.0 and rest.area > 0.02 * g.area:
                prism(m, rest, ground, base_y, 0.0, min(ground_tops) if ground_tops else top, wall, roof)
        tallest = top
        for q in mine:
            qp = q["properties"]
            lo = float(qp.get("min_height_m") or 0.0)
            hi = float(qp.get("height_m") or top)
            if hi <= lo + 0.2:
                continue
            prism(m, as_geom(q["geometry"]), ground, base_y, lo, hi, qp.get("colour") or wall, None, floating=lo >= 1.0)
            counts["parts"] += 1
            tallest = max(tallest, hi)
        counts["footprints"] += 1
        if p.get("name") or tallest >= 30.0:
            listing.append([str(p.get("id") or p.get("osm_id")), p.get("name") or "", round(cen.x, 2), round(cen.y, 2),
                            round(ground, 2), round(ground + tallest, 2), round(top, 2)])
    return counts, listing


# ---- the far view of a block -----------------------------------------------------------------------------------------
def greedy_rects(label: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    """Rectangles (k0, i0, k1, i1, label) covering the cells with the same label > 0, greedily, row-major."""
    nz, nx = label.shape
    used = np.zeros(label.shape, dtype=bool)
    out = []
    for k in range(nz):
        for i in range(nx):
            v = label[k, i]
            if v <= 0 or used[k, i]:
                continue
            i1 = i
            while i1 + 1 < nx and label[k, i1 + 1] == v and not used[k, i1 + 1]:
                i1 += 1
            k1 = k
            while k1 + 1 < nz and np.all(label[k1 + 1, i:i1 + 1] == v) and not used[k1 + 1, i:i1 + 1].any():
                k1 += 1
            used[k:k1 + 1, i:i1 + 1] = True
            out.append((k, i, k1, i1, int(v)))
    return out


def columns(m: Mesh, x0: float, z0: float, cell: float, top: np.ndarray, colour: np.ndarray, ground: np.ndarray) -> int:
    """Building columns over a grid of cells (top NaN where none): tops merged into rectangles where the same height
 and colour, walls where a neighbour is lower."""
    nz, nx = top.shape
    have = np.isfinite(top)
    if not have.any():
        return 0
    q_top = np.where(have, np.round(np.nan_to_num(top) / 1.5), -1).astype(np.int64)
    q_col = np.round(colour * 12).astype(np.int64)
    keys = np.where(have, q_top * 10 ** 6 + q_col[..., 0] * 10 ** 4 + q_col[..., 1] * 100 + q_col[..., 2] + 1, 0)
    _, lab = np.unique(keys, return_inverse=True)
    lab = np.where(have, lab.reshape(keys.shape) + 1, 0)
    n = 0
    for k0, i0, k1, i1, _ in greedy_rects(lab):
        y = float(q_top[k0, i0] * 1.5)
        c = shade(colour[k0, i0][None], 1.08)[0]
        xa, xb, za, zb = x0 + i0 * cell, x0 + (i1 + 1) * cell, z0 + k0 * cell, z0 + (k1 + 1) * cell
        n += m.add(orient(np.array([[[xa, y, za], [xb, y, zb], [xb, y, za]], [[xa, y, za], [xa, y, zb], [xb, y, zb]]])), c)
    # walls on each cell edge whose neighbour is lower
    T = np.where(have, q_top * 1.5, -1e9)
    for dk, di, nx_, nz_ in ((0, 1, 1, 0), (0, -1, -1, 0), (1, 0, 0, 1), (-1, 0, 0, -1)):
        nb = np.full(T.shape, -1e9)
        ks = slice(max(dk, 0), nz + min(dk, 0))
        is_ = slice(max(di, 0), nx + min(di, 0))
        ks0 = slice(max(-dk, 0), nz + min(-dk, 0))
        is0 = slice(max(-di, 0), nx + min(-di, 0))
        nb[ks0, is0] = T[ks, is_]
        need = have & (nb < T - 0.5)
        kk, ii = np.nonzero(need)
        if not len(kk):
            continue
        hi = T[kk, ii]
        lo = np.maximum(nb[kk, ii], ground[kk, ii] - 2.0)
        cx0 = x0 + ii * cell
        cz0 = z0 + kk * cell
        if di == 1:
            a = np.stack([cx0 + cell, cz0], 1); b = np.stack([cx0 + cell, cz0 + cell], 1)
        elif di == -1:
            a = np.stack([cx0, cz0 + cell], 1); b = np.stack([cx0, cz0], 1)
        elif dk == 1:
            a = np.stack([cx0 + cell, cz0 + cell], 1); b = np.stack([cx0, cz0 + cell], 1)
        else:
            a = np.stack([cx0, cz0], 1); b = np.stack([cx0 + cell, cz0], 1)
        f = 0.62 + 0.38 * (0.5 + 0.5 * (nx_ * SUN[0] + nz_ * SUN[1]))
        c = shade(colour[kk, ii], np.full(len(kk), f))
        A0 = np.stack([a[:, 0], lo, a[:, 1]], -1); B0 = np.stack([b[:, 0], lo, b[:, 1]], -1)
        A1 = np.stack([a[:, 0], hi, a[:, 1]], -1); B1 = np.stack([b[:, 0], hi, b[:, 1]], -1)
        n += m.quads(A0, B0, B1, A1, shade(c, np.full(len(kk), 0.85)), c)
    return n


def coarse_ground(H: Heightfield, bx: tuple, step: float, waters: list, parks: list) -> tuple[np.ndarray, np.ndarray]:
    x0, z0, x1, z1 = bx
    X, Z = np.meshgrid(np.arange(x0, x1 + 1e-6, step), np.arange(z0, z1 + 1e-6, step))
    Y = H(X, Z)
    col = land_colour(Y)
    col[in_any(parks, X, Z)] = COLOUR["park"]
    wet = in_any([g for g, _, _ in waters], X, Z) | (np.abs(Y) < 0.02)
    col[wet] = COLOUR["water"]
    f = hillshade(H, X, Z, d=step / 2, strength=3.0, lo=0.68, hi=1.18)
    f[wet] = 1.0
    return Y, shade(col.reshape(-1, 3), f.ravel()).reshape(col.shape)


def grid_mesh(m: Mesh, x0: float, z0: float, step: float, Y: np.ndarray, col: np.ndarray, skirt: float = 20.0) -> None:
    nz, nx = Y.shape
    X, Z = np.meshgrid(x0 + np.arange(nx) * step, z0 + np.arange(nz) * step)
    P = np.stack([X, Y, Z], -1)
    a, b, c, d = P[:-1, :-1], P[:-1, 1:], P[1:, 1:], P[1:, :-1]
    ca, cb, cc, cd = col[:-1, :-1], col[:-1, 1:], col[1:, 1:], col[1:, :-1]
    m.add(np.concatenate([np.stack([a, d, c], 2).reshape(-1, 3, 3), np.stack([a, c, b], 2).reshape(-1, 3, 3)]),
          np.concatenate([np.stack([ca, cd, cc], 2).reshape(-1, 3, 3), np.stack([ca, cc, cb], 2).reshape(-1, 3, 3)]))
    for edge, ce in ((P[0], col[0]), (P[-1], col[-1]), (P[:, 0], col[:, 0]), (P[:, -1], col[:, -1])):
        lowp = edge.copy()
        lowp[:, 1] -= skirt
        m.quads(edge[:-1], edge[1:], lowp[1:], lowp[:-1], shade(ce[:-1], 0.8))


def building_raster(H: Heightfield, bx: tuple, cell: float, footprints: list, tall_m: float):
    """Columns over the block: each cell sampled every 8 m; a cell is built when a third of its samples fall in
 buildings (not the tall ones, drawn by their outline), its top the samples' mean roof, its colour their mean."""
    x0, z0, x1, z1 = bx
    sub = 8.0
    xs = np.arange(x0 + sub / 2, x1, sub)
    zs = np.arange(z0 + sub / 2, z1, sub)
    X, Z = np.meshgrid(xs, zs)
    geoms, tops, cols, tall = [], [], [], []
    for seq, f in footprints:
        p = f["properties"]
        g = as_geom(f["geometry"])
        if g.is_empty:
            continue
        h = float(p.get("height_m") or 3.0)
        c = srgb(p["roof_colour"]) if p.get("roof_colour") else tame(srgb(p.get("colour") or "#b8ad9c"))
        if h >= tall_m:
            cen = g.centroid
            if x0 <= cen.x < x1 and z0 <= cen.y < z1:
                tall.append((g, h, tame(srgb(p.get("colour") or "#b8ad9c")), c, float(H(cen.x, cen.y))))
            continue
        geoms.append(g)
        tops.append(h)
        cols.append(c)
    n = int(round((x1 - x0) / cell))
    per = int(round(cell / sub))
    top = np.full((n, n), np.nan)
    colour = np.zeros((n, n, 3))
    if geoms:
        tree = shapely.STRtree(geoms)
        pts = shapely.points(X.ravel(), Z.ravel())
        pi, gi = tree.query(pts, predicate="within")
        h = np.full(X.size, np.nan)
        c = np.zeros((X.size, 3))
        h[pi] = np.asarray(tops)[gi]
        c[pi] = np.asarray(cols)[gi]
        h = h.reshape(X.shape)
        c = c.reshape(X.shape + (3,))
        hh = h.reshape(n, per, n, per)
        cov = np.isfinite(hh).mean(axis=(1, 3))
        with np.errstate(all="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            mean_h = np.nanmean(hh.transpose(0, 2, 1, 3).reshape(n, n, -1), axis=2)
        built = cov >= 0.33
        cc = c.reshape(n, per, n, per, 3).sum(axis=(1, 3)) / np.maximum(1, np.isfinite(hh).sum(axis=(1, 3)))[..., None]
        gx, gz = np.meshgrid(x0 + (np.arange(n) + 0.5) * cell, z0 + (np.arange(n) + 0.5) * cell)
        gnd = H(gx, gz)
        top = np.where(built, gnd + np.nan_to_num(mean_h), np.nan)
        colour = cc
    gx, gz = np.meshgrid(x0 + (np.arange(n) + 0.5) * cell, z0 + (np.arange(n) + 0.5) * cell)
    return top, colour, H(gx, gz), tall


def tall_prisms(m: Mesh, tall: list) -> int:
    n = 0
    for g, h, wall, roof, ground in tall:
        g = g.simplify(1.5)
        for ring in rings_of(g):
            n += m.walls(ring, ground - 2.0, ground + h, wall, sun=SUN, low=0.8, high=1.0)
        n += m.cap(g, ground + h, roof)
    return n


def mid_freeways(m: Mesh, items: list, H: Heightfield, bx: tuple) -> int:
    n = 0
    x0, z0, x1, z1 = bx
    for it in items:
        if it["cls"] != "freeway":
            continue
        xz = it["xz"]
        step = max(1, int(40 / 8))
        idx = np.unique(np.r_[np.arange(0, len(xz), step), len(xz) - 1])
        sub = {**it, "xz": xz[idx]}
        if it["solved"]:
            sub["y"], sub["base"] = it["y"][idx], it["base"][idx]
        c = sub["xz"]
        mid = (c[:-1] + c[1:]) / 2
        keep = (mid[:, 0] >= x0) & (mid[:, 0] < x1) & (mid[:, 1] >= z0) & (mid[:, 1] < z1)
        if not keep.any() or len(c) < 2:
            continue
        L, R = G.ribbon(c, -it["w"] * 0.65, it["w"] * 0.65)
        yL = road_heights(sub, H, L, 1.2)
        yR = road_heights(sub, H, R, 1.2)
        PL, PR = np.stack([L[:, 0], yL, L[:, 1]], -1), np.stack([R[:, 0], yR, R[:, 1]], -1)
        n += m.quads(PL[:-1][keep], PL[1:][keep], PR[1:][keep], PR[:-1][keep], COLOUR["freeway"])
    return n


# ---- markers -------------------------------------------------------------------------------------------------------
def thing_items(markers: list, H: Heightfield, bx: tuple, kerb: float, streets: list) -> dict:
    """Street things in the block with their height and the way they face (radians, a model's +z turned to face
 (sin, cos)): signals moved from the junction's middle to a corner, facing it; stop and yield signs to the
 kerb on their side, facing along the street; trees and furniture where the map has them."""
    x0, z0, x1, z1 = bx
    lines, widths = [], []
    for seq, f in streets:
        c = f["geometry"]["coordinates"]
        if len(c) >= 2:
            lines.append(shapely.LineString(c))
            widths.append(G.road_width(f["properties"]))
    tree = shapely.STRtree(lines) if lines else None
    out: dict = {}
    for seq, f in markers:
        p = f["properties"]
        x, z = f["geometry"]["coordinates"][:2]
        if not (x0 <= x < x1 and z0 <= z < z1):
            continue
        kind = p.get("marker") or p["kind"]
        if kind in ("person", "car"):
            continue
        if kind == "furniture":
            kind = {"bench": "bench", "street_lamp": "lamp", "waste_basket": "litter", "fire_hydrant": "hydrant",
                    "post_box": "mailbox", "bus_stop": "bus_stop", "bicycle_parking": "bike_rack",
                    "drinking_water": "fountain", "recycling": "litter"}.get(p.get("what"))  # no kit piece for the 4 telephones
            if not kind:
                continue
        yaw = 0.0
        if tree is not None and kind in ("signal", "stop_sign", "give_way", "hydrant", "bus_stop"):
            near = tree.query(Point(x, z).buffer(14.0))
            if len(near):
                ds = [lines[j].distance(Point(x, z)) for j in near]
                j = int(near[int(np.argmin(ds))])
                ln = lines[j]
                q = ln.interpolate(ln.project(Point(x, z)))
                s = ln.project(q)
                q2 = ln.interpolate(min(ln.length, s + 1.0))
                q1 = ln.interpolate(max(0.0, s - 1.0))
                u = np.array([q2.x - q1.x, q2.y - q1.y])
                u /= max(1e-9, float(np.hypot(*u)))
                nrm = np.array([-u[1], u[0]])
                hw = widths[j] / 2
                if kind == "signal":
                    # to the corner: out from the middle of the crossing along the bisector of the two nearest roads
                    others = [k for k in near if k != j and lines[k].distance(Point(x, z)) < 12]
                    v = nrm
                    if others:
                        lo = lines[int(others[0])]
                        qo = lo.interpolate(lo.project(Point(x, z)))
                        so = lo.project(qo)
                        a = lo.interpolate(min(lo.length, so + 1.0))
                        b = lo.interpolate(max(0.0, so - 1.0))
                        w2 = np.array([a.x - b.x, a.y - b.y])
                        w2 /= max(1e-9, float(np.hypot(*w2)))
                        v = u + w2
                        v = v / max(1e-6, float(np.hypot(*v)))
                        hw = max(hw, widths[int(others[0])] / 2)
                    cx, cz = x, z
                    x, z = x + v[0] * (hw * 1.25 + 1.5), z + v[1] * (hw * 1.25 + 1.5)
                    yaw = math.atan2(cx - x, cz - z)
                elif kind in ("stop_sign", "give_way"):
                    side = 1.0 if (x - q.x) * nrm[0] + (z - q.y) * nrm[1] >= 0 else -1.0
                    x, z = q.x + nrm[0] * side * (hw + 0.8), q.y + nrm[1] * side * (hw + 0.8)
                    yaw = math.atan2(-u[0] * side, -u[1] * side)
                else:
                    yaw = math.atan2(q.x - x, q.y - z)
        y = float(H(x, z)) + kerb
        out.setdefault(kind, []).append([round(x, 2), round(y, 2), round(z, 2), round(yaw, 3)])
    return out


def life_items(markers: list, H: Heightfield, bx: tuple, kerb: float, levels: dict, roadways: list) -> tuple[list, list]:
    x0, z0, x1, z1 = bx
    pts, ys, decks = [], [], []
    for seq, f in roadways:
        L = levels.get(seq)
        if L is None:
            continue
        pts.append(L["xz"])
        ys.append(L["y"])
        decks.append(np.full(len(L["y"]), str(L.get("deck"))))
    P = np.concatenate(pts) if pts else np.zeros((0, 2))
    Y = np.concatenate(ys) if ys else np.zeros(0)
    D = np.concatenate(decks) if decks else np.zeros(0, dtype=str)
    people, cars = [], []
    for seq, f in markers:
        p = f["properties"]
        kind = p.get("marker")
        if kind not in ("person", "car"):
            continue
        x, z = f["geometry"]["coordinates"][:2]
        if not (x0 <= x < x1 and z0 <= z < z1):
            continue
        y = float(H(x, z))
        if kind == "person":
            people.append({"id": p["id"], "at": [round(x, 2), round(z, 2)], "y": round(y + kerb, 2),
                           "heading": round((zlib.crc32(str(p["id"]).encode()) % 3600) / 10.0, 1)})  # the map gives none: seeded by id
            continue
        if p.get("roadway") and len(P):
            d = np.hypot(P[:, 0] - x, P[:, 1] - z)
            if p.get("deck"):
                d = np.where(D == str(p["deck"]), d, d + 1e3)
            j = int(np.argmin(d))
            if d[j] < 15:
                y = max(y, float(Y[j]))
        cars.append({"id": p["id"], "at": [round(x, 2), round(z, 2)], "y": round(y, 2),
                     "heading": p.get("heading_deg") or 0.0, "street": p.get("street"), "deck": p.get("deck")})
    return people, cars


def far_view(key, bx: tuple, H: Heightfield, waters: list, parks: list, items: list, footprints: list, c3: dict,
             stage: int, out_dir: Path) -> dict:
    """The block's far view (``mid/<i>_<k>.bin``: its ground every 64 m, from stage 2 its freeways, from stage 3 its
 buildings as columns and its towers), and its coarse copy for the far tiles (``far.py``)."""
    x0, z0, x1, z1 = bx
    mid = TileFile((x0, z0), {"tile": [6, key[0], key[1]], "box": list(bx)})
    step_m = float(c3["mid_cell_m"]) * 2
    Yg, Cg = coarse_ground(H, bx, step_m, waters, parks)
    gm = Mesh()
    grid_mesh(gm, x0, z0, step_m, Yg, Cg)
    nxm = Yg.shape[1]
    mid.array("heights", np.clip(np.round(Yg * 100), -32000, 32000).astype(np.int16),
              {"x0": x0, "z0": z0, "cell": step_m, "nx": nxm, "nz": nxm, "scale": 0.01})
    mid.mesh("ground", gm)
    coarse = {"ground": Yg.astype(np.float32), "ground_colour": Cg.astype(np.float32)}
    if stage >= 2:
        fm = Mesh()
        mid_freeways(fm, items, H, bx)
        if fm.n:
            mid.mesh("roads", fm)
    if stage >= 3:
        top, colour, gnd, tall = building_raster(H, bx, float(c3["mid_cell_m"]), footprints, float(c3["tall_m"]))
        bm = Mesh()
        columns(bm, x0, z0, float(c3["mid_cell_m"]), top, colour, gnd)
        tall_prisms(bm, tall)
        if bm.n:
            mid.mesh("buildings", bm)
        coarse.update(top=top.astype(np.float32), colour=colour.astype(np.float32), cell_ground=gnd.astype(np.float32),
                      tall=[(np.asarray(g.simplify(4.0).exterior.coords).tolist() if isinstance(g.simplify(4.0), Polygon) else None,
                             h, w.tolist(), r.tolist(), gy) for g, h, w, r, gy in tall])
    mid_bytes = mid.write(out_dir / "mid" / f"{key[0]}_{key[1]}.bin")
    out = {"t": [6, key[0], key[1]], "box": list(bx), "bytes": mid_bytes,
           "tris": {s: e["triangles"] for s, e in mid.header["sections"].items() if "triangles" in e}}
    (CTX["work"] / "coarse").mkdir(parents=True, exist_ok=True)
    (CTX["work"] / "coarse" / f"{key[0]}_{key[1]}.pkl").write_bytes(pickle.dumps(coarse))
    return out


# ---- the block ------------------------------------------------------------------------------------------------------
def build_block(key: tuple[int, int]) -> dict:
    c3, stage, grid = CTX["c3"], CTX["stage"], CTX["grid"]
    out_dir: Path = CTX["out"]
    feats = read_block(CTX["work"], key)
    bx = grid.box(*key)
    x0, z0, x1, z1 = bx
    kerb = float(c3["kerb_m"])
    by: dict = {}
    for seq, f in feats:
        p = f["properties"]
        k = p["kind"]
        if k == "area":
            k = "area:" + str(p.get("area"))
        by.setdefault(k, []).append((seq, f))
    margin = MARGIN
    step8 = float(c3["heightfield_m"][0])
    n8 = int((x1 - x0 + 2 * margin) / step8) + 1
    H = Heightfield(x0 - margin, z0 - margin, step8, smoothed_grid(CTX["dem"], x0 - margin, z0 - margin, step8, n8, n8))
    waters = []
    for seq, f in by.get("water", []):
        g = as_geom(f["geometry"])
        if g.is_empty:
            continue
        lv = CTX["water"].get(seq, {"level": 0.0, "mode": "flat"})
        waters.append((g, lv["level"], lv["mode"]))
    parks = [as_geom(f["geometry"]) for seq, f in by.get("area:park", [])]
    parks = [g for g in parks if not g.is_empty]
    footprints = by.get("footprint", [])
    n_build = 0
    for seq, f in footprints:
        c = f["geometry"]["coordinates"]
        q = c[0][0] if f["geometry"]["type"] == "Polygon" else c[0][0][0]
        if x0 <= q[0] < x1 and z0 <= q[1] < z1:
            n_build += 1
    road_km = sum(float(f["properties"].get("length_m") or 0) for s, f in by.get("street", []) + by.get("roadway", [])) / 1000
    split = n_build >= c3["split_buildings"] or road_km >= c3["split_road_km"]
    size = float(c3["detail_m"]) if split else float(c3["block_m"])
    step = step8 if split else float(c3["heightfield_m"][1])
    bins = Bins(bx, size)
    tile_boxes = [(x0 + (t // bins.n) * size, z0 + (t % bins.n) * size, x0 + (t // bins.n + 1) * size,
                   z0 + (t % bins.n + 1) * size) for t in range(bins.n * bins.n)]
    downtown = [d for d in CTX["downtowns"] if not (d["box"][2] < x0 or d["box"][0] > x1 or d["box"][3] < z0 or d["box"][1] > z1)]
    # stage 1: the ground, the water, the parks (draped a kerb high in the downtowns, where the walker goes)
    cuts = tunnel_cuts(by.get("street", []) + by.get("roadway", []), CTX["levels"]) if stage >= 2 else []
    for t, tb in enumerate(tile_boxes):
        bins.meshes[(t, "ground")] = ground_mesh(H, tb, step, waters, parks, cuts=cuts)
    water_surfaces(bins, tile_boxes, waters, H)
    meta: dict = {"key": list(key), "split": split, "size": size, "buildings_in_block": n_build,
                  "road_km": round(road_km, 1), "counts": {}}
    if downtown:
        for g in parks:
            cut = shapely.clip_by_rect(g, *bx)
            if cut.is_empty or cut.area < 1:
                continue
            if not any(shapely.intersects(cut, box(*d["box"])) for d in downtown):
                continue
            drape_binned(bins, "ground", cut, H, kerb, COLOUR["park"])
            kerbs(bins, "ground", cut, H, kerb, COLOUR["park_edge"])
    items = []
    if stage >= 2:
        streets, roadways = by.get("street", []), by.get("roadway", [])
        items = road_items(streets, roadways, CTX["levels"])
        # the region's streets' junctions: where pavements stop, and (in the downtowns) the crossings
        drawn = [(it["p"], it["xz"], it["w"] / 2) for it in items if it["kind"] == "street" and not it["c02"]]
        on_ground = [(it["p"], it["xz"], it["w"] / 2, raised(it)) for it in items
                     if it["kind"] == "street" and not it["c02"]]
        nodes = G.junctions(drawn)
        tr = G.trims(drawn, nodes)
        seqs = [it["seq"] for it in items if it["kind"] == "street" and not it["c02"]]
        trim = dict(zip(seqs, tr))
        meta["counts"]["roads"] = draw_roads(bins, items, H, kerb, trim)
        # C02's road, pavement and crossing outlines, laid on the ground; a car-free road's outline (Market Street)
        # is a road's, other car-free outlines a path's
        transit = G.road_area_names(streets)
        for kind, lift, col in (("area:road", 0.0, COLOUR["road"]), ("area:toll_plaza", 0.0, COLOUR["toll"]),
                                ("area:pavement", kerb, COLOUR["pavement"])):
            for seq, f in by.get(kind, []):
                g = shapely.clip_by_rect(as_geom(f["geometry"]), *bx)
                if g.is_empty:
                    continue
                c = COLOUR["path"] if (kind == "area:road" and not G.area_is_road(f["properties"], transit)) else col
                drape_binned(bins, "roads", g, H, lift, c)
                if lift > 0:
                    kerbs(bins, "roads", g, H, lift, COLOUR["kerb"])
        crossings = [as_geom(f["geometry"]) for s, f in by.get("area:crossing", [])]
        if downtown:
            boxes = [box(*d["box"]) for d in downtown]
            sj = [e for e in G.crossing_streets(on_ground)
                  if any(shapely.intersects(shapely.LineString(e[1]), b) for b in boxes)]
            crossings += G.junction_crossings(sj, G.junctions(sj))
        stripes = 0
        for g in crossings:
            for bar in G.crossing_stripes(shapely.clip_by_rect(g, *bx)):
                drape_binned(bins, "roads", bar, H, 0.03, COLOUR["stripe"], cell=1e9)
                stripes += 1
        meta["counts"]["stripes"] = stripes
        meta["counts"]["lane_lines"] = draw_lanes(bins, items, H)
    listing = []
    if stage >= 3:
        meta["counts"]["buildings"], listing = draw_buildings(bins, footprints, by.get("part", []), H, c3["tall_m"])
    # the detail tiles' files
    tiles = []
    level = 8 if split else 6
    for t, tb in enumerate(tile_boxes):
        ti = int(round((tb[0] - grid.x0) / size))
        tk = int(round((tb[1] - grid.z0) / size))
        tf = TileFile((tb[0], tb[1]), {"tile": [level, ti, tk], "box": list(tb), "size": size})
        nx = int(round(size / step)) + 1
        hf = H.sub(tb[0], tb[1], step, nx, nx)
        tf.array("heights", hf.cm, {"x0": tb[0], "z0": tb[1], "cell": step, "nx": nx, "nz": nx, "scale": 0.01})
        layers = []
        for sec in ("ground", "roads", "lanes", "buildings"):
            m = bins.meshes.get((t, sec))
            if m is not None and m.n:
                tf.mesh(sec, m)
                layers.append(sec)
        tf.header["buildings"] = [b for b in listing if tb[0] <= b[2] < tb[2] and tb[1] <= b[3] < tb[3]]
        path = out_dir / "tiles" / str(level) / f"{ti}_{tk}.bin"
        nbytes = tf.write(path)
        tiles.append({"t": [level, ti, tk], "box": [round(v, 2) for v in tb], "bytes": nbytes, "layers": layers,
                      "tris": {s: tf.header["sections"][s]["triangles"] for s in layers}})
    meta["tiles"] = tiles
    meta["mid"] = far_view(key, bx, H, waters, parks, items, footprints, c3, stage, out_dir)
    if stage >= 5:
        meta["things"] = thing_items(by.get("marker", []) + by.get("signal", []) + by.get("stop_sign", []) + by.get("give_way", []),
                                     H, bx, kerb, by.get("street", []) + by.get("roadway", []))
    if stage >= 6:
        meta["people"], meta["cars"] = life_items(by.get("marker", []), H, bx, kerb, CTX["levels"], by.get("roadway", []))
    meta["named"] = [b for b in listing if b[1]]
    return meta
