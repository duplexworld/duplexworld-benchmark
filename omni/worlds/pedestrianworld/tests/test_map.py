# the map, the map cut to the box (8th to 1st Avenue, 41st to 50th Street) and the city raised from it
"""the map (``releases/map2d``) checked against the rule it was cut by and the
built city (``web/public/real/``, or ``PEDESTRIANWORLD_CITY3D_DATA``): what is kept lies inside the box, nothing of the
old tasks is left, the walker has a start, the cut snapshots are what their records say, and the walk network is one
piece. The city checks are skipped where the city is not built."""
import gzip
import hashlib
import json
import math

import numpy as np
import pytest

from conftest import WORLD

from pedestrianworld.sim.paths import world_path

REL = WORLD.path("releases") / "map2d"
DATA = world_path(WORLD, "city3d_data")
INDEX = DATA / "index.json"
built = pytest.mark.skipif(not INDEX.exists(), reason="the city is not built (scripts/build_city3d.py)")
# the Park Avenue Viaduct's deck round Grand Central: a raised pavement of its own, apart from the streets below it in
# the map2d release already (its ramps reach the ground south of E 41st, outside the box)
VIADUCT_DECK_M = 400.0


def release() -> dict:
    return json.loads((REL / "midtown.geojson").read_text())


def index() -> dict:
    return json.loads(INDEX.read_text())


def inside(pt, ring, tol: float = 0.0) -> bool:
    """Inside a convex ring, or within ``tol`` metres of it (the half-planes of its sides, either winding)."""
    sides = []
    for (ax, az), (bx, bz) in zip(ring, ring[1:] + ring[:1]):
        L = math.hypot(bx - ax, bz - az)
        sides.append(((bx - ax) * (pt[1] - az) - (bz - az) * (pt[0] - ax)) / L)
    return all(s >= -tol for s in sides) or all(s <= tol for s in sides)


def points(g: dict) -> list:
    c = g["coordinates"]
    if g["type"] == "Point":
        return [c]
    if g["type"] == "LineString":
        return c
    if g["type"] == "Polygon":
        return c[0]
    return [q for p in c for q in p[0]]


def test_the_release_names_its_parent_and_its_files_are_what_it_froze():
    m = json.loads((REL / "manifest.json").read_text())
    assert m["parent"]["release"] == "map2d-v2"
    for name, f in m["files"].items():
        p = REL / name
        if p.exists():
            assert hashlib.sha256(p.read_bytes()).hexdigest() == f["sha256"], name
    assert m["coverage"]["blocks"] == 81 and m["coverage"]["covered"] == 81 and not m["coverage"]["missing"]


def test_everything_kept_lies_in_the_box_and_no_task_is_left():
    """Buildings, pavements and the things on them inside the edge streets' centre lines; roads and what is on them
 out to the far kerb of an edge street (the outer line); a footprint kept whole by the centre of its outline may
 reach past the centre line (the New York Public Library spans W 40th to W 42nd)."""
    m = release()
    H = m["properties"]
    inner, outer = H["area"]["inner"]["xz"], H["area"]["polygons"][0]["xz"]
    kinds = {}
    for f in m["features"]:
        p = f["properties"]
        kinds[p["kind"]] = kinds.get(p["kind"], 0) + 1
        pts = points(f["geometry"])
        if p["kind"] == "footprint":
            ring = f["geometry"]["coordinates"][0] if f["geometry"]["type"] == "Polygon" else f["geometry"]["coordinates"][0][0]
            c = np.mean(np.array(ring[:-1]), axis=0)
            assert inside(c, inner, 15.0), p["id"]  # the vertex mean, near the area centroid the rule used
            continue
        if p["kind"] == "part":
            continue
        inner_side = (p["kind"] == "kerb" or p.get("area") in ("pavement", "plaza", "park", "pedestrian_plaza")
                      or p.get("marker") in ("tree", "hydrant", "seating", "bus_shelter", "linknyc", "person"))
        box = inner if inner_side else outer
        assert all(inside(q, box, 0.05) for q in pts), (p["kind"], p.get("area") or p.get("marker"), p.get("id"))
    assert "task" not in kinds
    assert kinds.get("start") == 1
    assert 830 <= kinds["footprint"] <= 850  # 839 at the cut


def test_the_cut_snapshots_are_what_their_records_say():
    """The open-data snapshots, cut to the box: each file's bytes match its sha256, and
 each record names the download it was cut from."""
    open_dir = world_path(WORLD, "open_data")
    folders = [open_dir] + [d for d in open_dir.iterdir() if d.is_dir() and (d / "sources.json").is_file()]
    seen = 0
    for d in folders:
        man = json.loads((d / "sources.json").read_text())
        for key, e in man.items():
            body = gzip.open(d / e["file"], "rb").read()
            assert hashlib.sha256(body).hexdigest() == e["sha256"], (d.name, key)
            if "cropped" in e:
                assert len(e["cropped"]["downloaded"]["sha256"]) == 64
            seen += 1
    assert seen >= 40


@built
def test_the_walker_starts_on_the_map_and_the_views_look_at_it():
    ix = index()
    assert ix["release"]["name"] == "map2d"
    assert ix["start"]["place"] == "Madison Avenue and E 44th Street"
    assert ix["tasks"][:1] == [ix["start"]]  # the page's walker begins at the first entry
    assert all(d.get("shop") for d in ix.get("doors", []))  # only the task stops' shop doors
    x0, z0, x1, z1 = ix["area"]["bounds"]
    for name in ("overview", "top", "street"):
        tx, _ty, tz = ix["views"][name]["target"]
        assert x0 <= tx <= x1 and z0 <= tz <= z1, name


@built
def test_the_walk_graph_is_one_piece_at_street_level():
    wn = json.loads((DATA / "walknet.json").read_text())
    n = len(wn["nodes"])
    adj = [[] for _ in range(n)]
    for e in wn["edges"]:
        adj[e["a"]].append(e["b"])
        adj[e["b"]].append(e["a"])
    comp, length = [-1] * n, []
    for s in range(n):
        if comp[s] >= 0:
            continue
        c = len(length)
        comp[s], stack = c, [s]
        length.append(0.0)
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if comp[v] < 0:
                    comp[v] = c
                    stack.append(v)
    streets = [set() for _ in length]
    for e in wn["edges"]:
        length[comp[e["a"]]] += e["len"]
        streets[comp[e["a"]]].add(e.get("street"))
    order = sorted(range(len(length)), key=lambda c: -length[c])
    assert length[order[0]] > 25000  # 27.7 km of pavement inside the fence (48.0 km over the whole box before it)
    for c in order[1:]:  # any other piece is the viaduct's deck, as in the map2d release
        assert length[c] < VIADUCT_DECK_M and streets[c] & {"Park Ave Viaduct", "De Pew Pl"}, (length[c], streets[c])


@built
def test_the_walk_raster_is_one_piece_but_for_small_islands():
    """The cells the walker can stand on: one piece holds nearly all of them; the rest are islands the survey draws
 apart (medians, a closed courtyard, the viaduct's deck), none larger than the deck."""
    w = index()["walk"]
    runs = np.frombuffer((DATA / w["file"]).read_bytes(), dtype="<u4")
    walk = (np.repeat((runs >> 24).astype(np.uint8), (runs & 0xFFFFFF).astype(np.int64)).reshape(w["nz"], w["nx"]) >= 10)
    parent, cells, prev = [], [], []

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for k in range(walk.shape[0]):
        d = np.diff(np.concatenate([[0], walk[k].astype(np.int8), [0]]))
        cur, j = [], 0
        for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
            i = len(parent)
            parent.append(i)
            cells.append(int(b - a))
            cur.append((a, b, i))
            while j < len(prev) and prev[j][1] <= a:
                j += 1
            jj = j
            while jj < len(prev) and prev[jj][0] < b:
                ra, rb = find(i), find(prev[jj][2])
                if ra != rb:
                    parent[ra] = rb
                jj += 1
        prev = cur
    sizes: dict = {}
    for i, c in enumerate(cells):
        r = find(i)
        sizes[r] = sizes.get(r, 0) + c
    s = sorted(sizes.values(), reverse=True)
    assert s[0] / sum(s) > 0.98
    assert s[1] * w["cell"] ** 2 < 2000


@built
def test_inner_junctions_keep_their_signals_and_the_cut_leaves_no_pole_on_nothing():
    """Every OSM signal of the map stands within 25 m of a kept crossing (the cut drops one past an edge street), and
 a junction the map signals inside the box, away from its edge streets, is signalled in the road network."""
    m = release()
    H = m["properties"]
    inner = H["area"]["inner"]["xz"]
    nodes = json.loads((DATA / "network.json").read_text())["nodes"]
    sig = [f["geometry"]["coordinates"] for f in m["features"] if f["properties"].get("marker") == "signal"]
    signalled = np.array([[n["x"], n["z"]] for n in nodes if n["control"] == "signal"])
    inner_sig = [s for s in sig if inside(s, inner, -40.0)]  # 40 m or more inside the centre lines
    near = [s for s in inner_sig if np.min(np.hypot(*(signalled - np.array(s)).T)) < 25]
    assert len(inner_sig) > 60 and len(near) / len(inner_sig) > 0.9, (len(near), len(inner_sig))


# ---- (option A) the walkable fence, the motion zone and the task zone (config city3d.zones)

@built
def test_the_zones_are_in_the_index_and_nest():
    ix = index()
    walk, motion, task = ix["walkable"]["xz"], ix["motion_zone"]["xz"], ix["task_zone"]["xz"]
    assert motion == walk and ix["motion_zone"]["same_as"] == "walkable"
    box = ix["area"]["polygons"][0]["xz"]
    assert all(inside(q, box) for q in walk)
    assert all(inside(q, walk) for q in task)
    # option A: the Hard zone holds the task zone and lies inside the fence; the fence reaches 8th Avenue's inner pavement
    hard = ix["hard_zone"]["xz"]
    assert all(inside(q, hard, 0.2) for q in task) and all(inside(q, walk, 0.2) for q in hard)   # (0.2 m: the two share corners and the config rounds them to 6 places)
    assert inside(ix["start"]["at"], task)  # the walker's start, Madison Avenue and E 44th Street


@built
def test_nobody_walks_or_stands_outside_the_fence():
    """The walker's raster, the crowd's walk graph and the map's standing people all keep inside the fence (half a
 metre of slack); outside it the walkable kinds are scenery (not walkable), and there is scenery to see."""
    ix = index()
    fence = ix["walkable"]["xz"]
    w = ix["walk"]
    runs = np.frombuffer((DATA / w["file"]).read_bytes(), dtype="<u4")
    grid = np.repeat((runs >> 24).astype(np.uint8), (runs & 0xFFFFFF).astype(np.int64)).reshape(w["nz"], w["nx"])
    k, i = np.nonzero(grid >= 10)
    pick = np.linspace(0, len(k) - 1, 4000).astype(int)
    for kk, ii in zip(k[pick], i[pick]):
        assert inside((w["x0"] + (ii + 0.5) * w["cell"], w["z0"] + (kk + 0.5) * w["cell"]), fence, 0.5)
    assert w["cells"]["scenery_pavement"] > 100000 and w["fenced_cells"] > 0
    wn = json.loads((DATA / "walknet.json").read_text())
    assert all(inside(q, fence, 0.5) for q in wn["nodes"])
    assert all(inside(q, fence, 0.5) for e in wn["edges"] for q in e["pts"])
    assert ix["people"] and all(inside(p["at"], fence, 0.5) for p in ix["people"])


@built
def test_the_scenery_ring_keeps_its_signals_cycling():
    """The ring round the fence is scenery that still looks alive: every junction on the box's edge streets with an
 OSM signal and a road coming into it is signalled (option A restored the 11 the cut had turned to give way; a
 node of the same junction without a road coming in stands within 15 m of a signalled one)."""
    ix = index()
    nodes = json.loads((DATA / "network.json").read_text())["nodes"]
    box = ix["area"]["polygons"][0]["xz"]
    signalled = np.array([[n["x"], n["z"]] for n in nodes if n["control"] == "signal"])
    edge = [n for n in nodes if not inside((n["x"], n["z"]), box, -30.0)]
    for n in edge:
        if n["signals"] and n["groups"]:
            assert n["control"] == "signal", (n["id"], n["x"], n["z"])
    assert sum(n["control"] == "signal" for n in nodes) >= 100


def test_the_task_rule_keeps_tasks_two_blocks_in():
    import importlib.util
    spec = importlib.util.spec_from_file_location("validate_task_zone", WORLD.path("scripts") / "validate_task_zone.py")
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    ok = {"id": "in", "start": {"lonlat": [-73.977876, 40.754737]},          # Madison Avenue and E 45th Street
          "destination": [-73.974649, 40.753375]}                           # Lexington Avenue and E 45th Street
    out = {"id": "out", "start": {"lonlat": [-73.988392, 40.759172]},       # 8th Avenue and W 45th Street (the ring)
           "destination": {"lonlat": [-73.985539, 40.757982]}}              # 7th Avenue and W 45th (walkable, not a task's)
    assert v.check([ok]) == []
    bad = v.check([out, {"id": "none", "start": "nowhere"}])
    assert len(bad) == 4 and all("outside the task zone" in b or "no destination" in b or "cannot be read" in b for b in bad)


# ---- every painted crossing inside the fence is walkable on the walk graph, tied to its signal

# three zebras the walk graph still cannot walk, each for a reason in the map's own drawing (walknet.json counts
# unwalked_zebras says why): kept here by name so any new gap fails
KNOWN_UNWALKED = {
    "osm:way/1111046999": "Vanderbilt Avenue at E 45th Street, its east end: the kerb curves away from the crossing's line",
    "osm:way/1118295103": "E 47th Street at 2nd Avenue: its west end has no pavement line within 12 m",
    "osm:way/500720094": "2nd Avenue at E 47th Street: walked, but on a piece of the graph under 300 m (the fence's edge)",
    # option A: the fence now reaches Times Square; this one crossing of Broadway (slot 332, near W 47th and 7th Avenue) joins only a pavement piece under 300 m
    "osm:way/1118420757": "Broadway at W 47th Street, by Duffy Square: its pavement piece is under 300 m and is dropped (walknet.json counts unwalked_zebras, slot 332)",
}


def _inside(pt, poly):
    return inside(pt, poly)


@built
def test_every_painted_crossing_inside_the_fence_has_a_walk_crossing_tied_to_its_signal():
    """Every zebra of the road network (a crossing painted on the map, OSM footway=crossing over a road) inside the
 walkable fence is walked by a walk-graph crossing edge joining its two kerbs (its slot in the edge's slots); and
 every crossing edge at a signalled junction is tied to that junction's signal, through its zebra's slot or, for a
 mapped crossing with no zebra of its own, its light. Before the fix, 54 of the fence's 267 zebras
 (29 of the task zone's 108, every corner of Madison Avenue and E 47th Street among them) had no walk crossing; the
 an older map release had the same gaps."""
    ix = index()
    net = json.loads((DATA / "network.json").read_text())
    wn = json.loads((DATA / "walknet.json").read_text())
    fence = ix["walkable"]["xz"]
    walked = {s for e in wn["edges"] if e["kind"] == "cross" for s in e.get("slots") or []}
    missing = []
    for z in net["zebras"]:
        if not z:
            continue
        r = z["rings"][0]
        c = (sum(q[0] for q in r) / len(r), sum(q[1] for q in r) / len(r))
        if _inside(c, fence) and z["slot"] not in walked and z["id"] not in KNOWN_UNWALKED:
            missing.append((z["slot"], z["id"], z["across"], [round(v, 1) for v in c]))
    assert not missing, missing
    nodes = net["nodes"]
    zebra_node = {z["slot"]: z["node"] for z in net["zebras"] if z}
    signalled = np.array([[n["x"], n["z"]] for n in nodes if n["control"] == "signal"])
    for e in wn["edges"]:
        if e["kind"] != "cross":
            continue
        if e.get("slots"):
            assert all(sl in zebra_node for sl in e["slots"]), e["slots"]
        else:
            mid = np.mean(np.asarray(e["pts"]), axis=0)
            if len(signalled) and np.min(np.hypot(*(signalled - mid).T)) < 15:
                assert e.get("light"), ("a mapped crossing at a signalled junction with no light", e["pts"][0])


@built
def test_the_task_stops_have_their_doors_and_signs_from_the_naming_table():
    """ Each place of config/places.yaml has its door, on the outer wall of its building, signed with the
 table's name (read at build time: a rename is one edit there and a rebuild), facing pavement the walker can
 stand on."""
    import yaml
    places = yaml.safe_load((WORLD.path("config") / "places.yaml").read_text())["places"]
    ix = index()
    doors = {d["place_id"]: d for d in ix["doors"]}
    assert set(doors) == {p["build"]["place_id"] for p in places}
    feet = {f["properties"]["id"]: f for f in release()["features"] if f["properties"]["kind"] == "footprint"}
    w = ix["walk"]
    runs = np.frombuffer((DATA / w["file"]).read_bytes(), dtype="<u4")
    grid = np.repeat((runs >> 24).astype(np.uint8), (runs & 0xFFFFFF).astype(np.int64)).reshape(w["nz"], w["nx"])
    for p in places:
        d = doors[p["build"]["place_id"]]
        # the table's door point, moved out along its normal onto the building's outermost drawn face (its footprint or
        # a tier from the ground drawn proud of it), never more than 3 m
        want = np.asarray(p["door"]["xz"]) + np.asarray(p["door"]["normal"]) * d.get("door_moved_out_m", 0.0)
        assert d["name"] == p["sign"]["text"] and np.hypot(*(np.asarray(d["at"]) - want)) < 0.05, p["id"]
        assert -3.0 <= d.get("door_moved_out_m", 0.0) <= 3.0  # out onto the face, or back onto it
        walls = [feet[p["build"]["building"]]["geometry"]] + [f["geometry"] for f in release()["features"]
                 if f["properties"]["kind"] == "part" and f["properties"].get("of") == p["build"]["building"]
                 and (f["properties"].get("min_height_m") or 0) < 3.0]
        best = 1e9
        for g in walls:
            for ring in ([g["coordinates"][0]] if g["type"] == "Polygon" else [q[0] for q in g["coordinates"]]):
                ring = np.asarray(ring, dtype=float)
                a, b = ring[:-1], ring[1:]
                dd = b - a
                t = np.clip(((d["at"][0] - a[:, 0]) * dd[:, 0] + (d["at"][1] - a[:, 1]) * dd[:, 1]) / np.maximum((dd ** 2).sum(1), 1e-9), 0, 1)
                best = min(best, float(np.hypot(a[:, 0] + t * dd[:, 0] - d["at"][0], a[:, 1] + t * dd[:, 1] - d["at"][1]).min()))
        assert best < 1.0, p["id"]
        q = np.asarray(d["at"]) + np.asarray(d["normal"]) * 1.5
        i, k = int((q[0] - w["x0"]) / w["cell"]), int((q[1] - w["z0"]) / w["cell"])
        assert grid[k, i] >= 10, (p["id"], "no walkable pavement in front of the door")
        # option A: a `zone: hard` place (Times Square) lies in the Hard zone, the others in the task zone
        assert inside(d["at"], ix["hard_zone" if p.get("zone") == "hard" else "task_zone"]["xz"], 15.0), p["id"]
        if p.get("zone") == "hard":
            assert not inside(d["at"], ix["task_zone"]["xz"]), (p["id"], "a Hard-only place stands outside the task zone")


@built
def test_no_walkable_surface_is_drawn_sand_coloured():
    """ In the call frames a public plaza beside the pavement read as a raised slab of sand: it lay a kerb
 up, exactly as the pavement does (checked: every pavement, plaza and car-free plaza is drawn within 0.1 m of the
 ground plus its kerb), but in a sand tan (#d9ccb3; in the built file, light baked in, red 62 over blue). At points
 inside every pavement, plaza and car-free plaza, a metre in from its edge, the top surface of the roads layer is a
 paving colour: red no more than 45 over blue (the pavement's is 37)."""
    import test_city3d as T
    seen = 0
    for f in release()["features"]:
        kind = f["properties"].get("area")
        if kind not in ("pavement", "plaza", "pedestrian_plaza"):
            continue
        for ring in T.rings(f["geometry"]):
            r = [list(p) for p in ring]
            xs, zs = [p[0] for p in r], [p[1] for p in r]
            cand = np.stack(np.meshgrid(np.linspace(min(xs), max(xs), 6), np.linspace(min(zs), max(zs), 6)), -1).reshape(-1, 2)
            pts = np.array([p for p in cand if T.inside(p, r) and T.wall_distance(p, r) >= 1.0])
            if not len(pts):
                continue
            for p, c in zip(pts, T._surface_tops("roads", pts)):
                if np.isnan(c[0]):
                    continue
                seen += 1
                assert c[0] - c[2] <= 45, (kind, [round(float(v), 1) for v in p], c.tolist(), "a sand colour")
    assert seen > 300, seen
