# C05 stage 3, the San Mateo-Hayward and Dumbarton bridges: low trestles rising to their channel spans
"""Two long, low bridges across the South Bay, each a concrete causeway that climbs to a steel high-rise over its
shipping channel (``docs/research/bridges.md``, its San Mateo-Hayward and Dumbarton sections):

- the axis is the midline of the map's two directions (``bridge_kit.midline``); the channel's centre stands where
 NOAA's chart puts it (the San Mateo-Hayward Bridge's racon at mid span; the Dumbarton's two channel piers), and
 every pier is measured out from it by the published spans;
- the deck is at the published clearance over mean high water at the channel (NOAA's tide datums give mean high
 water over NAVD88, the 3D water's 0 m) plus the girders' depth (ours: not published), and falls on the published
 grade (San Mateo-Hayward 3 percent) or a straight grade to the trestles' ends (Dumbarton, derived) down to the
 trestles, 6 m over the water (ours: not published);
- the pieces: the high-rise's twin steel box girders and their concrete piers, the approaches' concrete girders on
 V-shaped bents (Dumbarton), and the trestles' pile bents at their published spans.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .bridge_kit import (CONCRETE, Axis, Bridge, Deck, Pieces, at3, bents, deck_lines, girder_run, lonlat_station,
                         midline, tower_record, views)
from .facts import Facts

# ours: what no source gives (each says where it is used)
STEEL = "#a9afb4"            # the high-rises' steel girders, a light grey
CURVE = {"smh": 240.0, "dum": 200.0}   # the vertical curve over each crest, long
CAP_1967 = 0.9               # the 1967 trestle's caps, deep
CAP_DUM = 0.8                # the Dumbarton trestles' caps, deep
APPROACH_DEPTH = 2.4         # the Dumbarton's concrete approach girders, deep


@dataclass
class Channel:
    """A causeway bridge's plan: its axis (the midline of its two directions), the channel's station from NOAA's
 chart, the deck's crest at the published clearance over mean high water plus the girders' depth."""
    bridge: Bridge
    eb: np.ndarray
    wb: np.ndarray
    s_c: float
    crest: float
    depth: float
    mhw: float


def channel(spec: dict, ways: dict, dem, facts: Facts, k: str, mhw_key: str, bid: str, name: str) -> Channel:
    f = facts.m
    lines = deck_lines(spec["decks"], ways)
    (eb, eb_seqs, _), (wb, wb_seqs, _) = lines["eastbound"], lines["westbound"]
    axis = Axis(midline(eb, wb))
    s_c = lonlat_station(axis, dem.frame, f(f"{k}.channel_lon"), f(f"{k}.channel_lat"))
    mhw, depth = f(mhw_key), f(f"{k}.girder_depth")
    B = Bridge(bid, name, axis)
    B.decks = [Deck(q, "deck", None) for q in eb_seqs + wb_seqs]   # their heights and span set by the builder
    return Channel(B, eb, wb, s_c, mhw + f(f"{k}.clearance") + depth, depth, mhw)


def pin_decks(c: Channel, y, span: tuple[float, float]) -> None:
    for d in c.bridge.decks:
        d.height, d.span = y, span


def profile_fn(s_c: float, crest: float, low: float, west: tuple[float, float], east: tuple[float, float],
               curve: float):
    """The deck's height: ``low`` (the trestles) off the climb; on it, straight grades from the points ``west``
 and ``east`` (station, height) up over the crest, rounded by a vertical curve ``curve`` m long that passes
 through ``crest`` at ``s_c`` (the published clearance's deck at the channel)."""
    # the grades meet over the crest a little higher, so the curve rounding them passes through the published
    # height at the channel: a parabola tangent to both is (g1 - g2) L / 8 under their meeting point there
    g1 = (crest - west[1]) / (s_c - west[0])
    g2 = (east[1] - crest) / (east[0] - s_c)
    pvi = crest + (g1 - g2) * curve / 8
    g1 = (pvi - west[1]) / (s_c - west[0])
    g2 = (east[1] - pvi) / (east[0] - s_c)

    def y(s):
        s = np.asarray(s, dtype=np.float64)
        out = np.where(s < s_c, pvi + g1 * (s - s_c), pvi + g2 * (s - s_c))
        m = np.abs(s - s_c) < curve / 2
        x = s[m] - (s_c - curve / 2)
        out[m] = pvi - g1 * curve / 2 + g1 * x + (g2 - g1) * x ** 2 / (2 * curve)
        return np.maximum(out, low)
    return y


def piers_out(s_c: float, half_main: float, spans: list[tuple[int, float]]) -> list[float]:
    """The piers' stations, outward from the channel's centre on both sides: the channel span's two piers, then
 each (count, span) in turn."""
    left, right = [s_c - half_main], [s_c + half_main]
    for n, L in spans:
        for _ in range(n):
            left.append(left[-1] - L)
            right.append(right[-1] + L)
    return sorted(left + right)


def column_pier(P: Pieces, axis: Axis, s: float, foot: float, under: float, width: float) -> None:
    """A San Mateo-Hayward pier: two rectangular concrete towers under the girders, joined by a spandrel beam."""
    for off in (-width / 4, width / 4):
        q = at3(axis, s, foot, off)
        P.block(CONCRETE, q[0], foot, q[2], axis.yaw(s), 3.0, under - foot, 4.0)
    c = axis.at(s)
    P.block(CONCRETE, c[0], under - 2.2, c[1], axis.yaw(s), width - 2.0, 2.2, 3.0)


def v_pier(P: Pieces, axis: Axis, s: float, foot: float, under: float, width: float, leg: float = 2.2,
           cap: float = 1.6) -> None:
    """A Dumbarton pier: two hollow concrete legs splayed in a V from the footing to a cap beam."""
    for off in (-width / 4, width / 4):
        P.beam(CONCRETE, at3(axis, s, foot, off * 0.3), at3(axis, s, under - cap, off * 1.15), leg, leg * 1.2)
    c = axis.at(s)
    P.block(CONCRETE, c[0], under - cap, c[1], axis.yaw(s), width - 1.0, cap, 2.8)


def high_rise(P: Pieces, name: str, axis: Axis, piers: list[float], top, depth: float, width: float, ground,
              pier) -> None:
    """Twin steel box girders over the piers (each under one direction), on piers of the kind ``pier`` draws."""
    g = P.model(name, "girder", STEEL, near_m=2500, top=width / 2 - 1.0, bottom=width / 2 - 4.0, depth=depth,
                parapet=0.0)
    for off in (-width / 4, width / 4):
        girder_run(P, g, axis, piers[0], piers[-1], top, off=off, step=25.0)
    for s in piers:
        c = axis.at(s)
        pier(P, axis, s, min(float(ground(c[0], c[1])), 0.0) - 1.0, float(top(s)) - depth, width)


def approach(P: Pieces, axis: Axis, piers: list[float], top, width: float, ground) -> None:
    """Concrete girders on V-shaped bents (the Dumbarton's 150 ft approach spans): one girder for the deck's width."""
    g = P.model("dum approach girder", "girder", CONCRETE, near_m=2500, top=width, bottom=width - 6.0,
                depth=APPROACH_DEPTH, parapet=0.0)
    girder_run(P, g, axis, piers[0], piers[-1], top, step=23.0)
    for s in piers:
        c = axis.at(s)
        v_pier(P, axis, s, min(float(ground(c[0], c[1])), 0.0) - 1.0, float(top(s)) - APPROACH_DEPTH, width,
               leg=1.6, cap=1.2)


def san_mateo(spec: dict, ways: dict, dem, facts: Facts) -> list[Bridge]:
    f = facts.m
    c = channel(spec, ways, dem, facts, "smh", "tide.mhw_smh", "san-mateo", "San Mateo-Hayward Bridge")
    B, axis, s_c = c.bridge, c.bridge.axis, c.s_c
    low = f("smh.trestle_deck")
    rise = (c.crest - low) / f("smh.grade")
    y = profile_fn(s_c, c.crest, low, (s_c - rise, low), (s_c + rise, low), CURVE["smh"])
    ortho_half = f("smh.main_span") / 2 + f("smh.anchor_span") + f("smh.side_spans") * f("smh.side_span")
    outer_n = (f("smh.spans") - 3 - 2 * f("smh.side_spans")) / 2           # the spans left each side: 10
    outer = (f("smh.highrise_length") / 2 - ortho_half) / outer_n          # evened out over them (derived)
    piers = piers_out(s_c, f("smh.main_span") / 2, [(1, f("smh.anchor_span")),
                                                     (int(f("smh.side_spans")), f("smh.side_span")),
                                                     (int(round(outer_n)), outer)])
    west_end = piers[0] - f("smh.west_approach")
    pin_decks(c, y, (west_end - 50.0, axis.length + 50.0))

    def build(B: Bridge, P: Pieces, dem) -> None:
        width = f("smh.deck_width")
        high_rise(P, "smh girder", axis, piers, y, c.depth, width, dem.sample, column_pier)
        # the west approach's four concrete spans
        for s in np.linspace(west_end, piers[0], 5)[:-1]:
            p = axis.at(s)
            P.block(CONCRETE, p[0], -1.0, p[1], axis.yaw(s), width - 2.0, float(y(s)), 2.5)
        # the trestles east of the high-rise: the 1967 one (eastbound) and the 2002 one (westbound), each under its
        # own line, at its published spans and piles
        for ax, key, cap in ((Axis(c.eb), "1967", CAP_1967), (Axis(c.wb), "2002", f("smh.trestle_depth_2002"))):
            s0 = float(ax.project(*axis.at(piers[-1]))[0])
            if s0 >= ax.length:
                continue
            ytop = lambda s, ax=ax: float(y(axis.project(*ax.at(s)))[0])
            bents(P, ax, s0 + 15.0, ax.length - 15.0, f(f"smh.trestle_span_{key}"), ytop, dem.sample, 0.0,
                  f(f"smh.trestle_width_{key}") - 1.0, int(f(f"smh.trestle_piles_{key}")), f(f"smh.pile_d_{key}"),
                  cap, CONCRETE)
        B.towers = [tower_record(f"pier {i + 1}", "pier", axis, s, y(s) - c.depth) for i, s in enumerate(piers)]
        B.figures = {"channel_s": round(s_c, 2), "crest": round(c.crest, 2), "underside": round(c.crest - c.depth, 2),
                     "mhw": c.mhw, "piers": [round(p, 2) for p in piers], "west_end": round(west_end, 2)}
        B.views = views(axis, s_c, y, 900.0, along=600.0, off=6.5)
    B.build = build
    return [B]


def dumbarton(spec: dict, ways: dict, dem, facts: Facts) -> list[Bridge]:
    f = facts.m
    c = channel(spec, ways, dem, facts, "dum", "tide.mhw_dum", "dumbarton", "Dumbarton Bridge")
    B, axis, s_c = c.bridge, c.bridge.axis, c.s_c
    west_end = s_c - f("dum.channel_from_west")
    east_end = west_end + f("dum.length")
    low = f("dum.trestle_deck")
    trestle = f("dum.trestle_spans") * f("dum.trestle_span")
    y = profile_fn(s_c, c.crest, low, (west_end + trestle, low), (east_end - trestle, low), CURVE["dum"])
    # the main crossing's spans each side of the channel span, and the approaches' counts, from the published lengths
    mids = round((f("dum.main_length") - f("dum.channel_span") - 2 * f("dum.next_span") - 2 * f("dum.end_span"))
                 / (2 * f("dum.mid_span")))
    main = piers_out(s_c, f("dum.channel_span") / 2, [(1, f("dum.next_span")), (mids, f("dum.mid_span")),
                                                       (1, f("dum.end_span"))])
    span = f("dum.approach_span")
    n_west = round((f("dum.west_approach") - trestle - f("dum.west_short")) / span)
    n_east = round((f("dum.east_approach") - trestle - f("dum.east_short")) / span)
    west_app = [main[0] - k * span for k in range(n_west, -1, -1)]
    east_app = [main[-1] + k * span for k in range(0, n_east + 1)]
    pin_decks(c, y, (west_end - 30.0, east_end + 30.0))

    def build(B: Bridge, P: Pieces, dem) -> None:
        width = f("dum.deck_width")
        high_rise(P, "dum girder", axis, main, y, c.depth, width, dem.sample, v_pier)
        approach(P, axis, west_app, y, width, dem.sample)
        approach(P, axis, east_app, y, width, dem.sample)
        for a, b in ((west_end, west_end + trestle), (east_end - trestle, east_end)):
            bents(P, axis, a, b, f("dum.trestle_span"), y, dem.sample, 0.0, width - 1.0, facts.n("dum.trestle_piles"),
                  f("dum.pile_d"), CAP_DUM, CONCRETE)
        B.towers = [tower_record(f"pier {i + 16}", "pier", axis, s, y(s) - c.depth) for i, s in enumerate(main)]
        B.figures = {"channel_s": round(s_c, 2), "crest": round(c.crest, 2), "underside": round(c.crest - c.depth, 2),
                     "mhw": c.mhw, "piers": [round(p, 2) for p in main], "west_end": round(west_end, 2),
                     "east_end": round(east_end, 2)}
        B.views = views(axis, s_c, y, 600.0, along=500.0, off=6.0)
    B.build = build
    return [B]


BUILDERS = {"san_mateo": san_mateo, "dumbarton": dumbarton}
