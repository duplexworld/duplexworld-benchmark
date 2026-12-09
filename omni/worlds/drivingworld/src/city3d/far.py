# C04, the far view of each 8192 m tile, merged from its blocks' coarse copies
"""Each block left a coarse copy of itself (``block.build_block``): its ground every 64 m with colour, and from stage
3 its building columns every 32 m and its tall towers. A far tile (8192 m, four blocks by four) takes the ground
every 256 m and the columns 128 m wide (a cell is built when a quarter of its sixteen columns are; its top their
80th percentile, so the skyline keeps its height), and the towers at least 80 m tall by their outline. The page draws
far tiles past the blocks' own far view, so from high above the hills and the skyline still show."""
from __future__ import annotations

import pickle
import warnings
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon

from .block import SUN, columns, grid_mesh
from .mesh import Mesh, TileFile, rings_of

GROUND_EVERY = 4   # of the block's 64 m nodes: 256 m
CELLS = 4          # of the block's 32 m columns: 128 m
TOWER_M = 80.0


def build_far(work: Path, out: Path, grid, c3: dict, stage: int, keys: list) -> list[dict]:
    per = int(round(grid.far / grid.block))
    groups: dict = {}
    for i, k in keys:
        groups.setdefault((i // per, k // per), []).append((i, k))
    metas = []
    for (fi, fk), members in sorted(groups.items()):
        fx0, fz0 = grid.x0 + fi * grid.far, grid.z0 + fk * grid.far
        gm, bm = Mesh(), Mesh()
        for i, k in members:
            p = work / "coarse" / f"{i}_{k}.pkl"
            if not p.exists():
                continue
            C = pickle.loads(p.read_bytes())
            x0, z0 = grid.x0 + i * grid.block, grid.z0 + k * grid.block
            Y = C["ground"][::GROUND_EVERY, ::GROUND_EVERY].astype(np.float64)
            col = C["ground_colour"][::GROUND_EVERY, ::GROUND_EVERY].astype(np.float64)
            step = (grid.block / (C["ground"].shape[1] - 1)) * GROUND_EVERY
            grid_mesh(gm, x0, z0, step, Y, col, skirt=40.0)
            if stage >= 3 and "top" in C:
                top, colour, gnd = C["top"], C["colour"], C["cell_ground"]
                n = top.shape[0] // CELLS
                t4 = top.reshape(n, CELLS, n, CELLS).transpose(0, 2, 1, 3).reshape(n, n, -1)
                cov = np.isfinite(t4).mean(axis=2)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    q = np.nanpercentile(t4, 80, axis=2)
                c4 = np.nan_to_num(colour).reshape(n, CELLS, n, CELLS, 3).transpose(0, 2, 1, 3, 4).reshape(n, n, -1, 3)
                w = np.isfinite(t4)[..., None]
                cc = (c4 * w).sum(2) / np.maximum(1, w.sum(2))
                g4 = gnd.reshape(n, CELLS, n, CELLS).mean(axis=(1, 3))
                tt = np.where(cov >= 0.25, q, np.nan)
                columns(bm, x0, z0, grid.block / n, tt, cc, g4)
                for ring, h, wall, roof, gy in C.get("tall", []):
                    if ring is None or h < TOWER_M:
                        continue
                    g = Polygon(np.asarray(ring))
                    for rr in rings_of(g):
                        bm.walls(rr, gy - 2, gy + h, np.asarray(wall), sun=SUN, low=0.8)
                    bm.cap(g, gy + h, np.asarray(roof))
        tf = TileFile((fx0, fz0), {"tile": [4, fi, fk], "box": [fx0, fz0, fx0 + grid.far, fz0 + grid.far]})
        if gm.n:
            tf.mesh("ground", gm)
        if bm.n:
            tf.mesh("buildings", bm)
        nbytes = tf.write(out / "far" / f"{fi}_{fk}.bin")
        metas.append({"t": [4, fi, fk], "box": [fx0, fz0, fx0 + grid.far, fz0 + grid.far], "bytes": nbytes,
                      "tris": {s: e["triangles"] for s, e in tf.header["sections"].items()}})
    return metas
