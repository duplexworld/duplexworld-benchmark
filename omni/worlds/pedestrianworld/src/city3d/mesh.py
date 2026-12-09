# merged meshes for the 3D city: draped polygons, prisms and walls, one mesh per layer per tile
"""A ``Meshes`` collects triangles per tile key with a colour per vertex and writes them as one binary file per layer
(positions float32 x3, colours uint8 x4 in linear light, indices uint32) plus their index for ``index.json``.

Light is baked into the colours (the page draws them unlit): ``shade(colour, factor)``. Colours are given in sRGB hex,
as the 2D map writes them, and stored in linear light, which is what three.js expects of vertex colours.

a layer may carry four more floats a vertex (``aux``, written as ``facade`` in the index: the buildings' facade
coordinates, ``src/city3d/facades.py``) and, with them, a second colour a vertex (``plain``, written as ``plain``: the
wall's colour without its facade, which the page shows when the facades are switched off; the colour itself when not
given); vertices that share a position and colour but not these stay apart.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon, box

Heights = Callable[[np.ndarray, np.ndarray], np.ndarray]


def srgb(hex_colour: str) -> np.ndarray:
    h = hex_colour.lstrip("#")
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


class Meshes:
    """Triangles by tile, each vertex with a colour."""

    def __init__(self, tile_m: float):
        self.tile_m = tile_m
        self.pos: dict = defaultdict(list)
        self.col: dict = defaultdict(list)
        self.aux: dict = defaultdict(list)  # four floats a vertex, when a layer has them
        self.plain: dict = defaultdict(list)  # review: the plain colour a vertex, beside the aux

    def key(self, x: float, z: float) -> tuple[int, int]:
        return int(np.floor(x / self.tile_m)), int(np.floor(z / self.tile_m))

    def add(self, key: tuple[int, int], tri_xyz: np.ndarray, colours: np.ndarray, aux: np.ndarray | None = None,
            plain: np.ndarray | None = None) -> None:
        """``tri_xyz`` (n, 3, 3) x, y, z; ``colours`` (n, 3, 3) or (n, 3) or (3,) sRGB 0..1; ``aux`` () (n, 3, 4)
 or (4,) floats a vertex, zeros when not given; ``plain`` (review) colours as ``colours``, the same when
 not given."""
        if len(tri_xyz) == 0:
            return
        a = np.zeros((len(tri_xyz) * 3, 4)) if aux is None else np.broadcast_to(
            np.asarray(aux, dtype=np.float64), (len(tri_xyz), 3, 4)).reshape(-1, 4)
        self.aux[key].append(a)
        c = np.asarray(colours, dtype=np.float64)
        if c.ndim == 1:
            c = np.broadcast_to(c, tri_xyz.shape)
        elif c.ndim == 2:
            c = np.broadcast_to(c[:, None, :], tri_xyz.shape)
        self.pos[key].append(np.asarray(tri_xyz, dtype=np.float64).reshape(-1, 3))
        self.col[key].append(np.asarray(c).reshape(-1, 3))
        self.plain[key].append(self.col[key][-1] if plain is None else
                               np.asarray(plain, dtype=np.float64).reshape(-1, 3))

    def drape(self, g, heights: Heights, lift: float, colour: np.ndarray, cell: float = 25.0,
              hillshade: Callable | None = None) -> int:
        """A polygon laid on the ground ``lift`` metres up, cut by the lattice, into the tile of each piece."""
        n = 0
        for piece in lattice_pieces(g, cell):
            t = triangles(piece)
            if not len(t):
                continue
            xs, zs = t[..., 0], t[..., 1]
            ys = heights(xs, zs) + lift
            xyz = orient(np.stack([xs, ys, zs], axis=-1))
            xs, zs = xyz[..., 0], xyz[..., 2]
            c = np.broadcast_to(colour, xyz.shape).copy()
            if hillshade is not None:
                c = shade(c.reshape(-1, 3), hillshade(xs.ravel(), zs.ravel())).reshape(xyz.shape)
            cx, cz = piece.centroid.x, piece.centroid.y
            self.add(self.key(cx, cz), xyz, c)
            n += len(t)
        return n

    def walls(self, key, ring: np.ndarray, bottom, top, colour: np.ndarray, sun: np.ndarray | None = None,
              low: float = 1.0, high: float = 1.0, keep: np.ndarray | None = None) -> int:
        """Vertical quads along a closed ring (n, 2), from ``bottom`` to ``top`` (scalars or per vertex), facing out of
 the ring's own winding (counter-clockwise in x, z is taken as outside), shaded by the sun when given. ``keep``, one flag a segment (from vertex i to i + 1): only those segments get a quad."""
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
            # rings as rings_of gives them (outer rings clockwise in x, z read as maths axes): outward is (-dz, dx),
            # the side these quads face
            nx, nz = -d[:, 1] / ln, d[:, 0] / ln
            f = 0.62 + 0.38 * (0.5 + 0.5 * (nx * sun[0] + nz * sun[1]))
        base = np.broadcast_to(colour, (len(r), 3))
        lowc, highc = shade(base, f * low), shade(base, f * high)
        cols = np.concatenate([np.stack([lowc, lowc, highc], 1), np.stack([lowc, highc, highc], 1)])
        if keep is not None:
            k = np.asarray(keep, dtype=bool)[:len(r)]
            k2 = np.concatenate([k, k])
            if not k2.any():
                return 0
            tri, cols = tri[k2], cols[k2]
        self.add(key, tri, cols)
        return len(tri)

    def cap(self, key, g, y, colour: np.ndarray, down: bool = False) -> int:
        """A flat face over a polygon at height ``y``, facing up (or down)."""
        t = triangles(g)
        if not len(t):
            return 0
        xyz = np.stack([t[..., 0], np.full(t.shape[:2], y, dtype=np.float64), t[..., 1]], -1)
        xyz = orient(xyz, up=not down)
        self.add(key, xyz, colour)
        return len(t)

    def write(self, path: Path) -> dict:
        """One file: per tile, positions, colours and indices, each 4-byte aligned. Returns the index entries."""
        out, entries, off = [], [], 0
        has_aux = any(np.any(a) for v in self.aux.values() for a in v)
        for key in sorted(self.pos):
            p = np.concatenate(self.pos[key])
            c = np.concatenate(self.col[key])
            q = np.round(p, 3)
            rows = [q, np.round(c, 3)] + ([np.round(np.concatenate(self.aux[key]), 3),
                                           np.round(np.concatenate(self.plain[key]), 3)] if has_aux else [])
            uniq, inv = np.unique(np.concatenate(rows, 1), axis=0, return_inverse=True)
            P = uniq[:, :3].astype(np.float32)
            C = np.concatenate([np.round(linear(uniq[:, 3:6]) * 255), np.full((len(uniq), 1), 255)], 1).astype(np.uint8)
            idx = inv.reshape(-1).astype(np.uint32)
            lo, hi = P.min(0), P.max(0)
            e = {"tile": list(key), "vertices": len(P), "triangles": len(idx) // 3,
                 "box": [round(float(v), 2) for v in (*lo, *hi)]}
            arrays = [("positions", P), ("colours", C), ("indices", idx)]
            if has_aux:
                arrays.append(("facade", uniq[:, 6:10].astype(np.float32)))
                arrays.append(("plain", np.concatenate([np.round(linear(uniq[:, 10:13]) * 255),
                                                        np.full((len(uniq), 1), 255)], 1).astype(np.uint8)))
            for name, arr in arrays:
                b = arr.tobytes()
                e[name] = off
                out.append(b)
                off += len(b)
                pad = (-off) % 4
                if pad:
                    out.append(b"\x00" * pad)
                    off += pad
            entries.append(e)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"".join(out))
        return {"file": path.name, "bytes": off, "tiles": entries,
                "triangles": sum(e["triangles"] for e in entries), "vertices": sum(e["vertices"] for e in entries)}


def orient(xyz: np.ndarray, up: bool = True) -> np.ndarray:
    """Triangles (n, 3, 3) wound so their face looks up (y) or down. In x right, z toward the viewer of a top view,
 three.js counts counter-clockwise seen from the face's side as front."""
    a, b, c = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    ny = (b[:, 2] - a[:, 2]) * (c[:, 0] - a[:, 0]) - (b[:, 0] - a[:, 0]) * (c[:, 2] - a[:, 2])
    flip = (ny < 0) if up else (ny > 0)
    out = xyz.copy()
    out[flip, 1], out[flip, 2] = xyz[flip, 2], xyz[flip, 1]
    return out


def rings_of(g) -> Iterable[np.ndarray]:
    """Each ring of each polygon, outer rings counter-clockwise and holes clockwise as seen from above (y up)."""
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


def union(gs: list):
    return shapely.union_all(np.array(gs, dtype=object)) if gs else Polygon()


def multipolygon(g) -> MultiPolygon:
    return MultiPolygon(polygons(g))
