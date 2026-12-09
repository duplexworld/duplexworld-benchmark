# offline tests of the 2D map (C01): built from the saved snapshots in data/open/, no network
"""Expected places come from an independent source (published coordinates and heights of landmarks, the
city's known one-way streets), never recomputed the way the build does.

C02 kept these for the San Francisco part, with three changes: the area is now several parts (an outline must lie
inside one of them), the page is a canvas, and the footprint count is split by source (test_map2d_baybridge.py
has the rest)."""
from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config  # noqa: E402
from californiaworld.build import build  # noqa: E402
from californiaworld.page import render  # noqa: E402

DATA = ROOT / "data" / "open"


@pytest.fixture(scope="module")
def m():
    return build(DATA, built_at="test")


def feats(m, kind, **match):
    return [f for f in m["features"] if f["properties"]["kind"] == kind and
            all(f["properties"].get(k) == v for k, v in match.items())]


def xz(m, lon, lat):
    """Our own small projection for the tests (spherical, from the header's origin), not the build's."""
    o = m["header"]["origin"]
    R = 6371008.8
    return (math.radians(lon - o["lon"]) * R * math.cos(math.radians(o["lat"])), -math.radians(lat - o["lat"]) * R)


def inside(p, ring):
    x, z = p
    c = False
    for (x1, z1), (x2, z2) in zip(ring, ring[1:]):
        if (z1 > z) != (z2 > z) and x < (x2 - x1) * (z - z1) / (z2 - z1) + x1:
            c = not c
    return c


def polys(f):
    g = f["geometry"]
    return [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]


def footprint_at(m, lon, lat, r=25.0):
    p = xz(m, lon, lat)
    for f in feats(m, "footprint"):
        if any(inside(p, poly[0]) for poly in polys(f)):
            return f
    near = [(math.dist(p, poly[0][0]), f) for f in feats(m, "footprint") for poly in polys(f)]
    d, f = min(near, key=lambda t: t[0])
    assert d < r, f"no footprint within {r} m of {lon}, {lat}"
    return f


def test_snapshots_match_provenance():
    prov = json.loads((DATA / "provenance.json").read_text())
    assert prov["sources"], "no sources recorded"
    for name, s in prov["sources"].items():
        assert hashlib.sha256((DATA / name).read_bytes()).hexdigest() == s["sha256"], name
        assert s["url"].startswith("https://") and s["licence"] and s["fetched"]


def test_every_outline_closed_and_inside_the_patch(m):
    rings = [p["ring_xz"] for p in m["header"]["patch"]["parts"]]
    for f in feats(m, "footprint") + feats(m, "part"):
        for poly in polys(f):
            for r in poly:
                assert r[0] == r[-1] and len(r) >= 4, f["properties"].get("id")
    for f in feats(m, "footprint"):
        for poly in polys(f):
            # all corners inside the patch, allowing 0.1 m for rounding to centimetres
            for p in poly[0]:
                assert any(inside(p, ring) or _edge_dist(p, ring) < 0.1 for ring in rings), f["properties"]["id"]


def _edge_dist(p, ring):
    best = 1e9
    for a, b in zip(ring, ring[1:]):
        dx, dz = b[0] - a[0], b[1] - a[1]
        t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / (dx * dx + dz * dz)))
        best = min(best, math.dist(p, (a[0] + t * dx, a[1] + t * dz)))
    return best


def test_heights_positive(m):
    for f in feats(m, "footprint"):
        p = f["properties"]
        assert p["height_m"] > 0 and p["height_max_m"] >= p["height_m"] - 0.01, p["id"]
    for f in feats(m, "part"):
        p = f["properties"]
        assert p["height_m"] > 0 and p["min_height_m"] < p["height_m"], p["osm_id"]


def test_counts_equal_the_snapshot(m):
    c = m["header"]["counts"]
    prov = m["header"]["sources"]
    rows = json.loads((DATA / "datasf_building_footprints.json").read_text())
    # C02: DataSF's rows are San Francisco's and the islands' footprints; Oakland's are OSM's
    assert c["footprints_datasf"] + c["footprints_outside_patch"] == len(rows) == \
        prov["datasf_building_footprints.json"]["rows"]
    assert c["footprints"] == len(feats(m, "footprint"))
    assert len({f["properties"]["id"] for f in feats(m, "footprint")}) == c["footprints"]
    assert c["streets"] == len(feats(m, "street"))
    assert c["parts"] == len(feats(m, "part"))
    assert c["trees"] == len(feats(m, "marker", marker="tree"))
    assert c["signals"] == len(feats(m, "signal")) and c["stop_signs"] == len(feats(m, "stop_sign"))
    assert len(feats(m, "marker", marker="person")) == c["people"]
    assert len(feats(m, "marker", marker="car")) == c["cars"]
    # every tree on the map is a row of the snapshot
    ids = {r["treeid"] for r in json.loads((DATA / "datasf_street_trees.json").read_text())}
    # C02: Oakland's trees are OSM's
    assert all(f["properties"]["id"] in ids for f in feats(m, "marker", marker="tree", source="datasf"))
    # sizes that say the patch is downtown San Francisco and not a corner of it
    assert c["footprints"] > 2000 and c["streets"] > 500 and c["trees"] > 2000 and c["signals"] > 100


def test_transamerica_pyramid(m):
    # 600 Montgomery St, 37.7952 N 122.4028 W, 260 m to its tip (published figures)
    p = footprint_at(m, -122.4028, 37.7952)["properties"]
    assert abs(p["height_max_m"] - 260) < 12, p
    assert p["parts"] >= 3


def test_grace_cathedral_on_nob_hill(m):
    # 1100 California St, 37.79194 N 122.41306 W, on Nob Hill (about 90 m above the bay)
    p = footprint_at(m, -122.41306, 37.79194)["properties"]
    assert p["ground_m"] > 70, p
    low = footprint_at(m, -122.4075, 37.7880)["properties"]  # by Union Square, much lower
    assert p["ground_m"] - low["ground_m"] > 50


def test_stockton_street_tunnel(m):
    # the Stockton Street Tunnel, Sutter St to Sacramento St, centre near 37.7911 N 122.4075 W
    tun = [f for f in feats(m, "street") if f["properties"]["tunnel"]]
    assert tun
    line = max(tun, key=lambda f: f["properties"]["length_m"])["geometry"]["coordinates"]
    c = xz(m, -122.4075, 37.7911)
    assert _edge_dist(c, line) < 30
    a, b = line[0], line[-1]
    assert abs(b[1] - a[1]) > 300 and abs(b[0] - a[0]) < 120  # runs north and south, about 420 m
    assert max(a[1], b[1]) > xz(m, -122.407, 37.7895)[1] - 20  # reaches Sutter St


def _travel(m, name):
    """The mean compass heading of the lanes of a street's one-way segments."""
    hs = []
    for f in feats(m, "lane", street=name, one_way=True):
        c = f["geometry"]["coordinates"]
        hs.append(math.degrees(math.atan2(c[-1][0] - c[0][0], -(c[-1][1] - c[0][1]))) % 360)
    assert hs, name
    s = sum(math.sin(math.radians(h)) for h in hs)
    k = sum(math.cos(math.radians(h)) for h in hs)
    return math.degrees(math.atan2(s, k)) % 360


@pytest.mark.parametrize("name,heading", [
    ("KEARNY ST", 0), ("POST ST", 90), ("GEARY ST", 270), ("SUTTER ST", 270), ("PINE ST", 270), ("BUSH ST", 90)])
def test_known_one_way_streets(m, name, heading):
    # downtown one-way streets as the city signs them (SFMTA); the grid is turned about 9 degrees
    h = _travel(m, name)
    assert min(abs(h - heading), 360 - abs(h - heading)) < 30, (name, h)


def test_one_way_lanes_all_run_one_way(m):
    for f in feats(m, "street", one_way=True):
        p = f["properties"]
        assert (p["lanes_forward"] == 0) != (p["lanes_backward"] == 0), p["cnn"]
    assert m["header"]["counts"]["streets_lanes_from_osm"] > 300


def test_market_street_closed_to_cars(m):
    market = feats(m, "street", name="MARKET ST", city="San Francisco")  # C02: Oakland has a Market St too
    assert market and sum(not f["properties"]["cars"] for f in market) / len(market) > 0.8


def test_page_builds(m):
    html = render(m)
    assert "<canvas" in html and "DataSF" in html and "OpenStreetMap contributors" in html
    assert '"kind":"footprint"' in html and len(html) > 1_000_000


def _text_files():
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, text=True).stdout.split()
    return [ROOT / p for p in out if p.endswith((".py", ".md", ".yaml", ".sh", ".html", ".gitignore", ".js"))]




def test_paths_from_config():
    cfg = config.load()
    for key in cfg["paths"]:
        assert not Path(cfg["paths"][key]).is_absolute()
