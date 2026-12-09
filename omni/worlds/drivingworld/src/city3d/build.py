# C04, raise the frozen 2D release into the Bay Area's 3D tiles, offline, stage by stage
"""``build(stage)`` reads only the checked copy of release ``city3d.release`` (``release.copy_release``) and the USGS
3DEP tiles in ``data/region/`` (checked against their provenance), and writes the city the page draws under
``paths.city3d_page``/``data/``:

| file | what |
|---|---|
| ``index.json`` | the stage, the release, the frame, the grid, every tile with its box, size and layers, the spots, the downtowns |
| ``tiles/<level>/<i>_<k>.bin`` | the detail tiles (512 m, level 8; or a whole 2048 m block, level 6): heights, ground, roads, lanes, buildings |
| ``mid/<i>_<k>.bin`` | the far view of each 2048 m block: the ground every 64 m, freeways, building columns, tall towers |
| ``far/<i>_<k>.bin`` | the far view of each 8192 m tile: the ground every 256 m and columns 128 m wide |
| ``walk/<downtown>.bin`` | stage 2: each downtown's walk network, 0.5 m cells, run-length coded, and its heights |
| ``levels.json`` | stage 2: the raised roads' solved heights (bridges, flyovers, decks), for the tests and the cars |
| ``bridges.json`` | stage 2 (C05): the real bridges' kit pieces, and each bridge's towers, figures and views |
| ``things.json`` | stage 5: trees, signals, stop and yield signs and furniture, each with its height and facing |
| ``life.json`` | stage 6: the downtowns' still people and cars |
| ``network/<i>_<k>.json`` | C06: the road network the moving traffic drives, one file per 2048 m block (``network.py``) |
| ``signs/<i>_<k>.json`` | the road signs at the network's junctions, one file per 2048 m block (``signs.py``) |

Nothing here fetches from the internet or reads another world. The work files (``paths.city3d_work``) are rebuilt each time.
"""
from __future__ import annotations

import json
import pickle
import shutil
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import shapely

from californiaworld import config
from . import block, bridges, facts, far, network, walk, walknet
from . import geom as G
from .dem import DEM, Frame
from .levels import joined, solve
from .mesh import as_geom, polygons
from .release import Grid, copy_release, sha256, split

STAGES = [
    ("ground", "the hills from USGS 3DEP, the bay, lakes and reservoirs, parks; the tile grid, loaded by distance"),
    ("roads", "every road as its surface, freeways on their levels, bridges on piers, the Bay Bridge's two decks, "
              "tunnels, pavements, lane lines, the downtowns' walk network"),
    ("buildings", "every footprint and tier at its height, flat roofs, its colour, light baked in"),
    ("the explorer", "NYC World's walker in the downtowns on the walk network, and a free camera to fly anywhere"),
    ("street things", "trees, signals, stop and yield signs and furniture as instanced kit pieces"),
    ("people and cars", "the map's still people and cars in the downtowns, instanced"),
]
RIVERS = ("river", "stream", "canal", "drain", "tidal_channel")
# C06, the moving life, built in its own six stages on the 3D city's six
MOVING = [
    ("the road network and signals", "links, lanes, turns, junctions, stop lines, signal plans, speeds, heights"),
    ("traffic moves", "freeways, highways and streets at their speeds, merges, the bridges at their deck heights"),
    ("the crowd moves", "the downtowns' walk graphs, crossings on the walk signal, doors"),
    ("together", "giving way both ways, the walker among them, closures for everyone"),
    ("in a task", "tasks with seed and levers, run and replayed byte for byte"),
    ("speed and the panel", "the highest levers at the spots, the step time, the panel and the hover card"),
]


def water_levels(water: list, dem: DEM) -> dict:
    """Each water body's surface: the sea at 0 m (3DEP's flattened bay), a lake or reservoir flat at the median of
 3DEP over it (lidar reads the water's surface), a river or anything with more than 2.5 m of fall draped."""
    out = {}
    for seq, f in water:
        p = f["properties"]
        if p.get("water") == "sea":
            out[seq] = {"level": 0.0, "mode": "flat"}
            continue
        if p.get("water") in RIVERS:
            out[seq] = {"level": 0.0, "mode": "drape"}
            continue
        g = as_geom(f["geometry"])
        pts = []
        for q in polygons(g):
            x0, z0, x1, z1 = q.bounds
            n = 12
            X, Z = np.meshgrid(np.linspace(x0, x1, n), np.linspace(z0, z1, n))
            m = shapely.contains_xy(q, X, Z)
            pts += list(zip(X[m], Z[m]))
            c = q.representative_point()
            pts.append((c.x, c.y))
        a = np.array(pts)
        h = dem.sample(a[:, 0], a[:, 1])
        lo, hi = np.percentile(h, 10), np.percentile(h, 90)
        out[seq] = {"level": round(float(np.median(h)), 2), "mode": "flat" if hi - lo < 2.5 else "drape"}
    return out


def dem_paths(cfg: dict) -> list[Path]:
    """The 3DEP tiles, each checked against data/region/provenance.json (its size and sha256)."""
    region = config.path("data_region", cfg)
    prov = json.loads((region / "provenance.json").read_text())["sources"]
    out = []
    for d in cfg["bayarea"]["sources"]["dem"]:
        p = region / d["file"]
        if p.stat().st_size != prov[d["file"]]["size_bytes"] or sha256(p) != prov[d["file"]]["sha256"]:
            raise SystemExit(f"{p}: differs from data/region/provenance.json; fetch it again (scripts/fetch_region.py)")
        out.append(p)
    return out


def build(stage: int | None = None, only: list | None = None, workers: int | None = None, log=print) -> dict:
    cfg = config.load()
    c3 = cfg["city3d"]
    stage = int(stage or c3["stage"])
    t0 = time.time()
    page = config.path("city3d_page", cfg)
    work = config.path("city3d_work", cfg)
    data = page / "data"
    if only is None and data.exists():
        shutil.rmtree(data)
    data.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    copy, manifest = copy_release(cfg, config.path("releases", cfg), config.path("release_copy", cfg))
    mapfile = copy / "map2d_bayarea.ndjson.gz"
    t = cfg["bayarea"]["tiles"]
    grid = Grid(float(t["x0"]), float(t["z0"]), float(c3["block_m"]), float(c3["detail_m"]), float(c3["far_m"]))
    log(f"release {manifest['release']} copied and checked ({time.time() - t0:.0f} s)")
    S = split(mapfile, work, grid)
    header = S["header"]
    log(f"split into {len(S['blocks'])} blocks ({time.time() - t0:.0f} s)")
    origin = (header["origin"]["lon"], header["origin"]["lat"])
    paths = dem_paths(cfg)
    dem = DEM(paths, Frame(*origin))
    # C05: the real bridges' decks and pieces; the streets joined to the decks' ends are solved too, to ramp down
    bridge_plan = bridges.plan(S["roads"], dem, facts.load(), float(c3["max_grade"]), log=log)
    approaches = bridge_plan.approaches(S["lines"], S["roads"])
    log(f"bridges: {len(approaches)} approach streets solved")
    # C11: and the streets joined to every solved road's ends, so a raised end falls along the street it meets
    ramps = joined(S["lines"], S["roads"] + approaches)
    log(f"levels: {len(ramps)} streets joined to the solved roads' ends solved too")
    approaches = approaches + ramps
    levels = solve(S["roads"] + approaches, S["lines"], dem, c3, log=log, pin=bridge_plan.pin, snap=bridge_plan.snap,
                   floor=bridge_plan.floor)
    (work / "levels.pkl").write_bytes(pickle.dumps(levels))
    water = water_levels(S["water"], dem)
    ctx = {"c3": c3, "stage": stage, "grid": grid, "out": data, "work": work, "levels_file": str(work / "levels.pkl"),
           "water": water, "dem_paths": [str(p) for p in paths], "origin": origin, "downtowns": c3["downtowns"]}
    (work / "ctx.pkl").write_bytes(pickle.dumps(ctx))
    keys = [tuple(k) for k in S["blocks"]]
    if only:
        keys = [k for k in keys if k in set(map(tuple, only))]
    metas = []
    with ProcessPoolExecutor(max_workers=workers or int(c3["workers"]), initializer=block.init,
                             initargs=(str(work / "ctx.pkl"),)) as ex:
        for i, m in enumerate(ex.map(block.build_block, keys, chunksize=1)):
            metas.append(m)
            if (i + 1) % 50 == 0:
                log(f"blocks: {i + 1} of {len(keys)} ({time.time() - t0:.0f} s)")
    log(f"blocks built ({time.time() - t0:.0f} s)")
    fars = far.build_far(work, data, grid, c3, stage, [tuple(m["key"]) for m in metas])
    index: dict = {
        "title": "The Bay Area in 3D (C04)",
        "stage": {"n": stage, "of": len(STAGES), "name": STAGES[stage - 1][0], "what": STAGES[stage - 1][1],
                  "names": [s[0] for s in STAGES]},
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "release": {"name": manifest["release"], "tag": manifest["tag"], "frozen_at": manifest["frozen_at"],
                    "sha256": manifest["files"]["map2d_bayarea.ndjson.gz"]["sha256"],
                    "copy": str(copy.relative_to(config.ROOT)) if copy.is_relative_to(config.ROOT) else copy.name},
        "frame": {"origin": header["origin"], "proj": Frame(*origin).proj, "axes": "x east, z south, y up, metres"},
        "area": {"ring": header["area"]["ring_xz"]},
        "grid": {"x0": grid.x0, "z0": grid.z0, "block": grid.block, "detail": grid.detail, "far": grid.far,
                 "size0": float(t["size0_m"])},
        "elevation": {"source": "U.S. Geological Survey 3DEP 1/3 arc-second DEM (public domain)",
                      "files": {p.name: json.loads((config.path("data_region", cfg) / "provenance.json").read_text())
                                ["sources"][p.name]["sha256"] for p in paths}},
        "kerb_m": float(c3["kerb_m"]), "sink_m": block.SINK,
        "credit": str(c3["credit"]),
        "downtowns": c3["downtowns"],
        "tiles": [tt for m in metas for tt in m["tiles"]],
        "mid": [m["mid"] for m in metas],
        "far": fars,
        "named": [b for m in metas for b in m.get("named", [])],
        "counts": {},
    }
    for m in metas:
        for k, v in m.get("counts", {}).items():
            agg = index["counts"].setdefault(k, {} if isinstance(v, dict) else 0)
            if isinstance(v, dict):
                for kk, vv in v.items():
                    agg[kk] = round(agg.get(kk, 0) + vv, 1)
            else:
                index["counts"][k] = agg + v
    if stage >= 2:
        index["walk"] = walk.build_walk(S, work, data, c3, dem, grid, levels, log=log)
        lv = {str(s): {"xz": np.round(L["xz"], 2).tolist(), "y": np.round(L["y"], 2).tolist(),
                       "base": np.round(L["base"], 2).tolist(), "bridge": L["bridge"], "tunnel": L["tunnel"],
                       "deck": L["deck"], "layer": L["layer"]} for s, L in levels.items()}
        (data / "levels.json").write_text(json.dumps(lv, separators=(",", ":")))
        index["levels"] = {"file": "levels.json", "roads": len(lv)}
    if stage >= 5:
        things: dict = {}
        for m in metas:
            for k, v in m.get("things", {}).items():
                things.setdefault(k, []).extend(v)
        (data / "things.json").write_text(json.dumps({"kinds": things}, separators=(",", ":")))
        index["things"] = {"file": "things.json", "counts": {k: len(v) for k, v in things.items()}}
    if stage >= 6:
        people = [p for m in metas for p in m.get("people", [])]
        cars = [c for m in metas for c in m.get("cars", [])]
        (data / "life.json").write_text(json.dumps({"people": people, "cars": cars}, separators=(",", ":")))
        index["life"] = {"file": "life.json", "people": len(people), "cars": len(cars)}
    if stage >= 2:
        pieces, named = bridge_plan.pieces(dem)
        bridges.settle_views(named, levels)
        (data / "bridges.json").write_text(json.dumps({**pieces.json(), "named": named}, separators=(",", ":")))
        index["bridges"] = {"file": "bridges.json", "named": [{"id": b["id"], "name": b["name"]} for b in named],
                            "pieces": pieces.count()}
    if stage >= 6 and int(c3.get("moving_stage") or 0) >= 1:
        index.update(moving(cfg, S, levels, data, work, grid, log))
        # C07: the car's navigation over that network (a whole build keeps the car: the page draws it with a route)
        from city3d.routing import build_routing
        index["route"] = build_routing(cfg, data, mapfile, log, index=index)
        # (the road signs, on the network's junctions: src/city3d/signs.py)
        from city3d.signs import build_signs
        index["signs"] = build_signs(data, index, mapfile, config.path("region_work", cfg) / "osm" / "buildings.ndjson", log)
    index["spots"] = spots(cfg, S, Frame(*origin), levels)
    index["bytes"] = sum(p.stat().st_size for p in data.rglob("*") if p.is_file())
    (data / "index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    log(f"stage {stage} of {len(STAGES)}: {STAGES[stage - 1][0]}; {len(index['tiles'])} detail tiles, "
        f"{len(index['mid'])} blocks, {len(fars)} far tiles, {index['bytes'] / 1e9:.2f} GB ({time.time() - t0:.0f} s)")
    return index


def spots(cfg: dict, S: dict, frame: Frame, levels: dict) -> list[dict]:
    """The review spots in plan metres: a crossing of two of the map's streets (by name, as the map writes them), a
 published coordinate, or the Bay Bridge's upper deck (the solved upper deck's point nearest a coordinate)."""
    from shapely.geometry import LineString
    out = []
    for s in cfg["city3d"]["spots"]:
        e = dict(s)
        if "crossing" in s:
            a, b = (n.upper() for n in s["crossing"])
            ga = [LineString(c) for n, c in S["names"] if n == a]
            gb = [LineString(c) for n, c in S["names"] if n == b]
            hit = None
            for la in ga:
                for lb in gb:
                    x = la.intersection(lb)
                    if not x.is_empty:
                        hit = x if isinstance(x, shapely.Point) else x.representative_point()
                        break
                if hit is not None:
                    break
            if hit is not None:
                e["xz"] = [round(hit.x, 2), round(hit.y, 2)]
        elif s.get("deck"):
            # the solved deck's vertex nearest the coordinate given
            x, z = frame.xz(*s["lonlat"])
            best = None
            for seq, L in levels.items():
                if L.get("deck") != s["deck"] or not L["bridge"]:
                    continue
                d = np.hypot(L["xz"][:, 0] - float(x), L["xz"][:, 1] - float(z))
                j = int(d.argmin())
                if best is None or d[j] < best[0]:
                    best = (float(d[j]), float(L["xz"][j][0]), float(L["xz"][j][1]), float(L["y"][j]), seq)
            if best:
                e["xz"] = [round(best[1], 2), round(best[2], 2)]
                e["y"] = round(best[3], 2)
                e["road"] = best[4]
        elif "lonlat" in s:
            x, z = frame.xz(*s["lonlat"])
            e["xz"] = [round(float(x), 2), round(float(z), 2)]
        out.append(e)
    return out


def moving(cfg: dict, S: dict, levels: dict, data: Path, work: Path, grid: Grid, log=print) -> dict:
    """C06: the road network (``network.py``) in blocks under ``data/network/`` and, from the moving life's stage 3,
 the downtowns' walk graphs (``walknet.py``) under ``data/walknet/``; the index's ``network``, ``walknet`` and
 ``moving`` entries, each folder's sha256 in its entry."""
    c3 = cfg["city3d"]
    k = int(c3["moving_stage"])
    t0 = time.time()
    crossings, towns = {}, {}
    for d in c3["downtowns"]:
        by = towns[d["id"]] = walk.features_in(S, work, grid, tuple(d["box"]))
        crossings[d["id"]] = walk.downtown_crossings(by, walk.ground_streets(by, levels, shapely.box(*d["box"])))
    net = network.build_network(S, levels, crossings, S["header"]["area"]["ring_xz"], S["header"]["patch"]["parts"],
                                float(cfg["map2d"]["street_edge_tolerance_m"]), log=log)
    net_dir = data / "network"
    if net_dir.exists():
        shutil.rmtree(net_dir)
    block_of = lambda x, z: (int(np.floor((x - grid.x0) / grid.block)), int(np.floor((z - grid.z0) / grid.block)))  # noqa: E731
    entry = network.write_blocks(net, block_of, net_dir)
    log(f"network: {net['counts']['links']} links, {net['counts']['nodes']} junctions, {len(entry['blocks'])} blocks, "
        f"{sum(b['bytes'] for b in entry['blocks']) / 1e6:.0f} MB ({time.time() - t0:.0f} s)")
    out = {"network": entry, "moving": {"n": k, "of": len(MOVING), "name": MOVING[k - 1][0], "what": MOVING[k - 1][1],
                                        "names": [m[0] for m in MOVING]}}
    if k >= 3:
        out["walknet"] = walk_graphs(c3, towns, levels, net, data, log)
    entry["sha256"] = tree_sha256(net_dir)
    if "walknet" in out:
        out["walknet"]["sha256"] = tree_sha256(data / out["walknet"]["dir"])
    return out


def tree_sha256(folder: Path) -> str:
    """One sha256 over a folder's files (their names and bytes, in name order): what a task's record names, so a
 replay knows it runs on the same network and walk graphs."""
    import hashlib
    h = hashlib.sha256()
    for f in sorted(folder.glob("*.json")):
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def walk_graphs(c3: dict, towns: dict, levels: dict, net: dict, data: Path, log=print) -> dict:
    """C06 stage 3: each downtown's walk graph for the moving crowd (``walknet.py``), from its walk raster (C04's
 ``walk/<id>.bin``), its streets on the ground, its footprints and the road network's zebras there."""
    out_dir = data / "walknet"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    graphs = []
    for d in c3["downtowns"]:
        t0 = time.time()
        cells, info = walk.read_raster(data / "walk" / f"{d['id']}.bin")
        by = towns[d["id"]]
        area = shapely.box(*d["box"])
        streets = []
        for seq, f in by.get("street", []):
            p = f["properties"]
            if walk.raised(levels.get(seq)):
                continue
            c = f["geometry"]["coordinates"]
            if len(c) < 2 or not G.drawn_as_road(p) or p.get("tunnel") or "service" in (p.get("road"), p.get("osm_highway")):
                continue
            line = shapely.LineString(c)
            if line.intersects(area):
                streets.append((p, line))
        zebras = [z for z in net["zebras"] if z.get("downtown") == d["id"]]
        # (C08: the ground turning vehicles sweep there, which the pavement lines keep clear of)
        sweeps = walknet.turn_sweeps(net["links"], d["box"])
        g = walknet.build_walknet(streets, [f for _s, f in by.get("footprint", [])], cells, info, zebras, sweeps)
        f = f"{d['id']}.json"
        (out_dir / f).write_text(json.dumps(g, separators=(",", ":")))
        graphs.append({"id": d["id"], "file": f, "box": d["box"], "counts": g["counts"], "bytes": (out_dir / f).stat().st_size})
        log(f"walk graph {d['id']}: {g['counts']} ({time.time() - t0:.0f} s)")
    return {"dir": out_dir.name, "downtowns": graphs}


def build_moving(log=print) -> dict:
    """C06 on its own: the moving life rebuilt over the 3D city already built (its index, tiles and level solver's
 work file kept), so a stage of C06 does not rebuild the tiles. Reads the checked release copy again."""
    cfg = config.load()
    c3 = cfg["city3d"]
    page, work = config.path("city3d_page", cfg), config.path("city3d_work", cfg)
    data = page / "data"
    index = json.loads((data / "index.json").read_text())
    copy, manifest = copy_release(cfg, config.path("releases", cfg), config.path("release_copy", cfg))
    if manifest["files"]["map2d_bayarea.ndjson.gz"]["sha256"] != index["release"]["sha256"]:
        raise SystemExit("the 3D city was built from another release: rebuild it (scripts/build_city3d.py)")
    t = cfg["bayarea"]["tiles"]
    grid = Grid(float(t["x0"]), float(t["z0"]), float(c3["block_m"]), float(c3["detail_m"]), float(c3["far_m"]))
    S = split(copy / "map2d_bayarea.ndjson.gz", work, grid, write=False)
    levels = pickle.loads((work / "levels.pkl").read_bytes())
    index.update(moving(cfg, S, levels, data, work, grid, log))
    index["bytes"] = sum(p.stat().st_size for p in data.rglob("*") if p.is_file())
    (data / "index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    return index


def build_route(log=print) -> dict:
    """C07: the car's navigation data (src/city3d/routing.py) over the road network already built: data/route/."""
    from city3d.routing import build_routing
    cfg = config.load()
    data = config.path("city3d_page", cfg) / "data"
    index = json.loads((data / "index.json").read_text())
    copy, _ = copy_release(cfg, config.path("releases", cfg), config.path("release_copy", cfg))
    index["route"] = build_routing(cfg, data, copy / "map2d_bayarea.ndjson.gz", log)
    index["bytes"] = sum(p.stat().st_size for p in data.rglob("*") if p.is_file())
    (data / "index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    return index


def build_signs_entry(log=print) -> dict:
    """The road signs (src/city3d/signs.py) over the network, routing and things already built: data/signs/, and
 the index's ``signs`` entry (the page draws them only where the index has it)."""
    from city3d.signs import build_signs
    cfg = config.load()
    data = config.path("city3d_page", cfg) / "data"
    index = json.loads((data / "index.json").read_text())
    if not index.get("network"):
        raise SystemExit("no road network built: the signs stand on its junctions (scripts/build_city3d.py --moving)")
    copy, _ = copy_release(cfg, config.path("releases", cfg), config.path("release_copy", cfg))
    buildings = config.path("region_work", cfg) / "osm" / "buildings.ndjson"
    if not buildings.is_file():
        log(f"signs: {buildings} is not there (tools/citymap's work): the blades show no block numbers")
    index["signs"] = build_signs(data, index, copy / "map2d_bayarea.ndjson.gz", buildings, log)
    index["bytes"] = sum(p.stat().st_size for p in data.rglob("*") if p.is_file())
    (data / "index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    return index


def build_freeway_signs_entry(log=print) -> dict:
    """The freeway overhead guide signs (src/city3d/freeway_signs.py) over the network already built:
 data/freeway_signs.json and the index's ``freeway_signs`` entry. The whole-map page draws them; a drive's chunk
 has them only when its task says ``freeway_signs: true`` (src/chunk/)."""
    from city3d.freeway_signs import build_freeway_signs
    cfg = config.load()
    data = config.path("city3d_page", cfg) / "data"
    index = json.loads((data / "index.json").read_text())
    if not index.get("network"):
        raise SystemExit("no road network built: the signs hang over its freeways (scripts/build_city3d.py --moving)")
    copy, _ = copy_release(cfg, config.path("releases", cfg), config.path("release_copy", cfg))
    pbf = config.path("data_region", cfg) / cfg["bayarea"]["sources"]["osm"]["file"]
    junctions = config.path("region_work", cfg) / "osm" / "nodes.ndjson"
    origin = index["frame"]["origin"]
    index["freeway_signs"] = build_freeway_signs(data, index, copy / "map2d_bayarea.ndjson.gz", pbf, junctions,
                                                 Frame(origin["lon"], origin["lat"]), log)
    # (the index's "bytes" is left as it was: a chunk copies it, so a new total would make a chunk cut now differ from
    # the cached one of the same id (tests/test_chunk.py); the file is some 100 KB, inside that total's 1% check)
    tmp = data / "index.json.part"
    tmp.write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    tmp.replace(data / "index.json")
    return index
