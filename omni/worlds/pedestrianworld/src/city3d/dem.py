# the ground height: read the 3DEP GeoTIFF, resample it onto the plan's heightfield grid
"""``read_tiff(path)`` reads an uncompressed 32-bit float GeoTIFF (tiled or in strips, as the 3DEP service writes it)
into a numpy array with its geo tags; ``heightfield(...)`` resamples it onto a regular grid in plan metres (x east,
z south, the 2D map's frame), the grid the page and the build both read, so a vertex and the walker's feet agree.

The service marks no data with a large negative number; those cells, and the river (whose lidar returns are noise),
are filled from their neighbours. Heights are metres above NAVD88."""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

TAGS = {256: "width", 257: "height", 258: "bits", 259: "compression", 273: "strip_offsets", 278: "rows_per_strip",
        279: "strip_counts", 322: "tile_w", 323: "tile_h", 324: "tile_offsets", 325: "tile_counts", 339: "format",
        33550: "pixel_scale", 33922: "tiepoint", 42113: "nodata"}
TYPES = {1: "B", 2: "s", 3: "H", 4: "I", 5: "II", 11: "f", 12: "d", 16: "Q"}
SIZES = {"B": 1, "s": 1, "H": 2, "I": 4, "II": 8, "f": 4, "d": 8, "Q": 8}


def read_tiff(path: Path) -> tuple[np.ndarray, dict]:
    b = Path(path).read_bytes()
    bo = "<" if b[:2] == b"II" else ">"
    off = struct.unpack(bo + "I", b[4:8])[0]
    n = struct.unpack(bo + "H", b[off:off + 2])[0]
    tags: dict = {}
    for i in range(n):
        t, ty, count, val = struct.unpack(bo + "HHII", b[off + 2 + 12 * i: off + 14 + 12 * i])
        if t not in TAGS:
            continue
        f = TYPES[ty]
        size = SIZES[f] * count
        raw = b[off + 10 + 12 * i: off + 14 + 12 * i] if size <= 4 else b[val: val + size]
        if f == "s":
            tags[TAGS[t]] = raw.rstrip(b"\x00").decode()
        elif f == "II":
            tags[TAGS[t]] = struct.unpack(bo + "I" * 2 * count, raw)
        else:
            v = struct.unpack(bo + f * count, raw[:size])
            tags[TAGS[t]] = v[0] if count == 1 else list(v)
    if tags.get("compression", 1) != 1 or tags.get("bits") != 32 or tags.get("format") != 3:
        raise ValueError(f"{path}: only uncompressed 32-bit float TIFFs ({tags})")
    W, H = tags["width"], tags["height"]
    out = np.empty((H, W), dtype=np.float32)
    dt = np.dtype(bo + "f4")
    if "tile_offsets" in tags:
        tw, th = tags["tile_w"], tags["tile_h"]
        across = (W + tw - 1) // tw
        offs = tags["tile_offsets"] if isinstance(tags["tile_offsets"], list) else [tags["tile_offsets"]]
        for k, o in enumerate(offs):
            r, c = divmod(k, across)
            tile = np.frombuffer(b, dtype=dt, count=tw * th, offset=o).reshape(th, tw)
            h, w = min(th, H - r * th), min(tw, W - c * tw)
            out[r * th: r * th + h, c * tw: c * tw + w] = tile[:h, :w]
    else:
        offs = tags["strip_offsets"] if isinstance(tags["strip_offsets"], list) else [tags["strip_offsets"]]
        rps = tags.get("rows_per_strip", H)
        for k, o in enumerate(offs):
            rows = min(rps, H - k * rps)
            out[k * rps: k * rps + rows] = np.frombuffer(b, dtype=dt, count=rows * W, offset=o).reshape(rows, W)
    sx, sy = tags["pixel_scale"][:2]
    _, _, _, x0, y0, _ = tags["tiepoint"][:6]
    return out, {"lon0": x0, "lat0": y0, "dlon": sx, "dlat": sy, "width": W, "height": H}


def sample_lonlat(dem: np.ndarray, geo: dict, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    """Bilinear sample at longitudes and latitudes (pixel centres at half a pixel in from the tiepoint corner)."""
    c = (np.asarray(lon) - geo["lon0"]) / geo["dlon"] - 0.5
    r = (geo["lat0"] - np.asarray(lat)) / geo["dlat"] - 0.5
    c = np.clip(c, 0, dem.shape[1] - 1.001)
    r = np.clip(r, 0, dem.shape[0] - 1.001)
    c0, r0 = np.floor(c).astype(int), np.floor(r).astype(int)
    fc, fr = c - c0, r - r0
    a, b_ = dem[r0, c0], dem[r0, c0 + 1]
    cc, d = dem[r0 + 1, c0], dem[r0 + 1, c0 + 1]
    return (a * (1 - fc) + b_ * fc) * (1 - fr) + (cc * (1 - fc) + d * fc) * fr


def fill_nodata(dem: np.ndarray, floor: float = -50.0) -> np.ndarray:
    """No-data cells (below ``floor``) take the mean of their valid neighbours, growing in from the edges."""
    d = dem.astype(np.float64).copy()
    bad = d < floor
    for _ in range(4000):
        if not bad.any():
            break
        p = np.pad(np.where(bad, 0.0, d), 1)
        w = np.pad((~bad).astype(np.float64), 1)
        s = sum(np.roll(np.roll(p, i, 0), j, 1)[1:-1, 1:-1] for i in (-1, 0, 1) for j in (-1, 0, 1))
        cnt = sum(np.roll(np.roll(w, i, 0), j, 1)[1:-1, 1:-1] for i in (-1, 0, 1) for j in (-1, 0, 1))
        grow = bad & (cnt > 0)
        d[grow] = s[grow] / cnt[grow]
        bad &= ~grow
    return d.astype(np.float32)
