# build the 2D map and its page from the saved data (offline) into experiments/world/map2d/
"""Usage: $PY scripts/build_map.py [--stage n]

C01 and C02: the downtown map from data/open/ (map2d.json; its own page at c02/index.html).
C03: the Bay Area round the bay, built on it: tools/citymap (in the tools environment, .venv-map) reads the
Geofabrik extract in data/region/ into plan-metre layers, California World merges them with C02's parts and
DataSF's city-wide lists (californiaworld.region), citymap adds the USGS ground heights and cuts the tiles, and the
page (index.html) loads them. config/world.yaml bayarea.stage says how many of C03's five stages are built.
"""
import argparse
import gzip
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from californiaworld import config, geo, page, page_tiles, region  # noqa: E402
from californiaworld.repo import CODE, git  # noqa: E402
from californiaworld.build import build  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CITYMAP = ROOT / "tools" / "citymap"
LOW_PROPS = ("kind,name,ref,road,osm_highway,one_way,lanes,lanes_forward,lanes_backward,width_m,road_width_m,"
             "pavement_m,lane_width_m,colour,height_m,area,water,marker,deck,tunnel,bridge,layer,cars,city,county,id,"
             "osm_id,edge,c02,heading,park_type,place,signal,freeways,freeway_to_freeway,ramps,ground_m,ground_mean_m,"
             "ground_start_m,length_m,area_m2,cable_car,underground,railway,stage,heading_deg,maxspeed,source,population,label_xz")


def citymap(cfg, *args):
    py = config.path("map_python", cfg)
    t0 = time.time()
    subprocess.run([str(py), "-m", "citymap", *map(str, args)], check=True, cwd=CITYMAP)
    print(f"  citymap {args[0]}: {time.time() - t0:.0f} s")


def stale(target: Path, *inputs: Path) -> bool:
    if not target.exists():
        return True
    t = target.stat().st_mtime
    return any(p.stat().st_mtime > t for p in inputs if p.exists())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", type=int, help="C03 stage to build (default: config bayarea.stage)")
    a = ap.parse_args()
    cfg = config.load()
    out = config.path("map_out", cfg)
    out.mkdir(parents=True, exist_ok=True)
    bc = cfg["bayarea"]
    stage = int(a.stage or bc["stage"])
    t0 = time.time()

    # C01 and C02, as before: every stage of C02's map, with its own one-file page
    m02 = build(out_dir=out)
    page.write_page(m02, out / "c02")
    print(f"C02: {len(m02['features'])} features ({time.time() - t0:.0f} s)")

    region_dir = config.path("data_region", cfg)
    work = config.path("region_work", cfg)
    work.mkdir(parents=True, exist_ok=True)
    pbf = region_dir / bc["sources"]["osm"]["file"]
    if not pbf.exists():
        raise SystemExit(f"no {pbf}: run scripts/fetch_region.py first (README, C03)")
    o = m02["header"]["origin"]
    lon0, lat0 = repr(o["lon"]), repr(o["lat"])

    # the area, for citymap
    ring = [list(q) for q in bc["ring"]]
    area = work / "area.geojson"
    want = json.dumps({"type": "Feature", "properties": {"name": bc["name"]},
                       "geometry": {"type": "Polygon", "coordinates": [ring + [ring[0]]]}})
    if not area.exists() or area.read_text() != want:
        area.write_text(want)

    # 1. OSM layers (rebuilt when the extract, the arguments or citymap's reading code change)
    osm = work / "osm"
    args = ["extract", pbf, area, osm, "--lon0", lon0, "--lat0", lat0, "--sea-split-lon", bc["sea"]["split_lon"],
            "--signed-axes", ",".join(f"{k}={v}" for k, v in bc["signed_axes"].items())]
    stamp = osm / "args.json"
    said = json.dumps([str(v) for v in args] + [area.read_text()])
    if stale(osm / "meta.json", pbf, *[CITYMAP / "citymap" / f"{n}.py" for n in ("extract", "roads", "coast", "frame")]) \
            or not stamp.exists() or stamp.read_text() != said:
        citymap(cfg, *args)
        stamp.write_text(said)

    # 2. merge with C02's parts and DataSF's city-wide lists
    t1 = time.time()
    merged = work / "merged.ndjson"
    header = region.merge(m02, cfg, osm, region_dir, merged, stage)
    print(f"merged: {header['counts']['features']} features ({time.time() - t1:.0f} s)")

    # 3. how far the frame is off at the area's far corners (citymap frame, against the ellipsoid)
    fr = geo.Frame(o["lon"], o["lat"])
    far = sorted(bc["ring"], key=lambda q: -sum(v * v for v in fr.xz(*q)))[:3]
    py = config.path("map_python", cfg)
    meas = subprocess.run([str(py), "-m", "citymap", "frame", "--lon0", lon0, "--lat0", lat0, "--",
                           *[f"{q[0]},{q[1]}" for q in far]], check=True, cwd=CITYMAP, capture_output=True, text=True)
    header["frame_error"] = json.loads(meas.stdout)

    # 4. ground heights (USGS 3DEP)
    enriched = work / "enriched.ndjson.gz"
    stats = work / "enrich_stats.json"
    dems = [region_dir / d["file"] for d in bc["sources"]["dem"]]
    citymap(cfg, "enrich", merged, enriched, "--dem", *dems, "--stats", stats, "--lon0", lon0, "--lat0", lat0)
    header["ground"] = json.loads(stats.read_text())
    header["ground_range"] = [0, 400]
    header["labels"] = [{"name": bc["sea"][side], "xz": [round(v, 1) for v in fr.xz(*bc["sea"][f"label_{side}"])]}
                        for side in ("west", "east")]
    region_prov = json.loads((region_dir / "provenance.json").read_text())
    open_prov = json.loads((config.path("data_open", cfg) / "provenance.json").read_text())
    header["sources"] = {"data/region": region_prov["sources"], "data/open": open_prov["sources"]}
    # the commit the map was built from, and whether its code had changes not yet committed
    header["built_from"] = {"commit": git("rev-parse", "HEAD"),
                            "code_changed": bool(git("status", "--porcelain", "--", *CODE))}

    # 5. the map file: the header as its own gzip member, then the features
    mapfile = out / "map2d_bayarea.ndjson.gz"
    with open(mapfile, "wb") as f:
        f.write(gzip.compress((json.dumps({"type": "Header", "header": header}, separators=(",", ":"),
                                          ensure_ascii=False) + "\n").encode()))
        with open(enriched, "rb") as g:
            shutil.copyfileobj(g, f)

    # 6. tiles and the page
    tc = bc["tiles"]
    citymap(cfg, "tiles", mapfile, out / "tiles", "--size0", tc["size0_m"], "--x0", tc["x0"], "--z0", tc["z0"],
            "--levels", ",".join(map(str, tc["levels"])), "--low-props", LOW_PROPS, "--workers", bc["workers"])
    page_tiles.write_page(header, out)
    merged.unlink()
    enriched.unlink()  # the map file holds the same features
    st = header["stage"]
    print(f"stage {st['n']} of {st['of']}: {st['name']}")
    c = header["counts"]
    for k in ("features", "road_km", "by_kind", "by_source", "lanes", "lane_km"):
        print(f"{k}: {c.get(k)}")
    print(f"wrote {mapfile} ({mapfile.stat().st_size / 1e6:.0f} MB), {out / 'tiles'} and {out / 'index.html'} "
          f"in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
