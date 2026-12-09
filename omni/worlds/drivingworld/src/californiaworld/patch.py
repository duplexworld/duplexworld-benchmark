# the map patch (four street crossings) and its plan frame, origin at the patch's centre; the area of several parts (C02)
from __future__ import annotations

from . import geo


class Patch:
    def __init__(self, name: str, corners: list[dict]):
        self.name = name
        self.corners = corners
        self.lonlat = [(c["lon"], c["lat"]) for c in corners]
        lon0 = sum(p[0] for p in self.lonlat) / len(self.lonlat)
        lat0 = sum(p[1] for p in self.lonlat) / len(self.lonlat)
        self.frame = geo.Frame(lon0, lat0)
        self.ring = geo.close([self.frame.xz(*p) for p in self.lonlat])

    @classmethod
    def from_config(cls, cfg: dict) -> "Patch":
        p = cfg["map2d"]["patch"]
        return cls(p["name"], p["corners"])

    def contains(self, xz, tol: float = 0.0) -> bool:
        return geo.inside_or_near(xz, self.ring, tol) if tol > 0 else geo.point_in_ring(xz, self.ring)

    def fetch_box_lonlat(self, margin_m: float):
        x0, z0, x1, z1 = geo.bbox(self.ring)
        w, n = self.frame.lonlat(x0 - margin_m, z0 - margin_m)
        e, s = self.frame.lonlat(x1 + margin_m, z1 + margin_m)
        return (round(w, 6), round(s, 6), round(e, 6), round(n, 6))


class Part:
    """One part of the map's area (C02): a polygon with its city, in the C01 patch's frame."""

    def __init__(self, cfg: dict, frame: geo.Frame):
        self.id = cfg["id"]
        self.name = cfg["name"]
        self.city = cfg["city"]
        self.city_east = cfg.get("city_east")
        self.datasf = bool(cfg.get("datasf"))
        self.osm_file = cfg["osm_file"]
        self.lonlat = [tuple(p) for p in cfg["ring"]]
        self.ring = geo.close([frame.xz(*p) for p in self.lonlat])
        self.box = geo.bbox(self.ring)
        self.split_x = None  # where city_east begins (plan x), set by the build from OSM's county line

    def contains(self, xz, tol: float = 0.0) -> bool:
        b = self.box
        if not (b[0] - tol <= xz[0] <= b[2] + tol and b[1] - tol <= xz[1] <= b[3] + tol):
            return False
        return geo.inside_or_near(xz, self.ring, tol) if tol > 0 else geo.point_in_ring(xz, self.ring)

    def city_at(self, xz) -> str:
        if self.city_east and self.split_x is not None and xz[0] > self.split_x:
            return self.city_east
        return self.city

    def fetch_box_lonlat(self, frame: geo.Frame, margin_m: float):
        x0, z0, x1, z1 = self.box
        w, n = frame.lonlat(x0 - margin_m, z0 - margin_m)
        e, s = frame.lonlat(x1 + margin_m, z1 + margin_m)
        return (round(w, 6), round(s, 6), round(e, 6), round(n, 6))


class Area:
    """The map's area (C02): several parts, one frame, the origin kept at the C01 patch's centre.

 Answers the questions the build asks of C01's patch (contains, frame, name), for all the parts at once.
 """

    def __init__(self, name: str, patch: Patch, parts: list[Part]):
        self.name = name
        self.c01 = patch
        self.frame = patch.frame
        self.parts = parts

    @classmethod
    def from_config(cls, cfg: dict) -> "Area":
        patch = Patch.from_config(cfg)
        a = cfg["map2d"]["area"]
        return cls(a["name"], patch, [Part(p, patch.frame) for p in a["parts"]])

    def part_at(self, xz, tol: float = 0.0) -> Part | None:
        for p in self.parts:
            if p.contains(xz):
                return p
        if tol > 0:
            for p in self.parts:
                if p.contains(xz, tol):
                    return p
        return None

    def contains(self, xz, tol: float = 0.0) -> bool:
        return self.part_at(xz, tol) is not None

    def city_at(self, xz) -> str:
        """The city of the part holding xz, else of the nearest part (a street running out past the edge)."""
        p = self.part_at(xz, 30.0) or min(self.parts, key=lambda q: geo.dist_point_ring_edge(xz, q.ring))
        return p.city_at(xz)

    @property
    def box(self):
        return geo.bbox([q for p in self.parts for q in p.ring])

    def box_lonlat(self, margin_m: float):
        x0, z0, x1, z1 = self.box
        w, n = self.frame.lonlat(x0 - margin_m, z0 - margin_m)
        e, s = self.frame.lonlat(x1 + margin_m, z1 + margin_m)
        return (round(w, 6), round(s, 6), round(e, 6), round(n, 6))
