# reading OSM road tags: class, lanes and their direction, one-way, heading, widths, decks
"""The rules a driving map needs from OpenStreetMap's road tags, with our own defaults where OSM is silent (each
result says where its lanes came from). A road is drawn in its direction of travel when it is one-way (oneway=-1 is
reversed); lanes of a two-way road are forward (with the drawn line) or backward.

Defaults (our own assumptions): a one-way road with no lanes tag has 2 lanes (1 for a short service or
residential road, or a ramp); a two-way road 2 in all, split 1 and 1; lanes are 3.6 m on freeways and ramps,
3.2 m elsewhere; a freeway has a 1.2 m shoulder each side; a street not an alley has a 2.4 m parking lane each
side; pavements are 3 m (1.5 m in alleys).
"""
from __future__ import annotations

import math
import re

FREEWAY = {"motorway", "motorway_link", "trunk", "trunk_link"}
STREET = {"primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
          "residential", "living_street", "service", "busway", "pedestrian", "road"}
ROAD = FREEWAY | STREET
# service roads that are not public roads (a house's drive, a car park's aisles) and access values that close a road
PRIVATE_SERVICE = {"driveway", "parking_aisle", "drive-through", "drive_through", "parking", "emergency_access"}
NO_ACCESS = {"no", "private", "delivery", "destination_no", "customers", "permit"}
NO_CARS = {"no", "private", "delivery", "destination_no"}
ONEWAY = {"yes", "true", "1", "-1", "reversible"}

LANE_M, FREEWAY_LANE_M, SHOULDER_M, PARKING_M = 3.2, 3.6, 1.2, 2.4


def num(v, default=None):
    try:
        f = float(str(v).split(";")[0])
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def is_public_road(t: dict) -> bool:
    hw = t.get("highway")
    if hw not in ROAD or t.get("area") == "yes":
        return False
    if hw == "service" and (t.get("service") in PRIVATE_SERVICE or t.get("access") in NO_ACCESS):
        return False
    if t.get("access") in ("no", "private") and t.get("motor_vehicle") in (None, "no", "private") and \
            hw not in FREEWAY:
        return False
    return True


def road_class(hw: str) -> str:
    if hw.endswith("_link") and hw.split("_")[0] in ("motorway", "trunk"):
        return "ramp"
    return {"motorway": "freeway", "trunk": "highway"}.get(hw, "street")


def oneway(t: dict) -> tuple[bool, bool]:
    """(one way, drawn against the travel direction). Implied one-way: motorways, motorway ramps, roundabouts."""
    ow = t.get("oneway")
    if ow in ONEWAY:
        return True, ow == "-1"
    if ow == "no":
        return False, False
    hw = t.get("highway")
    if hw in ("motorway", "motorway_link") or t.get("junction") in ("roundabout", "circular"):
        return True, False
    return False, False


def lanes(t: dict, length_m: float) -> dict:
    hw = t.get("highway") or ""
    one, rev = oneway(t)
    n = num(t.get("lanes"))
    src = "osm" if n else "default"
    if one:
        if not n:
            n = 1 if hw.endswith("_link") or (hw in ("service", "residential") and length_m < 200) else 2
        n = max(1, int(n))
        fl, bl = n, 0
        turn = t.get("turn:lanes") or t.get("turn:lanes:forward")
    else:
        lf, lb = num(t.get("lanes:forward")), num(t.get("lanes:backward"))
        if lf is not None and lb is not None:
            fl, bl = int(lf), int(lb)
            src = "osm"
        else:
            n = max(2, int(n or 2))
            # a centre turn lane (lanes:both_ways) is not a travel lane either way
            n -= int(num(t.get("lanes:both_ways"), 0) or 0) if n > 2 else 0
            fl, bl = (n + 1) // 2, n // 2
        fl, bl = max(fl, 0), max(bl, 0)
        if fl + bl == 0:
            fl, bl = 1, 1
        turn = None
    return {"one_way": one, "reversed": rev, "lanes": fl + bl, "lanes_forward": fl, "lanes_backward": bl,
            "lanes_source": src, "turn_lanes": turn,
            "turn_lanes_forward": None if one else t.get("turn:lanes:forward"),
            "turn_lanes_backward": None if one else t.get("turn:lanes:backward")}


ROUTE = re.compile(r"^(I|US|CA|SR)[ -]?(\d+)")


def route(ref) -> tuple[str, int] | None:
    """The first route of a ref, as (network, number): 'I 80;US 101' gives ('I', 80)."""
    m = ROUTE.match(str(ref or "").split(";")[0].strip())
    return (m.group(1), int(m.group(2))) if m else None


def signed_axis(ref, axes: dict | None = None) -> str | None:
    """How a route is signed: 'EW' (eastbound, westbound) or 'NS'. Given in axes (by ref, e.g. {'I 880': 'NS'});
 else a US route, or a one- or two-digit Interstate or state route, by its number's parity (even east and west,
 odd north and south: US 101 is north and south); else None (the caller decides)."""
    r = route(ref)
    if r is None:
        return None
    key = f"{r[0]} {r[1]}"
    if axes and key in axes:
        return axes[key]
    if r[1] < 100 or r[0] == "US":
        return "EW" if r[1] % 2 == 0 else "NS"
    return None


def heading(t: dict, dx: float, dz: float, axis: str | None = None) -> tuple[str, float]:
    """The direction of travel. A freeway or highway on a numbered route is named as the route is signed (axis:
 'EW' or 'NS'; I-80 westbound on the Bay Bridge runs south-west); every other road by the compass. x east,
 z south."""
    bearing = math.degrees(math.atan2(dx, -dz)) % 360
    if axis and t.get("highway") in FREEWAY:
        if axis == "EW":
            return ("eastbound" if dx > 0 else "westbound"), bearing
        return ("southbound" if dz > 0 else "northbound"), bearing
    return ["northbound", "eastbound", "southbound", "westbound"][int(((bearing + 45) % 360) // 90)], bearing


def widths(t: dict, lanes_total: int) -> dict:
    hw = t.get("highway") or ""
    if hw in FREEWAY:
        return {"width_m": round(lanes_total * FREEWAY_LANE_M + 2 * SHOULDER_M, 2), "lane_width_m": FREEWAY_LANE_M,
                "pavement_m": 0.0}
    alley = hw in ("service", "living_street") and lanes_total <= 2
    w = max(lanes_total * LANE_M + (0 if alley or lanes_total <= 1 else 2 * PARKING_M), 4.0)
    side = t.get("sidewalk") or t.get("sidewalk:both")
    # a pavement OSM draws as its own footway (sidewalk=separate) is still there beside the road
    pav = 0.0 if side in ("no", "none") or hw in ("busway",) else (1.5 if alley else 3.0)
    return {"width_m": round(w, 2), "lane_width_m": LANE_M, "pavement_m": pav}


def cars(t: dict) -> bool:
    hw = t.get("highway")
    return hw not in ("pedestrian", "busway") and t.get("motor_vehicle") not in NO_CARS and \
        t.get("motorcar") not in NO_CARS and t.get("access") not in NO_CARS


def layer(t: dict) -> int:
    return int(num(t.get("layer"), 0) or 0)
