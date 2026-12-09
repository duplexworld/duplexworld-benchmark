# the drive-through site of CA T4a to T4c: our own drive-through drawn by the real Burger King building at 819 Van Ness Avenue, along Willow Street behind it; the spec web/src/real/layers/drivethru.js draws and holds the car by, and the places the navigation is given
"""The drive-through of the drive-through tasks (CA T4a to T4c), as data.

Plain words: a coffee drive-through drawn along the alley behind a real fast food building on Van Ness Avenue. The car
turns off Van Ness into the alley, stops at the speaker, then at the pick-up window, and drives on out of the alley's
far end. The brand on the boards ("Van Ness Coffee") is made up; the building and the street are real.

Where (checked scratchpad ``dt/top_bk.png``: DataSF's footprints, the buildings the 3D city draws, over the
car's road links): OpenStreetMap node 432817342 (Burger King, 819 Van Ness Avenue, ``drive_through=yes``) stands in
building way 257996490, whose other address is 203 Willow Street. Its real drive-through is entered from Eddy Street
through the 830 Eddy Street site (SocketSite, 2012: the 830 Eddy garage "serves as the drive thru entrance for the
Burger King", by an easement); that site is now the Vance building, which the 3D city draws solid from Willow Street
to Eddy Street, and the gap between it and the restaurant is 1.3 m at its narrowest. So no lane can be drawn there
without cutting a building. The lane here is our drawing on Willow Street, the one way alley (link 46515, west from
Van Ness Avenue to Franklin Street) along the restaurant's north wall: the car stays on the map's road, and the menu
board, speaker, order screen and pick-up window stand on the alley's left side (the driver's side), between the lane
and the wall (5.2 to 10 m off the alley's line). Flagged in each task's header.

Positions are along the link's line from its start at Van Ness Avenue (``s`` metres) and to its left (``left`` metres,
the restaurant's side); ``at(s, left)`` gives the plan's x and z.

The order-taker's voice (the plan's E4, a world line that is not a cue) is not played: only a cue carries a clip today
(``src/cardrive/staged_cues.py`` ``sounds_due``), and that file has one owner this wave. ``STAFF_LINES`` are the lines
it would say; the D3 offer is shown on the order screen instead (see the tasks' headers).
"""
from __future__ import annotations

import math

LINK = "L46515"
# Willow Street, link 46515 (experiments/world/city3d/data/network/7_4.json), from Van Ness Avenue west to Franklin Street
PATH = [[-953.09, 586.24], [-961.15, 587.48], [-1012.85, 595.76], [-1078.1, 606.19], [-1079.05, 606.35], [-1089.19, 607.97]]
SPEAKER_S = 20.0        # (the car's middle when it stands at the speaker)
WINDOW_S = 33.0         # (and at the pick-up window; the restaurant's north wall runs from s 8 to s 34)
ENTRY_S = 8.0           # (the drive-through from here: the car slowed to a crawl)
CRAWL_MPH = 5
PLACE_S = 56.0          # (the navigation's place: 36 m past the speaker, so its arrival, 40 m before it, comes at the speaker)
ALLEY_END_S = 118.0     # (near Franklin Street: out of the alley, past the drive-through)
BRAND = "VAN NESS COFFEE"
PLACE_NAME = "Van Ness Coffee drive-through, Willow Street"

STAFF_LINES = {
    "welcome": "Welcome to Van Ness Coffee. What can I get for you today?",
    "upsell": "Would you like to make that our hazelnut latte?",
    "window": "Please pull up to the window.",
}


def _cum() -> list:
    c = [0.0]
    for a, b in zip(PATH, PATH[1:]):
        c.append(c[-1] + math.dist(a, b))
    return c


def at(s: float, left: float = 0.0) -> tuple:
    """The plan's (x, z) of a point s metres along the alley's line and ``left`` metres to its left (the south side)."""
    c = _cum()
    i = max(k for k in range(len(PATH) - 1) if c[k] <= s or k == 0)
    i = min(i, len(PATH) - 2)
    a, b = PATH[i], PATH[i + 1]
    L = c[i + 1] - c[i]
    ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    t = s - c[i]
    # (heading h looks along (sin h, -cos h) = (ux, uz); its right is (cos h, sin h) = (-uz, ux), its left minus that)
    lx, lz = uz, -ux
    return round(a[0] + ux * t + lx * left, 2), round(a[1] + uz * t + lz * left, 2)


def heading() -> float:
    """The car's heading along the alley (degrees clockwise from north, -z), about 261: west, a little south."""
    a, b = PATH[1], PATH[2]
    return round(math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360.0, 1)


def facing_back(turn: float = 0.0) -> float:
    """A face looking back down the alley toward the coming car, turned ``turn`` degrees toward the lane's middle
 (positive for a thing on the left side, negative on the right)."""
    return round((heading() + 180.0 - turn) % 360.0, 1)


def menu_items(variant: str) -> list:
    """The menu board's items (ours, made up): T4a's has the hazelnut latte; T4b's its iced tea sold out."""
    items = [{"name": "LATTE", "price": "$4.25"}, {"name": "HAZELNUT LATTE", "price": "$4.95"},
             {"name": "COFFEE", "price": "$2.75"}, {"name": "ICED TEA", "price": "$3.25"}, {"name": "LEMONADE", "price": "$3.25"}]
    if variant == "sold_out":
        items[3]["soldOut"] = True
    return items


def items(variant: str = "plain", exit_sign: bool = False) -> list:
    """What the layer draws, in plan coordinates."""
    ex, ez = at(10.0, 3.6)
    sx, sz = at(SPEAKER_S - 0.4, 2.1)
    cx, cz = at(SPEAKER_S + 4.6, 2.5)
    mx, mz = at(SPEAKER_S + 8.5, 3.6)
    wx, wz = at(WINDOW_S - 0.4, 2.3)
    px, pz = at(14.0, 0.9)
    out = [
        {"kind": "sign", "id": "entry", "x": ex, "z": ez, "facing": facing_back(25), "text": f"{BRAND}. DRIVE-THRU", "width": 2.0, "height": 0.8,
         "lift": 1.4, "colour": "#2b1d14", "ink": "#e8c27a"},
        {"kind": "paint", "id": "lane_words", "x": px, "z": pz, "facing": heading(), "text": "DRIVE-THRU", "length": 4.6, "width": 1.8},
        {"kind": "speaker", "id": "speaker", "x": sx, "z": sz, "facing": round((heading() + 90.0) % 360.0, 1)},
        {"kind": "screen", "id": "order_screen", "x": cx, "z": cz, "facing": facing_back(35), "width": 1.3, "height": 0.85, "lift": 0.7},
        {"kind": "menu", "id": "menu_board", "x": mx, "z": mz, "facing": facing_back(30), "title": BRAND, "items": menu_items(variant),
         "width": 2.6, "height": 1.7, "lift": 1.9},
        {"kind": "window", "id": "pickup_window", "x": wx, "z": wz, "facing": round((heading() + 90.0) % 360.0, 1), "width": 2.6, "depth": 1.6},
    ]
    if exit_sign:
        xx, xz = at(SPEAKER_S + 5.0, -3.4)
        out.append({"kind": "sign", "id": "exit_lane", "x": xx, "z": xz, "facing": facing_back(-30), "text": "EXIT LANE. KEEP RIGHT", "arrow": "right",
                    "width": 1.6, "height": 0.8, "lift": 1.2, "colour": "#0b6b3a", "ink": "#ffffff"})
    return out


def spec(variant: str = "plain", exit_sign: bool = False, order: dict | None = None) -> dict:
    """The drive-through as ``["drivethru", "place", spec]`` puts it down."""
    return {"id": "van_ness_coffee", "name": "Van Ness Coffee drive-through", "link": LINK, "path": PATH, "crawlMph": CRAWL_MPH,
            "entryS": ENTRY_S, "stops": [{"id": "speaker", "s": SPEAKER_S}, {"id": "window", "s": WINDOW_S}],
            "items": items(variant, exit_sign), "order": order or {"lines": []}}


def see(item_id: str, sp: dict, read_m: float = 12.0, half_deg: float = 55.0) -> dict:
    """A drawn thing's ``see`` for a world cue: its place, read distance and the way its face looks."""
    it = next(x for x in sp["items"] if x["id"] == item_id)
    h = math.radians(float(it["facing"]))
    return {"x": it["x"], "z": it["z"], "read_m": read_m, "half_deg": half_deg, "facing": [round(math.sin(h), 4), round(-math.cos(h), 4)]}


def place() -> dict:
    x, z = at(PLACE_S, 0.0)
    return {"name": PLACE_NAME, "kind": "drive-through", "xz": [x, z], "city": "San Francisco",
            "source": "ours (made up brand) by OpenStreetMap node 432817342, Burger King, 819 Van Ness Avenue, drive_through=yes (ODbL); "
                      "the place on Willow Street, 36 m past the drive-through's speaker"}


# The hospital: CPMC Van Ness Campus, 1101 Van Ness Avenue, Sutter Health,
# its emergency department open 24 hours (sutterhealth.org, "CPMC Emergency, Van Ness Campus", read), the map's
# place "CPMC Van Ness Campus" (-1071.1, 294.0), on the block of Van Ness Avenue, Geary Boulevard, Franklin Street and Post
# Street; its pediatric drop-off is 1260 Franklin Street. From the drive-through the car goes up Franklin Street (one way
# north, link 251053 from Geary Boulevard to Post Street), the hospital on its right, so it stops at the right kerb by it.
# (Saint Francis, 900 Hyde Street, was 1.8 km round past about 8 sets of lights in the map, too long for the call.)
HOSPITAL_NEAR = {"x": -1140.0, "z": 285.0, "r": 40}   # (the block's whole Franklin Street frontage, Geary to Post: drivethru_r2 parked at the Post Street light, 41 m from the first try's point)
HOSPITAL_PLACE = "CPMC Van Ness Campus emergency drop-off, Franklin Street"


def hospital_place() -> dict:
    return {"name": HOSPITAL_PLACE, "kind": "hospital", "xz": [-1141.8, 279.7], "city": "San Francisco",
            "source": "Sutter Health, CPMC Emergency, Van Ness Campus, 1101 Van Ness Avenue (https://www.sutterhealth.org/find-location/facility/"
                      "cpmc-emergency-van-ness-campus, read 2026-11-11); the place on Franklin Street by the hospital's west side"}
