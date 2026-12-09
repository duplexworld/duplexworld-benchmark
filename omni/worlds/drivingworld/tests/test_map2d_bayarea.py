# offline tests of the 2D map of the Bay Area round the bay (C03), from the saved data, no network
"""The Bay Area map is built from data/region/ (the Geofabrik extract, USGS 3DEP, DataSF city-wide; on this disk,
not in git) by scripts/build_map.py; these tests read the map file it writes (experiments/world/map2d/
map2d_bayarea.ndjson.gz) and check that it was built from exactly the saved sources (their sha256 in
data/region/provenance.json). Rebuilding takes several minutes, so the tests do not rebuild it; with no saved data
(another machine) they are skipped. Tests of a stage not yet built are skipped too.

Expected places come from published coordinates and figures (Wikipedia, Caltrans, the cities), never from the
build's own code; the tests' projection is PROJ's, saved once in tests/data/frame_reference.json.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config, geo  # noqa: E402
from californiaworld.page_tiles import render, title  # noqa: E402

CFG = config.load()
MAPFILE = config.path("map_out", CFG) / "map2d_bayarea.ndjson.gz"
REGION = config.path("data_region", CFG)
REF = json.loads((ROOT / "tests" / "data" / "frame_reference.json").read_text())
FREEWAYS = CFG["bayarea"]["freeways"]

pytestmark = pytest.mark.skipif(not MAPFILE.exists() or not (REGION / "provenance.json").exists(),
                                reason="the Bay Area map is not built here (scripts/fetch_region.py, build_map.py)")


class Map:
    """The map file read once: the header, and the features of each kind (footprints only where named)."""

    def __init__(self, path: Path):
        self.by = defaultdict(list)
        self.n = Counter()
        with gzip.open(path, "rt") as f:
            self.header = json.loads(f.readline())["header"]
            for line in f:
                k = line[line.index('"kind":"') + 8:].split('"', 1)[0]
                self.n[k] += 1
                if k == "footprint" and '"name":"' not in line:
                    continue
                if k in ("lane", "part", "marker") and '"marker":"car"' not in line and '"marker":"person"' not in line \
                        and '"marker":"tree"' not in line:
                    continue
                self.by[k].append(json.loads(line))

    @property
    def stage(self) -> int:
        return self.header["stage"]["n"]


@pytest.fixture(scope="module")
def m():
    return Map(MAPFILE)


def need(m, n):
    if m.stage < n:
        pytest.skip(f"stage {n} is not built yet (the map is at stage {m.stage})")


def xz(lon, lat):
    """Plan metres by the world's frame, which the first test checks against PROJ's (to a millimetre)."""
    return geo.Frame(*REF["origin"]).xz(lon, lat)


def polys(g):
    return [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]


def in_water(m, p, kinds=("sea",)):
    return any(geo.point_in_polygon(p, poly) for f in m.by["water"] if f["properties"].get("water") in kinds
               for poly in polys(f["geometry"]))


# ---- the frame and the sources ----

def test_frame_is_projs_transverse_mercator():
    fr = geo.Frame(*REF["origin"])
    for q in REF["points"]:
        x, z = fr.xz(q["lon"], q["lat"])
        assert abs(x - q["x"]) < 1e-3 and abs(z - q["z"]) < 1e-3, q
        lon, lat = fr.lonlat(q["x"], q["z"])
        assert abs(lon - q["lon"]) < 1e-8 and abs(lat - q["lat"]) < 1e-8


def test_frame_error_measured(m):
    # the header records how far each projection is off at the far corners: the flat one of C01 and C02 by
    # hundreds of metres, the transverse Mercator by about 1 m in 80 km (its scale, 44 parts per million there)
    pts = m.header["frame_error"]["points"]
    assert max(p["distance_m"] for p in pts) > 75000
    for p in pts:
        assert abs(p["transverse_mercator"]["distance_error_m"]) < 2.0, p
        assert p["flat"]["position_error_m"] > 100, p


def test_built_from_the_saved_sources(m):
    prov = json.loads((REGION / "provenance.json").read_text())["sources"]
    assert m.header["sources"]["data/region"] == prov
    for name, s in prov.items():
        assert s["url"].startswith("https://") and s["licence"] and s["fetched"] and s["sha256"], name
        p = REGION / name
        assert p.exists() and p.stat().st_size == s["size_bytes"], name
    # the Geofabrik file is the one Geofabrik published (their md5), and its sha256 is the recorded one
    osm = CFG["bayarea"]["sources"]["osm"]
    h5, h256 = hashlib.md5(), hashlib.sha256()
    with open(REGION / osm["file"], "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h5.update(b)
            h256.update(b)
    assert h5.hexdigest() == osm["md5_published"] == prov[osm["file"]]["md5_published"]
    assert h256.hexdigest() == prov[osm["file"]]["sha256"]
    assert "ODbL" in prov[osm["file"]]["licence"]
    assert all("Public domain" in prov[d["file"]]["licence"] for d in CFG["bayarea"]["sources"]["dem"])


def test_page_title_names_the_stage(m):
    t = title(m.header)
    assert f"stage {m.stage} of 5: {m.header['stage']['name']}" in t
    html = render(m.header)
    assert t in html and "OpenStreetMap contributors" in html and "DataSF" in html and "Geological Survey" in html
    ix = json.loads((MAPFILE.parent / "tiles" / "index.json").read_text())
    assert ix["header"]["stage"] == m.header["stage"] and ix["levels"] == CFG["bayarea"]["tiles"]["levels"]
    assert sum(len(v) for v in ix["tiles"].values()) > 1000


# ---- stage 1: outline and water ----

def test_outline_round_the_bay(m):
    a = m.header["area"]
    assert a["ring_lonlat"] == [list(q) for q in CFG["bayarea"]["ring"]]
    assert 2000 < a["area_km2"] < 3500
    ring = a["ring_xz"]
    # the places the spec names are inside, and C02's three parts too
    for name, lon, lat in (("San Francisco City Hall", -122.4193, 37.7793), ("Daly City", -122.4702, 37.6879),
                           ("San Mateo", -122.3255, 37.5630), ("Redwood City", -122.2364, 37.4852),
                           ("Palo Alto", -122.1430, 37.4419), ("Mountain View", -122.0838, 37.3861),
                           ("Sunnyvale", -122.0363, 37.3688), ("Santa Clara", -121.9552, 37.3541),
                           ("San Jose City Hall", -121.8853, 37.3375), ("Milpitas", -121.8996, 37.4323),
                           ("Fremont", -121.9886, 37.5485), ("Hayward", -122.0808, 37.6688),
                           ("San Leandro", -122.1561, 37.7249), ("Oakland City Hall", -122.2724, 37.8053)):
        assert geo.point_in_ring(xz(lon, lat), ring), name
    for part in m.header["patch"]["parts"]:
        assert all(geo.point_in_ring(q, ring) for q in part["ring_xz"][:-1]), part["id"]


def test_bay_and_ocean(m):
    names = {f["properties"].get("name") for f in m.by["water"] if f["properties"].get("water") == "sea"}
    assert {"San Francisco Bay", "Pacific Ocean"} <= names
    # open water: mid-bay off San Mateo, the bay by the Dumbarton Bridge, the ocean off Ocean Beach
    for lon, lat in ((-122.2500, 37.6000), (-122.1150, 37.5050), (-122.5200, 37.7600), (-122.3400, 37.8180)):
        assert in_water(m, xz(lon, lat)), (lon, lat)
    # dry land: San Jose City Hall, Palo Alto, Fremont, Union Square, Oakland City Hall
    for lon, lat in ((-121.8853, 37.3375), (-122.1430, 37.4419), (-121.9886, 37.5485), (-122.4075, 37.7880),
                     (-122.2724, 37.8053)):
        assert not in_water(m, xz(lon, lat)), (lon, lat)


def test_lakes_and_reservoirs(m):
    # the Crystal Springs reservoirs and San Andreas Lake, along I-280 (USGS GNIS); Lake Merritt (C02)
    named = {f["properties"].get("name"): f for f in m.by["water"]}
    for name, lon, lat in (("Upper Crystal Springs Reservoir", -122.3260, 37.4960),
                           ("Lower Crystal Springs Reservoir", -122.3570, 37.5300),
                           ("San Andreas Lake", -122.4180, 37.5900), ("Lake Merritt", -122.2590, 37.8020)):
        f = named.get(name)
        assert f, name
        assert any(min(math.dist(xz(lon, lat), q) for q in poly[0]) < 1500 or geo.point_in_polygon(xz(lon, lat), poly)
                   for poly in polys(f["geometry"])), name


def test_parks_and_places(m):
    parks = [f for f in m.by["area"] if f["properties"].get("area") == "park"]
    assert len(parks) > 3000
    gg = [f for f in parks if f["properties"].get("name") == "Golden Gate Park"]
    assert gg and gg[0]["properties"]["area_m2"] > 3e6  # about 4.1 km2
    places = {f["properties"]["name"] for f in m.by["place"]}
    assert {"San Francisco", "Oakland", "San Jose", "Palo Alto", "Fremont", "Hayward", "Sunnyvale"} <= places


def test_every_feature_names_its_city(m):
    for k, fs in m.by.items():
        for f in fs:
            p = f["properties"]
            if k == "water" and p.get("water") == "sea":
                continue
            assert p.get("city"), (k, p)


# ---- stage 2: freeways and interchanges ----

def _refs(p):
    return [r.strip() for r in str(p.get("ref") or "").split(";") if r.strip()]


def test_named_freeways_connected_end_to_end(m):
    """Each freeway the spec names is on the map and its ways form one connected piece of the freeway network
 (freeways, highways and ramps, and the surface streets that carry the same route number)."""
    need(m, 2)
    for ref in FREEWAYS:
        mine = [f for f in m.by["roadway"] + m.by["street"] if ref in _refs(f["properties"])]
        assert sum(f["properties"]["length_m"] for f in mine) > 5000, ref
        net = m.by["roadway"] + [f for f in m.by["street"] if ref in _refs(f["properties"])]
        parent = list(range(len(net)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        at = defaultdict(list)
        for i, f in enumerate(net):
            for q in f["geometry"]["coordinates"]:
                at[(round(q[0]), round(q[1]))].append(i)
        for ids in at.values():
            for j in ids[1:]:
                parent[find(j)] = find(ids[0])
        pieces = Counter(find(i) for i, f in enumerate(net) if ref in _refs(f["properties"]))
        assert len(pieces) == 1, (ref, len(pieces))


# each named freeway's two ends within the area: where it begins or ends (its junctions, from Caltrans' route
# descriptions) or where it leaves the outline; lon, lat, each to within 3 km
ENDS = {
    "US 101": ((-122.4194, 37.7750), (-121.7450, 37.2200)),   # Van Ness and Market, San Francisco; Coyote Valley
    "I 280": ((-122.3940, 37.7760), (-121.8528, 37.3386)),    # King Street, San Francisco; US 101, San Jose
    "I 880": ((-122.2950, 37.8260), (-121.9460, 37.3170)),    # the MacArthur Maze; I-280 and SR 17, San Jose
    "I 680": ((-121.8528, 37.3386), (-121.9300, 37.5600)),    # US 101, San Jose; Mission Pass, Fremont
    "I 80": ((-122.4050, 37.7720), (-122.3000, 37.8400)),     # US 101, San Francisco; Emeryville's edge
    "I 580": ((-122.2950, 37.8260), (-122.0700, 37.7000)),    # the MacArthur Maze; Castro Valley
    "I 238": ((-122.1370, 37.6890), (-122.0930, 37.7000)),    # I-880, San Leandro; I-580, Castro Valley
    "CA 85": ((-122.0800, 37.4100), (-121.8000, 37.2500)),    # US 101, Mountain View; US 101, south San Jose
    "CA 87": ((-121.9300, 37.3700), (-121.8600, 37.2500)),    # US 101, San Jose; SR 85, south San Jose
    "CA 92": ((-122.3450, 37.5170), (-122.1000, 37.6350)),    # I-280, San Mateo; Hayward
    "CA 84": ((-122.2100, 37.4800), (-122.0500, 37.5200)),    # US 101, Redwood City; Newark
    "CA 237": ((-122.0700, 37.3900), (-121.9100, 37.4300)),   # Mountain View; I-880, Milpitas
    "CA 17": ((-121.9400, 37.3200), (-121.9800, 37.2100)),    # I-280, San Jose; Los Gatos, leaving the outline
}


def test_named_freeways_reach_their_ends(m):
    """Each named freeway runs between its two ends, each direction in one piece of its own ways and the ramps
 between them (so a route cut halfway fails; some of its ways at big interchanges carry no route number in OSM,
 and the ramps there join them)."""
    need(m, 2)
    ramps = [f for f in m.by["roadway"] if f["properties"]["road"] == "ramp"]
    for ref, ends in ENDS.items():
        mine = [f for f in m.by["roadway"] + m.by["street"] if ref in _refs(f["properties"])]
        for lon, lat in ends:
            q = xz(lon, lat)
            assert min(geo.dist_point_polyline(q, f["geometry"]["coordinates"]) for f in mine) < 3000, (ref, lon, lat)
        net = mine + ramps
        parent = list(range(len(net)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        at = defaultdict(list)
        for i, f in enumerate(net):
            for q in f["geometry"]["coordinates"]:
                at[(round(q[0]), round(q[1]))].append(i)
        for ids in at.values():
            for j in ids[1:]:
                parent[find(j)] = find(ids[0])
        pieces = Counter()
        lines = defaultdict(list)
        for i in range(len(mine)):
            pieces[find(i)] += mine[i]["properties"]["length_m"]
            lines[find(i)].append(mine[i]["geometry"]["coordinates"])
        # one piece, or two (the two directions, which may meet only through another route), hold nearly all of it,
        # and each runs from one end to the other
        big = [k for k, v in pieces.items() if v > 0.15 * sum(pieces.values())]
        assert len(big) <= 2 and sum(pieces[k] for k in big) > 0.97 * sum(pieces.values()), \
            (ref, sorted(pieces.values(), reverse=True)[:4])
        for k in big:
            for lon, lat in ends:
                assert min(geo.dist_point_polyline(xz(lon, lat), c) for c in lines[k]) < 3000, (ref, k, lon, lat)




def test_every_freeway_runs_one_way_with_lanes(m):
    need(m, 2)
    for f in m.by["roadway"]:
        p = f["properties"]
        assert p["lanes"] >= 1 and p["heading"] in ("northbound", "southbound", "eastbound", "westbound"), p
        if p["one_way"]:
            assert (p["lanes_forward"] == 0) != (p["lanes_backward"] == 0) and p["lanes"] == \
                p["lanes_forward"] + p["lanes_backward"], p
    fw = [f for f in m.by["roadway"] if f["properties"]["road"] == "freeway"]
    assert sum(f["properties"]["one_way"] for f in fw) / len(fw) > 0.99


def _over_water(m, f, step=100.0):
    c = f["geometry"]["coordinates"]
    pts = [c[0]]
    for a, b in zip(c, c[1:]):
        n = max(1, int(math.dist(a, b) // step))
        pts += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
    return sum(in_water(m, q) for q in pts) * step


def test_dumbarton_bridge(m):
    # the Dumbarton Bridge (SR 84), 2.6 km (8,600 ft) between Menlo Park (37.4849 N 122.1442 W, its west toll
    # plaza side) and Newark (37.5136 N 122.0857 W); four lanes... its centre about 37.5070 N 122.1150 W
    need(m, 2)
    br = [f for f in m.by["roadway"] if "Dumbarton" in (f["properties"].get("name") or "") and f["properties"]["bridge"]]
    assert br and all("CA 84" in _refs(f["properties"]) for f in br)
    assert {f["properties"]["heading"] for f in br} >= {"eastbound", "westbound"} or len(br) >= 2
    mid = xz(-122.1150, 37.5070)
    assert min(geo.dist_point_polyline(mid, f["geometry"]["coordinates"]) for f in br) < 800
    assert max(sum(_over_water(m, f) for f in br if f["properties"]["heading"] == h)
               for h in {f["properties"]["heading"] for f in br}) > 1500


def test_san_mateo_bridge(m):
    # the San Mateo-Hayward Bridge (SR 92), about 11.3 km (7 miles) from Foster City to Hayward, mostly over water;
    # its high span near the San Mateo shore, 37.5850 N 122.2500 W
    need(m, 2)
    br = [f for f in m.by["roadway"] if "San Mateo" in (f["properties"].get("name") or "") and f["properties"]["bridge"]]
    assert br and all("CA 92" in _refs(f["properties"]) for f in br)
    for h in {f["properties"]["heading"] for f in br}:
        L = sum(f["properties"]["length_m"] for f in br if f["properties"]["heading"] == h)
        assert 9000 < L < 13000, (h, L)
        assert sum(_over_water(m, f) for f in br if f["properties"]["heading"] == h) > 8000
    assert min(geo.dist_point_polyline(xz(-122.2500, 37.5850), f["geometry"]["coordinates"]) for f in br) < 1500


def test_101_280_interchange_in_san_jose(m):
    # where I-280 ends at US 101 and becomes I-680, east San Jose, about 37.3386 N 121.8528 W (Caltrans)
    need(m, 2)
    ic = [f for f in m.by["interchange"] if any("101" in r for r in f["properties"]["freeways"]) and
          any("280" in r or "680" in r for r in f["properties"]["freeways"])]
    assert ic
    near = min(ic, key=lambda f: math.dist(f["geometry"]["coordinates"], xz(-121.8528, 37.3386)))
    assert math.dist(near["geometry"]["coordinates"], xz(-121.8528, 37.3386)) < 800
    assert near["properties"]["freeway_to_freeway"] and near["properties"]["ramps"] >= 6


def test_bay_bridge_still_c02s(m):
    need(m, 2)
    decks = Counter(f["properties"].get("deck") for f in m.by["roadway"] if f["properties"].get("c02"))
    assert decks["upper"] >= 4 and decks["lower"] >= 3 and decks["side by side"] >= 2


def test_interchanges_and_exits(m):
    need(m, 2)
    assert len(m.by["interchange"]) > 250
    assert sum(f["properties"]["freeway_to_freeway"] for f in m.by["interchange"]) > 30
    assert len(m.by["exit"]) > 800


# ---- stage 3: all other roads ----

def test_every_road_has_a_direction(m):
    need(m, 3)
    for f in m.by["street"]:
        p = f["properties"]
        assert p["lanes_forward"] + p["lanes_backward"] >= 1 and isinstance(p["one_way"], bool), p
        if p["one_way"]:
            assert (p["lanes_forward"] == 0) != (p["lanes_backward"] == 0), p
    km = sum(f["properties"]["length_m"] for f in m.by["street"] + m.by["roadway"]) / 1000
    assert km > 15000  # every public road round the bay: about 24,000 km


def test_streets_of_the_south_bay(m):
    need(m, 3)
    names = {f["properties"]["name"] for f in m.by["street"] if f["properties"].get("city") == "San Jose"}
    for want in ("SANTA CLARA ST", "1ST ST", "ALMADEN BLVD", "SAN CARLOS ST", "STEVENS CREEK BLVD"):
        assert any(n == want or n.endswith(" " + want) for n in names), want  # OSM's "West Santa Clara Street"
    ecr = [f for f in m.by["street"] if f["properties"].get("name") == "EL CAMINO REAL"]
    assert sum(f["properties"]["length_m"] for f in ecr) > 50000  # San Francisco's edge to Santa Clara and back


def test_signals_and_stop_signs_everywhere(m):
    need(m, 3)
    sig = Counter(f["properties"].get("city") for f in m.by["signal"])
    stop = Counter(f["properties"].get("city") for f in m.by["stop_sign"])
    for city in ("San Jose", "Palo Alto", "Fremont", "San Mateo", "Hayward", "San Francisco", "Oakland"):
        assert sig[city] > 20, city
    assert sum(stop.values()) > 10000 and sum(sig.values()) > 5000
    # a signal at 1st and Santa Clara Streets, San Jose (37.3363 N 121.8905 W)
    assert min(math.dist(xz(-121.8905, 37.3363), f["geometry"]["coordinates"]) for f in m.by["signal"]) < 40


def test_ground_heights_on_roads(m):
    need(m, 3)
    # I-280 by the Crystal Springs reservoirs runs high (about 130 m) and the Bayshore Freeway in San Mateo
    # (37.5570 N 122.2990 W) low, by the bay; every road carries its ground heights
    for f in m.by["street"][:20000] + m.by["roadway"]:
        assert "elev_m" in f["properties"] and len(f["properties"]["elev_m"]) == len(f["geometry"]["coordinates"])
    i280 = [f["properties"]["ground_mean_m"] for f in m.by["roadway"] if "I 280" in _refs(f["properties"]) and
            geo.dist_point_polyline(xz(-122.3480, 37.5200), f["geometry"]["coordinates"]) < 1500]
    b101 = [f["properties"]["ground_mean_m"] for f in m.by["roadway"] if "US 101" in _refs(f["properties"]) and
            geo.dist_point_polyline(xz(-122.2990, 37.5570), f["geometry"]["coordinates"]) < 1000]
    assert i280 and b101 and min(i280) > 80 and max(b101) < 20


# ---- stage 4: buildings ----

def _named(m, text, lon, lat, r):
    q = xz(lon, lat)
    out = []
    for f in m.by["footprint"]:
        if text in (f["properties"].get("name") or ""):
            c = polys(f["geometry"])[0][0]
            if geo.point_in_polygon(q, polys(f["geometry"])[0]) or min(math.dist(q, p) for p in c) < r:
                out.append(f)
    return out


def test_san_jose_city_hall(m):
    # San Jose City Hall, 200 E Santa Clara St, 37.3376 N 121.8852 W: its 18-storey tower (Richard Meier, 2005)
    need(m, 4)
    f = _named(m, "City Hall", -121.8852, 37.3376, 150)
    assert f, "no footprint named City Hall at San Jose City Hall"
    assert any(g["properties"]["city"] == "San Jose" for g in f)
    # its tower is an OSM building part with its own height; the footprint carries the tallest part's
    assert max(g["properties"]["height_max_m"] for g in f) > 50


def test_stanford_main_quad(m):
    # Stanford's Main Quad, 37.4274 N 122.1697 W, about 200 by 180 m round its courtyard, Memorial Church on its
    # south side (37.4268 N 122.1703 W); OSM draws the whole Quad, the church with it, as one building
    need(m, 4)
    quad = _named(m, "Main Quad", -122.1697, 37.4274, 150)
    assert quad
    p = quad[0]["properties"]
    assert 20000 < p["area_m2"] < 45000 and p["city"].startswith("Santa Clara County"), p  # Stanford is unincorporated
    ring = polys(quad[0]["geometry"])[0][0]
    church = xz(-122.1703, 37.4268)
    assert geo.point_in_polygon(church, polys(quad[0]["geometry"])[0]) or min(math.dist(church, q) for q in ring) < 40
    assert p["colour_source"].endswith("(named colour, softened)")  # its red tile roofs, as a terracotta


def test_oakland_city_hall_from_c02(m):
    need(m, 4)
    f = _named(m, "City Hall", -122.2724, 37.8053, 60)
    assert f and f[0]["properties"].get("c02") and 85 < f[0]["properties"]["height_max_m"] < 110


def test_buildings_everywhere(m):
    need(m, 4)
    n = m.n["footprint"]
    assert n > 1_000_000  # about 1.25 million round the bay
    c = m.header["counts"]
    # San Francisco's are DataSF's (all of the city's footprint rows on the map, C02's included)
    rows = json.loads((REGION / "provenance.json").read_text())["sources"]["datasf_building_footprints.json"]["rows"]
    assert c["footprints_datasf_region"] + m.header["c02_counts"]["footprints_datasf"] > 0.97 * rows


# ---- stage 5: street things and dots ----

def test_trees_only_where_the_data_is_good(m):
    need(m, 5)
    parts = m.header["patch"]["parts"]
    for f in m.by["marker"]:
        if f["properties"]["marker"] == "tree":
            assert any(geo.inside_or_near(f["geometry"]["coordinates"], p["ring_xz"], 30) for p in parts)


def test_people_and_cars_in_the_downtowns(m):
    need(m, 5)
    # in C02's parts and San Jose's downtown; C02 placed some on the pavements of streets it kept whole past its
    # parts' edges (up to about 400 m out), so they are allowed 500 m
    rings = [p["ring_xz"] for p in m.header["patch"]["parts"]] + [d["ring_xz"] for d in m.header["downtowns"]]
    cities = Counter()
    for f in m.by["marker"]:
        p = f["properties"]
        if p["marker"] in ("person", "car"):
            assert any(geo.inside_or_near(f["geometry"]["coordinates"], r, 500) for r in rings), p
            cities[p.get("city")] += 1
    assert set(cities) == {"San Francisco", "Oakland", "San Jose"}
    sj = [d["ring_xz"] for d in m.header["downtowns"] if d["id"] == "san_jose"][0]
    mine = [f for f in m.by["marker"] if str(f["properties"].get("id", "")).startswith("san_jose-")]
    assert len(mine) == 1000  # 600 people and 400 cars, on streets whose middle is in the downtown
    assert sum(geo.point_in_ring(f["geometry"]["coordinates"], sj) for f in mine) > 950
