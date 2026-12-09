# C08, the knots' build passes tested on the built road network and walk graphs: the V offsets, the corners cut into junctions, the blind crossings, the pavement lines off the vehicles' ground
"""C08, pytest. Measured on what the build wrote (the road network's blocks,
``data/network/``, and the downtowns' walk graphs, ``data/walknet/``), from each link's own points and lanes, never
from the passes' own figures. Skipped where the network is not built on this machine.
"""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CFG = yaml.safe_load((ROOT / "config/world.yaml").read_text())
PAGE = ROOT / (os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or CFG["paths"]["city3d_page"])
DATA = PAGE / "data"
BUILT = (DATA / "network").is_dir()
DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]|\\s--\\s")
pytestmark = pytest.mark.skipif(not BUILT, reason="the road network is not built here")


@pytest.fixture(scope="module")
def links() -> dict:
    out = {}
    for f in sorted((DATA / "network").glob("*.json")):
        for L in json.loads(f.read_text())["links"]:
            out.setdefault(L["index"], L)
    return out


def along(P, t, from_end=False):
    """The point and unit heading t metres along a polyline from its start (or back from its end, heading back)."""
    Q = P[::-1] if from_end else P
    s = 0.0
    for i in range(1, len(Q)):
        d = math.dist(Q[i - 1], Q[i])
        if s + d >= t or i == len(Q) - 1:
            u = min(1.0, (t - s) / (d or 1e-9))
            h = np.subtract(Q[i], Q[i - 1]) / (d or 1e-9)
            return np.array(Q[i - 1]) + (np.array(Q[i]) - np.array(Q[i - 1])) * u, h
        s += d


def shift(q, t):
    """A taper's offset t metres from its end, as the page reads it (web/src/real/roadnet.js shiftAt)."""
    if not q or t >= q[1] + q[2]:
        return 0.0
    if t <= q[1]:
        return q[0]
    w = 1 - (t - q[1]) / q[2]
    return q[0] * w * w * (3 - 2 * w)


def lane_at(L, t, lat, from_end):
    """A lane's point t metres from the link's end (or start), its taper included, right of its travel."""
    p, h = along(L["pts"], t, from_end)
    if from_end:
        h = -h  # (its way of travel)
    a = L["len"] - t if from_end else t  # (metres from its start)
    lat += shift(L.get("shiftStart"), a) + shift(L.get("shiftEnd"), L["len"] - a)
    return p + np.array([-h[1], h[0]]) * lat


def test_the_alemany_v_s_slip_roads_keep_their_lanes_apart(links):
    # US 101's San Bruno Avenue slip roads (issue 01's knot 1): L141989 comes in and L169032 goes out of node 76728 in
    # a narrow V; every metre of their first 12 m from the node, their lanes' centres a car's width and more apart
    A, B = links[141989], links[169032]
    assert A["to"] == B["from"]
    for t in np.arange(1.0, 12.01, 1.0):
        pa = lane_at(A, float(t), A["lanes"][0]["lat"], True)
        pb = lane_at(B, float(t), B["lanes"][0]["lat"], False)
        assert math.dist(pa, pb) > 2.3, f"{t} m from the V: {math.dist(pa, pb):.2f} m apart"
    # (without the offsets, as C07's network drew them, they met within a body's width there)
    pa0, _ = along(A["pts"], 3.0, True)
    pb0, _ = along(B["pts"], 3.0, False)
    assert math.dist(pa0, pb0) < 2.3


def test_no_link_of_several_lanes_turns_sharply_on_itself(links):
    # where a street of two or more lanes turned a corner at one of its own points, its lanes side by side swung into
    # each other: the build cut it into two links meeting at a junction; none is left but within a junction's reach of
    # its ends (where the turn is the junction's)
    bad = []
    for L in links.values():
        if len(L["lanes"]) < 2 or L.get("bridge") or L.get("tunnel"):
            continue
        P, s = L["pts"], [0.0]
        for i in range(1, len(P)):
            s.append(s[-1] + math.dist(P[i - 1], P[i]))
        for k in range(1, len(P) - 1):
            if s[k] < L["sIn"] + 12 or s[k] > L["sStop"] - 12:
                continue
            a, _ = along(P, max(0.0, s[k] - 5.0))
            c, _ = along(P, min(s[-1], s[k] + 5.0))
            u, w = np.subtract(P[k], a), np.subtract(c, P[k])
            if np.hypot(*u) > 1 and np.hypot(*w) > 1 and float(u @ w) / (np.hypot(*u) * np.hypot(*w)) < math.cos(math.radians(40)):
                bad.append((L["index"], L["name"], round(s[k], 1)))
    assert not bad, bad[:5]
    # Stockton Street at Market Street: its piece round the corner is two links now, the first turning into the second
    first = links[275]
    assert len(first["moves"]) == 1 and links[first["moves"][0]["to"]]["name"] == "STOCKTON ST"


def test_roads_crossing_with_no_junction_give_way_one_to_the_other(links):
    # I-980 (the John B. Williams Freeway) lies at the ground's level across 11th to 18th Streets in Oakland (C04's
    # level gap): every crossing is written on both links, the street giving way
    n, seen = 0, 0
    for L in links.values():
        for s, other, so, gives in L.get("cross", []):
            O = links[other]
            back = [c for c in O.get("cross", []) if c[1] == L["index"] and abs(c[0] - so) < 0.5]
            assert back and back[0][3] == 1 - gives, (L["index"], other)
            n += 1
            if "John B. Williams" in (O["name"] or "") and gives:
                seen += 1
    assert n > 100 and seen >= 6


def test_pavement_lines_keep_off_the_lanes(links):
    # the downtowns' walk graphs: no pavement point within a vehicle's half width and 0.5 m of any lane's line near it
    walk = json.loads((DATA / "index.json").read_text())["walknet"]
    for town in walk["downtowns"]:
        g = json.loads((DATA / walk["dir"] / town["file"]).read_text())
        pts = np.array([p for e in g["edges"] if e["kind"] == "pave" for p in e["pts"]])
        # (a sample of the town's lanes: the links whose ends lie within its box)
        x0, z0, x1, z1 = town["box"]
        near = [L for L in links.values() if x0 <= L["pts"][-1][0] <= x1 and z0 <= L["pts"][-1][1] <= z1][::25]
        worst = math.inf
        for L in near:
            for q in L["lanes"]:
                for t in np.arange(2.0, L["len"] - 2.0, 3.0):  # (along the lane itself: at its ends the junction's)
                    c = lane_at(L, float(t), q["lat"], False)
                    d = np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1])
                    worst = min(worst, float(d.min()))
        assert worst > 2.3 / 2 + 0.5 - 0.15, f"{town['id']}: a pavement point {worst:.2f} m from a lane's line"


