# the facades of the real Midtown: each building's facade type chosen from its records, and its walls with the coordinates the page draws windows from
"""Each building (and each of its OSM tiers) gets a facade type, chosen in this order (````,
facades), the choice recorded with its reason:

1. OpenStreetMap on the tier or the building: ``building:facade:material`` or ``building:material`` (glass: curtain
 wall; brick, stone, limestone, plaster, concrete and other masonry: punched windows; metal, steel, stainless steel:
 panels with narrow windows), ``window=no``: blank; ``building:architecture=brutalism``: panels (exposed precast
 concrete, the MetLife Building's);
2. the Landmarks Preservation Commission's primary material and style for a landmark (glass, or a steel or bronze
 frame in the International Style: curtain wall; masonry: punched; metal: panels);
3. PLUTO's building class, the year built and the height: offices from 1958 on and over 60 m tall, and offices after
 1985: curtain wall; offices 1960 to 1985: ribbon windows; anything older, and homes: punched windows.

The types: ``curtain`` (glass with a fine mullion grid, tinted by height with a painted sky reflection), ``ribbon``
(bands of glass and spandrel a storey each), ``punched`` (the wall's colour with windows in columns that fit each wall
a whole number of times, OSM2World's idea), ``panel`` (metal or concrete with narrow windows), ``blank``. A
street-facing ground floor gets a shopfront band where PLUTO says retail or commercial; older masonry with a flat roof
gets a cornice line. Storeys from OSM's ``building:levels``, else about 3.5 m over a 4.5 m ground floor. A wall that
backs onto another building (a party wall) is blank, up to that building's roof (review: above it a curtain wall
shows its glass, any other wall stays a blank lot-line wall).

The page draws the windows itself (``web/src/real/facade.js``) from four numbers a vertex: ``u`` (window columns
along the wall, whole numbers at its corners), ``v`` (metres above the building's ground), the wall's top above the
ground, and a code (the type, the shopfront and cornice flags, the storey height), packed as ``LAYOUT`` says; the
build writes ``LAYOUT`` into the index and the page's shader reads it there, so the packing is defined once. Each
vertex also keeps its wall's plain colour ('s, the glass tint left out), so the page can switch the facades off
(the ``real-facades`` layer). Our own small patterns, mapped in metres, no textures; the light stays baked into the
colours.

review: the shopfront band runs only along a ground floor that faces a street: a wall with a road, a pavement, a
car-free plaza or a crossing within a few metres in front of it (``STREET_PROBES_M``), never a back or courtyard wall."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Callable

import numpy as np
import shapely
from shapely.geometry import Point

TYPES = {"none": 0, "curtain": 1, "ribbon": 2, "punched": 3, "panel": 4, "blank": 5}
BAY = {"curtain": 1.5, "ribbon": 1.5, "punched": 2.8, "panel": 1.6, "blank": 3.0}  # metres a window column
GROUND_FLOOR = 4.5
STOREY = 3.5
# the code a wall's vertices carry: type + shop * SHOP + cornice * CORNICE + round(storey * STOREY_PER_M) * STOREY
# (types under SHOP, the flags one bit each, the storey in tenths of a metre above them); written into the index
LAYOUT = {"types": TYPES, "shop": 8, "cornice": 16, "storey": 32, "storey_per_m": 10, "ground_floor_m": GROUND_FLOOR}
STREET_PROBES_M = (1.0, 3.0, 5.0)  # a wall faces a street when one of these points out in front of it is on one
PARTY_PROBE_M = 1.2                # a wall is a party wall when this point out in front of it is in another footprint


@dataclass(frozen=True)
class Facade:
    """A building's facade, chosen once: its type, storey height, shopfront and cornice, and the two tests its walls
 need, ``party(x, z)`` (the roof height of another building there, or None) and ``street(x, z)`` (on a street
 surface)."""
    kind: str
    storey: float
    shop: bool
    cornice: bool
    party: Callable[[float, float], float | None]
    street: Callable[[float, float], bool]

    def tier(self, kind: str | None = None, storey: float | None = None) -> "Facade":
        """The facade of one of its tiers: its own type (OSM's on the tier) or the building's, the cornice only on
 punched masonry."""
        k = kind or self.kind
        return replace(self, kind=k, storey=self.storey if storey is None else storey,
                       cornice=self.cornice and k == "punched")

    def upstairs(self) -> "Facade":
        """The same facade on a tier that stands clear of the ground: no shopfront."""
        return replace(self, shop=False)


@dataclass(frozen=True)
class Light:
    """The baked light on a wall: the sun across the ground, darker toward its foot (``low``) than its head."""
    sun: np.ndarray
    low: float
    high: float


@dataclass(frozen=True)
class Span:
    """A prism's walls: from ``bottom`` to ``top`` (heights), the building standing on ``ground``."""
    bottom: float
    top: float
    ground: float
GLASS = np.array([0.33, 0.43, 0.52])  # the curtain wall's glass, before its tint by height (sRGB)
MASONRY = ("brick", "stone", "limestone", "sandstone", "granite", "marble", "plaster", "concrete", "masonry", "stucco",
           "brownstone", "terra cotta", "terracotta", "cast stone", "cast iron", "ohio stone", "flemish")
METAL = ("metal", "steel", "stainless", "aluminium", "aluminum", "copper", "bronze", "zinc")


def from_osm(t: dict) -> tuple[str | None, str]:
    """Step 1, OSM: a tier's or building's own facade tags (as the 2D map keeps them, ``facade_tags``)."""
    if (t.get("osm_window") or "").lower() == "no":
        return "blank", "osm window=no"
    for key in ("osm_facade_material", "osm_material"):
        m = (t.get(key) or "").lower()
        if not m:
            continue
        tag = "building:facade:material" if key == "osm_facade_material" else "building:material"
        if "glass" in m:
            return "curtain", f"osm {tag}={m}"
        if any(w in m for w in METAL):
            return "panel", f"osm {tag}={m}"
        if any(w in m for w in MASONRY):
            return "punched", f"osm {tag}={m}"
    if (t.get("osm_architecture") or "").lower() == "brutalism":
        return "panel", "osm building:architecture=brutalism (precast concrete panels)"
    return None, ""


def from_lpc(p: dict) -> tuple[str | None, str]:
    """Step 2, the LPC's primary material and style (a landmark's record)."""
    m, style = (p.get("lpc_material") or "").lower(), (p.get("style") or "").lower()
    m2 = (p.get("lpc_material2") or "").lower()
    if not m:
        return None, ""
    why = f"lpc mat_prim={p.get('lpc_material')}" + (f", style={p.get('style')}" if style else "")
    if "glass" in m:
        return "curtain", why
    modern = "international" in style or "modern" in style
    if modern and (any(w in m for w in METAL) or "frame" in m or "glass" in m2):
        return "curtain", why + " (a frame hung with glass)"
    if any(w in m for w in MASONRY):
        return "punched", why
    if any(w in m for w in METAL):
        return "panel", why
    return None, ""


def year_of(p: dict) -> int | None:
    y = p.get("year_built")
    if y:
        return int(y)
    m = re.match(r"(\d{4})", str(p.get("osm_start_date") or ""))
    return int(m.group(1)) if m else None


def from_pluto(p: dict) -> tuple[str, str]:
    """Step 3, PLUTO's class, the year built and the height."""
    bc = (p.get("building_class") or "").upper()
    year, h = year_of(p), float(p.get("height_m") or 0)
    office = bc.startswith("O") or (p.get("osm_building") or "") == "office"
    why = f"pluto class {bc or '?'}, built {year or '?'}, {h:.0f} m"
    if office and year and ((year >= 1958 and h >= 60) or year > 1985):
        return "curtain", why
    if office and year and 1960 <= year <= 1985:
        return "ribbon", why
    return "punched", why


def choose(p: dict, tiers: list | None = None, foot=None) -> tuple[str, str]:
    """A footprint's facade type and why, in the spec's order. OSM's tags on its tiers count for the building when
 the tiers that carry one cover most of its footprint (the UN Secretariat's one glass tier), not when only a few
 small ones high up do (the Chrysler Building's steel crown); ``tiers`` is (props, geometry) for each, and only
 the tiers that start at the ground count, by the share of the footprint ``foot`` their outlines cover."""
    t, why = from_osm(p)
    if t:
        return t, why
    tagged: dict = {}
    for q, g in tiers or []:
        k, w = from_osm(q)
        if k and (q.get("min_height_m") or 0) < 3.0:
            tagged.setdefault(k, [[], w])[0].append(g)
    if tagged and foot is not None and foot.area > 0:
        share = {k: shapely.union_all(gs).intersection(foot).area / foot.area for k, (gs, _w) in tagged.items()}
        k = max(share, key=share.get)
        if share[k] >= 0.5:
            return k, f"{tagged[k][1]} (on tiers from the ground covering {share[k]:.0%} of it)"
    t, why = from_lpc(p)
    if t:
        return t, why
    return from_pluto(p)


def shopfront(p: dict) -> bool:
    """Retail or commercial by PLUTO (land use 4 or 5, a store or office class), or OSM's commercial use."""
    bc = (p.get("building_class") or "").upper()
    lu = str(p.get("land_use") or "").lstrip("0")
    return lu in ("4", "5") or bc[:1] in ("K", "S", "O") or (p.get("osm_building") or "") in ("commercial", "retail")


def cornice(p: dict, kind: str) -> bool:
    year = year_of(p)
    flat = (p.get("roof_shape") or "flat") == "flat"
    return kind == "punched" and flat and year is not None and year < 1940


def storey_of(p: dict, top: float) -> float:
    """Metres a storey above the 4.5 m ground floor: OSM's building:levels when tagged, else about 3.5 m."""
    levels = p.get("osm_levels") or p.get("levels")
    if levels and levels > 1 and top > GROUND_FLOOR + 2:
        return float(min(4.5, max(2.6, (top - GROUND_FLOOR) / (levels - 1))))
    return STOREY


def code(kind: str, shop: bool, corn: bool, storey: float) -> float:
    L = LAYOUT
    return float(TYPES[kind] + L["shop"] * int(shop) + L["cornice"] * int(corn)
                 + L["storey"] * int(round(storey * L["storey_per_m"])))


def slab_end(ring: np.ndarray, i: int) -> bool:
    """Is wall i a short end of a long slab (its footprint over 3.8 times as long as it is wide)? A curtain-wall slab's
 ends hold its lifts and stairs and are blank (the UN Secretariat's marble ends)."""
    r = ring[:-1] if np.allclose(ring[0], ring[-1]) else ring
    rect = shapely.geometry.Polygon(r).minimum_rotated_rectangle
    c = np.asarray(rect.exterior.coords)[:4]
    a, b = np.hypot(*(c[1] - c[0])), np.hypot(*(c[2] - c[1]))
    long_, short = max(a, b), min(a, b)
    if short < 1 or long_ / short < 3.8:
        return False
    e = r[(i + 1) % len(r)] - r[i]
    L = np.hypot(*e)
    axis = (c[1] - c[0]) if a >= b else (c[2] - c[1])
    axis = axis / (np.hypot(*axis) or 1)
    return L > short * 0.5 and abs(float(e @ axis)) / (L or 1) < 0.3


def slab_end_cladding(slabs: list, tiers: list, depth: float = 3.0, reach: float = 2.5) -> dict:
    """The tiers built against a curtain-wall slab's blank short end: no deeper than ``depth`` metres, lying along the
 end within ``reach`` of it and belonging to another building (``slabs``: (footprint id, geometry) for each slab's
 footprint and ground tiers; ``tiers``: (id, footprint id, geometry)). Returns {tier id: ("blank", why)}."""
    ends = []
    for fid, g in slabs:
        for p in shapely.get_parts(g):
            if p.geom_type != "Polygon":
                continue
            r = np.asarray(p.exterior.coords)[:-1]
            ends += [(fid, r[i], r[(i + 1) % len(r)]) for i in range(len(r)) if slab_end(r, i)]
    out = {}
    for tid, of, g in tiers:
        if g.is_empty or g.area < 1.0:
            continue
        rect = np.asarray(g.minimum_rotated_rectangle.exterior.coords)[:4]
        e1, e2 = rect[1] - rect[0], rect[2] - rect[1]
        long_ = e1 if np.hypot(*e1) >= np.hypot(*e2) else e2
        if min(np.hypot(*e1), np.hypot(*e2)) > depth:
            continue
        for fid, a, b in ends:
            if fid == of:
                continue
            d = (b - a) / (np.hypot(*(b - a)) or 1.0)
            if abs(float(long_ @ d)) / (np.hypot(*long_) or 1.0) > 0.9 and \
                    shapely.geometry.LineString([a, b]).distance(g.centroid) < reach:
                out[tid] = ("blank", f"built against the blank end of {fid}'s curtain-wall slab (the slab rule)")
                break
    return out


def facade_walls(meshes, key, ring: np.ndarray, span: Span, colour: np.ndarray, plain: np.ndarray, fac: Facade,
                 light: Light) -> int:
    """Vertical quads along a ring as ``Meshes.walls`` makes them, each wall with its facade coordinates: u from 0 to
 a whole number of window columns, v metres above the building's ground, the wall's top, and the code; and its
 ``plain`` colour beside the facade's ``colour`` (a curtain wall's glass).

 A wall backing onto another building (``fac.party``, which gives that building's roof height) is blank up to that
 roof. Above it a curtain wall shows its glass (a glass face standing clear of a low neighbour, the UN Secretariat's
 east face over the Conference Building); any other wall stays blank, a lot-line wall, which the city's building
 code keeps without openings."""
    from .mesh import shade

    r = np.asarray(ring, dtype=np.float64)
    if len(r) > 1 and np.allclose(r[0], r[-1]):
        r = r[:-1]
    if len(r) < 2:
        return 0
    bottom, top, ground = span.bottom, span.top, span.ground
    sun = light.sun
    tris, cols, plains, auxs = [], [], [], []
    for i in range(len(r)):
        a, b = r[i], r[(i + 1) % len(r)]
        d = b - a
        L = float(np.hypot(*d))
        if L < 1e-6:
            continue
        nx, nz = -d[1] / L, d[0] / L  # outward, as Meshes.walls has it
        f = 0.62 + 0.38 * (0.5 + 0.5 * (nx * sun[0] + nz * sun[1]))
        mid = (a + b) / 2
        neighbour = fac.party(mid[0] + nx * PARTY_PROBE_M, mid[1] + nz * PARTY_PROBE_M)  # its roof, or None
        own = "blank" if fac.kind == "curtain" and slab_end(r, i) else fac.kind
        street = any(fac.street(mid[0] + nx * m, mid[1] + nz * m) for m in STREET_PROBES_M)
        # the wall's pieces, bottom up: (from, to, type, shopfront)
        if neighbour is None:
            pieces = [(bottom, top, own, True)]
        elif neighbour >= top - 0.5 or own != "curtain":
            pieces = [(bottom, top, "blank", False)]
        else:
            pieces = [(bottom, max(bottom, neighbour), "blank", False), (max(bottom, neighbour), top, own, False)]
        for y0, y1, k, may_shop in pieces:
            if y1 - y0 < 0.05:
                continue
            n = int(round(L / BAY.get(k, 3.0)))
            if k != "blank" and n == 0:
                k = "blank"
            shop = fac.shop and may_shop and street and y0 < ground + 1.0
            cc = code(k, shop, fac.cornice, fac.storey)
            wall = plain if k != fac.kind else colour  # a glass tower's blank end is its stone
            # the baked light runs from ``low`` at the wall's foot to ``high`` at its top, through every piece
            g0 = light.low + (light.high - light.low) * (y0 - bottom) / (top - bottom)
            g1 = light.low + (light.high - light.low) * (y1 - bottom) / (top - bottom)
            A0, B0 = (a[0], y0, a[1]), (b[0], y0, b[1])
            A1, B1 = (a[0], y1, a[1]), (b[0], y1, b[1])
            lo, hi = shade(wall[None], f * g0)[0], shade(wall[None], f * g1)[0]
            plo, phi = shade(plain[None], f * g0)[0], shade(plain[None], f * g1)[0]
            ua, ub = 0.0, float(max(n, 1))
            va, vb = y0 - ground, y1 - ground
            tt = top - ground
            tris += [[A0, B0, B1], [A0, B1, A1]]
            cols += [[lo, lo, hi], [lo, hi, hi]]
            plains += [[plo, plo, phi], [plo, phi, phi]]
            auxs += [[(ua, va, tt, cc), (ub, va, tt, cc), (ub, vb, tt, cc)],
                     [(ua, va, tt, cc), (ub, vb, tt, cc), (ua, vb, tt, cc)]]
    if tris:
        meshes.add(key, np.array(tris), np.array(cols), np.array(auxs), np.array(plains))
    return len(tris)


def street_test(surfaces: list):
    """``street(x, z)``: the point lies on one of ``surfaces`` (the map's roads, pavements, car-free plazas and
 crossings)."""
    tree = shapely.STRtree(surfaces)

    def street(x: float, z: float) -> bool:
        return len(tree.query(Point(x, z), predicate="intersects")) > 0
    return street


def party_test(footprints: list, roofs: dict):
    """``party_test(footprints, roofs)(me)`` is ``party(x, z)``: the roof height (``roofs``, by id) of the highest
 footprint other than ``me``'s that holds the point, or None (``footprints``: (id, geometry))."""
    geoms = [g for _, g in footprints]
    tree = shapely.STRtree(geoms)
    ids = [i for i, _ in footprints]

    def make(me: str):
        def party(x: float, z: float):
            hits = [roofs[ids[int(j)]] for j in tree.query(Point(x, z))
                    if ids[int(j)] != me and geoms[int(j)].contains(Point(x, z))]
            return max(hits) if hits else None
        return party
    return make


def glass_colour(wall: np.ndarray) -> np.ndarray:
    """A curtain wall's glass: the building's own colour (OSM's, often a blue grey) pulled toward glass."""
    return np.clip(GLASS * 0.65 + np.asarray(wall) * 0.35, 0, 1)
