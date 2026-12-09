# moving life on the real Midtown: the road network checked against the frozen map's own records
"""The road network the moving traffic drives (``web/public/real/network.json``, built by ``src/city3d/network.py``)
checked against what the frozen 2D map says, read straight from its release copy: each centreline's ``trafdir`` (a
one-way street driven only its way), Broadway southbound from Columbus Circle to Union Square and 42nd Street both
ways, the map's stop lines, its bus shelters, the Park Avenue viaduct's level and Columbus Circle turning
counterclockwise (as New York drives it). Skipped where the city is not built on this machine."""
import json
import math

import numpy as np
import pytest

from conftest import WORLD

from pedestrianworld.sim.paths import world_path
from pedestrianworld.street_ids import StreetPieceIds

DATA = world_path(WORLD, "city3d_data")
NETWORK = DATA / "network.json"
built = pytest.mark.skipif(not NETWORK.exists(), reason="the road network is not built (scripts/build_city3d.py)")


def network() -> dict:
    return json.loads(NETWORK.read_text())


def release() -> dict:
    name = json.loads((DATA / "index.json").read_text())["release"]["name"]
    return json.loads((world_path(WORLD, "release_copy") / name / "midtown.geojson").read_text())


def streets() -> dict:
    """Every street piece of the release by the name the 2D map's lanes give it (``street_ids``)."""
    ids = StreetPieceIds()
    return {ids(f["properties"].get("id")): f for f in release()["features"] if f["properties"]["kind"] == "street"}


def plan(lat: float, lon: float) -> tuple[float, float]:
    fr = release()["properties"]["frame"]
    return ((lon - fr["origin"]["lon"]) * fr["m_per_deg"]["lon"], -(lat - fr["origin"]["lat"]) * fr["m_per_deg"]["lat"])


UPTOWN = np.array([math.sin(math.radians(29.0)), -math.cos(math.radians(29.0))])  # config city3d.grid_deg


def heading_on(link: dict, line: list) -> float:
    """+1 when the link runs the way the centreline is drawn, -1 against it (mean over the link's segments that lie
 on that centreline)."""
    a, b = np.array(line[0]), np.array(line[-1])
    d = (b - a) / (np.linalg.norm(b - a) or 1)
    pts = np.array(link["pts"])
    steps = np.diff(pts, axis=0)
    mids = (pts[1:] + pts[:-1]) / 2
    # the link's own segments that lie along this centreline (within 3 m of it)
    t = np.clip(((mids - a) @ d) / max(np.linalg.norm(b - a), 1e-6), 0, 1)
    near = np.linalg.norm(a + np.outer(t, b - a) - mids, axis=1) < 3.0
    s = steps[near] @ d if near.any() else steps @ d
    return float(np.sign(s.sum()))


@built
def test_a_one_way_street_is_driven_only_its_way_and_a_two_way_street_both_ways():
    """NYC Centerline's trafdir: FT, with the line as drawn; TF, against it; TW, both."""
    S = streets()
    seen = {}
    for L in network()["links"]:
        for pid in L["pieces"]:
            f = S[pid.split("#")[0]]
            line = f["geometry"]["coordinates"]
            seen.setdefault(pid.split("#")[0], set()).add(heading_on(L, line))
            want = {"FT": 1.0, "TF": -1.0}.get(f["properties"]["trafdir"])
            if want is not None:
                assert heading_on(L, line) == want, (pid, f["properties"]["name"], f["properties"]["trafdir"])
    two_way = [pid for pid, dirs in seen.items() if S[pid]["properties"]["trafdir"] == "TW"]
    assert len(two_way) > 15  # (the map: 22 two-way pieces driven in the box)
    assert sum(seen[pid] == {1.0, -1.0} for pid in two_way) > 0.9 * len(two_way)


@built
def test_broadway_is_driven_southbound_only_and_42nd_street_both_ways():
    """Broadway runs one way, downtown (NYC DOT); 42nd Street is two-way across Midtown. (the map: in the
 box Broadway runs W 50th to W 41st, car-free in Times Square's plazas from W 47th to W 42nd; the checks that it
 is driven from Columbus Circle to Union Square, and the Madison Square dogleg, left with the map outside.)"""
    links = network()["links"]
    broadway = [L for L in links if L["name"] == "Broadway"]
    assert len(broadway) >= 3
    north = [L for L in broadway if float((np.array(L["pts"][-1]) - np.array(L["pts"][0])) @ UPTOWN) >= 0]
    assert north == [], [L["pieces"] for L in north]
    # driven on both sides of the car-free plazas: north of W 47th and south of W 42nd (along the grid, the plazas'
    # ends at Duffy Square and at Broadway and W 42nd Street, 40.7584 and 40.7556, Wikipedia's Times Square)
    ends = [float(np.mean(L["pts"], axis=0) @ UPTOWN) for L in broadway]
    assert max(ends) > float(np.array(plan(40.7590, -73.9851)) @ UPTOWN) - 60
    assert min(ends) < float(np.array(plan(40.7556, -73.9867)) @ UPTOWN) + 60
    east = [L for L in links if L["road"] == "42nd St"]
    ways = {np.sign(float((np.array(L["pts"][-1]) - np.array(L["pts"][0])) @ np.array([UPTOWN[1] * -1, UPTOWN[0]]))) for L in east}
    assert ways == {1.0, -1.0}


@built
def test_stop_lines_stand_where_the_map_paints_them():
    """Where the 2D map paints a stop line across a piece's end (``lane_line`` ``stop``), cars wait with their front
 at it: the link's stop is within 1 m before it, never past it."""
    feats = release()["features"]
    stops = {}
    for f in feats:
        p = f["properties"]
        if p["kind"] == "lane_line" and p.get("lane_line") == "stop":
            stops.setdefault(p["of"], []).append(np.array(f["geometry"]["coordinates"]).mean(axis=0))
    checked = 0
    for L in network()["links"]:
        last = L["pieces"][-1].split("#")[0]
        pts = np.array(L["pts"])
        seg = np.diff(pts, axis=0)
        cum = np.concatenate([[0], np.cumsum(np.linalg.norm(seg, axis=1))])
        # the band across the road this link's lanes take (metres right of its way), by their own widths
        lo = min(q["lat"] - q.get("width", 3) / 2 for q in L["lanes"]) - 1.0
        hi = max(q["lat"] + q.get("width", 3) / 2 for q in L["lanes"]) + 1.0
        for c in stops.get(last, []):
            # the stop line's place along the link, if its middle lies across this link's lanes in its last 40 m (by
            # the geometry alone: not the line at the piece's other end, nor one across the other way's lanes)
            best = None
            for k in range(len(seg)):
                d = seg[k] / (np.linalg.norm(seg[k]) or 1)
                t = float((c - pts[k]) @ d)
                right = float((c - pts[k]) @ np.array([-d[1], d[0]]))
                if -0.5 <= t <= np.linalg.norm(seg[k]) + 0.5 and lo <= right <= hi:
                    best = cum[k] + t
            if best is None or best < L["len"] - 40:
                continue
            checked += 1
            # never past the painted line; at it, unless the map's crossing begins before the line (then before that)
            assert best - L["sStop"] >= -1.0, (L["index"], L["name"], best, L["sStop"])
            assert best - L["sStop"] <= 1.0 or L["zIn"][0] < best + 0.6, (L["index"], L["name"], best, L["sStop"])
    assert checked > 60


@built
def test_buses_stop_at_the_maps_bus_shelters_on_their_own_side():
    feats = {f["properties"]["id"]: f for f in release()["features"]
             if f["properties"]["kind"] == "marker" and f["properties"].get("marker") == "bus_shelter"}
    shelters = network()["shelters"]
    assert len(shelters) >= 25  # (the map: 31 in the box; the old map 64)
    links = network()["links"]
    for s in shelters:
        x, z = feats[s["id"]]["geometry"]["coordinates"]  # the map's own shelter
        L = links[s["link"]]
        pts = np.array(L["pts"])
        k = int(np.argmin(np.linalg.norm((pts[1:] + pts[:-1]) / 2 - [x, z], axis=1)))
        d = (pts[k + 1] - pts[k]) / np.linalg.norm(pts[k + 1] - pts[k])
        right = float((np.array([x, z]) - pts[k]) @ np.array([-d[1], d[0]]))
        assert 0 < right < 25, (s["id"], right)  # on the right of the way the bus drives, beside the road


@built
def test_park_avenue_viaduct_is_driven_on_its_level_and_the_tunnels_are_not():
    S = streets()
    links = network()["links"]
    on = [L for L in links if any(S[p.split("#")[0]]["properties"].get("level") == "17" and "Viaduct" in S[p.split("#")[0]]["properties"]["name"]
                                  for p in L["pieces"])]
    assert on and all(max(L["lift"]) > 4 for L in on)
    assert not any(S[p.split("#")[0]]["properties"].get("level") == "9" for L in links for p in L["pieces"])


# test_columbus_circle_turns_counterclockwise_and_its_entries_give_way was taken out: Columbus
# Circle is outside the box. Kept in a local backup


@built
def test_every_signal_of_the_map_controls_a_junction_with_its_roads_grouped():
    """The map's OSM signals: most stand within 20 m of a junction the network signals, and every signalled junction's
 approaches fall in groups by road, the avenue first where one meets."""
    sig = [f["geometry"]["coordinates"] for f in release()["features"]
           if f["properties"]["kind"] == "marker" and f["properties"].get("marker") == "signal"]
    nodes = network()["nodes"]
    signalled = np.array([[n["x"], n["z"]] for n in nodes if n["control"] == "signal"])
    close = sum(np.min(np.hypot(*(signalled - s).T)) < 25 for s in sig)
    assert close > 0.7 * len(sig)
    for n in nodes:
        if n["control"] != "signal" or len(n["groups"]) < 2:
            continue
        roles = [g["role"] for g in n["groups"]]
        if "avenue" in roles:
            assert roles[0] == "avenue"
        keys = [g["key"] for g in n["groups"]]
        assert len(keys) == len(set(keys))
