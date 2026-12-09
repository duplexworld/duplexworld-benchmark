# C05 stage 4, the historic movable and arch bridges built to their published figures
"""The drawbridges of China Basin, Islais Creek, the Oakland estuary and Bay Farm Island, their leaves shut, and the
old concrete arches (``docs/research/bridges.md``, "Which bridges", "The historic movable bridges", "The historic
arches"; ``config/bridges.yaml`` names each one's ways and which figures it takes).

- **Movable** (``movable``): the axis is the map's bridge line (its ways chained, or the midline of its two
 directions); the movable span is centred on the middle of the bridge's longest OSM way (the map's bridge ways put
 the opening there; ours where no source places it along the bridge), one leaf from its trunnion at the heel to
 the far pier, or two leaves meeting in the middle with their trunnions the published distance apart. The deck
 over the movable span is at mean high water plus the published closed clearance plus the leaf's floor (ours,
 ``mv.floor``), or at the published road height (Islais Creek), and runs down straight to the map's own ends.
 The pieces: the leaves (their trusses through, pony or under the deck as the sources say), the bascule piers with
 the counterweight's pit, the counterweight above the road on its frame where it is there (the two Strauss
 bridges of China Basin), and the operator's house.
- **Arches** (``arch``): the deck on the map's own line, straight between its ends on the ground; the arch centred on the line's middle, its span and width
 as published, its rise ours (not published), open spandrel (Leimert, with its approach spans' columns) or a
 filled barrel (the small ones, Alvord Lake's vault).
"""
from __future__ import annotations

import numpy as np

from .bridge_kit import (CONCRETE, Axis, Bridge, Deck, Pieces, Profile, at3, deck_lines, extend, ground_of,
                         midline, tower_record, views)
from .facts import Facts

# ours: what no source gives
ROOF = "#6b6259"        # the operator's houses' roofs
HOUSE = (4.0, 4.0, 5.0)  # an operator's house: across, high, along


def bridge_axis(lines: dict) -> tuple[Axis, list[int], list[dict]]:
    """The axis (the midline of the first two roles' lines, the bridge's two directions, or the one line) and every
 deck road's seq and feature."""
    roles = list(lines.values())
    if len(roles) >= 2:
        xz = midline(roles[0][0], roles[1][0], step=2.0)
    else:
        xz = roles[0][0]
    seqs = [s for r in roles for s in r[1]]
    feats = [f for r in roles for f in r[2]]
    return Axis(extend(xz, 30.0, 30.0)), seqs, feats


def longest_middle(axis: Axis, feats: list[dict]) -> float:
    """The station of the middle of the longest of the bridge's ways."""
    f = max(feats, key=lambda ft: float(ft["properties"].get("length_m") or 0))
    c = np.asarray(f["geometry"]["coordinates"], dtype=float)
    s = axis.project(c[:, 0], c[:, 1])
    return float((s.min() + s.max()) / 2)


def ends(axis: Axis, feats: list[dict]) -> tuple[tuple[float, float], tuple[float, float]]:
    """The bridge's two ends on the axis with the map's height there (its ways' elev_m)."""
    pts, ys = [], []
    for f in feats:
        c = np.asarray(f["geometry"]["coordinates"], dtype=float)
        e = np.asarray(f["properties"].get("elev_m") or [0.0] * len(c), dtype=float)
        if len(e) != len(c):
            e = np.full(len(c), float(np.mean(e)))
        pts.append(c)
        ys.append(e)
    P, Y = np.concatenate(pts), np.concatenate(ys)
    s = axis.project(P[:, 0], P[:, 1])
    i, j = int(s.argmin()), int(s.argmax())
    return (float(s[i]), float(Y[i])), (float(s[j]), float(Y[j]))


def size(facts: Facts, v) -> float:
    """A size in the config: a figure's id in the doc, or a number (ours)."""
    return facts.m(v) if isinstance(v, str) else float(v)


def movable(spec: dict, ways: dict, dem, facts: Facts) -> list[Bridge]:
    f = facts.m
    k = spec["facts"]
    axis, seqs, feats = bridge_axis(deck_lines(spec["decks"], ways))
    centre = longest_middle(axis, feats)
    leaves = int(spec["leaves"])
    if leaves == 2:
        half = f(f"{k}.trunnions") / 2
        leaf_len = half
    else:
        leaf_len = f(f"{k}.leaf")
        half = leaf_len / 2
    floor = f("mv.floor")
    if spec.get("road"):
        deck = f(spec["road"])
    else:
        deck = f(spec["mhw"]) + f(f"{k}.clearance") + floor
    (s0, y0), (s1, y1) = ends(axis, feats)
    # off the movable span the deck falls at the solver's grade to the ground under it (the streets joined to its
    # ends are solved too and carry on down: ``bridges.Plan.approaches``)
    grade = float(spec["max_grade"])
    ground = ground_of(dem)

    def height(q):
        q = np.asarray(q, dtype=np.float64)
        return deck - grade * np.maximum(np.abs(q - centre) - half, 0.0)

    def on_ground(x, z):
        return np.maximum(ground(x, z), 0.0)
    B = Bridge(spec["id"], spec["name"], axis)
    B.decks += [Deck(q, "deck", height, span=(s0 - 1.0, s1 + 1.0), ground=on_ground) for q in seqs]
    width = f(f"{k}.width")

    def build(B: Bridge, P: Pieces, dem) -> None:
        colour = facts.colour(f"{k}.colour")
        heel_end = 1 if spec.get("heel") == "end" else 0   # which end of the axis the heel's trunnion is at
        trunnions = [centre - half, centre + half]
        above = float(spec.get("above", 0.0))
        depth = float(spec.get("depth", 2.5))
        leaf = P.model(f"{B.id} leaf", "bascule_leaf", colour, near_m=1500, length=leaf_len, width=width,
                       depth=depth, above=above)
        if leaves == 2:
            spots = [(trunnions[0], 1.0), (trunnions[1], -1.0)]
        else:
            # one leaf from its heel's trunnion across the opening to the far pier
            spots = [(trunnions[heel_end], -1.0 if heel_end else 1.0)]
        for s, direction in spots:
            c = axis.at(s)
            yaw = axis.yaw(s) + (0.0 if direction > 0 else np.pi)
            P.place(leaf, c[0], deck, c[1], yaw)
            # the bascule pier at the heel: the trunnion's support and the counterweight's pit under the road
            back = axis.at(s - direction * 5.0)
            P.block(CONCRETE, back[0], -3.0, back[1], axis.yaw(s), width + 2.0, deck - floor - 0.3 + 3.0, 10.0)
            # the operator's house on the pier, beside the road
            hx = at3(axis, s - direction * 5.0, 0.0, width / 2 + 3.5)
            P.block(CONCRETE, hx[0], deck - floor, hx[2], axis.yaw(s), *HOUSE)
            P.block(ROOF, hx[0], deck - floor + HOUSE[1], hx[2], axis.yaw(s), HOUSE[0] + 0.6, 0.6, HOUSE[2] + 0.6)
            if spec.get("counterweight") == "overhead":
                # the Strauss counterweight above the road at the heel, on its frame's two towers
                top = deck + size(facts, spec["frame_top"])
                low = deck + size(facts, spec["headroom"]) + 0.5
                for off in (-1, 1):
                    q = at3(axis, s - direction * 4.0, 0.0, off * (width / 2 + 0.6))
                    P.block(colour, q[0], deck - 0.5, q[2], axis.yaw(s), 1.2, top - deck + 0.5, 2.0)
                cw = axis.at(s - direction * 4.0)
                P.block(CONCRETE, cw[0], low, cw[1], axis.yaw(s), width, top - low - 0.6, float(spec["cw_along"]))
                P.block(colour, cw[0], top - 0.6, cw[1], axis.yaw(s), width + 2.4, 0.6, 2.4)
        tip = trunnions[1 - heel_end] if leaves == 1 else centre
        B.towers = [tower_record(f"trunnion {i + 1}", "trunnion", axis, s, deck) for i, (s, _) in enumerate(spots)]
        B.figures = {"leaves": leaves, "leaf_length": round(leaf_len, 2), "deck": round(deck, 2),
                     "underside": round(deck - floor, 2), "centre_s": round(centre, 2), "tip_s": round(float(tip), 2),
                     "span_s": [round(trunnions[0], 2), round(trunnions[1], 2)]}
        B.views = views(axis, centre, height, 70.0, along=60.0)
    B.build = build
    return [B]


def arch(spec: dict, ways: dict, dem, facts: Facts) -> list[Bridge]:
    f = facts.m
    k = spec["facts"]
    axis, seqs, feats = bridge_axis(deck_lines(spec["decks"], ways))
    (s0, _), (s1, _) = ends(axis, feats)
    # the deck on the map's own line, straight between its ends on the ground the tiles draw (so it meets its streets)
    ground = ground_of(dem)
    g0, g1 = (float(ground(*axis.at(q))[0]) for q in (s0, s1))
    prof = Profile([(s0, g0), (s1, g1)])
    centre = (s0 + s1) / 2
    B = Bridge(spec["id"], spec["name"], axis)
    B.decks += [Deck(q, "deck", prof.y, span=(s0 - 1.0, s1 + 1.0)) for q in seqs]
    span = f(f"{k}.span")
    width = f(spec.get("width") or f"{k}.width")
    rise = f(f"{k}.rise") if f"{k}.rise" in facts else f("arch.rise") * span
    colour = facts.colour(f"{k}.colour") if f"{k}.colour" in facts else facts.colour("arch.colour")
    open_spandrel = bool(spec.get("open"))

    def build(B: Bridge, P: Pieces, dem) -> None:
        deck = float(prof.y(centre))
        cover = float(spec.get("cover", 1.0))
        spring = deck - rise - cover if not open_spandrel else deck - f(f"{k}.spring_below")
        model = P.model(f"{B.id} arch", "arch", colour, near_m=1500, spans=[[span, rise]], width=width,
                        deck=deck - spring, open=open_spandrel, ribs=2 if open_spandrel else 1,
                        columns=8 if open_spandrel else 6)
        a = axis.at(centre - span / 2)
        P.place(model, a[0], spring, a[1], axis.yaw(centre))
        # an open-spandrel arch's approach spans: a pair of columns at each bent, from the ground to the deck
        n = facts.n(f"{k}.approach_spans") if f"{k}.approach_spans" in facts else 0
        if n:
            length = f(f"{k}.length")
            each = (length - span) / n
            for side in (-1, 1):
                for j in range(n // 2):
                    s = centre + side * (span / 2 + each * (j + 1))
                    for off in (-width / 2 + 1.0, width / 2 - 1.0):
                        q = at3(axis, s, 0.0, off)
                        g = float(dem.sample(q[0], q[2]))
                        y = float(prof.y(s)) - 0.8
                        if y - g > 0.5:
                            P.block(colour, q[0], g - 1.0, q[2], axis.yaw(s), 0.9, y - g + 1.0, 0.9)
        B.towers = []
        B.figures = {"span": span, "rise": round(rise, 2), "springing": round(spring, 2), "deck": round(deck, 2),
                     "centre_s": round(centre, 2), "map_length": round(s1 - s0, 2)}
        B.views = views(axis, centre, prof.y, max(30.0, span * 1.2), along=max(25.0, span), ground=spring)
    B.build = build
    return [B]


BUILDERS = {"movable": movable, "arch": arch}
