# cut an NDJSON map (plan metres) into a pyramid of square tiles, gzipped JSON, for a canvas page
"""Tiles are squares in plan metres: level n tiles are size0 / 2^n on a side, counted from the grid's north-west
corner (x0, z0): tile (i, j) covers x0 + i s .. x0 + (i + 1) s east and z0 + j s .. z0 + (j + 1) s south.

A feature goes on the levels from its `_z` property (default: the first level) up. On each level but the last its
lines and outlines are simplified to half a pixel of a 512-pixel tile and only the properties named in low_props
are kept; the last level keeps every vertex and property. A feature that crosses tiles is cut to each tile grown
by a margin (so a page that clips each tile to its square draws strokes whole across the seams); points and
features inside one tile are kept whole.

Each tile is <level>/<i>_<j>.json.gz, gzipped JSON {"f": [[type, coordinates, properties], ...]} with type 1
Point, 2 LineString, 3 Polygon, 4 MultiPolygon, 5 MultiLineString, in the map's order. index.json lists the
levels, the grid, the tiles written (bytes and features each) and the map's header.
"""
from __future__ import annotations

import gzip
import json
import math
import multiprocessing as mp
import shutil
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import mapping, shape

TYPES = {"Point": 1, "LineString": 2, "Polygon": 3, "MultiPolygon": 4, "MultiLineString": 5}
_G: dict = {}  # shared with the workers (fork): the index of the map's lines


def _open(p: Path):
    return gzip.open(p, "rt") if p.suffix == ".gz" else open(p)


def _bbox(c, b):
    if isinstance(c[0], (int, float)):
        b[0] = min(b[0], c[0]); b[1] = min(b[1], c[1]); b[2] = max(b[2], c[0]); b[3] = max(b[3], c[1])
    else:
        for q in c:
            _bbox(q, b)
    return b


def _index(inp: Path, work: Path):
    """One pass: every feature's line as plain text in work, with its byte offset, length, box and level."""
    header = None
    off, ln, box, z = [], [], [], []
    pos = 0
    with _open(inp) as f, open(work, "wb") as w:
        for line in f:
            if not line.strip():
                continue
            ft = json.loads(line)
            if ft.get("type") == "Header":
                header = ft.get("header")
                continue
            b = _bbox(ft["geometry"]["coordinates"], [1e18, 1e18, -1e18, -1e18])
            data = line.encode()
            w.write(data)
            off.append(pos)
            ln.append(len(data))
            pos += len(data)
            box.append(b)
            z.append(ft["properties"].get("_z", -1))
    return header, np.array(off, np.int64), np.array(ln, np.int64), np.array(box, np.float64), np.array(z, np.int64)


def _round(c, d):
    if isinstance(c[0], (int, float)):
        return [round(c[0], d), round(c[1], d)]
    return [_round(q, d) for q in c]


def _task(args):
    level, i_lo, i_hi = args
    G = _G
    s = G["size0"] / 2 ** level
    last = level == G["max_level"]
    px = s / 512
    tol = 0.0 if last else px / 2
    dec = 2 if last else max(0, min(2, int(math.ceil(-math.log10(tol / 2)))))
    margin = max(8 * px, 30.0)
    keep = None if last else set(G["low_props"])
    x0, z0 = G["x0"], G["z0"]
    xl, xh = x0 + i_lo * s - margin, x0 + i_hi * s + margin
    b = G["box"]
    sel = np.nonzero((G["z"] <= level) & (b[:, 2] >= xl) & (b[:, 0] <= xh))[0]
    tiles = defaultdict(list)
    with open(G["work"], "rb") as f:
        for k in sel:
            f.seek(G["off"][k])
            ft = json.loads(f.read(G["len"][k]))
            g = ft["geometry"]
            p = ft["properties"]
            p.pop("_z", None)
            if keep is not None:
                p = {kk: v for kk, v in p.items() if kk in keep}
            bx = b[k]
            n = 2 ** level  # the grid's tiles each way; a feature off the grid is cut to it
            ia = max(0, int(math.floor((bx[0] - x0) / s))); ib = min(n - 1, int(math.floor((bx[2] - x0) / s)))
            ja = max(0, int(math.floor((bx[1] - z0) / s))); jb = min(n - 1, int(math.floor((bx[3] - z0) / s)))
            if g["type"] == "Point" or (ia == ib and ja == jb):
                if not (i_lo <= ia < i_hi):
                    continue
                if tol and g["type"] != "Point":
                    sg = shapely.simplify(shape(g), tol, preserve_topology=g["type"] != "LineString")
                    if sg.is_empty:
                        continue
                    g = mapping(sg)
                tiles[(ia, ja)].append([TYPES[g["type"]], _round(_lists(g["coordinates"]), dec), p])
                continue
            geom = shape(g)
            if tol:
                geom = shapely.simplify(geom, tol, preserve_topology=g["type"] != "LineString")
            for i in range(max(ia, i_lo), min(ib, i_hi - 1) + 1):
                for j in range(ja, jb + 1):
                    r = (x0 + i * s - margin, z0 + j * s - margin, x0 + (i + 1) * s + margin, z0 + (j + 1) * s + margin)
                    cg = shapely.clip_by_rect(geom, *r)
                    if cg.is_empty:
                        continue
                    for part in _parts(cg):
                        m = mapping(part)
                        tiles[(i, j)].append([TYPES[m["type"]], _round(_lists(m["coordinates"]), dec), p])
    out = G["out"] / str(level)
    out.mkdir(parents=True, exist_ok=True)
    stats = {}
    for (i, j), fs in tiles.items():
        data = json.dumps({"f": fs}, separators=(",", ":"), ensure_ascii=False).encode()
        z = gzip.compress(data, 6)
        (out / f"{i}_{j}.json.gz").write_bytes(z)
        stats[f"{i}_{j}"] = [len(z), len(fs)]
    return level, stats


def _lists(c):
    if isinstance(c, (tuple, list)) and c and isinstance(c[0], (int, float)):
        return list(c)
    return [_lists(q) for q in c]


def _parts(g):
    """A clipped geometry as Points, LineStrings, Polygons, MultiPolygons or MultiLineStrings (no collections)."""
    if g.geom_type == "GeometryCollection":
        polys = [q for q in g.geoms if q.geom_type in ("Polygon", "MultiPolygon") and not q.is_empty]
        lines = [q for q in g.geoms if q.geom_type in ("LineString", "MultiLineString") and not q.is_empty]
        out = []
        if polys:
            out.append(shapely.union_all(polys) if len(polys) > 1 else polys[0])
        if lines:
            out.append(shapely.line_merge(shapely.union_all(lines)) if len(lines) > 1 else lines[0])
        return [q for q in out if q.geom_type in TYPES]
    if g.geom_type == "MultiPoint":
        return list(g.geoms)
    return [g] if g.geom_type in TYPES else []


def write_tiles(inp: Path, out: Path, size0: float, x0: float, z0: float, levels: list[int],
                low_props: list[str], workers: int = 4) -> dict:
    t0 = time.time()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    work = out.parent / (out.name + ".lines.tmp")
    header, off, ln, box, z = _index(inp, work)
    z[z < 0] = min(levels)
    too_deep = int((z > max(levels)).sum())  # features whose first level is past the last: on no tile, counted
    _G.update(size0=size0, x0=x0, z0=z0, max_level=max(levels), low_props=low_props, work=work, off=off, len=ln,
              box=box, z=z, out=out)
    # the work: one task per level, the deep levels in bands of tile columns
    tasks = []
    for L in levels:
        n = 2 ** L
        bands = max(1, min(n, 2 ** max(0, L - 4)))
        step = math.ceil(n / bands)
        tasks += [(L, a, min(n, a + step)) for a in range(0, n, step)]
    tasks.sort(key=lambda t: -t[0])
    index = {L: {} for L in levels}
    with mp.get_context("fork").Pool(workers) as pool:
        for L, st in pool.imap_unordered(_task, tasks):
            index[L].update(st)
    work.unlink()
    res = {"size0": size0, "x0": x0, "z0": z0, "levels": levels, "max_level": max(levels), "tile_px": 512,
           "low_props": low_props, "tiles": {str(L): dict(sorted(v.items())) for L, v in index.items()},
           "header": header, "on_no_level": too_deep, "seconds": round(time.time() - t0, 1)}
    (out / "index.json").write_text(json.dumps(res, separators=(",", ":"), ensure_ascii=False))
    n = sum(len(v) for v in index.values())
    mb = sum(b for v in index.values() for b, _ in v.values()) / 1e6
    print(f"tiles: {n} files, {mb:.1f} MB, {res['seconds']} s; per level " +
          ", ".join(f"{L}: {len(index[L])}" for L in levels))
    return res
