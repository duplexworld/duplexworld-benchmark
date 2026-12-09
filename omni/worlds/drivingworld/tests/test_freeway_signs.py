# the freeway overhead guide signs' tests: the rules on made-up links, the built signs on US 101, I-80 and the MacArthur Maze, and the chunk's per-task switch
"""The freeway overhead guide signs (src/city3d/freeway_signs.py builds them, web/src/real/layers/freeway_signs.js
draws them). The rules on made-up links (the gore rule as the traffic engine has it, the names as a sign prints them,
the distances); the built signs where the page is built here (skipped elsewhere): every word from OSM, the exits and
forks the highway tasks use, spacing, heights and the left entrances; and the chunk: a drive has them only when its
task says ``freeway_signs: true``, every other drive's chunk keys as before.

 $PY -m pytest tests/test_freeway_signs.py -q
"""
from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from city3d import freeway_signs as F  # noqa: E402

_page = os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or yaml.safe_load((ROOT / "config/world.yaml").read_text())["paths"]["city3d_page"]
PAGE = Path(_page) if Path(_page).is_absolute() else ROOT / _page
BUILT = PAGE / "data" / "freeway_signs.json"


def link(index, pts, lanes, turns=None, cls="motorway"):
    L = {"index": index, "pts": pts, "cls": cls, "lanes": [{"lat": 3.6 * (lanes - 1) / 2 - 3.6 * i, "width": 3.6} for i in range(lanes)]}
    if turns:
        L["turns"] = turns
    return L


# ---- the rules ------------------------------------------------------------------------------------------------------
def test_gore_lanes_as_the_traffic_engine_reads_them():
    """sim.js goreLanes: a ramp leaving to the right from a 4-lane freeway whose kerb lane is tagged for it, the freeway
 beyond 3 lanes: lane 0 serves only the ramp (EXIT ONLY); with lane 1 tagged too it serves both."""
    e = link(1, [[0, 0], [100, 0]], 4, [["right"], ["straight"], ["straight"], ["straight"]])
    ramp = link(2, [[100, 0], [140, 20]], 1, cls="motorway_link")   # (x east, z south: south of east is the right)
    thr = link(3, [[100, 0], [200, 0]], 3)
    assert F.gore_lanes(e, ramp, thr) == {"exit": [0], "only": [0], "side": "right"}
    e["turns"] = [["right"], ["right", "straight"], ["straight"], ["straight"]]
    assert F.gore_lanes(e, ramp, thr) == {"exit": [0, 1], "only": [0], "side": "right"}
    # (a ramp to the left, untagged, the freeway beyond as wide: the far lane serves it and the through way both)
    e2 = link(1, [[0, 0], [100, 0]], 4)
    left = link(4, [[100, 0], [140, -20]], 1, cls="motorway_link")
    assert F.gore_lanes(e2, left, link(3, [[100, 0], [200, 0]], 4)) == {"exit": [3], "only": [], "side": "left"}


def test_names_shields_and_distances_as_a_sign_prints_them():
    assert F.short_name("Cesar Chavez Street") == "Cesar Chavez St"
    assert F.short_name("North Beach") == "North Beach"
    assert F.short_name("Alemany Boulevard") == "Alemany Blvd"
    assert F.shield_of("I 80 East") == {"net": "I", "num": "80", "dir": "East"}
    assert F.shield_of("US 101", "North") == {"net": "US", "num": "101", "dir": "North"}
    assert F.shield_of("SR 84 W") == {"net": "CA", "num": "84", "dir": "West"}
    assert F.shield_of("Bay Bridge") is None
    assert F.split_list("Downtown;none; Oakland") == ["Downtown", "Oakland"]
    assert [F.nearest_quarter(m) for m in (805, 1609, 402, 1890)] == ["1/2", "1", "1/4", "1 1/4"]


# ---- the built signs ------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def doc():
    if not BUILT.is_file():
        pytest.skip(f"{BUILT}: the freeway signs are not built here (scripts/build_city3d.py --freeway-signs)")
    return json.loads(BUILT.read_text())


def test_every_stretch_has_its_signs(doc):
    by = {c: [q for q in doc["signs"] if q["corridor"] == c] for c in ("us101-sf", "i80-bay-bridge", "macarthur-maze")}
    assert all(len(v) >= 10 for v in by.values()), {k: len(v) for k, v in by.items()}
    for q in doc["signs"]:
        assert q["role"] in ("gore", "advance") and q["panels"]
        assert q["route"] and set(q["route"]) & {"US 101", "I 80", "I 580", "I 880"}


def test_every_word_on_a_sign_is_an_osm_tag(doc):
    """No name is made up: each line a panel prints is one of its branch's OSM names, shortened; each exit number is a
 junction's ref; where OSM has nothing the panel prints nothing (and the gap is listed)."""
    raw = {}
    for sp in doc["splits"]:
        for b in sp["branches"]:
            raw[(sp["node"], b["to_link"])] = b
    for q in doc["signs"]:
        for p in q["panels"]:
            b = raw[(q["split_node"], p["to_link"])]
            assert p["lines"] == b["lines"] and all(isinstance(t, str) and t for t in p["lines"])
            if p["lines"]:
                assert p["sources"].get("lines"), (q["id"], p)
            if p["exit"]:
                assert "ref" in p["sources"]["exit"], (q["id"], p)
    assert doc["gaps"], "the gaps are listed"


def test_the_exits_and_forks_the_highway_tasks_use(doc):
    exits = {p["exit"] for q in doc["signs"] for p in q["panels"] if p["exit"]}
    # US 101 through San Francisco, I-80 into SoMa and over the bridge, the Maze (OSM's motorway_junction refs)
    assert {"429A", "430A", "431", "432", "433C", "434A", "1B", "1C", "2", "2A", "4", "8A", "8B", "19A", "44"} <= exits, exits
    # I-80 west's exit 2A (Fifth Street) leaves on the left: its signs say LEFT and point left
    two_a = [p for q in doc["signs"] for p in q["panels"] if p["exit"] == "2A"]
    assert two_a and all(p["left"] for p in two_a) and any(p["arrow"] == "diag-left" for p in two_a)
    # the Maze: I-80 east's exit 8B to I-580 East, its lanes only for it (EXIT ONLY), and the I-580 and I-880 fork
    eight_b = [p for q in doc["signs"] for p in q["panels"] if p["exit"] == "8B"]
    assert eight_b and all(any(s["net"] == "I" and s["num"] == "580" for s in p["shields"]) and p["only"] for p in eight_b)
    # the directions are OSM's (route relations, destination:ref), never the bearing's: from the Maze I-80 to San
    # Francisco is I-80 West, from US 101 north the Bay Bridge is I-80 East
    to_sf = [s for q in doc["signs"] if q["corridor"] == "macarthur-maze" for p in q["panels"] if p["lines"] == ["San Francisco"]
             for s in p["shields"] if s["net"] == "I" and s["num"] == "80"]
    assert to_sf and all(s["dir"] == "West" for s in to_sf)
    to_bridge = [s for q in doc["signs"] if q["corridor"] == "us101-sf" for p in q["panels"] if p["lines"][:1] == ["Bay Bridge"]
                 for s in p["shields"] if s["net"] == "I" and s["num"] == "80"]
    assert to_bridge and all(s["dir"] == "East" for s in to_bridge)
    forks = [sp for sp in doc["splits"] if sp["kind"] == "fork" and sp["corridor"] == "macarthur-maze"]
    routes = [{f"{s['net']} {s['num']}" for b in sp["branches"] for s in b["shields"]} for sp in forks]
    assert any({"I 580", "I 880"} <= r for r in routes), routes


def test_advance_signs_stand_800_ft_apart_and_say_the_real_distance(doc):
    adv = [q for q in doc["signs"] if q["role"] == "advance"]
    assert len(adv) >= 30
    for q in adv:
        for p in q["panels"]:
            assert p["distance"] == f"{F.nearest_quarter(q['dist_m'])} MILE" and p["arrow"] == "down"
        for o in doc["signs"]:
            if o is q or (q["dir"][0] * o["dir"][0] + q["dir"][1] * o["dir"][1]) < 0.5:
                continue
            assert math.hypot(q["x"] - o["x"], q["z"] - o["z"]) >= F.SPACING_M - 0.1, (q["id"], o["id"])


def test_signs_hang_over_their_own_road_never_in_a_tunnel(doc):
    net = PAGE / "data" / "network"
    if not net.is_dir():
        pytest.skip("no road network built here")
    links, _ = F.read_network(net)
    for q in doc["signs"]:
        L = links[q["link"]]
        assert not L.get("tunnel")
        p = F.at(L, q["s"])
        assert abs(p["x"] - q["x"]) < 0.1 and abs(p["z"] - q["z"]) < 0.1 and abs(p["y"] - q["y"]) < 0.1  # (s kept to 0.1 m)
        assert len(q["lanes"]) == len(L["lanes"])
        for pnl in q["panels"]:
            assert all(0 <= l < len(L["lanes"]) for l in pnl["lanes"])


def test_left_entrances_are_listed_with_where_they_are(doc):
    """Task H5: the ramps that join these freeways from the left (each with its place, its freeway and what feeds it)."""
    lefts = doc["left_entrances"]
    assert isinstance(lefts, list)
    for q in lefts:
        assert q["left_of_left_edge_m"] > 0 and -123 < q["lon"] < -122 and 37 < q["lat"] < 38 and q["kind"]


# ---- the chunk: only a task that asks has them ------------------------------------------------------------------------
def test_a_drive_has_the_freeway_signs_only_when_its_task_asks(doc):
    from chunk import chunk_for, scenario_drive
    plain = chunk_for("us101-south")
    assert "freeway_signs" not in plain.keys and not plain.freeway_signs
    assert "freeway_signs" not in json.loads((Path(plain.page) / "data/index.json").read_text())
    asked = chunk_for("us101-south", drive={**scenario_drive(ROOT, "us101-south"), "freeway_signs": True})
    assert asked.freeway_signs and asked.keys["freeway_signs"] == json.loads((PAGE / "data/index.json").read_text())["freeway_signs"]["sha256"]
    assert asked.id != plain.id and asked.summary()["freeway_signs"] is True
    idx = json.loads((Path(asked.page) / "data/index.json").read_text())
    cut = json.loads((Path(asked.page) / "data" / idx["freeway_signs"]["file"]).read_text())
    v = asked.view
    assert cut["signs"] and all(v[0] <= q["x"] <= v[2] and v[1] <= q["z"] <= v[3] for q in cut["signs"])
