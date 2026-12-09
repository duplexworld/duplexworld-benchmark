# Setting up the driving world (worlds/drivingworld)

**In plain words.** The driving world is a 3D copy of downtown San Francisco, the Bay Bridge and downtown Oakland in
which a simulated driver (an LLM) drives a car and talks to the assistant under test (Gemini Live or GPT Live through
the local bridge) on a live voice call. The assistant sees the dashcam and the car's screen; the driver sees the road.
Tasks are three spoken requests (stages, proved by the car's state) with three cues (seen or heard) the assistant must
notice or ignore. This guide builds the city once, runs one free check, then one paid call.

One line to say out loud: build the city once, check a task for free, then run it live with the opt-in.

Every command runs from `worlds/drivingworld` unless a step says otherwise. Servers bind `127.0.0.1` only. The
repository's `SETUP.md` (sections 1 to 3, 6, 7) covers the machine, the harness Python environment (`var/envs/tau2av`)
and the keys; this file adds what the driving world needs.

## 1. What is in the package, and what is not

| in git | not in git (built or fetched here) |
|---|---|
| `src/` (the runtime, the car's scoring, the audit), `web/src` (the 3D city page), `scripts/`, `config/` (the tasks: `config/scenarios/dr-*.yaml` the 45 tasks, listed in `../../tasks/in_car.txt`; `config/world.yaml`; `config/go_ahead.yaml`), `prompts/`, `tests/`, `docs/` | the open map data (`data/open`, fetched: DataSF, OpenStreetMap, USGS), the frozen map release (`releases/`), the built city page and its tiles (`experiments/world/city3d`), the 3D models and audio (`web/public/models`, `web/assets/sounds`: shipped here; rebuild with `web/blender` and `scripts/speak.py`), every call's record (`experiments/`) |

## 2. Python and node

```bash
PY="env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s"     # the harness env from the repository's SETUP.md, section 3
uv venv .venv-map --python 3.12 && uv pip install --python .venv-map/bin/python -r tools/citymap/requirements.txt   # the map build
cd web && npm ci && npx playwright install chromium && cd ..    # the city page and the headless browser the calls draw in
```

A GPU is used for drawing when present (`CALIFORNIAWORLD_RENDER=gpu`); software WebGL works but is slow. On one GPU
run at most two calls at a time (section 6).

## 3. Build the city

```bash
.venv-map/bin/python scripts/fetch_open_data.py      # once, network: the open map sources (licences in docs/adr)
.venv-map/bin/python scripts/fetch_region.py         # once, network: the wider region and the USGS heights
.venv-map/bin/python scripts/build_city3d.py         # the 3D city, roads, signs, walk and road networks (about 35 min)
.venv-map/bin/python scripts/build_city3d.py --page-only   # the page bundle only, after a change under web/src
```

The page lands in `experiments/world/city3d` (`config/world.yaml` `paths.city3d_page`, override
`CALIFORNIAWORLD_CITY3D_PAGE`). Each task runs on a chunk cut from it (`src/chunk`, cached under `experiments/chunks`).
View it: `cd web && node tools/serve.mjs 5331` then open `http://127.0.0.1:5331/` through a port forward.

## 4. Check a task for free (no billed call)

```bash
$PY scripts/check_task.py dr-e01 --quick                        # parts A and B: the file is well formed and solvable
$PY scripts/check_task.py dr-e01 --gate --run --name gate1      # a scripted Level 2 drive: every stage reached, every cue fired
$PY scripts/run_drive.py dr-e01 --name probe1                   # the live path offline: a fake Live wire, the scripted driver
$PY scripts/audit_call.py experiments/scenarios/dr-e01/video/gate1_l2_events/record    # the flags, and whose side a fail is on
```

Set for every drive: `CALIFORNIAWORLD_UPGRADES=all CALIFORNIAWORLD_RENDER=gpu DUPLEX_BLOB_BACKUP=0
CALIFORNIAWORLD_AUTO_PAGES=0`, and a page port range per concurrent drive (`CALIFORNIAWORLD_SIDECAR_PORTS=5500-5503
CALIFORNIAWORLD_PILOT_PORTS=5504-5507`). Records are never overwritten: a new `--name` for every run.

Tests: `$PY -m pytest tests -q` (several suites skip without the built city), and `cd web && npm run typecheck && npm run test:seam2`.

## 5. Run a task live (billed)

1. Keys: the harness env file (Gemini, Azure for the driver model and the judge, ElevenLabs for the driver's voice); for
 GPT Live start the driving bridge from the bridge repository (`live_bridge`, port 8790, `forward_text=on`) and check
 `curl -s 127.0.0.1:8790/healthz`.
2. Set the opt-in `CALIFORNIAWORLD_LIVE_GO_AHEAD=1`. `config/go_ahead.yaml` is optional (empty, no cap); add entries only to cap a batch.
3. Commit, then lock the harness: `$PY scripts/harness_lock.py lock --who "<name>"` prints
 `export CALIFORNIAWORLD_HARNESS_LOCK=<fingerprint>`; a call on any other code refuses to start.
4. One call:

```bash
CALIFORNIAWORLD_LIVE_GO_AHEAD=1 DWO_NL_JUDGE=live DUPLEX_BLOB_BACKUP=0 CALIFORNIAWORLD_AUTO_PAGES=0 \
CALIFORNIAWORLD_UPGRADES=all CALIFORNIAWORLD_RENDER=gpu CALIFORNIAWORLD_SIDECAR_PORTS=5500-5503 CALIFORNIAWORLD_PILOT_PORTS=5504-5507 \
$PY scripts/run_drive.py dr-e01 --live --name gemini_dr-e01_1                      # Gemini Live (the default model)
CALIFORNIAWORLD_ASSISTANT_MODEL=gpt-live-1-azastra-medium ... --name gptlive_dr-e01_1   # GPT Live through the bridge
```

5. After the call: `$PY scripts/audit_call.py <record> --tsv` writes the verdict, the flags and whose side a fail is on
 into `experiments/results/results.tsv`; `$PY scripts/tally.py` gives Pass@k and Pass^k per task and level.

## 6. The whole set on one model

`LOCK=<fingerprint> scripts/run_set.sh gpt|gemini <run number>` runs the 45 tasks of `../../tasks/in_car.txt` once each on one
model, one call at a time, and audits each call (a call already recorded under the same name is skipped, so a stopped set
restarts). Run the two lanes side by side and nothing else on the GPU: a third page starts to starve the world of draw time.
Each call's page draws only when a picture is asked (`?draw=pictures`), so two lanes share under 10 percent of one GPU.

## 7. Reading a result

The audit's side is a question for a person, not a verdict: `VOID`, `WORLD_LAG`, `FRAME_GAP`, `NAV_BUTTON`,
`STAGE_ON_WORDS`, `NO_ROUTE`, `UNFOUND`, `DRIVER_ROLE`, `DRIVER_RAISED_CUE` and `RULE_ONLY` mean our side spoiled the
call (rerun it after the fix); `SILENT`, `LOOP`, `REFUSED`, `TIME_CAP`, `UNFOUND_MODEL` describe the model's call. A
pass is every stage held by the car's state; the cues are scored beside it (`cues_yes` of `cues`), and a missed useful
cue is a model failure to report even on a pass. Rules of the tasks: `docs/LEVELS.md`.
