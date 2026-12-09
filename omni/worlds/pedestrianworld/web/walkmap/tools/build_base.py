# the walk map's base layer (web/walkmap/README.md): the map's frozen release and the built index cut down to one compact JSON the browser draws
"""Usage: ``.venv-map/bin/python web/walkmap/tools/build_base.py [--out web/walkmap/data/base.json]``

**In plain words.** The 3D city is far too heavy for a page that only wants a clean map. This script reads the same
frozen map the city is raised from (``releases/map2d/midtown.geojson``) and the built index (the walkable fence
and the task zone), and keeps only what a street map needs: building outlines with their real heights, roads,
pavements, crossings, parks, plazas, trees, street names and the named places. Every outline is simplified to a few
decimetres and every number rounded to 0.1 m, so the whole of Midtown fits in about a megabyte. Like tracing a city
plan onto a sheet of tracing paper: same streets, fewer pencil strokes.

Offline: reads files only. Plan metres throughout (x east, z south, the release's frame).
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import yaml
from shapely.geometry import LineString, Polygon, shape

HERE = Path(__file__).resolve().parent
WORLD = HERE.parents[2]
RELEASE = WORLD / "releases" / "map2d" / "midtown.geojson"
INDEX = WORLD / "web" / "public" / "real" / "index.json"
PLACES = WORLD / "config" / "places.yaml"

AREAS = ("road", "pavement", "median", "plaza", "pedestrian_plaza", "park", "water")
TOL = {"road": 0.35, "pavement": 0.35, "median": 0.3, "plaza": 0.3, "pedestrian_plaza": 0.3, "park": 0.4,
       "water": 0.6}
FOOT_TOL = 0.3
# Landmarks keep their real names (config/places.yaml, the naming scheme's rule); every other building is shown by
# its address only, so no real business is named on the map.
LANDMARKS = {"Grand Central Terminal", "Chrysler Building", "MetLife Building", "New York Public Library"}


def r1(v: float) -> float:
    return round(float(v), 1)


def flat(coords) -> list:
    out = []
    for c in coords:
        out += [r1(c[0]), r1(c[1])]
    return out


def poly_rings(geom, tol: float) -> list:
    """A (multi)polygon as a list of polygons, each a list of flat rings (outer first)."""
    geom = geom.buffer(0) if not geom.is_valid else geom
    geom = geom.simplify(tol, preserve_topology=True)
    polys = [geom] if geom.geom_type == "Polygon" else list(getattr(geom, "geoms", []))
    out = []
    for p in polys:
        if p.is_empty or p.area < 0.5:
            continue
        rings = [flat(list(p.exterior.coords)[:-1])]
        for h in p.interiors:
            hr = list(h.coords)[:-1]
            if len(hr) >= 3 and Polygon(hr).area > 0.5:
                rings.append(flat(hr))
        out.append(rings)
    return out


def crossing_bar(geom) -> list | None:
    """A crossing polygon as one zebra bar: centre, length across the road, width, angle of the length (deg)."""
    rect = geom.minimum_rotated_rectangle
    if rect.geom_type != "Polygon":
        return None
    c = list(rect.exterior.coords)[:4]
    e1 = (c[1][0] - c[0][0], c[1][1] - c[0][1])
    e2 = (c[2][0] - c[1][0], c[2][1] - c[1][1])
    l1, l2 = math.hypot(*e1), math.hypot(*e2)
    # the crossing's length runs ACROSS the road, the walker's way; the bar's width is the crossing's width
    (ln, wd, e) = (l1, l2, e1) if l1 >= l2 else (l2, l1, e2)
    if ln < 1.0 or wd < 0.8:
        return None
    ctr = rect.centroid
    return [r1(ctr.x), r1(ctr.y), r1(ln), r1(wd), round(math.degrees(math.atan2(e[1], e[0])), 1)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE.parent / "data" / "base.json"))
    a = ap.parse_args()

    geo = json.loads(RELEASE.read_text())
    idx = json.loads(INDEX.read_text())
    places = yaml.safe_load(PLACES.read_text())

    areas: dict[str, list] = {k: [] for k in AREAS}
    names: dict[str, str] = {}
    crossings, buildings, streets, trees = [], [], [], []
    for f in geo["features"]:
        p, g = f["properties"], f["geometry"]
        kind = p.get("kind")
        if kind == "area" and p.get("area") in areas:
            for poly in poly_rings(shape(g), TOL[p["area"]]):
                areas[p["area"]].append(poly)
                if p.get("name") and p["area"] in ("park", "pedestrian_plaza"):
                    pass
        elif kind == "area" and p.get("area") == "crossing":
            geom = shape(g)
            for part in ([geom] if geom.geom_type == "Polygon" else list(geom.geoms)):
                bar = crossing_bar(part)
                if bar:
                    crossings.append(bar)
        elif kind == "footprint" and g["type"] in ("Polygon", "MultiPolygon"):
            geom = shape(g)
            polys = poly_rings(geom, FOOT_TOL)
            if not polys:
                continue
            big = max(polys, key=lambda pr: Polygon(list(zip(pr[0][0::2], pr[0][1::2]))).area)
            nm = p.get("name") or ""
            ctr = geom.representative_point()
            buildings.append({
                "id": p.get("id"),
                "r": big[0],
                "h": r1(p.get("height_m") or 12.0),
                "a": (p.get("address") or "").title().replace(" Avenue Of The Americas", " Avenue of the Americas"),
                "n": nm if nm in LANDMARKS else None,
                "c": [r1(ctr.x), r1(ctr.y)],
            })
        elif kind == "street" and g["type"] == "LineString":
            nm = p.get("name")
            if nm:
                streets.append({"n": nm, "p": flat(LineString(g["coordinates"]).simplify(0.5).coords),
                                "w": r1(p.get("width_m") or 10)})
        elif kind == "marker" and p.get("marker") == "tree" and g["type"] == "Point":
            trees += [r1(g["coordinates"][0]), r1(g["coordinates"][1])]

    # named parks and plazas, one label each (the largest polygon of a name)
    green = []
    for f in geo["features"]:
        p = f["properties"]
        if p.get("kind") == "area" and p.get("area") in ("park", "pedestrian_plaza") and p.get("name"):
            geom = shape(f["geometry"])
            if not geom.is_valid:
                geom = geom.buffer(0)
            green.append((p["name"], geom.area, geom.representative_point()))
    best: dict[str, tuple] = {}
    for nm, ar, pt in green:
        if nm not in best or ar > best[nm][0]:
            best[nm] = (ar, pt)
    area_labels = [{"n": nm, "c": [r1(pt.x), r1(pt.y)], "a": round(ar)} for nm, (ar, pt) in best.items()
                   if nm not in ("No Name",)]

    out = {
        "v": 1,
        "what": "Pedestrian world walk map base: the map (releases/map2d) and the built index, simplified (web/walkmap/tools/build_base.py)",
        "release": "map2d",
        "built_index_utc": idx.get("built_utc"),
        "frame": {"origin": idx["frame"]["origin"], "axes": "plan metres: x east, z south", "grid_deg": idx.get("grid_deg", 29.0)},
        "box": [flat(pg["xz"]) for pg in idx["area"]["polygons"]],
        "walkable": flat(idx["walkable"]["xz"]),
        "task_zone": flat(idx["task_zone"]["xz"]),
        "credit": idx.get("credit") or "© OpenStreetMap contributors, NYC Open Data, USGS 3DEP",
        "areas": areas,
        "crossings": crossings,
        "buildings": buildings,
        "streets": streets,
        "trees": trees,
        "area_labels": area_labels,
        "places": [{"id": p["id"], "name": p["name"], "kind": p["kind"], "door": p["door"]["xz"],
                    "stand": p["stand"]["xz"], "normal": p["door"].get("normal"), "frontage": p.get("frontage"),
                    "side": p.get("side")} for p in places["places"]],
    }
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False))
    n = {k: len(v) for k, v in areas.items()}
    print(f"wrote {a.out}: {Path(a.out).stat().st_size / 1e6:.2f} MB; areas {n}, crossings {len(crossings)}, "
          f"buildings {len(buildings)}, streets {len(streets)}, trees {len(trees) // 2}, labels {len(area_labels)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
