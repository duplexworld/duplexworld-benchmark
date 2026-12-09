# C04, the downtowns' walk networks: 0.5 m rasters of where a walker may go, and their ground
"""For each downtown of ``city3d.downtowns`` (San Francisco and Oakland as C02's parts, San Jose round its City Hall),
``build_walk`` paints a raster of 0.5 m cells with what lies there and writes it, run-length coded, with the ground
under it (every 8 m, the same nodes and smoothing as the tiles), as ``walk/<id>.bin`` (a ``mesh.TileFile``: sections
``runs`` and ``heights``; the codes and lifts in its header and in the index).

Copied from NYC World, commit 9030633, src/city3d/build.py ``paint``, ``raster_polygons`` and ``build_walk`` (the
codes, the crossings grown a metre so they meet the kerb, the closing of small gaps, the inferred pavement between a
building and the kerb), and grown for the region: where the map has no outlines (San Jose, and the region's streets
round C02's parts) the pavements and roads are the streets' ribbons, as the tiles draw them, and each road gets a
crossing at each junction (``geom.junction_crossings``, which also draws their zebras). Raised roads (bridges,
flyovers) and tunnels are left out: the walker goes under them.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import LineString, box

from . import geom as G
from .dem import Heightfield, smoothed_grid
from .mesh import TileFile, as_geom, polygons
from .release import read_block

WALK_CELL = 0.5
CODE = {"none": 0, "building": 2, "road": 3, "pavement": 10, "crosswalk": 11, "plaza": 12, "park": 14, "median": 23,
        "pedestrian_plaza": 24}


def paint(grid: np.ndarray, X0: float, Z0: float, g, code: int, only: np.ndarray | None = None) -> int:
    """Cells whose centre lies inside the polygon take ``code`` (only over cells holding one of ``only``)."""
    n = 0
    for p in polygons(g):
        x0, z0, x1, z1 = p.bounds
        i0, i1 = max(0, int((x0 - X0) / WALK_CELL)), min(grid.shape[1] - 1, int((x1 - X0) / WALK_CELL) + 1)
        k0, k1 = max(0, int((z0 - Z0) / WALK_CELL)), min(grid.shape[0] - 1, int((z1 - Z0) / WALK_CELL) + 1)
        if i1 < i0 or k1 < k0:
            continue
        xs = X0 + (np.arange(i0, i1 + 1) + 0.5) * WALK_CELL
        zs = Z0 + (np.arange(k0, k1 + 1) + 0.5) * WALK_CELL
        XX, ZZ = np.meshgrid(xs, zs)
        shapely.prepare(p)
        inside = shapely.contains_xy(p, XX, ZZ)
        sub = grid[k0:k1 + 1, i0:i1 + 1]
        if only is not None:
            inside &= np.isin(sub, only)
        sub[inside] = code
        n += int(inside.sum())
    return n


def _grow(mask: np.ndarray, r: int) -> np.ndarray:
    out = mask.copy()
    for d in range(1, r + 1):
        out[d:, :] |= mask[:-d, :]
        out[:-d, :] |= mask[d:, :]
    rows = out.copy()
    for d in range(1, r + 1):
        out[:, d:] |= rows[:, :-d]
        out[:, :-d] |= rows[:, d:]
    return out


def features_in(S: dict, work, grid, bx: tuple) -> dict:
    """The features of the blocks that touch a box, once each, by kind."""
    keys = [k for k in S["blocks"] if not (grid.box(*k)[2] < bx[0] or grid.box(*k)[0] > bx[2]
                                           or grid.box(*k)[3] < bx[1] or grid.box(*k)[1] > bx[3])]
    seen, by = set(), {}
    for key in keys:
        for seq, f in read_block(work, key):
            if seq in seen:
                continue
            seen.add(seq)
            p = f["properties"]
            k = p["kind"] if p["kind"] != "area" else "area:" + str(p.get("area"))
            by.setdefault(k, []).append((seq, f))
    return by


def raised(L: dict | None) -> bool:
    """A road the level solver raised (a bridge, a tunnel, or lifted more than 1.5 m, ``block.raised``): the walker
 goes under it, and nobody crosses it."""
    return L is not None and (L["bridge"] or L["tunnel"] or float((L["y"] - L["base"]).max()) > 1.5)


def downtown_crossings(by: dict, drawn: list) -> list:
    """A downtown's crossings: C02's (OSM's outlines), and one across each road at each junction where the map has
 none (``geom.junction_crossings`` over the streets on the ground, ``drawn``: (properties, line, half width,
 raised)). The walk network paints them, and the road network's zebras (``network.py``) are the same."""
    crossings = [as_geom(f["geometry"]) for s, f in by.get("area:crossing", [])]
    roads_only = G.crossing_streets(drawn)
    return crossings + G.junction_crossings(roads_only, G.junctions(roads_only))


def ground_streets(by: dict, levels: dict, area) -> list:
    """The region's streets on the ground in a downtown (not C02's own streets, which have outlines; not raised or
 in a tunnel), as (properties, line, half width, raised): what ``downtown_crossings`` puts crossings on."""
    out = []
    for seq, f in by.get("street", []):
        p = f["properties"]
        if p.get("c02"):
            continue
        if raised(levels.get(seq)):
            continue
        c = np.asarray(f["geometry"]["coordinates"], dtype=np.float64)
        if len(c) < 2 or not G.drawn_as_road(p) or not LineString(c).intersects(area):
            continue
        out.append((p, c, G.road_width(p) / 2, False))
    return out


def build_one(d: dict, by: dict, levels: dict, dem, kerb: float) -> tuple[np.ndarray, dict, Heightfield]:
    bx0, bz0, bx1, bz1 = d["box"]
    X0, Z0 = math.floor(bx0 / 8) * 8.0, math.floor(bz0 / 8) * 8.0
    W = int(math.ceil((bx1 - X0) / WALK_CELL))
    Hh = int(math.ceil((bz1 - Z0) / WALK_CELL))
    grid = np.zeros((Hh, W), dtype=np.uint8)
    area = box(bx0, bz0, bx1, bz1)
    # the region's streets as ribbons: pavements first, the road over them
    ribbons_road, ribbons_pave, ribbons_path = [], [], []
    for seq, f in by.get("street", []) + by.get("roadway", []):
        p = f["properties"]
        if p.get("c02") and p["kind"] == "street":
            continue
        if raised(levels.get(seq)):
            continue  # the walker goes under it
        c = np.asarray(f["geometry"]["coordinates"], dtype=np.float64)
        if len(c) < 2:
            continue
        line = LineString(c)
        if not line.intersects(area):
            continue
        w = G.road_width(p)
        if p["kind"] == "street" and not G.drawn_as_road(p):
            ribbons_path.append(line.buffer(w / 2, cap_style="flat"))
            continue
        ribbons_road.append(line.buffer(w / 2, cap_style="flat"))
        pave = float(p.get("pavement_m") or 0.0)
        if p["kind"] == "street" and pave > 0 and p.get("road") != "service" and p.get("osm_highway") != "service":
            ribbons_pave.append(line.buffer(w / 2 + pave, cap_style="flat"))
    for g in ribbons_pave:
        paint(grid, X0, Z0, g, CODE["pavement"])
    transit = G.road_area_names(by.get("street", []))
    for seq, f in by.get("area:road", []):
        code = CODE["road"] if G.area_is_road(f["properties"], transit) else CODE["pedestrian_plaza"]
        paint(grid, X0, Z0, as_geom(f["geometry"]), code)
    for g in ribbons_road:
        paint(grid, X0, Z0, g, CODE["road"])
    for g in ribbons_path:
        paint(grid, X0, Z0, g, CODE["pedestrian_plaza"])
    for kind, code in (("area:park", "park"), ("area:pavement", "pavement"), ("area:toll_plaza", "road")):
        for seq, f in by.get(kind, []):
            paint(grid, X0, Z0, as_geom(f["geometry"]), CODE[code])
    crossings = downtown_crossings(by, ground_streets(by, levels, area))
    for g in crossings:
        for p in polygons(g):
            paint(grid, X0, Z0, p.buffer(1.0, join_style="mitre"), CODE["crosswalk"],
                  only=np.array([CODE["road"], CODE["none"], CODE["median"], CODE["crosswalk"]], dtype=np.uint8))
    # the pieces of pavement, plaza and park meet with small gaps: a closing of the walkable cells by 1 m fills empty
    # gaps up to about 2 m wide, over empty cells only (NYC World's)
    walk = grid >= 10
    near = walk.copy()
    for di in (-2, -1, 0, 1, 2):
        for dk in (-2, -1, 0, 1, 2):
            near |= np.roll(np.roll(walk, di, 0), dk, 1)
    closed = near.copy()
    for di in (-2, -1, 0, 1, 2):
        for dk in (-2, -1, 0, 1, 2):
            closed &= np.roll(np.roll(near, di, 0), dk, 1)
    fill = closed & (grid == CODE["none"])
    grid[fill] = CODE["pavement"]
    nb = 0
    for seq, f in by.get("footprint", []):
        nb += paint(grid, X0, Z0, as_geom(f["geometry"]), CODE["building"]) > 0
    # an empty band between a building and the kerb is pavement (NYC World's inferred pavement)
    r = int(4.0 / WALK_CELL)
    band = (grid == CODE["none"]) & _grow(grid == CODE["road"], r) & _grow(grid == CODE["building"], r)
    grid[band] = CODE["pavement"]
    lift = {"road": 0.0, "pedestrian_plaza": 0.04, "pavement": kerb, "median": kerb, "plaza": kerb, "park": kerb,
            "crosswalk": 0.0, "building": 0.0, "none": 0.0}
    # the ground under it: the tiles' nodes (every 8 m, smoothed alike)
    nx = int(math.ceil((bx1 - X0) / 8.0)) + 2
    nz = int(math.ceil((bz1 - Z0) / 8.0)) + 2
    H = Heightfield(X0, Z0, 8.0, smoothed_grid(dem, X0, Z0, 8.0, nx, nz))
    info = {"id": d["id"], "name": d["name"], "x0": X0, "z0": Z0, "cell": WALK_CELL, "nx": W, "nz": Hh,
            "box": [bx0, bz0, bx1, bz1], "codes": CODE, "lift": lift, "buildings": nb, "gaps_closed": int(fill.sum()),
            "inferred_pavement_m2": round(float(band.sum()) * WALK_CELL ** 2), "crossings": len(crossings),
            "cells": {name: int((grid == c).sum()) for name, c in CODE.items()}}
    return grid, info, H


def rle(grid: np.ndarray) -> np.ndarray:
    flat = grid.ravel()
    change = np.flatnonzero(np.diff(flat)) + 1
    starts = np.concatenate([[0], change])
    lengths = np.diff(np.concatenate([starts, [flat.size]]))
    vals, lens = [], []
    for s, ln in zip(starts, lengths):
        v = int(flat[s])
        while ln > 0:
            take = min(int(ln), (1 << 24) - 1)
            vals.append(v)
            lens.append(take)
            ln -= take
    return ((np.array(vals, dtype=np.uint32) << 24) | np.array(lens, dtype=np.uint32)).astype("<u4")


def read_raster(path) -> tuple[np.ndarray, dict]:
    """C06: a downtown's walk raster as ``build_walk`` wrote it (``walk/<id>.bin``): its cells and its info."""
    b = Path(path).read_bytes()
    n = int(np.frombuffer(b, dtype="<u4", count=1)[0])
    header = json.loads(b[4:4 + n].decode())
    info, e = header["walk"], header["sections"]["runs"]
    runs = np.frombuffer(b, dtype="<u4", count=e["shape"][0], offset=4 + n + e["offset"])
    cells = np.repeat((runs >> 24).astype(np.uint8), (runs & 0xFFFFFF).astype(np.int64))
    return cells.reshape(info["nz"], info["nx"]), info


def build_walk(S: dict, work, data, c3: dict, dem, grid, levels: dict, log=print) -> dict:
    out = []
    for d in c3["downtowns"]:
        by = features_in(S, work, grid, tuple(d["box"]))
        g, info, H = build_one(d, by, levels, dem, float(c3["kerb_m"]))
        tf = TileFile((info["x0"], info["z0"]), {"walk": info})
        tf.array("runs", rle(g))
        tf.array("heights", H.cm, {"x0": H.x0, "z0": H.z0, "cell": H.step, "nx": H.nx, "nz": H.nz, "scale": 0.01})
        info["file"] = f"{d['id']}.bin"
        info["bytes"] = tf.write(data / "walk" / info["file"])
        out.append(info)
        log(f"walk network {d['id']}: {info['nx']} x {info['nz']} cells, pavement "
            f"{info['cells']['pavement'] * WALK_CELL ** 2 / 1e6:.2f} km2, {info['crossings']} crossings")
    return {"downtowns": out}
