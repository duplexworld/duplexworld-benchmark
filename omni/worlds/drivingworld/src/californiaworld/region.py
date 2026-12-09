# C03, the Bay Area map: C02's three parts as built, the rest of the ring from citymap's OSM layers
"""Inside C02's three parts (downtown San Francisco, the Bay Bridge with the islands, downtown Oakland) the map is
C02's build, unchanged. Outside them it is OpenStreetMap from the Geofabrik extract, read by tools/citymap into
plan-metre layers (data/region/work/osm/), and DataSF's city-wide lists for the rest of San Francisco (footprints
with their LiDAR heights, the Assessor roll for colour, signals, stop signs). Words as in GLOSSARY.md.

Kinds, as C02's, plus: interchange (a cluster of freeway ramps), exit (a numbered motorway junction), toll_booth,
give_way, place (a city's or a neighbourhood's name). Every feature has its C03 stage (1 outline and water,
2 freeways and interchanges, 3 all other roads, 4 buildings, 5 street things and dots) and `_z`, the lowest tile
level that shows it (the page's level of detail). The output is NDJSON, one feature a line; citymap then adds
ground heights (USGS 3DEP) and cuts it into tiles.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from . import colour, config, geo
from .build import SIGNAL_TYPES, _clean, datasf_footprint, norm_name
from .patch import Area

# OSM's named colours (building:colour=red, roof:colour=white) as building materials rather than the screen's pure
# colours; C02's parts keep C01's reading (the named colour as it is)
SOFT = {"red": "#b4553f", "darkred": "#8a3d31", "maroon": "#7d3b33", "brown": "#8b6a4f", "white": "#efece4",
        "grey": "#a9a8a2", "gray": "#a9a8a2", "silver": "#bfc2c3", "black": "#4a4a48", "yellow": "#d8c27e",
        "orange": "#c9843f", "beige": "#d8cbb0", "tan": "#c8ae86", "green": "#7f9a6a", "darkgreen": "#5f7651",
        "blue": "#6f87a1", "lightblue": "#a9bfd1", "pink": "#d6aaa0", "lightgrey": "#c9c8c2", "lightgray": "#c9c8c2",
        "darkgrey": "#7a7a76", "darkgray": "#7a7a76", "purple": "#7d6a8a", "cream": "#ebe2c8", "sandybrown": "#c9a27a",
        "olive": "#8a8a5a", "teal": "#5e8a86", "navy": "#4a5a78", "gold": "#c9ab5a"}


def stage_of(p: dict) -> int:
    """C03's stage of a feature (C02's own stages are build.stage_of)."""
    k = p["kind"]
    a = p.get("area")
    if k in ("water", "place") or (k == "area" and a in ("park", "island")):
        return 1
    if k in ("roadway", "interchange", "exit", "toll_booth") or (k == "area" and a == "toll_plaza") or \
            (k == "lane" and p.get("roadway")):
        return 2
    if k in ("street", "lane", "rail", "signal", "stop_sign", "give_way", "area"):
        return 3
    if k in ("footprint", "part"):
        return 4
    return 5


STREET_LEVEL = {"primary": 4, "primary_link": 5, "secondary": 5, "secondary_link": 6, "tertiary": 6,
                "tertiary_link": 6, "unclassified": 6, "residential": 6, "living_street": 7, "road": 6}
# DataSF's street class codes (C01's streets with no OSM match): 1 freeway, 2 highway, 3 major, 4 arterial,
# 5 collector, 0 and 6 minor (our reading of the city's codes)
CLASSCODE_LEVEL = {"1": 4, "2": 4, "3": 4, "4": 5, "5": 6}


def level_of(p: dict) -> int:
    """The lowest tile level (2: 32 km tiles, the whole bay; 8: 512 m tiles, one street) a feature is drawn at."""
    k = p["kind"]
    if k == "water":
        a = p.get("area_m2") or 0
        return 2 if p.get("water") in ("sea", "bay") or a >= 5e5 else (5 if a >= 2e4 else 7)
    if k == "area":
        ar = p.get("area")
        if ar == "park":
            a = p.get("area_m2") or 0
            return 2 if a >= 1e6 else (5 if a >= 5e4 else 7)
        if ar == "island":
            return 2
        return 8 if ar == "crossing" else 7
    if k == "roadway":
        return 5 if p.get("road") == "ramp" else 2
    if k == "street":
        hw = p.get("osm_highway")
        if hw:
            return STREET_LEVEL.get(hw, 7)
        return CLASSCODE_LEVEL.get(str(p.get("classcode")), 6)
    if k == "rail":
        return 5 if p.get("railway") in ("rail", "subway") else 6
    if k == "place":
        return 2 if p.get("place") in ("city", "town") else (5 if p.get("place") in ("village", "hamlet") else 6)
    if k == "interchange":
        return 5
    if k in ("footprint", "exit", "toll_booth", "signal"):
        return 7
    if k == "marker":
        return 7 if p.get("marker") == "car" else 8
    return 8  # lane, part, stop_sign, give_way, trees, furniture, people


def _ndjson(path: Path):
    with open(path) as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def _poly_area(g) -> float:
    polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    return sum(abs(geo.ring_area(p[0])) - sum(abs(geo.ring_area(h)) for h in p[1:]) for p in polys)


def label_point(g: dict):
    """A point inside a polygon near the middle of its box, for its name (a grid of points, the nearest inside)."""
    polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    big = max(polys, key=lambda p: abs(geo.ring_area(p[0])))
    bx = geo.bbox(big[0])
    mid = ((bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2)
    step = max(20.0, min(bx[2] - bx[0], bx[3] - bx[1]) / 12)
    best = None
    for i in range(int((bx[2] - bx[0]) / step) + 1):
        for j in range(int((bx[3] - bx[1]) / step) + 1):
            q = (bx[0] + step * i, bx[1] + step * j)
            if (best is None or math.dist(q, mid) < math.dist(best, mid)) and geo.point_in_polygon(q, big):
                best = q
    return [round(best[0], 1), round(best[1], 1)] if best else None


def _mid(line):
    return geo.along(line, geo.length(line) / 2)[0]


class _Writer:
    """Writes the features of the stages built so far, with their stage and level, and counts them."""

    def __init__(self, path: Path, stage: int):
        self.f = open(path, "w")
        self.stage = stage
        self.kinds = Counter()
        self.by = defaultdict(Counter)
        self.n = 0

    def __call__(self, geometry: dict, props: dict, count: str | None = None):
        st = stage_of(props)
        if st > self.stage:
            return False
        props = _clean(props)  # OSM's names and destinations carry en dashes; our text never does
        props["stage"] = st
        props["_z"] = level_of(props)
        self.f.write(json.dumps({"type": "Feature", "geometry": geometry, "properties": props},
                                separators=(",", ":"), ensure_ascii=False))
        self.f.write("\n")
        k = props["kind"] if props["kind"] not in ("area", "marker") else \
            f"{props['kind']}:{props.get('area') or props.get('marker')}"
        self.kinds[k] += 1
        if count:
            self.by[count][props.get("source") or "none"] += 1
        self.n += 1
        return True

    def close(self):
        self.f.close()


def merge(m02: dict, cfg: dict, osm_dir: Path, region_dir: Path, out: Path, stage: int,
          built_at: str | None = None) -> dict:
    """Write the Bay Area's features (stages 1 to `stage`) to out (NDJSON); return the map's header."""
    bc = cfg["bayarea"]
    mc = cfg["map2d"]
    area02 = Area.from_config(cfg)
    fr = area02.frame
    ring = geo.close([fr.xz(*q) for q in bc["ring"]])
    W = _Writer(out, stage)
    counts: dict = {}
    notes: list[str] = []
    km = Counter()
    lanes_n = Counter()
    lane_m = 0.0

    def in_c02(xz, tol=0.0):
        return area02.part_at(xz, tol)

    # ---- C02's three parts, as C02 built them (its bay polygon gives way to the region's sea) ----
    c02_ids = defaultdict(set)
    for f in m02["features"]:
        p = dict(f["properties"])
        if p["kind"] == "water" and p.get("water") == "bay":
            continue
        if p["kind"] in ("water", "area") and p.get("area_m2") is None and f["geometry"]["type"] in \
                ("Polygon", "MultiPolygon"):
            p["area_m2"] = round(_poly_area(f["geometry"]), 1)
        p["c02"] = True
        if p.get("osm_id"):
            c02_ids[p["kind"]].add(p["osm_id"])
        if p["kind"] == "footprint":
            c02_ids["footprint_id"].add(str(p["id"]))
        if not W(f["geometry"], p, count=p["kind"] if p["kind"] in ("footprint", "signal", "stop_sign") else None):
            continue
        if p["kind"] in ("street", "roadway"):
            km[p.get("osm_highway") or f"datasf class {p.get('classcode')}"] += p["length_m"]
        if p["kind"] == "lane":
            lanes_n["c02 lane lines"] += 1
            lane_m += geo.length(f["geometry"]["coordinates"])
    counts["c02_features"] = W.n

    # ---- roads: OSM edges outside C02's parts ----
    if stage >= 2:
        n_rw = Counter()
        for f in _ndjson(osm_dir / "roads.ndjson"):
            p = f["properties"]
            line = f["geometry"]["coordinates"]
            if in_c02(_mid(line), float(mc["street_edge_tolerance_m"])):
                continue
            street = p["road"] == "street"
            if street and stage < 3:
                continue
            p = {"kind": "street" if street else "roadway", **_clean(p)}
            if street:
                p["osm_name"] = p.get("name")
                p["name"] = norm_name(p.get("name"))
                p["road_width_m"] = p.pop("width_m")
                p["oneway_source"] = "osm"
                p["pavement_source"] = "default" if p.get("pavement_m") else "osm: no sidewalk"
            else:
                n_rw[p["road"]] += 1
            if W(f["geometry"], p):
                km[p["osm_highway"]] += p["length_m"]
                lanes_n["region lanes (counted per edge)"] += p["lanes"]
                lane_m += p["lanes"] * p["length_m"]
        counts["roadways_region_by_road"] = dict(n_rw)
        for f in _ndjson(osm_dir / "interchanges.ndjson"):
            W(f["geometry"], {**f["properties"], "kind": "interchange"})

    # ---- water, parks, places (stage 1) ----
    sea = bc.get("sea") or {}
    for f in _ndjson(osm_dir / "water.ndjson"):
        p = f["properties"]
        if p.get("osm_id") and p["osm_id"] in c02_ids["water"]:
            continue
        if p.get("water") == "sea":
            p["name"] = sea.get(p.get("side") or "east")
            p["city"] = None
            p.pop("county", None)
        # a name on the bigger lakes and reservoirs (salt ponds carry survey codes, A10;A11, not names)
        if p.get("name") and any(ch.islower() for ch in p["name"]) and (p.get("area_m2") or 0) >= 1e5 and \
                p.get("water") not in ("sea", "salt_pond", "salt_pool", "salt"):
            p["label_xz"] = label_point(f["geometry"])
        W(f["geometry"], {"kind": "water", **_clean(p)})
    for f in _ndjson(osm_dir / "parks.ndjson"):
        p = f["properties"]
        g = f["geometry"]
        c = (g["coordinates"][0] if g["type"] == "Polygon" else g["coordinates"][0][0])[0]
        if p["osm_id"] in c02_ids["area"] or in_c02(c):
            continue
        W(g, {"kind": "area", "area": "park", **_clean(p)})

    # ---- nodes: signals and stop signs (stage 3), exits and toll booths (2), place names (1) ----
    sig_nodes, stops = [], 0
    for f in _ndjson(osm_dir / "nodes.ndjson"):
        p = f["properties"]
        q = f["geometry"]["coordinates"]
        nd = p.pop("node")
        if nd == "place":
            W(f["geometry"], {"kind": "place", **_clean(p)})
        elif nd == "motorway_junction":
            W(f["geometry"], {"kind": "exit", **_clean(p)})
        elif nd == "toll_booth":
            if not in_c02(q):
                W(f["geometry"], {"kind": "toll_booth", **_clean(p)})
        elif nd == "give_way":
            # yield signs: OSM's everywhere but C02's parts (DataSF has no list of them, C02 drew none)
            if not in_c02(q, float(mc["edge_tolerance_m"])):
                W(f["geometry"], {"kind": "give_way", "facing": p.get("direction"),
                                  **{k: p.get(k) for k in ("osm_id", "city", "county", "source")}})
        elif in_c02(q, float(mc["edge_tolerance_m"])) or p.get("city") == "San Francisco":
            continue  # C02's lists, or DataSF's city-wide lists below
        elif nd == "traffic_signals":
            sig_nodes.append((q, p))
        elif nd == "stop":
            W(f["geometry"], {"kind": "stop_sign", "street": None, "cross_street": None, "facing": p.get("direction"),
                              "stop": p.get("stop"), **{k: p.get(k) for k in ("osm_id", "city", "county", "source")}},
              count="stop_sign")
            stops += 1
    # OSM puts a signal node on each carriageway: nodes within 25 m are one signal (C02's rule, on a grid here)
    cell = 25.0
    grid: dict = defaultdict(list)
    clusters = []
    for q, p in sig_nodes:
        i, j = int(q[0] // cell), int(q[1] // cell)
        best = None
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for cl in grid[(i + di, j + dj)]:
                    if math.dist(q, cl["c"]) < 25 and (best is None or math.dist(q, cl["c"]) < math.dist(q, best["c"])):
                        best = cl
        if best is None:
            best = {"c": q, "pts": [], "ids": [], "p": p}
            clusters.append(best)
            grid[(i, j)].append(best)
        best["pts"].append(q)
        best["ids"].append(int(p["osm_id"].split("/")[1]))
        best["c"] = (sum(a[0] for a in best["pts"]) / len(best["pts"]), sum(a[1] for a in best["pts"]) / len(best["pts"]))
    for cl in clusters:
        W({"type": "Point", "coordinates": [round(cl["c"][0], 2), round(cl["c"][1], 2)]},
          {"kind": "signal", "signal": "SIGNAL", "streets": None, "ped_signal": None, "cnn": None,
           "osm_nodes": len(cl["ids"]), "osm_id": f"node/{min(cl['ids'])}", "city": cl["p"].get("city"),
           "county": cl["p"].get("county"), "source": "osm"}, count="signal")
    counts["osm_signal_nodes_region"] = len(sig_nodes)

    # ---- San Francisco outside C02's parts: DataSF's city-wide signals and stop signs ----
    tol = float(mc["edge_tolerance_m"])
    for r in json.loads((region_dir / "datasf_traffic_signals.json").read_text()):
        if r.get("type") not in SIGNAL_TYPES or not r.get("shape"):
            continue
        q = fr.xz(*r["shape"]["coordinates"])
        part = in_c02(q, tol)
        if part and part.datasf:
            continue
        W({"type": "Point", "coordinates": [round(q[0], 2), round(q[1], 2)]},
          {"kind": "signal", "signal": r.get("type"), "ped_signal": r.get("ped_signal"), "cnn": r.get("cnn"),
           "streets": [s for s in (r.get("street1"), r.get("street2"), r.get("street3"), r.get("street4")) if s],
           "city": "San Francisco", "county": "San Francisco", "source": "datasf"}, count="signal")
    for r in json.loads((region_dir / "datasf_stop_signs.json").read_text()):
        if not r.get("shape"):
            continue
        q = fr.xz(*r["shape"]["coordinates"])
        part = in_c02(q, tol)
        if part and part.datasf:
            continue
        W({"type": "Point", "coordinates": [round(q[0], 2), round(q[1], 2)]},
          {"kind": "stop_sign", "street": r.get("street"), "cross_street": r.get("x_street"),
           "facing": r.get("st_facing"), "corner": r.get("direction"), "status": r.get("status"),
           "city": "San Francisco", "county": "San Francisco", "source": "datasf"}, count="stop_sign")

    # ---- rail ----
    if stage >= 3:
        for f in _ndjson(osm_dir / "rail.ndjson"):
            if f["properties"]["osm_id"] not in c02_ids["rail"]:
                W(f["geometry"], {"kind": "rail", "cable_car": False, **_clean(f["properties"])})

    # ---- buildings: OSM outside San Francisco and C02's parts; DataSF for the rest of San Francisco ----
    sf_osm = []
    if stage >= 4:
        fp_src = Counter()
        col_src = Counter()
        for f in _ndjson(osm_dir / "buildings.ndjson"):
            p = f["properties"]
            g = f["geometry"]
            outer = g["coordinates"][0] if g["type"] == "Polygon" else g["coordinates"][0][0]
            if p.get("city") == "San Francisco":
                sf_osm.append((g, p))
                continue
            c = (p["cx"], p["cz"])
            part = in_c02(c)
            if p["osm_id"] in c02_ids["footprint"] or (part and all(part.contains(q) for q in outer)):
                continue  # C02 has it (or set it aside as a part of another)
            year = None
            sd = str(p.get("start_date") or "")[:4]
            if sd.isdigit() and 1800 <= int(sd) <= 2026:
                year = int(sd)
            tags = {"building": p.get("osm_building"), "building:colour": p.get("colour_tag"),
                    "roof:colour": p.get("roof_colour")}
            col, csrc = colour.pick(tags, year, None)
            csrc = csrc.replace("assessor year built", "osm start_date")
            if col in SOFT:  # a named colour (red, white) as the material it names, not the screen's pure one
                col, csrc = SOFT[col], csrc + " (named colour, softened)"
            col_src[csrc] += 1
            fp_src[p["height_source"]] += 1
            W(g, {"kind": "footprint", "id": f"osm:{p['osm_id']}", "parcel": None, "height_m": p["height_m"],
                  "height_max_m": max(p["height_m"], p.get("height_parts_m") or 0), "ground_m": None, "area_m2": p["area_m2"], "year_built": year,
                  "use": None, "stories": p.get("levels"), "name": p.get("name"), "osm_building": p.get("osm_building"),
                  "osm_id": p["osm_id"], "colour": col, "colour_source": csrc, "roof_colour": p.get("roof_colour"),
                  "roof_shape": p.get("roof_shape"), "parts": p.get("parts", 0), "height_source": p["height_source"],
                  "address": p.get("address"), "amenity": p.get("amenity"), "wikidata": p.get("wikidata"),
                  "city": p.get("city"), "county": p.get("county"), "source": "osm"}, count="footprint")
        # OSM's building parts with their own heights (San Francisco's tall buildings carry their LiDAR maximum)
        n_parts = 0
        for f in _ndjson(osm_dir / "parts.ndjson"):
            p = f["properties"]
            g = f["geometry"]
            c = (g["coordinates"][0] if g["type"] == "Polygon" else g["coordinates"][0][0])[0]
            if p.get("city") == "San Francisco" or in_c02(c) or not p.get("owner"):
                continue
            pc = p.get("colour_tag")
            W(g, {"kind": "part", "osm_id": p["osm_id"], "footprint_id": f"osm:{p['owner']}", "height_m": p["height_m"],
                  "min_height_m": p["min_height_m"], "height_source": p["height_source"], "levels": p.get("levels"),
                  "roof_shape": p.get("roof_shape"), "name": p.get("name"), "colour": SOFT.get(pc, pc) or None,
                  "colour_source": "osm:building:colour" if pc else "footprint", "city": p.get("city"),
                  "county": p.get("county"), "source": "osm"})
            n_parts += 1
        counts["parts_region"] = n_parts
        # DataSF's footprints for the rest of the city, matched to OSM's buildings for names and colour tags
        og = geo.Grid(60)
        for g, p in sf_osm:
            rings = g["coordinates"] if g["type"] == "Polygon" else g["coordinates"][0]
            item = {"rings": rings, "p": p, "area": p["area_m2"], "c": (p["cx"], p["cz"])}
            og.add(geo.bbox(rings[0]), item)
        roll = defaultdict(list)
        for r in json.loads((region_dir / "datasf_assessor_roll.json").read_text()):
            roll[r.get("parcel_number", "")].append(r)
        n_ds = n_after = 0
        for row in json.loads((region_dir / "datasf_building_footprints.json").read_text()):
            if str(row["sf16_bldgid"]) in c02_ids["footprint_id"] or not row.get("shape"):
                continue
            polys = [[geo.close([fr.xz(*q) for q in r_]) for r_ in poly] for poly in row["shape"]["coordinates"]]
            outer = max((poly[0] for poly in polys), key=lambda r_: abs(geo.ring_area(r_)))
            if not geo.point_in_ring(outer[0], ring):
                continue
            c = geo.ring_centroid(outer)
            if not geo.point_in_polygon(c, [outer]):
                c = outer[0]
            ob = None
            for it in og.near(c):
                if geo.point_in_polygon(c, it["rings"]) and (ob is None or it["area"] < ob["area"]):
                    ob = it
            if ob is None:
                inside = [it for it in og.near(c, 80) if any(geo.point_in_polygon(it["c"], poly) for poly in polys)]
                ob = max(inside, key=lambda it: it["area"]) if inside else None
            op = ob["p"] if ob else {}
            otags = {k: v for k, v in (("building", op.get("osm_building")), ("building:colour", op.get("colour_tag")),
                                        ("roof:colour", op.get("roof_colour")), ("roof:shape", op.get("roof_shape")),
                                        ("name", op.get("name")),
                                        ("height", op.get("height_m") if op.get("height_source") == "osm:height" else None),
                                        ("building:levels", op.get("levels"))) if v is not None}
            geom, props, after = datasf_footprint(row, polys, outer, otags, op.get("osm_id"),
                                                  roll.get((row.get("mblr") or "")[2:], []))
            col_src[props["colour_source"]] += 1
            fp_src[props["height_source"]] += 1
            n_after += after
            n_ds += 1
            W(geom, {"kind": "footprint", **_clean(props), "city": "San Francisco", "county": "San Francisco"},
              count="footprint")
        counts["footprints_datasf_region"] = n_ds
        counts["footprints_after_lidar_from_osm_region"] = n_after
        counts["footprint_height_sources_region"] = dict(fp_src)
        counts["colour_sources_region"] = dict(col_src)
        counts["osm_buildings_in_san_francisco_left_to_datasf"] = len(sf_osm)

    # ---- people and cars in San Jose's downtown (stage 5); San Francisco's and Oakland's are C02's ----
    if stage >= 5:
        rng = np.random.default_rng(int(mc["seed"]) + 3)
        for d in bc.get("downtowns", []):
            dring = geo.close([fr.xz(*q) for q in d["ring"]])
            box = geo.bbox(dring)
            sts = []
            for f in _ndjson(osm_dir / "roads.ndjson"):
                p = f["properties"]
                line = f["geometry"]["coordinates"]
                if p["road"] != "street" or not p["cars"] or p.get("tunnel") or not p.get("pavement_m"):
                    continue
                m = _mid(line)
                if box[0] <= m[0] <= box[2] and box[1] <= m[1] <= box[3] and geo.point_in_ring(m, dring):
                    sts.append((p, line, geo.length(line)))
            L = np.array([s[2] for s in sts])
            for i in range(int(d["people"])):
                p, line, ln = sts[int(rng.choice(len(sts), p=L / L.sum()))]
                s = float(rng.uniform(0, ln))
                side = 1 if rng.uniform() < 0.5 else -1
                w, pav = p["width_m"] / 2, p["pavement_m"]
                o = side * float(rng.uniform(w + 0.3, w + max(pav, 1.0) - 0.3))
                (px, pz), (dx, dz) = geo.along(line, s)
                q = (px - dz * o, pz + dx * o)
                W({"type": "Point", "coordinates": [round(q[0], 2), round(q[1], 2)]},
                  {"kind": "marker", "marker": "person", "id": f"{d['id']}-person-{i}", "city": p.get("city"),
                   "county": p.get("county"), "source": "placed from seed"})
            for i in range(int(d["cars"])):
                p, line, ln = sts[int(rng.choice(len(sts), p=L / L.sum()))]
                k = int(rng.integers(p["lanes"]))
                lw = p.get("lane_width_m") or 3.2
                if p["one_way"]:
                    base, o = line, (k - (p["lanes"] - 1) / 2) * lw
                elif k < p["lanes_forward"]:
                    base, o = line, (k + 0.5) * lw
                else:
                    base, o = line[::-1], (k - p["lanes_forward"] + 0.5) * lw
                s = float(rng.uniform(0, ln))
                (px, pz), (dx, dz) = geo.along(base, s)
                q = (px - dz * o, pz + dx * o)
                W({"type": "Point", "coordinates": [round(q[0], 2), round(q[1], 2)]},
                  {"kind": "marker", "marker": "car", "id": f"{d['id']}-car-{i}",
                   "heading_deg": round(math.degrees(math.atan2(dx, -dz)) % 360, 1), "street": p.get("name"),
                   "lane": k, "city": p.get("city"), "county": p.get("county"), "source": "placed from seed"})
            counts[f"people_{d['id']}"] = int(d["people"])
            counts[f"cars_{d['id']}"] = int(d["cars"])
    W.close()

    counts["by_kind"] = dict(sorted(W.kinds.items()))
    counts["by_source"] = {k: dict(v) for k, v in W.by.items()}
    counts["road_km_by_class"] = {k: round(v / 1000, 1) for k, v in km.most_common()}
    counts["road_km"] = round(sum(km.values()) / 1000, 1)
    counts["lanes"] = dict(lanes_n)
    counts["lane_km"] = round(lane_m / 1000, 1)
    counts["features"] = W.n
    meta = json.loads((osm_dir / "meta.json").read_text())
    counts["osm_extract"] = meta["counts"]
    names = list(bc["stages"])
    header = {
        "title": "California World, the 2D map of the Bay Area round the bay (C03)",
        "frame": "plan metres, x east, z south, y up, true north up at the origin (the C01 patch's centre); "
                 "transverse Mercator about the origin, scale 1 on its meridian",
        "origin": {"lon": fr.lon0, "lat": fr.lat0},
        "area": {"name": bc["name"], "ring_lonlat": [list(q) for q in bc["ring"]], "ring_xz": geo_round(ring),
                 "area_km2": round(abs(geo.ring_area(ring)) / 1e6, 1)},
        "patch": m02["header"]["patch"],
        "downtowns": [{"id": d["id"], "name": d["name"], "ring_xz": geo_round(geo.close([fr.xz(*q) for q in d["ring"]]))}
                      for d in bc.get("downtowns", [])],
        "stage": {"n": stage, "of": len(names), "name": names[stage - 1], "names": names},
        "credits": ["DataSF (PDDL)", "OpenStreetMap contributors (ODbL)", "U.S. Geological Survey 3DEP (public domain)"],
        "seed": int(mc["seed"]),
        "built_at": built_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "osm_timestamp": meta.get("osm_timestamp"),
        "counts": counts,
        "c02_counts": m02["header"]["counts"],
        "notes": notes + m02["header"]["notes"],
    }
    return header


def geo_round(ring):
    return [[round(q[0], 2), round(q[1], 2)] for q in ring]
