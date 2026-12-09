# C04, the ground height: the USGS 3DEP tiles in data/region/, sampled in the 2D map's plan metres
"""``Frame(origin)`` turns plan metres (x east, z south) into longitude and latitude with PROJ's transverse Mercator
about the release's origin (the frame its header names, the same proj string as ``tools/citymap/citymap/frame.py``).
``DEM(paths)`` reads the 1/3 arc-second GeoTIFFs (each checked against ``data/region/provenance.json``) a window at a
time and samples them bilinearly; ``grid(x0, z0, step, nx, nz)`` is the heightfield of a regular grid of nodes.

Heights are metres above NAVD88. The bay and the ocean read 0 in 3DEP (the water is flattened), no data reads 0.
Takes NYC World's idea (src/city3d/dem.py at commit 9030633: one heightfield every layer stands on, bilinear between
its nodes) but not its code: California's elevation is two big tiled tiles that rasterio reads by window."""
from __future__ import annotations

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.windows import Window


class Frame:
    def __init__(self, lon0: float, lat0: float):
        self.proj = f"+proj=tmerc +lat_0={lat0!r} +lon_0={lon0!r} +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m"
        self.fwd = Transformer.from_crs("EPSG:4326", self.proj, always_xy=True)
        self.inv = Transformer.from_crs(self.fwd.target_crs, "EPSG:4326", always_xy=True)

    def xz(self, lon, lat):
        e, n = self.fwd.transform(np.asarray(lon, dtype=np.float64), np.asarray(lat, dtype=np.float64))
        return e, -np.asarray(n)

    def lonlat(self, x, z):
        return self.inv.transform(np.asarray(x, dtype=np.float64), -np.asarray(z, dtype=np.float64))


class DEM:
    def __init__(self, paths: list, frame: Frame):
        self.frame = frame
        self.sets = [rasterio.open(p) for p in paths]

    def sample_lonlat(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        lon = np.asarray(lon, dtype=np.float64)
        lat = np.asarray(lat, dtype=np.float64)
        out = np.zeros(lon.shape, dtype=np.float64)
        done = np.zeros(lon.shape, dtype=bool)
        for ds in self.sets:
            b = ds.bounds
            m = ~done & (lon >= b.left) & (lon < b.right) & (lat > b.bottom) & (lat <= b.top)
            if not m.any():
                continue
            t = ds.transform
            col = (lon[m] - t.c) / t.a - 0.5
            row = (lat[m] - t.f) / t.e - 0.5
            c0, r0 = int(np.floor(col.min())), int(np.floor(row.min()))
            c1, r1 = int(np.floor(col.max())) + 2, int(np.floor(row.max())) + 2
            c0, r0 = max(c0, 0), max(r0, 0)
            c1, r1 = min(c1, ds.width - 1), min(r1, ds.height - 1)
            a = ds.read(1, window=Window(c0, r0, c1 - c0 + 1, r1 - r0 + 1)).astype(np.float64)
            a[a < -50] = 0.0
            cc = np.clip(col - c0, 0, a.shape[1] - 1.001)
            rr = np.clip(row - r0, 0, a.shape[0] - 1.001)
            ci, ri = np.floor(cc).astype(int), np.floor(rr).astype(int)
            fc, fr = cc - ci, rr - ri
            v = (a[ri, ci] * (1 - fc) + a[ri, ci + 1] * fc) * (1 - fr) + (a[ri + 1, ci] * (1 - fc) + a[ri + 1, ci + 1] * fc) * fr
            out[m] = v
            done |= m
        return out

    def sample(self, x, z) -> np.ndarray:
        lon, lat = self.frame.lonlat(x, z)
        return self.sample_lonlat(lon, lat)

    def grid(self, x0: float, z0: float, step: float, nx: int, nz: int) -> np.ndarray:
        """Heights (nz, nx) at nodes x0 + i step, z0 + k step."""
        X, Z = np.meshgrid(x0 + np.arange(nx) * step, z0 + np.arange(nz) * step)
        return self.sample(X, Z).reshape(nz, nx)


def smoothed_grid(dem: "DEM", x0: float, z0: float, step: float, nx: int, nz: int) -> np.ndarray:
    """The grid's heights with a light 3 by 3 smoothing (NYC World's, src/city3d/build.py ``Ground``): the bare-earth
 model is filled in under buildings and its seams would show. The nodes one step outside are sampled too, so two
 grids that share nodes get the same numbers there."""
    h = dem.grid(x0 - step, z0 - step, step, nx + 2, nz + 2)
    return sum(h[1 + i: h.shape[0] - 1 + i, 1 + j: h.shape[1] - 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)) / 9.0


class Heightfield:
    """A regular grid of heights, bilinear between nodes; heights kept as the int16 centimetres the page reads, so
 the build and the page stand on the same numbers."""

    def __init__(self, x0: float, z0: float, step: float, h: np.ndarray):
        self.x0, self.z0, self.step = float(x0), float(z0), float(step)
        self.cm = np.clip(np.round(h * 100), -32000, 32000).astype(np.int16)
        self.h = self.cm.astype(np.float64) / 100.0
        self.nz, self.nx = self.h.shape

    def __call__(self, x, z) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        z = np.asarray(z, dtype=np.float64)
        u = np.clip((x - self.x0) / self.step, 0, self.nx - 1.000001)
        v = np.clip((z - self.z0) / self.step, 0, self.nz - 1.000001)
        i, k = np.floor(u).astype(int), np.floor(v).astype(int)
        fu, fv = u - i, v - k
        h = self.h
        return (h[k, i] * (1 - fu) + h[k, i + 1] * fu) * (1 - fv) + (h[k + 1, i] * (1 - fu) + h[k + 1, i + 1] * fu) * fv

    def sub(self, x0: float, z0: float, step: float, nx: int, nz: int) -> "Heightfield":
        """The nodes of a coarser or smaller grid that falls on this one's nodes."""
        i0, k0 = int(round((x0 - self.x0) / self.step)), int(round((z0 - self.z0) / self.step))
        s = int(round(step / self.step))
        h = self.h[k0:k0 + (nz - 1) * s + 1:s, i0:i0 + (nx - 1) * s + 1:s]
        return Heightfield(x0, z0, step, h)
