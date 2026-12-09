# Oakland's map data: OpenStreetMap, after checking the city's and the county's open data

C02 carries the map across the Bay Bridge to downtown Oakland. The rule for Oakland was to use the
City of Oakland's or Alameda County's open data only where its licence clearly allows our use (build maps, render
them, test AI models on them), recording the licence relied on, and OpenStreetMap otherwise. Checked; what
the portal states for each dataset is saved in `data/open/oakland_open_data_checked.json`.

## What was found

- **City of Oakland, Oakland Street Trees** (`4jcx-enxf`): "Creative Commons 1.0 Universal (Public Domain
 Dedication)", CC0, which allows our use. Not usable: 38,598 of its 38,613 rows sit on one point
 (37.80506 N, 122.27302 W), told apart by street address only.
- **City of Oakland, Traffic Signals** (`wm75-yhqe`): CC0 too. Not usable: street names only, no positions.
- **City of Oakland, BuildingFootprints** (`iqfp-6kz5`): no licence stated. Not used.
- **Alameda County** (data.acgov.org): no building, street or tree layer found (a search returned address points).

## Decision

Oakland is all OpenStreetMap (ODbL 1.0, accepted for this world in `0001-map-data-licences.md`): buildings and their
heights where tagged, streets and lanes, freeways and the bridge, trees, furniture, signals and stop signs. San
Francisco and the islands keep DataSF as in C01.

## Consequences

- Oakland's buildings have heights only where OSM has them (about one in five); the rest take a default by building
 type, and the map says which (`height_source`).
- If Oakland publishes its footprints under an open licence, they can replace OSM's for Oakland in a later ticket.
- The ODbL credit and share-alike of `0001` apply to the Oakland part as to the rest.
