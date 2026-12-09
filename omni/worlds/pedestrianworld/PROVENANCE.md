# Provenance: where Pedestrian world came from

**In plain words.** The map and the 3D city of Pedestrian world were first built for an earlier Midtown world of ours and
copied here, the way you would photocopy the map pages out of a guidebook and leave the itineraries behind. The walking
user, the call runtime, the scorer and the tasks were written for this world. This file says what came from where.

**Say it out loud:** "Pedestrian world is a real Midtown map and 3D city from public data, with the walker, the calls and
the tasks written for this benchmark."

## The map and the 3D city

- `web/data/open/`: the frozen open-data downloads (NYC Open Data and OpenStreetMap), cut to the map's box plus a margin. Every
  source, its URL, download date and sha256 is in `web/data/open/sources.json` (and, for the Broadway strip and the lanes,
  `broadway/sources.json` and `lanes/sources.json`). Each kept row is as downloaded.
- `releases/map2d/`: the frozen 2D map, 8th Avenue to 1st Avenue, 41st to 50th Street. Its `manifest.json` names the larger map
  it was cut from (by sha256) and holds the sha256 of every file; `tests/test_map.py` checks them. `web/data/real/map2d/` is the
  copy the 3D build reads (`scripts/build_city3d.py` makes and checks it).
- `web/public/real/`: the built 3D city (tiles, road and walk networks, doors, signs), made by `scripts/build_city3d.py` from the
  release and the ground heights. Rebuilt from the same release it is the same city.
- Ground heights: the USGS 3DEP bare-earth DEM, fetched once by `scripts/fetch_elevation.py` (`web/data/elevation/`, not shipped:
  the built city already holds the heights).
- `src/city3d/`, `web/src/`, `web/public/models/`, `web/assets/`: the 3D build, the browser city and its models (credits in
  `CREDITS.md` and `web/CREDITS.md`).

## Ported code

Code written for this world's call loop, with the design (and a few pure functions) taken from our earlier Midtown world and
from Smart home world. Nothing is imported across worlds.

| file here | taken from | what |
|---|---|---|
| `src/nav/routes.py`, `src/nav/walking.py` | the earlier Midtown world's `src/nav/` | the route search and the walk along the pavement (kink folding, the near-segment heading rule) |
| `src/call/walker_rules.py` | its walker rules | the echo rule, move words, refused-move lines |
| `src/call/cue_moment.py`, `src/call/micstream.py` | its call code | when a cue fires; the steady microphone (off by default) |
| `src/call/void_rules.py`, `src/call/reach_events.py` | its design | which faults make a call VOID; the arrival check after a stop |
| `src/call/tools.py` | its map interface | the assistant's navigation and directions replies, the name search |
| `src/call/transports.py`, `src/call/fake_live.py`, `src/call/spend_log.py` | Smart home world's runtime | the Live session over the harness wire, the offline Live socket, the spend log |
| `src/hud/glass.py` | Smart home world's `worlds/homeworld/src/sim/glasses.py` | the frosted glass and the notification card, so both worlds' cards look alike |
| `src/tasks_ped.py` | Smart home world's task format | the field names, cue types and codes, rubric names and card limits (the code is new) |

## The walk map

`web/walkmap/` borrows its look and its way of working from the walk map on the DuplexWorld site (`https://duplexworld.github.io/`),
the team's own published demo code. `web/walkmap/tools/*.py` are new: they read the release, the built index, `config/places.yaml`,
the task files and the oracle (`scripts/oracle_route.py`), and a call's record.
