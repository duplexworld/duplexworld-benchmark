# C04, merged meshes for the 3D city: draped polygons, ribbons, prisms and walls, packed per tile
# Copied from NYC World, commit 9030633 (tag N10-review-fixes), src/city3d/mesh.py, and adapted: one Mesh is one
# layer's section of one tile (positions relative to the tile's corner, so far-away tiles keep their precision), and
# a TileFile packs a tile's sections into one file with a JSON header.
"""A ``Mesh`` collects triangles with a colour per vertex; ``TileFile`` writes a tile's meshes (and any raw arrays,
such as its heightfield) as one binary file:

 uint32 header length | header (JSON, UTF-8) | padding to 4 bytes | the arrays, each 4-byte aligned

The header names each section: ``{"vertices", "triangles", "positions", "colours", "indices", "index", "box"}`` with
byte offsets from the start of the arrays; positions are float32 x, y, z relative to the tile's ``origin`` [x, 0, z],
colours uint8 r, g, b, a in linear light (three.js expects vertex colours linear), indices uint16 or uint32.

Light is baked into the colours (the page draws them unlit): ``shade(colour, factor)``. Colours are given in sRGB, as
the 2D map writes them.
"""
from __future__ import annotations

import json
from typing import Callable

import numpy as np
import shapely
from shapely.geometry import Polygon, box

Heights = Callable[[np.ndarray, np.ndarray], np.ndarray]


# the CSS colour names OSM's colour tags use in the release (C02's parts keep them as named; values from CSS Color
# Module Level 4, W3C), and a grey for anything else
CSS = {"aliceblue": "#f0f8ff", "antiquewhite": "#faebd7", "aqua": "#00ffff", "aquamarine": "#7fffd4",
       "black": "#000000", "blue": "#0000ff", "brown": "#a52a2a", "burlywood": "#deb887", "cornflowerblue": "#6495ed",
       "darkgrey": "#a9a9a9", "darkgray": "#a9a9a9", "darkolivegreen": "#556b2f", "darkorange": "#ff8c00",
       "darksalmon": "#e9967a", "forestgreen": "#228b22", "gainsboro": "#dcdcdc", "goldenrod": "#daa520",
       "gray": "#808080", "green": "#008000", "grey": "#808080", "khaki": "#f0e68c", "lemonchiffon": "#fffacd",
       "lightgoldenrodyellow": "#fafad2", "lightgray": "#d3d3d3", "lightgreen": "#90ee90", "lightgrey": "#d3d3d3",
       "lightseagreen": "#20b2aa", "lightsteelblue": "#b0c4de", "lightyellow": "#ffffe0", "linen": "#faf0e6",
       "mediumblue": "#0000cd", "moccasin": "#ffe4b5", "orange": "#ffa500", "orangered": "#ff4500",
       "palegoldenrod": "#eee8aa", "peru": "#cd853f", "powderblue": "#b0e0e6", "purple": "#800080", "red": "#ff0000",
       "salmon": "#fa8072", "sienna": "#a0522d", "slategray": "#708090", "slategrey": "#708090",
       "steelblue": "#4682b4", "tan": "#d2b48c", "teal": "#008080", "wheat": "#f5deb3", "white": "#ffffff",
       "yellow": "#ffff00"}


def srgb(hex_colour: str) -> np.ndarray:
    name = str(hex_colour).strip().lower().replace(" ", "")
    if not name.startswith("#"):
        hex_colour = CSS.get(name, "#b8ad9c")
    h = hex_colour.lstrip("#")
    if len(h) not in (3, 6) or any(ch not in "0123456789abcdefABCDEF" for ch in h):
        h = "b8ad9c"
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return np.array([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)])


def linear(c: np.ndarray) -> np.ndarray:
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def shade(c: np.ndarray, f) -> np.ndarray:
    """An sRGB colour (rows) times a light factor, clipped."""
    return np.clip(np.asarray(c) * np.asarray(f)[..., None], 0, 1)


def polygons(g) -> list[Polygon]:
    """Every polygon in a geometry (collections flattened, slivers and empties dropped)."""
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g] if g.area > 1e-3 else []
    if hasattr(g, "geoms"):
        out = []
        for p in g.geoms:
            out += polygons(p)
        return out
    return []


def triangles(g) -> np.ndarray:
    """A polygon (holes kept) as triangles, shape (n, 3, 2), by GEOS's constrained Delaunay triangulation."""
    out = []
    for p in polygons(g):
        t = shapely.constrained_delaunay_triangles(p)
        for tri in getattr(t, "geoms", []):
            c = np.asarray(tri.exterior.coords)[:3]
            if len(c) == 3:
                out.append(c)
    return np.array(out).reshape(-1, 3, 2)


def lattice_pieces(g, cell: float) -> list:
    """A polygon cut into the squares of a lattice ``cell`` metres wide, so draped triangles stay short and follow the
 ground between their corners."""
    x0, z0, x1, z1 = g.bounds
    i0, i1 = int(np.floor(x0 / cell)), int(np.floor(x1 / cell))
    k0, k1 = int(np.floor(z0 / cell)), int(np.floor(z1 / cell))
    if i0 == i1 and k0 == k1:
        return [g]
    cells = [box(i * cell, k * cell, (i + 1) * cell, (k + 1) * cell) for i in range(i0, i1 + 1) for k in range(k0, k1 + 1)]
    cut = shapely.intersection(np.array(cells, dtype=object), g)
    return [c for c in cut if not c.is_empty and c.area > 1e-3]


def orient(xyz: np.ndarray, up: bool = True) -> np.ndarray:
    """Triangles (n, 3, 3) wound so their face looks up (y) or down. In x right, z toward the viewer of a top view,
 three.js counts counter-clockwise seen from the face's side as front."""
    a, b, c = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    ny = (b[:, 2] - a[:, 2]) * (c[:, 0] - a[:, 0]) - (b[:, 0] - a[:, 0]) * (c[:, 2] - a[:, 2])
    flip = (ny < 0) if up else (ny > 0)
    out = xyz.copy()
    out[flip, 1], out[flip, 2] = xyz[flip, 2], xyz[flip, 1]
    return out


def rings_of(g):
    """Each ring of each polygon, outer rings and holes wound so ``Mesh.walls`` faces them outward."""
    for p in polygons(g):
        p = shapely.geometry.polygon.orient(p, sign=-1.0)
        yield np.asarray(p.exterior.coords)
        for h in p.interiors:
            yield np.asarray(h.coords)


def as_geom(geom: dict):
    g = shapely.geometry.shape(geom)
    if not g.is_valid:
        g = shapely.make_valid(g)
    return g


class Mesh:
    """Triangles, each vertex with a colour (sRGB 0..1); positions in plan metres (x, y, z)."""

    def __init__(self):
        self.pos: list = []
        self.col: list = []
        self.n = 0

    def add(self, tri_xyz: np.ndarray, colours) -> int:
        """``tri_xyz`` (n, 3, 3) x, y, z; ``colours`` (n, 3, 3) or (n, 3) or (3,) sRGB 0..1."""
        tri_xyz = np.asarray(tri_xyz, dtype=np.float64).reshape(-1, 3, 3)
        if len(tri_xyz) == 0:
            return 0
        c = np.asarray(colours, dtype=np.float64)
        if c.ndim == 1:
            c = np.broadcast_to(c, tri_xyz.shape)
        elif c.ndim == 2:
            c = np.broadcast_to(c[:, None, :], tri_xyz.shape)
        self.pos.append(tri_xyz.reshape(-1, 3))
        self.col.append(np.asarray(c).reshape(-1, 3))
        self.n += len(tri_xyz)
        return len(tri_xyz)

    def quads(self, a, b, c, d, colours_a, colours_b=None) -> int:
        """Quads a-b-c-d (each (n, 3)), split a-b-c and a-c-d; colours per quad for a, b and c, d (or one for all)."""
        a, b, c, d = (np.asarray(v, dtype=np.float64).reshape(-1, 3) for v in (a, b, c, d))
        if not len(a):
            return 0
        ca = np.broadcast_to(np.asarray(colours_a, dtype=np.float64), a.shape)
        cb = ca if colours_b is None else np.broadcast_to(np.asarray(colours_b, dtype=np.float64), a.shape)
        tri = np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])
        col = np.concatenate([np.stack([ca, ca, cb], 1), np.stack([ca, cb, cb], 1)])
        return self.add(tri, col)

    def drape(self, g, heights: Heights, lift: float, colour: np.ndarray, cell: float = 8.0) -> int:
        """A polygon laid on the ground ``lift`` metres up, cut by the lattice so it follows the ground."""
        n = 0
        for piece in lattice_pieces(g, cell):
            t = triangles(piece)
            if not len(t):
                continue
            xs, zs = t[..., 0], t[..., 1]
            ys = heights(xs, zs) + lift
            xyz = orient(np.stack([xs, ys, zs], axis=-1))
            n += self.add(xyz, colour)
        return n

    def walls(self, ring: np.ndarray, bottom, top, colour: np.ndarray, sun: np.ndarray | None = None,
              low: float = 1.0, high: float = 1.0) -> int:
        """Vertical quads along a closed ring (n, 2), from ``bottom`` to ``top`` (scalars or per vertex), facing out
 of the ring as ``rings_of`` winds it, shaded by the sun when given."""
        r = np.asarray(ring, dtype=np.float64)
        bot = np.broadcast_to(np.asarray(bottom, dtype=np.float64), (len(r),))
        tp = np.broadcast_to(np.asarray(top, dtype=np.float64), (len(r),))
        if len(r) > 1 and np.allclose(r[0], r[-1]):
            r, bot, tp = r[:-1], bot[:-1], tp[:-1]
        if len(r) < 2:
            return 0
        a, b = r, np.roll(r, -1, axis=0)
        bb, tb = np.roll(bot, -1), np.roll(tp, -1)
        A0 = np.stack([a[:, 0], bot, a[:, 1]], -1)
        B0 = np.stack([b[:, 0], bb, b[:, 1]], -1)
        A1 = np.stack([a[:, 0], tp, a[:, 1]], -1)
        B1 = np.stack([b[:, 0], tb, b[:, 1]], -1)
        tri = np.concatenate([np.stack([A0, B0, B1], 1), np.stack([A0, B1, A1], 1)])
        f = np.ones(len(r))
        if sun is not None:
            d = b - a
            ln = np.hypot(d[:, 0], d[:, 1]) + 1e-9
            nx, nz = -d[:, 1] / ln, d[:, 0] / ln
            f = 0.62 + 0.38 * (0.5 + 0.5 * (nx * sun[0] + nz * sun[1]))
        base = np.broadcast_to(colour, (len(r), 3))
        lowc, highc = shade(base, f * low), shade(base, f * high)
        cols = np.concatenate([np.stack([lowc, lowc, highc], 1), np.stack([lowc, highc, highc], 1)])
        return self.add(tri, cols)

    def cap(self, g, y, colour: np.ndarray, down: bool = False) -> int:
        """A flat face over a polygon at height ``y``, facing up (or down)."""
        t = triangles(g)
        if not len(t):
            return 0
        xyz = np.stack([t[..., 0], np.full(t.shape[:2], y, dtype=np.float64), t[..., 1]], -1)
        return self.add(orient(xyz, up=not down), colour)

    def pack(self, origin: tuple[float, float]):
        """The deduplicated arrays: positions float32 relative to origin, colours uint8 x4 linear, indices."""
        if not self.pos:
            return None
        p = np.concatenate(self.pos)
        c = np.concatenate(self.col)
        p = p - np.array([origin[0], 0.0, origin[1]])
        q = np.round(p * 500).astype(np.int64)  # 2 mm
        cq = np.round(linear(np.clip(c, 0, 1)) * 255).astype(np.int64)
        key = np.concatenate([q, cq], 1)
        uniq, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
        P = (uniq[:, :3] / 500.0).astype(np.float32)
        C = np.concatenate([uniq[:, 3:6], np.full((len(uniq), 1), 255)], 1).astype(np.uint8)
        idx = inv.reshape(-1).astype(np.uint16 if len(uniq) < 65536 else np.uint32)
        lo, hi = P.min(0) + [origin[0], 0, origin[1]], P.max(0) + [origin[0], 0, origin[1]]
        return P, C, idx, [round(float(v), 2) for v in (*lo, *hi)]


class TileFile:
    """One tile's sections (meshes and raw arrays) and its header, written as one file."""

    def __init__(self, origin: tuple[float, float], header: dict | None = None):
        self.origin = origin
        self.header = dict(header or {})
        self.header["origin"] = [origin[0], origin[1]]
        self.header["sections"] = {}
        self.blobs: list[bytes] = []
        self.off = 0

    def _put(self, arr: np.ndarray) -> int:
        b = arr.tobytes()
        at = self.off
        self.blobs.append(b)
        self.off += len(b)
        pad = (-self.off) % 4
        if pad:
            self.blobs.append(b"\x00" * pad)
            self.off += pad
        return at

    def mesh(self, name: str, mesh: Mesh, extra: dict | None = None) -> dict | None:
        packed = mesh.pack(self.origin)
        if packed is None:
            return None
        P, C, idx, bx = packed
        e = {"vertices": len(P), "triangles": len(idx) // 3, "box": bx,
             "index": "u16" if idx.dtype == np.uint16 else "u32"}
        e["positions"] = self._put(P)
        e["colours"] = self._put(C)
        e["indices"] = self._put(idx)
        if extra:
            e.update(extra)
        self.header["sections"][name] = e
        return e

    def array(self, name: str, arr: np.ndarray, extra: dict | None = None) -> dict:
        e = {"offset": self._put(arr), "dtype": str(arr.dtype), "shape": list(arr.shape)}
        if extra:
            e.update(extra)
        self.header["sections"][name] = e
        return e

    def write(self, path) -> int:
        h = json.dumps(self.header, separators=(",", ":"), ensure_ascii=False).encode()
        h += b" " * ((-(len(h) + 4)) % 4)
        data = np.uint32(len(h)).tobytes() + h + b"".join(self.blobs)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return len(data)
