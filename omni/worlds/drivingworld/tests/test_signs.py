# the road signs' tests: names and block numbers by their rules, the built signs at Kearny and Bush, a replay's page address
"""The road signs (src/city3d/signs.py builds them, web/src/real/layers/signs.js draws them). The rules on made-up
data (names, block numbers); the built signs where the map is built here (skipped elsewhere), checked against the
prototype's table for Kearny and Bush (read off OpenStreetMap's addresses by hand); and the replay
safeguard: a record from before the signs gets a page address with the signs off and its chunk keys as before.

 $PY -m pytest tests/test_signs.py -q
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# (the built page as config/world.yaml paths.city3d_page names it, or its variable; read here, not through the
# californiaworld package, which other tests register under another root)
import os  # noqa: E402

import yaml  # noqa: E402

_page = os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or yaml.safe_load((ROOT / "config/world.yaml").read_text())["paths"]["city3d_page"]
PAGE = Path(_page) if Path(_page).is_absolute() else ROOT / _page


def _signs():
    pytest.importorskip("numpy")
    pytest.importorskip("shapely")
    from city3d import signs
    return signs


def test_names_as_the_blades_show_them():
    S = _signs()
    assert S.display_name("Kearny Street") == "KEARNY ST"
    assert S.display_name("KEARNY ST") == "KEARNY ST"
    assert S.display_name("Chain of Lakes Drive West") == "CHAIN OF LAKES DR W"
    assert S.display_name("Martin Luther King Junior Way") == "MARTIN LUTHER KING JR WAY"
    assert S.display_name("El Camino Real") == "EL CAMINO REAL"
    assert S.street_key("North State Drive") == S.street_key("N STATE DR")
    assert S.house_number("2720;2740") == 2720 and S.house_number("12A") == 12 and S.house_number("A") is None


def test_a_block_number_is_the_hundred_nearest_the_junction_and_never_a_guess():
    np = pytest.importorskip("numpy")
    S = _signs()
    street = [(0.0, 0.0), (0.0, -150.0)]  # (from the junction north, 150 m)
    addr = np.array([[12.0, -20.0, 301], [-14.0, -35.0, 318], [10.0, -60.0, 345], [9.0, -110.0, 401], [11.0, -130.0, 415]])
    assert S.hundred(street, addr) == 300
    assert S.hundred(street, np.array([[200.0, -50.0, 301]])) is None  # (too far off the street)
    assert S.hundred(street, None) is None


def test_a_record_from_before_the_signs_replays_with_them_off():
    import importlib
    import importlib.machinery
    import importlib.util
    # (src/runtime/run.py as the harness imports it: src/ a package, as tests/test_car.py run_module does)
    if "cw_world" not in sys.modules:
        spec = importlib.machinery.ModuleSpec("cw_world", None, is_package=True)
        spec.submodule_search_locations = [str(ROOT / "src")]
        sys.modules["cw_world"] = importlib.util.module_from_spec(spec)
    page_query = importlib.import_module("cw_world.runtime.run").page_query
    old = {"seed": 7, "levers": {"traffic": 80}}  # (a task.json from before the signs: no "signs")
    q = page_query(old)
    assert "on=signs" not in q and re.search(r"(^|&)off=([^&]*,)?signs(,|&|$)", q)
    assert page_query({**old, "levers": {"people": 0}}).endswith("&off=crowd,signs")
    new = page_query({**old, "signs": True})
    assert "on=signs" in new and "signs" not in (re.search(r"off=([^&]*)", new) or [None, ""])[1]
    # (its chunk: no signs among the keys, so the id is the one its record names)
    src = (ROOT / "src/chunk/__init__.py").read_text()
    assert 'keys["signs"] = idx["signs"]["sha256"]' in src and "if signs:" in src


built = pytest.mark.skipif(not (PAGE / "data/index.json").is_file() or "signs" not in json.loads((PAGE / "data/index.json").read_text()),
                           reason="the signs are not built here")


@built
def test_kearny_and_bush_as_the_prototype_had_them():
    index = json.loads((PAGE / "data/index.json").read_text())
    entry = index["signs"]
    j = None
    for b in entry["blocks"]:
        for q in json.loads((PAGE / "data" / entry["dir"] / b["file"]).read_text())["junctions"]:
            if {"KEARNY ST", "BUSH ST"} == {s[0] for s in q["streets"]}:
                j = q
    assert j and j["control"] == "signal" and all(ow for _n, ow in j["streets"])
    names = [s[0] for s in j["streets"]]
    numbers = {}
    for _x, _z, blades, _s in j["posts"]:
        for si, dx, dz, plus, minus in blades:
            # (plus is the block the way the blade runs: north is -z, east is +x)
            if names[si] == "KEARNY ST":
                numbers.setdefault("KEARNY ST", set()).add((plus, minus) if dz < 0 else (minus, plus))
            else:
                numbers.setdefault("BUSH ST", set()).add((plus, minus) if dx > 0 else (minus, plus))
    assert numbers["KEARNY ST"] == {(300, 200)}  # (north 300s, south 200s)
    assert numbers["BUSH ST"] == {(300, 400)}  # (east 300s, west 400s)
    assert len(j["posts"]) >= 3 and sum(s[0] == "o" for p in j["posts"] for s in p[3]) >= 3
    assert not any(s[0] == "t" for p in j["posts"] for s in p[3])  # (every turn there is allowed)


@built
def test_the_counts_hold_together_and_only_freeways_ramps_and_lone_streets_are_skipped():
    index = json.loads((PAGE / "data/index.json").read_text())
    c = index["signs"]["counts"]
    assert c["junctions signed"] > 40000 and c["blades"] >= 2 * c["posts"] * 0.9
    assert c["blades with block numbers"] <= c["blades"]
    assert all(k.startswith(("freeway", "raised", "fewer", "a name")) for k in index["signs"]["skipped"])


# ------------------------------------------------------------------------------------------- speed limit signs (R2-1)
def _street(pieces, cls="secondary", name="TEST ST"):
    """A made-up straight street of links, each (x0, z0, x1, z1, mph), joined end to end by straight moves."""
    links, nodes = {}, {}
    for i, (x0, z0, x1, z1, mph) in enumerate(pieces):
        L = math.hypot(x1 - x0, z1 - z0)
        d = [(x1 - x0) / L, (z1 - z0) / L]
        links[i] = {"index": i, "name": name, "cls": cls, "pts": [[x0, z0], [x1, z1]], "len": L, "dirStart": d, "dirEnd": d,
                    "moves": [{"to": i + 1, "type": "straight"}] if i + 1 < len(pieces) else [], "two_way": False,
                    "lanes": [{"lat": 1.6, "width": 3.2}, {"lat": -1.6, "width": 3.2}], "from": i, "to": i + 1, "mph": mph, "seqs": []}
        nodes[i] = {"id": i, "x": x0, "z": z0, "y": 0.0}
    return links, nodes


def _limits(links, nodes):
    S = _signs()
    roads = S.Hash(16.0)
    placer = S.Placer(roads, [], {})
    return S.limit_signs(links, nodes, placer, roads, {})


def test_a_change_of_limit_gets_a_sign_on_the_right_carrying_the_links_mph():
    # (east along z = 0: 25 mph for 100 m, then 35 mph; a driver going east has the south, +z, on the right)
    links, nodes = _street([(0, 0, 100, 0, 25.0), (100, 0, 300, 0, 35.0)])
    out, counts = _limits(links, nodes)
    assert len(out) == 1 and counts["speed limit signs (a change)"] == 1
    s = out[0]
    assert s["link"] == 1 and s["mph"] == 35 and s["why"] == "c"
    assert 100 + 20 <= s["x"] <= 100 + 60 and s["z"] > 0  # (just past the junction, on the right)
    assert s["n"] == (-1.0, -0.0) or (s["n"][0] < -0.99)  # (facing the drivers coming up from the west)
    # (the other way, west along the same line: the sign on the north, -z, its right)
    links, nodes = _street([(300, 0, 100, 0, 35.0), (100, 0, 0, 0, 25.0)])
    out, _ = _limits(links, nodes)
    assert len(out) == 1 and out[0]["mph"] == 25 and out[0]["z"] < 0 and out[0]["x"] < 100 - 20 + 1e-9


def test_speed_limit_signs_repeat_every_400_m_and_not_at_the_start():
    S = _signs()
    links, nodes = _street([(100 * i, 0, 100 * (i + 1), 0, 25.0) for i in range(10)])
    out, _ = _limits(links, nodes)
    along = [100 * s["link"] + s["s"] for s in out]
    assert [s["why"] for s in out] == ["r", "r"] and all(s["mph"] == 25 for s in out)
    assert along[0] >= S.LIMIT_SPACING and along[1] - along[0] >= S.LIMIT_SPACING
    assert all(s["z"] > 0 for s in out)  # (east: the right is the south)
    assert S.shown_mph(24.85) == 25 and S.shown_mph(15.5) == 16 and S.shown_mph(35.0) == 35


def test_ramps_service_ways_and_raised_links_get_no_speed_limit_sign():
    for cls, extra in (("motorway_link", {}), ("service", {}), ("secondary", {"bridge": True})):
        links, nodes = _street([(0, 0, 100, 0, 25.0), (100, 0, 300, 0, 35.0)])
        links[1].update(cls=cls, **extra)
        out, _ = _limits(links, nodes)
        assert out == [], cls


@built
def test_the_built_speed_limit_signs_carry_their_links_mph_and_stand_on_its_right():
    index = json.loads((PAGE / "data/index.json").read_text())
    entry = index["signs"]
    if "limit_mph" not in entry:
        pytest.skip("the signs were built before the speed limit signs")
    c = entry["counts"]
    assert c["speed limit signs"] > 1000 and c["speed limit signs (a change)"] > 100
    assert sum(b.get("limits", 0) for b in entry["blocks"]) == c["speed limit signs"]
    net = index["network"]
    links = {}
    for b in net["blocks"]:
        if b["t"] in ([7, 4], [8, 4], [7, 5], [8, 5]):  # (downtown San Francisco)
            for L in json.loads((PAGE / "data" / net["dir"] / b["file"]).read_text())["links"]:
                links[L["index"]] = L
    S = _signs()
    checked = 0
    for b in entry["blocks"]:
        if b["t"] not in ([7, 4], [8, 4], [7, 5], [8, 5]):
            continue
        for x, z, _y, nx, nz, mph, size, why, li in json.loads((PAGE / "data" / entry["dir"] / b["file"]).read_text())["limits"]:
            L = links.get(li)
            if L is None:
                continue
            assert mph == int(math.floor(L["mph"] + 0.5)) and why in ("c", "r") and 0 <= size <= 3
            # (the nearest point of the link: the sign on its right, facing back along it)
            best = min((S.seg_dist(x, z, ax, az, bx, bz), (bx - ax, bz - az), (ax, az)) for (ax, az), (bx, bz) in zip(L["pts"], L["pts"][1:]))
            (dx, dz), (ax, az) = best[1], best[2]
            n = math.hypot(dx, dz)
            assert (x - ax) * (-dz / n) + (z - az) * (dx / n) > 0 and nx * dx / n + nz * dz / n < -0.9
            checked += 1
    assert checked > 100


def _crossing(stop=False, signal=False):
    """A plus junction at the origin: east, west, north and south arms (two way, a link each way, 80 m), with a stop
 on every approach or a signal."""
    links, nodes, i = {}, {}, 0
    arms = {1: (80.0, 0.0), 2: (-80.0, 0.0), 3: (0.0, -80.0), 4: (0.0, 80.0)}
    nodes[0] = {"id": 0, "x": 0.0, "z": 0.0, "y": 10.0, "control": "signal" if signal else "yield"}
    for n, (x, z) in arms.items():
        nodes[n] = {"id": n, "x": x, "z": z, "y": 10.0, "control": "yield"}
        for a, b in ((n, 0), (0, n)):
            pa, pb = (nodes[a]["x"], nodes[a]["z"]), (nodes[b]["x"], nodes[b]["z"])
            d = ((pb[0] - pa[0]) / 80.0, (pb[1] - pa[1]) / 80.0)
            links[i] = {"index": i, "name": f"S{n}", "cls": "residential", "from": a, "to": b, "pts": [list(pa), list(pb)],
                        "y": [10.0, 10.0], "len": 80.0, "sStop": 73.5, "dirStart": list(d), "dirEnd": list(d),
                        "lanes": [{"lat": 1.6, "width": 3.2}], "two_way": True, "stopSign": stop and b == 0}
            i += 1
    return links, nodes


def test_stop_signs_and_signal_poles_stand_on_the_right_kerb_facing_their_approach():
    S = _signs()
    for stop, signal, kind in ((True, False, "stop_sign"), (False, True, "signal")):
        links, nodes = _crossing(stop, signal)
        roads = S.Hash(16.0)
        out, counts = S.control_things(links, nodes, S.Placer(roads, [], {}), roads, {}, 0.15)
        items = out[kind]
        assert len(items) == 4, (kind, counts)
        for L in (q for q in links.values() if q["to"] == 0):
            ex, ez = L["dirEnd"]
            hw = S.half_width(L, {})
            mine = [q for q in items if -(math.sin(q[3]) * ex + math.cos(q[3]) * ez) > 0.99]  # (facing the approach)
            assert len(mine) == 1, (kind, L["index"])
            x, y, z, _yaw = mine[0]
            side = x * -ez + z * ex  # (the right of travel: x east, z south)
            ahead = x * ex + z * ez  # (from the junction's middle)
            assert side > hw and y == 10.15
            if kind == "stop_sign":
                assert -80 + 73.5 - S.CONTROL_BACK - 0.1 <= ahead <= -6.5 + 0.1  # (at the stop line, before the junction)
            else:
                assert ahead > hw  # (past the cross street's kerb: the far right corner)
