# Map data: DataSF and OpenStreetMap, never Google or Apple

Copied from NYC World's decision (`worlds/nycworld/docs/adr/0001-map-data-licences.md`, the maintainers,) and
adapted for San Francisco.

The 2D map of downtown San Francisco is built from the city's own open data on DataSF, which is public domain in
effect (Open Data Commons PDDL 1.0, checked on each dataset used,), with OpenStreetMap (ODbL 1.0) filling
the gaps (lanes, building parts, colour tags, parks, crossings, cable-car lines). Our asset rule said CC0 or CC-BY
only; it is our own rule, so the widened it for map data . What decides a source is whether its owner's
licence allows what we do with it: build maps, render them, and test AI models on them.

## Considered Options

- **Google Maps or Apple Maps.** Rejected: their terms forbid tracing building outlines, caching or extracting map
 data, and using it to train, test or validate AI models (Google Maps Platform Terms 3.2.3; Apple Maps terms 1.3).
 They stay a check by eye. Street View is never a source, not even for colour.
- **Ready-made 3D cities and driving maps.** None was free and legal for this use (checked; see README).

## Consequences

- Credit the sources on any page that shows the map ("DataSF", "OpenStreetMap contributors").
- ODbL is share-alike: if a map database built with OSM data is ever shared outside the team, it must be shared under
 ODbL too. Pictures and videos of the city are not affected beyond the credit.
- Each saved source keeps its URL, date, licence and sha256 in `data/open/provenance.json`.
- C03 added the region's sources (the Geofabrik extract, USGS 3DEP) and a second provenance file,
 `data/region/provenance.json`: `0004-region-sources.md`.
