# add ground heights from elevation rasters (USGS 3DEP) to a map's roads, buildings and points
"""Reads an NDJSON map (one feature a line, plan metres about an origin) and writes it again, gzipped, adding:

 roads (kind street or roadway): elev_m, the ground height at each vertex (0.1 m); ground_mean_m; and
 ground_start_m, ground_end_m, grade_pct where the map has none. A bridge or tunnel is not on the ground: its
 heights run straight from one end's ground to the other's (elev_source says which).
 footprints: ground_dem_m, the lowest ground at its outline's corners; ground_m where the map has none.
 points: ground_m where the map has none.

The rasters are lon, lat grids (GeoTIFF, heights in metres); bilinear between cells; a point off every raster or on
a no-data cell gets none. Water, parks and other areas are left as they are. What was added is counted in a small
JSON file (stats). A header can be put in front later as its own gzip member (gzip readers read members in turn).
"""
from __future__ import annotations

import gzip
import json
import math
from collections import Counter
from pathlib import Path

import numpy as np
import rasterio

from .frame import Frame

ROAD_KINDS = {"street", "roadway"}
POINT_KINDS = {"signal", "stop_sign", "give_way", "exit", "toll_booth", "marker", "interchange", "place"}


class Dem:
    def __init__(self, paths: list[Path]):
        self.tiles = []
        for p in paths:
            with rasterio.open(p) as r:
                a = r.read(1).astype(np.float32)
                nod = r.nodata
                if nod is not None:
                    a[a == nod] = np.nan
                a[a < -1000] = np.nan
                self.tiles.append((r.transform, a, r.bounds))
        self.sources = [p.name for p in paths]

    def sample(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        out = np.full(lon.shape, np.nan, dtype=np.float64)
        for tr, a, b in self.tiles:
            m = (lon >= b.left) & (lon <= b.right) & (lat >= b.bottom) & (lat <= b.top) & np.isnan(out)
            if not m.any():
                continue
            # pixel centres: col = (lon - left) / dx - 0.5
            c = (lon[m] - tr.c) / tr.a - 0.5
            r = (lat[m] - tr.f) / tr.e - 0.5
            c0 = np.clip(np.floor(c).astype(int), 0, a.shape[1] - 2)
            r0 = np.clip(np.floor(r).astype(int), 0, a.shape[0] - 2)
            fc, fr_ = np.clip(c - c0, 0, 1), np.clip(r - r0, 0, 1)
            v = (a[r0, c0] * (1 - fc) * (1 - fr_) + a[r0, c0 + 1] * fc * (1 - fr_) +
                 a[r0 + 1, c0] * (1 - fc) * fr_ + a[r0 + 1, c0 + 1] * fc * fr_)
            out[m] = v
        return out


def _pts(f) -> list:
    g, c = f["geometry"]["type"], f["geometry"]["coordinates"]
    k = f["properties"].get("kind")
    if k in ROAD_KINDS and g == "LineString":
        return c
    if k == "footprint":
        return (c[0] if g == "Polygon" else c[0][0])[:-1]
    if k in POINT_KINDS and g == "Point":
        return [c]
    return []


def _r1(v):
    return None if v is None or not math.isfinite(v) else round(float(v), 1)


def _apply(f, h: np.ndarray, stats: Counter):
    p = f["properties"]
    k = p.get("kind")
    if k in ROAD_KINDS:
        c = f["geometry"]["coordinates"]
        if p.get("bridge") or p.get("tunnel"):
            # straight from one end's ground to the other's
            d = np.concatenate([[0], np.cumsum(np.hypot(np.diff([q[0] for q in c]), np.diff([q[1] for q in c])))])
            a, b = h[0], h[-1]
            if math.isfinite(a) and math.isfinite(b) and d[-1] > 0:
                h = a + (b - a) * d / d[-1]
                p["elev_source"] = "usgs 3dep at the two ends, straight between (a bridge or tunnel)"
            else:
                p["elev_source"] = "usgs 3dep under the road (a bridge or tunnel with an end off the rasters)"
        else:
            p["elev_source"] = "usgs 3dep under the road"
        el = [_r1(v) for v in h]
        if any(v is None for v in el):
            stats["roads with a vertex off the rasters"] += 1
        p["elev_m"] = el
        good = [v for v in el if v is not None]
        p["ground_mean_m"] = round(sum(good) / len(good), 1) if good else None
        if p.get("ground_start_m") is None and p.get("ground_end_m") is None and el[0] is not None and \
                el[-1] is not None:
            p["ground_start_m"], p["ground_end_m"] = el[0], el[-1]
            L = p.get("length_m") or 0
            p["grade_pct"] = round(100 * (el[-1] - el[0]) / L, 1) if L > 20 else None
            p["ground_source"] = "usgs 3dep"
        stats["roads"] += 1
    elif k == "footprint":
        good = h[np.isfinite(h)]
        p["ground_dem_m"] = _r1(good.min()) if len(good) else None
        if p.get("ground_m") is None and len(good):
            p["ground_m"] = p["ground_dem_m"]
            p["ground_source"] = "usgs 3dep (lowest corner)"
        stats["footprints"] += 1
    else:
        if p.get("ground_m") is None and math.isfinite(h[0]):
            p["ground_m"] = _r1(h[0])
            p["ground_source"] = "usgs 3dep"
        stats["points"] += 1


def enrich(inp: Path, out: Path, dem_paths: list[Path], lon0: float, lat0: float, stats_path: Path | None = None,
           chunk: int = 100000) -> dict:
    dem = Dem(dem_paths)
    fr = Frame(lon0, lat0)
    stats = Counter()
    tmp = out.with_name(out.name + ".part")
    with gzip.open(tmp, "wt", compresslevel=6) as w:

        def flush(buf):
            pts = [_pts(f) for f in buf]
            flat = np.array([q for ps in pts for q in ps], dtype=np.float64).reshape(-1, 2)
            if len(flat):
                lon, lat = fr.lonlat(flat[:, 0], flat[:, 1])
                h = dem.sample(np.asarray(lon), np.asarray(lat))
            k = 0
            for f, ps in zip(buf, pts):
                if ps:
                    _apply(f, h[k:k + len(ps)], stats)
                    k += len(ps)
                w.write(json.dumps(f, separators=(",", ":"), ensure_ascii=False))
                w.write("\n")

        buf = []
        with open(inp) as f:
            for line in f:
                if not line.strip():
                    continue
                buf.append(json.loads(line))
                if len(buf) >= chunk:
                    flush(buf)
                    buf = []
        if buf:
            flush(buf)
    tmp.rename(out)
    res = {"dem": dem.sources, **dict(stats)}
    if stats_path:
        stats_path.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res))
    return res
