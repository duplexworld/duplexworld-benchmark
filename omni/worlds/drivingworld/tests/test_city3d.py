# offline tests of the Bay Area in 3D (C04), from the built tiles, the frozen release and known places
"""The 3D city is built by scripts/build_city3d.py into experiments/world/city3d/data/ (not in git; minutes to build,
so the tests do not rebuild it); with nothing built here (another machine) they are skipped, and a stage not yet
built skips its tests. The page's own tests (the walker on Market Street, tiles loading as the camera flies, picture
times) are Playwright's, in web/tests/.

Expected values come from independent sources: the frozen 2D release itself (its footprints, its roads' tags),
Wikipedia's coordinates and heights (read), never from the 3D build's own code. The projection is PROJ's
(tests/data/frame_reference.json says which), via pyproj in the tools environment.
"""
from __future__ import annotations

import gzip
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config  # noqa: E402

CFG = config.load()
PAGE = config.path("city3d_page", CFG)
DATA = PAGE / "data"
INDEX = DATA / "index.json"
REF = json.loads((ROOT / "tests" / "data" / "frame_reference.json").read_text())

pytestmark = pytest.mark.skipif(not INDEX.exists(), reason="the 3D city is not built here (scripts/build_city3d.py)")

# Wikipedia's coordinates (read) and published heights
PLACES = {
    "russian_hill": (-122.4198, 37.8018),
    "twin_peaks": (-122.4477, 37.7544),   # Twin Peaks, 922 ft (281 m)
    "nob_hill": (-122.4161, 37.7930),
    "sj_city_hall": (-121.8861, 37.3378),  # tower 285 ft (87 m)
    "oakland_city_hall": (-122.2725, 37.8053),  # 320 ft (98 m)
    "ferry_building": (-122.3937, 37.7955),
    "main_quad": (-122.17028, 37.42750),
}


@pytest.fixture(scope="module")
def index():
    return json.loads(INDEX.read_text())


@pytest.fixture(scope="module")
def frame():
    from pyproj import Transformer
    return Transformer.from_crs("EPSG:4326", REF["proj"], always_xy=True)


def xz(frame, lonlat):
    e, n = frame.transform(*lonlat)
    return float(e), -float(n)


def read_tile(path: Path):
    b = path.read_bytes()
    n = int(np.frombuffer(b[:4], dtype=np.uint32)[0])
    return json.loads(b[4:4 + n]), b[4 + n:]


def tile_at(index, x, z):
    for t in index["tiles"]:
        x0, z0, x1, z1 = t["box"]
        if x0 <= x < x1 and z0 <= z < z1:
            return t
    return None


def ground(index, x, z) -> float:
    """The built ground's height at a point: the tile's heightfield (int16 cm), bilinear, read here on its own."""
    t = tile_at(index, x, z)
    h, buf = read_tile(DATA / "tiles" / str(t["t"][0]) / f"{t['t'][1]}_{t['t'][2]}.bin")
    e = h["sections"]["heights"]
    cm = np.frombuffer(buf, dtype=np.int16, count=e["nx"] * e["nz"], offset=e["offset"]).reshape(e["nz"], e["nx"])
    u, v = (x - e["x0"]) / e["cell"], (z - e["z0"]) / e["cell"]
    i, k = int(u), int(v)
    fu, fv = u - i, v - k
    q = cm[k:k + 2, i:i + 2].astype(float) / 100
    return float((q[0, 0] * (1 - fu) + q[0, 1] * fu) * (1 - fv) + (q[1, 0] * (1 - fu) + q[1, 1] * fu) * fv)


@pytest.fixture(scope="module")
def release():
    """The frozen release's features this file checks against: named footprints and parts, the roadways."""
    man = json.loads((config.path("releases", CFG) / CFG["city3d"]["release"] / "manifest.json").read_text())
    path = config.path("releases", CFG) / CFG["city3d"]["release"] / "map2d_bayarea.ndjson.gz"
    out = {"named": [], "roadway": [], "interchange": [], "market": [], "fourth": [], "water": [], "manifest": man}
    with gzip.open(path, "rt") as f:
        f.readline()
        for line in f:
            if '"kind":"roadway"' in line:
                out["roadway"].append(json.loads(line))
            elif '"kind":"interchange"' in line:
                out["interchange"].append(json.loads(line))
            elif '"kind":"street"' in line and '"name":"MARKET ST"' in line:
                out["market"].append(json.loads(line)["geometry"]["coordinates"])
            elif '"kind":"street"' in line and '"name":"04TH ST"' in line:
                out["fourth"].append(json.loads(line)["geometry"]["coordinates"])
            elif '"kind":"water"' in line and "Crystal Springs" in line:
                out["water"].append(json.loads(line))
            elif ('"kind":"footprint"' in line or '"kind":"part"' in line) and '"name":"' in line:
                out["named"].append(json.loads(line))
    return out


@pytest.fixture(scope="module")
def market(release):
    """Market Street and 4th Street's crossing on the frozen map (its own centre lines)."""
    from shapely.geometry import LineString
    for a in release["market"]:
        for b in release["fourth"]:
            x = LineString(a).intersection(LineString(b))
            if not x.is_empty:
                p = x.representative_point()
                return p.x, p.y
    raise AssertionError("Market and 4th cross on the map")


# ---- the source and the build ---------------------------------------------------------------------------------------
def test_built_from_the_checked_release_copy(index):
    man = json.loads((config.path("releases", CFG) / CFG["city3d"]["release"] / "manifest.json").read_text())
    assert index["release"]["name"] == man["release"] == CFG["city3d"]["release"]
    assert index["release"]["sha256"] == man["files"]["map2d_bayarea.ndjson.gz"]["sha256"]
    copy = config.path("release_copy", CFG) / man["release"]
    import hashlib
    for name, f in man["files"].items():
        h = hashlib.sha256((copy / name).read_bytes()).hexdigest()
        assert h == f["sha256"], name


def test_3d_code_reads_no_2d_map_code_and_no_other_world():
    for p in list((ROOT / "src" / "city3d").glob("*.py")) + [ROOT / "scripts" / "build_city3d.py"]:
        text = p.read_text()
        for m in re.finditer(r"^\s*(?:from|import)\s+([\w.]+)", text, re.M):
            mod = m.group(1)
            assert not mod.startswith("californiaworld") or mod == "californiaworld", (p, mod)
            assert "nycworld" not in mod, (p, mod)
        # from the 2D map's package only its config (paths and settings), never its map code
        for names in re.findall(r"^\s*from\s+californiaworld\s+import\s+(.+)$", text, re.M):
            assert [n.strip() for n in names.split("#")[0].split(",")] == ["config"], (p, names)
    for p in (ROOT / "web" / "src").rglob("*.js"):
        text = p.read_text()
        assert "../nycworld" not in text and "/nycworld/" not in text, p
        for m in re.finditer(r'from\s+"(\.[^"]+)"', text):
            assert (p.parent / m.group(1)).resolve().is_relative_to(ROOT / "web"), (p, m.group(1))




def test_every_listed_tile_exists_with_its_box(index):
    assert index["stage"]["n"] >= 1
    assert len(index["tiles"]) > 5000 and len(index["mid"]) > 600 and len(index["far"]) > 40
    sizes = {t["box"][2] - t["box"][0] for t in index["tiles"]}
    assert sizes == {512.0, 2048.0}, "about 500 m in the cities, larger outside"
    for t in index["tiles"][::97] + index["tiles"][-3:]:
        h, _ = read_tile(DATA / "tiles" / str(t["t"][0]) / f"{t['t'][1]}_{t['t'][2]}.bin")
        assert h["box"] == t["box"] and "heights" in h["sections"] and "ground" in h["sections"]


def test_the_tile_set_is_under_20_gb(index):
    total = sum(p.stat().st_size for p in DATA.rglob("*") if p.is_file())
    assert total < 20e9
    assert abs(total - index["bytes"]) < 0.01 * total + 1e6


def test_downtown_tiles_are_512_m(index, frame):
    for place in ("sj_city_hall", "oakland_city_hall", "ferry_building"):
        t = tile_at(index, *xz(frame, PLACES[place]))
        assert t["box"][2] - t["box"][0] == 512.0, place


# ---- stage 1: the ground --------------------------------------------------------------------------------------------
def test_san_francisco_hills_show(index, frame, market):
    m = ground(index, *market)
    assert m < 25, "Market Street at 4th lies low (about 10 m)"
    assert ground(index, *xz(frame, PLACES["russian_hill"])) > m + 50, "the top of Russian Hill over Market Street"
    assert ground(index, *xz(frame, PLACES["nob_hill"])) > m + 50
    assert ground(index, *xz(frame, PLACES["twin_peaks"])) > 230, "Twin Peaks, 281 m"


def _ground_vertices(index, x, z, r, section="ground"):
    """The built ground mesh's (or another section's) vertices (absolute plan metres) within r metres of a point,
 with their colours."""
    t = tile_at(index, x, z)
    h, buf = read_tile(DATA / "tiles" / str(t["t"][0]) / f"{t['t'][1]}_{t['t'][2]}.bin")
    e = h["sections"][section]
    P = np.frombuffer(buf, dtype=np.float32, count=e["vertices"] * 3, offset=e["positions"]).reshape(-1, 3).astype(float)
    P += [h["origin"][0], 0, h["origin"][1]]
    C = np.frombuffer(buf, dtype=np.uint8, count=e["vertices"] * 4, offset=e["colours"]).reshape(-1, 4).astype(int)
    near = np.hypot(P[:, 0] - x, P[:, 2] - z) < r
    return P[near], C[near]


def test_the_bay_and_a_reservoir_are_water(index, frame, release):
    for lonlat in ((-122.36, 37.80), (-122.20, 37.60)):  # between San Francisco and Yerba Buena; off San Mateo
        P, C = _ground_vertices(index, *xz(frame, lonlat), 60)
        assert len(P) and (C[:, 2] > C[:, 0] + 20).mean() > 0.9, lonlat  # blue, not the land's beige
        assert np.abs(P[:, 1]).max() < 2.0
    # the Crystal Springs reservoirs (OSM, on the frozen map) lie flat
    from shapely.geometry import shape
    lakes = sorted(release["water"], key=lambda f: -(f["properties"].get("area_m2") or 0))
    assert lakes, "Crystal Springs on the map"
    q = shape(lakes[0]["geometry"]).representative_point()
    P, C = _ground_vertices(index, q.x, q.y, 80)
    wet = C[:, 2] > C[:, 0] + 20
    assert wet.sum() > 10 and np.ptp(P[wet, 1]) < 0.5


def test_spots_are_placed(index):
    ids = {s["id"]: s for s in index["spots"]}
    assert set(ids) == {"market-4th", "russian-hill", "bay-bridge", "oakland", "san-jose", "above-sf"}
    for s in ids.values():
        assert "xz" in s, s["id"]


# ---- stage 2: roads ---------------------------------------------------------------------------------------------------
needs2 = pytest.mark.skipif(not INDEX.exists() or json.loads(INDEX.read_text())["stage"]["n"] < 2, reason="stage 2")
needs3 = pytest.mark.skipif(not INDEX.exists() or json.loads(INDEX.read_text())["stage"]["n"] < 3, reason="stage 3")


@pytest.fixture(scope="module")
def levels():
    return json.loads((DATA / "levels.json").read_text())


def _seg_cross(a, b, c, d):
    """Where segments ab and cd cross: (t along ab, u along cd), or None."""
    r, s = b - a, d - c
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-9:
        return None
    t = ((c - a)[0] * s[1] - (c - a)[1] * s[0]) / den
    u = ((c - a)[0] * r[1] - (c - a)[1] * r[0]) / den
    return (t, u) if 0 < t < 1 and 0 < u < 1 else None


@needs2
def test_bay_bridge_upper_deck_above_lower_across_the_bay(release, levels):
    # the frozen map tags the west span's decks: westbound on top, eastbound below; each runs that way
    decks = [f for f in release["roadway"] if f["properties"].get("bridge_name") == "San Francisco-Oakland Bay Bridge"
             and f["properties"].get("deck") in ("upper", "lower") and f["properties"].get("bridge")]
    assert decks
    for f in decks:
        p, c = f["properties"], np.asarray(f["geometry"]["coordinates"])
        if len(c) < 20:
            continue  # the ramps at the ends
        assert p["heading"] == ("westbound" if p["deck"] == "upper" else "eastbound"), p
        assert (c[-1, 0] - c[0, 0] < 0) == (p["deck"] == "upper"), "westbound runs to the west"
    # each deck's solved road by its first vertex (C05 lays the stacked decks on one line: within 5 m of the map's)
    built = list(levels.values())
    firsts = np.array([L["xz"][0] for L in built], dtype=float)

    def solved(c0):
        d = np.hypot(firsts[:, 0] - c0[0], firsts[:, 1] - c0[1])
        assert d.min() < 5.0, c0
        return built[int(d.argmin())]
    pick = lambda deck: [solved(f["geometry"]["coordinates"][0]) for f in decks if f["properties"]["deck"] == deck]
    uppers, lowers = pick("upper"), pick("lower")
    U = np.concatenate([np.c_[np.asarray(L["xz"]), np.asarray(L["y"])] for L in uppers])
    W = np.concatenate([np.c_[np.asarray(L["xz"]), np.asarray(L["y"])] for L in lowers])
    # the west span over the water: from the San Francisco shore to Yerba Buena Island
    span = U[(U[:, 0] > 1900) & (U[:, 0] < 3300)]
    assert len(span) > 100
    pairs = 0
    for x, z, y in span:
        d = np.hypot(W[:, 0] - x, W[:, 1] - z)
        j = int(d.argmin())
        if d[j] < 25:
            assert y > W[j, 2] + 5, (x, z, y, W[j, 2])
            pairs += 1
    assert pairs > 100
    assert span[:, 2].max() > 60, "the west span's deck stands high over the water (67 m clearance, Coast Pilot 7)"


@needs2
def test_a_101_280_flyover_stands_above_the_road_it_crosses(release, levels):
    """In the interchanges the frozen map names as joining US 101 and I-280 (Alemany in San Francisco, San Jose's with
 I-680): a roadway the map tags as a bridge on a higher layer, where it crosses a lower roadway in plan, stands at
 least 4 m over it."""
    def refs(f):
        return str(f["properties"].get("ref") or "") + " " + str(f["properties"].get("name") or "")
    rws = release["roadway"]
    hubs = [f["geometry"]["coordinates"] for f in release["interchange"]
            if {"US 101", "I 280"} <= set(f["properties"].get("freeways") or [])]
    assert hubs, "the map names a US 101 and I-280 interchange"
    found = []
    for f in rws:
        p = f["properties"]
        if not (p.get("bridge") and (p.get("layer") or 0) >= 1):
            continue
        cx, cz = np.asarray(f["geometry"]["coordinates"]).mean(0)
        if any(math.hypot(cx - hx, cz - hz) < 1500 for hx, hz in hubs):
            found.append(f)
    assert found, "bridges in the 101 and 280 interchanges"
    # match the built levels to these roadways by their first point
    built = {(round(L["xz"][0][0], 1), round(L["xz"][0][1], 1)): L for L in levels.values()}
    checked = 0
    for f in found:
        c = np.asarray(f["geometry"]["coordinates"])
        L = built.get((round(float(c[0][0]), 1), round(float(c[0][1]), 1)))
        if L is None:
            continue
        P = np.asarray(L["xz"])
        Y = np.asarray(L["y"])
        for g in rws:
            q = g["properties"]
            if g is f or (q.get("layer") or 0) >= (f["properties"].get("layer") or 0) or q.get("tunnel"):
                continue
            d = np.asarray(g["geometry"]["coordinates"])
            if d[:, 0].max() < P[:, 0].min() or d[:, 0].min() > P[:, 0].max() or d[:, 1].max() < P[:, 1].min() or d[:, 1].min() > P[:, 1].max():
                continue
            Lg = built.get((round(float(d[0][0]), 1), round(float(d[0][1]), 1)))
            for i in range(len(P) - 1):
                for j in range(len(d) - 1):
                    hit = _seg_cross(P[i], P[i + 1], d[j], d[j + 1])
                    if not hit:
                        continue
                    y_top = Y[i] + (Y[i + 1] - Y[i]) * hit[0]
                    if Lg is not None:
                        Pg, Yg = np.asarray(Lg["xz"]), np.asarray(Lg["y"])
                        k = int(np.hypot(*(Pg - (d[j] + (d[j + 1] - d[j]) * hit[1])).T).argmin())
                        y_low = Yg[k]
                    else:
                        e = q.get("elev_m") or [0] * len(d)
                        y_low = e[j] + (e[j + 1] - e[j]) * hit[1]
                    assert y_top > y_low + 4.0, (refs(f), refs(g), y_top, y_low)
                    checked += 1
    assert checked >= 3


@needs2
def test_walk_networks_in_the_three_downtowns(index):
    w = index["walk"]
    assert {d["id"] for d in w["downtowns"]} == {"san_francisco", "oakland", "san_jose"}
    for d in w["downtowns"]:
        assert (DATA / "walk" / d["file"]).exists()
        assert d["cells"]["pavement"] * 0.25 > 50_000, d["id"]  # square metres of pavement
        assert d["cells"]["crosswalk"] > 1000, d["id"]


@needs2
def test_roads_and_lanes_drawn_near_market_street(index, market):
    t = tile_at(index, *market)
    h, _ = read_tile(DATA / "tiles" / str(t["t"][0]) / f"{t['t'][1]}_{t['t'][2]}.bin")
    assert h["sections"]["roads"]["triangles"] > 2000
    assert h["sections"]["lanes"]["triangles"] > 100


@needs2
def test_market_street_is_drawn_as_a_road_with_its_lane_lines(index, release, market):
    """Market Street is closed to private cars but is an asphalt road for buses, streetcars, taxis and bikes: its
 roadway near 4th Street is road grey (not the sandy colour of a path) and carries lane lines. Expected from the
 frozen map's own centre line of Market Street, 30 to 80 m from the crossing."""
    from shapely.geometry import LineString, Point
    line = min((LineString(c) for c in release["market"]), key=lambda g: g.distance(Point(*market)))
    s0 = line.project(Point(*market))
    pts = [line.interpolate(s) for s in np.arange(s0 - 80, s0 + 81, 10.0) if 30 <= abs(s - s0) and 0 < s < line.length]
    assert pts, "points on Market Street near 4th"
    road_r, lanes = [], 0
    for q in pts:
        P, C = _ground_vertices(index, q.x, q.y, 2.5, "roads")
        road_r += list(C[P[:, 1] < 30, 0])
        P, C = _ground_vertices(index, q.x, q.y, 4.0, "lanes")
        lanes += len(P)
    # the road's grey (#58565d) is about 25 in linear red, a path's sand (#bf9c78) about 133
    assert road_r and float(np.median(road_r)) < 60, f"Market Street's roadway is road grey ({np.median(road_r)})"
    assert lanes > 0, "lane lines on Market Street"


# ---- stage 3: buildings ---------------------------------------------------------------------------------------------
def _centroid(f):
    c = f["geometry"]["coordinates"]
    ring = np.asarray(c[0] if f["geometry"]["type"] == "Polygon" else c[0][0])
    return ring[:-1].mean(0)


@needs3
@pytest.mark.parametrize("name,place,tall", [
    ("City Hall Tower", "sj_city_hall", 80.0),           # San Jose City Hall's tower, 87 m (Wikipedia)
    ("Oakland City Hall", "oakland_city_hall", 90.0),    # 98 m (Wikipedia), its tower a part of the footprint
    ("San Francisco Ferry Building", "ferry_building", 12.0),
    ("Main Quad", "main_quad", 15.0),                    # its arcades and halls, two and three storeys
])
def test_known_places_stand_where_the_map_has_them(index, release, frame, name, place, tall):
    feats = [f for f in release["named"] if f["properties"]["kind"] == "footprint" and f["properties"].get("name") == name]
    assert feats, f"{name} on the frozen map"
    f = max(feats, key=lambda f: f["properties"].get("area_m2") or 0)
    cx, cz = _centroid(f)
    wx, wz = xz(frame, PLACES[place])
    assert math.hypot(cx - wx, cz - wz) < 250, "the map's building is at Wikipedia's coordinate"
    built = [b for b in index["named"] if b[1] == name]
    assert built, f"{name} in the 3D city"
    b = min(built, key=lambda b: math.hypot(b[2] - cx, b[3] - cz))
    assert math.hypot(b[2] - cx, b[3] - cz) < 40, (b, cx, cz)
    # its own built top (its tiers included) reaches the published height
    assert b[5] - b[4] >= tall, b


@needs2
def test_tunnels_are_cut_into_the_hill(index, levels, release):
    """At a tunnel's mouth the ground is cut open (no ground over the road within 3 m of its portal), and the hill
 stands over the middle of the Yerba Buena Island tunnel's two decks (the map tags them as tunnels with decks)."""
    long_ = [L for L in levels.values() if L["tunnel"] and len(L["xz"]) > 10]
    assert long_
    covered = 0
    for L in long_:
        xzs, ys = np.asarray(L["xz"]), np.asarray(L["y"])
        for end in (0, -1):
            x, z = xzs[end]
            P, _ = _ground_vertices(index, x, z, 15)
            d = np.hypot(P[:, 0] - x, P[:, 2] - z)
            mouth = P[d < 3]
            assert len(mouth) == 0 or (mouth[:, 1] < ys[end] + 0.5).all(), (x, z)
        j = len(ys) // 2
        if L["deck"] in ("upper", "lower") and ground(index, *xzs[j]) > ys[j] + 20:
            covered += 1
    assert covered >= 2


# ---- stage 5 and 6: street things, people and cars ----------------------------------------------------------------
needs5 = pytest.mark.skipif(not INDEX.exists() or json.loads(INDEX.read_text())["stage"]["n"] < 5, reason="stage 5")
needs6 = pytest.mark.skipif(not INDEX.exists() or json.loads(INDEX.read_text())["stage"]["n"] < 6, reason="stage 6")


@pytest.fixture(scope="module")
def counted():
    """The frozen release's own counts of the markers (its manifest, written when it was frozen)."""
    man = json.loads((config.path("releases", CFG) / CFG["city3d"]["release"] / "manifest.json").read_text())
    return man["map"]["by_kind"]


@needs5
def test_every_signal_sign_and_tree_of_the_map_stands(index, counted):
    things = json.loads((DATA / "things.json").read_text())["kinds"]
    assert len(things["signal"]) == counted["signal"]
    assert len(things["stop_sign"]) == counted["stop_sign"]
    assert len(things["give_way"]) == counted["give_way"]
    assert len(things["tree"]) == counted["marker:tree"]
    furniture = sum(len(v) for k, v in things.items() if k not in ("signal", "stop_sign", "give_way", "tree"))
    assert furniture == counted["marker:furniture"] - 4  # the release's 4 public telephones have no kit piece (Notes)


@needs5
def test_street_things_stand_on_the_ground(index):
    things = json.loads((DATA / "things.json").read_text())["kinds"]
    for kind in ("signal", "stop_sign", "tree", "bench"):
        for x, y, z, yaw in things[kind][::max(1, len(things[kind]) // 40)]:
            assert abs(y - (ground(index, x, z) + index["kerb_m"])) < 0.3, (kind, x, z, y)


@needs6
def test_still_people_and_cars_in_the_downtowns(index, counted):
    life = json.loads((DATA / "life.json").read_text())
    assert len(life["people"]) == counted["marker:person"]
    assert len(life["cars"]) == counted["marker:car"]
    # where the map put them: C02's three parts (downtown San Francisco, the bridge and its islands, Oakland) and
    # downtown San Jose (the release's header names their outlines)
    with gzip.open(config.path("releases", CFG) / CFG["city3d"]["release"] / "map2d_bayarea.ndjson.gz", "rt") as f:
        header = json.loads(f.readline())["header"]
    rings = [p["ring_xz"] for p in header["patch"]["parts"]] + [d["ring_xz"] for d in header["downtowns"]]
    boxes = [(min(x for x, z in r), min(z for x, z in r), max(x for x, z in r), max(z for x, z in r)) for r in rings]
    near = lambda p: any(b[0] - 500 <= p[0] <= b[2] + 500 and b[1] - 500 <= p[1] <= b[3] + 500 for b in boxes)
    assert all(near(p["at"]) for p in life["people"])
    in_walk = [d["box"] for d in index["downtowns"]]
    assert sum(any(b[0] <= p["at"][0] <= b[2] and b[1] <= p["at"][1] <= b[3] for b in in_walk) for p in life["people"]) > 1500
    # cars on the Bay Bridge's decks stand on their deck, high over the water
    decks = [c for c in life["cars"] if c.get("deck") in ("upper", "lower") and 1900 < c["at"][0] < 3300]
    assert decks and all(c["y"] > 40 for c in decks)


