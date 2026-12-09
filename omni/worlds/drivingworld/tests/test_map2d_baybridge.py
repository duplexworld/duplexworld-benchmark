# offline tests of the 2D map across the Bay Bridge to Oakland (C02), from data/open/, no network
"""Expected places come from published coordinates and figures (Wikipedia, Caltrans, the cities), never from
the build's own code. The tests' projection is the standard series for metres per degree on WGS84, not the
build's ellipsoid radii."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config  # noqa: E402
from californiaworld.build import build, stage_of  # noqa: E402
from californiaworld.page import render, title  # noqa: E402

DATA = ROOT / "data" / "open"


@pytest.fixture(scope="module")
def m():
    return build(DATA, built_at="test")


def feats(m, kind, **match):
    return [f for f in m["features"] if f["properties"]["kind"] == kind and
            all(f["properties"].get(k) == v for k, v in match.items())]


def xz(m, lon, lat):
    """Metres per degree at the origin's latitude, from the usual series (not the build's formula)."""
    o = m["header"]["origin"]
    phi = math.radians(o["lat"])
    per_lat = 111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi) - 0.0023 * math.cos(6 * phi)
    per_lon = 111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi) + 0.118 * math.cos(5 * phi)
    return ((lon - o["lon"]) * per_lon, -(lat - o["lat"]) * per_lat)


def inside(p, ring):
    x, z = p
    c = False
    for (x1, z1), (x2, z2) in zip(ring, ring[1:]):
        if (z1 > z) != (z2 > z) and x < (x2 - x1) * (z - z1) / (z2 - z1) + x1:
            c = not c
    return c


def in_polygon(p, rings):
    return inside(p, rings[0]) and not any(inside(p, h) for h in rings[1:])


def centroid(ring):
    n = len(ring) - 1
    return (sum(q[0] for q in ring[:n]) / n, sum(q[1] for q in ring[:n]) / n)


def part(m, pid):
    return next(p for p in m["header"]["patch"]["parts"] if p["id"] == pid)


def in_bay(m, p):
    return any(in_polygon(p, f["geometry"]["coordinates"]) for f in feats(m, "water", water="bay"))


# ---- stage 1: layout ----

def test_origin_is_c01s(m):
    # C02 keeps C01's frame: the origin is the centre of C01's five corners, so C01's features keep their place
    c01 = config.load()["map2d"]["patch"]["corners"]
    o = m["header"]["origin"]
    assert abs(o["lon"] - sum(c["lon"] for c in c01) / len(c01)) < 1e-9
    assert abs(o["lat"] - sum(c["lat"] for c in c01) / len(c01)) < 1e-9


def test_three_parts_end_to_end(m):
    parts = m["header"]["patch"]["parts"]
    assert [p["id"] for p in parts] == ["sf", "bay", "oakland"]
    assert [p["city"] for p in parts] == ["San Francisco", "San Francisco", "Oakland"]
    # the C01 patch lies inside the San Francisco part
    sf = part(m, "sf")["ring_xz"]
    for q in m["header"]["patch"]["c01"]["ring_xz"][:-1]:
        assert inside(q, sf) or min(math.dist(q, r) for r in sf) < 0.5
    # about 13 km end to end: Hyde Street to Lake Merritt
    xs = [q[0] for p in parts for q in p["ring_xz"]]
    assert 13000 < max(xs) - min(xs) < 15500


def test_bay_between_the_shores(m):
    assert feats(m, "water", water="bay")
    # open water between San Francisco and Yerba Buena Island, and between the island and Oakland
    for lon, lat in ((-122.3780, 37.7990), (-122.3400, 37.8180), (-122.3700, 37.8360)):
        assert in_bay(m, xz(m, lon, lat)), (lon, lat)
    # dry land: Union Square, Yerba Buena Island's middle, Treasure Island's middle, Oakland City Hall
    for lon, lat in ((-122.4075, 37.7880), (-122.3660, 37.8105), (-122.3710, 37.8235), (-122.2725, 37.8053)):
        assert not in_bay(m, xz(m, lon, lat)), (lon, lat)


def test_islands_where_they_are(m):
    # Yerba Buena Island 37.8104 N 122.3650 W, about 0.6 km2; Treasure Island 37.8235 N 122.3706 W, about 1.6 km2
    for name, lon, lat, km2 in (("Yerba Buena Island", -122.3650, 37.8104, 0.6),
                                ("Treasure Island", -122.3706, 37.8235, 1.6)):
        f = feats(m, "area", area="island", name=name)
        assert f, name
        ring = f[0]["geometry"]["coordinates"][0]
        assert inside(xz(m, lon, lat), ring), name
        assert 0.6 * km2 < f[0]["properties"]["area_m2"] / 1e6 < 1.5 * km2, name


def test_lake_merritt_at_the_edge(m):
    lake = [f for f in feats(m, "water") if f["properties"].get("name") == "Lake Merritt"]
    assert lake
    ring = lake[0]["geometry"]["coordinates"][0]
    xs = [q[0] for q in ring]
    oak = part(m, "oakland")["ring_xz"]
    # the area's east edge runs along the lake's west shore
    assert min(xs) < max(q[0] for q in oak) < max(xs)


def test_streets_of_both_cities(m):
    sf = feats(m, "street", city="San Francisco")
    oak = feats(m, "street", city="Oakland")
    assert len(sf) > 1000 and len(oak) > 300
    assert all(f["properties"]["source"] == "datasf" for f in sf)
    assert all(f["properties"]["source"] == "osm" for f in oak)
    names = {f["properties"]["name"] for f in oak}
    assert {"BROADWAY", "14TH ST", "WEST GRAND AVE", "TELEGRAPH AVE"} <= names
    # Treasure Island's streets come from DataSF too
    assert feats(m, "street", name="TREASURE ISLAND RD")
    # DataSF's freeway lines are left to OSM's roadways
    assert not [f for f in feats(m, "street") if f["properties"]["layer"] == "FREEWAYS"]
    assert m["header"]["counts"]["datasf_freeway_rows_left_to_osm"] > 10


def test_frank_ogawa_plaza(m):
    # Frank H. Ogawa Plaza, in front of Oakland City Hall, 37.8051 N 122.2721 W
    f = [f for f in feats(m, "area", area="park") if "Ogawa" in (f["properties"].get("name") or "")]
    assert f
    assert math.dist(centroid(f[0]["geometry"]["coordinates"][0]), xz(m, -122.2721, 37.8051)) < 80
    assert f[0]["properties"]["city"] == "Oakland"


def test_every_feature_names_its_city(m):
    for f in m["features"]:
        p = f["properties"]
        if p["kind"] == "water" and p.get("water") == "bay":
            continue
        assert p.get("city") in ("San Francisco", "Oakland"), p


def test_stages(m):
    assert m["header"]["stage"]["n"] == 5 and m["header"]["stage"]["of"] == 5
    one = build(DATA, built_at="test", stage=1)
    assert one["header"]["stage"]["name"] == "layout"
    assert {stage_of(f["properties"]) for f in one["features"]} == {1}
    assert {f["properties"]["kind"] for f in one["features"]} >= {"water", "street", "area"}
    assert "stage 1 of 5: layout" in title(one) and "stage 1 of 5: layout" in render(one)
    assert "footprints" not in one["header"]["counts"]


def test_osm_names_lose_their_en_dashes(m):
    dashes = (chr(0x2013), chr(0x2014))
    for f in m["features"]:
        for v in f["properties"].values():
            assert not (isinstance(v, str) and any(d in v for d in dashes)), f["properties"]


def test_oakland_licences_recorded():
    checked = json.loads((DATA / "oakland_open_data_checked.json").read_text())
    by_id = {c["dataset"]: c for c in checked}
    assert by_id["4jcx-enxf"]["licence_id"] == "CC0_10"
    assert by_id["iqfp-6kz5"]["licence_id"] is None  # no licence stated: not used


# ---- stage 2: roads ----

def _samples(line, step=50.0):
    """Points every step metres along a polyline (OSM draws the west span with only a few nodes)."""
    out = [tuple(line[0])]
    for a, b in zip(line, line[1:]):
        n = max(1, int(math.dist(a, b) // step))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
    return out


def _bay_bridge(m, **match):
    return [f for f in feats(m, "roadway", **match) if "Bay Bridge" in (f["properties"].get("bridge_name") or "")]


def test_bridge_decks_cross_the_bay(m):
    # the west span is double-decked: westbound on the upper deck, eastbound on the lower (Caltrans)
    upper, lower = _bay_bridge(m, deck="upper"), _bay_bridge(m, deck="lower")
    assert upper and lower
    assert all(f["properties"]["heading"] == "westbound" for f in upper)
    assert all(f["properties"]["heading"] == "eastbound" for f in lower)
    sf_shore, ybi = xz(m, -122.3882, 37.7886), xz(m, -122.3673, 37.8081)  # The Embarcadero, the island's west portal
    for deck in (upper, lower):
        pts = [q for f in deck for q in _samples(f["geometry"]["coordinates"])]
        assert min(math.dist(q, sf_shore) for q in pts) < 400
        assert min(math.dist(q, ybi) for q in pts) < 400
        over = [q for q in pts if in_bay(m, q)]
        assert len(over) * 50 > 2500  # about 2.9 km of the 3.2 km span is over water
    # the east span (2013) carries the two directions side by side, over the water to Oakland
    side = [f for f in feats(m, "roadway", deck="side by side") if f["properties"]["length_m"] > 1000]
    assert {f["properties"]["heading"] for f in side} == {"eastbound", "westbound"}
    for f in side:
        pts = _samples(f["geometry"]["coordinates"])
        assert in_bay(m, pts[len(pts) // 2])
    assert any(f["properties"]["city"] == "Oakland" for f in side)


def test_yerba_buena_tunnel_on_the_island(m):
    # the Yerba Buena Island tunnel, 37.8097 N 122.3657 W, 165 m (540 ft) long, double-decked
    ybi = feats(m, "area", area="island", name="Yerba Buena Island")[0]["geometry"]["coordinates"][0]
    tun = [f for f in _bay_bridge(m) if f["properties"]["tunnel"] and f["properties"]["road"] == "freeway"]
    assert len(tun) >= 2
    for f in tun:
        c = f["geometry"]["coordinates"]
        mid = ((c[0][0] + c[-1][0]) / 2, (c[0][1] + c[-1][1]) / 2)
        assert inside(mid, ybi)
        assert math.dist(mid, xz(m, -122.3657, 37.8097)) < 150
        assert 120 < f["properties"]["length_m"] < 220
    assert {f["properties"]["deck"] for f in tun} == {"upper", "lower"}


def test_roadway_lanes_run_one_way(m):
    rw = {f["properties"]["osm_id"]: f["properties"] for f in feats(m, "roadway")}
    lanes = [f for f in feats(m, "lane") if f["properties"].get("roadway")]
    assert len(lanes) >= sum(p["lanes"] for p in rw.values()) - 1
    for f in lanes:
        p = rw[f["properties"]["roadway"]]
        assert f["properties"]["deck"] == p["deck"] and f["properties"]["heading"] == p["heading"]
    # the bridge carries five lanes each way
    assert max(p["lanes"] for p in rw.values() if p["deck"] == "upper") == 5


def test_toll_plaza_on_the_oakland_side(m):
    # the toll plaza, west of the MacArthur Maze, 37.8252 N 122.3138 W
    tp = feats(m, "area", area="toll_plaza")
    assert tp
    assert min(math.dist(centroid(f["geometry"]["coordinates"][0]), xz(m, -122.3138, 37.8252)) for f in tp) < 150
    assert all(f["properties"]["city"] == "Oakland" for f in tp)


def test_oakland_lanes(m):
    # Oakland's streets carry OSM's lanes: one-way streets run one way, and West Grand Avenue's lanes exist
    oak = feats(m, "street", city="Oakland")
    one = [f for f in oak if f["properties"]["one_way"]]
    assert len(one) > 50
    for f in one:
        p = f["properties"]
        assert (p["lanes_forward"] == 0) != (p["lanes_backward"] == 0), p["osm_id"]
    assert len(feats(m, "lane", street="WEST GRAND AVE")) > 20


def test_osm_ids_are_in_the_snapshots(m):
    ids = set()
    for name in ("osm_overpass.json", "osm_overpass_bay.json", "osm_overpass_oakland.json"):
        ids |= {f"{el['type']}/{el['id']}" for el in json.loads((DATA / name).read_text())["elements"]}
    for f in feats(m, "roadway") + feats(m, "street", city="Oakland"):
        assert f["properties"]["osm_id"] in ids


# ---- stage 3: buildings ----

def _footprint_at(m, lon, lat, **match):
    p = xz(m, lon, lat)
    for f in feats(m, "footprint", **match):
        g = f["geometry"]
        polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        if any(in_polygon(p, poly) for poly in polys):
            return f
    return None


def test_oakland_city_hall(m):
    # Oakland City Hall, 1 Frank H. Ogawa Plaza, 37.8053 N 122.2724 W, 98 m (320 ft) to its cupola
    f = _footprint_at(m, -122.2724, 37.8053, city="Oakland")
    assert f, "no footprint at Oakland City Hall"
    p = f["properties"]
    assert p["source"] == "osm" and "City Hall" in (p["name"] or "")
    assert 85 < p["height_max_m"] < 110, p
    # and it stands on the plaza's west side
    plaza = [g for g in feats(m, "area", area="park") if "Ogawa" in (g["properties"].get("name") or "")][0]
    assert centroid(f["geometry"]["coordinates"][0])[0] < centroid(plaza["geometry"]["coordinates"][0])[0]


def test_footprints_of_both_cities(m):
    c = m["header"]["counts"]
    assert c["footprints"] == c["footprints_datasf"] + c["footprints_osm"]
    assert c["footprints_osm"] > 2000 and c["footprints_datasf"] > 4000
    assert c["footprints_by_city"]["Oakland"] == c["footprints_osm"]
    for f in feats(m, "footprint", source="osm"):
        p = f["properties"]
        assert p["height_m"] > 0 and p["height_source"] and p["colour"], p
    # Treasure Island's and Yerba Buena Island's buildings are DataSF's
    bay = part(m, "bay")["ring_xz"]
    on_islands = [f for f in feats(m, "footprint") if inside(f["geometry"]["coordinates"][0][0]
                                                             if f["geometry"]["type"] == "Polygon" else
                                                             f["geometry"]["coordinates"][0][0][0], bay)]
    assert len(on_islands) > 100 and all(f["properties"]["source"] == "datasf" for f in on_islands)


def test_salesforce_tower_after_the_lidar(m):
    # Salesforce Tower, 415 Mission St, 37.7897 N 122.3972 W, finished 2018, 326 m (1,070 ft) to its crown: newer
    # than the city's 2010 LiDAR, so its height comes from OSM
    f = min(feats(m, "footprint", source="datasf"), key=lambda g: math.dist(
        xz(m, -122.3972, 37.7897), centroid(g["geometry"]["coordinates"][0]) if g["geometry"]["type"] == "Polygon"
        else (1e9, 1e9)))
    p = f["properties"]
    assert "after the 2010 LiDAR" in p["height_source"] and 300 < p["height_max_m"] < 340, p


def test_one_rincon_hill(m):
    # One Rincon Hill's south tower, 188 m (617 ft), finished 2008, before the city's LiDAR flight (2010), is the
    # tallest building on Rincon Hill (Folsom to Bryant Streets, 2nd Street to The Embarcadero); new to C02's
    # area. (Salesforce Tower, 2018, is later than the LiDAR, so its height is not in the data.)
    x0, z1 = xz(m, -122.3965, 37.7840)
    x1, z0 = xz(m, -122.3880, 37.7895)
    hill = [f for f in feats(m, "footprint") if all(x0 < q[0] < x1 and z0 < q[1] < z1 for q in (
        f["geometry"]["coordinates"][0] if f["geometry"]["type"] == "Polygon" else f["geometry"]["coordinates"][0][0]))]
    top = max(hill, key=lambda f: f["properties"]["height_max_m"])["properties"]
    assert top["source"] == "datasf" and 170 < top["height_max_m"] < 205, top



# ---- stage 4: street things ----

def test_street_things_of_both_cities(m):
    c = m["header"]["counts"]
    assert c["signals_by_source"]["datasf"] > 250 and c["signals_by_source"]["osm"] > 60
    assert c["trees_by_source"]["datasf"] > 5000
    for f in feats(m, "signal", city="Oakland") + feats(m, "stop_sign", city="Oakland"):
        assert f["properties"]["source"] == "osm"
    # a signal at Broadway and 14th Street, Oakland (37.8045 N 122.2712 W)
    q = xz(m, -122.2712, 37.8045)
    assert min(math.dist(q, f["geometry"]["coordinates"]) for f in feats(m, "signal", city="Oakland")) < 40
    # every DataSF tree on the map is a row of the snapshot
    ids = {r["treeid"] for r in json.loads((DATA / "datasf_street_trees.json").read_text())}
    assert all(f["properties"]["id"] in ids for f in feats(m, "marker", marker="tree", source="datasf"))



# ---- stage 5: people and cars ----

def test_people_and_cars_everywhere(m):
    cars = feats(m, "marker", marker="car")
    people = feats(m, "marker", marker="person")
    assert len(cars) == m["header"]["counts"]["cars"] and len(people) == m["header"]["counts"]["people"]
    assert {f["properties"]["city"] for f in cars} == {"San Francisco", "Oakland"}
    assert {f["properties"]["city"] for f in people} == {"San Francisco", "Oakland"}
    # some cars are on the bridge's decks
    assert any(f["properties"].get("deck") in ("upper", "lower") for f in cars)
    # the same seed places them in the same spots
    again = build(DATA, built_at="test")
    a = [f["geometry"]["coordinates"] for f in feats(again, "marker", marker="car")]
    assert a == [f["geometry"]["coordinates"] for f in cars]
