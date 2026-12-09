# C05 stage 2, the San Francisco-Oakland Bay Bridge built to its published figures
"""The Bay Bridge in four parts (``config/bridges.yaml`` names their decks' OSM ways; ``docs/research/bridges.md``
their figures, under "The San Francisco-Oakland Bay Bridge" and after):

- **the west spans** (``bay-bridge-west``): two suspension bridges end to end. Their axis is the midline of the map's
 two decks (OSM draws them 3.4 m apart; in life one is over the other, so both are laid on it). The centre
 anchorage W4 stands where NOAA's chart puts it; W3, W2 and W1, W5, W6 and the Yerba Buena anchorage by the
 published spans from W4's faces, the San Francisco anchorage 865 ft behind W1. The lower roadway is MHW plus the
 Coast Pilot's clearance plus the roadway's height over the steel (derived at W4) at each charted point, straight
 grades between; the upper roadway 26 ft over it. The pieces: the four towers (battered legs, their struts and X
 panels, saddles and ornaments), their piers, W4 with its cable housings, the anchorages, the two cables on their
 published sag (the side spans' from the same tension), a suspender at every 30 ft panel point, and the stiffening
 trusses round the two decks;
- **the Yerba Buena tunnel** (``bay-bridge-tunnel``): its two decks, the lower on the map's line through the hill,
 the upper 26 ft over it, and its portals at the published width, height and arch;
- **the transition structure** (``bay-bridge-transition``): its two decks from the east span's W2 to the tunnel's
 two decks (the map has the eastbound one on the ground; in life the structure carries both), concrete boxes on
 single columns at straight grades between the published heights (derived);
- **the east span** (``bay-bridge-east``): the self-anchored suspension span from W2 to E2, its tower T1 where NOAA's
 chart puts it and W2 and E2 by the published spans; its one cable over the tower, anchored at E2 and looped round
 W2, its suspenders every 10 m out to the decks' edges 72 m apart (none on the main span's last 35 m), its twin
 white boxes and crossbeams; and the skyway's twin concrete girders on 14 evened spans to the Oakland touchdown,
 haunched from 5.5 m at mid span to 9 m at the piers. The deck is at the Coast Pilot's clearances over its spans
 plus the girders' depth, down the skyway's published 2 percent.

The heights are NAVD88 (the 3D water's 0 m): the 1930s elevations over MLLW and the clearances over MHW are turned
with NOAA's datums for San Francisco (``tide.*``). Sizes no source gives are named below and marked ours.
"""
from __future__ import annotations

import math

import numpy as np

from .bridge_kit import (CONCRETE, Axis, Bridge, Deck, Pieces, Profile, at3, cable_points, cable_run, deck_lines,
                         extend, girder_run, ground_of, lonlat_station, midline, side_sag, suspenders, tower_record,
                         truss_run, views)
from .facts import Facts

# ours: sizes no source gives (each says where it is used)
CHORD_UNDER_DECK = 1.0     # the west spans' top chord under the upper roadway
SADDLE = 1.8               # a 1936 tower's saddle
PORTAL_OVER_DECK = 7.0     # a 1936 tower's portal strut over the upper roadway
BOTTOM_STRUT = 3.0         # its bottom strut over the base plate
LEG_TAPER = 0.55           # its legs' size at the top over their size at the base
BENT_SADDLE = 8.0          # W1's and the Yerba Buena cable bent's saddles over the upper roadway
SAS_FOOT = 2.0             # the east span's tower foot (its pile cap's top) over the water
SAS_LEG, SAS_LEG_TOP, SAS_LINK_FIRST, SAS_LINK_EVERY = 5.0, 2.6, 30.0, 18.0   # its legs and shear links
SAS_BOX_BOTTOM, SKYWAY_BOTTOM = 17.0, 14.0   # the boxes' and the skyway girders' bottoms (their tops published)
SAS_CABLE_SPREAD = 18.0    # the east cable's legs apart from the axis at W2 and E2 (its plan is not published)
SAS_SUSPENDER = 0.14       # an east span suspender rope as drawn
ROPE_APART = 0.8           # a cable band's two ropes apart along the bridge
TRANSITION_EVERY = 50.0    # the transition structure's columns apart
TRANSITION_BOX = {"top": 18.0, "bottom": 11.0, "depth": 3.5}   # its concrete box


def bay_bridge(spec: dict, ways: dict, dem, facts: Facts) -> list[Bridge]:
    west = west_spans(spec, ways, dem, facts)
    tunnel = yerba_buena_tunnel(spec, ways, dem, facts, west)
    east = east_span(spec, ways, dem, facts)
    transition = transition_structure(spec, ways, dem, facts, east, tunnel)
    return [west, tunnel, transition, east]


# ---- the west spans --------------------------------------------------------------------------------------------------
def west_profile(f, s: dict) -> tuple[Profile, float]:
    """The lower roadway's profile at the charted points (MHW + the clearance + the roadway over the steel), and the
 anchorages' (their upper roadway less the decks' gap); the gap."""
    mhw, los, gap = f("tide.mhw_sf"), f("bb.w.lower_over_steel"), f("bb.w.deck_gap")
    at = lambda c: mhw + f(c) + los
    pts = [(s["sfa"], f("bb.w.upper_sf") - gap), (s["w2"], at("bb.w.clear_w2")),
           ((s["w2"] + s["w3"]) / 2, at("bb.w.clear_mid_w2w3")), (s["w3"], at("bb.w.clear_w3")),
           ((s["w3"] + s["w4"]) / 2, at("bb.w.clear_mid_w3w4")), (s["w4"], at("bb.w.clear_w4")),
           ((s["w4"] + s["w5"]) / 2, at("bb.w.clear_mid_w4w5")), (s["w5"], at("bb.w.clear_w5")),
           ((s["w5"] + s["w6"]) / 2, at("bb.w.clear_mid_w5w6")), (s["w6"], at("bb.w.clear_w6")),
           (s["f"], f("bb.w.upper_ybi") - gap)]
    return Profile(pts), gap


def west_stations(axis: Axis, frame, f) -> dict:
    """W4 from NOAA's chart; the rest by the published spans from W4's faces."""
    s4 = lonlat_station(axis, frame, f("bb.w.w4_lon"), f("bb.w.w4_lat"))
    half, side, main = f("bb.w.w4_length") / 2, f("bb.w.side_span"), f("bb.w.main_span")
    s = {"w4": s4, "w3": s4 - half - side, "w5": s4 + half + side}
    s["w2"], s["w6"] = s["w3"] - main, s["w5"] + main
    s["w1"], s["f"] = s["w2"] - side, s["w6"] + side
    s["sfa"] = s["w1"] - f("bb.w.sf_setback")
    return s


def west_spans(spec: dict, ways: dict, dem, facts: Facts) -> Bridge:
    f = facts.m
    lines = deck_lines(spec["west"], ways)
    (up, up_seqs, _), (lo, lo_seqs, _) = lines["upper"], lines["lower"]
    axis = Axis(extend(midline(lo, up), 80.0, 80.0))
    s = west_stations(axis, dem.frame, f)
    lower, gap = west_profile(f, s)
    upper = lambda q: lower.y(q) + gap
    B = Bridge("bay-bridge-west", "Bay Bridge, the west spans", axis)
    span = (s["sfa"], s["f"])
    width = f("bb.w.upper_width")
    # from the San Francisco anchorage to W2 the published grade is a floor: over Rincon Hill and the Embarcadero the
    # solver may lift the decks to clear what they cross (C04's clearance); the Coast Pilot's points from W2 on hold
    soft = (s["sfa"] - 1.0, s["w2"] - 1.0)
    B.decks += [Deck(q, "upper", upper, width=width, span=span, snap=True, floor=soft) for q in up_seqs]
    B.decks += [Deck(q, "lower", lower.y, width=width, span=span, snap=True, floor=soft) for q in lo_seqs]
    B.figures = {"stations": {k: round(v, 2) for k, v in s.items()}, "deck_gap": gap,
                 "lower": [[round(p, 2), round(y, 2)] for p, y in lower.points]}

    def build(B: Bridge, P: Pieces, dem) -> None:
        truss_top = lambda q: upper(q) - CHORD_UNDER_DECK
        B.towers = west_towers(P, axis, s, f, facts.colour("bb.w.colour"), truss_top, upper)
        B.towers += west_anchorages(P, axis, s, f, dem, lower, upper)
        B.figures["suspenders"], B.figures["side_sag"] = west_cables(P, axis, s, f, facts.colour("bb.w.colour"),
                                                                    B.towers, truss_top)
        B.figures["truss_panels"] = west_trusses(P, axis, s, f, facts.colour("bb.w.colour"), dem, truss_top)
        B.views = views(axis, s["w3"] + 120.0, upper, 700.0, along=500.0)
    B.build = build
    return B


def west_towers(P: Pieces, axis: Axis, s: dict, f, steel: str, truss_top, upper) -> list[dict]:
    """The four towers on their piers, to their published heights, legs leaning in, struts and X panels."""
    base, depth = f("bb.w.base_plate"), f("bb.w.truss_depth")
    out = []
    for key, outer in (("w2", True), ("w3", False), ("w5", False), ("w6", True)):
        q = s[key]
        saddle_top = f("bb.w.saddle_outer" if outer else "bb.w.saddle_inner")
        top = f("bb.w.top_outer" if outer else "bb.w.top_inner")
        H = saddle_top - base - SADDLE
        deck_strut = float(truss_top(q)) - depth - base - 1.5
        portal = float(upper(q)) + PORTAL_OVER_DECK - base
        below = np.linspace(BOTTOM_STRUT, deck_strut, int(f("bb.w.panels_below")) + 1).tolist()
        above = np.linspace(portal, H - 2.5, int(f("bb.w.panels_above")) + 1).tolist()
        name = P.model(f"bay bridge tower {key}", "suspension_tower", steel, near_m=6000, height=H,
                       gap_base=f("bb.w.leg_gap_base"), gap_top=f("bb.w.leg_gap_top"), leg=f("bb.w.leg_across"),
                       leg_along=f("bb.w.leg_along"), leg_top=f("bb.w.leg_across") * LEG_TAPER,
                       leg_top_along=f("bb.w.leg_along") * LEG_TAPER, struts=[BOTTOM_STRUT, deck_strut, H - 2.5],
                       panel_groups=[below, above], saddle=SADDLE, crown=top - base)
        c = axis.at(q)
        P.place(name, c[0], base, c[1], axis.yaw(q))
        # its pier (ours: the sources give the caissons, not the pier's top outline)
        P.block(CONCRETE, c[0], -10.0, c[1], axis.yaw(q), f("bb.w.leg_gap_base") + f("bb.w.leg_across") + 8,
                base + 10.0, f("bb.w.leg_along") + 10)
        out.append(tower_record(key.upper(), "tower", axis, q, top, base=base, saddle=round(saddle_top, 2)))
    return out


def west_anchorages(P: Pieces, axis: Axis, s: dict, f, dem, lower, upper) -> list[dict]:
    """W4 (its concrete under the decks, its cable housings outside the trusses to its top), the San Francisco
 anchorage on Rincon Hill, and the saddles' bents at W1 and on Yerba Buena Island."""
    yaw4 = axis.yaw(s["w4"])
    w4w, w4l, w4top = f("bb.w.w4_width"), f("bb.w.w4_length"), f("bb.w.w4_top")
    c4 = axis.at(s["w4"])
    body = float(lower.y(s["w4"])) - 3.5
    P.block(CONCRETE, c4[0], -10.0, c4[1], yaw4, w4w, body + 10.0, w4l)
    for off in (-1, 1):
        q = at3(axis, s["w4"], 0.0, off * (w4w / 2 - 1.5))
        P.block(CONCRETE, q[0], body, q[2], yaw4, 3.0, w4top - body, w4l)
    out = [tower_record("W4", "centre anchorage", axis, s["w4"], w4top, base=-10.0)]
    ca = axis.at(s["sfa"])
    g = float(dem.sample(ca[0], ca[1]))
    a_top = g + f("bb.w.sf_anchorage_height")
    P.block(CONCRETE, ca[0], g - 2.0, ca[1], axis.yaw(s["sfa"]), f("bb.w.sf_anchorage_width"), a_top - g + 2.0,
            f("bb.w.sf_anchorage_length"))
    for key, tid in (("w1", "W1"), ("f", "Yerba Buena anchorage")):
        top_y = float(upper(s[key])) + BENT_SADDLE
        c = axis.at(s[key])
        gg = max(float(dem.sample(c[0], c[1])), 0.0) - 2.0 if key == "f" else -10.0
        for off in (-1, 1):
            q = at3(axis, s[key], 0.0, off * f("bb.w.truss_width") / 2)
            P.block(CONCRETE, q[0], gg, q[2], axis.yaw(s[key]), 4.0, top_y - gg, 6.0)
        out.append(tower_record(tid, "cable bent", axis, s[key], top_y))
    out.append(tower_record("San Francisco anchorage", "anchorage", axis, s["sfa"], a_top))
    return out


def west_cables(P: Pieces, axis: Axis, s: dict, f, steel: str, towers: list[dict], truss_top) -> tuple[int, float]:
    """Each bridge's two cables on their published sag (the side spans' from the same tension), from the San
 Francisco anchorage over W1, the towers and W4 to the Yerba Buena bent and into the island's anchorage tunnels;
 a suspender at every panel point of the suspended spans. Returns the suspenders' count and the side spans' sag."""
    main, side, sag = f("bb.w.main_span"), f("bb.w.side_span"), f("bb.w.sag")
    sag_s = side_sag(sag, main, side)
    so, si = f("bb.w.saddle_outer"), f("bb.w.saddle_inner")
    half = f("bb.w.w4_length") / 2
    anchor_w4 = f("bb.w.w4_top") - 2.0
    top = {t["id"]: t["top"] for t in towers}
    a_top, saddle_w1, saddle_f = top["San Francisco anchorage"] - 3.0, top["W1"], top["Yerba Buena anchorage"]
    tun, slope = f("bb.w.ybi_tunnels"), math.radians(f("bb.w.ybi_slope"))
    runs = [(s["sfa"], a_top, s["w1"], saddle_w1, 0.0, False),
            (s["w1"], saddle_w1, s["w2"], so, sag_s, True),
            (s["w2"], so, s["w3"], si, sag, True),
            (s["w3"], si, s["w4"] - half, anchor_w4, sag_s, True),
            (s["w4"] + half, anchor_w4, s["w5"], si, sag_s, True),
            (s["w5"], si, s["w6"], so, sag, True),
            (s["w6"], so, s["f"], saddle_f, sag_s, True),
            (s["f"], saddle_f, s["f"] + tun * math.cos(slope), saddle_f - tun * math.sin(slope), 0.0, False)]
    cable = P.model("bay bridge west cable", "cable", steel, near_m=5000)
    rod = P.model("bay bridge west suspender", "rod", steel, near_m=900)
    n = 0
    for off in (-f("bb.w.cable_spacing") / 2, f("bb.w.cable_spacing") / 2):
        for a, ya, b, yb, sg, hung in runs:
            pts, ss = cable_points(axis, a, ya, b, yb, sg, off, n=40 if sg > 20 else 16)
            cable_run(P, cable, pts, f("bb.w.cable_d"))
            if hung:
                n += suspenders(P, rod, axis, pts, ss, off, truss_top, f("bb.w.suspender_spacing"), a, b,
                                f("bb.w.suspender_drawn"))
    return n, round(sag_s, 2)


def west_trusses(P: Pieces, axis: Axis, s: dict, f, steel: str, dem, truss_top) -> int:
    """The stiffening trusses round the two decks: from the San Francisco anchorage to W4's face and on from its
 other face to the Yerba Buena anchorage, on steel bents A and B between the anchorage and W1."""
    depth, tw = f("bb.w.truss_depth"), f("bb.w.truss_width")
    half = f("bb.w.w4_length") / 2
    tr = P.model("bay bridge west truss", "truss", steel, near_m=1400, width=tw, depth=depth, chord=0.9)
    panels = 0
    for a, b in ((s["sfa"] + f("bb.w.sf_anchorage_length") / 2, s["w4"] - half), (s["w4"] + half, s["f"])):
        panels += truss_run(P, tr, axis, a, b, f("bb.w.truss_panel"), truss_top)
    for t in (1 / 3, 2 / 3):
        q = s["sfa"] + (s["w1"] - s["sfa"]) * t
        c = axis.at(q)
        gg = float(dem.sample(c[0], c[1]))
        P.block(steel, c[0], gg - 1.0, c[1], axis.yaw(q), tw + 2.0, float(truss_top(q)) - depth - gg + 1.0, 3.0)
    return panels


# ---- the Yerba Buena tunnel ----------------------------------------------------------------------------------------
def yerba_buena_tunnel(spec: dict, ways: dict, dem, facts: Facts, west: Bridge) -> Bridge:
    """The tunnel's two decks and portals; ``west`` the west spans, whose upper deck its deck view looks from."""
    f = facts.m
    lines = deck_lines(spec["tunnel"], ways)
    (up, up_seqs, _), (lo, lo_seqs, lo_feats) = lines["upper"], lines["lower"]
    axis = Axis(midline(lo, up))
    # the lower deck on the map's own line through the hill (its heights at the portals, straight between)
    elev = np.concatenate([np.asarray(ft["properties"]["elev_m"], dtype=float) for ft in lo_feats])
    pts = np.concatenate([np.asarray(ft["geometry"]["coordinates"], dtype=float) for ft in lo_feats])
    s_pts = axis.project(pts[:, 0], pts[:, 1])
    order = np.argsort(s_pts)
    lower = lambda q: np.interp(q, s_pts[order], elev[order])
    gap = f("bb.w.deck_gap")
    upper = lambda q: lower(q) + gap
    B = Bridge("bay-bridge-tunnel", "Bay Bridge, the Yerba Buena Island tunnel", axis)
    span = (-5.0, axis.length + 5.0)
    B.decks += [Deck(q, "lower", lower, span=span, snap=True) for q in lo_seqs]
    B.decks += [Deck(q, "upper", upper, span=span, snap=True) for q in up_seqs]
    B.figures = {"length_axis": round(axis.length, 2), "deck_gap": gap}

    def build(B: Bridge, P: Pieces, dem) -> None:
        W, Hh, walls, rise = f("ybi.tunnel_width"), f("ybi.tunnel_height"), f("ybi.tunnel_walls"), f("ybi.tunnel_rise")
        # each portal: the bore's outline, its two side walls to the arch's springing and the arch over them (its
        # haunches and its crown, the published rise over the walls)
        for q in (0.0, axis.length):
            y0 = float(lower(q)) - 1.0
            yaw = axis.yaw(q)
            for off in (-1, 1):
                p = at3(axis, q, 0.0, off * (W / 2 - 1.5))
                P.block(CONCRETE, p[0], y0, p[2], yaw, 3.0, walls + rise * 0.5, 3.0)
                h = at3(axis, q, 0.0, off * (W / 2 - 4.5))
                P.block(CONCRETE, h[0], y0 + walls + rise * 0.35, h[2], yaw, 4.0, Hh - walls - rise * 0.35, 3.0)
            c = axis.at(q)
            P.block(CONCRETE, c[0], y0 + Hh - 1.4, c[1], yaw, W - 10.0, 1.4, 3.0)
        # from the side: over the island's west end, out from the portal and to its side, looking down at it
        portal = axis.at(0.0)
        h0, n0 = axis.heading(0.0), axis.side(0.0)
        y0 = float(upper(0.0))
        B.views = views(axis, 0.0, upper, 160.0, along=160.0)
        eye = portal - h0 * 250.0 + n0 * 120.0
        B.views["side"] = [[round(float(eye[0]), 2), round(y0 + 50.0, 2), round(float(eye[1]), 2)],
                           [round(float(portal[0]), 2), round(y0, 2), round(float(portal[1]), 2)]]
        # the deck view: from the west spans' upper deck at the Yerba Buena anchorage, looking into the west portal
        eye = west.axis.at(west.figures["stations"]["f"] - 40.0)
        tgt = axis.at(10.0)
        B.views["deck"] = [[round(float(eye[0]), 2), 0.0, round(float(eye[1]), 2)],
                           [round(float(tgt[0]), 2), 0.0, round(float(tgt[1]), 2)]]
    B.build = build
    return B


# ---- the east span ------------------------------------------------------------------------------------------------
def east_profile(f, st: dict) -> Profile:
    """The deck's top on the east span: the main span's clearance plus the boxes' depth over the span (flat to W2,
 ours), the skyway's first two spans' clearances plus its girders' depth at mid span, then its 2 percent down to
 the touchdown."""
    mhw = f("tide.mhw_sf")
    y_sas = mhw + f("bb.e.clear_main") + f("bb.e.box_depth")
    y_hi = mhw + f("bb.s.clear_hi") + f("bb.s.depth_mid")
    y_ij = mhw + f("bb.s.clear_ij") + f("bb.s.depth_mid")
    p_hi = st["e2"] + st["sky_span"] / 2
    p_ij = st["e2"] + st["sky_span"] * 1.5
    end = st["sky_end"]
    return Profile([(st["w2"], y_sas), (st["t1"] + f("bb.e.main_span") / 2, y_sas), (p_hi, y_hi), (p_ij, y_ij),
                    (end, y_ij - f("bb.s.grade") * (end - p_ij))])


def east_stations(axis: Axis, frame, f) -> dict:
    t1 = lonlat_station(axis, frame, f("bb.e.t1_lon"), f("bb.e.t1_lat"))
    st = {"t1": t1, "w2": t1 - f("bb.e.back_span"), "e2": t1 + f("bb.e.main_span")}
    st["hinge"] = st["e2"] + f("bb.e.cantilever")
    st["sky_end"] = st["hinge"] + f("bb.s.length")
    st["sky_span"] = (st["sky_end"] - st["e2"]) / f("bb.s.spans")   # the 14 spans evened from E2 (derived)
    return st


def east_span(spec: dict, ways: dict, dem, facts: Facts) -> Bridge:
    f = facts.m
    lines = deck_lines(spec["east"], ways)
    (eb, eb_seqs, _), (wb, wb_seqs, _) = lines["eastbound"], lines["westbound"]
    axis = Axis(extend(midline(eb, wb), 40.0, 40.0))
    st = east_stations(axis, dem.frame, f)
    prof = east_profile(f, st)
    B = Bridge("bay-bridge-east", "Bay Bridge, the east span", axis)
    span = (st["w2"], st["sky_end"])
    # past span I-J the skyway's 2 percent is a floor: the touchdown's roads can lift it over what they cross
    soft = (st["e2"] + st["sky_span"] * 2.0, st["sky_end"])
    B.decks += [Deck(q, "eastbound", prof.y, span=span, floor=soft) for q in eb_seqs]
    B.decks += [Deck(q, "westbound", prof.y, span=span, floor=soft) for q in wb_seqs]
    B.figures["stations"] = {k: round(v, 2) for k, v in st.items()}
    B.figures["deck_w2"] = round(float(prof.y(st["w2"])), 2)

    def build(B: Bridge, P: Pieces, dem) -> None:
        white, grey = facts.colour("bb.e.colour"), facts.colour("bb.s.colour")
        decks = [Axis(eb), Axis(wb)]
        B.towers = [sas_tower(P, axis, st, f, white)]
        piers = [st["e2"] + k * st["sky_span"] for k in range(1, int(f("bb.s.spans")) + 1)]
        east_decks(P, axis, decks, st, piers, prof.y, f, white, grey)
        B.figures["crossbeams"] = crossbeams(P, axis, decks, st, prof.y, f, white)
        B.figures["suspender_bands"], B.figures["sag_back"] = sas_cable(P, axis, st, prof.y, f, white)
        B.towers += [tower_record(k.upper(), "pier", axis, st[k], prof.y(st[k])) for k in ("w2", "e2")]
        B.towers += [tower_record(f"skyway pier {i + 1}", "pier", axis, q, prof.y(q)) for i, q in enumerate(piers)]
        B.figures["deck_sas"] = round(float(prof.y(st["t1"] + f("bb.e.main_span") / 2)), 2)
        B.views = views(axis, st["t1"] + 60.0, prof.y, 650.0, along=220.0, off=20.0)
    B.build = build
    return B


def sas_tower(P: Pieces, axis: Axis, st: dict, f, white: str) -> dict:
    """The tower: its foot on its pile cap, its top at the published height."""
    H = f("bb.e.tower_height") - SAS_FOOT
    tower = P.model("bay bridge sas tower", "sas_tower", white, near_m=8000, height=H,
                    across=f("bb.e.tower_across"), along=f("bb.e.tower_along"), leg=SAS_LEG, leg_top=SAS_LEG_TOP,
                    links=[float(v) for v in np.arange(SAS_LINK_FIRST, H - 8.0, SAS_LINK_EVERY)], saddle=6.0)
    c = axis.at(st["t1"])
    P.place(tower, c[0], SAS_FOOT, c[1], axis.yaw(st["t1"]))
    P.block(CONCRETE, c[0], -6.0, c[1], axis.yaw(st["t1"]), 26.0, 6.0 + SAS_FOOT, 22.0)   # its pile cap (ours)
    return tower_record("T1", "tower", axis, st["t1"], SAS_FOOT + H, base=SAS_FOOT, saddle=f("bb.e.saddle_top"))


def east_decks(P: Pieces, axis: Axis, decks: list[Axis], st: dict, piers: list[float], y, f, white: str,
               grey: str) -> None:
    """Each deck's white box from W2 to the hinge, then the skyway's girder haunched from its mid span depth to its
 piers' depth, a pier under each girder at each skyway pier, and the bents at W2 and E2."""
    box = P.model("bay bridge sas box", "girder", white, near_m=3000, top=f("bb.e.deck_box"), bottom=SAS_BOX_BOTTOM,
                  depth=f("bb.e.box_depth"))
    sky = P.model("bay bridge skyway girder", "girder", grey, near_m=3000, top=f("bb.s.width"), bottom=SKYWAY_BOTTOM,
                  depth=1.0, parapet=0.0)
    mid, pier_d = f("bb.s.depth_mid"), f("bb.s.depth_pier")
    supports = [st["e2"]] + piers
    for ln in decks:
        on = lambda q, ln=ln: float(ln.project(*axis.at(q))[0])
        top = lambda q, ln=ln: float(y(axis.project(*ln.at(q)))[0])
        girder_run(P, box, ln, on(st["w2"]), on(st["hinge"]), top, step=15.0)
        sp = [st["hinge"]] + piers
        for a, b in zip(sp[:-1], sp[1:]):
            for u0, u1 in zip(np.linspace(a, b, 9)[:-1], np.linspace(a, b, 9)[1:]):
                m = (u0 + u1) / 2
                j = int(np.searchsorted(supports, m))
                lo_, hi_ = supports[max(0, j - 1)], supports[min(len(supports) - 1, j)]
                t = (m - lo_) / max(1e-6, hi_ - lo_)
                d = mid + (pier_d - mid) * (2 * abs(t - 0.5)) ** 2
                pa, pb = ln.at(on(u0)), ln.at(on(u1))
                P.stretch(sky, (pa[0], top(on(u0)), pa[1]), (pb[0], top(on(u1)), pb[1]), 1.0, d)
        for q in piers:
            p = ln.at(on(q))
            P.block(grey, p[0], -3.0, p[1], ln.yaw(on(q)), 9.0, top(on(q)) - pier_d + 3.0, 5.0)   # ours: its size
        for q in (st["w2"], st["e2"]):
            p = ln.at(on(q))
            P.block(CONCRETE, p[0], -5.0, p[1], ln.yaw(on(q)), f("bb.e.deck_box") + 1.0,
                    top(on(q)) - f("bb.e.box_depth") + 5.0, 7.0)


def crossbeams(P: Pieces, axis: Axis, decks: list[Axis], st: dict, y, f, white: str) -> int:
    """The crossbeams between the boxes at their published spacing, width and depth, clear of the tower."""
    cross = P.model("bay bridge sas crossbeam", "beam", white, near_m=2000)
    n = 0
    every = f("bb.e.crossbeam_spacing")
    for q in np.arange(st["w2"] + every / 2, st["e2"], every):
        if abs(q - st["t1"]) < 14.0:
            continue
        a, b = (ln.at(float(ln.project(*axis.at(q))[0])) for ln in decks)
        yy = float(y(q)) - f("bb.e.box_depth") / 2 - 0.3
        P.stretch(cross, (a[0], yy, a[1]), (b[0], yy, b[1]), f("bb.e.crossbeam_width"), f("bb.e.box_depth"))
        n += 1
    return n


def sas_cable(P: Pieces, axis: Axis, st: dict, y, f, white: str) -> tuple[int, float]:
    """The one cable: two legs over the tower, anchored at E2's deck and looped round W2 under it; a cable band at
 each published spacing on each leg, its two ropes out to the decks' outer edge (none on the main span's last
 stretch). Returns the bands' count and the back span's sag."""
    t1, w2, e2 = st["t1"], st["w2"], st["e2"]
    apex, sag = f("bb.e.saddle_top"), f("bb.e.sag")
    sag_b = side_sag(sag, f("bb.e.main_span"), f("bb.e.back_span"))
    y_end, y_loop = float(y(e2)) - 1.0, float(y(w2)) - 4.0
    cab = P.model("bay bridge sas cable", "cable", white, near_m=5000)
    hang = P.model("bay bridge sas suspender", "cable", white, near_m=1200)
    out = f("bb.e.suspender_across") / 2
    every = f("bb.e.suspender_spacing")
    bands = 0
    for sgn in (-1, 1):
        for a, ya, b, yb, sg in ((w2, y_loop, t1, apex, sag_b), (t1, apex, e2, y_end, sag)):
            pts, ss = cable_points(axis, a, ya, b, yb, sg, 0.0, n=36)
            lat = sgn * (SAS_CABLE_SPREAD * np.abs(ss - t1) / max(1e-6, abs(b - a)) + 0.8)
            side = axis.side(ss)
            pts[:, 0] += side[:, 0] * lat
            pts[:, 2] += side[:, 1] * lat
            cable_run(P, cab, pts, f("bb.e.cable_d"))
            for q in np.arange(w2 + every, e2 - f("bb.e.no_suspenders") + 1e-6, every):
                if not a < q < b or abs(q - t1) < 6.0:
                    continue
                # a band's two ropes, side by side along the bridge
                for dq in (-ROPE_APART / 2, ROPE_APART / 2):
                    top_p = np.array([np.interp(q + dq, ss, pts[:, i]) for i in range(3)])
                    P.stretch(hang, top_p, at3(axis, q + dq, float(y(q + dq)) - 0.3, sgn * out), SAS_SUSPENDER,
                              SAS_SUSPENDER)
                bands += 1
    # the loop under W2's deck, from one leg to the other
    a_, b_ = at3(axis, w2, y_loop, -SAS_CABLE_SPREAD - 0.8), at3(axis, w2, y_loop, SAS_CABLE_SPREAD + 0.8)
    P.stretch(cab, a_, b_, f("bb.e.cable_d"), f("bb.e.cable_d"))
    return bands, round(sag_b, 2)


# ---- the transition structure on Yerba Buena Island --------------------------------------------------------------
def transition_structure(spec: dict, ways: dict, dem, facts: Facts, east: Bridge, tunnel: Bridge) -> Bridge:
    """The two decks from the east span's W2 to the tunnel's two decks, each on a straight grade between the two
 published heights (derived): the westbound from W2's deck up to the tunnel's upper deck, the eastbound from the
 tunnel's lower deck down to W2's (its ways run on into the east span's own eastbound deck, which takes over at
 W2). Concrete boxes on single columns (ours: their spans are not published)."""
    lines = deck_lines(spec["transition"], ways)
    w2 = east.axis.at(east.figures["stations"]["w2"])
    portal = tunnel.axis.at(tunnel.axis.length)
    y_w2 = east.figures["deck_w2"]
    parts = []
    for role, tun_role in (("westbound", "upper"), ("eastbound", "lower")):
        line, seqs, _ = lines[role]
        ax = Axis(line)
        s_w2 = float(ax.project(w2[0], w2[1])[0])
        s_portal = float(ax.project(portal[0], portal[1])[0])
        tun = next(d for d in tunnel.decks if d.role == tun_role).height
        y_portal = float(np.asarray(tun(np.array([tunnel.axis.length])))[0])
        a, b = sorted((s_w2, s_portal))
        ya, yb = (y_w2, y_portal) if s_w2 < s_portal else (y_portal, y_w2)
        parts.append((role, ax, seqs, a, b, (lambda q, a=a, b=b, ya=ya, yb=yb: np.interp(q, [a, b], [ya, yb])),
                      y_portal))
    B = Bridge("bay-bridge-transition", "Bay Bridge, the Yerba Buena Island transition structure", parts[0][1])
    for role, ax, seqs, a, b, y, _ in parts:
        B.decks += [Deck(q, role, y, span=(a - 1.0, b + 1.0), axis=ax) for q in seqs]
    B.figures = {role: {"length": round(b - a, 2), "w2": y_w2, "portal": round(yp, 2)}
                 for role, _, _, a, b, _, yp in parts}

    def build(B: Bridge, P: Pieces, dem) -> None:
        box = P.model("bay bridge transition box", "girder", CONCRETE, near_m=2500, **TRANSITION_BOX)
        for role, ax, seqs, a, b, y, _ in parts:
            girder_run(P, box, ax, a, b, y, step=12.0)
            for q in np.arange(a + TRANSITION_EVERY / 2, b - 10.0, TRANSITION_EVERY):
                c = ax.at(q)
                g = float(dem.sample(c[0], c[1]))
                under = float(y(q)) - TRANSITION_BOX["depth"]
                if under - g > 2.0:
                    P.block(CONCRETE, c[0], g - 1.0, c[1], ax.yaw(q), 4.0, under - g + 1.0, 4.0)
        role, ax, _, a, b, y, _ = parts[0]
        B.views = views(ax, (a + b) / 2, y, 300.0, along=250.0)
    B.build = build
    return B


BUILDERS = {"bay_bridge": bay_bridge}
