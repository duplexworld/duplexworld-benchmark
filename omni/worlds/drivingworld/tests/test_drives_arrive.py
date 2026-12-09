# C11 tests of the built road network: the joins' lanes, the tapers, I-280's clearance over Selby Street, the eased steps, Pine Street's wave
"""C11 : measured from the built network (experiments/world/city3d/data/network/, not in
git), never recomputed the way the build does: the lanes' lines at a junction from each link's own points and offsets,
the heights from the links' own points. With nothing built here (another machine) the tests are skipped.

 $PY -m pytest tests/test_drives_arrive.py -q
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config  # noqa: E402

CFG = config.load()
DATA = config.path("city3d_page", CFG) / "data"
pytestmark = pytest.mark.skipif(not (DATA / "network").exists(), reason="the road network is not built here")


@pytest.fixture(scope="module")
def net():
    links, nodes = {}, {}
    for f in sorted((DATA / "network").glob("*.json")):
        d = json.loads(f.read_text())
        for L in d["links"]:
            links[L["index"]] = L
        for n in d["nodes"]:
            nodes[n["id"]] = n
    if not any("join" == n.get("control") for n in nodes.values()):
        pytest.skip("the network here is older than C11 (no joins)")
    return {"links": links, "nodes": nodes}


def lane_point(L: dict, lane: int, at_end: bool) -> np.ndarray:
    """A lane's point at the link's end (or start), from its own line, its lane's offset and the build's shift there."""
    P = np.asarray(L["pts"], float)
    a, b = (P[-2], P[-1]) if at_end else (P[0], P[1])
    d = (b - a) / max(1e-9, float(np.hypot(*(b - a))))
    right = np.array([-d[1], d[0]])
    shift = (L.get("shiftEnd") or [0])[0] if at_end else (L.get("shiftStart") or [0])[0]
    return (b if at_end else a) + right * (L["lanes"][lane]["lat"] + shift)


def by_name(net, name):
    return [L for L in net["links"].values() if L["name"] == name]


def test_at_each_join_every_lane_coming_in_lands_on_its_own_lane_beyond(net):
    """At a join each incoming lane meets the lane its move's lane0 gives it, within half a lane, and no two incoming
 lanes share a lane beyond: the I-80 on-ramp from Bryant Street on L2854's left lane, the freeway's three on the right."""
    links, joins, checked = net["links"], [n["id"] for n in net["nodes"].values() if n.get("control") == "join"], 0
    ins = defaultdict(list)
    for L in links.values():
        ins[L["to"]].append(L)
    assert len(joins) > 500, len(joins)
    for node in joins:
        taken = set()
        for A in ins[node]:
            for m in A["moves"]:
                F = links[m["to"]]
                for i in range(len(A["lanes"])):
                    k = m["lane0"] + i
                    assert 0 <= k < len(F["lanes"]) and (F["index"], k) not in taken, (A["index"], F["index"], k)
                    taken.add((F["index"], k))
                    gap = float(np.hypot(*(lane_point(A, i, True) - lane_point(F, k, False))))
                    assert gap < 1.8 + 0.6, (A["index"], i, F["index"], k, round(gap, 2))
                    checked += 1
    assert checked > 1000, checked
    # (the Bay Bridge's on-ramp from Bryant Street, by its lines: the one-lane ramp joining a three-lane Route 80 on its
    # left, the four lanes beyond)
    ramp = [L for L in links.values() if L["cls"] == "motorway_link" and L.get("priority") and len(L["lanes"]) == 1
            and any(links[m["to"]]["name"] == "Route 80" and len(links[m["to"]]["lanes"]) == 4 and m.get("lane0") == 3 for m in L["moves"])]
    assert ramp, "the ramp into Route 80's left lane"


def test_every_lane_that_ends_ends_before_its_line_and_a_lane_beyond_takes_each_one_that_goes_on(net):
    links, tapers = net["links"], [L for L in net["links"].values() if L.get("taper")]
    assert len(tapers) > 2000, len(tapers)
    for E in tapers:
        t = E["taper"]
        G = links[E["moves"][0]["to"]]
        assert len(t["lanes"]) == len(E["lanes"]) - len(G["lanes"]), E["index"]
        assert E["sIn"] < t["end"] <= E["sStop"] - 24.9, (E["index"], t, E["sStop"])
        lane0 = E["moves"][0].get("lane0", 0)
        going_on = [i for i in range(len(E["lanes"])) if i not in t["lanes"]]
        assert sorted(i + lane0 for i in going_on) == list(range(len(G["lanes"]))), (E["index"], t["lanes"], lane0)


def y_at(L: dict, xz) -> float:
    P = np.asarray(L["pts"], float)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
    d = np.hypot(P[:, 0] - xz[0], P[:, 1] - xz[1])
    return float(np.interp(s[int(d.argmin())], s, L["y"]))


def test_i280s_viaduct_stands_its_clearance_over_selby_street(net):
    """Selby Street by Cesar Chavez Street under I-280 (the Southern Embarcadero Freeway): the deck over the street at
 least the clearance a 14 ft vehicle needs and a deck's depth (6 m), where C06 measured it at about 2 m."""
    selby = [L for L in by_name(net, "SELBY ST") if 760 < L["pts"][0][0] < 840 and 5530 < L["pts"][0][1] < 5620]
    deck = [L for L in by_name(net, "Southern Embarcadero Freeway") if L.get("bridge")]
    assert selby and deck
    gaps = []
    for S in selby:
        for D in deck:
            P, Q = np.asarray(S["pts"], float), np.asarray(D["pts"], float)
            d = np.hypot(P[:, None, 0] - Q[None, :, 0], P[:, None, 1] - Q[None, :, 1])
            i, j = np.unravel_index(d.argmin(), d.shape)
            if d[i, j] < 15:
                gaps.append(y_at(D, P[i]) - y_at(S, P[i]))
    assert gaps and min(gaps) > 6.0, gaps


def test_few_steps_where_a_raised_road_meets_a_street(net):
    """A move from a link's end to the next link's start: steps over 4.5 m in height, 130 before C11, 17 after (measured, the build of the review fixes)."""
    links = net["links"]
    steps = [abs(L["y"][-1] - links[m["to"]]["y"][0]) for L in links.values() for m in L["moves"] if m["to"] in links]
    big = [d for d in steps if d > 4.5]
    assert len(big) <= 17, len(big)


@pytest.mark.parametrize("cross", ["BATTERY ST", "MONTGOMERY ST", "KEARNY ST", "LARKIN ST", "FRANKLIN ST"])
def test_pine_street_is_the_major_road_where_it_meets_a_one_way_street_of_its_rank(net, cross):
    """Its green wave runs along Pine Street (src/real/signals.js: the major road's): before C11 the cross street won
 a tie by its name's order."""
    links, nodes = net["links"], net["nodes"]
    seen = 0
    for L in by_name(net, "PINE ST"):
        n = nodes[L["to"]]
        keys = [g["key"] for g in n["groups"]]
        if n["control"] == "signal" and cross in keys and math.hypot(n["x"] + 300, n["z"] + 600) < 3000:
            assert keys[0] == "PINE ST", (L["index"], keys)
            seen += 1
    assert seen, cross
