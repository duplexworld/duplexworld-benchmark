# C04, the frozen release's checked copy, and its features sorted into the build's 2048 m blocks
"""``copy_release(cfg)`` copies ``releases/<name>/`` beside the 3D build (``paths.release_copy``) and checks every
file against the release's manifest in git; the 3D city is raised from that copy only (ADR 0003), never from the 2D
work in progress. Copied from NYC World, commit 9030633, src/city3d/build.py ``copy_release``, unchanged but for the
paths.

``split(mapfile, work, grid)`` reads the map file once and writes, for each block of the tile grid, the features that
touch it (with a 64 m margin) as ``<seq>\\t<json>`` lines, ``seq`` being the feature's line number in the release, so
a feature drawn in pieces by several blocks is the same feature in each. Polygons that span more than four blocks
(the bay, the ocean, big parks) are cut to each block's box first. It also returns the lists the whole-region steps
need: the roads for the level solver and every road line, the water bodies, and the streets' names (the spots);
and (C06) every road with the properties the road network reads, and the signals, stop and yield signs.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import shutil
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import mapping, shape

MARGIN = 64.0
# C06: what the road network (src/city3d/network.py) reads of each road
DRIVE_KEYS = ("kind", "name", "ref", "osm_highway", "road", "one_way", "lanes", "lanes_forward", "lanes_backward",
              "lane_width_m", "road_width_m", "width_m", "maxspeed", "maxspeed_advisory", "cars", "c02", "from_node",
              "to_node", "bridge", "tunnel", "deck", "elev_m", "city", "turn_lanes", "turn_lanes_forward",
              "turn_lanes_backward", "source", "access")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_release(cfg: dict, releases: Path, copies: Path) -> tuple[Path, dict]:
    """The release's files copied beside the 3D build, each checked against the manifest in git."""
    name = cfg["city3d"]["release"]
    src = releases / name
    manifest = json.loads((src / "manifest.json").read_text())
    dest = copies / name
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


class Grid:
    """The tile grid (C03's origin): blocks of ``block`` metres, detail tiles of ``detail``, far tiles of ``far``."""

    def __init__(self, x0: float, z0: float, block: float, detail: float, far: float):
        self.x0, self.z0, self.block, self.detail, self.far = x0, z0, block, detail, far

    def blocks_of(self, b) -> list[tuple[int, int]]:
        x0, z0, x1, z1 = b
        i0 = int(math.floor((x0 - MARGIN - self.x0) / self.block))
        i1 = int(math.floor((x1 + MARGIN - self.x0) / self.block))
        k0 = int(math.floor((z0 - MARGIN - self.z0) / self.block))
        k1 = int(math.floor((z1 + MARGIN - self.z0) / self.block))
        return [(i, k) for i in range(i0, i1 + 1) for k in range(k0, k1 + 1)]

    def box(self, i: int, k: int, size: float | None = None) -> tuple[float, float, float, float]:
        s = size or self.block
        return (self.x0 + i * s, self.z0 + k * s, self.x0 + (i + 1) * s, self.z0 + (k + 1) * s)


def _bounds(coords) -> tuple[float, float, float, float]:
    a = np.asarray(_flat(coords), dtype=np.float64).reshape(-1, 2)
    return float(a[:, 0].min()), float(a[:, 1].min()), float(a[:, 0].max()), float(a[:, 1].max())


def _flat(c):
    if isinstance(c[0], (int, float)):
        return [c]
    out = []
    for x in c:
        out += _flat(x)
    return out


def layer_of(p: dict) -> int:
    """OSM's layer as a number (DataSF's own `layer` field names a map layer, not a level: 0)."""
    try:
        return int(float(p.get("layer") or 0))
    except (TypeError, ValueError):
        return 0


def split(mapfile: Path, work: Path, grid: Grid, write: bool = True) -> dict:
    """Sort the release's features into blocks; returns the header, the blocks and the region-wide lists: the roads
 the level solver raises, every road line, the water bodies and the streets' names. With ``write`` false (C06,
 the moving life rebuilt on its own) the block files already in ``work`` are kept as they are."""
    blocks = work / "blocks"
    if write:
        if blocks.exists():
            shutil.rmtree(blocks)
        blocks.mkdir(parents=True)
    out: dict = defaultdict(list)
    roads, water, lines, names, drive, controls = [], [], [], [], [], []
    with gzip.open(mapfile, "rt", encoding="utf-8") as f:
        header = json.loads(f.readline())["header"]
        for seq, line in enumerate(f, 1):
            feat = json.loads(line)
            p = feat["properties"]
            kind = p["kind"]
            g = feat["geometry"]
            b = _bounds(g["coordinates"])
            if kind == "roadway" or (kind == "street" and (p.get("bridge") or p.get("tunnel") or layer_of(p))):
                roads.append((seq, feat))
            if kind in ("roadway", "street"):
                lines.append((seq, kind, g["coordinates"], layer_of(p), bool(p.get("bridge")), bool(p.get("tunnel")),
                              p.get("elev_m")))
                # C06: every road with what the road network reads (src/city3d/network.py), slim
                drive.append((seq, {k: p[k] for k in DRIVE_KEYS if k in p}, g["coordinates"]))
            if kind in ("signal", "stop_sign", "give_way"):
                controls.append((seq, kind, g["coordinates"][:2], {k: p.get(k) for k in ("source", "id", "osm_id", "cnn")}))
            if kind == "street" and p.get("name"):
                names.append((str(p["name"]).upper(), g["coordinates"]))
            if kind == "water":
                water.append((seq, feat))
            if not write:
                continue
            keys = grid.blocks_of(b)
            raw = line.rstrip("\n")
            if len(keys) > 4 and g["type"] in ("Polygon", "MultiPolygon"):
                geom = shape(g)
                if not geom.is_valid:
                    geom = shapely.make_valid(geom)
                for key in keys:
                    x0, z0, x1, z1 = grid.box(*key)
                    cut = shapely.clip_by_rect(geom, x0 - MARGIN, z0 - MARGIN, x1 + MARGIN, z1 + MARGIN)
                    if cut.is_empty or cut.area < 1.0:
                        continue
                    out[key].append(f"{seq}\t" + json.dumps({"type": "Feature", "geometry": mapping(cut),
                                                               "properties": p}, separators=(",", ":")))
            else:
                for key in keys:
                    out[key].append(f"{seq}\t{raw}")
    for (i, k), rows in out.items() if write else ():
        (blocks / f"{i}_{k}.ndjson").write_text("\n".join(rows) + "\n", encoding="utf-8")
    keys = sorted(out) if write else sorted(tuple(int(v) for v in f.stem.split("_")) for f in blocks.glob("*.ndjson"))
    return {"header": header, "blocks": keys, "roads": roads, "water": water, "lines": lines,
            "names": names, "drive": drive, "controls": controls}


def read_block(work: Path, key: tuple[int, int]) -> list[tuple[int, dict]]:
    p = work / "blocks" / f"{key[0]}_{key[1]}.ndjson"
    if not p.exists():
        return []
    feats = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        s, j = line.split("\t", 1)
        feats.append((int(s), json.loads(j)))
    return feats
