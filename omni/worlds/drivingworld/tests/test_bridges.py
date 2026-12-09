# offline tests of the real bridges (C05): their published figures, and the build against them
"""The expected values are the published figures of ``docs/research/bridges.md`` (each with its source), read with
``city3d.facts``; the measured ones are the 3D build's own output (``data/bridges.json``, ``data/levels.json``,
``data/life.json`` under ``paths.city3d_page``, built by scripts/build_city3d.py; skipped where nothing is built).
The places are measured on the frozen map's own road lines (the release), never the build's axes."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config  # noqa: E402
from city3d import facts as F  # noqa: E402

CFG = config.load()
DATA = config.path("city3d_page", CFG) / "data"
DOC = ROOT / "docs" / "research" / "bridges.md"
FACTS = F.load()
BRIDGES_CFG = {b["id"]: b for b in yaml.safe_load((ROOT / "config" / "bridges.yaml").read_text())["bridges"]}


def _way(bridge: str, *path: str) -> str:
    """The first OSM way of a deck in config/bridges.yaml (the bridge's spec, then its part and role)."""
    node = BRIDGES_CFG[bridge]
    for k in path:
        node = node[k]
    return node[0]


# ---- stage 1: the facts -------------------------------------------------------------------------------------------
def test_every_figure_has_its_value_unit_and_source():
    """Each figure has its value, its unit where it is a number the build uses, and a source with a link: on its row,
 or by the short name the doc's "Sources by short name" table links; or it is ours, derived or not found."""
    text = DOC.read_text(encoding="utf-8")
    table = text[text.index("## Sources by short name"):text.index("## What could not be confirmed")]
    short = [r.split("|")[1].strip() for r in table.splitlines() if r.startswith("| ") and "http" in r]
    assert len(FACTS.rows) > 150 and len(short) > 20
    for key, f in FACTS.rows.items():
        assert f.figure and f.value, key
        assert f.source, f"{key}: no source"
        if f.use and re.fullmatch(r"-?[0-9.]+", f.use.replace(",", "")) and "ours" not in f.note:
            assert f.unit, f"{key}: no unit"
        linked = "http" in f.source or f.source.startswith(("none found", "derived", "`")) or \
            any(f.source.startswith(n) for n in short)
        assert linked, f"{key}: its source ({f.source}) has no link"


def test_figures_used_by_the_build_are_numbers_counts_or_colours():
    for key in ("bb.w.main_span", "bb.w.side_span", "bb.e.main_span", "bb.e.back_span", "bb.s.length", "smh.clearance",
                "dum.clearance", "tide.mhw_sf"):
        assert FACTS.m(key) > 0, key
    assert FACTS.n("bb.w.towers") == 4
    assert FACTS.colour("bb.e.colour").startswith("#")


def test_every_figure_in_feet_or_inches_is_turned_into_metres_right():
    """Each figure published in feet or inches: its value used is its value in metres (the 1930s elevations over
 low water turned to NAVD88 with San Francisco's datums, 0.018 m)."""
    n = 0
    for key, f in FACTS.rows.items():
        if f.unit not in ("ft", "in") or "ours" in f.note:
            continue
        try:
            v, use = float(f.value.replace(",", "")), float(f.use.replace(",", ""))
        except ValueError:
            continue  # a range, a sum or an approximate figure, its note says how it is used
        want = v * (0.3048 if f.unit == "ft" else 0.0254)
        assert abs(use - want) < max(0.05, 0.002 * want), (key, use, want)
        n += 1
    assert n > 60
    assert abs(FACTS.m("bb.e.main_span") - 385) < 0.01 and abs(FACTS.m("bb.e.tower_height") - 160) < 0.01


def test_no_google_apple_or_street_view_sources():
    links = re.findall(r"https?://[^\s)|]+", DOC.read_text(encoding="utf-8").lower())
    assert len(links) > 40
    for link in links:
        assert not re.search(r"google\.|goo\.gl|apple\.com|streetview", link), link


def test_every_source_is_credited():
    credits = (ROOT / "CREDITS.md").read_text(encoding="utf-8")
    for who in ("NOAA", "National Park Service", "FHWA", "Coast Guard", "Caltrans", "MTC", "Wikipedia"):
        assert who in credits, who




# ---- the build: shared helpers -------------------------------------------------------------------------------------
built = pytest.mark.skipif(not (DATA / "bridges.json").exists(), reason="the 3D city is not built here")


def _bridges() -> dict:
    return json.loads((DATA / "bridges.json").read_text())


def _named(bid: str) -> dict:
    b = next((b for b in _bridges()["named"] if b["id"] == bid), None)
    if b is None:
        pytest.skip(f"{bid} not built yet")
    return b


def _tower(b: dict, tid: str) -> dict:
    return next(t for t in b["towers"] if t["id"] == tid)


def _xz(t: dict):
    import numpy as np
    return np.array([t["x"], t["z"]])


def _dist(a: dict, b: dict) -> float:
    import numpy as np
    return float(np.hypot(*(_xz(a) - _xz(b))))


def _plan(lon: float, lat: float):
    from pyproj import Transformer
    ref = json.loads((ROOT / "tests" / "data" / "frame_reference.json").read_text())
    e, n = Transformer.from_crs("EPSG:4326", ref["proj"], always_xy=True).transform(lon, lat)
    return float(e), -float(n)


_RELEASE: dict = {}


def _release_ways(*ids: str) -> dict:
    """The frozen release's own features for some OSM ways (seq, coordinates, heights), read once."""
    import gzip
    if not _RELEASE:
        path = config.path("releases", CFG) / CFG["city3d"]["release"] / "map2d_bayarea.ndjson.gz"
        with gzip.open(path, "rt") as f:
            f.readline()
            for seq, line in enumerate(f, 1):
                if '"osm_id":"way/' in line and ('"roadway"' in line or '"bridge":true' in line or '"tunnel":true' in line):
                    p = json.loads(line)
                    _RELEASE.setdefault(p["properties"]["osm_id"], []).append(
                        (seq, p["geometry"]["coordinates"], p["properties"].get("elev_m")))
    return {i: _RELEASE[i] for i in ids}


@pytest.fixture(scope="module")
def levels():
    import numpy as np
    raw = json.loads((DATA / "levels.json").read_text())
    return {int(k): {"xz": np.asarray(v["xz"]), "y": np.asarray(v["y"]), "base": np.asarray(v["base"])}
            for k, v in raw.items()}


def _deck_y(levels, osm: str, x: float, z: float) -> float:
    """A deck road's solved height at its vertex nearest a point (the road found by its OSM way in the release)."""
    import numpy as np
    best = None
    for seq, _, _ in _release_ways(osm)[osm]:
        L = levels[seq]
        d = np.hypot(L["xz"][:, 0] - x, L["xz"][:, 1] - z)
        j = int(d.argmin())
        if best is None or d[j] < best[0]:
            best = (float(d[j]), float(L["y"][j]))
    assert best[0] < 15.0, f"{osm} passes within 15 m of ({x:.0f}, {z:.0f})"
    return best[1]


def _off_line(osm: str, x: float, z: float) -> float:
    from shapely.geometry import LineString, Point
    return min(LineString(c).distance(Point(x, z)) for _, c, _ in _release_ways(osm)[osm])


WEST_UP, WEST_LO = _way("bay-bridge", "west", "upper"), _way("bay-bridge", "west", "lower")
TUN_UP, TUN_LO = _way("bay-bridge", "tunnel", "upper"), _way("bay-bridge", "tunnel", "lower")
EAST_EB, EAST_WB = _way("bay-bridge", "east", "eastbound"), _way("bay-bridge", "east", "westbound")


# ---- stage 2: the Bay Bridge ----------------------------------------------------------------------------------------
@built
def test_bay_bridge_west_towers_stand_at_their_published_heights():
    b = _named("bay-bridge-west")
    P = _bridges()
    for tid, outer in (("W2", True), ("W3", False), ("W5", False), ("W6", True)):
        top = FACTS.m("bb.w.top_outer" if outer else "bb.w.top_inner")
        saddle = FACTS.m("bb.w.saddle_outer" if outer else "bb.w.saddle_inner")
        t = _tower(b, tid)
        assert abs(t["top"] - top) < 1.0 and abs(t["saddle"] - saddle) < 1.0, tid
        # the drawn tower: its kit piece's foot and its params put its ornament's top at the published height
        name = f"bay bridge tower {tid.lower()}"
        m = P["models"][name]["params"]
        foot = P["placed"][name][0][1]
        assert abs(foot - FACTS.m("bb.w.base_plate")) < 0.5, tid
        assert abs(foot + m["crown"] - top) < 1.0, tid
        assert abs(foot + m["height"] + m["saddle"] - saddle) < 1.0, tid


@built
def test_bay_bridge_west_towers_and_piers_stand_where_published():
    """The spans between them as published (1 percent), each charted pier within NOAA's footprint (25 m) and on the
 map's own deck lines (within 5 m)."""
    b = _named("bay-bridge-west")
    t = {k: _tower(b, k) for k in ("W1", "W2", "W3", "W4", "W5", "W6", "Yerba Buena anchorage")}
    main, side, half = FACTS.m("bb.w.main_span"), FACTS.m("bb.w.side_span"), FACTS.m("bb.w.w4_length") / 2
    for a, c, want in (("W2", "W3", main), ("W5", "W6", main), ("W1", "W2", side), ("W6", "Yerba Buena anchorage", side),
                       ("W3", "W4", side + half), ("W4", "W5", side + half)):
        assert abs(_dist(t[a], t[c]) - want) < 0.01 * want, (a, c, _dist(t[a], t[c]), want)
    for k in ("w2", "w3", "w4", "w5", "w6"):
        x, z = _plan(FACTS.m(f"bb.w.{k}_lon"), FACTS.m(f"bb.w.{k}_lat"))
        tw = t[k.upper()]
        assert ((tw["x"] - x) ** 2 + (tw["z"] - z) ** 2) ** 0.5 < 25.0, k
        assert _off_line(WEST_UP, tw["x"], tw["z"]) < 5.0 and _off_line(WEST_LO, tw["x"], tw["z"]) < 5.0, k


@built
def test_bay_bridge_west_decks_at_their_published_heights(levels):
    """At each pier and mid span the Coast Pilot charts, the lower roadway is its clearance over mean high water plus
 the roadway's height over the steel (within 1 m), and the upper 26 ft over it."""
    b = _named("bay-bridge-west")
    t = {k: _tower(b, k) for k in ("W2", "W3", "W4", "W5", "W6")}
    mhw, los, gap = FACTS.m("tide.mhw_sf"), FACTS.m("bb.w.lower_over_steel"), FACTS.m("bb.w.deck_gap")
    mid = lambda a, c: {"x": (t[a]["x"] + t[c]["x"]) / 2, "z": (t[a]["z"] + t[c]["z"]) / 2}
    points = [(t["W2"], "w2"), (mid("W2", "W3"), "mid_w2w3"), (t["W3"], "w3"), (mid("W3", "W4"), "mid_w3w4"),
              (t["W4"], "w4"), (mid("W4", "W5"), "mid_w4w5"), (t["W5"], "w5"), (mid("W5", "W6"), "mid_w5w6"),
              (t["W6"], "w6")]
    for p, key in points:
        want = mhw + FACTS.m(f"bb.w.clear_{key}") + los
        lo = _deck_y(levels, WEST_LO, p["x"], p["z"])
        up = _deck_y(levels, WEST_UP, p["x"], p["z"])
        assert abs(lo - want) < 1.0, (key, lo, want)
        assert abs(up - (want + gap)) < 1.0, (key, up, want + gap)


@built
def test_upper_deck_above_lower_across_the_west_span_and_through_the_tunnel(levels):
    import numpy as np
    for up_id, lo_id, lo_x in ((WEST_UP, WEST_LO, (1950, 3700)), (TUN_UP, TUN_LO, (3870, 3970))):
        ups = [levels[s] for s, _, _ in _release_ways(up_id)[up_id]]
        n = 0
        for L in ups:
            for (x, z), y in zip(L["xz"], L["y"]):
                if not lo_x[0] < x < lo_x[1]:
                    continue
                lo = _deck_y(levels, lo_id, x, z)
                assert abs((y - lo) - FACTS.m("bb.w.deck_gap")) < 1.0, (up_id, x, z, y, lo)
                n += 1
        assert n > 10, up_id


@built
def test_bay_bridge_west_cables_on_their_sag_and_suspenders_at_their_spacing():
    import numpy as np
    b = _named("bay-bridge-west")
    P = _bridges()
    cab = np.asarray(P["stretched"]["bay bridge west cable"])
    w2, w3 = _xz(_tower(b, "W2")), _xz(_tower(b, "W3"))
    u = (w3 - w2) / np.linalg.norm(w3 - w2)
    mids = (cab[:, [0, 2]] + cab[:, [3, 5]]) / 2
    t = (mids - w2) @ u
    inside = (t > 0) & (t < np.linalg.norm(w3 - w2))
    low = float(np.minimum(cab[inside, 1], cab[inside, 4]).min())
    chord = (FACTS.m("bb.w.saddle_outer") + FACTS.m("bb.w.saddle_inner")) / 2
    assert abs((chord - low) - FACTS.m("bb.w.sag")) < 1.5, (chord - low)
    n = len(P["placed"]["bay bridge west suspender"])
    assert abs(n - FACTS.n("bb.w.cable_bands")) <= 0.02 * FACTS.n("bb.w.cable_bands"), n
    # every panel point: neighbouring suspenders on a cable 30 ft apart
    sus = np.asarray(P["placed"]["bay bridge west suspender"])[:, [0, 2]]
    d = np.hypot(*(sus[1:] - sus[:-1]).T)
    assert np.median(d) == pytest.approx(FACTS.m("bb.w.suspender_spacing"), rel=0.01)


@built
def test_bay_bridge_east_span_tower_spans_and_decks(levels):
    b = _named("bay-bridge-east")
    P = _bridges()
    t1, w2, e2 = (_tower(b, k) for k in ("T1", "W2", "E2"))
    assert abs(t1["top"] - FACTS.m("bb.e.tower_height")) < 1.0
    m = P["models"]["bay bridge sas tower"]["params"]
    assert abs(P["placed"]["bay bridge sas tower"][0][1] + m["height"] - FACTS.m("bb.e.tower_height")) < 1.0
    assert abs(_dist(w2, t1) - FACTS.m("bb.e.back_span")) < 0.01 * FACTS.m("bb.e.back_span")
    assert abs(_dist(t1, e2) - FACTS.m("bb.e.main_span")) < 0.01 * FACTS.m("bb.e.main_span")
    for k, t in (("t1", t1), ("e2", e2)):
        x, z = _plan(FACTS.m(f"bb.e.{k}_lon"), FACTS.m(f"bb.e.{k}_lat"))
        assert ((t["x"] - x) ** 2 + (t["z"] - z) ** 2) ** 0.5 < 25.0, k
    mhw = FACTS.m("tide.mhw_sf")
    mx, mz = (t1["x"] + e2["x"]) / 2, (t1["z"] + e2["z"]) / 2
    piers = [t for t in b["towers"] if t["id"].startswith("skyway pier")]
    p1, p2 = piers[0], piers[1]
    for osm in (EAST_EB, EAST_WB):
        # under the main span: its clearance over mean high water and the boxes' depth
        q = _plan_point_on(osm, mx, mz)
        assert abs(_deck_y(levels, osm, *q) - FACTS.m("bb.e.box_depth") - mhw - FACTS.m("bb.e.clear_main")) < 1.0
        for (a, c), key in (((e2, p1), "hi"), ((p1, p2), "ij")):
            q = _plan_point_on(osm, (a["x"] + c["x"]) / 2, (a["z"] + c["z"]) / 2)
            y = _deck_y(levels, osm, *q)
            assert abs(y - FACTS.m("bb.s.depth_mid") - mhw - FACTS.m(f"bb.s.clear_{key}")) < 1.0, (osm, key, y)
    # the skyway: from the hinge 49 m past E2 to its last pier, its published length; 14 spans
    assert len(piers) == FACTS.n("bb.s.spans")
    sky = _dist(e2, piers[-1]) - FACTS.m("bb.e.cantilever")
    assert abs(sky - FACTS.m("bb.s.length")) < 0.01 * FACTS.m("bb.s.length"), sky
    # two ropes to a band, as published: the ropes drawn against twice the bands
    ropes = len(P["stretched"]["bay bridge sas suspender"])
    assert abs(ropes - 2 * FACTS.n("bb.e.bands")) <= 0.05 * 2 * FACTS.n("bb.e.bands"), ropes


def _plan_point_on(osm: str, x: float, z: float):
    """The point of a road's own line (the release's) nearest a point."""
    from shapely.geometry import LineString, Point
    best = min((LineString(c) for _, c, _ in _release_ways(osm)[osm]), key=lambda g: g.distance(Point(x, z)))
    q = best.interpolate(best.project(Point(x, z)))
    return q.x, q.y


@built
def test_cars_on_the_bay_bridge_ride_its_decks(levels):
    """The map's still cars on the Bay Bridge's decks stand on their deck, at its published height there."""
    import numpy as np
    life = json.loads((DATA / "life.json").read_text())
    b = _named("bay-bridge-west")
    w2, w6 = _xz(_tower(b, "W2")), _xz(_tower(b, "W6"))
    u = (w6 - w2) / np.linalg.norm(w6 - w2)
    on = [c for c in life["cars"] if c.get("deck") in ("upper", "lower")
          and 0 < (np.asarray(c["at"]) - w2) @ u < np.linalg.norm(w6 - w2)]
    assert len(on) > 20
    for c in on:
        osm = WEST_UP if c["deck"] == "upper" else WEST_LO
        y = _deck_y(levels, osm, *c["at"])
        assert abs(c["y"] - y) < 0.5, c
        assert y > FACTS.m("tide.mhw_sf") + FACTS.m("bb.w.clear_w2"), c


# ---- stage 3: San Mateo-Hayward and Dumbarton -------------------------------------------------------------------
SMH_EB, SMH_WB = _way("san-mateo", "decks", "eastbound"), _way("san-mateo", "decks", "westbound")
DUM_EB, DUM_WB = BRIDGES_CFG["dumbarton"]["decks"]["eastbound"], BRIDGES_CFG["dumbarton"]["decks"]["westbound"]


def _piers(b: dict) -> list[dict]:
    return [t for t in b["towers"] if t["id"].startswith("pier")]


@built
def test_san_mateo_hayward_channel_span_at_its_clearance_and_place(levels):
    import numpy as np
    b = _named("san-mateo")
    piers = _piers(b)
    assert len(piers) - 1 == FACTS.n("smh.spans")
    d = [_dist(a, c) for a, c in zip(piers[:-1], piers[1:])]
    k = int(np.argmax(d))
    assert abs(d[k] - FACTS.m("smh.main_span")) < 0.01 * FACTS.m("smh.main_span")
    assert abs(d[k - 1] - FACTS.m("smh.anchor_span")) < 0.01 * FACTS.m("smh.anchor_span")
    assert abs(d[k + 1] - FACTS.m("smh.anchor_span")) < 0.01 * FACTS.m("smh.anchor_span")
    for j in list(range(k - 8, k - 1)) + list(range(k + 2, k + 9)):
        assert abs(d[j] - FACTS.m("smh.side_span")) < 0.01 * FACTS.m("smh.side_span"), j
    assert abs(sum(d) - FACTS.m("smh.highrise_length")) < 0.01 * FACTS.m("smh.highrise_length")
    # the channel span's middle where NOAA charts its racon (the racon hangs at mid span, between the two decks)
    mx, mz = (piers[k]["x"] + piers[k + 1]["x"]) / 2, (piers[k]["z"] + piers[k + 1]["z"]) / 2
    x, z = _plan(FACTS.m("smh.channel_lon"), FACTS.m("smh.channel_lat"))
    assert ((mx - x) ** 2 + (mz - z) ** 2) ** 0.5 < 25.0
    # the girders' underside at mid span: the published clearance over mean high water, both directions
    for osm in (SMH_EB, SMH_WB):
        y = _deck_y(levels, osm, *_plan_point_on(osm, mx, mz))
        under = y - FACTS.m("smh.girder_depth") - FACTS.m("tide.mhw_smh")
        assert abs(under - FACTS.m("smh.clearance")) < 1.0, (osm, under)
    # the climb on its published grade either side of the crest
    for sgn in (-1, 1):
        p1, p2 = piers[k + sgn * 4], piers[k + sgn * 8]
        y1 = _deck_y(levels, SMH_EB, *_plan_point_on(SMH_EB, p1["x"], p1["z"]))
        y2 = _deck_y(levels, SMH_EB, *_plan_point_on(SMH_EB, p2["x"], p2["z"]))
        assert abs((y1 - y2) / _dist(p1, p2) - FACTS.m("smh.grade")) < 0.003, (sgn, y1, y2)


@built
def test_san_mateo_hayward_trestles_at_their_spans():
    """Each trestle's bents (their piles, told apart by their published size) at its published span."""
    import numpy as np
    P = _bridges()
    rods = np.asarray([r for k, v in P["placed"].items() if P["models"][k]["type"] == "rod" for r in v])
    for key in ("1967", "2002"):
        mine = rods[np.abs(rods[:, 4] - FACTS.m(f"smh.pile_d_{key}")) < 0.005][:, [0, 2]]
        assert len(mine) > 300, key
        u = mine[-1] - mine[0]
        u /= np.linalg.norm(u)
        t = np.sort(mine @ u)
        gaps = np.diff(t)
        bents = np.r_[t[0], t[1:][gaps > 2.0]]   # a bent's piles stand across the trestle, its bents along it
        assert float(np.median(np.diff(bents))) == pytest.approx(FACTS.m(f"smh.trestle_span_{key}"), rel=0.01), key


@built
def test_dumbarton_channel_span_at_its_clearance_and_place(levels):
    b = _named("dumbarton")
    piers = _piers(b)
    d = [_dist(a, c) for a, c in zip(piers[:-1], piers[1:])]
    assert len(d) == 15
    want = [FACTS.m("dum.end_span")] + [FACTS.m("dum.mid_span")] * 5 + [FACTS.m("dum.next_span"), FACTS.m("dum.channel_span"),
            FACTS.m("dum.next_span")] + [FACTS.m("dum.mid_span")] * 5 + [FACTS.m("dum.end_span")]
    for got, w in zip(d, want):
        assert abs(got - w) < 0.01 * w, (got, w)
    assert abs(sum(d) - FACTS.m("dum.main_length")) < 0.01 * FACTS.m("dum.main_length")
    mx, mz = (piers[7]["x"] + piers[8]["x"]) / 2, (piers[7]["z"] + piers[8]["z"]) / 2
    x, z = _plan(FACTS.m("dum.channel_lon"), FACTS.m("dum.channel_lat"))
    assert ((mx - x) ** 2 + (mz - z) ** 2) ** 0.5 < 25.0
    # the girders' underside at mid span: the published clearance over mean high water, both directions (the
    # ways that cross the channel)
    for osm in (DUM_EB[0], DUM_WB[1]):
        y = _deck_y(levels, osm, *_plan_point_on(osm, mx, mz))
        under = y - FACTS.m("dum.girder_depth") - FACTS.m("tide.mhw_dum")
        assert abs(under - FACTS.m("dum.clearance")) < 1.0, (osm, under)
    # the bridge's published length, measured from the charted channel, ends where the map's road begins
    import numpy as np
    w_end = np.asarray(_release_ways(DUM_EB[0])[DUM_EB[0]][0][1][0])
    west = b["figures"]["west_end"]
    from city3d.bridge_kit import Axis
    ax = Axis(np.asarray(b["axis"]))
    assert float(np.hypot(*(ax.at(west) - w_end))) < 30.0


# ---- stage 4: the historic movable and arch bridges --------------------------------------------------------------
# each movable bridge's leaves as its sources describe it (docs/research/bridges.md, "Which bridges"): single-leaf
# (Strauss heel-trunnion, Strauss overhead-counterweight, the 1973 and 1953 bascules) or two leaves
MOVABLE = {"lefty-odoul": ("lefty", 1), "fourth-street": ("fourth", 1), "islais-creek": ("islais", 2),
           "park-street": ("park", 2), "high-street": ("high", 2), "fruitvale-avenue": ("miller", 1),
           "bay-farm-island": ("bayfarm", 1)}
MHW = {"lefty": "tide.mhw_sf", "fourth": "tide.mhw_sf", "islais": "tide.mhw_sf", "park": "tide.mhw_alameda",
       "high": "tide.mhw_alameda", "miller": "tide.mhw_alameda", "bayfarm": "tide.mhw_alameda"}
ARCHES = {"leimert": "leimert", "alvord-lake": "alvord", "crystal-springs": "crystal", "bear-creek": "bear",
          "west-union-creek": "wunion"}


def _all_levels(levels):
    import numpy as np
    xz = np.concatenate([L["xz"] for L in levels.values()])
    y = np.concatenate([L["y"] for L in levels.values()])
    return xz, y


@built
@pytest.mark.parametrize("bid", list(MOVABLE))
def test_movable_bridges_leaves_shut_at_their_published_clearance(bid, levels):
    import numpy as np
    b = _named(bid)
    key, n = MOVABLE[bid]
    P = _bridges()
    leaves = P["placed"][f"{bid} leaf"]
    assert len(leaves) == n
    m = P["models"][f"{bid} leaf"]["params"]
    if n == 1:
        assert abs(m["length"] - FACTS.m(f"{key}.leaf")) < 0.01 * FACTS.m(f"{key}.leaf")
    else:
        d = float(np.hypot(leaves[0][0] - leaves[1][0], leaves[0][2] - leaves[1][2]))
        assert abs(d - FACTS.m(f"{key}.trunnions")) < 0.01 * FACTS.m(f"{key}.trunnions")
        assert abs(2 * m["length"] - d) < 0.05, "the two leaves meet in the middle: shut"
    xz, y = _all_levels(levels)
    for x, ly, z, yaw, *_ in leaves:
        # the road at the leaf's middle (the solved roads every 10 m, either side of the axis)
        mx, mz = x + np.sin(yaw) * m["length"] / 2, z + np.cos(yaw) * m["length"] / 2
        near = np.hypot(xz[:, 0] - mx, xz[:, 1] - mz) < 10.0
        assert near.any(), bid
        assert abs(float(np.median(y[near])) - ly) < 0.3, "the leaf lies at the road: shut"
        if key == "islais":
            assert abs(ly - FACTS.m("islais.road")) < 1.0
        else:
            under = ly - FACTS.m("mv.floor") - FACTS.m(MHW[key])
            assert abs(under - FACTS.m(f"{key}.clearance")) < 1.0, (bid, under)


@built
def test_the_strauss_bridges_have_their_counterweight_above_the_road(levels):
    """Over the heel of Lefty O'Doul and Fourth Street, a counterweight over the published headroom above the
 solved road, and Lefty O'Doul's frame to its published height over it."""
    import numpy as np
    P = _bridges()
    xz, y = _all_levels(levels)
    for bid, key in (("lefty-odoul", "lefty"), ("fourth-street", "fourth")):
        trunnion = _named(bid)["towers"][0]
        near = np.hypot(xz[:, 0] - trunnion["x"], xz[:, 1] - trunnion["z"]) < 10.0
        deck = float(y[near].max())
        blocks = [r for k, v in P["placed"].items() if k.startswith("block") for r in v
                  if ((r[0] - trunnion["x"]) ** 2 + (r[2] - trunnion["z"]) ** 2) ** 0.5 < 8.0]
        assert [r for r in blocks if r[1] > deck + FACTS.m(f"{key}.headroom")], bid
        if key == "lefty":
            top = max(r[1] + r[5] for r in blocks)
            assert abs(top - (deck + FACTS.m("lefty.height"))) < 1.0


@built
@pytest.mark.parametrize("bid", list(ARCHES))
def test_arches_at_their_published_span_under_the_maps_road(bid):
    b = _named(bid)
    key = ARCHES[bid]
    P = _bridges()
    m = P["models"][f"{bid} arch"]["params"]
    span = m["spans"][0][0]
    assert abs(span - FACTS.m(f"{key}.span")) < 0.01 * FACTS.m(f"{key}.span")
    x, y, z, *_ = P["placed"][f"{bid} arch"][0]
    osm = _way(bid, "decks", "deck")
    assert _off_line(osm, x, z) < 2.0, "the arch springs from under the map's road"
    # the arch's deck on the map's road line, straight between its ends on the tiles' ground, at the arch's middle
    import numpy as np
    from shapely.geometry import LineString, Point
    sys.path.insert(0, str(ROOT / "tests"))
    from test_city3d import ground
    index = json.loads((DATA / "index.json").read_text())
    (seq, c, elev), = _release_ways(osm)[osm]
    line = LineString(c)
    mid = line.project(line.interpolate(line.project(Point(x, z)) + span / 2))
    g0, g1 = ground(index, *c[0]), ground(index, *c[-1])
    road = g0 + (g1 - g0) * mid / line.length
    assert abs(y + m["deck"] - road) < 0.3, (bid, y + m["deck"], road)
    if key == "leimert":
        # the map's bridge is as long as the published bridge, and its deck as high over the creek
        assert abs(line.length - FACTS.m("leimert.length")) < 0.02 * FACTS.m("leimert.length")
        # its deck over the creek: within 7 m of the published 117 ft (3DEP, smoothed as the tiles draw it, fills the
        # narrow creek bed in by about 6 m; the spec's notes say so)
        low = min(ground(index, *line.interpolate(t, normalized=True).coords[0]) for t in np.linspace(0.3, 0.7, 21))
        assert abs(road - low - FACTS.m("leimert.height")) < 7.0, (road, low)


# ---- every stage: the decks meet the roads they join -------------------------------------------------------------
def _deck_ways() -> list[str]:
    out = []

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list) and node and isinstance(node[0], str) and node[0].startswith("way/"):
            out.extend(node)
    for b in BRIDGES_CFG.values():
        walk({k: v for k, v in b.items() if k in ("west", "tunnel", "transition", "east", "decks")})
    return out


@built
def test_every_deck_meets_the_roads_it_joins_without_a_step_or_a_steep_ramp(levels):
    """At each end of every bridge deck the road joined to it (a solved one within a metre) is at its height within
 0.5 m, or, where none is solved, the ground is; along every deck, and wherever the solver lifted a road joined to
 one, no grade is steeper than the solver's (``city3d.max_grade``)."""
    import numpy as np
    sys.path.insert(0, str(ROOT / "tests"))
    from test_city3d import ground
    index = json.loads((DATA / "index.json").read_text())
    grade = float(CFG["city3d"]["max_grade"])
    ways = _release_ways(*_deck_ways())
    seqs = {seq for v in ways.values() for seq, _, _ in v}
    ends = {k: (L["xz"][[0, -1]], L["y"][[0, -1]]) for k, L in levels.items()}
    firsts = np.array([e[0][0] for e in ends.values()] + [e[0][1] for e in ends.values()])
    ys = np.array([e[1][0] for e in ends.values()] + [e[1][1] for e in ends.values()])
    owner = np.array(list(ends) * 2)
    joined = set()
    for seq in seqs:
        if seq not in levels:
            continue
        L = levels[seq]
        for (x, z), y in zip(L["xz"][[0, -1]], L["y"][[0, -1]]):
            d = np.hypot(firsts[:, 0] - x, firsts[:, 1] - z)
            near = (d < 1.0) & (owner != seq)
            if near.any():
                assert float(np.abs(ys[near] - y).min()) < 0.5, (seq, x, z, y, ys[near])
                joined |= set(owner[near].tolist())
            else:
                assert abs(y - ground(index, x, z)) < 0.6, (seq, x, z, y, ground(index, x, z))
    # a tunnel keeps the map's own line between its portals (C04): it may be as steep as that line, give or take the
    # easing of its ends onto the bridge's axis
    tunnels = {seq: c for v in _release_ways(TUN_UP, TUN_LO).values() for seq, c, _ in v}
    for seq in seqs | joined:
        L = levels[seq]
        ds = np.hypot(*np.diff(L["xz"], axis=0).T)
        ok = ds > 1.0
        if seq not in seqs:
            # a joined road: where the solver lifted it (elsewhere it keeps the map's own ground)
            up = L["y"] > L["base"] + 0.05
        else:
            # a deck: where it is off the ground (a drawbridge's ramp ends on the bank, whose slope is the ground's)
            up = L["y"] > np.array([ground(index, x, z) for x, z in L["xz"]]) + 0.05
        ok &= up[:-1] & up[1:]  # both ends lifted: where one meets the ground the slope is the map's own
        steep = np.abs(np.diff(L["y"]))[ok] / ds[ok]
        limit = grade + 0.005
        if seq in tunnels:
            run = float(np.hypot(*np.diff(np.asarray(tunnels[seq])[[0, -1]], axis=0)[0]))
            limit = max(limit, abs(float(L["y"][-1] - L["y"][0])) / run + 0.02)
        assert float(steep.max(initial=0.0)) < limit, (seq, float(steep.max()), limit)
