# The region's sources: the Geofabrik Northern California extract and USGS 3DEP, kept on this disk

C03 grows the map to the Bay Area round the bay, about 2,660 km2. For the region it uses two
sources besides DataSF (PDDL, as in `0001-map-data-licences.md`): OpenStreetMap through the Geofabrik Northern
California extract, and the USGS 3D Elevation Program (3DEP) for ground heights.

## Decision

- **OpenStreetMap, from the Geofabrik Northern California extract** (`download.geofabrik.de`,
 `norcal-<date>.osm.pbf`), ODbL 1.0, downloaded once with its date and Geofabrik's published md5. Overpass, which
 C01 and C02 used for small areas, cannot serve every road, building and park of the region politely: the public
 servers ask for small queries, and the region would take thousands of them. One extract file, read offline, is
 the way OSM asks bulk users to work.
- **USGS 3DEP 1/3 arc-second DEM** (about 10 m), the tiles that cover the area, public domain (a U.S. Government
 work; USGS asks for a credit). It is the national elevation dataset, and public domain, so it adds nothing to
 the licence terms the map already carries.
- **Big data stays local**. The downloads and work files live in `data/region/` on this disk
 (`.gitignore`), never in git and never uploaded anywhere. Git keeps only `data/region/provenance.json` (each
 file's URL, date, licence, size and sha256), so the same files can be fetched again exactly.

## Considered Options

- **Overpass for the whole region.** Rejected: too many queries for a shared public server, and no single
 timestamp for the data.
- **Another city's or county's open data for roads or buildings.** Not used in C03: OSM was complete for them, and
 each portal's licence would need checking first, as `0002-oakland-map-data.md` did for Oakland.
- **Uploading the downloads to shared storage.** Rejected for now: the provenance file is enough to fetch them
 again, and nothing big leaves this disk without the say.

## Consequences

- The network paths are `scripts/fetch_open_data.py` (into `data/open/`) and `scripts/fetch_region.py` (into
 `data/region/`, the extract and the DEM tiles through `citymap fetch`); the build and the tests are offline.
- There are two provenance files, `data/open/provenance.json` and `data/region/provenance.json`; a frozen release
 (`0003-2d-maps-frozen-then-3d.md`) copies both.
- Credit on the page: "OpenStreetMap contributors", "DataSF", "U.S. Geological Survey". ODbL's share-alike of
 `0001` applies to the map database as a whole.
- On a machine without `data/region/`, the region map cannot be built until `scripts/fetch_region.py` has run
 (about 1.6 GB).
