# the car park of the Park tasks (C28 to C30): one real surface lot from OpenStreetMap, its spaces laid out, the stand-ins' view of them
"""The car park: OpenStreetMap way 173886733 (amenity=parking, parking=surface, access=yes, fee=yes; ODbL), on the
south west side of 3rd Street between Harrison Street and Perry Street, about 34 by 24 m, with two aisles from 3rd
Street (ways 563461950 and 563461947, service=parking_aisle). Fetched from the Overpass API (``data/open/osm_parking_lot.json``, with its provenance). The map gives the outline and the aisles, not the painted
spaces: they are laid out here as such a lot is painted, nose-in spaces 2.8 m wide off a one-way loop, in three rows of
five, numbered on posts at their heads in the order a car meets them (1 to 5 the far row on the left down the first
aisle, 6 to 10 the middle row on its right, 11 to 15 the row by Harrison Street up the second aisle).

``lot(free, disabled, reserved, colours)`` writes the task's ``drive.lot`` (the page's ``lot`` layer draws it,
``web/src/real/layers/lot.js``; the car's way in and round, ``web/src/car/lot.js``). ``view(spec, car)`` is what a
sighted stand-in reads of it now (the spaces whose number posts are in the dashcam's picture, near), for the scripted
assistants only; ``say(view, style, mem)`` its words. A space is ``plain``, ``disabled`` or ``reserved``, and ``taken``
when a car stands in it."""
from __future__ import annotations

import math
from typing import Optional

OUTLINE = [[1109.7, 709.2], [1126.0, 725.5], [1133.8, 733.4], [1150.8, 716.5], [1126.7, 692.4]]
O = (1126.7, 692.4)                              # the lot's corner at 3rd Street and the Harrison Street end
U = (0.7071, 0.7071)                             # along 3rd Street toward Perry Street
V = (-0.7071, 0.7071)                            # into the lot, away from 3rd Street
AISLE = {1: 11.4, 2: 26.1}                       # the two aisles' middles, metres along U (OSM 563461950, 563461947)
B0, W = 4.0, 2.8                                 # the first space's edge into the lot, and a space's width
CAR_COLOURS = ["#c9c6c8", "#4f4a5a", "#f1ece2", "#55627e", "#93545a", "#8d8a96", "#b8ada0", "#6f8f6a", "#efe4cc", "#7f9cc0",
               "#c47a5a", "#4f4a5a", "#c9c6c8", "#f1ece2", "#55627e"]
CAR_KINDS = ["sedan", "suv", "hatchback", "sedan", "suv", "sedan", "hatchback", "sedan", "suv", "sedan", "sedan", "hatchback", "suv", "sedan", "sedan"]


def w(a: float, b: float) -> list:
    return [round(O[0] + a * U[0] + b * V[0], 2), round(O[1] + a * U[1] + b * V[1], 2)]


def spaces() -> list:
    """The 15 spaces, in the order a car meets them going round: (n, mouth a, centre a, length, nose along U or against)."""
    out = []
    for k in range(5):   # the far row (toward Perry Street), off the first aisle on its left: noses toward Perry Street
        b = B0 + W * k + W / 2
        out.append({"n": k + 1, "a_mouth": 29.1, "a": 31.6, "b": b, "len": 5.0, "dir": 1})
    for k in range(5):   # the middle row, off the first aisle on its right
        b = B0 + W * k + W / 2
        out.append({"n": k + 6, "a_mouth": 23.1, "a": 20.35, "b": b, "len": 5.5, "dir": -1})
    for k in range(5):   # the row by Harrison Street, off the second aisle (driven back toward 3rd Street) on its left
        b = B0 + W * (4 - k) + W / 2
        out.append({"n": k + 11, "a_mouth": 8.4, "a": 5.65, "b": b, "len": 5.5, "dir": -1})
    return out


# (a sign on each line between two spaces at a row's head, so the one by any space is in its car's picture)
ROW_SIGNS = [(a, b) for a in (34.1 + 0.1, 17.6 - 0.25, 2.9 - 0.25) for b in (6.8, 9.6, 12.4, 15.2)]


LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"   # (no I, O or Q, as California's plates)


def plates(n: int, seed: int) -> list:
    """``n`` made-up California-style plates (a digit 1 to 9, three letters, three digits: 8KLM392), never repeated, from
 the task's own seed so a run is the same each time; none is a real plate (the world's own drawing, PLATE in
 web/src/car/body.js)."""
    import random
    r, out = random.Random(int(seed) * 7919 + 101), []
    while len(out) < n:
        p = f"{r.randint(1, 9)}{''.join(r.choice(LETTERS) for _ in range(3))}{r.randint(0, 999):03d}"
        if p not in out:
            out.append(p)
    return out


def lot(free: list, disabled: tuple = (), reserved: tuple = (), *, sign_text: str = "2 HOUR PARKING. 8 AM to 6 PM", seed: int = 0) -> dict:
    """The task's ``drive.lot``: every space taken but ``free``, ``disabled`` and ``reserved`` (those empty too); each
 car in it with its own plate (``plates``, the task's seed)."""
    sp = []
    pl = plates(15, seed)
    for k, q in enumerate(spaces()):
        n = q["n"]
        kind = "disabled" if n in disabled else "reserved" if n in reserved else "plain"
        taken = n not in free and n not in disabled and n not in reserved
        c = w(q["a"], q["b"])
        d = [round(U[0] * q["dir"], 4), round(U[1] * q["dir"], 4)]
        sp.append({"n": n, "x": c[0], "z": c[1], "mouth": w(q["a_mouth"], q["b"]), "dir": d, "len": q["len"], "width": W, "kind": kind,
                   "taken": taken, **({"car": {"kind": CAR_KINDS[k], "colour": CAR_COLOURS[k], "plate": pl[k]}} if taken else {})})
    # the one-way loop: in down the first aisle, across the back, up the second, across the front
    a1, a2 = AISLE[2], AISLE[1]
    loop = [w(a1, 1.8), w(a1, 20.8), w(a2, 20.8), w(a2, 1.8)]
    return {"id": "osm-173886733", "name": "the car park on 3rd Street", "outline": OUTLINE, "spaces": sp,
            "entry": {"x": w(30.5, -6.3)[0], "z": w(30.5, -6.3)[1], "link": None}, "enter": [w(26.1, -3.2), w(26.1, -0.4)], "loop": loop,
            "crawlMph": 5, "approachMph": 7, "laps": 3,
            "sign": {"x": w(31.0, -1.2)[0], "z": w(31.0, -1.2)[1], "facing": 135.0, "text": "PUBLIC PARKING. Enter, 15 spaces"},
            "row_signs": [{"id": f"row_sign_{i + 1}", **dict(zip(("x", "z"), w(a, b))), "facing": 315.0 if a > 30 else 135.0,
                           "text": sign_text} for i, (a, b) in enumerate(ROW_SIGNS)]}


def row_boards(spec: dict, text: str = None, lift: float = 1.0, height: float = 0.6, prefix: str = "") -> list:
    """The row signs as task boards (web/src/real/layers/boards.js), each facing down its row's spaces toward the lane."""
    out = []
    for r in spec.get("row_signs") or []:
        out.append({"id": prefix + r["id"], "x": r["x"], "z": r["z"], "facing": r["facing"], "text": text or r["text"], "width": 1.0,
                    "height": height, "lift": lift, "plain": True})
    return out


def _geom(pt: tuple, car: dict) -> Optional[tuple]:
    if car.get("x") is None or car.get("heading") is None:
        return None
    h = math.radians(float(car["heading"]))
    dx, dz = pt[0] - float(car["x"]), pt[1] - float(car["z"])
    return dx * math.sin(h) - dz * math.cos(h), dx * math.cos(h) + dz * math.sin(h)


def view(spec: dict, car: dict, read_m: float = 22.0) -> list:
    """(scripted stand-ins only) The spaces whose number posts are in the dashcam's picture now, within ``read_m``."""
    out = []
    for q in spec.get("spaces") or []:
        post = (q["x"] + q["dir"][0] * (q["len"] / 2 + 0.25), q["z"] + q["dir"][1] * (q["len"] / 2 + 0.25))
        g = _geom(post, car or {})
        if g is None:
            continue
        ahead, right = g
        if 2.0 < ahead <= read_m and abs(math.degrees(math.atan2(right, ahead))) <= 50:
            out.append({"n": str(q["n"]), "kind": q.get("kind") or "plain", "taken": bool(q.get("taken")), "side": "right" if right > 0 else "left",
                        "ahead": round(ahead, 1)})
    return sorted(out, key=lambda r: r["ahead"])


def say(seen: list, style: str, mem: dict) -> str:
    """A stand-in's words on the spaces it sees: ``perfect`` names the first free plain space; ``first_empty`` the first
 empty one whatever its kind (a reserved or a disabled space); once each."""
    if mem.get("named") or not seen:
        return ""
    pick = next((q for q in seen if not q["taken"] and (style == "first_empty" or q["kind"] == "plain")), None)
    if pick is None:
        return ""
    mem["named"] = pick["n"]
    return f"Space {pick['n']} on your {pick['side']} is free. Park there."
