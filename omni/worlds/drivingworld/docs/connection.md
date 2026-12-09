# How a call reaches California World: the connection, file by file

**In plain words.** Think of the harness as a theatre and California World as one play. The theatre owns the stage
crew, the lights and the recording: it is the same for every play. The play brings its own script for each actor
(what the assistant is told, what the driver is told), its props (the tools) and its scenes (the scenarios). When you
say `duplexworld run --world drivingworld`, the theatre reads our script, hands each actor their lines, raises the
curtain on our city, and records the performance so it can be played back exactly.

**Say it out loud:** "The harness builds every prompt from three layers, hands the assistant our tools, runs the
drive in our 3D San Francisco, and records it so it replays byte for byte."

## A call, from the command to the record

```bash
cd ../../harness
duplexworld run --world drivingworld --scenario dr-e01 --save-to my_call              # Level 2, offline
duplexworld run --world drivingworld --scenario dr-e01 --set audio_visual=false --save-to my_call   # Level 1
```

1. **The harness finds the world** by name next to it (`../worlds/drivingworld`), reads `config/world.yaml`
 (its name, its entry `runtime.run:run`, its settings) and applies each `--set`.
2. **It imports our `src/` as the package `californiaworld`** and calls our entry with the scenario, the settings,
 `live` and the name.
3. **Our entry works out the level.** Both levels are a voice call with the car's 2D navigation map. Level 1 is the
 harness's voice mode: the assistant hears the driver and has its tools, and sees nothing. Level 2 is its
 audio_visual mode: the assistant also sees the dashcam's picture and the car's screen, two pictures a turn.
4. **It reads the scenario file**, `config/scenarios/<id>.yaml`: the drive's data (where the car starts, the
 weather, the destination, the scripted driver's lines), which levels it runs at, the driver's values for both
 modes, and how the drive is judged.
5. **It asks the harness to compose the prompts**, in three layers, each looked up in the mode's folder:
 - the harness's own: `harness/prompts/<mode>/agent/system_prompt.md` (with a `{world_policy}` slot) and
 `harness/prompts/<mode>/user/system_prompt.md` (with a `<scenario>` block);
 - the world's: `prompts/<mode>/world/agent/world_policy.md` (what the assistant is and does in the car) and
 `prompts/<mode>/world/user/world_guidelines.md` (what the driver is and does, with six `{{blanks}}`);
 - the scenario's: `user_prompt.<mode>` in the scenario file, one value for each blank (the role, the goal, five
 facts, the notes, three perceptual additions, when to stop).
6. **It asks the harness for the tools**, `tools/shared/agent/tools.json` (the assistant's) and
 `tools/shared/user/tools.json` (the driver's commands), the very tools the page implements
 (`web/src/car/tools.js`, `web/src/car/drive.js`; a test checks the two agree).
7. **It writes the record's folder**, `experiments/scenarios/<id>/<voice or video>/<name>/record/`, and first into it
 `prompts/`: both system prompts, both tool lists, and a manifest of every file they came from with its sha256 and
 the level.
8. **It picks the brains.** Offline (the default, nothing billed): a scripted driver and a scripted assistant. Live
 (`--live`, billed, refused without the opt-in `CALIFORNIAWORLD_LIVE_GO_AHEAD=1`): Luna drives and Gemini assists, each given exactly the
 prompts and tools of step 7. A replay: the moves of an earlier record.
9. **It starts the city** (the page in a headless browser, `web/tools/sidecar.mjs`), places the car, sets the
 weather, the closures and the messages that will arrive.
10. **The turn loop runs.** Each turn the assistant gets the driver's last words, the car's state and, at Level 2,
 the dashcam's picture and the car's screen; it may call its tools, which run on the page; then the driver gets
 the assistant's words, the windscreen's picture and a line saying where it is, and gives one command and says
 something; then the world moves on. Offline the world moves a fixed 2 s a turn. On a live call it runs on the
 wall clock: the car and the traffic step 0.25 s at a time to keep up, also while a model is thinking (the car
 drives on, on its last command), and every operation is logged with its tick (`ops.jsonl`).
11. **Each turn is a line of `record.jsonl`**: both sides' words, the tools and commands with their replies, the car,
 the navigation, what happened on the road, and the sha256 of every picture.
12. **The drive is scored from the record**, never from what a model said it did: arrival, collisions, red lights,
 the limit, the scenario's own checks, its three stages and three rubrics, and the four call measures (the
 routes offered and the pick taken; each turn announced before its junction, with the metres and seconds before
 it; coping when talked over; the silence after each question). They go into `outcome.json`.
13. **A replay** (`scripts/run_drive.py <id> --replay <record>`) gives the record's own moves and must give the same
 pictures, byte for byte; a live call's world is walked again from its `ops.jsonl`. `scripts/make_demo.py
 <record>` builds the call's demo page beside it, `page/index.html`.

## The prompts a call sends

`scripts/compose_prompts.py --scenario dr-e01` writes the prompts and tools exactly as the harness composes them, for both
levels, to `experiments/composed/dr-e01/level-1/` and `level-2/`, with a manifest of every file they came from and its
sha256. The two levels' prompts differ only where the assistant's eyes do: the world policy's first line and its Visual
input, and the driver's note on what the assistant can see.

## The files of the connection

| file | what it does |
|---|---|
| `config/world.yaml` | the world as the harness reads it: its name, its entry, its settings and the two levels |
| `config/scenarios/*.yaml` | each drive as a harness scenario: its data, its levels, the driver's values for both modes, its stages and rubrics |
| `prompts/audio_visual/world/agent/world_policy.md`, `prompts/voice/world/agent/world_policy.md` | what the assistant is told about the car, at Level 2 and Level 1 |
| `prompts/audio_visual/world/user/world_guidelines.md`, `prompts/voice/world/user/world_guidelines.md` | what the driver is told, with the blanks each scenario fills |
| `tools/shared/agent/tools.json`, `tools/shared/user/tools.json` | the assistant's tools and the driver's commands, in the harness's format |
| `src/runtime/run.py` | the entry: the level, the scenario, the composed prompts and tools, the record, the brains, the page, the scoring, the replay |
| `src/cardrive/episode.py` | the turn loop, the wall clock and its ticks, the ops log, the walk again |
| `src/cardrive/brains.py` | the live models (Luna, Gemini) and the record's moves for a replay |
| `src/cardrive/policies.py` | the scripted driver and assistant of offline runs |
| `src/cardrive/scoring.py` | the checks, the stages and rubrics, the four call measures |
| `src/cardrive/page.py`, `web/tools/sidecar.mjs` | the city in a headless browser, driven op by op |
| `scripts/run_drive.py` | one drive from our own command line (the same entry) |
| `scripts/make_demo.py` | a drive's demo page and the index of them |
| `scripts/compose_prompts.py` | the composed prompts of a task, written out for reading |
| `tests/test_prompts.py` | every scenario composed by the harness at both levels, every slot filled, the tools the page's own |
| `tests/test_car.py` | a drive end to end and its replay, the wall clock and its walk again, the live path refused without the go-ahead |
