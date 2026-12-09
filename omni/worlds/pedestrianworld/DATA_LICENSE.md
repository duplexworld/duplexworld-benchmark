# Pedestrian world: map data license

The map and city data of the Pedestrian world are derived from OpenStreetMap and are **not** covered by the MIT license
of this repository. They are made available under the
[Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/).

**Contains information from OpenStreetMap, © OpenStreetMap contributors, made available under the ODbL.**
See [openstreetmap.org/copyright](https://www.openstreetmap.org/copyright).

These paths hold OpenStreetMap-derived databases or works produced from them:

| Path | What it is |
|---|---|
| `web/public/real/` | the built 3D city of Midtown Manhattan (buildings, streets, sidewalks) |
| `web/data/open/` | the OpenStreetMap and open-data snapshots the city is built from |
| `web/data/real/` | the processed city layers |
| `releases/map2d/midtown.geojson` | the 2D map of the walking area |
| `config/scenarios/maps/` | the route maps drawn for each of the 45 tasks |

The city also uses NYC Open Data (published by the City of New York without restriction) and USGS 3DEP elevation
(public domain). Every source, its download date and its sha256 are listed in [`web/data/open/sources.json`](web/data/open/sources.json) (and its two sibling files), and every credit in [`CREDITS.md`](CREDITS.md).

If you share a modified version of these databases, ODbL requires you to share it under the ODbL as well.
