# citymap's own tests, on small made-up inputs (no downloads): road tags, the sea, tiles, the frame
from __future__ import annotations

import gzip
import json
import math

from citymap import coast, roads
from citymap.frame import Frame, measure
from citymap.tiles import write_tiles


def test_oneway_and_lanes():
    one = roads.lanes({"highway": "primary", "oneway": "yes", "lanes": "3"}, 300)
    assert one["one_way"] and one["lanes_forward"] == 3 and one["lanes_backward"] == 0 and one["lanes_source"] == "osm"
    rev = roads.lanes({"highway": "secondary", "oneway": "-1"}, 300)
    assert rev["reversed"] and rev["lanes_forward"] == 2
    two = roads.lanes({"highway": "residential"}, 80)
    assert not two["one_way"] and (two["lanes_forward"], two["lanes_backward"]) == (1, 1)
    odd = roads.lanes({"highway": "primary", "lanes": "5", "lanes:both_ways": "1"}, 500)
    assert (odd["lanes_forward"], odd["lanes_backward"]) == (2, 2)  # the centre turn lane is neither way
    fb = roads.lanes({"highway": "primary", "lanes:forward": "3", "lanes:backward": "1"}, 500)
    assert (fb["lanes_forward"], fb["lanes_backward"]) == (3, 1)
    # implied one-way: motorways, motorway ramps, roundabouts
    assert roads.oneway({"highway": "motorway"}) == (True, False)
    assert roads.oneway({"highway": "motorway_link"}) == (True, False)
    assert roads.oneway({"highway": "residential", "junction": "roundabout"}) == (True, False)
    assert roads.oneway({"highway": "motorway", "oneway": "no"}) == (False, False)
    assert roads.lanes({"highway": "motorway_link"}, 400)["lanes"] == 1


def test_public_roads():
    assert roads.is_public_road({"highway": "residential"})
    assert not roads.is_public_road({"highway": "service", "service": "driveway"})
    assert not roads.is_public_road({"highway": "service", "service": "parking_aisle"})
    assert not roads.is_public_road({"highway": "residential", "access": "private"})
    assert roads.is_public_road({"highway": "motorway", "access": "no", "motor_vehicle": "yes"})
    assert not roads.is_public_road({"highway": "footway"})


def test_heading_as_signed():
    # a two-digit Interstate by its parity: I-80 runs east and west even where it heads south-west (x east, z south)
    mw = {"highway": "motorway"}
    assert roads.heading(mw, -1.0, 1.0, roads.signed_axis("I 80"))[0] == "westbound"
    assert roads.heading(mw, 0.2, -1.0, roads.signed_axis("US 101"))[0] == "northbound"
    assert roads.heading(mw, 1.0, 0.3, roads.signed_axis("CA 92"))[0] == "eastbound"
    # a three-digit one as given (I-880 is signed north and south though its number is even); else None
    assert roads.signed_axis("I 880") is None and roads.signed_axis("US 101") == "NS"
    assert roads.heading(mw, 0.3, 1.0, roads.signed_axis("I 880", {"I 880": "NS"}))[0] == "southbound"
    # streets by the compass
    assert roads.heading({"highway": "residential"}, 0.2, -1.0, "EW")[0] == "northbound"
    assert roads.route("I 80;US 101") == ("I", 80)


def test_sea_from_a_coastline():
    # a straight coast running north (z falling) through a 10 km box: land on its left (west), sea on its right
    ways = [([1, 2], [(5000.0, 11000.0), (5000.0, 5000.0)]), ([2, 3], [(5000.0, 5000.0), (5000.0, -1000.0)])]
    chains = coast.join_by_nodes(ways)
    assert len(chains) == 1 and len(chains[0]) == 3
    polys, st = coast.sea(chains, (0, 0, 10000, 10000))
    assert st["pieces"] == 1 and len(polys) == 1
    ring = polys[0][0]
    xs = [q[0] for q in ring]
    assert min(xs) >= 5000 - 1e-6 and max(xs) == 10000  # the east half is the sea
    # an island inside is a hole
    isl = [(7000.0, 7000.0), (7500.0, 7000.0), (7500.0, 7500.0), (7000.0, 7500.0), (7000.0, 7000.0)]
    polys, st = coast.sea(chains + [isl], (0, 0, 10000, 10000))
    assert st["islands"] == 1 and len(polys[0]) == 2


def test_frame():
    fr = Frame(-122.41, 37.79)
    x, z = fr.xz(-122.41, 37.79)
    assert abs(x) < 1e-6 and abs(z) < 1e-6
    x, z = fr.xz(-122.41, 37.80)
    assert z < 0 and abs(z + 1110.4) < 2  # north is minus z, about 1,110 m per 0.01 degree
    r = measure(-122.41, 37.79, [(-121.80, 37.25)])["points"][0]
    assert abs(r["transverse_mercator"]["distance_error_m"]) < 2 and abs(r["flat"]["position_error_m"]) > 100


def test_tiles_round_trip(tmp_path):
    feats = [
        {"type": "Header", "header": {"title": "t"}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [10.0, 10.0]},
         "properties": {"kind": "signal", "_z": 1, "x": 1}},
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[-900.0, 10.0], [900.0, 20.0]]},
         "properties": {"kind": "street", "name": "A", "_z": 0}},
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[1, 1], [5, 1], [5, 5], [1, 5], [1, 1]]]},
         "properties": {"kind": "footprint", "_z": 2}},
    ]
    src = tmp_path / "m.ndjson.gz"
    with gzip.open(src, "wt") as f:
        for ft in feats:
            f.write(json.dumps(ft) + "\n")
    res = write_tiles(src, tmp_path / "tiles", size0=4096, x0=-2048, z0=-2048, levels=[0, 1, 2],
                      low_props=["kind", "name"], workers=1)
    assert res["header"] == {"title": "t"} and set(res["tiles"]) == {"0", "1", "2"}
    # level 0 (one 4 km tile): the street only; level 2 (1 km tiles): the street cut in two, the signal, the footprint
    t0 = json.loads(gzip.decompress((tmp_path / "tiles" / "0" / "0_0.json.gz").read_bytes()))["f"]
    assert [p["kind"] for _, _, p in t0] == ["street"]
    l2 = {k: json.loads(gzip.decompress((tmp_path / "tiles" / "2" / f"{k}.json.gz").read_bytes()))["f"]
          for k in res["tiles"]["2"]}
    kinds = sorted(p["kind"] for fs in l2.values() for _, _, p in fs)
    assert kinds.count("street") == 2 and "signal" in kinds and "footprint" in kinds
    sig = [p for fs in l2.values() for _, _, p in fs if p["kind"] == "signal"][0]
    assert sig == {"kind": "signal", "x": 1}  # the last level keeps every property (but _z)
    st = [c for fs in l2.values() for t, c, p in fs if p["kind"] == "street"]
    assert all(t for t in st) and math.isclose(min(q[0] for c in st for q in c), -900.0)
