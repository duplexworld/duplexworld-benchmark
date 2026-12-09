# In-car assistance world

**In plain words.** A simulated driver (an LLM) drives a real-looking car through downtown San Francisco, the Bay Bridge
and downtown Oakland, and talks to the assistant under test on a live voice call. The map is built from the cities'
open data (streets, lanes, signs, buildings, traffic), so the roads are the real roads. The driver asks for three things
in turn: where to go, a car control, a place to park. Along the way three cues come: something seen (a sign, a closed
lane, a screen notice) or heard (a radio advert, a voice from outside) that the assistant must notice and mention, or
rightly ignore. The assistant has tools for the car (climate, lights, navigation, parking, messages) and, at Level 2, sees the
dashcam and the car's screen. A checker reads the car's own record, never what a model said it did: each stage is held or
not, each cue is handled or not.

Think of it as a passenger seat in a driving-test car: the learner drives, you read the road signs aloud and work the
dashboard, and the examiner scores only what the car actually did.

**One line to say out loud:** In-car assistance world checks whether a voice assistant can guide a driver through real
streets and work the car, from what it sees and hears, while the road keeps happening.

The 45 tasks (13 Easy, 17 Medium, 15 Hard; ids `dr-e01` to `dr-h16` in `../../tasks/in_car.txt`) are
`config/scenarios/dr-*.yaml`. How the levels are set is `docs/LEVELS.md`. Two call levels exist: Level 1 is a voice call (the
assistant hears and has its tools, sees nothing); Level 2 is audio-visual (it also sees the dashcam and the car's screen).
Each task says which levels it runs at; all 45 run at Level 2.

## Setup

Follow [SETUP.md](SETUP.md) (this folder), which points to the package's `SETUP.md` for the machine, the Python environment
and the keys. In short: build the open-data map and the 3D city once (about 35 minutes), install the page's node packages. The 3D models
and audio ship in this folder (`web/public/models`, `web/public/audio`, `web/assets/sounds`). Every command below runs from
`worlds/drivingworld`, with `PY="env PYTHONNOUSERSITE=1 ../../var/envs/tau2av/bin/python -s"`. Servers bind 127.0.0.1 only.

## Validate the tasks offline (free)

```bash
$PY scripts/check_task.py dr-e01 --quick             # one task: well formed, prompts compose, solvable on its map chunk
$PY scripts/check_task.py --all --quick              # every task in config/scenarios
$PY -m pytest tests -q -p no:cacheprovider           # the offline tests
```

## Run one task offline (free)

A scripted driver and a scripted assistant drive the task on the built city, in a headless browser. Nothing is billed.

```bash
$PY scripts/run_drive.py dr-e01 --name probe1                    # Level 2 (the default), records to experiments/
$PY scripts/check_task.py dr-e01 --gate --run --name gate1       # the free gate: a scripted drive, every stage reached, every cue fired
$PY scripts/run_drive.py dr-e01 --replay experiments/scenarios/dr-e01/video/probe1/record --name replay1   # same pictures, byte for byte
```

Or through the harness: `cd ../../harness && duplexworld run --world drivingworld --scenario dr-e01 --save-to my_call`.

## The driver

The driver is the same simulated user as in the other four worlds (`omni/README.md`, "The simulated user"): GPT-6 Luna at effort none
(GPT-5.6 Luna as fallback), ElevenLabs `eleven_v4_turbo` in the trial's persona (`DWO_USER_PERSONA`), and it replies 0.4 s after the assistant
goes quiet, never sooner than 2.0 s after its own last line. It also listens while the assistant talks (`src/cardrive/duplex_user.py`, the
shared `tau2.user.listening` layer, `duplex` in `config/world.yaml`): backchannels, a thinking sound while a reply is being written, a cut-in
when the assistant got something wrong (decided by the VAP ears only, `Wait, hang on.` first), and it stops when talked over. The VAP
sidecar (`127.0.0.1:8890`, `omni/SETUP.md` section 7) must be up for a live call; an offline call uses a stub. Set `duplex.enabled: false` to get
a driver that speaks only in its own turns.

## Run one task live (billed)

A live call needs keys (Gemini or the GPT Live bridge for the assistant, Azure for the driver, ElevenLabs for its voice) and the
opt-in `CALIFORNIAWORLD_LIVE_GO_AHEAD=1`, which says you accept the spend. `config/go_ahead.yaml` is optional: it ships empty
(no cap); add entries to cap a batch (the file explains the format). Lock the harness code first so a batch never mixes versions:

```bash
$PY scripts/harness_lock.py lock --who "<name>"      # prints export CALIFORNIAWORLD_HARNESS_LOCK=<fingerprint>
CALIFORNIAWORLD_LIVE_GO_AHEAD=1 CALIFORNIAWORLD_UPGRADES=all CALIFORNIAWORLD_RENDER=gpu \
$PY scripts/run_drive.py dr-e01 --live --name gemini_dr-e01_1                                   # Gemini Live (the default)
CALIFORNIAWORLD_ASSISTANT_MODEL=gpt-live-1-azastra-medium ... $PY scripts/run_drive.py dr-e01 --live --name gptlive_dr-e01_1   # GPT Live through the bridge
CALIFORNIAWORLD_ASSISTANT_MODEL=gemini-4-live ... $PY scripts/run_drive.py dr-e01 --live --name gemini4_dr-e01_1           # Gemini 4 Live (thinking HIGH, NON_BLOCKING tools)
```

Level 1 is `--voice` (through the harness: `--set audio_visual=false`). `--no-vision` runs the no-vision baseline (Level 2 with the picture withheld). The text baselines (`CALIFORNIAWORLD_ASSISTANT_MODEL` set to a text
model, see `docs/TEXT_MODE.md`) run the same task without audio.

## Run the 45 tasks

```bash
LOCK=<fingerprint> scripts/run_set.sh gemini 1       # all 45 tasks on Gemini Live, one call at a time, each audited
LOCK=<fingerprint> scripts/run_set.sh gpt 1          # the same through the GPT Live bridge
```

A call already recorded under its name is skipped, so a stopped set restarts. A subset: pass a list file as the third argument.

## Where records go, and how a run is scored

A call writes `experiments/scenarios/<task>/<video or voice>/<name>/record/`: `record.jsonl` (one line a turn), the pictures,
`outcome.json` (the scoring), `task.json` (the drive as run), `harness.json` (the code fingerprint), `prompts/` (exactly what was
sent). The drive is scored from the car's record: arrival, collisions, red lights, the limit, then the task's three stages
(each held by the car's state or an action, never by words) and its cues (the assistant's words and tool calls). A cue not reached
is a no; a call our side spoiled is VOID and is rerun. Then:

```bash
$PY scripts/audit_call.py experiments/scenarios/dr-e01/video/<name>/record --tsv   # the flags and whose side a fail is on, into experiments/results/results.tsv
$PY scripts/tally.py                                                               # Pass@k and Pass^k per task and level, stage and cue rates
```

## Where things are

| path | what |
|---|---|
| `config/world.yaml`, `config/scenarios/` | the world's settings and the 45 tasks |
| `prompts/`, `tools/shared/` | the world's prompts and the assistant's and the driver's tools |
| `src/runtime/run.py` | the entry the harness calls |
| `src/cardrive/` | the turn loop, the scripted and live brains, the staged tasks and cues, the scoring |
| `src/city3d/`, `src/chunk/`, `src/californiaworld/` | the 3D city build, the map chunk each task runs on, the map and config code |
| `web/` | the 3D city and car page the drive runs in |
| `docs/` | how a call is connected (`connection.md`), the levels, the text mode, the map-data decisions and research |
| `CREDITS.md` | the data, models and tools this world stands on, with their licences |
