# citymap

**In plain words.** A small kit that turns OpenStreetMap's data file for a region into a driving map: every public
road split at its junctions with its lanes, direction and ground height, the freeways' interchanges, buildings,
water and parks, all in metres on a flat plan, cut into tiles a web page can zoom through. Think of it as the
surveyor's office that redraws the region's road atlas from the open survey, sheet by sheet.

It knows nothing about any one project: every path is an argument, there are no secrets, and it imports nothing
but its own modules and the libraries pinned in `requirements.txt`. No licence has been chosen yet; until one is,
it is not for reuse outside this repository.

## Install

A separate environment, made with [uv](https://docs.astral.sh/uv/):

```bash
uv venv .venv-map --python 3.12
uv pip install --python .venv-map/bin/python -r requirements.txt -e .
uv pip install --python .venv-map/bin/python -r requirements-dev.txt   # tests
```

## Commands

`python -m citymap <command> ...` (or `citymap <command>`):

| command | what it does |
|---|---|
| `fetch URL OUT --provenance P --licence L` | downloads one file once (to a temporary name, renamed when complete) and records its URL, date, licence, size and sha256 in the JSON file P; a file already recorded is not downloaded again |
| `extract PBF AREA OUT --lon0 --lat0` | reads an OSM PBF file inside AREA (a GeoJSON polygon, longitude and latitude) into NDJSON layers in plan metres (below); `--sea-split-lon` cuts the sea in two (where a bay meets the ocean), `--signed-axes "I 880=NS,..."` says how three-digit routes are signed |
| `enrich IN OUT --dem TIF... --lon0 --lat0` | adds ground heights from elevation rasters (USGS 3DEP or any lon, lat GeoTIFF) to roads (a height per vertex; bridges and tunnels straight between their ends), buildings and points; writes OUT gzipped |
| `tiles IN OUT --size0 --x0 --z0 --levels` | cuts an NDJSON map into square tiles in plan metres, simplified per level, for a canvas page |
| `frame --lon0 --lat0 lon,lat ...` | how far the plan frame (and a flat projection, for comparison) is off at some points, against the ellipsoid |

## The plan frame

Plan metres about an origin: x east, z south, y up, true north up at the origin. The projection is PROJ's
transverse Mercator with its central meridian through the origin and scale 1 on it, so distances are true along
that meridian and 44 parts per million long 60 km east or west of it (a 1 km stretch there is 4.4 cm long);
`frame` measures it.

## The layers `extract` writes

| file | what |
|---|---|
| `roads.ndjson` | every public road (not driveways, car park aisles, drive-throughs or private roads), split into edges at junctions; each edge has its class (`road`: freeway, highway, ramp or street; `osm_highway`), name and route number, `one_way`, `lanes`, `lanes_forward`, `lanes_backward` (forward: with the drawn line; a one-way road is drawn in its direction of travel), turn lanes, speed limit, bridge, tunnel, layer, `deck` (upper or lower where two directions are stacked), `heading` (as signed for numbered routes), widths, its end nodes (`from_node`, `to_node`, so the edges are a graph), city and county |
| `interchanges.ndjson` | clusters of freeway ramps (ramps sharing a node, or within 250 m), with the freeways and streets they join |
| `buildings.ndjson` | building outlines with a height (the `height` tag, else levels x 3.5 m, else a default by type: 3 m for garages and sheds, 7 m otherwise; `height_source` says which) |
| `water.ndjson` | the sea (from the coastline, cut to the area), lakes, reservoirs, rivers, salt ponds |
| `parks.ndjson` | parks, gardens, playgrounds and nature reserves, cut to the area |
| `nodes.ndjson` | traffic signals, stop and yield signs, motorway exits, toll booths, place names |
| `places.ndjson` | the city (admin level 8) and county (6) outlines that touch the area |
| `rail.ndjson` | rail, light rail, subway and tram lines (main lines) |
| `meta.json` | counts, what was left out and why, the OSM file's own timestamp |

Every feature is named with its city and county (a consolidated city and county, with no city inside it, is its
own city). The defaults where OSM is silent are in `citymap/roads.py`.

## Tiles

Level n tiles are `size0 / 2^n` metres on a side, from the grid's north-west corner; each is `n/i_j.json.gz`, gzipped
JSON `{"f": [[type, coordinates, properties], ...]}` (type 1 Point, 2 LineString, 3 Polygon, 4 MultiPolygon,
5 MultiLineString). A feature's `_z` property is the first level it is on. Below the last level, lines are simplified
to half a pixel of a 512-pixel tile and only the named properties are kept. `index.json` lists the tiles.

## Tests

```bash
.venv-map/bin/python -m pytest tests -q
```
