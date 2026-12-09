# read an OSM PBF file inside an area into plan-metre layers: roads split at junctions, buildings, water
"""One pass over the file (pyosmium, with node locations and areas assembled from closed ways and multipolygons),
keeping what a driving map needs inside the area's box; then, with shapely, everything is projected to plan metres
(citymap.frame), cut to the area and written as NDJSON layers, one GeoJSON-like feature per line:

 roads.ndjson every public road (citymap.roads.is_public_road), split into edges at junctions (a node two
 road ways share, or a way's end), each with its way's tags read into class, lanes, direction,
 widths, heading, bridge, tunnel, layer, deck, and its end nodes (from_node, to_node)
 rail.ndjson railway lines (rail, light_rail, subway, tram), main lines only
 buildings.ndjson building outlines with their height (tag, else levels x 3.5 m, else a default by type)
 and the height of their tallest part
 parts.ndjson building parts (building:part) with their own heights, each naming its building
 water.ndjson the sea (from the coastline, cut to the area), lakes, reservoirs, rivers, salt ponds
 parks.ndjson parks, gardens, playgrounds, nature reserves, cut to the area
 nodes.ndjson traffic signals, stop signs, motorway exits, toll booths, place names
 places.ndjson cities (admin_level 8) and counties (6) that touch the area, for naming features
 interchanges.ndjson clusters of freeway ramps, with the roads they join
 meta.json counts, what was left out and why, the file's own timestamp

An edge is kept when its middle is inside the area; a building when its centre is; a road's ends keep their node
ids, so the edges form a graph.
"""
from __future__ import annotations

import json
import math
import pickle
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import osmium
import shapely
from shapely.geometry import LineString, Polygon, shape

from . import coast, roads
from .frame import Frame

KEYS = ("highway", "building", "building:part", "natural", "landuse", "leisure", "waterway", "railway", "boundary", "place",
        "barrier", "water")
ROAD_TAGS = ("highway", "name", "ref", "oneway", "lanes", "lanes:forward", "lanes:backward", "lanes:both_ways",
             "turn:lanes", "turn:lanes:forward", "turn:lanes:backward", "maxspeed", "maxspeed:advisory", "bridge",
             "bridge:name", "tunnel", "tunnel:name", "layer", "access", "motor_vehicle", "motorcar", "service",
             "junction", "sidewalk", "sidewalk:both", "surface", "destination", "destination:ref", "int_ref",
             "toll", "hgv", "lit", "cycleway", "parking:lane:both", "placement", "width", "lanes:psv",
             "lanes:hov", "hov", "hov:lanes", "official_name", "old_ref", "alt_name")
BUILDING_TAGS = ("building", "name", "height", "building:levels", "roof:levels", "min_height", "building:colour",
                 "roof:colour", "roof:shape", "start_date", "addr:housenumber", "addr:street", "amenity", "shop",
                 "tourism", "building:material", "wikidata")
PART_TAGS = ("building:part", "min_height", "building:min_level", "ele")
NODE_KEEP = {("highway", "traffic_signals"), ("highway", "stop"), ("highway", "motorway_junction"),
             ("highway", "give_way"), ("barrier", "toll_booth")}
PLACES = {"city", "town", "village", "suburb", "neighbourhood", "quarter", "hamlet"}
WATER_LANDUSE = {"reservoir", "basin", "salt_pond"}
PARKS = {"park", "garden", "playground", "nature_reserve"}
RAIL = {"rail", "light_rail", "subway", "tram"}
LEVEL_M = 3.5
READ_VERSION = 2  # bump when read keeps something new


def _height(v) -> float | None:
    """OSM height: metres by default, '120 ft' or "120'" in feet."""
    if v is None:
        return None
    s = str(v).strip().lower()
    feet = "ft" in s or "'" in s
    import re
    m = re.match(r"[-+]?\d+(\.\d+)?", s)
    if not m:
        return None
    h = float(m.group(0))
    return round(h * 0.3048 if feet else h, 2)


def _r(a):
    return [[round(float(x), 2), round(float(z), 2)] for x, z in a]


class _Namer:
    """Names each feature's city (the admin_level 8 outline holding its middle) and county (admin_level 6); a
 feature in no city is in its county, unincorporated, except in a consolidated city and county (one with no
 city of its own inside, as San Francisco), which is its own city."""

    def __init__(self, places: list[dict]):
        self.items = [(shape(f["geometry"]), f["properties"]["name"], f["properties"]["admin_level"]) for f in places]
        self.tree = shapely.STRtree([g for g, _, _ in self.items])
        cities = [g for g, _, lv in self.items if lv == 8]
        self.consolidated = set()
        for g, nm, lv in self.items:
            if lv == 6 and sum(g.intersection(c).area for c in cities if c.intersects(g)) < 0.01 * g.area:
                self.consolidated.add(nm)

    @staticmethod
    def _mid(f):
        g = f["geometry"]
        c = g["coordinates"]
        if g["type"] == "Point":
            return c
        if g["type"] == "LineString":
            return c[len(c) // 2] if len(c) > 2 else [(c[0][0] + c[-1][0]) / 2, (c[0][1] + c[-1][1]) / 2]
        p = f["properties"]
        if "cx" in p:
            return [p["cx"], p["cz"]]
        ring = c[0] if g["type"] == "Polygon" else c[0][0]
        return [sum(q[0] for q in ring[:-1]) / (len(ring) - 1), sum(q[1] for q in ring[:-1]) / (len(ring) - 1)]

    def __call__(self, feats):
        if not feats or not self.items:
            return feats
        pts = shapely.points(np.array([self._mid(f) for f in feats], dtype=float))
        a, b = self.tree.query(pts, predicate="within")
        city, county = {}, {}
        for i, j in zip(a, b):
            _, nm, lv = self.items[j]
            (city if lv == 8 else county)[int(i)] = nm
        for i, f in enumerate(feats):
            p = f["properties"]
            if i in county:
                p.setdefault("county", county[i])
            if i in city:
                p.setdefault("city", city[i])
            elif i in county:
                p.setdefault("city", county[i] if county[i] in self.consolidated else
                             f"{county[i]} (unincorporated)")
        return feats


def _write(path: Path, feats) -> int:
    n = 0
    with open(path, "w") as f:
        for ft in feats:
            f.write(json.dumps(ft, separators=(",", ":"), ensure_ascii=False))
            f.write("\n")
            n += 1
    return n


def _feature(geom: dict, props: dict) -> dict:
    return {"type": "Feature", "geometry": geom, "properties": {k: v for k, v in props.items() if v is not None}}


def _geom(g) -> dict:
    """A shapely polygon or multipolygon as GeoJSON-like rings in plan metres, rounded to the centimetre."""
    if g.geom_type == "Polygon":
        return {"type": "Polygon", "coordinates": [_r(g.exterior.coords)] + [_r(i.coords) for i in g.interiors]}
    polys = [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon" and not p.is_empty]
    if len(polys) == 1:
        return _geom(polys[0])
    return {"type": "MultiPolygon",
            "coordinates": [[_r(p.exterior.coords)] + [_r(i.coords) for i in p.interiors] for p in polys]}


def _area_rings(a):
    """An osmium area's polygons as [(outer [(lon, lat)], [inner ...])]."""
    out = []
    for outer in a.outer_rings():
        o = [(n.lon, n.lat) for n in outer]
        inners = [[(n.lon, n.lat) for n in inner] for inner in a.inner_rings(outer)]
        out.append((o, inners))
    return out


def read(pbf: Path, box) -> dict:
    """The objects a map needs whose geometry reaches into box (west, south, east, north), as plain Python data."""
    W, S, E, N = box

    def inbox(lon, lat):
        return W <= lon <= E and S <= lat <= N

    got = defaultdict(list)
    skipped = Counter()
    fp = osmium.FileProcessor(str(pbf)).with_areas().with_filter(osmium.filter.KeyFilter(*KEYS))
    for o in fp:
        t = o.tags
        if o.is_node():
            loc = o.location
            if not loc.valid() or not inbox(loc.lon, loc.lat):
                continue
            pl = t.get("place")
            keep = [(k, v) for k, v in ((k, t.get(k)) for k in ("highway", "barrier")) if (k, v) in NODE_KEEP]
            if keep or pl in PLACES:
                got["nodes"].append({"id": o.id, "lon": loc.lon, "lat": loc.lat, "tags": dict(t)})
        elif o.is_way():
            hw, rw, nat = t.get("highway"), t.get("railway"), t.get("natural")
            if not (hw in roads.ROAD or rw in RAIL or nat == "coastline"):
                continue
            try:
                nodes = [(n.ref, n.lon, n.lat) for n in o.nodes]
            except osmium.InvalidLocationError:
                skipped["way without node locations"] += 1
                continue
            if len(nodes) < 2 or not any(inbox(n[1], n[2]) for n in nodes):
                continue
            if nat == "coastline":
                got["coast"].append({"id": o.id, "nodes": nodes})
            elif hw in roads.ROAD:
                td = dict(t)
                if not roads.is_public_road(td):
                    skipped[f"road not public ({td.get('service') or td.get('access') or hw})"] += 1
                    continue
                got["roads"].append({"id": o.id, "nodes": nodes, "tags": {k: td[k] for k in ROAD_TAGS if k in td}})
            elif rw in RAIL:
                if t.get("service") in ("yard", "siding", "spur", "crossover") or t.get("disused") == "yes":
                    continue
                got["rail"].append({"id": o.id, "nodes": nodes, "tags": dict(t)})
        elif o.is_area():
            b, nat, lu, le, bd = t.get("building"), t.get("natural"), t.get("landuse"), t.get("leisure"), \
                t.get("boundary")
            what = None
            if b and b != "no":
                what = "buildings"
            elif t.get("building:part") not in (None, "no"):
                what = "parts"
            elif nat == "water" or lu in WATER_LANDUSE or t.get("waterway") == "riverbank":
                what = "water"
            elif le in PARKS:
                what = "parks"
            elif bd == "administrative" and t.get("admin_level") in ("6", "8") and not o.from_way():
                what = "places"
            if what is None:
                continue
            try:
                rings = _area_rings(o)
            except osmium.InvalidLocationError:
                skipped[f"{what} without node locations"] += 1
                continue
            if not rings:
                continue
            if what in ("buildings", "parts"):
                lon, lat = rings[0][0][0]
                if not inbox(lon, lat):
                    continue
            else:
                xs = [p[0] for r in rings for p in r[0]]
                ys = [p[1] for r in rings for p in r[0]]
                if max(xs) < W or min(xs) > E or max(ys) < S or min(ys) > N:
                    continue
            oid = f"{'way' if o.from_way() else 'relation'}/{o.orig_id()}"
            keep_tags = {k: t[k] for k in BUILDING_TAGS + PART_TAGS if k in t} if what in ("buildings", "parts") \
                else dict(t)
            got[what].append({"id": oid, "rings": rings, "tags": keep_tags})
    got["skipped"] = dict(skipped)
    return got


class _Proj:
    """Projects many point lists at once (pyproj on whole arrays)."""

    def __init__(self, frame: Frame):
        self.fr = frame

    def lists(self, lists):
        lens = [len(p) for p in lists]
        if not lens:
            return []
        lon = np.fromiter((q[0] for p in lists for q in p), float, sum(lens))
        lat = np.fromiter((q[1] for p in lists for q in p), float, sum(lens))
        x, z = self.fr.xz(lon, lat)
        out, k = [], 0
        for n in lens:
            out.append(np.column_stack([x[k:k + n], z[k:k + n]]))
            k += n
        return out


def _split_roads(ways, prj: _Proj, area_xz):
    """Edges between junctions, each kept when its middle is inside the area."""
    use = Counter()
    for w in ways:
        ids = [n[0] for n in w["nodes"]]
        for i, r in enumerate(ids):
            use[r] += 1 if 0 < i < len(ids) - 1 else 2  # a way's end is always a junction
    pts = prj.lists([[(n[1], n[2]) for n in w["nodes"]] for w in ways])
    edges = []
    for w, xz in zip(ways, pts):
        ids = [n[0] for n in w["nodes"]]
        cut = [0] + [i for i in range(1, len(ids) - 1) if use[ids[i]] >= 2] + [len(ids) - 1]
        for k, (a, b) in enumerate(zip(cut, cut[1:])):
            seg = xz[a:b + 1]
            edges.append({"way": w, "seq": k, "of": len(cut) - 1, "xz": seg, "from": ids[a], "to": ids[b],
                          "nodes": ids[a:b + 1]})
    mids = []
    for e in edges:
        ls = LineString(e["xz"])
        e["len"] = ls.length
        m = ls.interpolate(0.5, normalized=True)
        mids.append((m.x, m.y))
    mids = np.array(mids) if mids else np.zeros((0, 2))
    inside = shapely.contains_xy(area_xz, mids[:, 0], mids[:, 1]) if len(mids) else []
    return [e for e, ok in zip(edges, inside) if ok and e["len"] > 0.1], len(edges)


def _decks(edges):
    """Stacked roadways: a freeway, ramp or highway bridge or tunnel with one running the other way within 15 m of
 its middle on another layer is the upper or lower deck (OSM's layer decides)."""
    cand = [e for e in edges if e["p"]["road"] != "street" and (e["p"].get("bridge") or e["p"].get("tunnel"))]
    if not cand:
        return 0
    lines = [LineString(e["xz"]) for e in cand]
    tree = shapely.STRtree(lines)
    n = 0
    for i, e in enumerate(cand):
        ls = lines[i]
        mid = ls.interpolate(0.5, normalized=True)
        d = e["dir"]
        others = []
        for j in tree.query(mid.buffer(15)):
            if j == i:
                continue
            o = cand[j]
            if o["p"]["layer"] == e["p"]["layer"] or o["dir"][0] * d[0] + o["dir"][1] * d[1] >= -0.5:
                continue
            if lines[j].distance(mid) < 15:
                others.append(o)
        if others:
            e["p"]["deck"] = "upper" if e["p"]["layer"] > max(o["p"]["layer"] for o in others) else "lower"
            n += 1
    return n


def _route_axes(edges, axes: dict) -> dict:
    """The signed axis of every numbered route on the map: given (axes), else by the parity of a one- or two-digit
 number, else by the route's own shape on the map (its ways' extent north and south against east and west)."""
    ext = defaultdict(lambda: [1e18, 1e18, -1e18, -1e18])
    for e in edges:
        r = roads.route(e["way"]["tags"].get("ref"))
        if r and e["way"]["tags"].get("highway") in roads.FREEWAY:
            b = ext[f"{r[0]} {r[1]}"]
            for x, z in (e["xz"][0], e["xz"][-1]):
                b[0], b[1], b[2], b[3] = min(b[0], x), min(b[1], z), max(b[2], x), max(b[3], z)
    out = {}
    for key, b in ext.items():
        out[key] = roads.signed_axis(key, axes) or ("NS" if b[3] - b[1] > b[2] - b[0] else "EW")
    return out


def _road_features(edges, junction_names, axes: dict | None = None):
    feats = []
    axis = _route_axes(edges, axes or {})
    for e in edges:
        w, t = e["way"], e["way"]["tags"]
        xz = e["xz"]
        L = e["len"]
        ln = roads.lanes(t, L)
        if ln["reversed"]:
            xz = xz[::-1]
            e["from"], e["to"] = e["to"], e["from"]
        dx, dz = xz[-1][0] - xz[0][0], xz[-1][1] - xz[0][1]
        nrm = math.hypot(dx, dz) or 1.0
        e["dir"] = (dx / nrm, dz / nrm)
        e["xz"] = xz
        r = roads.route(t.get("ref"))
        hd, bearing = roads.heading(t, dx, dz, axis.get(f"{r[0]} {r[1]}") if r else None)
        hw = t["highway"]
        p = {"osm_id": f"way/{w['id']}", "edge": f"way/{w['id']}#{e['seq']}", "edge_of": e["of"],
             "name": t.get("name"), "ref": t.get("ref"), "road": roads.road_class(hw), "osm_highway": hw,
             "service": t.get("service"), "junction": t.get("junction"),
             "bridge": t.get("bridge") not in (None, "no"), "bridge_name": t.get("bridge:name"),
             "tunnel": t.get("tunnel") not in (None, "no"), "tunnel_name": t.get("tunnel:name"),
             "layer": roads.layer(t), "deck": None, "heading": hd, "bearing_deg": round(bearing, 1),
             **{k: v for k, v in ln.items() if k != "reversed"},
             "maxspeed": t.get("maxspeed"), "maxspeed_advisory": t.get("maxspeed:advisory"),
             "length_m": round(L, 2), **roads.widths(t, ln["lanes"]), "sidewalk": t.get("sidewalk"),
             "surface": t.get("surface"), "toll": t.get("toll"), "hov": t.get("hov"),
             "destination": t.get("destination"), "destination_ref": t.get("destination:ref"),
             "cars": roads.cars(t), "from_node": e["from"], "to_node": e["to"],
             "access": t.get("access"), "source": "osm"}
        e["p"] = p
    n_decks = _decks(edges)
    for e in edges:
        feats.append(_feature({"type": "LineString", "coordinates": _r(e["xz"])}, e["p"]))
    return feats, n_decks


def _interchanges(edges, junction_names):
    """Clusters of freeway ramps: ramps that share a node, or whose middles are within 250 m, are one interchange;
 it names the freeways, highways and streets its ramps meet."""
    ramps = [e for e in edges if e["p"]["road"] == "ramp"]
    if not ramps:
        return []
    parent = list(range(len(ramps)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_node = defaultdict(list)
    for i, e in enumerate(ramps):
        by_node[e["from"]].append(i)
        by_node[e["to"]].append(i)
    for ids in by_node.values():
        for j in ids[1:]:
            parent[find(j)] = find(ids[0])
    mids = np.array([LineString(e["xz"]).interpolate(0.5, normalized=True).coords[0] for e in ramps])
    tree = shapely.STRtree(shapely.points(mids))
    for i, j in zip(*tree.query(shapely.points(mids), predicate="dwithin", distance=250)):
        parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i in range(len(ramps)):
        groups[find(i)].append(i)
    # what each ramp's ends touch
    touch = defaultdict(set)
    for e in edges:
        if e["p"]["road"] == "ramp":
            continue
        label = e["p"]["ref"] or e["p"]["name"]
        if label:
            touch[e["from"]].add((e["p"]["road"], label))
            touch[e["to"]].add((e["p"]["road"], label))
    out = []
    for k, idx in enumerate(sorted(groups.values(), key=lambda g: min(ramps[i]["way"]["id"] for i in g))):
        meets = set()
        for i in idx:
            for nd in (ramps[i]["from"], ramps[i]["to"]):
                meets |= touch.get(nd, set())
        fw = sorted({lab for road, lab in meets if road in ("freeway", "highway")})
        st = sorted({lab for road, lab in meets if road == "street"})
        c = mids[idx].mean(axis=0)
        names = sorted({junction_names[n] for i in idx for n in (ramps[i]["from"], ramps[i]["to"])
                        if junction_names.get(n)})
        out.append(_feature({"type": "Point", "coordinates": [round(float(c[0]), 2), round(float(c[1]), 2)]},
                            {"kind": "interchange", "id": f"interchange-{k}", "ramps": len(idx),
                             "freeways": fw, "streets": st[:6], "freeway_to_freeway": len(
                                 {f.split(";")[0] for f in fw}) >= 2, "exit_names": names[:4] or None,
                             "length_m": round(sum(ramps[i]["len"] for i in idx), 1), "source": "osm"}))
    return out


def extract(pbf: Path, area_path: Path, out: Path, lon0: float, lat0: float, workers: int = 4,
            sea_split_lon: float | None = None, axes: dict | None = None) -> dict:
    """sea_split_lon: cut the sea there into a west and an east part (side: west or east), as where a bay meets
 the ocean (the Golden Gate). axes: how three-digit routes are signed, by ref ({'I 880': 'NS'})."""
    t0 = time.time()
    out.mkdir(parents=True, exist_ok=True)
    area_ll = shape(json.loads(area_path.read_text())["geometry"])
    W, S, E, N = area_ll.bounds
    # the read reaches 3 km past the area, beyond the 2 km the sea is drawn over (degrees of longitude are shorter)
    margin = 3000 / (111320 * math.cos(math.radians((S + N) / 2)))
    box = (W - margin, S - margin, E + margin, N + margin)
    fr = Frame(lon0, lat0)
    prj = _Proj(fr)
    ax, az = fr.xz(np.array(area_ll.exterior.coords)[:, 0], np.array(area_ll.exterior.coords)[:, 1])
    area_xz = Polygon(np.column_stack([ax, az]))
    shapely.prepare(area_xz)
    # the read is the slow part: kept beside the layers, reused while the file, the box and this module's read are
    # the same (delete it to read again)
    cache = out / "read.pickle"
    key = {"pbf": pbf.name, "size": pbf.stat().st_size, "mtime": int(pbf.stat().st_mtime), "box": list(box),
           "read": READ_VERSION}
    got = None
    if cache.exists():
        with open(cache, "rb") as f:
            k, got = pickle.load(f)
        if k != key:
            got = None
    if got is None:
        got = read(pbf, box)
        with open(cache, "wb") as f:
            pickle.dump((key, got), f, protocol=5)
    t_read = time.time() - t0
    meta = {"pbf": pbf.name, "area_km2": round(area_xz.area / 1e6, 1), "box_lonlat": box,
            "origin": {"lon": lon0, "lat": lat0}, "projection": fr.proj, "read_s": round(t_read, 1),
            "skipped": got["skipped"], "counts": {}}
    hdr = osmium.io.Reader(str(pbf), osmium.osm.NOTHING).header()
    meta["osm_timestamp"] = hdr.get("osmosis_replication_timestamp")
    C = meta["counts"]

    def polys(items):
        flat = [r for it in items for (o, inn) in it["rings"] for r in [o] + inn]
        xz = iter(prj.lists(flat))
        res = []
        for it in items:
            ps = []
            for o, inn in it["rings"]:
                oo = next(xz)
                ii = [next(xz) for _ in inn]
                if len(oo) >= 4:
                    ps.append(Polygon(oo, [h for h in ii if len(h) >= 4]))
            res.append(ps)
        return res

    # places: city and county outlines (not cut), for naming
    pl = []
    for it, ps in zip(got["places"], polys(got["places"])):
        if not ps:
            continue
        g = shapely.make_valid(shapely.MultiPolygon(ps) if len(ps) > 1 else ps[0])
        if g.intersects(area_xz):
            t = it["tags"]
            pl.append(_feature(_geom(g), {"osm_id": it["id"], "name": t.get("name"), "admin_level":
                                          int(t.get("admin_level")), "wikidata": t.get("wikidata")}))
    C["places"] = _write(out / "places.ndjson", pl)
    namer = _Namer(pl)


    # ---- roads: split at junctions, kept when the middle is inside ----
    edges, n_all = _split_roads(got["roads"], prj, area_xz)
    junction_names = {n["id"]: n["tags"].get("name") or n["tags"].get("ref") for n in got["nodes"]
                      if n["tags"].get("highway") == "motorway_junction"}
    road_feats, n_decks = _road_features(edges, junction_names, axes)
    meta["route_axes"] = _route_axes(edges, axes or {})
    C["road_ways"] = len({e["way"]["id"] for e in edges})
    C["road_edges"] = len(edges)
    C["road_edges_outside"] = n_all - len(edges)
    C["decks"] = n_decks
    km = Counter()
    for e in edges:
        km[e["p"]["osm_highway"]] += e["len"]
    C["road_km_by_class"] = {k: round(v / 1000, 1) for k, v in km.most_common()}
    C["roads"] = _write(out / "roads.ndjson", namer(road_feats))
    ic = _interchanges(edges, junction_names)
    C["interchanges"] = _write(out / "interchanges.ndjson", namer(ic))
    C["interchanges_freeway_to_freeway"] = sum(1 for f in ic if f["properties"]["freeway_to_freeway"])
    del road_feats

    # ---- rail ----
    rail = []
    pts = prj.lists([[(n[1], n[2]) for n in w["nodes"]] for w in got["rail"]])
    for w, xz in zip(got["rail"], pts):
        if len(xz) < 2:
            continue
        ls = LineString(xz)
        if not area_xz.intersects(ls):
            continue
        t = w["tags"]
        rail.append(_feature({"type": "LineString", "coordinates": _r(xz)}, {
            "osm_id": f"way/{w['id']}", "railway": t.get("railway"), "name": t.get("name"),
            "operator": t.get("operator"), "usage": t.get("usage"),
            "underground": t.get("tunnel") == "yes" or t.get("railway") == "subway" or roads.layer(t) < 0,
            "bridge": t.get("bridge") not in (None, "no"), "source": "osm"}))
    C["rail"] = _write(out / "rail.ndjson", namer(rail))

    # ---- polygons: buildings by their centre; water and parks cut to the area ----
    bl = got["buildings"]
    bpolys = polys(bl)
    cents = np.array([p[0].centroid.coords[0] if p else (1e12, 1e12) for p in bpolys])
    inside = shapely.contains_xy(area_xz, cents[:, 0], cents[:, 1]) if len(cents) else []
    # building parts (OSM building:part), each with its own height, matched to the building holding its centre
    parts = got.get("parts", [])
    ppolys = polys(parts)
    kept = [i for i, ok in enumerate(inside) if ok and bpolys[i]]
    tree = shapely.STRtree([bpolys[i][0] for i in kept])
    part_feats, owner_max, owner_n, pcount = [], {}, Counter(), Counter()
    for it, ps in zip(parts, ppolys):
        if not ps:
            continue
        c = ps[0].centroid
        if not area_xz.contains(c):
            pcount["outside the area"] += 1
            continue
        t = it["tags"]
        h = _height(t.get("height"))
        lv = roads.num(t.get("building:levels"))
        hsrc_p = "osm:height" if h else ("osm:levels x 3.5 m" if lv else None)
        if not h and lv:
            h = round(lv * LEVEL_M, 2)
        mh = _height(t.get("min_height"))
        if mh is None and roads.num(t.get("building:min_level")):
            mh = round(roads.num(t.get("building:min_level")) * LEVEL_M, 2)
        own = [kept[j] for j in tree.query(c, predicate="within")]
        owner = min(own, key=lambda i: bpolys[i][0].area) if own else None
        if not h or (mh or 0) >= h:
            pcount["no height (or its bottom at its top)"] += 1
            continue
        pcount["kept" if owner is not None else "kept, in no building"] += 1
        if owner is not None:
            owner_max[owner] = max(owner_max.get(owner, 0), h)
            owner_n[owner] += 1
        g = ps[0] if len(ps) == 1 else shapely.MultiPolygon(ps)
        part_feats.append(_feature(_geom(g), {
            "osm_id": it["id"], "owner": bl[owner]["id"] if owner is not None else None, "height_m": h,
            "min_height_m": mh or 0.0, "height_source": hsrc_p, "levels": lv, "roof_shape": t.get("roof:shape"),
            "colour_tag": t.get("building:colour") or t.get("colour"), "name": t.get("name"), "source": "osm"}))
    C["parts"] = _write(out / "parts.ndjson", namer(part_feats))
    C["parts_read"] = dict(pcount)
    feats = []
    hsrc = Counter()
    for bi, (it, ps, ok, c) in enumerate(zip(bl, bpolys, inside, cents)):
        if not ok:
            continue
        t = it["tags"]
        h = _height(t.get("height"))
        lv = roads.num(t.get("building:levels"))
        if h:
            src = "osm:height"
        elif lv:
            h, src = round(lv * LEVEL_M + (roads.num(t.get("roof:levels"), 0) or 0) * LEVEL_M, 2), "osm:levels x 3.5 m"
        else:
            b = t.get("building")
            h = 3.0 if b in ("garage", "garages", "shed", "carport", "kiosk") else (5.0 if b == "roof" else 7.0)
            src = "default by building type (OSM has no height)"
        hsrc[src] += 1
        g = ps[0] if len(ps) == 1 else shapely.MultiPolygon(ps)
        if not g.is_valid:
            g = shapely.make_valid(g)
            if g.geom_type not in ("Polygon", "MultiPolygon"):
                g = shapely.MultiPolygon([q for q in getattr(g, "geoms", []) if q.geom_type == "Polygon"])
            if g.is_empty:
                continue
        feats.append(_feature(_geom(g), {
            "osm_id": it["id"], "osm_building": t.get("building"), "name": t.get("name"), "height_m": h,
            "height_source": src, "levels": lv, "min_height_m": _height(t.get("min_height")),
            "colour_tag": t.get("building:colour"), "roof_colour": t.get("roof:colour"),
            "roof_shape": t.get("roof:shape"), "start_date": t.get("start_date"),
            "address": " ".join(v for v in (t.get("addr:housenumber"), t.get("addr:street")) if v) or None,
            "amenity": t.get("amenity"), "shop": t.get("shop"), "tourism": t.get("tourism"),
            "material": t.get("building:material"), "wikidata": t.get("wikidata"),
            "area_m2": round(g.area, 1), "cx": round(float(c[0]), 2), "cz": round(float(c[1]), 2),
            "parts": owner_n.get(bi, 0), "height_parts_m": owner_max.get(bi), "source": "osm"}))
    C["buildings"] = _write(out / "buildings.ndjson", namer(feats))
    C["building_height_sources"] = dict(hsrc)
    del feats, bpolys

    def cut(items, kind_props):
        res = []
        for it, ps in zip(items, polys(items)):
            if not ps:
                continue
            g = ps[0] if len(ps) == 1 else shapely.MultiPolygon(ps)
            if not g.is_valid:
                g = shapely.make_valid(g)
            if not g.intersects(area_xz):
                continue
            whole = g.area
            g = g.intersection(area_xz)
            if g.is_empty or g.area < 1:
                continue
            g = shapely.MultiPolygon([q for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon"]) \
                if g.geom_type not in ("Polygon", "MultiPolygon") else g
            if g.is_empty:
                continue
            res.append(_feature(_geom(g), {"osm_id": it["id"], **kind_props(it["tags"]), "area_m2": round(g.area, 1),
                                           "cut_to_area": g.area < whole - 1, "source": "osm"}))
        return res

    water = cut(got["water"], lambda t: {"water": t.get("water") or t.get("landuse") or
                                         ("river" if t.get("waterway") else "water"), "name": t.get("name")})
    # the sea: OSM's coastline over the area's box, then cut to the area
    cw = got["coast"]
    xz = prj.lists([[(n[1], n[2]) for n in w["nodes"]] for w in cw])
    chains = coast.join_by_nodes([([n[0] for n in w["nodes"]], [tuple(map(float, q)) for q in p])
                                  for w, p in zip(cw, xz)])
    bx = area_xz.bounds
    seas, sstats = coast.sea(chains, (bx[0] - 2000, bx[1] - 2000, bx[2] + 2000, bx[3] + 2000))
    sea_feats = []
    sx = float(fr.xz(sea_split_lon, lat0)[0]) if sea_split_lon is not None else None
    for rings in seas:
        g = Polygon(rings[0], rings[1:])
        if not g.is_valid:
            g = shapely.make_valid(g)
        g = g.intersection(area_xz)
        sides = [(None, g)] if sx is None else [
            ("west", shapely.clip_by_rect(g, -1e9, -1e9, sx, 1e9)), ("east", shapely.clip_by_rect(g, sx, -1e9, 1e9, 1e9))]
        for side, gg in sides:
            for q in getattr(gg, "geoms", [gg]):
                if q.geom_type == "Polygon" and q.area > 1000:
                    sea_feats.append(_feature(_geom(q), {"water": "sea", "name": None, "side": side,
                                                         "area_m2": round(q.area, 1), "source": "osm:coastline"}))
    C["coastline"] = sstats
    C["sea_polygons"] = len(sea_feats)
    C["water"] = _write(out / "water.ndjson", namer(sea_feats + water))
    parks = cut(got["parks"], lambda t: {"park_type": t.get("leisure"), "name": t.get("name")})
    C["parks"] = _write(out / "parks.ndjson", namer(parks))

    # nodes
    nd = got["nodes"]
    xz = prj.lists([[(n["lon"], n["lat"])] for n in nd])
    nfeats, ncount = [], Counter()
    for n, p in zip(nd, xz):
        x, z = float(p[0][0]), float(p[0][1])
        if not area_xz.contains(shapely.Point(x, z)):
            continue
        t = n["tags"]
        what = t.get("highway") if t.get("highway") in ("traffic_signals", "stop", "motorway_junction", "give_way") \
            else ("toll_booth" if t.get("barrier") == "toll_booth" else "place")
        ncount[what] += 1
        nfeats.append(_feature({"type": "Point", "coordinates": [round(x, 2), round(z, 2)]}, {
            "node": what, "osm_id": f"node/{n['id']}", "name": t.get("name"), "ref": t.get("ref"),
            "place": t.get("place"), "direction": t.get("direction"), "stop": t.get("stop"),
            "traffic_signals": t.get("traffic_signals"), "population": t.get("population"), "source": "osm"}))
    C["nodes"] = dict(ncount)
    _write(out / "nodes.ndjson", namer(nfeats))
    meta["total_s"] = round(time.time() - t0, 1)
    (out / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(json.dumps(meta, indent=1))
    return meta
