# C04, plan geometry for the 3D roads: lines resampled, ribbons either side, lane markings, crossings
"""Roads outside C02's parts are centre lines with a width (the 2D map has no road outlines there), so the 3D city
draws them as ribbons: ``ribbon(xz, a, b)`` gives the line offset ``a`` and ``b`` metres to its right (negative is
left), mitred at the bends. ``markings(...)`` are a road's lane lines as offsets with their kind (the double yellow
between the directions, dashed white between lanes going the same way, solid edge lines on freeways), from the map's
``lanes_forward`` and ``lanes_backward``; ``dashes`` cuts a line into 3 m dashes every 12 m (the US's 10 ft line,
30 ft gap). ``junction_crossings`` puts a crossing across each road where it meets a junction, for the downtowns'
walk network and their zebras. ``crossing_stripes`` is copied from NYC World, commit 9030633, src/city3d/build.py.
"""
from __future__ import annotations

import math

import numpy as np
from shapely.geometry import Polygon

from .mesh import polygons


def resample(c: np.ndarray, step: float) -> np.ndarray:
    """The line's vertices with points added so none is more than ``step`` from the next."""
    c = np.asarray(c, dtype=np.float64)
    out = [c[:1]]
    for a, b in zip(c[:-1], c[1:]):
        d = float(np.hypot(*(b - a)))
        if d < 1e-6:
            continue
        n = max(1, int(math.ceil(d / step)))
        t = (np.arange(1, n + 1) / n)[:, None]
        out.append(a + (b - a) * t)
    return np.concatenate(out)


def along(c: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(c, axis=0).T))])


def normals(c: np.ndarray) -> np.ndarray:
    """At each vertex the unit vector to the line's right (x east, z south: right of travel is (-dz, dx)), mitred
 (scaled so offset edges stay parallel), the mitre capped at 2."""
    d = np.diff(c, axis=0)
    ln = np.hypot(d[:, 0], d[:, 1])[:, None]
    ln[ln < 1e-9] = 1e-9
    u = d / ln
    n_seg = np.stack([-u[:, 1], u[:, 0]], 1)
    n = np.empty((len(c), 2))
    n[0], n[-1] = n_seg[0], n_seg[-1]
    if len(c) > 2:
        m = n_seg[:-1] + n_seg[1:]
        ml = np.hypot(m[:, 0], m[:, 1])[:, None]
        ml[ml < 1e-6] = 1e-6
        m = m / ml
        cos = np.clip((m * n_seg[1:]).sum(1), 0.5, 1.0)[:, None]
        n[1:-1] = m / cos
    return n


def ribbon(c: np.ndarray, a: float, b: float, n: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """The line offset a and b metres to its right (each (n, 2))."""
    n = normals(c) if n is None else n
    return c + n * a, c + n * b


def road_width(p: dict) -> float:
    """A road's width as the 2D map gives it: a roadway's ``width_m``, a street's ``road_width_m`` (our default 6 m,
 8 m for a roadway, where the map has none)."""
    if p.get("kind") == "roadway":
        return float(p.get("width_m") or 8.0)
    return float(p.get("road_width_m") or 6.0)


# OSM's classes of a carriageway built for motor traffic: a street of one of them is an asphalt road even where the
# map closes it to private cars
CARRIAGEWAYS = ("motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "busway",
                "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link")


def car_free_road(p: dict) -> bool:
    """A street the map closes to private cars (``cars`` false) that is built as a road: Market Street (OSM's
 tertiary and secondary, driven by buses, streetcars, taxis and bikes since 2020), a busway, a gated residential
 road. It is drawn as a road with its lane lines; a pedestrian street, a footway or a service lane stays a path."""
    return p.get("kind") == "street" and p.get("cars") is False and p.get("osm_highway") in CARRIAGEWAYS


def drawn_as_road(p: dict) -> bool:
    """A street open to cars, or a car-free road (``car_free_road``): what the tiles and the walk network draw as a
 road."""
    return p.get("cars", True) is not False or car_free_road(p)


def road_area_names(streets: list) -> set:
    """The names of the car-free roads among the streets (``car_free_road``): C02's road outlines name only
 their street, so an outline closed to cars is a road's when its street is one of these."""
    return {str(f["properties"]["name"]) for _, f in streets
            if car_free_road(f["properties"]) and f["properties"].get("name")}


def area_is_road(p: dict, transit: set) -> bool:
    """A road outline of C02's open to cars, or one of a car-free road (``road_area_names``)."""
    return p.get("cars") is not False or (bool(p.get("street")) and str(p["street"]) in transit)


def crossing_streets(streets: list) -> list:
    """Of (properties, line, half width, raised) the streets that get a crossing at their junctions: roads
 (``drawn_as_road``), not service roads, on the ground (not a bridge, a flyover or a tunnel). The tiles' zebras and
 the walk network's crosswalks both take them from here."""
    return [(p, c, hw) for (p, c, hw, raised) in streets if drawn_as_road(p) and not raised
            and p.get("road") != "service" and p.get("osm_highway") != "service"]


def lanes_of(p: dict) -> tuple[int, int]:
    lf, lb = int(p.get("lanes_forward") or 0), int(p.get("lanes_backward") or 0)
    if lf + lb == 0:
        total = int(p.get("lanes") or 1)
        lf, lb = (total, 0) if p.get("one_way") else (max(1, total - total // 2), total // 2)
    return lf, lb


def markings(p: dict, width: float, freeway: bool) -> list[tuple[float, str]]:
    """Lane lines as (offset to the right of the centre line, kind): kind is "yellow2" (the double yellow),
 "dash" (white, dashed), "white" or "yellow" (solid edge lines)."""
    lf, lb = lanes_of(p)
    n = lf + lb
    if n < 1:
        return []
    w = width / n if width > 0 else 3.4
    left = -n * w / 2
    out = []
    if lb and lf:
        out.append((left + lb * w, "yellow2"))
    for j in range(1, lb):
        out.append((left + j * w, "dash"))
    for j in range(1, lf):
        out.append((left + (lb + j) * w, "dash"))
    if freeway:
        out.append((left + 0.3, "yellow" if not lb else "white"))
        out.append((-left - 0.3, "white"))
    return out


def dashes(s: np.ndarray, on: float = 3.0, period: float = 12.0) -> np.ndarray:
    """For each segment of a line (by its distance along, ``s``), whether its middle falls on a dash."""
    mid = (s[:-1] + s[1:]) / 2
    return (mid % period) < on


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
        along_, across = (e1 / L1, e2 / L2) if L1 >= L2 else (e2 / L2, e1 / L1)
        length, width = max(L1, L2), min(L1, L2)
        centre = c.mean(0)
        n = int(length // 1.2)
        for j in range(n):
            s = -length / 2 + 0.3 + j * 1.2
            if s + 0.6 > length / 2 - 0.1:
                break
            a = centre + along_ * s
            bar = Polygon([a - across * (width / 2 - 0.25), a - across * (width / 2 - 0.25) + along_ * 0.6,
                           a + across * (width / 2 - 0.25) + along_ * 0.6, a + across * (width / 2 - 0.25)])
            bar = bar.intersection(p)
            if not bar.is_empty and bar.area > 0.05:
                out.append(bar)
    return out


def node_key(p: dict, c: np.ndarray, end: int):
    """A street end's node: the map's node id where it has one, else its point to the half metre."""
    nid = p.get("from_node") if end == 0 else p.get("to_node")
    if nid:
        return str(nid)
    q = c[0] if end == 0 else c[-1]
    return (round(float(q[0]) * 2), round(float(q[1]) * 2))


def junctions(streets: list) -> dict:
    """For each node, the (feature index, end, half width) of the roads that end there."""
    out: dict = {}
    for j, (p, c, hw) in enumerate(streets):
        for end in (0, 1):
            out.setdefault(node_key(p, c, end), []).append((j, end, hw))
    return out


def trims(streets: list, nodes: dict) -> list[tuple[float, float]]:
    """How far back from each end a road's pavements stop: clear of the widest other road at a junction."""
    out = []
    for j, (p, c, hw) in enumerate(streets):
        t = []
        for end in (0, 1):
            others = [h for (jj, e, h) in nodes[node_key(p, c, end)] if jj != j]
            t.append(max(others) + 0.5 if len(others) >= 2 else 0.0)
        out.append((t[0], t[1]))
    return out


def junction_crossings(streets: list, nodes: dict, width: float = 3.0) -> list[Polygon]:
    """A crossing across each road at each junction of three or more roads, just clear of the crossing roads."""
    out = []
    for key, ends in nodes.items():
        if len(ends) < 3:
            continue
        for (j, end, hw) in ends:
            p, c, _ = streets[j]
            others = [h for (jj, e, h) in ends if jj != j]
            back = max(others) + 1.6 + width / 2
            line = c if end == 0 else c[::-1]
            s = along(line)
            if s[-1] < back + width:
                continue
            q = np.array([np.interp(back, s, line[:, 0]), np.interp(back, s, line[:, 1])])
            q2 = np.array([np.interp(back + 1.0, s, line[:, 0]), np.interp(back + 1.0, s, line[:, 1])])
            u = q2 - q
            u /= max(1e-9, float(np.hypot(*u)))
            v = np.array([-u[1], u[0]])
            a, b = width / 2, hw + 0.6
            out.append(Polygon([q - u * a - v * b, q + u * a - v * b, q + u * a + v * b, q - u * a + v * b]))
    return out
