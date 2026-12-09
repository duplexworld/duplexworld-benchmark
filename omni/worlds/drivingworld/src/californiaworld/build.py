# build the 2D map (C01 downtown San Francisco, C02 across the Bay Bridge to Oakland) from data/open/, offline
"""One GeoJSON-shaped file in plan metres (x east, z south), every feature with a `kind`, plus a header.

Kinds: footprint, part, street, lane, area (road, pavement, crossing, park, island, toll_plaza), rail, marker (tree,
furniture, person, car), signal, stop_sign; C02 adds water and roadway (freeways, ramps, the bridge's decks, the
tunnel). Every feature names its city. Words as in GLOSSARY.md.

C02 builds the map in five stages (config map2d.stages); build(stage=n) keeps the features and counts of stages
1 to n only, so a page can show the stages built so far.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path

import numpy as np

from . import colour, config, geo, water
from .patch import Area

# OSM's freeways and their ramps: roadways (C02), with their decks, lanes and direction of travel
ROADWAY_HIGHWAYS = {"motorway", "motorway_link", "trunk", "trunk_link"}
# OSM's city streets, the centre lines where there is no DataSF (Oakland); freeways are roadways (C02 stage 2)
CITY_HIGHWAYS = {"primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
                 "residential", "service", "living_street", "busway", "pedestrian"}
CAR_HIGHWAYS = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
                "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "service",
                "living_street", "busway", "pedestrian"}
NO_CARS = {"no", "private", "delivery", "destination_no"}
FURNITURE = {("amenity", v) for v in ("bench", "waste_basket", "bicycle_parking", "post_box", "telephone",
                                      "drinking_water", "parking_meter", "recycling")}
FURNITURE |= {("emergency", "fire_hydrant"), ("highway", "street_lamp"), ("highway", "bus_stop")}
LIDAR_YEAR = 2010  # DataSF's footprint heights are from the city's 2010 LiDAR flight
SIGNAL_TYPES = {"SIGNAL", "FLASHER", "BEACON - RRFB"}
_ABBR = {"STREET": "ST", "AVENUE": "AVE", "PLACE": "PL", "ALLEY": "ALY", "BOULEVARD": "BLVD", "TERRACE": "TER",
         "COURT": "CT", "LANE": "LN", "ROAD": "RD", "PLAZA": "PLZ", "TUNNEL": "TUNNEL"}


def _r(v: float) -> float:
    return round(v, 2)


def _rl(line):
    return [[_r(p[0]), _r(p[1])] for p in line]


def _num(v, default=None):
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def norm_name(name: str | None) -> str:
    """A street name as DataSF writes it: 'Hyde Street' -> 'HYDE ST', 'O'Farrell Street' -> 'O'FARRELL ST'."""
    if not name:
        return ""
    words = re.sub(r"\s+", " ", name.upper().replace(".", "")).strip().split(" ")
    if words and words[-1] in _ABBR:
        words[-1] = _ABBR[words[-1]]
    return " ".join(words)


_DASHES = str.maketrans({chr(0x2013): "-", chr(0x2014): "-"})


def _clean(v):
    """OSM names carry en dashes ('San Francisco' + en dash + 'Oakland Bay Bridge'); our text never does."""
    if isinstance(v, str):
        return v.translate(_DASHES)
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    return v


# which stage of C02 (1 layout, 2 roads, 3 buildings, 4 street things, 5 people and cars) a feature belongs to
def stage_of(p: dict) -> int:
    k = p["kind"]
    if k in ("water", "street") or (k == "area" and p.get("area") in ("park", "island")):
        return 1
    if k in ("roadway", "lane", "rail", "area"):
        return 2
    if k in ("footprint", "part"):
        return 3
    if k == "marker" and p.get("marker") in ("person", "car"):
        return 5
    return 4


# and which stage each count belongs to (counts not listed are stage 1)
COUNT_STAGE = {
    **{k: 2 for k in ("lanes", "crossings", "rail", "cable_car_lines", "roadways", "roadways_by_road", "bridge_decks",
                      "roadway_lanes", "tunnels_roadway", "toll_plazas", "toll_booth_nodes", "streets_lanes_from_osm",
                      "one_way", "car_free", "tunnels", "oneway_vs_datasf")},
    **{k: 3 for k in ("footprints", "footprints_outside_patch", "footprint_rows", "colour_sources", "parts",
                      "parts_without_height_skipped", "footprints_datasf", "footprints_osm", "footprints_by_city",
                      "footprint_height_sources", "osm_buildings_outside_or_in_datasf_parts",
                      "footprints_after_lidar_from_osm")},
    **{k: 4 for k in ("trees", "furniture", "furniture_by_kind", "signals", "stop_signs", "osm_signal_nodes",
                      "osm_stop_nodes", "trees_by_source", "signals_by_source", "stop_signs_by_source")},
    **{k: 5 for k in ("people", "cars")},
}


_ROUTE = re.compile(r"^(I|US|CA|SR)[ -]?(\d+)")


def signed_axis(ref, axes: dict) -> str | None:
    """How a numbered route is signed, 'EW' or 'NS' (as tools/citymap's roads.signed_axis): given in axes by ref,
 else a US route or a one- or two-digit number by its parity, else None."""
    m = _ROUTE.match(str(ref or "").split(";")[0].strip())
    if not m:
        return None
    key = f"{m.group(1)} {int(m.group(2))}"
    if key in axes:
        return axes[key]
    n = int(m.group(2))
    return ("EW" if n % 2 == 0 else "NS") if n < 100 or m.group(1) == "US" else None


def _height_tag(v) -> float | None:
    """OSM height: metres by default, '120 ft' or "120'" in feet."""
    if v is None:
        return None
    s = str(v).strip().lower()
    feet = "ft" in s or "'" in s
    m = re.match(r"[-+]?\d+(\.\d+)?", s)
    if not m:
        return None
    h = float(m.group(0))
    return h * 0.3048 if feet else h


def datasf_footprint(row: dict, polys, outer, otags: dict, osm_id: str | None, recs: list) -> tuple[dict, dict, bool]:
    """One DataSF footprint row as (geometry, properties, built after the LiDAR with OSM's height), C01's reading:
 the LiDAR median height and maximum, the ground, the Assessor roll's year built, use and stories (recs, the
 rows of its parcel), the OSM building's name, type and colour tags (otags) and the colour they give."""
    years = [int(_num(r.get("year_property_built"), 0)) for r in recs]
    years = [y for y in years if 1800 <= y <= 2026]
    uses = Counter(r.get("use_definition") for r in recs if r.get("use_definition"))
    year = statistics.median_low(years) if years else None
    use = uses.most_common(1)[0][0] if uses else None
    stories = max((_num(r.get("number_of_stories"), 0) for r in recs), default=0) or None
    col, col_src = colour.pick(otags, year, use)
    height = _num(row.get("hgt_median_m"), 0.0)
    hmax = _num(row.get("hgt_maxcm"), 0.0) / 100.0
    hsrc = "datasf:lidar"
    after = False
    # C02: a building finished after the city's LiDAR flight (2010) has the LiDAR of the empty lot (Salesforce
    # Tower: 0.24 m); where OSM gives its height or levels, that is used instead
    if year and year > LIDAR_YEAR:
        oh = _height_tag(otags.get("height")) or (_num(otags.get("building:levels"), 0) or 0) * 3.5
        if oh and oh > height:
            height, hmax = oh, max(hmax, oh)
            hsrc = "osm:height (built after the 2010 LiDAR)" if otags.get("height") else \
                "osm:levels x 3.5 m (built after the 2010 LiDAR)"
            after = True
    geom = ({"type": "Polygon", "coordinates": [_rl(r) for r in polys[0]]} if len(polys) == 1 else
            {"type": "MultiPolygon", "coordinates": [[_rl(r) for r in poly] for poly in polys]})
    props = dict(id=row["sf16_bldgid"], parcel=row.get("mblr"), height_m=_r(height), height_max_m=_r(hmax),
                 ground_m=_r(_num(row.get("gnd_min_m"), 0.0)), area_m2=_r(abs(geo.ring_area(outer))),
                 year_built=year, use=use, stories=stories, name=otags.get("name"),
                 osm_building=otags.get("building"), osm_id=osm_id,
                 colour=col, colour_source=col_src, roof_colour=otags.get("roof:colour"),
                 roof_shape=otags.get("roof:shape"), parts=0, height_source=hsrc, source="datasf")
    return geom, props, after


class Sources:
    def __init__(self, folder: Path):
        self.folder = folder
        self.prov = json.loads((folder / "provenance.json").read_text())

    def rows(self, name: str):
        return json.loads((self.folder / name).read_text())


def _osm_rings(el, frame):
    """Outer rings of an OSM way or multipolygon relation, in plan metres (closed outer ways only)."""
    if el["type"] == "way":
        g = el.get("geometry") or []
        if len(g) >= 4 and g[0] == g[-1]:
            return [[geo.close([frame.xz(p["lon"], p["lat"]) for p in g])]]
        return []
    out = []
    for m in el.get("members", []):
        g = m.get("geometry") or []
        if m.get("role") == "outer" and len(g) >= 4 and g[0] == g[-1]:
            out.append([geo.close([frame.xz(p["lon"], p["lat"]) for p in g])])
    return out


def _osm_lanes(t: dict, same_dir: bool, L: float):
    """C01's reading of OSM's lane tags for a way running with (same_dir) or against a street's drawn line:
 (one_way, forward lanes, backward lanes, turn lanes, lanes_source), or None when OSM's oneway says neither."""
    hw = t.get("highway")
    ow = t.get("oneway")
    n = _num(t.get("lanes"))
    lanes_src = "osm" if n else "default"
    turn = t.get("turn:lanes")
    if ow in ("yes", "true", "1", "-1"):
        forward = (ow != "-1") == same_dir
        n = int(n or (1 if hw in ("service", "residential") and L < 200 else 2))
        fl, bl = (n, 0) if forward else (0, n)
        return True, fl, bl, turn, lanes_src
    if ow in (None, "no"):
        lf, lb = _num(t.get("lanes:forward")), _num(t.get("lanes:backward"))
        if lf is not None and lb is not None:
            fl, bl = int(lf), int(lb)
        else:
            n = int(n or 2)
            fl, bl = (n + 1) // 2, n // 2
        if not same_dir:
            fl, bl = bl, fl
            turn = t.get("turn:lanes:backward") or turn
        else:
            turn = t.get("turn:lanes:forward") or turn
        return False, fl, bl, turn, lanes_src
    return None


def _crossing(a, b, c, d):
    """Where segments a-b and c-d cross, or None."""
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-12:
        return None
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
    u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    return (a[0] + t * r[0], a[1] + t * r[1]) if 0 <= t <= 1 and 0 <= u <= 1 else None


def _rep_point(geometry):
    g, c = geometry["type"], geometry["coordinates"]
    if g == "Point":
        return c
    if g == "LineString":
        return geo.along(c, geo.length(c) / 2)[0]
    ring = c[0] if g == "Polygon" else c[0][0]
    n = max(len(ring) - 1, 1)
    return (sum(p[0] for p in ring[:n]) / n, sum(p[1] for p in ring[:n]) / n)


def build(data_dir: Path | None = None, out_dir: Path | None = None, built_at: str | None = None,
          stage: int | None = None) -> dict:
    """The map, all five stages unless stage says fewer."""
    cfg = config.load()
    mc = cfg["map2d"]
    stage_names = list(mc["stages"])
    stage = int(stage or len(stage_names))
    src = Sources(data_dir or config.path("data_open", cfg))
    patch = Area.from_config(cfg)
    fr = patch.frame
    tol = float(mc["edge_tolerance_m"])
    feats: list[dict] = []
    counts: dict = {}
    notes = [
        "patch east edge is Sansome Street, one block past the spec's Montgomery Street, so the Transamerica "
        "Pyramid (east side of Montgomery) is on the map",
        "footprint height_m is the LiDAR median height (hgt_median_m); height_max_m is the LiDAR maximum "
        "(hgt_maxcm), which is what a spire or a pyramid's tip reaches",
        "lanes, one-way and turn lanes from OSM where a way matches the street segment; elsewhere our own default "
        "(lanes_source=default) and the city's one-way code (F with the drawn line, T against it)",
        "road width is our own estimate: lanes x lane_width_m plus a parking lane each side (not alleys)",
        "pavement width from DataSF Sidewalk Widths (2014) by cnn, else default_pavement_m (1.5 m for alleys)",
        "street ground heights are estimates: the median LiDAR ground (gnd_min_m) of footprints within 20 m",
        "signals and stop signs are the city's own lists (DataSF ybh5-27n2, 4542-gpa3), more complete than OSM's "
        "nodes; OSM's counts are kept in counts for comparison",
        "colour: OSM building:colour or roof:colour where tagged, else a palette by the Assessor's year built and "
        "use, else by OSM building type; never Street View or Google",
    ]

    notes += [
        "C02: the area is three parts in C01's frame (origin unchanged, so every C01 feature keeps its place): San "
        "Francisco to The Embarcadero and the I-80 approaches, the Bay Bridge with Yerba Buena and Treasure Islands, "
        "and Oakland from the toll plaza by the MacArthur Maze and West Grand Avenue to downtown and Lake Merritt",
        "C03: the frame is a transverse Mercator about the origin (geo.py, by hand); C01 and C02 used a local flat "
        "projection, about 10 m off at Oakland (C02 said 3 m), so C02's Oakland end moved by up to 11 m and C01's "
        "features by up to 0.1 m",
        "C02: Oakland is all OpenStreetMap. The City of Oakland's open data was checked (oakland_open_data_checked."
        "json): the street trees and traffic signals are CC0 but carry no usable positions (every tree is geocoded "
        "to one point, the signals list has street names only), and the building footprints state no licence",
        "C02: the bay is the area's box minus the land, from OSM's coastline; Lake Merritt and ponds are OSM water",
        "C02: DataSF's freeway centre lines (layer FREEWAYS) are left out of the streets; the freeways, ramps, the "
        "bridge's decks and the tunnel are OSM roadways (stage 2)",
    ]

    def add(kind, geometry, **props):
        props = {"kind": kind, **{k: _clean(v) for k, v in props.items()}}
        if "city" not in props:
            props["city"] = patch.city_at(_rep_point(geometry))
        feats.append({"type": "Feature", "geometry": geometry, "properties": props})
        return props

    # OpenStreetMap: one snapshot per part, merged
    seen_el, osm = set(), []
    for part in patch.parts:
        for el in src.rows(part.osm_file)["elements"]:
            if (el["type"], el["id"]) not in seen_el:
                seen_el.add((el["type"], el["id"]))
                osm.append(el)
    osm.sort(key=lambda el: (el["type"], el["id"]))

    # where the bay part turns from San Francisco to Oakland: OSM's county line crossing the bridge
    for part in patch.parts:
        if not part.city_east:
            continue
        roads = [[fr.xz(p["lon"], p["lat"]) for p in el["geometry"]] for el in osm
                 if el["type"] == "way" and el.get("tags", {}).get("highway") == "motorway" and el.get("geometry")]
        xs = []
        for el in src.rows("osm_county_line.json")["elements"]:
            b = [fr.xz(p["lon"], p["lat"]) for p in el.get("geometry") or []]
            for line in roads:
                for i in range(len(line) - 1):
                    for j in range(len(b) - 1):
                        q = _crossing(line[i], line[i + 1], b[j], b[j + 1])
                        if q and part.contains(q, 50):
                            xs.append(q[0])
        part.split_x = min(xs) if xs else None
        counts["city_split_x"] = _r(part.split_x) if xs else None
        notes.append(f"C02: the {part.id} part is {part.city} west of x = {counts['city_split_x']} m, where OSM's "
                     f"Alameda County line crosses the bridge, and {part.city_east} east of it (Oakland's limits "
                     f"run to the county line in the bay)"
                     if xs else f"C02: no county line found on the bridge; the {part.id} part is all {part.city}")

    # ---- footprints (DataSF), matched to OSM buildings and the Assessor roll ----
    fp_rows = src.rows("datasf_building_footprints.json")
    osm_b = []
    osm_grid = geo.Grid(60)
    for el in osm:
        t = el.get("tags", {})
        if "building" in t and el["type"] in ("way", "relation"):
            for rings in _osm_rings(el, fr):
                item = {"el": el, "rings": rings, "box": geo.bbox(rings[0]), "c": geo.ring_centroid(rings[0]),
                        "area": abs(geo.ring_area(rings[0]))}
                osm_b.append(item)
                osm_grid.add(item["box"], item)

    roll = src.rows("datasf_assessor_roll.json")
    roll_by_parcel: dict[str, list] = {}
    roll_grid = geo.Grid(60)
    for r in roll:
        roll_by_parcel.setdefault(r.get("parcel_number", ""), []).append(r)
        g = r.get("the_geom")
        if g:
            p = fr.xz(*g["coordinates"])
            item = {"p": p, "r": r}
            roll_grid.add((p[0], p[1], p[0], p[1]), item)

    footprints = []
    fp_grid = geo.Grid(60)
    dropped = 0
    newer = 0
    colour_sources = Counter()
    for row in fp_rows:
        polys = [[geo.close([fr.xz(*p) for p in ring]) for ring in poly] for poly in row["shape"]["coordinates"]]
        if not all(patch.contains(p) for poly in polys for ring in poly for p in ring):
            dropped += 1
            continue
        if not (patch.part_at(polys[0][0][0]) or patch.parts[0]).datasf:
            dropped += 1
            continue
        outer = max((poly[0] for poly in polys), key=lambda r: abs(geo.ring_area(r)))
        c = geo.ring_centroid(outer)
        if not geo.point_in_polygon(c, [outer]):
            c = outer[0]
        # OSM building: the one containing this footprint's centre, else the largest whose centre is inside it
        ob = None
        for it in osm_grid.near(c):
            if geo.point_in_polygon(c, it["rings"]):
                if ob is None or it["area"] < ob["area"]:
                    ob = it
        if ob is None:
            inside = [it for it in osm_grid.near(c, 80) if any(geo.point_in_polygon(it["c"], poly) for poly in polys)]
            ob = max(inside, key=lambda it: it["area"]) if inside else None
        otags = ob["el"].get("tags", {}) if ob else {}
        # Assessor roll: the footprint's parcel (mblr is SF + block + lot), else the parcel points inside it
        parcel = (row.get("mblr") or "")[2:]
        recs = roll_by_parcel.get(parcel) or [it["r"] for it in roll_grid.near(c, 100)
                                              if any(geo.point_in_polygon(it["p"], poly) for poly in polys)]
        geom, fprops, after = datasf_footprint(row, polys, outer, otags,
                                               f"{ob['el']['type']}/{ob['el']['id']}" if ob else None, recs)
        colour_sources[fprops["colour_source"]] += 1
        newer += after
        props = add("footprint", geom, **fprops)
        item = {"props": props, "polys": polys, "box": geo.bbox(outer), "c": c}
        footprints.append(item)
        fp_grid.add(item["box"], item)
    counts["footprints_datasf"] = len(footprints)
    counts["footprints_after_lidar_from_osm"] = newer

    # Oakland (C02): OSM's buildings are the footprints; heights from OSM's tags where it has them
    level_m = 3.5
    cands, osm_outside = [], 0
    for el in osm:
        t = el.get("tags", {})
        if "building" not in t or t.get("building") == "no" or el["type"] not in ("way", "relation"):
            continue
        rings_list = _osm_rings(el, fr)
        if el["type"] == "relation" and not rings_list:  # a type=building relation: its outline member
            for mem in el.get("members", []):
                g = mem.get("geometry") or []
                if mem.get("role") == "outline" and len(g) >= 4 and g[0] == g[-1]:
                    rings_list.append([geo.close([fr.xz(q["lon"], q["lat"]) for q in g])])
        for rings in rings_list:
            c = geo.ring_centroid(rings[0])
            part = patch.part_at(c)
            if part is None or part.datasf:
                continue
            if not all(patch.contains(q) for q in rings[0]):
                osm_outside += 1
                continue
            cands.append((abs(geo.ring_area(rings[0])), el, rings, c))
    cands.sort(key=lambda it: -it[0])
    osm_fp, skipped_as_part, hsrc_count = 0, 0, Counter()
    seen_ids = set()
    for area_m2, el, rings, c in cands:
        t = el.get("tags", {})
        oid = f"{el['type']}/{el['id']}"
        if oid in seen_ids:
            continue
        if "building:part" in t and any(geo.point_in_polygon(c, poly) for it in fp_grid.near(c)
                                        if it["props"]["source"] == "osm" for poly in it["polys"]):
            skipped_as_part += 1  # tagged both building and building:part, inside another outline: a part
            continue
        seen_ids.add(oid)
        h = _height_tag(t.get("height"))
        levels = _num(t.get("building:levels"))
        if h:
            hsrc = "osm:height"
        elif levels:
            h, hsrc = levels * level_m + (_num(t.get("roof:levels"), 0) or 0) * level_m, "osm:levels x 3.5 m"
        else:
            b = t.get("building")
            h = 3.0 if b in ("garage", "garages", "shed", "carport", "kiosk") else (5.0 if b == "roof" else 7.0)
            hsrc = "default by building type (OSM has no height)"
        hsrc_count[hsrc] += 1
        year = None
        sd = re.match(r"\d{4}", str(t.get("start_date") or ""))
        if sd and 1800 <= int(sd.group(0)) <= 2026:
            year = int(sd.group(0))
        col, col_src = colour.pick(t, year, None)
        col_src = col_src.replace("assessor year built", "osm start_date")  # Oakland's year is OSM's, no roll
        colour_sources[col_src] += 1
        props = add("footprint", {"type": "Polygon", "coordinates": [_rl(r) for r in rings]},
                    id=f"osm:{oid}", parcel=None, height_m=_r(h), height_max_m=_r(h), ground_m=None,
                    area_m2=_r(area_m2), year_built=year, use=None, stories=levels, name=t.get("name"),
                    osm_building=t.get("building"), osm_id=oid, colour=col, colour_source=col_src,
                    roof_colour=t.get("roof:colour"), roof_shape=t.get("roof:shape"), parts=0,
                    height_source=hsrc, source="osm")
        item = {"props": props, "polys": [rings], "box": geo.bbox(rings[0]), "c": c}
        footprints.append(item)
        fp_grid.add(item["box"], item)
        osm_fp += 1
    counts["footprints_osm"] = osm_fp
    counts["osm_buildings_outside_or_in_datasf_parts"] = osm_outside
    counts["footprints"] = len(footprints)
    counts["footprints_by_city"] = dict(Counter(it["props"]["city"] for it in footprints))
    counts["footprint_height_sources"] = dict(hsrc_count)
    notes.append("C02: Oakland's footprints are OSM's buildings (the city's footprint layer states no licence); "
                 "height from OSM's height tag, else levels x 3.5 m, else a default by building type "
                 "(footprint_height_sources counts each); a building tagged as a part inside another is a part")
    counts["footprints_outside_patch"] = dropped
    counts["footprint_rows"] = len(fp_rows)
    counts["colour_sources"] = dict(colour_sources)

    # ---- parts (OSM building:part), each with its own height ----
    n_parts = 0
    skipped_parts = 0
    for el in osm:
        t = el.get("tags", {})
        if "building:part" not in t or el["type"] not in ("way", "relation"):
            continue
        for rings in _osm_rings(el, fr):
            c = geo.ring_centroid(rings[0])
            if not patch.contains(c):
                continue
            owner = next((it for it in fp_grid.near(c) if any(geo.point_in_polygon(c, poly) for poly in it["polys"])),
                         None)
            h = _height_tag(t.get("height"))
            levels = _num(t.get("building:levels"))
            if h is None and levels:
                h = levels * 3.5
            mh = _height_tag(t.get("min_height"))
            if mh is None and _num(t.get("building:min_level")):
                mh = _num(t.get("building:min_level")) * 3.5
            hsrc = "osm:height" if t.get("height") else ("osm:levels x 3.5 m" if levels else "footprint")
            if h is None and owner:
                h = owner["props"]["height_m"]
            if not h or (mh or 0) >= h:
                skipped_parts += 1
                continue
            if owner:
                owner["props"]["parts"] += 1
                if owner["props"]["source"] == "osm":
                    owner["props"]["height_max_m"] = max(owner["props"]["height_max_m"], _r(h))
            pcol = t.get("building:colour") or t.get("colour")
            add("part", {"type": "Polygon", "coordinates": [_rl(rings[0])]},
                osm_id=f"{el['type']}/{el['id']}", footprint_id=owner["props"]["id"] if owner else None,
                height_m=_r(h or 0.0), min_height_m=_r(mh or 0.0), height_source=hsrc, levels=levels,
                roof_shape=t.get("roof:shape"), name=t.get("name"),
                colour=pcol or (owner["props"]["colour"] if owner else colour.DEFAULT),
                colour_source="osm:building:colour" if pcol else "footprint")
            n_parts += 1
    counts["parts"] = n_parts
    counts["parts_without_height_skipped"] = skipped_parts

    # ---- streets (DataSF) with lanes and directions (OSM, else our defaults) ----
    osm_ways = []
    ow_grid = geo.Grid(80)
    for el in osm:
        t = el.get("tags", {})
        if el["type"] == "way" and t.get("highway") in CAR_HIGHWAYS and el.get("geometry"):
            line = [fr.xz(p["lon"], p["lat"]) for p in el["geometry"]]
            item = {"el": el, "line": line, "name": norm_name(t.get("name")), "box": geo.bbox(line)}
            osm_ways.append(item)
            ow_grid.add(item["box"], item)

    fp_ground = [(it["c"], it["props"]["ground_m"], it) for it in footprints]
    fg_grid = geo.Grid(60)
    for g in fp_ground:
        fg_grid.add((g[0][0], g[0][1], g[0][0], g[0][1]), g)

    def ground_at(p):
        vals = [g[1] for g in fg_grid.near(p, 60)
                if g[1] is not None and geo.dist_point_polyline(p, g[2]["polys"][0][0]) <= 20]
        return _r(statistics.median(vals)) if vals else None

    widths: dict[str, list] = {}
    for w in src.rows("datasf_sidewalk_widths.json"):
        widths.setdefault(str(w.get("cnn")), []).append(w)

    lane_w = float(mc["lane_width_m"])
    park_w = float(mc["parking_lane_m"])
    agree = Counter()
    streets = []
    freeway_rows = 0
    for row in src.rows("datasf_streets.json"):
        if row.get("layer") == "PAPER":
            continue
        line = [fr.xz(*p) for p in row["line"]["coordinates"]]
        L = geo.length(line)
        if L < 0.5:
            continue
        mid, d = geo.along(line, L / 2)
        part = patch.part_at(mid, float(mc["street_edge_tolerance_m"]))
        if part is None or not part.datasf:
            continue
        if row.get("layer") in ("FREEWAYS", "PAPER_FWYS"):
            freeway_rows += 1
            continue
        name = row.get("streetname") or ""
        # the OSM way: same name and within 12 m, else any car way within 8 m running the same way
        best, best_d = None, 1e9
        for it in ow_grid.near(mid, 20):
            dd = geo.dist_point_polyline(mid, it["line"])
            same = it["name"] == name
            # bearing near the closest point
            k = min(range(len(it["line"]) - 1), key=lambda i: geo.dist_point_segment(mid, it["line"][i], it["line"][i + 1]))
            a, b = it["line"][k], it["line"][k + 1]
            sl = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
            cosang = (d[0] * (b[0] - a[0]) + d[1] * (b[1] - a[1])) / sl
            if abs(cosang) < 0.85:
                continue
            score = dd - (6 if same else 0)
            if (same and dd <= 12) or dd <= 8:
                if score < best_d:
                    best, best_d = (it, cosang > 0), score
        t = best[0]["el"]["tags"] if best else {}
        same_dir = best[1] if best else True
        hw = t.get("highway")
        cars = row.get("layer") != "STREETS_PEDESTRI" and hw not in ("pedestrian", "busway") and \
            t.get("motor_vehicle") not in NO_CARS and t.get("motorcar") not in NO_CARS and t.get("access") not in NO_CARS
        read = _osm_lanes(t, same_dir, L) if best else None
        if read:
            one_way, fl, bl, turn, lanes_src = read
            ow_src = "osm"
        else:
            # OSM is silent: the city's one-way code, F with the drawn line (from F_ST to T_ST), T against it.
            # Read from 594 segments where OSM and DataSF agree on this meaning (header: oneway_vs_datasf).
            code = row.get("oneway")
            one_way = code in ("T", "F")
            n = 2 if row.get("classcode") in ("3", "4") else 1
            if one_way:
                fl, bl = (n, 0) if code == "F" else (0, n)
            else:
                fl, bl = (1, 1)
            ow_src = "datasf:oneway"
            lanes_src = "default"
            turn = t.get("turn:lanes")
        if best:
            code = row.get("oneway")
            datasf = "B" if code not in ("T", "F") else code
            ours = "B" if not one_way else ("F" if fl else "T")
            agree["same" if datasf == ours else "differ"] += 1
        total = fl + bl
        tunnel = t.get("tunnel") in ("yes", "building_passage") or "TUNNEL" in norm_name(t.get("name"))
        alley = row.get("classcode") == "0" or name.endswith((" ALY", " PL", " LN", " WAY")) and total <= 2
        road_w = total * lane_w + (0 if alley or total <= 1 else 2 * park_w)
        road_w = max(road_w, 4.0)
        ws = widths.get(str(row.get("cnn")), [])
        sw = [_num(w.get("sidewalk_f")) for w in ws if _num(w.get("sidewalk_f"))]
        pav = round(statistics.median(sw) * 0.3048, 2) if sw else (1.5 if alley else float(mc["default_pavement_m"]))
        pav_src = "datasf:sidewalk widths 2014" if sw else "default"
        g0, g1 = ground_at(line[0]), ground_at(line[-1])
        grade = round(100 * (g1 - g0) / L, 1) if g0 is not None and g1 is not None and L > 20 else None
        props = add("street", {"type": "LineString", "coordinates": _rl(line)},
                    cnn=row.get("cnn"), name=name, from_street=row.get("f_st"), to_street=row.get("t_st"),
                    classcode=row.get("classcode"), layer=row.get("layer"), length_m=_r(L),
                    one_way=one_way, oneway_source=ow_src, datasf_oneway=row.get("oneway"),
                    lanes=total, lanes_forward=fl, lanes_backward=bl, lanes_source=lanes_src, turn_lanes=turn,
                    cars=cars, tunnel=tunnel, osm_id=(f"way/{best[0]['el']['id']}" if best else None),
                    osm_highway=hw, road_width_m=_r(road_w), pavement_m=pav, pavement_source=pav_src,
                    ground_start_m=g0, ground_end_m=g1, grade_pct=grade, source="datasf")
        streets.append((props, line))
    counts["streets_datasf"] = len(streets)
    counts["datasf_freeway_rows_left_to_osm"] = freeway_rows

    # Oakland (parts with no DataSF): OSM's own ways are the street centre lines
    n_osm_streets = 0
    for it in osm_ways:
        el, t = it["el"], it["el"]["tags"]
        hw = t.get("highway")
        if hw not in CITY_HIGHWAYS or (hw == "service" and not t.get("name")) or t.get("area") == "yes":
            continue
        line = it["line"]
        L = geo.length(line)
        if L < 0.5:
            continue
        mid, _ = geo.along(line, L / 2)
        part = patch.part_at(mid, float(mc["street_edge_tolerance_m"]))
        if part is None or part.datasf:
            continue
        name = norm_name(t.get("name"))
        cars = hw not in ("pedestrian", "busway") and t.get("motor_vehicle") not in NO_CARS and \
            t.get("motorcar") not in NO_CARS and t.get("access") not in NO_CARS
        one_way, fl, bl, turn, lanes_src = _osm_lanes(t, True, L) or (False, 1, 1, None, "default")
        total = fl + bl
        tunnel = t.get("tunnel") in ("yes", "building_passage")
        alley = hw in ("service", "living_street") and total <= 2
        road_w = max(total * lane_w + (0 if alley or total <= 1 else 2 * park_w), 4.0)
        pav = 1.5 if alley else float(mc["default_pavement_m"])
        props = add("street", {"type": "LineString", "coordinates": _rl(line)},
                    cnn=None, name=name, from_street=None, to_street=None, classcode=None, layer=None,
                    length_m=_r(L), one_way=one_way, oneway_source="osm", datasf_oneway=None,
                    lanes=total, lanes_forward=fl, lanes_backward=bl, lanes_source=lanes_src, turn_lanes=turn,
                    cars=cars, tunnel=tunnel, osm_id=f"way/{el['id']}", osm_highway=hw, road_width_m=_r(road_w),
                    pavement_m=pav, pavement_source="default", ground_start_m=None, ground_end_m=None,
                    grade_pct=None, source="osm")
        streets.append((props, line))
        n_osm_streets += 1
    counts["streets_osm"] = n_osm_streets
    # ---- roadways (C02): the freeways, ramps, the bridge's decks and the tunnel, from OSM ----
    axes = (cfg.get("bayarea") or {}).get("signed_axes") or {}
    fw_lane = float(mc.get("freeway_lane_m", 3.6))
    shoulder = float(mc.get("freeway_shoulder_m", 1.2))
    roadways = []
    for el in osm:
        t = el.get("tags", {})
        hw = t.get("highway")
        if el["type"] != "way" or hw not in ROADWAY_HIGHWAYS or not el.get("geometry"):
            continue
        line = [fr.xz(p["lon"], p["lat"]) for p in el["geometry"]]
        L = geo.length(line)
        if L < 0.5:
            continue
        mid, _ = geo.along(line, L / 2)
        if not patch.contains(mid, float(mc["street_edge_tolerance_m"])):
            continue
        ow = t.get("oneway")
        if ow == "-1":
            line = line[::-1]  # drawn in the direction of travel
        one_way = ow in ("yes", "true", "1", "-1") or (hw == "motorway" and ow != "no")
        n = int(_num(t.get("lanes")) or (1 if hw.endswith("_link") else 2))
        fl, bl = (n, 0) if one_way else ((n + 1) // 2, n // 2)
        dx, dz = geo.direction(line)
        bearing = math.degrees(math.atan2(dx, -dz)) % 360
        # a numbered route's direction as signed: a one- or two-digit number by its parity (even east and west,
        # odd north and south: the west span runs south-west but is I-80 westbound), a three-digit one as Caltrans
        # signs it (config bayarea.signed_axes: I-880 is north and south); other roads by the compass (C03)
        axis = signed_axis(t.get("ref"), axes)
        if axis == "EW":
            heading = "eastbound" if dx > 0 else "westbound"
        elif axis == "NS":
            heading = "southbound" if dz > 0 else "northbound"
        else:
            heading = ["northbound", "eastbound", "southbound", "westbound"][int(((bearing + 45) % 360) // 90)]
        road = "ramp" if hw.endswith("_link") else ("freeway" if hw == "motorway" else "highway")
        bridge = t.get("bridge") not in (None, "no")
        tunnel = t.get("tunnel") not in (None, "no")
        roadways.append({"line": line, "mid": mid, "dir": (dx, dz), "props": dict(
            osm_id=f"way/{el['id']}", name=t.get("name"), ref=t.get("ref"), road=road, osm_highway=hw,
            bridge=bridge, bridge_name=t.get("bridge:name"), tunnel=tunnel, tunnel_name=t.get("tunnel:name"),
            layer=int(_num(t.get("layer"), 0) or 0), deck=None, heading=heading, bearing_deg=round(bearing, 1),
            one_way=one_way, lanes=n, lanes_forward=fl, lanes_backward=bl, lanes_source="osm" if t.get("lanes") else
            "default", turn_lanes=t.get("turn:lanes"), maxspeed=t.get("maxspeed"), length_m=_r(L),
            width_m=_r(n * fw_lane + 2 * shoulder), cars=True, source="osm")})
    # decks: a bridge or tunnel roadway with one running the other way within 15 m of its middle is stacked on it
    # (upper or lower by OSM's layer); with none, the two directions run side by side
    rw_grid = geo.Grid(100)
    for rw in roadways:
        rw_grid.add(geo.bbox(rw["line"]), rw)
    for rw in roadways:
        p = rw["props"]
        if not (p["bridge"] or p["tunnel"]):
            continue
        stacked = [o for o in rw_grid.near(rw["mid"], 20) if o is not rw and (o["props"]["bridge"] or o["props"]["tunnel"])
                   and o["dir"][0] * rw["dir"][0] + o["dir"][1] * rw["dir"][1] < -0.5
                   and geo.dist_point_polyline(rw["mid"], o["line"]) < 15 and o["props"]["layer"] != p["layer"]]
        if stacked:
            p["deck"] = "upper" if p["layer"] > max(o["props"]["layer"] for o in stacked) else "lower"
        elif "Bay Bridge" in (p["bridge_name"] or "") and p["road"] == "freeway":
            p["deck"] = "side by side"
    for rw in roadways:
        rw["props"] = add("roadway", {"type": "LineString", "coordinates": _rl(rw["line"])}, **rw["props"])
    counts["roadways"] = len(roadways)
    counts["roadways_by_road"] = dict(Counter(rw["props"]["road"] for rw in roadways))
    counts["bridge_decks"] = dict(Counter(f"{rw['props']['deck']} {rw['props']['heading']}" for rw in roadways
                                          if rw["props"]["deck"]))
    counts["tunnels_roadway"] = sum(1 for rw in roadways if rw["props"]["tunnel"])
    notes.append("C02: roadway widths are lanes x freeway_lane_m plus a shoulder each side (our estimate); decks: "
                 "upper or lower where OSM stacks the two directions (the west span and the Yerba Buena tunnel: "
                 "westbound above, eastbound below), side by side on the east span")

    counts["streets"] = len(streets)
    counts["streets_lanes_from_osm"] = sum(1 for p, _ in streets if p["lanes_source"] == "osm")
    counts["one_way"] = sum(1 for p, _ in streets if p["one_way"])
    counts["car_free"] = sum(1 for p, _ in streets if not p["cars"])
    counts["tunnels"] = sum(1 for p, _ in streets if p["tunnel"])
    counts["oneway_vs_datasf"] = dict(agree)

    # ---- lanes: one line per lane, drawn in its direction of travel ----
    lanes = []
    for props, line in streets:
        fl, bl = props["lanes_forward"], props["lanes_backward"]
        if props["one_way"]:
            n = fl or bl
            base = line if fl else line[::-1]
            offs = [(i - (n - 1) / 2) * lane_w for i in range(n)]
            dirs = ["forward" if fl else "backward"] * n
            lines = [geo.offset(base, o) for o in offs]
        else:
            lines, dirs = [], []
            for i in range(fl):
                lines.append(geo.offset(line, (i + 0.5) * lane_w))
                dirs.append("forward")
            rev = line[::-1]
            for i in range(bl):
                lines.append(geo.offset(rev, (i + 0.5) * lane_w))
                dirs.append("backward")
        for i, (ln, dr) in enumerate(zip(lines, dirs)):
            lp = add("lane", {"type": "LineString", "coordinates": _rl(ln)}, street_cnn=props["cnn"],
                     street=props["name"], index=i, direction=dr, one_way=props["one_way"], cars=props["cars"],
                     tunnel=props["tunnel"], city=props["city"])
            lanes.append((lp, ln))
    n_rw_lanes = 0
    for rw in roadways:
        props, line = rw["props"], rw["line"]
        fl, bl = props["lanes_forward"], props["lanes_backward"]
        if props["one_way"]:
            offs = [((i - (fl - 1) / 2) * fw_lane, line, "forward") for i in range(fl)]
        else:
            offs = [((i + 0.5) * fw_lane, line, "forward") for i in range(fl)]
            offs += [((i + 0.5) * fw_lane, line[::-1], "backward") for i in range(bl)]
        for i, (o, base, dr) in enumerate(offs):
            ln = geo.offset(base, o)
            lp = add("lane", {"type": "LineString", "coordinates": _rl(ln)}, street_cnn=None,
                     street=props["name"] or props["ref"], roadway=props["osm_id"], index=i, direction=dr,
                     one_way=props["one_way"], cars=True, tunnel=props["tunnel"], deck=props["deck"],
                     heading=props["heading"], city=props["city"])
            lanes.append((lp, ln))
            n_rw_lanes += 1
    counts["lanes"] = len(lanes)
    counts["roadway_lanes"] = n_rw_lanes

    # ---- areas: road and pavement bands along each street, crossings, parks ----
    pav_bands = []
    for props, line in streets:
        if props["tunnel"]:
            continue
        hw = props["road_width_m"] / 2
        add("area", {"type": "Polygon", "coordinates": [_rl(geo.ribbon(line, -hw, hw))]}, area="road",
            street=props["name"], cnn=props["cnn"], cars=props["cars"], source="our own: street line and lanes")
        for side in (1, -1):
            a, b = side * hw, side * (hw + props["pavement_m"])
            add("area", {"type": "Polygon", "coordinates": [_rl(geo.ribbon(line, min(a, b), max(a, b)))]},
                area="pavement", street=props["name"], cnn=props["cnn"], width_m=props["pavement_m"],
                source=props["pavement_source"])
            pav_bands.append((line, a, b))
    n_cross = 0
    for el in osm:
        t = el.get("tags", {})
        if el["type"] == "way" and t.get("footway") == "crossing" and el.get("geometry"):
            line = [fr.xz(p["lon"], p["lat"]) for p in el["geometry"]]
            mid, _ = geo.along(line, geo.length(line) / 2)
            if len(line) >= 2 and patch.contains(mid) and geo.length(line) > 0.5:
                add("area", {"type": "Polygon", "coordinates": [_rl(geo.ribbon(line, -1.5, 1.5))]}, area="crossing",
                    crossing=t.get("crossing"), marking=t.get("crossing:markings"), osm_id=f"way/{el['id']}",
                    source="osm")
                n_cross += 1
    counts["crossings"] = n_cross
    n_toll = 0
    for el in osm:
        t = el.get("tags", {})
        if t.get("barrier") == "toll_booth" and el["type"] == "way":
            for rings in _osm_rings(el, fr):
                if patch.contains(geo.ring_centroid(rings[0])):
                    add("area", {"type": "Polygon", "coordinates": [_rl(rings[0])]}, area="toll_plaza",
                        name=t.get("name") or "Bay Bridge toll plaza", fastrak=t.get("payment:fastrak"),
                        osm_id=f"way/{el['id']}", source="osm")
                    n_toll += 1
    counts["toll_plazas"] = n_toll
    counts["toll_booth_nodes"] = sum(1 for el in osm if el["type"] == "node" and
                                     el.get("tags", {}).get("barrier") == "toll_booth" and
                                     patch.contains(fr.xz(el["lon"], el["lat"])))
    parks = []
    for row in src.rows("datasf_parks.json"):
        if row.get("propertytype") == "Library":
            continue
        for poly in row["shape"]["coordinates"]:
            rings = [geo.close([fr.xz(*p) for p in ring]) for ring in poly]
            c = geo.ring_centroid(rings[0])
            if patch.contains(c):
                add("area", {"type": "Polygon", "coordinates": [_rl(r) for r in rings]}, area="park",
                    name=row.get("property_name"), park_type=row.get("propertytype"), source="datasf")
                parks.append(rings)
    for el in osm:
        t = el.get("tags", {})
        if t.get("leisure") in ("park", "garden", "playground") and el["type"] in ("way", "relation"):
            for rings in _osm_rings(el, fr):
                c = geo.ring_centroid(rings[0])
                if patch.contains(c) and not any(geo.point_in_polygon(c, pr) for pr in parks):
                    add("area", {"type": "Polygon", "coordinates": [_rl(rings[0])]}, area="park", name=t.get("name"),
                        park_type=t.get("leisure"), source="osm", osm_id=f"{el['type']}/{el['id']}")
                    parks.append(rings)
    counts["parks"] = len(parks)

    # ---- water (C02): the bay from OSM's coastline over the area's box, lakes and ponds; the islands ----
    coast = [[fr.xz(p["lon"], p["lat"]) for p in el["geometry"]]
             for el in src.rows("osm_coastline.json")["elements"] if el.get("geometry")]
    x0, z0, x1, z1 = patch.box
    wm = float(mc.get("water_margin_m", 500))
    bay_polys, wstats = water.bay(coast, (x0 - wm, z0 - wm, x1 + wm, z1 + wm))
    for poly in bay_polys:
        # where its name goes: the point of a 200 m grid in the water nearest the middle of its box
        bx = geo.bbox(poly[0])
        mid = ((bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2)
        grid_pts = [(bx[0] + 200 * i, bx[1] + 200 * j) for i in range(int((bx[2] - bx[0]) / 200) + 1)
                    for j in range(int((bx[3] - bx[1]) / 200) + 1)]
        wet = [q for q in grid_pts if geo.point_in_polygon(q, poly)]
        label = _rl([min(wet, key=lambda q: math.dist(q, mid))])[0] if wet else None
        add("water", {"type": "Polygon", "coordinates": [_rl(r) for r in poly]}, water="bay",
            name="San Francisco Bay", source="osm:coastline", city=None, islands=len(poly) - 1,
            area_m2=_r(abs(geo.ring_area(poly[0]))), label_xz=label)
    counts["bay_polygons"] = len(bay_polys)
    counts["coastline"] = wstats
    n_lakes = 0
    for el in osm:
        t = el.get("tags", {})
        if t.get("natural") != "water" or el["type"] not in ("way", "relation"):
            continue
        if el["type"] == "way":
            rings = [geo.close([fr.xz(p["lon"], p["lat"]) for p in el["geometry"]])] if el.get("geometry") and \
                el["geometry"][0] == el["geometry"][-1] else []
        else:
            outer = [[fr.xz(p["lon"], p["lat"]) for p in m_.get("geometry") or []] for m_ in el.get("members", [])
                     if m_.get("role") == "outer"]
            rings = water.rings_from_members(outer)
        for ring in rings:  # a lake that reaches into the area (Lake Merritt's west shore is the area's edge)
            inner = next((q for q in ring if patch.contains(q)), None)
            if len(ring) >= 4 and inner:
                add("water", {"type": "Polygon", "coordinates": [_rl(ring)]}, water=t.get("water") or "water",
                    name=t.get("name"), source="osm", osm_id=f"{el['type']}/{el['id']}", city=patch.city_at(inner))
                n_lakes += 1
    counts["lakes_and_ponds"] = n_lakes
    n_isl = 0
    for el in osm:
        t = el.get("tags", {})
        if t.get("place") == "island" and el["type"] == "way":
            for rings in _osm_rings(el, fr):
                if patch.contains(geo.ring_centroid(rings[0])):
                    add("area", {"type": "Polygon", "coordinates": [_rl(rings[0])]}, area="island", name=t.get("name"),
                        area_m2=_r(abs(geo.ring_area(rings[0]))), source="osm", osm_id=f"way/{el['id']}",
                        wikidata=t.get("wikidata"))
                    n_isl += 1
    counts["islands"] = n_isl

    # ---- rail: cable cars and streetcars (OSM) ----
    n_rail = 0
    n_cable = 0
    for el in osm:
        t = el.get("tags", {})
        if el["type"] == "way" and t.get("railway") in ("tram", "light_rail", "subway") and el.get("geometry"):
            line = [fr.xz(p["lon"], p["lat"]) for p in el["geometry"]]
            if not any(patch.contains(p) for p in line):
                continue
            cable = t.get("cable_tram") == "yes" or (t.get("railway") == "tram" and t.get("electrified") == "no")
            add("rail", {"type": "LineString", "coordinates": _rl(line)}, railway=t.get("railway"),
                cable_car=cable, name=t.get("name"), underground=t.get("tunnel") == "yes" or
                t.get("railway") == "subway" or (_num(t.get("layer"), 0) or 0) < 0, osm_id=f"way/{el['id']}")
            n_rail += 1
            n_cable += cable
    counts["rail"] = n_rail
    counts["cable_car_lines"] = n_cable

    # ---- markers: trees (DataSF), street furniture (OSM) ----
    n_tree = 0
    for r in src.rows("datasf_street_trees.json"):
        lat, lon = _num(r.get("latitude")), _num(r.get("longitude"))
        if lat is None or lon is None:
            continue
        p = fr.xz(lon, lat)
        part = patch.part_at(p)
        if part and part.datasf:
            add("marker", {"type": "Point", "coordinates": [_r(p[0]), _r(p[1])]}, marker="tree", id=r.get("treeid"),
                species=r.get("species"), dbh_in=_num(r.get("mapdbh")), site=r.get("siteinfo"), source="datasf")
            n_tree += 1
    trees_by_source = {"datasf": n_tree, "osm": 0}
    # Oakland (C02): OSM's mapped trees (the city's CC0 tree list has no positions)
    for el in osm:
        t = el.get("tags", {})
        if el["type"] != "node" or t.get("natural") != "tree":
            continue
        p = fr.xz(el["lon"], el["lat"])
        part = patch.part_at(p)
        if part and not part.datasf:
            add("marker", {"type": "Point", "coordinates": [_r(p[0]), _r(p[1])]}, marker="tree",
                id=f"osm:node/{el['id']}", species=t.get("species") or t.get("genus") or t.get("leaf_type"),
                dbh_in=None, site=None, source="osm")
            trees_by_source["osm"] += 1
    counts["trees"] = sum(trees_by_source.values())
    counts["trees_by_source"] = trees_by_source
    n_furn = Counter()
    for el in osm:
        if el["type"] != "node":
            continue
        t = el.get("tags", {})
        what = next((v for k, v in t.items() if (k, v) in FURNITURE), None)
        if not what:
            continue
        p = fr.xz(el["lon"], el["lat"])
        if patch.contains(p):
            add("marker", {"type": "Point", "coordinates": [_r(p[0]), _r(p[1])]}, marker="furniture", what=what,
                osm_id=f"node/{el['id']}", source="osm")
            n_furn[what] += 1
    counts["furniture"] = sum(n_furn.values())
    counts["furniture_by_kind"] = dict(n_furn)

    # ---- signals and stop signs (DataSF, the city's own lists) ----
    n_sig = 0
    for r in src.rows("datasf_traffic_signals.json"):
        if r.get("type") not in SIGNAL_TYPES or not r.get("shape"):
            continue
        p = fr.xz(*r["shape"]["coordinates"])
        part = patch.part_at(p, tol)
        if part and part.datasf:
            add("signal", {"type": "Point", "coordinates": [_r(p[0]), _r(p[1])]}, signal=r.get("type"),
                streets=[s for s in (r.get("street1"), r.get("street2"), r.get("street3"), r.get("street4")) if s],
                ped_signal=r.get("ped_signal"), cnn=r.get("cnn"), source="datasf")
            n_sig += 1
    signals_by_source = {"datasf": n_sig, "osm": 0}
    # Oakland (C02): OSM's signal nodes, one per crossing (nodes within 25 m of each other are one signal; OSM
    # puts one on each carriageway), the city's CC0 signal list naming streets only
    sig_nodes = [(fr.xz(el["lon"], el["lat"]), el) for el in osm if el["type"] == "node" and
                 el.get("tags", {}).get("highway") == "traffic_signals"]
    sig_nodes = [(q, el) for q, el in sig_nodes if patch.part_at(q) is not None and not patch.part_at(q).datasf]
    clusters = []
    for q, el in sig_nodes:
        for cl in clusters:
            if math.dist(q, cl["c"]) < 25:
                cl["pts"].append(q)
                cl["ids"].append(el["id"])
                cl["c"] = (sum(a[0] for a in cl["pts"]) / len(cl["pts"]), sum(a[1] for a in cl["pts"]) / len(cl["pts"]))
                break
        else:
            clusters.append({"c": q, "pts": [q], "ids": [el["id"]]})
    for cl in clusters:
        add("signal", {"type": "Point", "coordinates": [_r(cl["c"][0]), _r(cl["c"][1])]}, signal="SIGNAL",
            streets=None, ped_signal=None, cnn=None, osm_nodes=len(cl["ids"]),
            osm_id=f"node/{min(cl['ids'])}", source="osm")
    signals_by_source["osm"] = len(clusters)
    counts["signals"] = sum(signals_by_source.values())
    counts["signals_by_source"] = signals_by_source
    n_stop = 0
    for r in src.rows("datasf_stop_signs.json"):
        if not r.get("shape"):
            continue
        p = fr.xz(*r["shape"]["coordinates"])
        part = patch.part_at(p, tol)
        if part and part.datasf:
            add("stop_sign", {"type": "Point", "coordinates": [_r(p[0]), _r(p[1])]}, street=r.get("street"),
                cross_street=r.get("x_street"), facing=r.get("st_facing"), corner=r.get("direction"),
                status=r.get("status"), source="datasf")
            n_stop += 1
    stops_by_source = {"datasf": n_stop, "osm": 0}
    for el in osm:
        t = el.get("tags", {})
        if el["type"] != "node" or t.get("highway") != "stop":
            continue
        p = fr.xz(el["lon"], el["lat"])
        part = patch.part_at(p)
        if part and not part.datasf:
            add("stop_sign", {"type": "Point", "coordinates": [_r(p[0]), _r(p[1])]}, street=None, cross_street=None,
                facing=t.get("direction"), corner=None, status=None, osm_id=f"node/{el['id']}", source="osm")
            stops_by_source["osm"] += 1
    counts["stop_signs"] = sum(stops_by_source.values())
    counts["stop_signs_by_source"] = stops_by_source

    def _in_datasf(el):
        q = fr.xz(el["lon"], el["lat"])
        part = patch.part_at(q)
        return part is not None and part.datasf

    # OSM's own counts where DataSF's lists are used, for comparison (C01)
    counts["osm_signal_nodes"] = sum(1 for el in osm if el["type"] == "node" and
                                     el.get("tags", {}).get("highway") == "traffic_signals" and _in_datasf(el))
    counts["osm_stop_nodes"] = sum(1 for el in osm if el["type"] == "node" and
                                   el.get("tags", {}).get("highway") == "stop" and _in_datasf(el))
    notes.append("C02: Oakland's street things are OSM's: trees (natural=tree, sparse), furniture, signals (nodes "
                 "within 25 m merged into one per crossing) and stop signs; San Francisco's and the islands' trees, "
                 "signals and stop signs stay the city's own lists")

    # ---- people on pavements and cars on lanes, placed once from the seed, still ----
    rng = np.random.default_rng(int(mc["seed"]))
    band_len = np.array([geo.length(b[0]) for b in pav_bands])
    for i in range(int(mc["people"])):
        k = int(rng.choice(len(pav_bands), p=band_len / band_len.sum()))
        line, a, b = pav_bands[k]
        s = float(rng.uniform(0, band_len[k]))
        o = float(rng.uniform(min(a, b) + 0.3, max(a, b) - 0.3)) if abs(b - a) > 0.8 else (a + b) / 2
        (px, pz), (dx, dz) = geo.along(line, s)
        p = (px - dz * o, pz + dx * o)
        add("marker", {"type": "Point", "coordinates": [_r(p[0]), _r(p[1])]}, marker="person", id=f"person-{i}",
            source="placed from seed")
    car_lanes = [(lp, ln) for lp, ln in lanes if lp["cars"] and not lp["tunnel"]]
    lane_len = np.array([geo.length(ln) for _, ln in car_lanes])
    for i in range(int(mc["cars"])):
        k = int(rng.choice(len(car_lanes), p=lane_len / lane_len.sum()))
        lp, ln = car_lanes[k]
        s = float(rng.uniform(0, lane_len[k]))
        (px, pz), (dx, dz) = geo.along(ln, s)
        add("marker", {"type": "Point", "coordinates": [_r(px), _r(pz)]}, marker="car", id=f"car-{i}",
            heading_deg=round(math.degrees(math.atan2(dx, -dz)) % 360, 1), street=lp["street"],
            roadway=lp.get("roadway"), deck=lp.get("deck"), source="placed from seed")
    counts["people"] = int(mc["people"])
    counts["cars"] = int(mc["cars"])
    notes.append("C02: people and cars are placed once from the seed over the whole area, people on pavements "
                 "(by length), cars on lanes (by length, freeways and the bridge's decks included); still")

    # ---- the stages built so far: features and counts of stages 1 to `stage` only ----
    feats = [f for f in feats if stage_of(f["properties"]) <= stage]
    counts = {k: v for k, v in counts.items() if COUNT_STAGE.get(k, 1) <= stage}
    counts["by_city"] = dict(Counter(f["properties"].get("city") or "none" for f in feats))

    header = {
        "title": "California World, the 2D map of downtown San Francisco, the Bay Bridge and downtown Oakland (C02)",
        "frame": "plan metres, x east, z south, y up, true north up at the origin (the C01 patch's centre); "
                 "transverse Mercator about the origin, scale 1 on its meridian (C03)",
        "origin": {"lon": fr.lon0, "lat": fr.lat0},
        "patch": {"name": patch.name,
                  "parts": [{"id": p.id, "name": p.name, "city": p.city, "city_east": p.city_east,
                             "sources": "DataSF and OpenStreetMap" if p.datasf else "OpenStreetMap",
                             "ring_lonlat": [list(q) for q in p.lonlat], "ring_xz": _rl(p.ring),
                             "area_km2": round(abs(geo.ring_area(p.ring)) / 1e6, 2)} for p in patch.parts],
                  "c01": {"name": patch.c01.name, "corners": patch.c01.corners, "ring_xz": _rl(patch.c01.ring)}},
        "stage": {"n": stage, "of": len(stage_names), "name": stage_names[stage - 1], "names": stage_names},
        "sources": src.prov["sources"],
        "credits": ["DataSF (PDDL)", "OpenStreetMap contributors (ODbL)"],
        "seed": int(mc["seed"]),
        "built_at": built_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "counts": counts,
        "notes": notes,
    }
    m = {"type": "FeatureCollection", "header": header, "features": feats}
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "map2d.json").write_text(json.dumps(m, separators=(",", ":")))
    return m
