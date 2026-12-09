# the HUD's geometry: the glasses camera's projection from a walk record, the route ahead, facades and street names from the frozen 2D map
"""Where things are, for the HUD (no drawing here).

In plain words: the HUD needs four facts about the walker at any moment, and all four come from what a walk already
records (``track.jsonl``: position, eye, view direction and field of view, every frame) plus the frozen 2D map. Where a
point of the city lands in the picture (to pin a place card on a shop), how far the next turn is and which way, how
far and how long to the end, and what lies around the walker (for the mini-map). Because the inputs are the record and
a frozen file, the HUD of any frame can be redrawn later, exactly, at 1 or 24 frames a second.

Plan coordinates are metres, x east, z south (the frozen release's own); bearings are compass degrees (0 north,
90 east), as ``track.jsonl`` ``heading``.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np


@dataclass
class Pose:
    """One frame of a walk record: where the walker is and how the glasses' camera looks."""
    t: float
    x: float
    z: float
    eye: tuple
    dir: tuple
    fov: float          # vertical, degrees (three.js)
    width: int = 1280
    height: int = 720

    @classmethod
    def from_track(cls, row: dict, width: int = 1280, height: int = 720) -> "Pose":
        return cls(t=float(row["t"]), x=float(row["x"]), z=float(row["z"]), eye=tuple(row["eye"]), dir=tuple(row["dir"]),
                   fov=float(row.get("fov") or 55), width=width, height=height)

    @property
    def bearing(self) -> float:
        """Where the camera looks, as a compass bearing."""
        return math.degrees(math.atan2(self.dir[0], -self.dir[2])) % 360

    @property
    def ground(self) -> float:
        return float(self.eye[1]) - 1.65  # the walker's eye height above the pavement


def project(p: Pose, point: tuple) -> Optional[tuple]:
    """Pixel (u, v) where a world point (x, y, z) lands in the glasses frame, or None behind the camera. The same
 pinhole as the page's three.js camera (vertical fov, square pixels, up = +y)."""
    f = np.asarray(p.dir, dtype=float)
    f /= np.linalg.norm(f)
    right = np.cross(f, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right)
    up = np.cross(right, f)
    d = np.asarray(point, dtype=float) - np.asarray(p.eye, dtype=float)
    zc = float(d @ f)
    if zc <= 0.3:
        return None
    th = math.tan(math.radians(p.fov) / 2)
    aspect = p.width / p.height
    u = p.width / 2 * (1 + float(d @ right) / (zc * th * aspect))
    v = p.height / 2 * (1 - float(d @ up) / (zc * th))
    return u, v


def bearing_of(dx: float, dz: float) -> float:
    return math.degrees(math.atan2(dx, -dz)) % 360


class Route:
    """The planned route as a polyline of plan points: the distance left, the next turn and its direction."""

    def __init__(self, pts: list):
        self.pts = [tuple(map(float, q)) for q in pts]
        seg = [math.dist(a, b) for a, b in zip(self.pts, self.pts[1:])]
        self.cum = [0.0] + list(np.cumsum(seg))

    @classmethod
    def from_capture(cls, capture: dict) -> "Route":
        pts = [(capture["start"]["x"], capture["start"]["z"])] + [tuple(s["at"]) for s in capture["plan"]]
        out = [pts[0]]
        for q in pts[1:]:
            if math.dist(q, out[-1]) > 0.5:
                out.append(q)
        return cls(out)

    @property
    def length(self) -> float:
        return self.cum[-1]

    def locate(self, x: float, z: float) -> tuple:
        """(segment index, metres along the route) of the route point nearest the walker."""
        best = (1e18, 0, 0.0)
        for i, (a, b) in enumerate(zip(self.pts, self.pts[1:])):
            ax, az = a
            vx, vz = b[0] - ax, b[1] - az
            L2 = vx * vx + vz * vz or 1e-9
            s = max(0.0, min(1.0, ((x - ax) * vx + (z - az) * vz) / L2))
            px, pz = ax + s * vx, az + s * vz
            d = math.hypot(x - px, z - pz)
            if d < best[0]:
                best = (d, i, self.cum[i] + s * math.sqrt(L2))
        return best[1], best[2]

    def remaining(self, x: float, z: float) -> float:
        return max(0.0, self.length - self.locate(x, z)[1])

    def next_turn(self, x: float, z: float, min_deg: float = 35.0) -> Optional[dict]:
        """The next vertex ahead where the route bends by ``min_deg`` or more: its distance, side and the point."""
        i, along = self.locate(x, z)
        for k in range(i + 1, len(self.pts) - 1):
            a, b, c = self.pts[k - 1], self.pts[k], self.pts[k + 1]
            b1, b2 = bearing_of(b[0] - a[0], b[1] - a[1]), bearing_of(c[0] - b[0], c[1] - b[1])
            turn = (b2 - b1 + 540) % 360 - 180
            if abs(turn) >= min_deg:
                return {"metres": self.cum[k] - along, "side": "right" if turn > 0 else "left", "deg": turn, "at": b,
                        "after": (b, c)}
        return None


class CityMap:
    """The frozen 2D map's areas, footprints and named streets near a walk (``releases/<release>/midtown.geojson``)."""

    def __init__(self, geojson: Path, box: tuple):
        x0, z0, x1, z1 = box
        inside = lambda ring: any(x0 <= q[0] <= x1 and z0 <= q[1] <= z1 for q in ring)  # noqa: E731
        geo = json.loads(Path(geojson).read_text())
        self.areas: dict = {}
        self.feet: list = []
        self.streets: list = []
        for f in geo["features"]:
            p, g = f["properties"], f["geometry"]
            if g["type"] in ("Polygon", "MultiPolygon"):
                for poly in ([g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]):
                    ring = [tuple(c[:2]) for c in poly[0]]
                    if not inside(ring):
                        continue
                    if p.get("kind") == "area":
                        self.areas.setdefault(p.get("area"), []).append(ring)
                    elif p.get("kind") == "footprint":
                        self.feet.append(ring)
            elif p.get("kind") == "street" and g["type"] == "LineString":
                line = [tuple(c[:2]) for c in g["coordinates"]]
                if inside(line) and p.get("name"):
                    self.streets.append((p["name"], line))

    def street_near(self, a: tuple, b: tuple) -> Optional[str]:
        """The named street that runs along the segment a to b (nearest to its middle, roughly parallel)."""
        mx, mz = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        want = bearing_of(b[0] - a[0], b[1] - a[1]) % 180
        best = (1e18, None)
        for name, line in self.streets:
            for p, q in zip(line, line[1:]):
                ang = bearing_of(q[0] - p[0], q[1] - p[1]) % 180
                if min(abs(ang - want), 180 - abs(ang - want)) > 25:
                    continue
                vx, vz = q[0] - p[0], q[1] - p[1]
                L2 = vx * vx + vz * vz or 1e-9
                s = max(0.0, min(1.0, ((mx - p[0]) * vx + (mz - p[1]) * vz) / L2))
                d = math.hypot(mx - p[0] - s * vx, mz - p[1] - s * vz)
                if d < best[0]:
                    best = (d, name)
        return best[1]

    def facade_hit(self, x: float, z: float, bearing: float, max_m: float = 60.0) -> Optional[tuple]:
        """The first building wall a ray from (x, z) along ``bearing`` meets: (hit x, hit z, metres)."""
        dx, dz = math.sin(math.radians(bearing)), -math.cos(math.radians(bearing))
        best = None
        for ring in self.feet:
            for p, q in zip(ring, ring[1:]):
                ex, ez = q[0] - p[0], q[1] - p[1]
                den = dx * ez - dz * ex
                if abs(den) < 1e-9:
                    continue
                t = ((p[0] - x) * ez - (p[1] - z) * ex) / den
                s = ((p[0] - x) * dz - (p[1] - z) * dx) / den
                if 0 < t <= max_m and 0 <= s <= 1 and (best is None or t < best[2]):
                    best = (x + t * dx, z + t * dz, t)
        return best
