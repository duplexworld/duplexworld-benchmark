# the trees upgrade: each street tree's kind and size, and the trees and street furniture that stand on the drawn roadway put back on the pavement
"""Usage:.venv-map/bin/python scripts/build_street_trees.py [--out web/public/models/trees/street_trees.json]

Why it is needed (the diagnosis). The trees are DataSF's Street Tree Inventory points and the furniture
OpenStreetMap's nodes, both surveyed on the real pavement. The 3D city's road surface is not surveyed: the open data
has no kerb lines, so each street is drawn as a band of our estimated width (lanes x 3.2 m plus a 2.4 m parking lane
each side, src/californiaworld/build.py) laid symmetrically about DataSF's street centre line. Where the estimate is
wider than the real roadway, or the centre line is not the middle of the real roadway (3rd Street by Moscone: the
line runs 1.6 m east of the middle, so the west kerb is drawn 1.6 m too far out), the drawn road covers the real
kerb and the trees and furniture behind it stand in the traffic lane. The points are right; the road band is not.

The road itself is left alone (the lanes, the traffic and every task are laid on it). This script reads the frozen
release the tiles were raised from (the same road outlines the tiles draw: C02's area:road outlines open to cars or
of a car-free road, and the ground level freeway ribbons) and, for each tree and piece of furniture whose point is
on that roadway or closer to its edge than its kind's kerb offset, finds the nearest place off the roadway at that
offset (trees 0.8 m, as a real tree well sits behind the kerb) that is not inside a building, and writes the move.
The page applies it only with ?upgrade=trees (web/src/real/layers/street_trees.js). It also writes each tree's kind
of crown (from DataSF's species) and its trunk diameter (DataSF's DBH), and marks the inventory's rows that are no
tree (an empty planting site, a stump, a site paved over).

Reads the checked copy of the frozen release (paths.release_copy); writes one JSON file into the page's models
(web/public/models/trees/), which the page build copies beside the page, so every chunk's page has it.
"""
import gzip
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import LineString, Point, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from californiaworld import config  # noqa: E402
from city3d import geom as G  # noqa: E402

# how far behind the kerb each kind stands (metres, from the drawn road's edge to the piece's point)
KERB = {"tree": 0.8, "hydrant": 0.5, "lamp": 0.5, "mailbox": 0.6, "litter": 0.6, "bike_rack": 0.8, "bench": 1.0,
        "bus_stop": 1.4, "fountain": 0.8}
FURNITURE = {"bench": "bench", "street_lamp": "lamp", "waste_basket": "litter", "fire_hydrant": "hydrant",
             "post_box": "mailbox", "bus_stop": "bus_stop", "bicycle_parking": "bike_rack",
             "drinking_water": "fountain", "recycling": "litter"}  # as src/city3d/block.py thing_items
# how far a moved piece keeps from a building's wall (a tree's trunk and the first of its crown; a post)
WALL = {"tree": 0.9}
WALL_OTHER = 0.3
MAX_MOVE = 4.5  # metres: a point further than this from any place off the roadway is not drawn (a median tree, an
# alley drawn wider than it is)

# the crown kinds the page draws (web/src/real/layers/street_trees.js ARCH), by DataSF's botanical name
NONE, ROUND, PLANE, FICUS, BOX, GINKGO, SMALL, PALM, STUMP = -1, 0, 1, 2, 3, 4, 5, 6, 7
GENUS = {
    "Platanus": PLANE, "Liriodendron": PLANE, "Acer": PLANE, "Liquidambar": PLANE, "Tilia": PLANE, "Fraxinus": PLANE,
    "Ulmus": PLANE, "Quercus": PLANE, "Celtis": PLANE, "Zelkova": PLANE, "Gleditsia": PLANE, "Betula": BOX,
    "Ficus": FICUS, "Laurus": FICUS, "Olea": FICUS, "Ceratonia": FICUS, "Ligustrum": FICUS, "Schinus": FICUS,
    "Maytenus": FICUS, "Arbutus": FICUS,
    "Lophostemon": BOX, "Tristaniopsis": BOX, "Metrosideros": BOX, "Pittosporum": BOX, "Afrocarpus": BOX,
    "Podocarpus": BOX, "Corymbia": BOX, "Eucalyptus": BOX, "Lagunaria": BOX, "Acacia": BOX, "Magnolia": BOX,
    "Elaeocarpus": BOX, "Grevillea": BOX, "Melaleuca": BOX, "Cupaniopsis": BOX, "Geijera": BOX,
    "Ginkgo": GINKGO, "Pyrus": SMALL, "Prunus": SMALL, "Callistemon": SMALL, "Rhamnus": SMALL, "Malus": SMALL,
    "Lagerstroemia": SMALL, "Arbutus 'Marina'": FICUS, "Cercis": SMALL, "Pyrus kawakamii": SMALL,
    "Phoenix": PALM, "Washingtonia": PALM, "Syagrus": PALM, "Trachycarpus": PALM, "Archontophoenix": PALM,
}
NOT_A_TREE = ("Potential Site", "Planting site", "Paved Over", "Stump")


def arch_of(species: str | None) -> int:
    name = (species or "").split("::")[0].strip()
    if not name:
        return ROUND
    if name.startswith("Stump"):
        return STUMP
    if name.startswith(NOT_A_TREE):
        return NONE
    return GENUS.get(name.split()[0], ROUND)


def read_release(path: Path) -> dict:
    keep: dict = {"marker": [], "area": [], "roadway": [], "street": [], "footprint": [], "part": []}
    with gzip.open(path, "rt") as f:
        for line in f:
            if '"c02":true' not in line:
                continue
            o = json.loads(line)
            if o.get("type") != "Feature":
                continue
            k = o["properties"].get("kind")
            if k in keep:
                keep[k].append(o)
    return keep


def valid(g):
    g = shapely.make_valid(g)
    parts = [p for p in shapely.get_parts(g) if p.geom_type in ("Polygon", "MultiPolygon")]
    return shapely.union_all(parts) if parts else None


def build(release: Path, log=print) -> dict:
    t0 = time.time()
    m = read_release(release)
    streets = [f for f in m["street"]]
    transit = G.road_area_names([(0, f) for f in streets])
    roads = [valid(shape(a["geometry"])) for a in m["area"]
             if (a["properties"].get("area") == "road" and G.area_is_road(a["properties"], transit))
             or a["properties"].get("area") == "toll_plaza"]
    # the ground level freeway and ramp ribbons (a bridge's or a tunnel's deck is not on the pavement's level)
    for f in m["roadway"]:
        p = f["properties"]
        if p.get("bridge") or p.get("tunnel") or len(f["geometry"]["coordinates"]) < 2:
            continue
        roads.append(LineString(f["geometry"]["coordinates"]).buffer(float(p.get("width_m") or 8.0) / 2, cap_style="flat"))
    road = shapely.union_all([r for r in roads if r is not None])
    # (the buildings as the tiles raise them: the footprints and OpenStreetMap's building parts, some of which stand
    # out past their footprint, SFMOMA's on 3rd Street by a metre)
    build_ = shapely.union_all([g for g in (valid(shape(f["geometry"])) for f in m["footprint"] + m["part"]
                                            if (f["properties"].get("min_height_m") or 0) < 3) if g is not None])
    shapely.prepare(road)
    shapely.prepare(build_)
    log(f"trees: {len(roads)} road outlines, {len(m['footprint'])} footprints, {len(m['part'])} parts read in {time.time() - t0:.0f} s")
    buffered = {}

    def clear_of(k, of="road"):
        if (k, of) not in buffered:
            g = (road if of == "road" else build_).buffer(k, quad_segs=4)
            shapely.prepare(g)
            buffered[(k, of)] = g
        return buffered[(k, of)]

    walls = [g for g in shapely.get_parts(build_)]
    wall_idx = shapely.STRtree(walls)

    def wall_distance(x, z):
        j = wall_idx.nearest(Point(x, z))
        return float(walls[int(j)].distance(Point(x, z)))

    lines = [LineString(f["geometry"]["coordinates"]) for f in streets if len(f["geometry"]["coordinates"]) >= 2]
    tree_idx = shapely.STRtree(lines)
    ang = np.radians(np.arange(0, 360, 5.0))
    rad = np.arange(0.05, MAX_MOVE + 0.01, 0.05)
    ux, uz = np.cos(ang)[:, None], np.sin(ang)[:, None]

    def street_dir(x, z):
        j = tree_idx.nearest(Point(x, z))
        ln = lines[int(j)]
        s = ln.project(Point(x, z))
        a, b = ln.interpolate(max(0.0, s - 1.0)), ln.interpolate(min(ln.length, s + 1.0))
        d = np.array([b.x - a.x, b.y - a.y])
        return d / max(1e-9, float(np.hypot(*d))), ln.distance(Point(x, z))

    def place(x, z, k, w):
        """The nearest point at least k from the drawn road and w from every building, or None."""
        Wb = clear_of(w, "building")
        for kk in (k, 0.4):
            R = clear_of(kk)
            if not shapely.contains_xy(R, x, z):
                return x, z, 0.0
            px, pz = x + ux * rad, z + uz * rad
            # (a ray stops at the first building it meets: a tree is never carried through a building into a yard)
            blocked = np.maximum.accumulate(shapely.contains_xy(build_, px, pz), axis=1)
            ok = ~shapely.contains_xy(R, px, pz) & ~blocked & ~shapely.contains_xy(Wb, px, pz)
            if not ok.any():
                continue
            first = np.where(ok.any(axis=1), ok.argmax(axis=1), 10 ** 6)
            i = int(first.argmin())
            j = int(first[i])
            return float(px[i, j]), float(pz[i, j]), float(rad[j])
        return None

    out_trees, furniture = [], {}
    counts: dict = {"tree": Counter(), "furniture": {}}
    moved_m = []
    archs = Counter()
    for f in m["marker"]:
        p = f["properties"]
        kind = "tree" if p.get("marker") == "tree" else FURNITURE.get(p.get("what") or "") if p.get("marker") == "furniture" else None
        if not kind:
            continue
        x, z = f["geometry"]["coordinates"][:2]
        x, z = round(x, 2), round(z, 2)
        on_road = bool(shapely.contains_xy(road, x, z))
        near = bool(shapely.contains_xy(clear_of(KERB[kind]), x, z))
        c = counts["tree"] if kind == "tree" else counts["furniture"].setdefault(kind, Counter())
        c["all"] += 1
        c["on_road"] += on_road
        nx, nz, d, hide = x, z, 0.0, False
        if near:
            got = place(x, z, KERB[kind], WALL.get(kind, WALL_OTHER))
            if got is None:
                hide = True
                c["hidden_no_place"] += 1
            else:
                nx, nz, d = got
                if d > 0:
                    c["moved"] += 1
                    c["moved_from_road"] += on_road
                    moved_m.append(d)
        yaw = None
        if kind in ("bike_rack", "bench") and (d > 0 or kind == "bike_rack"):
            u, dist = street_dir(nx, nz)
            if dist < 25:
                if kind == "bike_rack":
                    yaw = math.atan2(-u[1], u[0])  # its row of hoops along the kerb
                else:
                    # facing the road: its +z towards the nearest street's line
                    j = tree_idx.nearest(Point(nx, nz))
                    q = lines[int(j)].interpolate(lines[int(j)].project(Point(nx, nz)))
                    yaw = math.atan2(q.x - nx, q.y - nz)
        if kind == "tree":
            a = arch_of(p.get("species"))
            if hide:
                a = NONE
            archs[a] += 1
            dbh = p.get("dbh_in")
            dbh = round(float(dbh), 1) if dbh and float(dbh) > 0 else 0
            u, _ = street_dir(nx, nz)
            out_trees.append([x, z, round(nx - x, 2), round(nz - z, 2), a, dbh, round(math.atan2(-u[1], u[0]), 2),
                              round(min(wall_distance(nx, nz), 20.0), 1)])
        elif d > 0 or hide or yaw is not None:
            furniture.setdefault(kind, []).append([x, z, round(nx - x, 2), round(nz - z, 2),
                                                   None if yaw is None else round(yaw, 3), 1 if hide else 0])
    mv = np.array(moved_m) if moved_m else np.zeros(1)
    summary = {
        "trees": dict(counts["tree"]),
        "furniture": {k: dict(v) for k, v in counts["furniture"].items()},
        "moved_m": {"n": len(moved_m), "median": round(float(np.median(mv)), 2), "p90": round(float(np.percentile(mv, 90)), 2),
                    "max": round(float(mv.max()), 2)},
        "crowns": {name: archs[code] for name, code in (("none", NONE), ("round", ROUND), ("plane", PLANE), ("ficus", FICUS),
                   ("box", BOX), ("ginkgo", GINKGO), ("small", SMALL), ("palm", PALM), ("stump", STUMP))},
    }
    log(f"trees: done in {time.time() - t0:.0f} s: " + json.dumps(summary))
    return {"about": "the trees upgrade (scripts/build_street_trees.py): per tree [x, z, dx, dz, crown, dbh_in, yaw, wall] (x, z as "
                     "things.json has them, dx dz the move off the drawn roadway, crown the kind of crown, dbh the trunk "
                     "diameter in inches, 0 unknown, yaw the nearest street's direction, which its tree well follows, wall the metres to the nearest building, which its crown keeps clear of); per furniture kind [x, z, dx, dz, yaw or null, hidden]",
            "source": f"{release.parent.name}/{release.name} (DataSF Street Tree Inventory, PDDL; OpenStreetMap, ODbL)",
            "kerb_m": KERB, "summary": summary, "tree": out_trees, "furniture": furniture}


if __name__ == "__main__":
    args = sys.argv[1:]
    cfg = config.load()
    release = config.path("release_copy", cfg) / cfg["city3d"]["release"] / "map2d_bayarea.ndjson.gz"
    out = Path(args[args.index("--out") + 1]) if "--out" in args else config.path("web", cfg) / "public/models/trees/street_trees.json"
    doc = build(release)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, separators=(",", ":")))
    print(f"{out}: {out.stat().st_size // 1024} KB")
