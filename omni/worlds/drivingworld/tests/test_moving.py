# offline tests of the Bay Area's moving life (C06): the road network against the frozen map, the laws and the published bridge figures
"""The road network is built by scripts/build_city3d.py (``--moving`` on its own) into
experiments/world/city3d/data/network/ (not in git); with nothing built here (another machine) the tests are skipped.
The moving traffic and crowd themselves are tested in the page (web/tests/, Playwright) and in Seam 2
(web/tests/seam2/, node:test).

Expected values come from independent sources, never from the network builder's code: the frozen release itself
(each road's one-way and lane tags, its OSM ``maxspeed``, the map's signals), California's Vehicle Code as the spec
states it, the published bridge figures (docs/research/bridges.md) and the
config naming each bridge's decks (config/bridges.yaml), and C05's solved deck heights (levels.json, themselves tested
against the published figures by tests/test_bridges.py).
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config  # noqa: E402

CFG = config.load()
DATA = config.path("city3d_page", CFG) / "data"
INDEX = DATA / "index.json"
RELEASE = config.path("releases", CFG) / CFG["city3d"]["release"] / "map2d_bayarea.ndjson.gz"

pytestmark = pytest.mark.skipif(not (INDEX.exists() and (DATA / "network").exists() and RELEASE.exists()),
                                reason="the road network is not built here (scripts/build_city3d.py --moving)")

# California Vehicle Code's speeds where no limit is posted (mph), as the spec's Notes give them with their sections:
# 22349(a) a freeway 65, 22352(a)(2)(B) a business or residential district 25 (the classes whose default is the
# spec's own choice, the expressways, arterials and ramps, are not checked against the law)
STATUTE_MPH = {"motorway": 65, "residential": 25, "living_street": 25, "unclassified": 25, "tertiary": 25}
FREEWAYS = {"motorway", "trunk", "motorway_link", "trunk_link"}
# the facts naming each named bridge's lanes (docs/research/bridges.md)
LANES_FACT = {"bay-bridge": "bb.w.lanes", "san-mateo": "smh.lanes", "dumbarton": "dum.lanes"}


def posted_mph(text):
    """OSM's maxspeed, read here on its own terms: "35 mph"; a bare number is km/h (OSM's default unit)."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(mph)?", str(text))
    if not m:
        return None
    return float(m.group(1)) if m.group(2) else float(m.group(1)) / 1.609344


@pytest.fixture(scope="module")
def net():
    links, nodes, zebras = {}, {}, {}
    for f in sorted((DATA / "network").glob("*.json")):
        d = json.loads(f.read_text())
        for L in d["links"]:
            links[L["index"]] = L
        for n in d["nodes"]:
            nodes[n["id"]] = n
        for z in d["zebras"]:
            zebras[z["slot"]] = z
    return {"links": links, "nodes": nodes, "zebras": zebras}


@pytest.fixture(scope="module")
def release():
    """The frozen map's roads (by their line number, the build's seq) and its signals, read straight from the release."""
    roads, signals = {}, []
    with gzip.open(RELEASE, "rt", encoding="utf-8") as f:
        f.readline()
        for seq, line in enumerate(f, 1):
            if '"kind":"street"' in line or '"kind":"roadway"' in line:
                d = json.loads(line)
                roads[seq] = d
            elif '"kind":"signal"' in line:
                signals.append(json.loads(line)["geometry"]["coordinates"][:2])
    return {"roads": roads, "signals": np.array(signals)}


def test_every_link_is_whole(net):
    for L in net["links"].values():
        assert L["lanes"] and all(q["width"] > 2.0 for q in L["lanes"]), L["index"]
        assert 0 <= L["sIn"] <= L["sStop"] <= L["sOut"] <= L["len"] + 1e-6, L["index"]
        assert len(L["y"]) == len(L["pts"]) >= 2
        # every segment of its line has a length, so a direction: a car standing on one faces along the road
        P = np.asarray(L["pts"])
        assert np.hypot(*np.diff(P, axis=0).T).min() > 0.02, L["index"]
        for m in L["moves"]:
            assert m["to"] in net["links"] and m["type"] in ("straight", "left", "right")
            assert net["links"][m["to"]]["from"] == L["to"]  # a move goes on from the junction the link ends at
        assert L["moves"] or L["exit"], L["index"]


def test_one_way_roads_are_driven_one_way(net, release):
    """No link runs against a one-way road as the map draws it: forward lanes only (with the line) or backward only."""
    checked = 0
    for L in net["links"].values():
        if len(L["seqs"]) != 1:
            continue
        p = release["roads"][L["seqs"][0]]["properties"]
        lf, lb = int(p.get("lanes_forward") or 0), int(p.get("lanes_backward") or 0)
        if not p.get("one_way") or (lf > 0) == (lb > 0):
            continue
        want = 1 if lf > 0 else -1
        C = np.asarray(release["roads"][L["seqs"][0]]["geometry"]["coordinates"])
        P = np.asarray(L["pts"])
        # where the link's first and last points lie along the map's own line (by the nearest of its segments'
        # points, so a road that loops round on itself is read in order): along it, or against it
        along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(C, axis=0).T))])

        def at(q):
            best = (np.inf, 0.0)
            for i in range(len(C) - 1):
                u = C[i + 1] - C[i]
                t = float(np.clip(((q - C[i]) @ u) / max(1e-9, u @ u), 0, 1))
                d = float(np.hypot(*(C[i] + u * t - q)))
                if d < best[0] - 1e-6:
                    best = (d, along[i] + t * float(np.hypot(*u)))
            return best[1]
        # each step along the link, read along the map's line (a link that wraps round a loop's start skips that jump)
        # eight points along it, from a tenth of the way to nine tenths
        cum = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
        Q = [np.array([np.interp(f * cum[-1], cum, P[:, 0]), np.interp(f * cum[-1], cum, P[:, 1])]) for f in np.linspace(0.1, 0.9, 8)]
        s_at = [at(q) for q in Q]
        closed = float(np.hypot(*(C[0] - C[-1]))) < 1.0
        steps = [b - a for a, b in zip(s_at, s_at[1:]) if not closed or abs(b - a) < along[-1] / 2]
        assert sum(steps) * want > 0, (L["index"], p.get("name"), p.get("osm_id"))
        checked += 1
    assert checked > 20000


def test_the_named_freeways_are_driven(net, release):
    """Every freeway the C03 spec names (config bayarea.freeways) is in the network, both ways, for kilometres."""
    by_ref = defaultdict(lambda: defaultdict(float))
    for L in net["links"].values():
        for seq in L["seqs"]:
            p = release["roads"][seq]["properties"]
            for ref in str(p.get("ref") or "").split(";"):
                by_ref[ref.strip()][p.get("heading")] += L["len"] / len(L["seqs"])
    for ref in CFG["bayarea"]["freeways"]:
        km = sum(by_ref[ref].values()) / 1000
        assert km > 5, (ref, km)  # (I-238, the shortest, is about 3.4 km each way)
        assert sum(1 for h, m in by_ref[ref].items() if h and m > 2000) >= 2, (ref, dict(by_ref[ref]))  # both directions


def test_signals_stand_where_the_map_has_them(net, release):
    """A signalled junction stands within 25 m of one of the map's signals (2,000 of them, spread over the region,
 checked against all 7,024 of the map's)."""
    S = release["signals"]
    sig = np.array([[n["x"], n["z"]] for n in net["nodes"].values() if n["control"] == "signal"])
    assert len(sig) > 3000
    for x, z in sig[:: max(1, len(sig) // 2000)]:
        assert float(np.hypot(S[:, 0] - x, S[:, 1] - z).min()) < 25.0


def test_most_of_the_maps_signals_control_a_junction(net, release):
    S = release["signals"]
    sig = np.array([[n["x"], n["z"]] for n in net["nodes"].values() if n["control"] == "signal"])
    cell = defaultdict(list)
    for i, (x, z) in enumerate(sig):
        cell[(int(x // 50), int(z // 50))].append(i)
    near = 0
    for x, z in S:
        k = (int(x // 50), int(z // 50))
        idx = [i for dx in (-1, 0, 1) for dz in (-1, 0, 1) for i in cell.get((k[0] + dx, k[1] + dz), [])]
        if idx and float(np.hypot(sig[idx, 0] - x, sig[idx, 1] - z).min()) < 25.0:
            near += 1
    assert near / len(S) > 0.7, near / len(S)


def test_speeds_are_the_posted_limits(net, release):
    """A link's speed is its road's OSM maxspeed, read here from the release (or the Vehicle Code's where none is
 posted), so no car is meant to drive faster than the sign says."""
    posted = default = 0
    for L in net["links"].values():
        if len(L["seqs"]) != 1:
            continue
        p = release["roads"][L["seqs"][0]]["properties"]
        # a ramp's advisory speed is its sign, where tagged; else the posted limit
        v = posted_mph(p["maxspeed_advisory"]) if p.get("osm_highway") in ("motorway_link", "trunk_link") and p.get("maxspeed_advisory") else None
        if v is None and p.get("maxspeed"):
            v = posted_mph(p["maxspeed"])
        if v is not None:
            assert abs(L["mph"] - v) < 0.06, (L["index"], p.get("maxspeed"), L["mph"])
            posted += 1
        elif p.get("osm_highway") in STATUTE_MPH:
            assert L["mph"] == STATUTE_MPH[p["osm_highway"]], (L["index"], p.get("osm_highway"), L["mph"])
            default += 1
    assert posted > 40000 and default > 80000
    # a freeway at 65 mph and a city street at 25 mph are both in it
    assert {65.0, 25.0} <= {L["mph"] for L in net["links"].values()}


def deck_links(net, release):
    """The links on each named bridge's decks (config/bridges.yaml: OSM way ids), by bridge and deck role."""
    spec = yaml.safe_load((ROOT / "config" / "bridges.yaml").read_text())["bridges"]
    seq_of = defaultdict(list)
    for seq, d in release["roads"].items():
        seq_of[d["properties"].get("osm_id")].append(seq)
    out = defaultdict(list)
    by_seq = defaultdict(list)
    for L in net["links"].values():
        for s in L["seqs"]:
            by_seq[s].append(L)
    for b in spec:
        decks = {}
        for part in ("west", "tunnel", "transition", "east", "decks"):
            for role, ways in (b.get(part) or {}).items():
                decks.setdefault(f"{part}:{role}", []).extend(ways)
        for role, ways in decks.items():
            for w in ways:
                for s in seq_of[w]:
                    out[(b["id"], role)].extend(by_seq[s])
    return out


def test_the_bridges_carry_their_published_lanes(net, release):
    from city3d import facts
    F = facts.load()
    decks = deck_links(net, release)
    for (bridge, role), links in decks.items():
        if bridge not in LANES_FACT:
            continue
        assert links, (bridge, role)
        for L in links:
            assert len(L["lanes"]) == F.n(LANES_FACT[bridge]), (bridge, role, len(L["lanes"]))


def test_the_bay_bridge_upper_deck_goes_west_and_the_lower_east(net, release):
    """Westbound to San Francisco on the upper deck, eastbound on the lower (docs/research/bridges.md); San
 Francisco is west (x smaller)."""
    decks = deck_links(net, release)
    for role, sign in (("west:upper", -1), ("tunnel:upper", -1), ("west:lower", 1), ("tunnel:lower", 1)):
        links = decks[("bay-bridge", role)]
        assert links, role
        for L in links:
            assert (L["pts"][-1][0] - L["pts"][0][0]) * sign > 0, (role, L["index"])


def test_deck_links_ride_the_solved_decks(net, release):
    """The links on the bridges' decks stand at the level solver's deck heights (levels.json, C05: the published
 figures), and the Bay Bridge's upper deck over its lower by the published separation (26 ft) or near it."""
    from city3d import facts
    F = facts.load()
    levels = json.loads((DATA / "levels.json").read_text())
    decks = deck_links(net, release)
    checked = 0
    for (bridge, role), links in decks.items():
        for L in links:
            for s in L["seqs"]:
                lv = levels.get(str(s))
                if not lv or not lv["bridge"]:
                    continue
                X, Y = np.asarray(lv["xz"]), np.asarray(lv["y"])
                for (x, z), y in zip(L["pts"], L["y"]):
                    d = np.hypot(X[:, 0] - x, X[:, 1] - z)
                    j = int(d.argmin())
                    # (a deck's own points, not its two ends, where it meets the next road at that one's height)
                    if d[j] < 0.05 and 0 < j < len(X) - 1:
                        assert abs(y - Y[j]) < 0.05, (bridge, role, y, Y[j])
                        checked += 1
    assert checked > 500
    # and the decks over the channels at least as high as the published clearance over mean high water (the roads
    # stand over the girders' underside the clearance is measured to)
    for key, role, mhw, clearance in (("san-mateo", "decks:eastbound", "tide.mhw_smh", "smh.clearance"),
                                      ("san-mateo", "decks:westbound", "tide.mhw_smh", "smh.clearance"),
                                      ("dumbarton", "decks:eastbound", "tide.mhw_dum", "dum.clearance"),
                                      ("dumbarton", "decks:westbound", "tide.mhw_dum", "dum.clearance"),
                                      ("bay-bridge", "west:lower", "tide.mhw_sf", "bb.w.clear_w4")):
        top = max(y for L in decks[(key, role)] for y in L["y"])
        assert top >= F.m(mhw) + F.m(clearance), (key, role, top, F.m(mhw) + F.m(clearance))
    up = [p + [y] for L in decks[("bay-bridge", "west:upper")] for p, y in zip(L["pts"], L["y"])]
    lo = np.array([p + [y] for L in decks[("bay-bridge", "west:lower")] for p, y in zip(L["pts"], L["y"])])
    gaps = []
    for x, z, y in up:
        d = np.hypot(lo[:, 0] - x, lo[:, 1] - z)
        j = int(d.argmin())
        if d[j] < 3.0 and y > 30:
            gaps.append(y - lo[j, 2])
    assert len(gaps) > 50
    assert abs(float(np.median(gaps)) - F.m("bb.w.deck_gap")) < 1.0, float(np.median(gaps))


def test_ramps_give_way_at_freeway_merges(net, release):
    """Where a ramp joins a freeway with no signal, the freeway goes on and the ramp gives way: the road that goes on
 is, by its class in the release, a freeway or highway, and no ramp of the release goes on past one."""
    links = net["links"]
    cls = lambda L: release["roads"][L["seqs"][0]]["properties"].get("osm_highway")  # noqa: E731
    merges = [n for n in net["nodes"].values() if n["control"] == "merge"]
    assert len(merges) > 500
    for n in merges[:: max(1, len(merges) // 300)]:
        ins = [links[i] for g in n["groups"] for i in g["links"]]
        assert any(L.get("priority") for L in ins) and any(L.get("giveWay") for L in ins)
        through = [cls(L) for L in ins if L.get("priority")]
        assert any(c in ("motorway", "trunk") for c in through), (n["id"], through)
        for L in ins:
            if L.get("priority") and cls(L) in ("motorway_link", "trunk_link"):
                assert not any(cls(Q) in ("motorway", "trunk") for Q in ins if Q.get("giveWay")), n["id"]


def test_links_have_at_most_eight_lanes_and_freeways_no_zebras(net, release):
    """No link has more lanes than the traffic engine keeps lists for (8); no freeway, highway, ramp or bridge (by its
 class and its bridge tag in the release) holds a zebra: people cross the streets at the ground."""
    for L in net["links"].values():
        assert len(L["lanes"]) <= 8, L["index"]
        props = [release["roads"][s]["properties"] for s in L["seqs"]]
        if any(p.get("osm_highway") in FREEWAYS or p.get("bridge") for p in props):
            assert L["cwIn"] == 0 and L["cwOut"] == 0, (L["index"], L["name"])


def test_zebras_are_as_wide_as_the_road_they_cross(net, release):
    """A zebra's width (what the walk signal's clearance is timed for) spans the road it crosses: at least the lanes
 the map gives that street at 2.2 m each (a narrow lane, less what a crossing drawn inside the kerbs leaves out) and
 4 m at least, never the depth of its stripes (3 m)."""
    widths = []
    for L in net["links"].values():
        for slot in (L["cwIn"], L["cwOut"]):
            z = net["zebras"].get(slot)
            if not slot or not z or z.get("across") != L["road"]:
                continue
            p = release["roads"][L["seqs"][0]]["properties"]
            lanes = int(p.get("lanes") or 1)
            widths.append((z["width"], max(4.0, 2.2 * lanes)))
    # (a few cross only part of a road: a piece over a median, an alley's narrow crossing)
    short = [w for w, need in widths if w < need]
    assert len(widths) > 1500 and len(short) < 0.01 * len(widths), (len(short), len(widths))
    assert float(np.median([w for w, _ in widths])) > 8.0


def test_every_turn_keeps_its_level(net):
    """Through a junction a car goes on at the height it arrived at (the level solver's heights at the two links'
 ends): no junction joins a flyover to the street under it. The one exception is C04's: where the solver raised a
 road (a bridge's end, a lifted ramp) and the street joined to it is not one it solved, the two meet with a step,
 drawn so by the tiles too (the spec's Notes); never two roads both on the ground, and few."""
    links = net["links"]
    solved = lambda L, end: L.get("dy") is not None and (L["dy"][end] is None or L["dy"][end] > 0.5)  # noqa: E731
    jumps = [(L, links[m["to"]], abs(L["y"][-1] - links[m["to"]]["y"][0])) for L in links.values() for m in L["moves"]]
    steps = [(L["index"], T["index"], round(d, 1)) for L, T, d in jumps if d > 4.5]
    ground = [s for (L, T, d), s in zip([j for j in jumps if j[2] > 4.5], steps) if not (solved(L, -1) or solved(T, 0))]
    assert len(jumps) > 300000
    assert not ground, ground[:10]
    # (C11: the streets joined to every solved road's end solved too, src/city3d/levels.py joined: 130 steps over 4.5 m
    # before, 17 after (measured, the build of C11's review fixes), the worst two pieces of John Daly Boulevard in Daly
    # City: bound to the measured count, so it can only come down)
    assert len(steps) <= 17, len(steps)


