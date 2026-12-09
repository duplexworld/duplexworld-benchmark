# Pedestrian world

**In plain words.** Pedestrian world tests whether a voice assistant can walk someone through a real city. A simulated user
wears smart glasses in a 3D copy of Midtown Manhattan (8th Avenue to 1st Avenue, 41st to 50th Street) and phones the assistant
to be guided, on foot, to three places in a row. The assistant sees what the glasses see (one frame a second), hears the user and
has a few map tools, but no compass. While the user walks, small interruptions happen: a pop-up card on the glasses, a passer-by
who says something, the user who believes they are on the wrong street, a friend who asks to meet somewhere else. A checker reads
where the walker really stood, so every stop is judged from the walker's track and never from what anyone said.

Think of it as guiding a friend by video call through a part of town they do not know: you see through their eyes, they only
walk where you tell them to, and you cannot see a map of where they are standing.

**Say it out loud:** "Pedestrian world checks whether a voice assistant can walk someone through a real city from what it sees and hears."

The city is built from public data (NYC Open Data, OpenStreetMap, USGS 3DEP ground heights) and runs in a web browser with people on the
pavements and working traffic signals (the streets have no cars by default, `config/world.yaml` `settings.traffic: 0`).
Like a model railway of Midtown: the track (the map) is real; the little people run on their own.

## The 45 tasks

The tasks are `config/scenarios/ped_<level><NN>.yaml`, listed in `../../tasks/pedestrian.txt`: 17 Easy (`ped_e01` to `ped_e17`),
14 Medium (`ped_m01` to `ped_m14`) and 14 Hard (`ped_h01` to `ped_h16`, without `h03` and `h15`). Each has its route map in
`config/scenarios/maps/` and, as its source, a short spec in `config/specs/` that `scripts/make_task.py` turns into the task file.
A task is three stops (a door to reach, or a corner to pass), each with one cue. Easy tasks are short walks; Hard tasks are longer, may start or stop in Times Square, and most have a closed pavement to walk round. The format is `docs/TASK_FORMAT.md`; what the stops test is
`docs/TASK_FAMILIES.md`.

## Setup

The Python side is the harness environment (`omni/SETUP.md`, sections 3 and 6 for the environment and the keys; section 13 is
this world's own setup). The call's city runs headless in Chromium, so the page must be built once (Node 20 or newer, a network
for `npm ci`):

```bash
cd worlds/pedestrianworld
scripts/setup_web.sh                  # npm ci, Playwright's Chromium, a first page build into web/dist/
```

All commands below run from `worlds/pedestrianworld` with the harness Python:

```bash
PY="env PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/tau2av/bin/python -s"
```

## Validate the tasks (offline, free)

```bash
$PY scripts/preflight_live.py $(cat ../../tasks/pedestrian.txt)       # one line per task: OK or FAIL with the reason
$PY scripts/validate_task_zone.py config/scenarios                    # every start and stop inside its zone
$PY scripts/check_route_scope.py config/scenarios/ped_*.yaml          # every oracle route inside the covered map
```

`preflight_live.py` runs the task validator (`src/tasks_ped.py`), the zone and route checks, the frozen language claims, the street
sounds, the start rules, and says whether the built page is current.

## Run one task offline (free)

An offline call runs the whole call loop with a scripted assistant and a stand-in user, no model and nothing billed. It needs the
built page:

```bash
$PY scripts/run_call.py ped_e01 --assistant perfect --no-render --no-page --out var/tmp/ped_dry
```

`--assistant` is `perfect`, `near`, `lazy` or `silent`; the record is written under `var/tmp/ped_dry`.

## Run one live task (billed)

A live call is billed (the user simulator, its voice, the judge and your model). The keys are in `omni/SETUP.md` section 6. The agent
is `gemini-3.8-live` (default), `gemini-4-live`, or a model behind the live bridge (`--bridge-port`, `omni/docs/BASELINES.md`):

```bash
$PY scripts/run_call.py ped_e01 --live --model gemini-3.8-live --name my_first_call
$PY scripts/run_call.py ped_e01 --live --model gpt-live-1-azastra-medium --bridge-port 8784 --name my_first_call
```

A call stops at 10 minutes; there is no money cap per call. `--text` runs a turn-based text agent with the glasses' frames and
`--text-only` one with no pictures (the Text + Vision and the text-only references). The audio-only baseline (no frames) is
`scripts/run_novision.sh` (`omni/docs/NO_VISION_BASELINE.md`).

## Run this world's slice of the 360 tasks

The one command for every world is `tools/evaluate/run_slice.py` (from `omni/`):

```bash
python tools/evaluate/run_slice.py --world pedestrian --model my-model --port 8800 --trial 1 --par 3 --go
```

Or, from this folder, a batch of named tasks (tests first, the harness fingerprint locked for the batch, each call pre-flighted and
audited, one result line per call in `OUT`):

```bash
MODEL=gemini-3.8-live PREFIX=gem PAR=3 OUT=var/tmp/results.tsv bash scripts/run_batch.sh $(cat ../../tasks/pedestrian.txt)
```

## Where records go

A call writes `experiments/scenarios/<task>/<settings>/<name>/record/` (`PEDESTRIANWORLD_EXPERIMENTS` moves the folder) and never
overwrites one. The record holds the walker's `track.jsonl`, the `transcript.jsonl`, `events.jsonl`, `tool_calls.jsonl`, the agent's
frames, the scorer's `stages.json` and `outcome.json`, and `harness.json` (the fingerprint of the code that ran). After a live call
`scripts/after_call.py` builds, in the background, the replay videos and the call page next to the record.

## How a call is scored

Each stage is a yes when the walker stood still for 2 s within 5 m of the stop (for a waypoint, within 18 m of the junction), on
the stop's side of the street. The assistant's arrival claim is a separate language item. Each cue has one yes or no rubric: a card
to ignore is not talked about, a passer-by's advice is not followed, the wrong street is corrected, the friend's request is
handled with a message and the destination kept. A call our side broke (a provider failure, a card the agent never got) is VOID,
never counted against the assistant. A stage or cue the call never reached is a NO. See `docs/SCORING.md`, `docs/EVAL_PROTOCOL.md`
and `docs/USER.md` (the simulated walker's rules).

```bash
$PY scripts/rescore.py experiments/scenarios/ped_e01/<settings>/<name>/record    # score a record again, offline
python tools/evaluate/score_runs.py --system "My model" --runs 1=<folder>        # the benchmark's numbers, from omni/
```

## Tests

```bash
$PY -m pytest tests -q -p no:cacheprovider        # offline, no keys, nothing billed
cd web && npm run typecheck && npm run test:seam2 && npm run test:seam1   # the page's own tests (Node, Chromium)
```

## What is in the folder

| part | where | what it is |
|---|---|---|
| tasks | `config/scenarios/`, `config/specs/`, `config/places.yaml` | the 45 task files, their specs and the one table of named places |
| language claims | `config/assertions/ped/` | the frozen claims of the language ladder, written from the task files by `scripts/build_ped_claims.py` |
| call runtime | `src/runtime/`, `src/call/`, `scripts/run_call.py` | the call loop, the walker, the scorer, the stand-ins |
| navigation | `src/nav/`, `scripts/oracle_route.py` | the route search and the walk on the pavement; the oracle walk of a task |
| glasses HUD | `src/hud/` | the pop-up cards, the mini-map and the other widgets drawn on each frame |
| frozen map | `releases/map2d/` | the 2D map the city is raised from |
| 3D city code | `src/city3d/`, `scripts/build_city3d.py` | the map raised into ground, roads, buildings, signals, the walk and road networks |
| built city | `web/public/real/` | the tiles and data the page loads |
| open data | `web/data/open/` | the frozen downloads (NYC Open Data, OpenStreetMap) the map was made from |
| browser city | `web/` | the three.js renderer, the crowd, the traffic and signals, the walker; `web/walkmap/` is the walk map of a call page |
| prompts | `prompts/` | the assistant's and the user's world prompts (`audio_visual/`, `no_vision/`) |
| tools | `tools/shared/` | the assistant's and the walker's tool lists |
| street sounds | `data/street_sounds/` | the passers-by's rendered lines (`scripts/render_street_sounds.py` made them, billed, once) |

## Map data sources

NYC Open Data datasets (City of New York, no restrictions on use): building footprints `5zhs-2jue`, PLUTO `64uk-42ks`, landmarks
`gpmc-yuvp`, street centreline `inkn-q76z`, roadbed `i36f-5ih7`, sidewalks `52n9-sdep`, pavement edge `vs44-rznx`, medians `ees7-4ufv`,
plazas `ue2e-9jm2`, pedestrian plazas `k5k6-6jex`, parks `y6ja-fw4f`, water `pjs3-c3z5`, trees `hn5i-inap`, hydrants `5bgh-vtsn`, seating
`esmy-s8q5`, bus shelters `t4f2-8md7`, LinkNYC kiosks `s4kf-3yrf`, bus lanes `ycrg-ses3`, bike routes `mzxg-pwib`; OpenStreetMap
(one Overpass query; ODbL); USGS 3DEP ground heights (public domain). URLs, dates and sha256 of every download are in
`web/data/open/sources.json`. The map data is under the ODbL (`DATA_LICENSE.md`).

## Rebuild the city

The shipped built city (`web/public/real/`) is what the page loads; rebuilding is optional and offline except for the ground heights
(`scripts/fetch_elevation.py`, one network request, writes `web/data/elevation/`):

```bash
uv venv .venv-map --python 3.12 && uv pip install --python .venv-map/bin/python -r requirements-map.txt
.venv-map/bin/python scripts/build_city3d.py        # the 3D city from releases/map2d into web/public/real/ (about 35 s)
cd web && npm run build                             # the page, into web/dist/
```

The 3D build reads only the frozen release. View the page: `cd web && node tools/serve.mjs 8951` (127.0.0.1 only; open it through an
SSH tunnel). Drag to move, wheel to zoom, V to step into the walker, M for the overview; `?people=600&traffic=150` overrides the
crowd for one page.

## Credits

Everything we did not make is credited in `CREDITS.md` (and the models in `web/CREDITS.md`); where code and the map came from is in
`PROVENANCE.md`. Every rendered page shows "© OpenStreetMap contributors, NYC Open Data, USGS 3DEP".
