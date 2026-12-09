# the plan frame (transverse Mercator about an origin, x east, z south, metres) and its measured error
"""Plan metres about an origin (lon0, lat0): x east, z south, y up, true north up at the origin. The projection is
PROJ's transverse Mercator with its central meridian through the origin and scale 1 on it, shifted so the origin is
x = z = 0. `measure` compares it, and a local flat (equirectangular) projection, with the ellipsoid's own distances
and bearings from the origin, so a map can say how far off its far corners are.
"""
from __future__ import annotations

import math

import numpy as np
from pyproj import Geod, Proj, Transformer


class Frame:
    def __init__(self, lon0: float, lat0: float):
        self.lon0, self.lat0 = lon0, lat0
        self.proj = f"+proj=tmerc +lat_0={lat0!r} +lon_0={lon0!r} +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m"
        self.fwd = Transformer.from_crs("EPSG:4326", self.proj, always_xy=True)
        self.inv = Transformer.from_crs(self.fwd.target_crs, "EPSG:4326", always_xy=True)

    def xz(self, lon, lat):
        """Arrays (or scalars) of lon, lat to x, z."""
        e, n = self.fwd.transform(lon, lat)
        return e, -np.asarray(n) if not np.isscalar(n) else -n

    def lonlat(self, x, z):
        return self.inv.transform(x, -np.asarray(z) if not np.isscalar(z) else -z)


def _flat(lon0, lat0):
    a, e2 = 6378137.0, 6.69437999014e-3
    phi = math.radians(lat0)
    s = 1 - e2 * math.sin(phi) ** 2
    kx = math.radians(1) * a / math.sqrt(s) * math.cos(phi)
    kz = math.radians(1) * a * (1 - e2) / s ** 1.5
    return lambda lon, lat: ((lon - lon0) * kx, -(lat - lat0) * kz)


def measure(lon0: float, lat0: float, points: list[tuple[float, float]]) -> dict:
    """For each point: the true distance from the origin on the ellipsoid, and how far off each projection puts
 the point (the gap between where the plan puts it and where the true distance and bearing put it)."""
    g = Geod(ellps="WGS84")
    fr = Frame(lon0, lat0)
    flat = _flat(lon0, lat0)
    out = []
    for lon, lat in points:
        az, _, d = g.inv(lon0, lat0, lon, lat)
        # the true offset, by distance and bearing (bearing from north at the origin, turned to x east, z south)
        tx, tz = d * math.sin(math.radians(az)), -d * math.cos(math.radians(az))
        row = {"lon": lon, "lat": lat, "distance_m": round(d, 2)}
        k = Proj(fr.proj).get_factors(lon, lat).meridional_scale
        row["tm_scale_ppm"] = round((k - 1) * 1e6, 2)  # a 1 km stretch there is off by this many mm
        for name, (x, z) in (("transverse_mercator", fr.xz(lon, lat)), ("flat", flat(lon, lat))):
            row[name] = {"x": round(float(x), 3), "z": round(float(z), 3),
                         "distance_error_m": round(math.hypot(x, z) - d, 3),
                         "position_error_m": round(math.hypot(x - tx, z - tz), 3)}
        out.append(row)
    return {"origin": {"lon": lon0, "lat": lat0}, "points": out,
            "note": "position_error_m compares the plan point with the point at the true distance along the true "
                    "bearing from the origin; a conformal projection also turns bearings slightly away from the "
                    "origin's meridian (meridian convergence), which is part of that figure"}
