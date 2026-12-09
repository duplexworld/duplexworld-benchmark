# the citymap command line: fetch, extract, enrich, tiles, frame (python -m citymap <command>...)
"""Every path is an argument; citymap knows no machine, project or secret."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _fetch(a):
    from .fetch import download
    extra = json.loads(a.extra) if a.extra else {}
    download(a.url, Path(a.out), Path(a.provenance), a.licence, a.user_agent, **extra)


def _extract(a):
    from .extract import extract
    extract(Path(a.pbf), Path(a.area), Path(a.out), float(a.lon0), float(a.lat0), workers=int(a.workers),
            sea_split_lon=float(a.sea_split_lon) if a.sea_split_lon else None,
            axes=dict(kv.split("=") for kv in a.signed_axes.split(",")) if a.signed_axes else None)


def _enrich(a):
    from .enrich import enrich
    enrich(Path(a.inp), Path(a.out), [Path(p) for p in a.dem], float(a.lon0), float(a.lat0),
           Path(a.stats) if a.stats else None)


def _tiles(a):
    from .tiles import write_tiles
    write_tiles(Path(a.inp), Path(a.out), size0=float(a.size0), x0=float(a.x0), z0=float(a.z0),
                levels=[int(v) for v in a.levels.split(",")], low_props=a.low_props.split(",") if a.low_props else [],
                workers=int(a.workers))


def _frame(a):
    from .frame import measure
    print(json.dumps(measure(float(a.lon0), float(a.lat0), [tuple(map(float, p.split(","))) for p in a.points]),
                     indent=1))


def main(argv=None):
    p = argparse.ArgumentParser(prog="citymap", description="make a city map from OpenStreetMap and open data")
    sub = p.add_subparsers(required=True)

    f = sub.add_parser("fetch", help="download one source file once and record its provenance")
    f.add_argument("url")
    f.add_argument("out")
    f.add_argument("--provenance", required=True)
    f.add_argument("--licence", required=True)
    f.add_argument("--user-agent", default="citymap/0.1 (one-off download)")
    f.add_argument("--extra", help="JSON object of more fields for the provenance entry")
    f.set_defaults(fn=_fetch)

    e = sub.add_parser("extract", help="read an OSM PBF file inside an area into plan-metre layers (NDJSON)")
    e.add_argument("pbf")
    e.add_argument("area", help="GeoJSON polygon (lon, lat) of the area")
    e.add_argument("out", help="folder for the layers")
    e.add_argument("--lon0", required=True)
    e.add_argument("--lat0", required=True)
    e.add_argument("--workers", default="4")
    e.add_argument("--sea-split-lon", help="cut the sea into west and east parts at this longitude")
    e.add_argument("--signed-axes", help="how three-digit routes are signed, e.g. 'I 880=NS,I 580=EW'")
    e.set_defaults(fn=_extract)

    n = sub.add_parser("enrich", help="add ground heights (elevation rasters) to the features of an NDJSON map")
    n.add_argument("inp")
    n.add_argument("out", help="the map again, gzipped")
    n.add_argument("--dem", nargs="+", required=True, help="GeoTIFF elevation files (lon, lat grids)")
    n.add_argument("--stats", help="where to write what was added (JSON)")
    n.add_argument("--lon0", required=True)
    n.add_argument("--lat0", required=True)
    n.set_defaults(fn=_enrich)

    t = sub.add_parser("tiles", help="cut an NDJSON map into a pyramid of square tiles in plan metres")
    t.add_argument("inp")
    t.add_argument("out")
    t.add_argument("--size0", required=True, help="edge of a level-0 tile, metres")
    t.add_argument("--x0", required=True, help="west edge of the tile grid, plan metres")
    t.add_argument("--z0", required=True, help="north edge of the tile grid, plan metres")
    t.add_argument("--levels", required=True, help="levels to write, e.g. 2,3,4,5,6,7,8")
    t.add_argument("--low-props", default="", help="properties kept below the last level (all are kept on it)")
    t.add_argument("--workers", default="4")
    t.set_defaults(fn=_tiles)

    m = sub.add_parser("frame", help="measure the plan frame's error against the ellipsoid at some points")
    m.add_argument("--lon0", required=True)
    m.add_argument("--lat0", required=True)
    m.add_argument("points", nargs="+", help="lon,lat")
    m.set_defaults(fn=_frame)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
