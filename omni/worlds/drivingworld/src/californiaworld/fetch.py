# fetch each map source for the map's area once into data/open/, with its URL, date, licence and sha256
"""The only code in California World that uses the network (scripts/fetch_open_data.py, scripts/fetch_region.py).

Free public endpoints only: DataSF's Socrata API (data.sf.gov, PDDL), OpenStreetMap's Overpass API (ODbL) and,
to read their licences, the City of Oakland's open data portal (data.oaklandca.gov). Each source is saved once as a
file in data/open/; data/open/provenance.json records where it came from. The build and the tests read only these
files.

C02: the area is three parts (config map2d.area). DataSF is asked once per part that it covers (San Francisco and
the islands) and the rows are merged; OpenStreetMap is asked in tiles of about 1.4 km over each part, tiles off the
part skipped, one file per part; the coastline (for the bay) in one query over the whole area.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import requests

from . import config
from .patch import Area
from .repo import sha256

PDDL = "Open Data Commons Public Domain Dedication and License (PDDL) 1.0"
ODBL = "Open Data Commons Open Database License (ODbL) 1.0, (c) OpenStreetMap contributors"

# file name: (dataset id, title, columns to keep, geometry column or None for lat/lon columns, extra filter)
SOCRATA = {
    "datasf_building_footprints.json": (
        "ynuv-fyni", "Building Footprints",
        "sf16_bldgid,mblr,hgt_median_m,hgt_maxcm,gnd_min_m,gnd_mediancm,peak_1st_m,median_1st_m,shape,data_as_of",
        "shape", None),
    "datasf_streets.json": (
        "3psu-pn9h", "Streets, Active and Retired",
        "cnn,street,st_type,streetname,f_st,t_st,f_node_cnn,t_node_cnn,oneway,classcode,layer,jurisdiction,"
        "active,nhood,line,data_as_of",
        "line", "active=true"),
    "datasf_street_trees.json": (
        "tkzw-k3nq", "San Francisco Street Tree Inventory",
        "treeid,legalstatus,species,siteinfo,planttype,mapdbh,latitude,longitude,data_as_of",
        None, None),
    "datasf_sidewalk_widths.json": (
        "4g86-grxu", "Sidewalk Widths (2014)",
        "cnn,street,st_type,class,width_min,width_reco,sidewalk_f,side,shape,data_as_of",
        "shape", None),
    "datasf_traffic_signals.json": (
        "ybh5-27n2", "Traffic Signals",
        "objectid,cnn,street1,street2,street3,street4,type,ped_signal,shape,data_as_of",
        "shape", None),
    "datasf_stop_signs.json": (
        "4542-gpa3", "Stop Signs",
        "objectid,street,x_street,direction,st_facing,cnn,status,shape,data_as_of",
        "shape", None),
    "datasf_parks.json": (
        "gtr9-ntp6", "Recreation and Parks Properties",
        "property_id,property_name,propertytype,acres,shape,data_as_of",
        "shape", None),
    "datasf_assessor_roll.json": (
        "wv5m-vpq2", "Assessor Historical Secured Property Tax Rolls (latest closed roll year only)",
        "closed_roll_year,parcel_number,block,lot,use_code,use_definition,property_class_code_definition,"
        "year_property_built,number_of_stories,number_of_units,construction_type,the_geom",
        "the_geom", "LATEST_ROLL"),
}

OVERPASS_QUERY = """[out:json][timeout:90];
(
  way["building"]({b});
  relation["building"]({b});
  way["building:part"]({b});
  relation["building:part"]({b});
  way["highway"]({b});
  way["railway"]({b});
  way["leisure"~"^(park|garden|playground|pitch)$"]({b});
  relation["leisure"~"^(park|garden|playground)$"]({b});
  node["highway"~"^(traffic_signals|stop|give_way|crossing|bus_stop|street_lamp)$"]({b});
  node["amenity"~"^(bench|waste_basket|bicycle_parking|post_box|telephone|drinking_water|parking_meter|recycling)$"]({b});
  node["emergency"="fire_hydrant"]({b});
  node["natural"="tree"]({b});
  way["place"~"^(island|square)$"]({b});
  way["natural"="water"]({b});
  relation["natural"="water"]["water"~"^(lake|lagoon|pond|reservoir|basin)$"]({b});
  way["barrier"="toll_booth"]({b});
  node["barrier"="toll_booth"]({b});
  relation["type"="building"]({b});
);
out geom qt;
"""

COASTLINE_QUERY = """[out:json][timeout:120];
way["natural"="coastline"]({b});
out geom qt;
"""

# the county line between San Francisco and Alameda County where the bridge crosses it (OSM tags the county, not
# its member ways, so the ways are asked for through the relation)
COUNTY_QUERY = """[out:json][timeout:90];
relation["boundary"="administrative"]["admin_level"="6"]["name"="Alameda County"];
way(r)({b});
out geom qt;
"""

# City of Oakland open data checked for C02: only a dataset whose licence clearly allows our use (build
# maps, render them, test AI models on them) may be used. What each one says is saved in provenance.json.
OAKLAND = {
    "4jcx-enxf": "Oakland Street Trees",
    "wm75-yhqe": "Traffic Signals",
    "iqfp-6kz5": "BuildingFootprints",
}


def _get(session, url, params, tries=4):
    for k in range(tries):
        r = session.get(url, params=params, timeout=180)
        if r.status_code == 200:
            return r
        time.sleep(5 * (k + 1))
    r.raise_for_status()
    return r


def _socrata(session, base, dataset, columns, geom, extra, box, ua_pause):
    w, s, e, n = box
    where = []
    if geom:
        where.append(f"within_box({geom}, {n}, {w}, {s}, {e})")
    else:
        where.append(f"latitude between {s} and {n} and longitude between {w} and {e}")
    if extra == "LATEST_ROLL":
        r = _get(session, f"{base}/{dataset}.json", {"$select": "max(closed_roll_year) as y"})
        where.append(f"closed_roll_year={int(float(r.json()[0]['y']))}")
    elif extra:
        where.append(extra)
    url = f"{base}/{dataset}.json"
    rows, offset, limit = [], 0, 20000
    while True:
        params = {"$select": columns, "$where": " AND ".join(where), "$order": ":id", "$limit": limit,
                  "$offset": offset}
        page = _get(session, url, params).json()
        rows.extend(page)
        if len(page) < limit:
            break
        offset += limit
        time.sleep(ua_pause)
    query = requests.Request("GET", url, params={"$select": columns, "$where": " AND ".join(where),
                                                 "$order": ":id"}).prepare().url
    return rows, query


def _overpass(session, fc, query):
    """One Overpass query, waiting longer each time the public server is full."""
    urls = fc.get("overpass_urls") or [fc["overpass_url"]]
    wait = 15
    for k in range(int(fc.get("overpass_retries", 4))):
        for url in urls:
            r = session.post(url, data={"data": query}, timeout=240)
            if r.status_code == 200 and r.text.lstrip().startswith("{"):
                return r.json()
        time.sleep(wait)
        wait *= 2
    r.raise_for_status()
    raise RuntimeError("Overpass gave no JSON")


def _tiles(part, frame, margin_m: float, tile_m: float):
    """The part's box cut into tiles of about tile_m, each (s, w, n, e), skipping tiles that do not touch the part."""
    x0, z0, x1, z1 = part.box
    x0, z0, x1, z1 = x0 - margin_m, z0 - margin_m, x1 + margin_m, z1 + margin_m
    nx, nz = max(1, round((x1 - x0) / tile_m)), max(1, round((z1 - z0) / tile_m))
    out = []
    for i in range(nx):
        for j in range(nz):
            a, b = x0 + (x1 - x0) * i / nx, x0 + (x1 - x0) * (i + 1) / nx
            c, d = z0 + (z1 - z0) * j / nz, z0 + (z1 - z0) * (j + 1) / nz
            # touches: a corner or the centre inside the part (grown by the margin), or a part corner inside the tile
            pts = [(a, c), (a, d), (b, c), (b, d), ((a + b) / 2, (c + d) / 2)]
            if not (any(part.contains(p, margin_m + tile_m / 2) for p in pts) or
                    any(a <= q[0] <= b and c <= q[1] <= d for q in part.ring)):
                continue
            w, n = frame.lonlat(a, c)
            e, s_ = frame.lonlat(b, d)
            out.append((s_, w, n, e))
    return out


def _save(out: Path, name: str, data) -> Path:
    p = out / name
    p.write_text(json.dumps(data, separators=(",", ":"), sort_keys=True))
    return p


def fetch(only: list[str] | None = None) -> dict:
    cfg = config.load()
    out = config.path("data_open", cfg)
    out.mkdir(parents=True, exist_ok=True)
    area = Area.from_config(cfg)
    fr = area.frame
    margin = float(cfg["map2d"]["fetch_margin_m"])
    fc = cfg["fetch"]
    session = requests.Session()
    session.headers["User-Agent"] = fc["user_agent"]
    prov_path = out / "provenance.json"
    prov = json.loads(prov_path.read_text()) if prov_path.exists() else {"sources": {}}
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    want = (lambda n: not only or n in only)

    # DataSF: once per part it covers, rows merged (a row in two boxes is kept once)
    sf_parts = [p for p in area.parts if p.datasf]
    for name, (dataset, title, columns, geom, extra) in SOCRATA.items():
        if not want(name):
            continue
        rows, seen, queries = [], set(), []
        for part in sf_parts:
            box = part.fetch_box_lonlat(fr, margin)
            got, query = _socrata(session, fc["socrata_base"], dataset, columns, geom, extra, box, fc["pause_s"])
            for r in got:
                key = json.dumps(r, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    rows.append(r)
            queries.append(query)
            time.sleep(fc["pause_s"])
        p = _save(out, name, rows)
        prov["sources"][name] = {
            "title": f"DataSF, {title} ({dataset})", "url": queries[0], "queries": queries,
            "parts": [pt.id for pt in sf_parts],
            "page": f"https://data.sf.gov/d/{dataset}", "fetched": today, "licence": PDDL,
            "rows": len(rows), "sha256": sha256(p)}
        print(f"{name}: {len(rows)} rows")

    # OpenStreetMap: one file per part, in tiles
    for part in area.parts:
        name = part.osm_file
        if not want(name):
            continue
        elements, queries = {}, []
        for b in _tiles(part, fr, margin, float(fc.get("overpass_tile_m", 1400))):
            q = OVERPASS_QUERY.format(b=",".join(f"{v:.6f}" for v in b))
            for el in _overpass(session, fc, q)["elements"]:
                elements[(el["type"], el["id"])] = el
            queries.append(q)
            print(f"  {name}: tile {len(queries)}, {len(elements)} elements so far")
            time.sleep(fc["pause_s"])
        els = sorted(elements.values(), key=lambda el: (el["type"], el["id"]))
        p = _save(out, name, {"elements": els})
        prov["sources"][name] = {
            "title": f"OpenStreetMap via the Overpass API ({part.name})", "url": fc["overpass_url"],
            "queries": queries, "part": part.id, "fetched": today, "licence": ODBL, "rows": len(els),
            "sha256": sha256(p)}
        print(f"{name}: {len(els)} elements")

    # the coastline, for the bay, over the whole area
    name = "osm_coastline.json"
    if want(name):
        w, s_, e, n = area.box_lonlat(600.0)
        q = COASTLINE_QUERY.format(b=f"{s_:.6f},{w:.6f},{n:.6f},{e:.6f}")
        els = sorted(_overpass(session, fc, q)["elements"], key=lambda el: el["id"])
        p = _save(out, name, {"elements": els})
        prov["sources"][name] = {
            "title": "OpenStreetMap coastline via the Overpass API (the bay's shores over the whole area)",
            "url": fc["overpass_url"], "queries": [q], "fetched": today, "licence": ODBL, "rows": len(els),
            "sha256": sha256(p)}
        print(f"{name}: {len(els)} ways")

    name = "osm_county_line.json"
    if want(name):
        bay_parts = [p for p in area.parts if p.city_east]
        w, s_, e, n = bay_parts[0].fetch_box_lonlat(fr, margin)
        q = COUNTY_QUERY.format(b=f"{s_:.6f},{w:.6f},{n:.6f},{e:.6f}")
        els = sorted(_overpass(session, fc, q)["elements"], key=lambda el: el["id"])
        p = _save(out, name, {"elements": els})
        prov["sources"][name] = {
            "title": "OpenStreetMap, Alameda County's boundary ways over the bridge (where Oakland begins)",
            "url": fc["overpass_url"], "queries": [q], "fetched": today, "licence": ODBL, "rows": len(els),
            "sha256": sha256(p)}
        print(f"{name}: {len(els)} ways")

    # City of Oakland: read each candidate dataset's licence; none is saved unless it is clearly open and usable
    name = "oakland_open_data_checked.json"
    if want(name):
        checked = []
        for dataset, title in OAKLAND.items():
            meta = _get(session, f"{fc['socrata_oakland']}/api/views/{dataset}.json", {}).json()
            lic = meta.get("license") or {}
            checked.append({"dataset": dataset, "title": meta.get("name", title),
                            "page": f"{fc['socrata_oakland']}/d/{dataset}",
                            "licence_id": meta.get("licenseId"), "licence": lic.get("name"),
                            "licence_terms": lic.get("termsLink"), "attribution": meta.get("attribution"),
                            "rows_updated": meta.get("rowsUpdatedAt"),
                            "columns": [c.get("fieldName") for c in meta.get("columns", [])]})
            time.sleep(fc["pause_s"])
        p = out / name
        p.write_text(json.dumps(checked, indent=1, sort_keys=True) + "\n")
        prov["sources"][name] = {
            "title": "City of Oakland open data: the licences of the candidate datasets, as the portal states them",
            "url": f"{fc['socrata_oakland']}/api/views/", "fetched": today,
            "licence": "metadata only (no data kept)", "rows": len(checked), "sha256": sha256(p)}
        print(f"{name}: {len(checked)} datasets checked")

    prov["fetch_box_lonlat"] = dict(zip(("west", "south", "east", "north"), area.box_lonlat(margin)))
    prov_path.write_text(json.dumps(prov, indent=1, sort_keys=True) + "\n")
    return prov


# ---- C03: the region round the bay, into data/region/ (not in git; its provenance.json is) ----

def _citymap(cfg, *args) -> None:
    """Run tools/citymap in the tools environment (.venv-map), which holds the OSM and raster libraries."""
    import subprocess
    py = config.path("map_python", cfg)
    if not py.exists():
        raise SystemExit(f"no tools environment at {py}: see README (C03), uv venv .venv-map")
    subprocess.run([str(py), "-m", "citymap", *map(str, args)], check=True, cwd=config.ROOT / "tools" / "citymap")


def fetch_region(only: list[str] | None = None) -> dict:
    """Download the region's sources once: the Geofabrik extract, the USGS 3DEP tiles (both through citymap,
 politely, one at a time) and DataSF's city-wide lists. Each is recorded in data/region/provenance.json."""
    cfg = config.load()
    out = config.path("data_region", cfg)
    out.mkdir(parents=True, exist_ok=True)
    prov_path = out / "provenance.json"
    src = cfg["bayarea"]["sources"]
    fc = cfg["fetch"]
    want = (lambda n: not only or n in only)
    osm = src["osm"]
    if want(osm["file"]):
        extra = {k: osm[k] for k in ("title", "md5_published", "data_as_of") if k in osm}
        _citymap(cfg, "fetch", osm["url"], out / osm["file"], "--provenance", prov_path, "--licence", osm["licence"],
                 "--user-agent", fc["user_agent"], "--extra", json.dumps(extra))
    for d in src["dem"]:
        if want(d["file"]):
            tile = d["file"].split("_")[-1].split(".")[0]
            extra = {"title": f"USGS 3DEP 1/3 arc-second DEM, tile {tile} (about 10 m)",
                     "page": "https://www.usgs.gov/3d-elevation-program"}
            _citymap(cfg, "fetch", d["url"], out / d["file"], "--provenance", prov_path, "--licence",
                     src["dem_licence"], "--user-agent", fc["user_agent"], "--extra", json.dumps(extra))
    session = requests.Session()
    session.headers["User-Agent"] = fc["user_agent"]
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    box = tuple(src["datasf_box"])
    for name in src["datasf"]:
        if not want(name):
            continue
        dataset, title, columns, geom, extra = SOCRATA[name]
        rows, query = _socrata(session, fc["socrata_base"], dataset, columns, geom, extra, box, fc["pause_s"])
        p = _save(out, name, rows)
        prov = json.loads(prov_path.read_text()) if prov_path.exists() else {"sources": {}}
        prov["sources"][name] = {
            "title": f"DataSF, {title} ({dataset}), the whole city", "url": query,
            "page": f"https://data.sf.gov/d/{dataset}", "fetched": today, "licence": PDDL, "rows": len(rows),
            "size_bytes": p.stat().st_size, "sha256": sha256(p)}
        prov["sources"] = dict(sorted(prov["sources"].items()))
        prov_path.write_text(json.dumps(prov, indent=1, ensure_ascii=False) + "\n")
        print(f"{name}: {len(rows)} rows, {p.stat().st_size:,} bytes")
        time.sleep(fc["pause_s"])
    return json.loads(prov_path.read_text())
