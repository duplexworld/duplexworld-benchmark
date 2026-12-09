# the real Midtown in 3D: the frozen release, the ground's height, the doors
"""The 3D city's build (scripts/build_city3d.py into web/public/real/) checked against sources outside the build: the
frozen release's manifest in git, NYC's own survey of each building's ground height (the footprints' ``ground_m``,
which the build never reads) and the frozen map's task features for the doors. Skipped where the city is not built
on this machine."""
import functools
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from conftest import WORLD

from pedestrianworld.sim.paths import world_path

DATA = world_path(WORLD, "city3d_data")
INDEX = DATA / "index.json"
built = pytest.mark.skipif(not INDEX.exists(), reason="the real Midtown is not built (scripts/build_city3d.py)")


def index() -> dict:
    return json.loads(INDEX.read_text())


def release() -> dict:
    name = index()["release"]["name"]
    return json.loads((world_path(WORLD, "release_copy") / name / "midtown.geojson").read_text())


def heights():
    hf = index()["heightfield"]
    cm = np.frombuffer((DATA / hf["file"]).read_bytes(), dtype="<i2").reshape(hf["nz"], hf["nx"]) / 100.0

    def at(x, z):
        u = np.clip((np.asarray(x) - hf["x0"]) / hf["cell"], 0, hf["nx"] - 1.000001)
        v = np.clip((np.asarray(z) - hf["z0"]) / hf["cell"], 0, hf["nz"] - 1.000001)
        i, k = np.floor(u).astype(int), np.floor(v).astype(int)
        fu, fv = u - i, v - k
        return (cm[k, i] * (1 - fu) + cm[k, i + 1] * fu) * (1 - fv) + (cm[k + 1, i] * (1 - fu) + cm[k + 1, i + 1] * fu) * fv
    return at


def test_release_manifest_in_git_names_the_tag_it_was_built_from():
    """The release the city is raised from is a cut of a larger frozen map and names its parent by sha256."""
    m = json.loads((WORLD.path("releases") / "map2d" / "manifest.json").read_text())
    assert m["release"] == "map2d"
    assert m["parent"]["release"] == "map2d-v2" and m["parent"]["sha256"].startswith("8165a23fcf885387")
    assert set(m["files"]) == {"midtown.geojson", "sources_patch.json", "sources_corridor.json", "sources_lanes.json"}
    frozen = world_path(WORLD, "releases") / "map2d" / "midtown.geojson"
    if frozen.exists():
        assert hashlib.sha256(frozen.read_bytes()).hexdigest() == m["files"]["midtown.geojson"]["sha256"]


@built
def test_the_3d_city_is_raised_from_a_copy_of_the_release():
    ix = index()
    m = json.loads((WORLD.path("releases") / ix["release"]["name"] / "manifest.json").read_text())
    copy = world_path(WORLD, "release_copy") / ix["release"]["name"] / "midtown.geojson"
    assert hashlib.sha256(copy.read_bytes()).hexdigest() == m["files"]["midtown.geojson"]["sha256"]
    assert "experiments" not in ix["release"]["copy"]


@built
def test_ground_height_agrees_with_the_city_survey_of_each_buildings_ground():
    """NYC's Building Footprints survey each building's ground elevation; the DEM the 3D ground comes from is a
 separate survey (USGS 3DEP). The two agree to well under a metre for most of Midtown's buildings."""
    at = heights()
    diffs = []
    for f in release()["features"]:
        p = f["properties"]
        if p["kind"] != "footprint" or p.get("ground_m") is None:
            continue
        g = f["geometry"]
        ring = g["coordinates"][0] if g["type"] == "Polygon" else g["coordinates"][0][0]
        x, z = np.mean([q[0] for q in ring]), np.mean([q[1] for q in ring])
        diffs.append(float(at(x, z)) - p["ground_m"])
    d = np.abs(np.array(diffs))
    assert len(d) > 700  # (the map: 839 footprints in the box; the old map had 1,816)
    assert np.median(d) < 0.6
    assert np.percentile(d, 90) < 2.0


@built
def test_fifth_avenue_stands_higher_than_first_avenue_at_e_42nd():
    fr = release()["properties"]["frame"]
    xz = lambda lat, lon: ((lon - fr["origin"]["lon"]) * fr["m_per_deg"]["lon"],
                          -(lat - fr["origin"]["lat"]) * fr["m_per_deg"]["lat"])
    at = heights()
    h5 = float(at(*xz(40.75328, -73.98059)))  # 5th Avenue and E 42nd Street (OpenStreetMap)
    h1 = float(at(*xz(40.74883, -73.96994)))  # 1st Avenue and E 42nd Street
    assert h5 > h1 + 8


# The building each real place is in, by its name on the frozen map (footprint names from OSM and the city's
# survey). Grand Central's Lexington Avenue entrance is the Graybar Passage, through the Graybar Building, which the
# city's footprints draw apart from the terminal; Grand Central Market is in the terminal's Lexington Avenue end,
# under the Graybar Building (Wikipedia: Graybar Building, Grand Central Terminal, read). The benchmark's
# invented shops (a pharmacy, a deli, a clinic) have no building of their own on the map: theirs is the one at
# their crossing. The OSM snapshot has no entrance nodes to check against (no `entrance=*` in web/data/open/osm.json.gz).
BUILDING_OF = {
    "ent_gct_lex": {"Graybar Building", "Grand Central Terminal"},
    "poi_grand_central_market": {"Graybar Building", "Grand Central Terminal"},
    "ent_un_visitor": {"U.N. Headquarters"},
    "poi_helmsley_building": {"Helmsley Building"},
}


def rings(g: dict) -> list:
    return [g["coordinates"][0]] if g["type"] == "Polygon" else [p[0] for p in g["coordinates"]]


def inside(pt, ring) -> bool:
    """Even-odd ray casting (W. Randolph Franklin's PNPOLY)."""
    x, z = pt
    c = False
    for (xi, zi), (xj, zj) in zip(ring, ring[-1:] + ring[:-1]):
        if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / (zj - zi) + xi:
            c = not c
    return c


def wall_distance(pt, ring) -> float:
    a, b = np.asarray(ring[:-1], dtype=float), np.asarray(ring[1:], dtype=float)
    d = b - a
    t = np.clip(((pt[0] - a[:, 0]) * d[:, 0] + (pt[1] - a[:, 1]) * d[:, 1]) / np.maximum((d ** 2).sum(1), 1e-9), 0, 1)
    return float(np.hypot(a[:, 0] + t * d[:, 0] - pt[0], a[:, 1] + t * d[:, 1] - pt[1]).min())


def walk_grid():
    """The walk network the walker moves on (walk.bin: run-length coded cells, code << 24 | length)."""
    w = index()["walk"]
    runs = np.frombuffer((DATA / w["file"]).read_bytes(), dtype="<u4")
    grid = np.repeat((runs >> 24).astype(np.uint8), (runs & 0xFFFFFF).astype(np.int64)).reshape(w["nz"], w["nx"])

    def walkable(x, z) -> bool:
        i, k = int((x - w["x0"]) / w["cell"]), int((z - w["z0"]) / w["cell"])
        return 0 <= i < w["nx"] and 0 <= k < w["nz"] and grid[k, i] >= 10
    return walkable




# pedestrianworld: pedestrianworld's test_an_offline_scripted_walk_on_the_real_map_arrives_at_a_task_door is left out (it
# drives the city through the call's sidecar, web/tools/sidecar.mjs, which was not copied; see).


def test_the_3d_build_imports_nothing_from_the_live_2d_map():
    """3D reads only the frozen release: no module of the 3D build imports the 2D map's code (src/map2d), which may
 change after its release."""
    import ast

    root = Path(__file__).resolve().parents[1]
    files = sorted((root / "src" / "city3d").glob("*.py")) + [root / "scripts" / "build_city3d.py"]
    assert len(files) > 3
    for f in files:
        for node in ast.walk(ast.parse(f.read_text())):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for m in mods:
                assert not (m == "map2d" or m.startswith("map2d.") or ".map2d" in m), f"{f.name} imports {m}"


def test_every_city_page_carries_the_osm_map_credit():
    """pedestrianworld: pedestrianworld's replay-page form of this check needs the call's replay writer (left out); what
 stays is the credit itself, which the build writes into the index and every city page shows (main.js)."""
    credit = WORLD.section("city3d")["credit"]
    assert credit == "\u00a9 OpenStreetMap contributors, NYC Open Data, USGS 3DEP"
    if INDEX.exists():
        assert index()["credit"] == credit


# ---- raised from the map2d release, with the placement audit's 3D fixes 

def test_the_configured_release_is_the_one_the_city_was_raised_from():
    """Was: the map2d release is the configured release. Both moved to the pre_crop backup;
 the city must be raised from the release the config names (map2d once switched)."""
    name = WORLD.section("city3d")["release"]
    assert (WORLD.path("releases") / name / "manifest.json").is_file()
    if INDEX.exists() and not __import__("os").environ.get("PEDESTRIANWORLD_CITY3D_DATA"):
        assert index()["release"]["name"] == name


def seg_d(p, a, b) -> float:
    L2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 or 1e-12
    t = max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / L2))
    return float(np.hypot(p[0] - a[0] - t * (b[0] - a[0]), p[1] - a[1] - t * (b[1] - a[1])))


@built
def test_signals_stand_at_a_corner_and_never_at_the_clip_edge():
    """The audit's rule for a signal at a corner: within 3 m of a crossing (177 of 244 before); and none at the map's
 clip edge, where the far side of an avenue has no surface (11 of the 18 floating ones)."""
    ix = index()
    if ix["stage"]["n"] < 5:
        pytest.skip("stage 5 (street things) is not built")
    rel = release()
    crossings = [r for f in rel["features"] if f["properties"]["kind"] == "area" and f["properties"]["area"] == "crossing"
                 for r in rings(f["geometry"])]
    area = [p["xz"] for p in rel["properties"]["area"]["polygons"]]
    poles = ix["things"]["kinds"]["signal"]
    near = 0
    for x, z, _yaw in poles:
        # a box corner's signal has no crossing left near it (both lead off the map): it counts
        # as not at a crossing
        d = min((min(seg_d((x, z), a, b) for a, b in zip(r, r[1:])) for r in crossings
                 if abs(r[0][0] - x) < 60 and abs(r[0][1] - z) < 60), default=float("inf"))
        near += d <= 3.0
        inside_area = [poly for poly in area if inside((x, z), poly)]
        assert inside_area, (x, z)
        edge = min(seg_d((x, z), a, b) for poly in inside_area for a, b in zip(poly, poly[1:] + poly[:1]))
        # a polygon's edge shared with its neighbour is no clip edge: only an edge no other polygon lies beyond
        if edge < 3.0:
            assert any(inside((x + dx, z + dz), poly) for poly in area for dx, dz in ((4, 0), (-4, 0), (0, 4), (0, -4))
                       if poly not in inside_area), (x, z)
    assert near / len(poles) > 0.9, (near, len(poles))


@built
def test_bus_shelters_face_their_own_street():
    """The audit: 9 of 64 shelters faced a cross street. A shelter's long side (its model's x axis turned by its yaw)
 runs along the street its record names (on_street), matched here by the numbers and words in the names."""
    ix = index()
    if ix["stage"]["n"] < 5:
        pytest.skip("stage 5 (street things) is not built")
    rel = release()["features"]

    def words(name):
        """A street's name in a shape both datasets share: its numbers and words, AV and AVENUE as AVE, and so on;
 6th Avenue is the Avenue of the Americas in the city's centreline."""
        alias = {"AVENUE": "AVE", "AV": "AVE", "STREET": "ST", "WEST": "W", "EAST": "E", "CIRCLE": "CIR"}
        w = [alias.get(t, t) for t in (name or "").upper().split()]
        w = {t.rstrip("STNDRDH") if t[:1].isdigit() else t for t in w}
        return {"AVE", "OF", "THE", "AMERICAS"} if w == {"6", "AVE"} else w

    streets = [(words(f["properties"].get("label")), f["geometry"]["coordinates"]) for f in rel if f["properties"]["kind"] == "street"]
    shelters = [f for f in rel if f["properties"].get("marker") == "bus_shelter"]
    placed = ix["things"]["kinds"]["bus_shelter"]
    assert len(placed) == len(shelters)
    good = total = 0
    for f, (x, z, yaw) in zip(shelters, placed):
        want = words(f["properties"].get("on_street"))
        mine = [c for w, c in streets if w == want and min(np.hypot(q[0] - x, q[1] - z) for q in c) < 60]
        if not mine:
            continue
        total += 1
        line = min(mine, key=lambda c: min(seg_d((x, z), a, b) for a, b in zip(c, c[1:])))
        a, b = min(zip(line, line[1:]), key=lambda ab: seg_d((x, z), ab[0], ab[1]))
        d = np.array(b) - np.array(a)
        d /= np.hypot(*d) or 1.0
        long_side = np.array([np.cos(yaw), -np.sin(yaw)])
        good += abs(float(long_side @ d)) > 0.9
    assert total > 25 and good / total > 0.9, (good, total)  # (the map: 33 shelters in the box; the old map 64)


@built
def test_no_car_stands_in_a_building():
    ix = index()
    if ix["stage"]["n"] < 6:
        pytest.skip("stage 6 (people and cars) is not built")
    feet = [r for f in release()["features"] if f["properties"]["kind"] == "footprint" for r in rings(f["geometry"])]
    for c in ix["cars"]:
        x, z = c["at"]
        assert not any(inside((x, z), r) for r in feet if abs(r[0][0] - x) < 300 and abs(r[0][1] - z) < 300), c["id"]


# ---- the facades of the test set 
#
# review: each building's records are read here from the RAW snapshots as they were saved from their sources
# (web/data/open/ and its park_avenue/ folder: NYC's footprints, OSM's buildings and tiers, the LPC's landmarks and
# PLUTO's lots), never from the frozen map or anything the build made. A building's OSM tiers are the raw
# building:part ways and relations whose vertex mean lies inside its raw NYC footprint (PNPOLY in longitude and
# latitude).

RAW_FOLDERS = [OPEN_DATA := world_path(WORLD, "open_data")]


def raw_rows(key: str) -> list:
    """Every row of one source in the raw snapshots (the patch's and each extension's), as saved."""
    import gzip

    out = []
    for d in RAW_FOLDERS:
        manifest = json.loads((d / "sources.json").read_text()) if (d / "sources.json").is_file() else {}
        for k, e in sorted(manifest.items()):
            if e.get("source", k) == key:
                data = json.loads(gzip.decompress((d / e["file"]).read_bytes()))
                out += data["features"] if "features" in data else data.get("elements", []) if isinstance(data, dict) else data
    return out


class Raw:
    """One building's raw records, by its BIN."""

    def __init__(self, bin_: str):
        self.footprint = next(f for f in raw_rows("footprints") if str(f["properties"].get("bin")).split(".")[0] == bin_)
        g = self.footprint["geometry"]
        self.rings = [g["coordinates"][0]] if g["type"] == "Polygon" else [p[0] for p in g["coordinates"]]
        self.lpc = next((f["properties"] for f in raw_rows("lpc") if str(f["properties"].get("bin")).split(".")[0] == bin_), {})
        bbl = str(self.footprint["properties"].get("mappluto_bbl") or "").split(".")[0]
        self.pluto = next((r for r in raw_rows("pluto") if str(r.get("bbl")).split(".")[0] == bbl), {})
        osm = raw_rows("osm")
        self.osm = [el.get("tags") or {} for el in osm if (el.get("tags") or {}).get("nycdoitt:bin", "").split(";")[0] == bin_]
        self.tiers = []
        for el in osm:
            t = el.get("tags") or {}
            if t.get("building:part") in (None, "no"):
                continue
            pts = [(q["lon"], q["lat"]) for q in el.get("geometry") or []] if el["type"] == "way" else [
                (q["lon"], q["lat"]) for m in el.get("members", []) if m.get("role") == "outer" for q in m.get("geometry") or []]
            if pts and any(inside((sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts)), r) for r in self.rings):
                self.tiers.append(t)

    def osm_named(self, name: str) -> dict:
        """The raw OSM building (not a tier) by its name (One Vanderbilt's OSM way names an older BIN)."""
        return next(el["tags"] for el in raw_rows("osm") if (el.get("tags") or {}).get("name") == name
                    and (el["tags"].get("building:part") in (None, "no")))


def from_ground(t: dict) -> bool:
    return not (t.get("min_height") or t.get("building:min_level"))


# Each test building's facade type as its own raw records say, worked out by hand from the spec's rules (and the
# three rules kept in the review, the spec's Notes): BIN, name, the type, and the record that decides it
# Lever House and the Seagram Building (Park Avenue, E 52nd to E 54th) and the UN Secretariat
# (east of 1st Avenue) stood outside the box and left with the map there; the other seven stay
FACADE_TEST = {
    # OSM: the building's own building:material=glass; its tiers glass, one metal (the spire)
    "1090825": ("One Vanderbilt", "curtain", lambda r: r.osm_named("One Vanderbilt")["building:material"] == "glass"
                and [t.get("building:material") for t in r.tiers].count("metal") == 1),
    # the LPC: black granite (masonry); its crown tiers OSM building:facade:material=stainless_steel, high up
    "1036156": ("Chrysler Building", "punched", lambda r: r.lpc["mat_prim"] == "Black Granite"
                and sum(t.get("building:facade:material") == "stainless_steel" and not from_ground(t) for t in r.tiers) > 20),
    # the LPC: tan brick
    "1035385": ("Graybar Building", "punched", lambda r: r.lpc["mat_prim"] == "Tan Brick"),
    # OSM: building:material=brick on its tiers from the ground (the deciding record); the LPC's record, checked
    # apart below, is Indiana limestone, masonry too
    "1036185": ("Helmsley Building", "punched", lambda r: sum(t.get("building:material") == "brick" for t in r.tiers) >= 8
                and all(t.get("building:material") in ("brick", None) for t in r.tiers if from_ground(t))),
    # OSM: building:architecture=brutalism (precast panels, the spec's Notes); four crown tiers window=no
    "1085630": ("MetLife Building", "panel", lambda r: r.osm_named("MetLife Building")["building:architecture"] == "brutalism"
                and sum(t.get("window") == "no" for t in r.tiers) == 4),
    # PLUTO: S9 (a home over a store), built 1920
    "1035333": ("41 East 41st Street", "punched", lambda r: r.pluto["bldgclass"] == "S9" and r.pluto["yearbuilt"] == "1920"),
    # the LPC: stone
    "1035381": ("Grand Central Terminal", "punched", lambda r: r.lpc["mat_prim"] == "Stone"),
}


def facades() -> dict:
    return {b["id"]: b for b in json.loads((DATA / "facades.json").read_text())["buildings"]}


@built
def test_the_test_buildings_get_the_facade_their_raw_records_say():
    ix = index()
    if "facades" not in ix["layers"].get("buildings", {}):
        pytest.skip("no facades built")
    fac = facades()
    for bin_, (name, want, record) in FACADE_TEST.items():
        r = Raw(bin_)
        assert record(r), (name, "the raw record is not what the test expects", r.lpc, r.tiers[:3])
        fid = f"bin{bin_}"
        assert fid in fac, name
        assert fac[fid]["type"] == want, (name, fac[fid])
        assert fac[fid]["why"], name
    # the Helmsley Building's LPC record, apart: Indiana limestone, which alone would make it punched masonry too
    assert Raw("1036185").lpc["mat_prim"] == "Indiana Limestone"
    # the steel crown of the Chrysler Building and One Vanderbilt's metal spire are panels; MetLife's crown is blank
    assert fac["bin1036156"]["tiers"].get("panel", 0) > 20
    assert fac["bin1090825"]["tiers"].get("panel", 0) >= 1
    assert fac["bin1085630"]["tiers"].get("blank", 0) == 4
    # the walk-up has a shopfront (PLUTO S9, a home over a store); Grand Central (a terminal, land use 7) has none
    assert Raw("1035381").pluto["landuse"] == "7"
    assert fac["bin1035333"]["shopfront"] and not fac["bin1035381"]["shopfront"]
    # storeys from OSM's levels where tagged: MetLife's 59 over its 246 m (raw OSM: building:levels=59, height=246)
    met = Raw("1085630").osm_named("MetLife Building")
    assert (met["building:levels"], met["height"]) == ("59", "246")
    assert 3.6 < fac["bin1085630"]["storey_m"] < 4.6


def wall_triangles(fid: str, lift: float = 0.0, rings: list | None = None) -> list:
    """Every wall triangle the build drew near one building (buildings.bin), reaching ``lift`` metres over its ground:
 (its two ends in plan metres, its outward normal, its area, its facade code read by the layout the index
 publishes (the page's shader reads the same): type name, shopfront). With ``rings`` (plan metres), only the walls
 standing within 2.5 m of them (an OSM tier's walls stand a metre or so off NYC's footprint)."""
    ix = index()
    info = ix["layers"]["buildings"]
    lay = info["facades"]["layout"]
    names = {v: k for k, v in lay["types"].items()}
    buf = (DATA / info["file"]).read_bytes()
    b = next(x for x in json.loads((DATA / "buildings.json").read_text())["buildings"] if x["id"] == fid)
    x0, z0, x1, z1 = b["box"]
    out = []
    for t in info["tiles"]:
        bx0, _, bz0, bx1, _, bz1 = t["box"]
        if bx1 < x0 or bx0 > x1 or bz1 < z0 or bz0 > z1:
            continue
        P = np.frombuffer(buf, dtype="<f4", count=t["vertices"] * 3, offset=t["positions"]).reshape(-1, 3).astype(float)
        A = np.frombuffer(buf, dtype="<f4", count=t["vertices"] * 4, offset=t["facade"]).reshape(-1, 4)
        I = np.frombuffer(buf, dtype="<u4", count=t["triangles"] * 3, offset=t["indices"]).reshape(-1, 3)
        T = P[I]                                              # (n, 3, 3)
        N = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])    # three.js's front face: counter-clockwise, this normal
        area = np.linalg.norm(N, axis=1) / 2
        xz = T[:, :, [0, 2]]
        keep = (area > 1e-3) & (np.abs(N[:, 1]) < 2e-3 * area)  # walls only
        keep &= (xz[:, :, 0].min(1) >= x0 - 3) & (xz[:, :, 0].max(1) <= x1 + 3)
        keep &= (xz[:, :, 1].min(1) >= z0 - 3) & (xz[:, :, 1].max(1) <= z1 + 3)
        keep &= T[:, :, 1].max(1) >= b["ground"] + lift       # not a wall that stays low
        codes = np.round(A[I[:, 0], 3]).astype(int)
        keep &= codes > 0
        for j in np.flatnonzero(keep):
            q = xz[j]
            if rings and not all(min(seg_d(v, c, d) for r in rings for c, d in zip(r, r[1:])) < 2.5 for v in q):
                continue
            n = N[j]
            ends = q[np.argsort(q @ np.array([-n[2], n[0]]))[[0, -1]]]
            out.append((ends, np.array([n[0], n[2]]) / np.hypot(n[0], n[2]), float(area[j]),
                        names[codes[j] % lay["shop"]], bool((codes[j] // lay["shop"]) % 2)))
    return out


@functools.lru_cache(maxsize=1)
def frame() -> dict:
    """The release's frame (its origin and scale), read once."""
    return release()["properties"]["frame"]


def plan_of(lonlat) -> tuple:
    """Longitude and latitude in plan metres by the release's own frame."""
    fr = frame()
    return ((lonlat[0] - fr["origin"]["lon"]) * fr["m_per_deg"]["lon"], -(lonlat[1] - fr["origin"]["lat"]) * fr["m_per_deg"]["lat"])


# test_the_secretariats_blank_walls_are_exactly_its_two_short_ends was taken out: the UN
# Secretariat stands east of 1st Avenue, outside the box. The test is kept in the pre_crop backup
#.


@built
def test_the_walk_up_has_its_shopfront_on_its_street_face_only_and_blank_party_walls():
    """41 East 41st Street, a five-storey walk-up on the north side of E 41st Street between neighbours. Its walls by
 independent facts, worked out here from the raw snapshots: a wall is a party wall when a neighbour's raw NYC
 footprint runs along it (within half a metre at most points along it); a street face is a wall whose outward side
 faces E 41st Street's raw centreline (NYC Centerline, E 41 ST) squarely. The street face is punched with a
 shopfront; the party walls (its sides, and its back, against the building behind) are blank with none; no other
 wall has a shopfront."""
    if "facades" not in index()["layers"].get("buildings", {}):
        pytest.skip("no facades built")
    me = Raw("1035333")
    lon0, lat0 = me.rings[0][0]
    ring = [plan_of(q) for q in me.rings[0]]
    others = []
    for f in raw_rows("footprints"):
        if str(f["properties"].get("bin")).split(".")[0] == "1035333":
            continue
        g = f["geometry"]
        for r in ([g["coordinates"][0]] if g["type"] == "Polygon" else [q[0] for q in g["coordinates"]]):
            if min(abs(q[0] - lon0) + abs(q[1] - lat0) for q in r) < 0.001:  # within about 100 m
                others.append([plan_of(q) for q in r])
    street = [(plan_of(a), plan_of(b)) for f in raw_rows("centerline") if f["properties"].get("stname_label") == "E 41 ST"
              for ln in ([f["geometry"]["coordinates"]] if f["geometry"]["type"] == "LineString" else f["geometry"]["coordinates"])
              for a, b in zip(ln, ln[1:])]
    centre = np.mean(np.array(ring[:-1]), 0)
    walls = []  # (a, b, outward normal, role)
    for a, b in zip(ring[:-1], ring[1:]):
        a, b = np.array(a), np.array(b)
        L = np.hypot(*(b - a))
        if L < 1.5:
            continue
        n = np.array([-(b - a)[1], (b - a)[0]]) / L
        if n @ ((a + b) / 2 - centre) < 0:
            n = -n
        samples = [a + (b - a) * t for t in np.linspace(0.1, 0.9, 9)]
        party = np.mean([min(min(seg_d(q, c, d) for c, d in zip(r, r[1:])) for r in others) < 0.5 for q in samples]) > 0.6
        m = (a + b) / 2
        foot = min((np.array(c) + np.clip((m - c) @ (np.array(d) - c) / max((np.array(d) - c) @ (np.array(d) - c), 1e-9), 0, 1)
                    * (np.array(d) - c) for c, d in street), key=lambda q: np.hypot(*(q - m)))
        faces_street = n @ (foot - m) > 0.9 * np.hypot(*(foot - m))
        walls.append((a, b, n, "party" if party else "street" if faces_street else "other"))
    roles = [w[3] for w in walls]
    assert roles.count("street") >= 1 and roles.count("party") >= 2, roles
    tris = wall_triangles("bin1035333")
    for a, b, n, role in walls:
        mine = [t for t in tris if t[1] @ n > 0.95 and all(seg_d(q, a, b) < 0.3 for q in t[0])]
        assert mine, role
        kinds, shops = {t[3] for t in mine}, {t[4] for t in mine}
        if role == "party":
            assert kinds == {"blank"} and shops == {False}, (role, kinds, shops)
        elif role == "street":
            assert kinds == {"punched"} and shops == {True}, (role, kinds, shops)
        else:
            assert shops == {False}, (role, kinds, shops)


# ------------------------------------------------------------------ the sand-coloured patch at Grand Central
@built
def test_the_park_avenue_viaduct_is_drawn_once_as_its_deck_and_not_again_as_a_building():
    """NYC Building Footprints lists the Park Avenue Viaduct as a building (BIN 1085730, 3.66 m, down the middle of
 Pershing Square Plaza); real-viaduct draws it from the road network as a deck on piers, so the building layer
 leaves it out  and keeps every other footprint."""
    feats = [f["properties"] for f in release()["features"] if f["properties"].get("kind") == "footprint"]
    viaduct = sorted(p["id"] for p in feats if "viaduct" in str(p.get("name") or "").lower())
    assert viaduct == ["bin1085730"]
    drawn = {b["id"] for b in json.loads((DATA / "buildings.json").read_text())["buildings"]}
    assert {p["id"] for p in feats} - drawn == set(viaduct)
    assert index()["layers"]["buildings"]["deck_footprints"] == viaduct


def _surface_tops(layer: str, pts: np.ndarray) -> np.ndarray:
    """At each plan point, the colour (RGB, 0 to 255) of the highest triangle of a merged layer over it (NaN where
 none is), read straight from the layer's file as the page reads it."""
    info = index()["layers"][layer]
    buf = (DATA / info["file"]).read_bytes()
    best_y = np.full(len(pts), -np.inf)
    out = np.full((len(pts), 3), np.nan)
    x0, z0, x1, z1 = pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max()
    for t in info["tiles"]:
        bx0, _, bz0, bx1, _, bz1 = t["box"]
        if bx1 < x0 or bx0 > x1 or bz1 < z0 or bz0 > z1:
            continue
        P = np.frombuffer(buf, dtype="<f4", count=t["vertices"] * 3, offset=t["positions"]).reshape(-1, 3).astype(float)
        C = np.frombuffer(buf, dtype="u1", count=t["vertices"] * 4, offset=t["colours"]).reshape(-1, 4)
        I = np.frombuffer(buf, dtype="<u4", count=t["triangles"] * 3, offset=t["indices"]).reshape(-1, 3)
        T = P[I]
        lo, hi = T[:, :, [0, 2]].min(1), T[:, :, [0, 2]].max(1)
        near = np.flatnonzero((hi[:, 0] >= x0) & (lo[:, 0] <= x1) & (hi[:, 1] >= z0) & (lo[:, 1] <= z1))
        for j in near:
            a, b, c = T[j]
            inb = (pts[:, 0] >= lo[j, 0]) & (pts[:, 0] <= hi[j, 0]) & (pts[:, 1] >= lo[j, 1]) & (pts[:, 1] <= hi[j, 1])
            k = np.flatnonzero(inb)
            if not len(k):
                continue
            q = pts[k]
            d = (b[2] - c[2]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[2] - c[2])
            if abs(d) < 1e-9:
                continue
            l1 = ((b[2] - c[2]) * (q[:, 0] - c[0]) + (c[0] - b[0]) * (q[:, 1] - c[2])) / d
            l2 = ((c[2] - a[2]) * (q[:, 0] - c[0]) + (a[0] - c[0]) * (q[:, 1] - c[2])) / d
            l3 = 1 - l1 - l2
            on = (l1 >= -1e-6) & (l2 >= -1e-6) & (l3 >= -1e-6)
            y = l1 * a[1] + l2 * b[1] + l3 * c[1]
            up = on & (y > best_y[k])
            best_y[k[up]] = y[up]
            out[k[up]] = C[I[j, 0], :3]
    return out


@built
def test_every_car_free_plaza_lies_over_the_roadbed_it_is_painted_on():
    """NYC DOT's pedestrian plazas (k5k6-6jex) are drawn over the old roadbed (), and Pershing Square Plaza at Grand
 Central showed the road through it in dark shards (the "sand-coloured patch" seen): at every point
 inside a plaza, a metre or more from its edge, the highest surface of the roads layer is the plaza's paving, never
 the dark road. Read from the release's plaza outlines and the built roads layer itself."""
    rings_ = [ring for f in release()["features"] if f["properties"].get("kind") == "area"
              and f["properties"].get("area") == "pedestrian_plaza" for ring in rings(f["geometry"])]
    seen = dark = 0
    for ring in rings_:
        r = [list(p) for p in ring]
        xs, zs = [p[0] for p in r], [p[1] for p in r]
        gx, gz = np.meshgrid(np.arange(min(xs), max(xs), 1.0), np.arange(min(zs), max(zs), 1.0))
        cand = np.stack([gx.ravel(), gz.ravel()], 1)
        keep = np.array([inside(p, r) and wall_distance(p, r) >= 1.0 for p in cand], dtype=bool)
        pts = cand[keep]
        if not len(pts):
            continue
        tops = _surface_tops("roads", pts)
        got = ~np.isnan(tops[:, 0])
        seen += int(got.sum())
        # the road's #55525a is dark: stored with its baked light in linear colour, every channel under 40; a plaza's
        # paving, a crossing's stripes or a median are all far lighter (90 and over)
        dark += int((tops[got].max(1) < 60).sum())
    assert seen > 5000 and dark == 0, (seen, dark)
