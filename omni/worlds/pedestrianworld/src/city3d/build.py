# raise the frozen 2D map into the 3D city's data: ground, roads, the walk network, buildings, doors
"""``build(cfg)`` reads only the copy of the frozen release (``paths.release_copy``/<release>/, made from
``paths.releases`` and checked against the release's manifest in git) and the elevation (``paths.elevation``), and writes
the city the page draws into ``paths.city3d_data`` (``web/public/real/``):

| file | what |
|---|---|
| ``index.json`` | the stage, the release it was raised from, the frame, the files below, the doors, people, cars, things |
| ``heights.bin`` | the ground: int16 centimetres above NAVD88 on a regular grid in plan metres (``heightfield``) |
| ``ground.bin`` | stage 1: the ground under everything, the water and the parks, merged per tile |
| ``roads.bin`` | stage 2: roads, pavements raised a kerb, medians, plazas, the car-free plazas, striped crossings |
| ``walk.bin`` | stage 2: the walk network as a raster of 0.5 m cells, run-length coded (``walk`` in the index) |
| ``buildings.bin`` | stage 3: every footprint and tier raised to its heights, flat roofs, light baked in |
| ``buildings.json`` | stage 3: each building's id, name, centre, ground and top, for the page's tests and clicks |
| ``facades.json`` | each building's facade type and why (``facades.py``) |
| ``paint.bin``, ``buslanes.bin``, ``bikelanes.bin`` | the lane paint (``paint.py``) |
| ``lanes.json`` | the bus and bike lanes as painted, and (review) every lane line, for the hover card |
| ``surfaces.json`` | review: every area of the map with its feature id in the release, for the hover card |
| ``network.json`` | the road network for moving traffic: links, lanes, junctions, turns, stop lines, crossings, signal groups, bus stops (``network.py``) |
| ``walknet.json`` | the walk graph for the moving crowd: pavement lines, corners, crossings, doors, bus shelters (``walknet.py``) |

The frame is the 2D map's: plan metres, x east, z south, y up (the ground's height). Nothing here uses the network.

raises the frozen release and makes the placement audit's 3D fixes
: the walkable surfaces and parks are draped on a 4 m lattice,
the heightfield's own, so they follow the ground under them; every walkable cell is drawn (the closed gaps, and the
crossings grown over empty ground), and an empty cell stands at the sunk ground's height; park drives are road; a
signal stands on the pavement (or median) at the end of the crossing nearest its junction node, never at the map's
clip edge; a bus shelter faces its own street and stands back from the kerb; a thing a hand's width into the road
stands on the pavement beside it; no car stands in a building (the review: those rules in ``placement.py``).
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box

try:  # the 3D build runs with src/ on its path (scripts/build_city3d.py), the harness as the pedestrianworld package
    from street_ids import StreetPieceIds
except ImportError:  # pragma: no cover
    from ..street_ids import StreetPieceIds

from . import config
from . import zones as ZN  # the walkable fence, the motion zone and the task zone
from . import facades as FC  # each building's facade type and its walls' window coordinates
from . import palette  # a copy of the 2D map's colour rules at the release's tag, for walls it gave only a roof colour
from .dem import fill_nodata, read_tiff, sample_lonlat
from .mesh import Meshes, as_geom, linear, polygons, rings_of, shade, srgb, union
from .paint import build_paint, fit_streets  # the lane paint
from .network import build_network  # the road network the moving traffic drives
from .walknet import build_walknet  # the walk graph the moving crowd walks
from . import placement as PL  # review: the placement audit's 3D rules

STAGES = [
    ("ground", "real ground height, water and parks"),
    ("roads and pavements", "roads, pavements a kerb high, medians, plazas, striped crossings, the walk network"),
    ("buildings", "every footprint and tier at its real height, its map colour, light baked in; the task doors"),
    ("the walker", "first person on the real map, steps round people and things, stops at a real block"),
    ("street things", "trees, hydrants, seating, bus shelters, LinkNYC, signals and stop signs as kit pieces"),
    ("people and cars", "the map's seeded people and cars, standing still"),
]
# the stages of moving life , the one built so far in config city3d.moving_stage
MOVING = ["the road network and signals", "traffic moves", "the crowd moves", "together", "in a task",
          "speed and the panel"]
# The late-afternoon sun direction, across the ground: x east, z south.
SUN = np.array([-0.66, 0.32]) / math.hypot(-0.66, 0.32)
_C3 = config.load()["city3d"]  # the grid's turn and the kerb live in config/world.yaml only; the index carries them on
KERB = float(_C3["kerb_m"])  # pavements, medians, plazas and parks stand this far above the road
GRID_DEG = float(_C3["grid_deg"])  # the Manhattan street grid's turn east of true north (uptown along the avenues)
SINK = 0.35          # the ground under everything lies this far below the road, so nothing drawn over it flickers
WATER_Y = -1.5       # the river's surface (the DEM reads about -1.6 over it)
WALK_CELL = 0.5      # the walk network's cell, as today's (src/nav/grid.js)
# the walk network's codes (web/src/real/walkgrid.js): from 10 up are walkable
CODE = {"none": 0, "building": 2, "road": 3, "pavement": 10, "crosswalk": 11, "plaza": 12, "park": 14, "median": 23,
        "pedestrian_plaza": 24}
# a car-free plaza painted on the old roadbed lies 8 cm over it, on the road's own lattice (ROAD_DRAPE_M), and the
# roadbed under it is cut away (build_roads), so the road never shows through it (at 4 cm on the finer lattice, the
# coarser road rose above it at 6% of Pershing Square Plaza, by up to 6 cm: the dark shards in the "sand-coloured
# patch" of)
LIFT = {"road": 0.0, "pedestrian_plaza": 0.08, "pavement": KERB, "median": KERB, "plaza": KERB, "park": KERB}
DRAPE_M = 4.0        # walkable surfaces and parks are cut on the heightfield's own 4 m lattice (the audit's fix 1)
ROAD_DRAPE_M = 8.0   # roads, flatter across, on twice that
COLOUR = {k: srgb(v) for k, v in {
    "ground": "#bdb3a2", "water": "#4f8fa6", "park": "#8db36a", "park_edge": "#9a978a",
    "road": "#55525a", "pavement": "#cdc5b6", "kerb": "#a9a296", "median": "#9cad84",
    # a public plaza (NYC Planimetrics: the paved forecourts of office towers, Park Avenue's among them) in
    # a paving grey a shade off the pavement's; its sand tan (#d9ccb3) read in the call frames as a raised slab of sand
    # beside the pavement, though it lies exactly a kerb up like the pavement (found the same for the car-free plazas)
    "plaza": "#c8c3ba",
    # (a paving grey for the car-free plazas, darker than a pavement so a plaza still reads apart; the tan stand-in
    # before it read as sand)
    "pedestrian_plaza": "#b9b2a6", "stripe": "#f2efe6",
}.items()}
GRID = math.radians(GRID_DEG)
UPTOWN = np.array([math.sin(GRID), -math.cos(GRID)])
EASTWARD = np.array([math.cos(GRID), math.sin(GRID)])
# review: what the page keeps of each source's provenance in the release header (index.json sources)
SOURCE_KEYS = ("title", "dataset", "licence", "credit", "updated")
SIDES = {"north": UPTOWN, "south": -UPTOWN, "east": EASTWARD, "west": -EASTWARD}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# ---- the release copy ---------------------------------------------------------------------------------------------
def copy_release(cfg: dict) -> tuple[Path, dict]:
    """The release's files copied beside the web build, each checked against the manifest in git."""
    name = cfg["city3d"]["release"]
    src = config.path("releases", cfg) / name
    manifest = json.loads((src / "manifest.json").read_text())
    dest = config.path("release_copy", cfg) / name
    dest.mkdir(parents=True, exist_ok=True)
    for k, f in manifest["files"].items():
        d = dest / k
        if not d.exists() or d.stat().st_size != f["bytes"] or sha256(d) != f["sha256"]:
            shutil.copy2(src / k, d)
        if sha256(d) != f["sha256"]:
            raise SystemExit(f"{d}: sha256 differs from the release manifest; the release is not what was frozen")
    shutil.copy2(src / "manifest.json", dest / "manifest.json")
    (dest / "PROVENANCE.txt").write_text(
        f"A copy of release {name} (releases/{name}/, frozen {manifest['frozen_at']} from tag {manifest['tag']}),\n"
        f"made by scripts/build_city3d.py and checked file by file against releases/{name}/manifest.json.\n"
        "The 3D city is raised from this copy only, never from experiments/world/map2d/.\n")
    return dest, manifest


# ---- the ground height --------------------------------------------------------------------------------------------
class Ground:
    """The heightfield: int16 centimetres on a grid of ``cell`` metres from (x0, z0), bilinear between nodes."""

    def __init__(self, cfg: dict, frame: dict, box_xz: tuple[float, float, float, float]):
        e = config.path("elevation", cfg)
        prov = json.loads((e / "provenance.json").read_text())
        raw = e / prov["file"]["path"]
        if sha256(raw) != prov["file"]["sha256"]:
            raise SystemExit(f"{raw}: sha256 differs from provenance.json; fetch it again (scripts/fetch_elevation.py)")
        dem, geo = read_tiff(raw)
        dem = fill_nodata(dem)
        self.provenance = prov
        self.cell = float(cfg["city3d"]["heightfield_m"])
        x0, z0, x1, z1 = box_xz
        self.x0, self.z0 = math.floor(x0 / self.cell) * self.cell, math.floor(z0 / self.cell) * self.cell
        self.nx = int(math.ceil((x1 - self.x0) / self.cell)) + 1
        self.nz = int(math.ceil((z1 - self.z0) / self.cell)) + 1
        xs = self.x0 + np.arange(self.nx) * self.cell
        zs = self.z0 + np.arange(self.nz) * self.cell
        X, Z = np.meshgrid(xs, zs)
        o, k = frame["origin"], frame["m_per_deg"]
        h = sample_lonlat(dem, geo, o["lon"] + X / k["lon"], o["lat"] - Z / k["lat"])
        # a light 3 by 3 smoothing: the bare-earth model is filled in under every building, and its seams would show
        p = np.pad(h, 1, mode="edge")
        h = sum(p[1 + i: p.shape[0] - 1 + i, 1 + j: p.shape[1] - 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)) / 9.0
        self.cm = np.clip(np.round(h * 100), -32000, 32000).astype(np.int16)
        self.h = self.cm.astype(np.float64) / 100.0

    def __call__(self, x, z) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        z = np.asarray(z, dtype=np.float64)
        u = np.clip((x - self.x0) / self.cell, 0, self.nx - 1.000001)
        v = np.clip((z - self.z0) / self.cell, 0, self.nz - 1.000001)
        i, k = np.floor(u).astype(int), np.floor(v).astype(int)
        fu, fv = u - i, v - k
        h = self.h
        return (h[k, i] * (1 - fu) + h[k, i + 1] * fu) * (1 - fv) + (h[k + 1, i] * (1 - fu) + h[k + 1, i + 1] * fu) * fv

    def write(self, path: Path) -> dict:
        path.write_bytes(self.cm.tobytes())
        return {"file": path.name, "x0": self.x0, "z0": self.z0, "cell": self.cell, "nx": self.nx, "nz": self.nz,
                "scale": 0.01, "type": "int16", "bytes": path.stat().st_size}


# ---- the map ------------------------------------------------------------------------------------------------------
class Map:
    def __init__(self, path: Path):
        m = json.loads(path.read_text())
        self.header = m["properties"]
        self.features = m["features"]
        self.frame = self.header["frame"]
        self.area = union([Polygon(p["xz"]) for p in self.header["area"]["polygons"]])

    def of(self, kind: str, sub: str | None = None) -> list[dict]:
        out = []
        for f in self.features:
            p = f["properties"]
            if p["kind"] != kind:
                continue
            if sub is not None and (p.get("area") or p.get("marker")) != sub:
                continue
            out.append(f)
        return out


# ---- stage 1: the ground ------------------------------------------------------------------------------------------
def build_ground(M: Map, H: Ground, out: Path, near) -> dict:
    meshes = Meshes(400.0)
    grid_near, grid_far = 8.0, 40.0
    x0, z0 = H.x0, H.z0
    x1, z1 = H.x0 + (H.nx - 1) * H.cell, H.z0 + (H.nz - 1) * H.cell
    T = meshes.tile_m
    tris = 0
    for i in range(int(math.floor(x0 / T)), int(math.floor(x1 / T)) + 1):
        for k in range(int(math.floor(z0 / T)), int(math.floor(z1 / T)) + 1):
            bx0, bz0 = max(x0, i * T), max(z0, k * T)
            bx1, bz1 = min(x1, (i + 1) * T), min(z1, (k + 1) * T)
            if bx1 - bx0 < 1 or bz1 - bz0 < 1:
                continue
            step = grid_near if near.intersects(box(bx0, bz0, bx1, bz1)) else grid_far
            xs = np.unique(np.append(np.arange(bx0, bx1, step), bx1))
            zs = np.unique(np.append(np.arange(bz0, bz1, step), bz1))
            X, Z = np.meshgrid(xs, zs)
            Y = H(X, Z)
            wet = Y < -1.2
            Y = np.where(wet, WATER_Y - 0.3, Y - SINK)
            col = np.where(wet[..., None], COLOUR["water"], COLOUR["ground"])
            # a soft hillshade from the ground's slope, so the 20 m fall from 5th Avenue to the river shows
            gx = (H(X + 4, Z) - H(X - 4, Z)) / 8
            gz = (H(X, Z + 4) - H(X, Z - 4)) / 8
            f = np.clip(1.0 - 1.5 * (gx * SUN[0] + gz * SUN[1]), 0.92, 1.06)
            col = shade(col.reshape(-1, 3), f.ravel()).reshape(col.shape)
            P = np.stack([X, Y, Z], -1)
            a, b, c, d = P[:-1, :-1], P[:-1, 1:], P[1:, 1:], P[1:, :-1]
            ca, cb, cc, cd = col[:-1, :-1], col[:-1, 1:], col[1:, 1:], col[1:, :-1]
            # wound to face up: a (x0, z0), d (x0, z1), c (x1, z1)
            t1 = np.stack([a, d, c], 2).reshape(-1, 3, 3)
            t2 = np.stack([a, c, b], 2).reshape(-1, 3, 3)
            c1 = np.stack([ca, cd, cc], 2).reshape(-1, 3, 3)
            c2 = np.stack([ca, cc, cb], 2).reshape(-1, 3, 3)
            meshes.add((i, k), np.concatenate([t1, t2]), np.concatenate([c1, c2]))
            tris += 2 * len(t1)
    parks = [as_geom(f["geometry"]) for f in M.of("area", "park")]
    # a park drive (Central Park's) is road, drawn by the roads layer: the park is cut round it
    roads = [as_geom(f["geometry"]) for f in M.of("area", "road")]
    road_tree = shapely.STRtree(roads)
    for g in parks:
        over = [roads[i] for i in road_tree.query(g, predicate="intersects")]
        if over:
            g = g.difference(union(over))
        meshes.drape(g, H, KERB, COLOUR["park"], cell=DRAPE_M)
        kerb_walls(meshes, g, H, COLOUR["park_edge"])
    for f in M.of("area", "water"):
        g = as_geom(f["geometry"])
        for p in polygons(g):
            k = meshes.key(p.centroid.x, p.centroid.y)
            meshes.cap(k, p, WATER_Y, COLOUR["water"])
    info = meshes.write(out / "ground.bin")
    info.update(tile_m=meshes.tile_m, grid_m=[grid_near, grid_far], parks=len(parks), water=len(M.of("area", "water")))
    return info


SEAM_PROBE_M = 0.3   # a kerb's two sides are looked at this far off its middle
SEAM_GROW_M = 0.4    # the walk raster's pavement pieces grown this far over the gaps at the survey's edge


def kerb_walls(meshes: Meshes, g, H: Ground, colour, top: float = KERB, raised=None) -> int:
    """The edge of a raised area: a strip from its top down to the sunk ground, so it reads as a kerb from the road.

 (the blocker build's grey shards on Lexington Avenue's west pavement) ``raised``, the union of every
 surface a kerb high: an edge with raised ground on both sides is a seam inside the pavement (the survey's pavement
 against the band the walk network infers between it and the building, on 0.5 m cells), not a kerb, and gets no
 wall. Its top, at the ground's exact height at each end, stood a few centimetres out of the draped pavement, which
 is cut on the 4 m lattice, so a row of dark slivers showed along the pavement."""
    from shapely import contains_xy, prepare

    if raised is not None:
        prepare(raised)
    n = 0
    for ring in rings_of(shapely.segmentize(g, DRAPE_M)):
        ring = np.asarray(ring)
        if len(ring) < 4:
            continue
        hs = H(ring[:, 0], ring[:, 1])
        k = meshes.key(*ring[:-1].mean(0))
        keep = None
        if raised is not None:
            r = ring[:-1] if np.allclose(ring[0], ring[-1]) else ring
            a, b = r, np.roll(r, -1, axis=0)
            d = b - a
            ln = np.hypot(d[:, 0], d[:, 1]) + 1e-9
            m, nrm = (a + b) / 2, np.stack([-d[:, 1] / ln, d[:, 0] / ln], -1) * SEAM_PROBE_M
            both = contains_xy(raised, m[:, 0] + nrm[:, 0], m[:, 1] + nrm[:, 1]) & contains_xy(raised, m[:, 0] - nrm[:, 0], m[:, 1] - nrm[:, 1])
            keep = ~both
        n += meshes.walls(k, ring, hs - SINK, hs + top, colour, sun=SUN, low=0.85, keep=keep)
    return n


# ---- stage 2: roads, pavements and the walk network ---------------------------------------------------------------
def crossing_stripes(g) -> list[Polygon]:
    """Zebra bars in a crossing polygon: 0.6 m wide, every 1.2 m along the way across, spanning its width."""
    out = []
    for p in polygons(g):
        rect = p.minimum_rotated_rectangle
        c = np.asarray(rect.exterior.coords)[:4]
        e1, e2 = c[1] - c[0], c[2] - c[1]
        L1, L2 = np.hypot(*e1), np.hypot(*e2)
        if L1 < 0.5 or L2 < 0.5:
            continue
        along, across = (e1 / L1, e2 / L2) if L1 >= L2 else (e2 / L2, e1 / L1)
        length, width = max(L1, L2), min(L1, L2)
        centre = c.mean(0)
        n = int(length // 1.2)
        for j in range(n):
            s = -length / 2 + 0.3 + j * 1.2
            if s + 0.6 > length / 2 - 0.1:
                break
            a = centre + along * s
            bar = Polygon([a - across * (width / 2 - 0.25), a - across * (width / 2 - 0.25) + along * 0.6,
                           a + across * (width / 2 - 0.25) + along * 0.6, a + across * (width / 2 - 0.25)])
            bar = bar.intersection(p)
            if not bar.is_empty and bar.area > 0.05:
                out.append(bar)
    return out


def build_roads(M: Map, H: Ground, out: Path, inferred=None, undrawn=None) -> dict:
    meshes = Meshes(200.0)
    counts = {}
    # the pavement the walk network infers between a building and the kerb (build_walk), drawn like the survey's
    # (the blocker build's shards on Lexington Avenue's west pavement) the inferred band and the undrawn
    # pavement are cut on 0.5 m cells, so their stepped edges overlapped the survey's pavement by up to half a cell, two
    # surfaces a few centimetres apart in height and slope: a row of slivers showed along the seam. They are drawn
    # only where the survey's own raised surfaces are not
    # only where the survey's own raised surfaces are not. And the cells the survey painted as pavement by their middles
    # left gaps between its true edge and the band's stepped one, up to half a cell wide, where the sunk ground showed
    # through in triangles: the band is grown half a cell (SEAM_GROW_M) first, never onto the road
    survey = union([as_geom(f["geometry"]) for kind in ("pavement", "median", "plaza") for f in M.of("area", kind)])
    road = union([as_geom(f["geometry"]) for f in M.of("area", "road")])
    keep_out = union([survey, road])

    def fill(g) -> list:
        return [q for q in polygons(g.buffer(SEAM_GROW_M, join_style="mitre").difference(keep_out)) if q.area >= 0.05]
    pieces = [q for g in polygons(inferred) if g.area >= 1.0 for q in fill(g)] if inferred is not None else []
    loose = [q for g in polygons((undrawn or {}).get("pavement")) if g.area >= 0.2 for q in fill(g)]
    # every surface a kerb high, so a seam between two of them gets no kerb wall (kerb_walls)
    raised = union([survey, *pieces, *loose])
    for g in pieces:
        meshes.drape(g, H, LIFT["pavement"], COLOUR["pavement"], cell=DRAPE_M)
        kerb_walls(meshes, g, H, COLOUR["kerb"], raised=raised)
    counts["inferred_pavement"] = len(pieces)
    # every walkable cell the survey's polygons leave undrawn (the closed gaps as pavement, the crossings grown
    # over empty ground at road level), so nothing the walker or a thing stands on floats over the sunk ground
    for kind, g in (undrawn or {}).items():
        bits = loose if kind == "pavement" else [q for q in polygons(g) if q.area >= 0.2]
        for q in bits:
            meshes.drape(q, H, LIFT[kind] if kind in LIFT else 0.0, COLOUR["pavement" if kind == "pavement" else "road"],
                         cell=DRAPE_M)
            if kind == "pavement":
                kerb_walls(meshes, q, H, COLOUR["kerb"], raised=raised)
        counts[f"undrawn_{kind}"] = len(bits)
    # the roadbed under a car-free plaza is cut away, so the road can never show through it, however the two
    # surfaces drape over a slope (Union Square's road rose 5 cm over its plaza with the plaza 8 cm up)
    plazas = union([as_geom(f["geometry"]) for f in M.of("area", "pedestrian_plaza")])
    for kind in ("road", "pedestrian_plaza", "pavement", "median", "plaza"):
        fs = M.of("area", kind)
        counts[kind] = len(fs)
        for f in fs:
            g = as_geom(f["geometry"])
            if kind == "road" and not plazas.is_empty:
                g = g.difference(plazas)
                if g.is_empty:
                    continue
            meshes.drape(g, H, LIFT[kind], COLOUR[kind], cell=ROAD_DRAPE_M if kind in ("road", "pedestrian_plaza") else DRAPE_M)
            if LIFT[kind] >= KERB:
                kerb_walls(meshes, g, H, COLOUR["kerb"], raised=raised)
    stripes = 0
    for f in M.of("area", "crossing"):
        for bar in crossing_stripes(as_geom(f["geometry"])):
            meshes.drape(bar, H, 0.025, COLOUR["stripe"], cell=ROAD_DRAPE_M)
            stripes += 1
    counts["crossing"] = len(M.of("area", "crossing"))
    info = meshes.write(out / "roads.bin")
    info.update(tile_m=meshes.tile_m, counts=counts, stripes=stripes, kerb_m=KERB)
    return info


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


def raster_polygons(mask: np.ndarray, X0: float, Z0: float):
    """The cells of a mask as polygons in plan metres: each row's runs as boxes, then their union, simplified."""
    boxes = []
    for k in np.flatnonzero(mask.any(axis=1)):
        row = mask[k].astype(np.int8)
        d = np.diff(np.concatenate([[0], row, [0]]))
        for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
            boxes.append(box(X0 + a * WALK_CELL, Z0 + k * WALK_CELL, X0 + b * WALK_CELL, Z0 + (k + 1) * WALK_CELL))
    if not boxes:
        return Polygon()
    return union(boxes).simplify(0.3)


CROSS_REACH_KERB_M = 5.0  # a crossing's end is carried on over the road this far at most to its kerb


def reach_kerb(grid: np.ndarray, X0: float, Z0: float, p) -> int:
    """ Carry a crossing's two ends on along its long axis, over road (or unsurveyed) cells only, to the first walkable
 ground (pavement, plaza, median) within CROSS_REACH_KERB_M of the end of its grown cells; paint that strip, the
 crossing's width, as crosswalk. An end with no ground in reach (an island's, a crossing to nowhere) is left. Returns
 how many ends were carried on."""
    rect = p.minimum_rotated_rectangle
    c = np.asarray(rect.exterior.coords)[:4]
    e1, e2 = c[1] - c[0], c[2] - c[1]
    L1, L2 = np.hypot(*e1), np.hypot(*e2)
    if min(L1, L2) < 0.5:
        return 0
    along, across = (e1 / L1, e2 / L2) if L1 >= L2 else (e2 / L2, e1 / L1)
    length, width = max(L1, L2), min(L1, L2)
    centre = c.mean(0)
    H, W = grid.shape
    walk = (CODE["pavement"], CODE["plaza"], CODE["pedestrian_plaza"], CODE["median"], CODE["park"])

    def at(q) -> int:
        i, k = int((q[0] - X0) / WALK_CELL), int((q[1] - Z0) / WALK_CELL)
        return int(grid[k, i]) if 0 <= i < W and 0 <= k < H else -1
    n = 0
    for sgn in (1, -1):
        start = centre + sgn * along * (length / 2)
        t, hit = 0.0, None
        while t <= CROSS_REACH_KERB_M + 2.0:  # from the drawn end: its grown 2 m, then up to the reach
            v = at(start + sgn * along * t)
            if v in walk:
                hit = t
                break
            if v not in (CODE["crosswalk"], CODE["road"], CODE["none"]):
                break
            t += WALK_CELL / 2
        if hit is None or hit <= 0.0:
            continue
        a, b = start, start + sgn * along * (hit + WALK_CELL)
        strip = Polygon([a - across * width / 2, b - across * width / 2, b + across * width / 2, a + across * width / 2])
        if paint(grid, X0, Z0, strip, CODE["crosswalk"], only=np.array([CODE["road"], CODE["none"]], dtype=np.uint8)):
            n += 1
    return n


def build_walk(M: Map, out: Path) -> tuple[np.ndarray, dict]:
    x0, z0, x1, z1 = M.area.bounds
    X0, Z0 = math.floor(x0) - 2.0, math.floor(z0) - 2.0
    W = int(math.ceil((x1 + 2 - X0) / WALK_CELL))
    Hh = int(math.ceil((z1 + 2 - Z0) / WALK_CELL))
    grid = np.zeros((Hh, W), dtype=np.uint8)
    for kind in ("road",):
        for f in M.of("area", kind):
            paint(grid, X0, Z0, as_geom(f["geometry"]), CODE[kind])
    for kind in ("park", "pavement", "plaza", "median", "pedestrian_plaza"):
        for f in M.of("area", kind):
            paint(grid, X0, Z0, as_geom(f["geometry"]), CODE[kind])
    # a park drive is road (Central Park's polygons run over their drives; the audit's car550)
    for f in M.of("area", "road"):
        paint(grid, X0, Z0, as_geom(f["geometry"]), CODE["road"], only=np.array([CODE["park"]], dtype=np.uint8))
    # which cells the drawn surfaces cover (the roads layer's polygons, the ground layer's parks), so the cells
    # the walk network adds below (crossings grown over empty ground, closed gaps) can be drawn too
    drawn = np.zeros_like(grid)
    for kind in ("road", "park", "pavement", "plaza", "median", "pedestrian_plaza"):
        for f in M.of("area", kind):
            paint(drawn, X0, Z0, as_geom(f["geometry"]), 1)
    # N26: what lies under the crossings (a median, a pavement corner, or the road), for the walk graph: a crossing's
    # end on a median or a traffic island lands there, one over the road does not (walknet.py)
    under = grid.copy()
    # a crossing is walkable over the road and the median it crosses, and joins the pavement at each end: drawn as
    # OSM has it, grown 2 m all round so its raster reaches the kerb with room for the 0.3 m walker. One metre left
    # a road seam there; 1.5 m reached the pavement but left the diagonal join narrower than the walker's body.
    for f in M.of("area", "crossing"):
        for p in polygons(as_geom(f["geometry"])):
            paint(grid, X0, Z0, p.buffer(2.0, join_style="mitre"), CODE["crosswalk"],
                  only=np.array([CODE["road"], CODE["none"], CODE["median"], CODE["crosswalk"]], dtype=np.uint8))
    # an OSM crossing drawn short of the kerb left a strip of road between its grown cells and the
    # pavement, so neither the walker nor the walk graph could reach it (29 of the task zone's 108 zebras had no walk
    # crossing, every corner of Madison Avenue and 47th Street among them): each end is carried on along the crossing,
    # its width, over the road, to the first pavement, plaza or median within CROSS_REACH_KERB_M
    reached = 0
    for f in M.of("area", "crossing"):
        for p in polygons(as_geom(f["geometry"])):
            reached += reach_kerb(grid, X0, Z0, p)
    # the survey's pieces of pavement, plaza and park meet with small gaps (nothing drawn there): a closing of the
    # walkable cells by 1 m fills empty gaps up to about 2 m wide, over empty cells only, never a road or a building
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
    gaps = int(fill.sum())
    # buildings on the ground: every footprint, and the OSM tiers that sit in no footprint and start at the ground
    nb = 0
    for f in M.of("footprint"):
        nb += paint(grid, X0, Z0, as_geom(f["geometry"]), CODE["building"]) > 0
    for f in M.of("part"):
        p = f["properties"]
        if not p.get("of") and (p.get("min_height_m") or 0) < 2.5:
            paint(grid, X0, Z0, as_geom(f["geometry"]), CODE["building"])
    # where the survey leaves no pavement between a building and the kerb (a building drawn out to the lot line, an
    # arcade), the band is taken as pavement: empty cells inside the area within 4 m of both a road and a building
    def grow(mask: np.ndarray, r: int) -> np.ndarray:
        out = mask.copy()
        for d in range(1, r + 1):
            out[d:, :] |= mask[:-d, :]
            out[:-d, :] |= mask[d:, :]
        rows = out.copy()
        for d in range(1, r + 1):
            out[:, d:] |= rows[:, :-d]
            out[:, :-d] |= rows[:, d:]
        return out
    r = int(4.0 / WALK_CELL)
    band = (grid == CODE["none"]) & grow(grid == CODE["road"], r) & grow(grid == CODE["building"], r)
    inside = np.zeros_like(band)
    paint(inside.view(np.uint8), X0, Z0, M.area, 1)
    band &= inside
    grid[band] = CODE["pavement"]
    inferred = raster_polygons(band, X0, Z0)
    # walkable cells that nothing drawn covers (the closed gaps; crossings grown over empty ground), drawn by the
    # roads layer: the gaps as pavement, the crossings at road level
    loose = (grid >= 10) & (drawn == 0) & ~band
    undrawn = {"pavement": raster_polygons(loose & (grid != CODE["crosswalk"]), X0, Z0),
               "crosswalk": raster_polygons(loose & (grid == CODE["crosswalk"]), X0, Z0)}
    flat = grid.ravel()
    change = np.flatnonzero(np.diff(flat)) + 1
    starts = np.concatenate([[0], change])
    lengths = np.diff(np.concatenate([starts, [flat.size]]))
    # runs longer than 2^24 - 1 cells are split
    vals, lens = [], []
    for s, ln in zip(starts, lengths):
        v = int(flat[s])
        while ln > 0:
            take = min(int(ln), (1 << 24) - 1)
            vals.append(v)
            lens.append(take)
            ln -= take
    runs = (np.array(vals, dtype=np.uint32) << 24) | np.array(lens, dtype=np.uint32)
    (out / "walk.bin").write_bytes(runs.astype("<u4").tobytes())
    counts = {name: int((grid == c).sum()) for name, c in CODE.items()}
    return grid, {"file": "walk.bin", "x0": X0, "z0": Z0, "cell": WALK_CELL, "nx": W, "nz": Hh, "runs": len(runs),
            "codes": CODE, "cells": counts, "bytes": (out / "walk.bin").stat().st_size,
            # an empty cell stands at the sunk ground's height, the ground drawn there (the audit's fix 2)
            "lift": {k: (-SINK if k == "none" else LIFT.get(k, 0.0)) for k in CODE}, "buildings": nb, "gaps_closed": gaps,
            "inferred_pavement_m2": round(float(band.sum()) * WALK_CELL ** 2), "inferred": inferred,
            "crossing_ends_to_kerb": reached,
            "undrawn_drawn_m2": round(float(loose.sum()) * WALK_CELL ** 2), "undrawn": undrawn, "under": under}


# ---- stage 3: buildings and the task doors ------------------------------------------------------------------------
def tame(c: np.ndarray) -> np.ndarray:
    """A wall colour kept to what a facade can be in daylight: OSM's "black" glass and pure "red" or "blue" are
 pulled toward a mid grey, so no tower reads as a hole in the sky."""
    lum = float(c @ np.array([0.2126, 0.7152, 0.0722]))
    grey = np.full(3, lum)
    c = grey + (c - grey) * 0.6 if np.ptp(c) > 0.5 else c
    lum = float(c @ np.array([0.2126, 0.7152, 0.0722]))
    if lum < 0.24:
        c = c + (0.24 - lum)
    if lum > 0.9:
        c = c * (0.9 / lum)
    return np.clip(c, 0, 1)


DECK_SHARE = 0.5  # a footprint at least this much under an elevated road's deck is that deck


def deck_cover(M: Map) -> set:
    """the footprints that are an elevated road's own deck: NYC Building Footprints lists Park Avenue's viaduct as
 a building (BIN 1085730, 3.66 m tall, down the middle of Pershing Square Plaza), which real-viaduct already draws
 from the road network (level 17 centrelines, network.py VIADUCT_M) as a deck on piers. A footprint lying at least
 DECK_SHARE under a level 17 centreline's carriageway (its width) is that deck, and is not raised again. It stays a
 block on the walk network (its piers stand there)."""
    roads = [shapely.LineString(f["geometry"]["coordinates"]).buffer(max(1.0, float(f["properties"].get("width_m") or 6.0)) / 2)
             for f in M.of("street") if str(f["properties"].get("level")) == "17" and f["geometry"]["type"] == "LineString"]
    if not roads:
        return set()
    deck = union(roads)
    out = set()
    for f in M.of("footprint"):
        g = as_geom(f["geometry"])
        if not g.is_empty and g.intersection(deck).area >= DECK_SHARE * g.area:
            out.add(f["properties"]["id"])
    return out


def build_buildings(M: Map, H: Ground, out: Path, facades: dict | None = None) -> tuple[dict, list]:
    """Every footprint and tier raised to its heights. ``facades`` (config city3d.facades) gives the buildings
 facades: ``mode`` ``test`` (only the ``test`` set, by footprint id) or ``all``; each facade's type and why are
 written into the listing and ``facades.json`` (``src/city3d/facades.py``).

 The backdrop of buildings past the area's edge (``backdrop.py``) and the Columbus Monument
 (``landmarks.py``) were taken out with the map outside the box: both stood outside it. They are kept in
 `a local backup`."""
    meshes = Meshes(200.0)
    facades = facades or {}
    mode = facades.get("mode", "none")
    test_set = set(facades.get("test") or [])
    foot_feats = M.of("footprint")
    part_feats = M.of("part")
    feet = [(f["properties"]["id"], as_geom(f["geometry"])) for f in foot_feats]
    # each footprint's roof over the ground at its centre, so a party wall is blank only as high as its neighbour
    roof_of = {f["properties"]["id"]: float(H(g.centroid.x, g.centroid.y)) + float(f["properties"].get("height_m") or 3.0)
               for f, (_id, g) in zip(foot_feats, feet) if not g.is_empty}
    party_of = FC.party_test([(i, g) for i, g in feet if i in roof_of], roof_of)
    # review: a shopfront only on a ground floor facing a street (its roads, pavements, car-free plazas, crossings)
    street = FC.street_test([as_geom(f["geometry"]) for kind in ("road", "pavement", "pedestrian_plaza", "crossing")
                             for f in M.of("area", kind)])
    light = FC.Light(SUN, 0.8, 1.0)
    chosen: list[dict] = []
    fac_of: dict = {}  # a footprint's facade, for the OSM tiers that sit in no footprint but stand on it
    parts_of: dict[str, list] = {}
    loose = []
    for f in part_feats:
        p = f["properties"]
        (parts_of.setdefault(p["of"], []) if p.get("of") else loose).append(f)
    # each footprint's facade type, chosen once; then the thin tiers built against a curtain-wall slab's blank end (OSM
    # maps the UN Secretariat's south marble end as a 1 m tier of its own, in the South Annex's footprint): they are
    # that end, blank
    choice = {f["properties"]["id"]: FC.choose(f["properties"], [(q["properties"], as_geom(q["geometry"]))
                                                                  for q in parts_of.get(f["properties"]["id"], [])],
                                               as_geom(f["geometry"]))
              for f in foot_feats if mode == "all" or (mode == "test" and f["properties"]["id"] in test_set)}
    slabs = [(fid, as_geom(f["geometry"]))
             for fid, f in ((f["properties"]["id"], f) for f in foot_feats) if choice.get(fid, ("",))[0] == "curtain"]
    slabs += [(q["properties"]["of"], as_geom(q["geometry"])) for fid, _g in list(slabs) for q in parts_of.get(fid, [])
              if (q["properties"].get("min_height_m") or 0) < 1.0]
    end_clad = FC.slab_end_cladding(slabs, [(q["properties"]["id"], q["properties"].get("of"), as_geom(q["geometry"]))
                                            for q in part_feats])
    listing = []
    walls = roofs = 0

    def prism(key, g, ground, base_y, lo, hi, colours, floating=False, fac=None):
        nonlocal walls, roofs
        wall, roof = colours
        c = tame(srgb(wall or "#b8ad9c"))
        r = tame(srgb(roof)) if roof else shade(c[None], 1.08)[0]
        for ring in rings_of(g):
            bottom = base_y if not floating else ground + lo
            if fac is None:
                walls += meshes.walls(key, ring, bottom, ground + hi, c, sun=light.sun, low=light.low, high=light.high)
            else:
                wc = FC.glass_colour(c) if fac.kind == "curtain" else c
                walls += FC.facade_walls(meshes, key, ring, FC.Span(bottom, ground + hi, ground), wc, c,
                                         fac.upstairs() if floating else fac, light)
        roofs += meshes.cap(key, g, ground + hi, r)
        if floating:
            meshes.cap(key, g, ground + lo, shade(c[None], 0.7)[0], down=True)

    def colours(p: dict, parent: dict | None = None) -> tuple:
        """Walls and roof: OSM's building:colour and roof:colour when mapped; a building whose only colour is its
 roof's (Grand Central's green copper) gets walls from its LPC material or the 2D map's palette by era."""
        wall = p.get("wall_colour")
        if not wall and str(p.get("colour_source", "")).startswith("osm:building roof:colour"):
            wall = palette.wall_of(p.get("material"), p.get("year_built"), p.get("building_class"))
        wall = wall or p.get("colour") or (parent or {}).get("colour")
        return wall, p.get("roof_colour")

    decks = deck_cover(M)
    for f in foot_feats:
        p = f["properties"]
        g = as_geom(f["geometry"])
        if g.is_empty:
            continue
        if p["id"] in decks:
            continue  # (the viaduct's own deck, drawn once, by real-viaduct)
        ring = np.asarray(polygons(g)[0].exterior.coords)
        ground = float(H(g.centroid.x, g.centroid.y))
        base_y = float(H(ring[:, 0], ring[:, 1]).min()) - 0.6
        key = meshes.key(g.centroid.x, g.centroid.y)
        top = float(p.get("height_m") or 3.0)
        parts = parts_of.get(p["id"], [])
        cover = 0.0
        if parts:
            pu = union([as_geom(q["geometry"]) for q in parts])
            cover = g.intersection(pu).area / max(g.area, 1e-6)
        fac = rec = None
        if mode == "all" or (mode == "test" and p["id"] in test_set):
            kind, why = choice[p["id"]]
            storey = FC.storey_of(p, float(p.get("top_m") or top))  # its levels are the whole building's
            shop, corn = FC.shopfront(p), FC.cornice(p, kind)
            fac = FC.Facade(kind, storey, shop, corn, party_of(p["id"]), street)
            rec = {"id": p["id"], "name": p.get("name") or p.get("address") or "", "type": kind, "why": why,
                   "storey_m": round(storey, 2), "levels": p.get("osm_levels"), "shopfront": shop, "cornice": corn,
                   "tiers": {}}
            chosen.append(rec)
            fac_of[p["id"]] = (fac, rec)

        def tier_fac(qp: dict, lo: float, hi: float):
            """A tier's own facade when OSM tags one on it, else its building's."""
            if fac is None:
                return None
            kind, why = end_clad.get(qp["id"]) or FC.from_osm(qp)
            tier = fac.tier(kind, FC.storey_of(qp, hi) if qp.get("osm_levels") and lo < 1.0 else None)
            rec["tiers"][tier.kind] = rec["tiers"].get(tier.kind, 0) + 1
            if kind:
                rec.setdefault("tier_reasons", {})[tier.kind] = why
            return tier

        if cover < 0.5:
            prism(key, g, ground, base_y, 0.0, top, colours(p), fac=fac)
        else:
            ground_tops = [float(q["properties"].get("height_m") or top) for q in parts
                           if (q["properties"].get("min_height_m") or 0) < 1.0]
            rest = g.difference(pu)
            if rest.area > 4.0 and rest.area > 0.02 * g.area:
                prism(key, rest, ground, base_y, 0.0, min(ground_tops) if ground_tops else top, colours(p), fac=fac)
        for q in parts:
            qp = q["properties"]
            lo = float(qp.get("min_height_m") or 0.0)
            hi = float(qp.get("height_m") or top)
            if hi <= lo + 0.2:
                continue
            prism(key, as_geom(q["geometry"]), ground, base_y, lo, hi, colours(qp, p), floating=lo >= 1.0,
                  fac=tier_fac(qp, lo, hi))
        b = g.bounds
        listing.append({"id": p["id"], "name": p.get("name") or p.get("address") or "", "x": round(g.centroid.x, 2),
                        "z": round(g.centroid.y, 2), "ground": round(ground, 2), "top": round(ground + top, 2),
                        "height": top, "box": [round(v, 2) for v in b], "parts": len(parts),
                        # its outline, for the hover card (which building the mouse is over)
                        "ring": [[round(float(x), 1), round(float(z), 1)]
                                 for x, z in np.asarray((polygons(g.simplify(0.3)) or polygons(g))[0].exterior.coords)[:-1]]}
                       | ({"facade": rec["type"]} if rec else {}) | ({"backdrop": True} if p.get("backdrop") else {}))
    for q in loose:
        qp = q["properties"]
        g = as_geom(q["geometry"])
        if g.is_empty:
            continue
        ring = np.asarray(polygons(g)[0].exterior.coords)
        ground = float(H(g.centroid.x, g.centroid.y))
        lo, hi = float(qp.get("min_height_m") or 0.0), float(qp.get("height_m") or 3.0)
        if hi <= lo + 0.2:
            continue
        # a loose tier over a building with a facade (Lever House's podium) takes its own OSM type or the building's
        lfac = None
        host = next((fid for fid, fg in feet if fid in fac_of and fg.contains(g.representative_point())), None)
        if host is not None:
            hfac, hrec = fac_of[host]
            lfac = hfac.tier((end_clad.get(qp["id"]) or FC.from_osm(qp))[0])
            hrec["tiers"][lfac.kind] = hrec["tiers"].get(lfac.kind, 0) + 1
        prism(meshes.key(g.centroid.x, g.centroid.y), g, ground, float(H(ring[:, 0], ring[:, 1]).min()) - 0.6, lo, hi,
              colours(qp), floating=lo >= 1.0, fac=lfac)
    info = meshes.write(out / "buildings.bin")
    info.update(tile_m=meshes.tile_m, footprints=len(listing), deck_footprints=sorted(decks), parts=sum(len(v) for v in parts_of.values()),
                loose_parts=len(loose), walls=walls, roofs=roofs)
    if chosen:
        (out / "facades.json").write_text(json.dumps({"mode": mode, "buildings": chosen}, separators=(",", ":"),
                                                     ensure_ascii=False))
        counts: dict = {}
        for r in chosen:
            counts[r["type"]] = counts.get(r["type"], 0) + 1
        info["facades"] = {"mode": mode, "file": "facades.json", "buildings": len(chosen), "types": counts,
                           "codes": FC.TYPES, "ground_floor_m": FC.GROUND_FLOOR, "layout": FC.LAYOUT}
    return info, listing


def build_doors(M: Map, H: Ground, hints: dict, walk: dict | None = None, grid: np.ndarray | None = None) -> list[dict]:
    """A visible door with a small sign for every place a task ends or stops at, on the building at its crossing.

 The map puts each task at the middle of its crossing (``crossing``), out in the road. The door stands on the
 outermost wall drawn there (the footprint with its ground-floor tiers), at the spot of that wall nearest the
 crossing that has walkable pavement in front of it, and a little way in from a corner. Where it stands is the
 task's entrance (``entrance``, the same as ``at``): the real city judges arrival there."""
    feet = []
    tiers: dict[str, list] = {}
    for f in M.of("part"):
        p = f["properties"]
        if p.get("of") and (p.get("min_height_m") or 0) < 3.0:
            tiers.setdefault(p["of"], []).append(as_geom(f["geometry"]))
    for f in M.of("footprint"):
        g = as_geom(f["geometry"])
        if not g.is_empty:
            feet.append((f["properties"], g))
    places: dict[str, dict] = {}
    for f in M.of("task"):
        p = f["properties"]
        if p["role"] not in ("destination", "stop"):
            continue
        d = places.setdefault(p["place_id"], {"place_id": p["place_id"], "name": p["place"], "avenue": p["avenue"],
                                              "street": p["street"], "crossing": f["geometry"]["coordinates"],
                                              "tasks": [], "roles": []})
        d["tasks"].append(p["task"])
        if p["role"] not in d["roles"]:
            d["roles"].append(p["role"])

    def walkable(x: float, z: float) -> bool:
        if grid is None:
            return True
        i, k = int((x - walk["x0"]) / WALK_CELL), int((z - walk["z0"]) / WALK_CELL)
        return 0 <= i < grid.shape[1] and 0 <= k < grid.shape[0] and grid[k, i] >= 10

    used: list[tuple[str, np.ndarray]] = []
    doors = []
    for pid, d in places.items():
        P = np.array(d["crossing"], dtype=np.float64)
        sides = (hints.get(pid) or {}).get("side") or []
        best = None
        for props, g in feet:
            dist = g.distance(Point(P))
            if dist > 60:
                continue
            c = np.array([g.centroid.x, g.centroid.y]) - P
            if any(float(c @ SIDES[s]) <= 0 for s in sides):
                continue
            if best is None or dist < best[0]:
                best = (dist, props, g)
        if best is None:
            raise SystemExit(f"no building for the door of {pid} near {P.tolist()}")
        _, props, g = best
        drawn = union([g, *tiers.get(props["id"], [])])
        outer = max(polygons(drawn), key=lambda q: q.area)
        outer = shapely.geometry.polygon.orient(outer, sign=-1.0)
        ring = np.asarray(outer.exterior.coords)
        # candidate spots every half metre round the wall, each with the outward normal of its edge
        cands = []
        for a, b in zip(ring[:-1], ring[1:]):
            L = float(np.hypot(*(b - a)))
            if L < 2.8:
                continue
            u = (b - a) / L
            n = np.array([-u[1], u[0]])
            for t in np.arange(1.4, L - 1.4 + 1e-9, 0.5):
                Q = a + u * t
                if outer.contains(Point(Q + n * 0.5)):
                    n = -n
                ok = walkable(*(Q + n * 1.2)) and walkable(*(Q + n * 2.5))
                taken = any(other == props["id"] and np.hypot(*(Q - q)) < 8 for other, q in used)
                cands.append((not ok, taken, float(np.hypot(*(Q - P))), Q, n.copy()))
        cands.sort(key=lambda c: (c[0], c[1], c[2]))
        bad, _, dist, Q, n = cands[0]
        used.append((props["id"], Q))
        ground = float(H(Q[0] + n[0] * 1.5, Q[1] + n[1] * 1.5)) + KERB
        at = [round(float(Q[0]), 2), round(float(Q[1]), 2)]
        doors.append({**d, "at": at, "entrance": at,
                      "normal": [round(float(n[0]), 4), round(float(n[1]), 4)], "y": round(ground, 2),
                      "building": props["id"], "building_name": props.get("name") or props.get("address") or "",
                      "from_crossing_m": round(dist, 1), "pavement_in_front": not bad,
                      "label": f"{d['name']}", "sub": f"{d['avenue']} and {d['street']}"})
    return doors


def door_on_face(M: "Map | None", building: str | None, at: list, normal: list) -> tuple[list, float]:
    """ A door moved out along its normal onto the outermost drawn face of its building (its footprint and
 the OSM tiers that start under 3 m), within 3 m: a tier drawn proud of the footprint hid the Whitcomb Pharmacy's
 door 1.4 m inside it. Returns the door point and how far it moved."""
    if M is None or not building:
        return at, 0.0
    gs = [as_geom(f["geometry"]) for f in M.features if (f["properties"]["kind"] == "footprint" and f["properties"]["id"] == building)
          or (f["properties"]["kind"] == "part" and f["properties"].get("of") == building and (f["properties"].get("min_height_m") or 0) < 3.0)]
    if not gs:
        return at, 0.0
    u = union(gs)
    x, z = at
    nx, nz = normal
    hit = LineString([(x - nx * 3.0, z - nz * 3.0), (x + nx * 3.0, z + nz * 3.0)]).intersection(u)
    offs = [(c[0] - x) * nx + (c[1] - z) * nz for g in getattr(hit, "geoms", [hit]) if not g.is_empty for c in g.coords]
    if not offs:
        return at, 0.0
    far = max(offs)  # (also back onto the face when the door stood in front of it, as the Pemberton Cafe's did, 1.2 m)
    if abs(far) <= 0.05:
        return at, 0.0
    far += 0.02
    return [round(x + nx * far, 2), round(z + nz * far, 2)], round(far, 2)  # far < 0: moved in


def added_doors(root: Path | None = None, M: "Map | None" = None) -> list[dict]:
    """(the errand tasks) The named places added by hand (``config/places_added.yaml``), as doors in the
 shape ``build_doors`` gives: each on a real building's front, its ``entrance`` its ``at``. No task names them in
 the frozen release, so ``tasks`` is empty; ``roles`` is stop."""
    import yaml

    root = root or config.ROOT
    # the task stops' doors and signs come from the world's one naming table, config/places.yaml (each
    # place's door, sign and build blocks), read at every build, so a rename is one edit there and a rebuild
    pf = root / "config" / "places.yaml"
    if pf.is_file():
        out = []
        for p in (yaml.safe_load(pf.read_text(encoding="utf-8")) or {}).get("places") or []:
            d, sg, b = p.get("door") or {}, p.get("sign") or {}, p.get("build") or {}
            if not (d.get("xz") and sg.get("text") and b.get("place_id")):
                continue
            at = [round(float(d["xz"][0]), 2), round(float(d["xz"][1]), 2)]
            at, moved = door_on_face(M, b.get("building"), at, d["normal"])
            out.append({"place_id": b["place_id"], "door_moved_out_m": moved, "name": sg["text"], "avenue": b.get("avenue"), "street": b.get("street"),
                        "crossing": at, "tasks": [], "roles": ["stop"], "at": at, "entrance": at,
                        "normal": [round(float(d["normal"][0]), 4), round(float(d["normal"][1]), 4)], "y": round(float(d["y"]), 2),
                        "building": b.get("building"), "building_name": b.get("building_name") or "", "from_crossing_m": 0.0,
                        "pavement_in_front": True, "label": sg["text"], "sub": sg.get("sub") or "", "added": p.get("kind") or True,
                        "shop": True, "id": p.get("id")})
        return out
    f = root / "config" / "places_added.yaml"
    if not f.is_file():
        return []
    out = []
    for p in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("places") or []:
        at = [round(float(p["at"][0]), 2), round(float(p["at"][1]), 2)]
        out.append({"place_id": p["place_id"], "name": p["name"], "avenue": p["avenue"], "street": p["street"],
                    "crossing": at, "tasks": [], "roles": ["stop"], "at": at, "entrance": at,
                    "normal": [round(float(p["normal"][0]), 4), round(float(p["normal"][1]), 4)], "y": round(float(p["y"]), 2),
                    "building": p["building"], "building_name": p.get("building_name") or "", "from_crossing_m": 0.0,
                    "pavement_in_front": True, "label": p["name"], "sub": p.get("sub") or f"{p['avenue']} and {p['street']}",
                    "added": p.get("kind") or True})
    return out


# ---- stage 5: street things; stage 6: people and cars ---------------------------------------------------------------
THINGS = ("tree", "hydrant", "seating", "bus_shelter", "linknyc", "signal", "stop")


def build_things(M: Map, grid: np.ndarray, walk: dict) -> dict:
    """Each street thing of the map with the way its front faces (radians, a model's +z turned to face (sin, cos)):
 hydrants, shelters and kiosks toward the road, seats away from it, stop signs along the street; a signal's heads
 face its junction. Where each stands is the placement audit's 3D rules (``placement.py``): a signal at its
 corner, a thing a hand's width into the road on the pavement, a bus shelter facing its own street and back from
 the kerb."""
    lines = [as_geom(f["geometry"]) for f in M.of("street")]
    labels = [PL.street_key(f["properties"].get("label")) for f in M.of("street")]
    crossings = [as_geom(f["geometry"]) for f in M.of("area", "crossing")]
    placer = PL.ThingPlacer(PL.WalkCells(grid, walk), lines, labels, shapely.STRtree(lines), crossings,
                            shapely.STRtree(crossings), M.area.boundary)
    out: dict = {k: [] for k in THINGS}
    ids: dict = {k: [] for k in THINGS}
    for kind in THINGS:
        for f in M.of("marker", kind):
            x, z = f["geometry"]["coordinates"]
            fid = f["properties"].get("id")
            if kind == "signal":
                node = (x, z)
                spot = placer.signal(x, z)
                if spot is None:
                    continue
                x, z = spot
                out[kind].append([round(x, 2), round(z, 2), round(math.atan2(node[0] - x, node[1] - z), 3)])
                ids[kind].append(fid)
                continue
            x, z = placer.snap(kind, x, z)
            line = placer.street_of(kind, x, z, f["properties"].get("on_street"))
            q = line.interpolate(line.project(Point(x, z)))
            rx, rz = q.x - x, q.y - z
            n = math.hypot(rx, rz) or 1.0
            rx, rz = rx / n, rz / n
            if kind == "bus_shelter":
                # the street's own way along, so the box (6.1 by 2 m, its long side along the street) faces it squarely
                a, b = line.interpolate(max(0.0, line.project(q) - 2.0)), line.interpolate(line.project(q) + 2.0)
                dx, dz = b.x - a.x, b.y - a.y
                m = math.hypot(dx, dz) or 1.0
                nx, nz = -dz / m, dx / m
                if nx * rx + nz * rz < 0:
                    nx, nz = -nx, -nz
                rx, rz = nx, nz
                x, z = placer.shelter_back(x, z, rx, rz)
            along = math.atan2(-rz, rx)  # along the street: the road's direction turned a quarter
            face = {"hydrant": math.atan2(rx, rz), "bus_shelter": math.atan2(rx, rz), "linknyc": along,
                    "seating": math.atan2(-rx, -rz), "stop": along, "tree": 0.0, "signal": math.atan2(rx, rz)}[kind]
            out[kind].append([round(x, 2), round(z, 2), round(face, 3)])
            ids[kind].append(fid)
    return {"kinds": out, "ids": ids, "counts": {k: len(v) for k, v in out.items()}, **placer.counts}


def lane_band(fits: dict | None, lines, tree, x: float, z: float) -> str | None:
    """which of its street's lanes a point stands in (the 2D map's section, fitted between the drawn kerbs as the
 paint is): parking, travel, bus, bike or buffer, or None off any fitted street."""
    if not fits:
        return None
    k = tree.nearest(Point(x, z))
    sid, line = lines[k]
    fit = fits.get(sid)
    if fit is None or line.distance(Point(x, z)) > 15:
        return None
    _core, mp, _k, props = fit
    s = line.project(Point(x, z))
    a, b = line.interpolate(max(0.0, s - 1.0)), line.interpolate(min(line.length, s + 1.0))
    d = np.array([b.x - a.x, b.y - a.y])
    d /= np.hypot(*d) or 1.0
    c = line.interpolate(s)
    off = float((x - c.x) * -d[1] + (z - c.y) * d[0])  # metres right of the line (x east, z south)
    for band in props.get("section") or []:
        lo, hi = sorted((mp(band["from"]), mp(band["to"])))
        if lo <= off <= hi:
            return band["use"]
    return None


def build_life(M: Map, fits: dict | None = None) -> tuple[list, list, dict]:
    """The map's seeded people and cars, still; a car the map left standing on a crossing is not placed, so no
 crossing is ever shut by one. each car says which lane it stands in (``lane``): those in a parking lane stay
 parked when the traffic moves, the others give way to the moving traffic."""
    people = [{"id": f["properties"]["id"], "at": f["geometry"]["coordinates"], "heading": f["properties"]["heading_deg"]}
              for f in M.of("marker", "person")]
    crossings = shapely.STRtree([as_geom(f["geometry"]) for f in M.of("area", "crossing")])
    feet = shapely.STRtree([as_geom(f["geometry"]) for f in M.of("footprint")])  # never inside a building
    ids = StreetPieceIds()
    lines = [(ids(f["properties"].get("id")), as_geom(f["geometry"])) for f in M.of("street")]
    tree = shapely.STRtree([g for _i, g in lines])
    cars, dropped, inside = [], 0, 0
    for f in M.of("marker", "car"):
        p = f["properties"]
        x, z = f["geometry"]["coordinates"]
        h = math.radians(p["heading_deg"])
        fx, fz = math.sin(h), -math.cos(h)
        L, W = p.get("length_m", 4.6) / 2, p.get("width_m", 1.9) / 2
        body = Polygon([(x + fx * L - fz * W, z + fz * L + fx * W), (x + fx * L + fz * W, z + fz * L - fx * W),
                        (x - fx * L + fz * W, z - fz * L - fx * W), (x - fx * L - fz * W, z - fz * L + fx * W)])
        if len(crossings.query(body, predicate="intersects")):
            dropped += 1
            continue
        if len(feet.query(body, predicate="intersects")):
            inside += 1
            continue
        cars.append({"id": p["id"], "at": [x, z], "heading": p["heading_deg"], "length": p.get("length_m", 4.6),
                     "width": p.get("width_m", 1.9), "street": p.get("street"), "lane": lane_band(fits, lines, tree, x, z)})
    return people, cars, {"people": len(people), "cars": len(cars), "cars_left_off_crossings": dropped,
                          "cars_left_out_of_buildings": inside,
                          "cars_parked": sum(c["lane"] == "parking" for c in cars)}


# ---- the surfaces' records, for the hover card -----------------------------------------------------------------------
def surfaces(M: Map) -> list[dict]:
    """Every area feature of the release (roads, pavements, crossings, medians, plazas, parks, water) with its feature
 id, ``<release>#<n>``: its place in the frozen release's feature list, which never changes (the map's own record
 id beside it where it has one, an OSM way or a DOT plaza), its kind and source, and its outline simplified to
 0.3 m, so the card can name the surface under the mouse."""
    out = []
    for n, f in enumerate(M.features):
        p = f["properties"]
        if p["kind"] != "area":
            continue
        g = as_geom(f["geometry"]).simplify(0.3)
        rings = [[[round(float(x), 1), round(float(z), 1)] for x, z in np.asarray(q.exterior.coords)[:-1]]
                 for q in polygons(g)]
        if not rings:
            continue
        b = g.bounds
        out.append({"fid": n, "kind": p.get("area"), "id": p.get("id"), "source": p.get("source"), "name": p.get("name"),
                    "box": [round(v, 1) for v in b], "rings": rings})
    return out


# ---- the whole build ----------------------------------------------------------------------------------------------
def views(M: Map) -> dict:
    """The page's named camera views, fitted to the area (the page used fixed ones, set for the
 old map): the overview from the south west, high, at the area's middle; top, straight down over it; street, low,
 from the area's south end looking uptown along the grid."""
    x0, z0, x1, z1 = M.area.bounds
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    span = max(x1 - x0, z1 - z0)
    c = M.area.centroid
    south = c.x - UPTOWN[0] * 0.35 * span, c.y - UPTOWN[1] * 0.35 * span
    r = lambda v: [round(float(q), 1) for q in v]  # noqa: E731
    return {"overview": {"pos": r([cx - 0.75 * span, 0.62 * span, cz + 0.72 * span]), "target": r([cx, 0, cz])},
            "top": {"pos": r([cx, 1.9 * span, cz + 1]), "target": r([cx, 0, cz])},
            "street": {"pos": r([south[0], 60, south[1]]), "target": r([c.x, 20, c.y])}}


def build(cfg: dict | None = None, stage: int | None = None) -> dict:
    cfg = cfg or config.load()
    c3 = cfg["city3d"]
    stage = int(stage or c3["stage"])
    out = config.path("city3d_data", cfg)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    copy, manifest = copy_release(cfg)
    M = Map(copy / "midtown.geojson")
    x0, z0, x1, z1 = M.area.bounds
    margin = 300.0
    H = Ground(cfg, M.frame, (x0 - margin, z0 - margin, x1 + margin, z1 + margin))
    index: dict = {
        "title": "The real Midtown in 3D ()",
        "stage": {"n": stage, "of": len(STAGES), "name": STAGES[stage - 1][0], "what": STAGES[stage - 1][1],
                  "names": [s[0] for s in STAGES]},
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "release": {"name": manifest["release"], "tag": manifest["tag"], "frozen_at": manifest["frozen_at"],
                    "sha256": manifest["files"]["midtown.geojson"]["sha256"],
                    "copy": str(copy.relative_to(config.ROOT))},
        "frame": M.frame,
        "area": {"polygons": [{"name": p["name"], "xz": p["xz"]} for p in M.header["area"]["polygons"]],
                 "bounds": [round(v, 2) for v in M.area.bounds]},
        "heightfield": H.write(out / "heights.bin"),
        "elevation": {k: H.provenance.get(k) for k in ("source", "licence", "fetched_utc", "url")} | {
            "sha256": H.provenance["file"]["sha256"], "bytes": H.provenance["file"]["bytes"]},
        "kerb_m": KERB, "sink_m": SINK, "water_y": WATER_Y, "grid_deg": GRID_DEG,
        "credits": ["NYC Open Data", "OpenStreetMap contributors (ODbL)", "U.S. Geological Survey 3DEP (public domain)"],
        # every source of the map by its key, for the layers panel and the hover card
        "sources": {k: {x: v.get(x) for x in SOURCE_KEYS}
                    for where in ("sources", "corridor_sources", "lane_sources")
                    for k, v in (M.header.get(where) or {}).items()}
                   | {k: {x: v.get(x) for x in SOURCE_KEYS}
                      for ext in (M.header.get("extension_sources") or {}).values() for k, v in ext.items()},
        "credit": str(c3["credit"]),
        "layers": {},
    }
    if c3.get("moving_stage"):
        n = int(c3["moving_stage"])
        index["moving"] = {"n": n, "of": len(MOVING), "name": MOVING[n - 1], "names": MOVING}
    near = M.area.buffer(100.0)
    fits = None
    index["layers"]["ground"] = build_ground(M, H, out, near)
    if stage >= 2:
        walk_grid, index["walk"] = build_walk(M, out)
        inferred = index["walk"].pop("inferred")
        undrawn = index["walk"].pop("undrawn")
        walk_under = index["walk"].pop("under")
        index["layers"]["roads"] = build_roads(M, H, out, inferred, undrawn)
    if stage >= 3:
        info, listing = build_buildings(M, H, out, c3.get("facades"))
        index["layers"]["buildings"] = info
        (out / "buildings.json").write_text(json.dumps({"buildings": listing}, separators=(",", ":")))
        index["doors"] = build_doors(M, H, c3.get("doors") or {}, index["walk"], walk_grid)
    if stage >= 2 and M.of("lane_line"):
        # the lane paint, from the 2D map's lanes: src/city3d/paint.py
        paint = build_paint(M, H, out)
        index["layers"].update({f"paint_{k}": v for k, v in paint["layers"].items()})
        index["paint"] = paint["counts"]
        # the bus and bike lanes' records, for the hover card (lanes.json)
        keep = {"bus_lane": ("id", "street", "facility", "direction", "lane_type", "colour", "hours", "days", "routes",
                             "dataset"),
                "bike_lane": ("id", "bike_lane", "street", "facility", "facility_class", "side_source", "dataset")}
        recs = [{"kind": f["properties"]["kind"], "line": [[round(x, 1), round(z, 1)] for x, z in line.coords],
                 **{q: f["properties"].get(q) for q in keep[f["properties"]["kind"]]}}
                for f, line in ((f, max(getattr(g, "geoms", [g]), key=lambda q: q.length)) for f, g in paint["fitted"]
                                if not g.is_empty)]
        # review: and every lane line's record (its id, kind and street), for the card over the lane paint
        recs += [{"kind": "lane_line", "line": [[round(x, 1), round(z, 1)] for x, z in f["geometry"]["coordinates"]],
                  "id": f["properties"].get("id"), "sub": f["properties"].get("lane_line"),
                  "street": f["properties"].get("street"), "paint": f["properties"].get("paint")}
                 for f in M.of("lane_line")]
        (out / "lanes.json").write_text(json.dumps({"lanes": recs}, separators=(",", ":"), ensure_ascii=False))
        # the road network the moving traffic drives, its lanes fitted to the drawn kerbs as the paint's are
        road = union([as_geom(f["geometry"]) for f in M.of("area", "road")])
        fits = fit_streets(M, road)
        network = build_network(M, fits, M.area, GRID_DEG)
        (out / "network.json").write_text(json.dumps(network, separators=(",", ":"), ensure_ascii=False))
        index["network"] = {"file": "network.json", "counts": network["counts"], "viaduct_m": network["viaduct_m"]}
    if stage >= 2:
        # review: each surface of the map (its area features) with its feature id, for the hover card
        (out / "surfaces.json").write_text(json.dumps({"release": manifest["release"], "surfaces": surfaces(M)},
                                                      separators=(",", ":"), ensure_ascii=False))
    if stage >= 5:
        index["things"] = build_things(M, walk_grid, index["walk"])
    if stage >= 3 and "network" in index:
        # the walk graph the moving crowd walks, on the walk network's own cells, across the road network's zebras
        walknet = build_walknet(M, fits, walk_grid, index["walk"],
                                json.loads((out / "network.json").read_text()), index.get("doors", []), StreetPieceIds(),
                                under=walk_under)
        (out / "walknet.json").write_text(json.dumps(walknet, separators=(",", ":"), ensure_ascii=False))
        index["walknet"] = {"file": "walknet.json", "counts": walknet["counts"]}
    if stage >= 3:
        #
        index["doors"] = index.get("doors", []) + added_doors(M=M)
    if stage >= 6:
        index["people"], index["cars"], index["life"] = build_life(M, fits if M.of("lane_line") else None)
    index["junctions"] = [{"name": f["properties"]["name"], "centre": f["properties"]["centre"]}
                          for f in M.of("junction")]
    # a task's `at` is the map's (the middle of its crossing); a destination's or stop's `entrance` is its door, where
    # the real city judges arrival
    entrance = {d["place_id"]: d["entrance"] for d in index.get("doors", [])}
    index["tasks"] = [{"id": f["properties"]["id"], "task": f["properties"]["task"], "role": f["properties"]["role"],
                       "at": f["geometry"]["coordinates"], "place": f["properties"].get("place"),
                       "place_id": f["properties"].get("place_id"), "facing": f["properties"].get("facing")}
                      | ({"entrance": entrance[f["properties"]["place_id"]]}
                         if f["properties"].get("place_id") in entrance else {})
                      for f in M.of("task")]
    # where the walker starts: the release's ``start`` point (the map has no tasks). The page's
    # walker (web/src/real/layers/walker.js) still begins at the first task's start, so while there are no tasks the
    # start stands in as that first entry; ``index.start`` is the one place to read it from
    starts = [{"id": f["properties"]["id"], "task": None, "role": "start", "at": f["geometry"]["coordinates"],
               "place": f["properties"].get("what"), "place_id": None, "facing": f["properties"].get("facing")}
              for f in M.of("start")]
    if starts:
        index["start"] = starts[0]
        if not index["tasks"]:
            index["tasks"] = starts[:1]
    index["views"] = views(M)
    # (the map, option A) the zones (config city3d.zones, zones.py): the walkable fence, the motion zone and
    # the task zone; the fence applied last, after everything else was built from the whole map
    zs = ZN.zones(cfg, M.frame)
    for name in ("walkable", "motion_zone", "task_zone", "hard_zone"):   # option A: hard_zone added
        if name in zs:
            index[name] = zs[name]
    if "walkable" in zs and "walknet" in index:
        index["fence"] = ZN.fence(index, out, walk_grid, zs["walkable"]["xz"])
    (out / "index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    return index
