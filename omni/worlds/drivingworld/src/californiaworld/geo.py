# the small plane geometry the map needs (the plan frame, by hand; polygons, polylines), no libraries
"""Plan metres: x east, z south, y up, origin at the patch's centre, true north up.

C01 and C02 used a local flat projection (equirectangular on the WGS84 radii at the origin): exact to a few
centimetres over C01's 2 km, but about 10 m off at Oakland and up to 500 m off at C03's far corners, 87 km away
(C03's area is about 74 by 75 km across its box). So the frame is now a transverse Mercator about the origin
(central meridian through the origin, scale 1 on it, the origin at x = z = 0), written by hand from Kruger's series
in n to the fourth order (as in Lantmateriet's "Gauss Conformal Projection" formulas), which agrees with PROJ's
tmerc (used by tools/citymap) to well under a millimetre here. Near the origin it matches the old projection to a
few centimetres (0.1 m at C01's corners).
"""
from __future__ import annotations

import math

_A = 6378137.0
_F = 1 / 298.257223563
_E2 = _F * (2 - _F)
_N = _F / (2 - _F)
_AHAT = _A / (1 + _N) * (1 + _N ** 2 / 4 + _N ** 4 / 64)
_BETA = (_N / 2 - 2 * _N ** 2 / 3 + 5 * _N ** 3 / 16 + 41 * _N ** 4 / 180,
         13 * _N ** 2 / 48 - 3 * _N ** 3 / 5 + 557 * _N ** 4 / 1440,
         61 * _N ** 3 / 240 - 103 * _N ** 4 / 140,
         49561 * _N ** 4 / 161280)
_DELTA = (_N / 2 - 2 * _N ** 2 / 3 + 37 * _N ** 3 / 96 - _N ** 4 / 360,
          _N ** 2 / 48 + _N ** 3 / 15 - 437 * _N ** 4 / 1440,
          17 * _N ** 3 / 480 - 37 * _N ** 4 / 840,
          4397 * _N ** 4 / 161280)
# conformal latitude, forward and back
_CA = (_E2, (5 * _E2 ** 2 - _E2 ** 3) / 6, (104 * _E2 ** 3 - 45 * _E2 ** 4) / 120, 1237 * _E2 ** 4 / 1260)
_CB = (_E2 + _E2 ** 2 + _E2 ** 3 + _E2 ** 4, -(7 * _E2 ** 2 + 17 * _E2 ** 3 + 30 * _E2 ** 4) / 6,
       (224 * _E2 ** 3 + 889 * _E2 ** 4) / 120, -4279 * _E2 ** 4 / 1260)


def _tm(lon: float, lat: float, lon0: float) -> tuple[float, float]:
    """Transverse Mercator (scale 1) about meridian lon0: (easting, northing from the equator), metres."""
    phi, dl = math.radians(lat), math.radians(lon - lon0)
    s2 = math.sin(phi) ** 2
    phic = phi - math.sin(phi) * math.cos(phi) * (_CA[0] + s2 * (_CA[1] + s2 * (_CA[2] + s2 * _CA[3])))
    xi = math.atan2(math.tan(phic), math.cos(dl))
    eta = math.atanh(math.cos(phic) * math.sin(dl))
    n = xi + sum(b * math.sin(2 * j * xi) * math.cosh(2 * j * eta) for j, b in enumerate(_BETA, 1))
    e = eta + sum(b * math.cos(2 * j * xi) * math.sinh(2 * j * eta) for j, b in enumerate(_BETA, 1))
    return _AHAT * e, _AHAT * n


def _tm_inv(e: float, n: float, lon0: float) -> tuple[float, float]:
    xi, eta = n / _AHAT, e / _AHAT
    xi1 = xi - sum(d * math.sin(2 * j * xi) * math.cosh(2 * j * eta) for j, d in enumerate(_DELTA, 1))
    eta1 = eta - sum(d * math.cos(2 * j * xi) * math.sinh(2 * j * eta) for j, d in enumerate(_DELTA, 1))
    phic = math.asin(math.sin(xi1) / math.cosh(eta1))
    dl = math.atan2(math.sinh(eta1), math.cos(xi1))
    s2 = math.sin(phic) ** 2
    phi = phic + math.sin(phic) * math.cos(phic) * (_CB[0] + s2 * (_CB[1] + s2 * (_CB[2] + s2 * _CB[3])))
    return lon0 + math.degrees(dl), math.degrees(phi)


class Frame:
    """Plan metres about (lon0, lat0): x east, z south (z is minus the northing from the origin)."""

    def __init__(self, lon0: float, lat0: float):
        self.lon0, self.lat0 = lon0, lat0
        self.n0 = _tm(lon0, lat0, lon0)[1]

    def xz(self, lon: float, lat: float) -> tuple[float, float]:
        e, n = _tm(lon, lat, self.lon0)
        return (e, self.n0 - n)

    def lonlat(self, x: float, z: float) -> tuple[float, float]:
        return _tm_inv(x, self.n0 - z, self.lon0)


def ring_area(ring) -> float:
    """Signed area (shoelace) of a ring of (x, z); the sign depends on the winding."""
    a = 0.0
    for i in range(len(ring) - 1):
        a += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    return a / 2


def ring_centroid(ring) -> tuple[float, float]:
    a = ring_area(ring)
    if abs(a) < 1e-9:
        n = max(len(ring) - 1, 1)
        return (sum(p[0] for p in ring[:n]) / n, sum(p[1] for p in ring[:n]) / n)
    cx = cz = 0.0
    for i in range(len(ring) - 1):
        f = ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
        cx += (ring[i][0] + ring[i + 1][0]) * f
        cz += (ring[i][1] + ring[i + 1][1]) * f
    return (cx / (6 * a), cz / (6 * a))


def close(ring):
    ring = [tuple(p) for p in ring]
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    return ring


def point_in_ring(p, ring) -> bool:
    x, z = p
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, zi = ring[i]
        xj, zj = ring[j]
        if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / (zj - zi) + xi:
            inside = not inside
        j = i
    return inside


def point_in_polygon(p, rings) -> bool:
    """rings[0] is the outer ring, the rest are holes."""
    if not point_in_ring(p, rings[0]):
        return False
    return not any(point_in_ring(p, h) for h in rings[1:])


def dist_point_segment(p, a, b) -> float:
    dx, dz = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dz * dz
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dz))


def dist_point_polyline(p, line) -> float:
    return min(dist_point_segment(p, line[i], line[i + 1]) for i in range(len(line) - 1))


def dist_point_ring_edge(p, ring) -> float:
    return dist_point_polyline(p, ring)


def inside_or_near(p, ring, tol: float) -> bool:
    return point_in_ring(p, ring) or dist_point_ring_edge(p, ring) <= tol


def length(line) -> float:
    return sum(math.hypot(line[i + 1][0] - line[i][0], line[i + 1][1] - line[i][1]) for i in range(len(line) - 1))


def along(line, s: float):
    """The point and unit direction at distance s along a polyline."""
    for i in range(len(line) - 1):
        a, b = line[i], line[i + 1]
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if seg == 0:
            continue
        if s <= seg or i == len(line) - 2:
            t = max(0.0, min(1.0, s / seg))
            d = ((b[0] - a[0]) / seg, (b[1] - a[1]) / seg)
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])), d
        s -= seg
    return tuple(line[0]), (1.0, 0.0)


def direction(line) -> tuple[float, float]:
    """Unit vector from a polyline's first point to its last."""
    dx, dz = line[-1][0] - line[0][0], line[-1][1] - line[0][1]
    n = math.hypot(dx, dz) or 1.0
    return (dx / n, dz / n)


def _normals(line):
    """Per-vertex right-hand normals (x east, z south: the right of a heading (dx, dz) is (-dz, dx))."""
    segs = []
    for i in range(len(line) - 1):
        dx, dz = line[i + 1][0] - line[i][0], line[i + 1][1] - line[i][1]
        n = math.hypot(dx, dz) or 1.0
        segs.append((-dz / n, dx / n))
    out = []
    for i in range(len(line)):
        if i == 0:
            nx, nz = segs[0]
        elif i == len(line) - 1:
            nx, nz = segs[-1]
        else:
            nx, nz = segs[i - 1][0] + segs[i][0], segs[i - 1][1] + segs[i][1]
            n = math.hypot(nx, nz) or 1.0
            # keep the offset distance at a bend, within limits
            cos_half = max(0.5, (nx * segs[i][0] + nz * segs[i][1]) / n)
            nx, nz = nx / n / cos_half, nz / n / cos_half
        out.append((nx, nz))
    return out


def offset(line, d: float):
    """The polyline moved d metres to its right (negative d: to its left)."""
    return [(p[0] + n[0] * d, p[1] + n[1] * d) for p, n in zip(line, _normals(line))]


def ribbon(line, d_from: float, d_to: float):
    """A closed ring covering the band between offsets d_from and d_to of a polyline."""
    a = offset(line, d_from)
    b = offset(line, d_to)
    return close(a + b[::-1])


def bbox(points):
    xs = [p[0] for p in points]
    zs = [p[1] for p in points]
    return (min(xs), min(zs), max(xs), max(zs))


class Grid:
    """A bucket grid of bounding boxes, for 'which polygons might contain this point'."""

    def __init__(self, cell: float = 50.0):
        self.cell = cell
        self.buckets: dict[tuple[int, int], list] = {}

    def add(self, box, item):
        c = self.cell
        for i in range(int(math.floor(box[0] / c)), int(math.floor(box[2] / c)) + 1):
            for j in range(int(math.floor(box[1] / c)), int(math.floor(box[3] / c)) + 1):
                self.buckets.setdefault((i, j), []).append(item)

    def near(self, p, r: float = 0.0):
        c = self.cell
        seen = set()
        for i in range(int(math.floor((p[0] - r) / c)), int(math.floor((p[0] + r) / c)) + 1):
            for j in range(int(math.floor((p[1] - r) / c)), int(math.floor((p[1] + r) / c)) + 1):
                for item in self.buckets.get((i, j), ()):
                    if id(item) not in seen:
                        seen.add(id(item))
                        yield item
