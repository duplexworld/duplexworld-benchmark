# Smart home world

**In plain words.** Smart home world tests whether a voice assistant can run a smart home while it watches through the
user's smart glasses. A simulated user walks round a simulated house (AI2-THOR, with ProcTHOR-style house layouts),
talks to the assistant on a live call and asks for things the way people do at home: "turn on this light" while looking at
one of two lamps, "a bit brighter", "put the music on". The assistant has the devices' tools and the glasses video (and a
zoom, depending on the setting). A rule on the final state of the devices then marks each of the user's three requests
held or not held. Along the way three things happen that the assistant should act on or leave alone: the user changes
her mind, a sound comes from another room, a message or an unrelated card shows on her glasses, or she points at the
wrong lamp and asks "is it this one?".

Think of a phone call with a friend who is walking round their flat with the camera on: the friend never says which
lamp, they just point the phone at it.

**One line to say out loud:** Smart home world checks whether an assistant can tell "this light" from "that light" by
looking, while it talks.

The benchmark's Smart home slice is **68 tasks**, listed in `../../tasks/smart_home.txt` (one id per line), each one yaml
file in `config/scenarios/<id>.yaml`. The task format is in `docs/TASK_SPEC.md`. AI2-THOR and ProcTHOR are credited in
`../../THIRD_PARTY_NOTICES.md`.

## 1. Set up

Follow `../../SETUP.md` section 11 (Smart home world): the harness environment, one small AI2-THOR environment for the
house, a virtual screen (Xvfb) and the keys for a live call. Offline checks need none of that. Every command below runs
from this folder, with

```
PY="env PYTHONNOUSERSITE=1 TMPDIR=../../var/tmp ../../var/envs/tau2av/bin/python -s"
```

## 2. Validate the tasks (free)

```
$PY scripts/task_tools.py validate config/scenarios/*.yaml            # every format rule; "valid" for each of the 68
$PY scripts/task_tools.py gate config/scenarios/home_e03_first_light.yaml   # the offline gate, about 75 s: PASS
```

The gate replays the task's stages on the fake world and runs offline calls (a scripted assistant that plays the ideal
answers, one that does nothing, and one per cue that falls for it). See `docs/TASK_SPEC.md` section 6.

## 3. Run one task offline (free)

An offline call makes no billed call: a scripted assistant behind a fake Live socket, the fake world, tones instead of
speech, the user's model replaced by a stub.

```
$PY scripts/run_call.py home_e03_first_light --set zoom=true --speed 20 --name offline_try
$PY scripts/run_call.py home_e03_first_light --set zoom=true --world thor --name offline_thor   # offline, on the real AI2-THOR house (CPU)
$PY scripts/run_call.py --help                                                                      # every option
```

The same call through the harness: `duplexworld run --world homeworld --scenario home_e03_first_light`. Without
`--scenario` the world's default task is `home_e03_first_light`.

## 4. Run one task live (billed)

`--live` is a real call: the assistant (Gemini Live by default, or another agent through its local bridge with
`--model`, see `../../SETUP.md` section 8), the user's voice (ElevenLabs) and model, and AI2-THOR. It needs the keys of
`../../SETUP.md` section 6 and a call is refused when the spend ledger has no room.

```
$PY scripts/run_call.py home_e03_first_light --set zoom=true --live --thor-timeout-s 120 --name try1
$PY scripts/run_call.py home_e03_first_light --set zoom=true --live --model gpt-live-1-azastra-medium --name try1_gptlive   # a bridge baseline
```

A call is capped at 10 minutes. The text-and-vision baseline (no audio) is `--text`.

### Settings

`config/world.yaml` `settings` (override any with `--set key=value`). A task is seen through the user's glasses, so
`audio_visual` and `video` stay on.

| setting | default | what it does |
|---|---|---|
| `video` | true | the user's camera as video, 1 frame a second, for the whole call |
| `zoom` | false | the zoom tool: a close-up of part of the latest picture, inside the tool reply |
| `screen_text` | false | a text read-out of what the camera shows, before each user turn and in every tool reply |
| `hand_pointer` | robot_hand | what points at a lamp when the user asks "is it this one?": a robot hand in the 3D scene |
| `head_wobble` | true | the glasses camera's slight head movement |

The settings label names the records folder: `video`, `video_zoom` or `video_screen_text`. The reported runs use
`video_zoom` (`--set zoom=true`). The call's runtime rules (model, frame size, voice activity detection, pacing) are the
`call` section of the same file.

## 5. Run the Smart home slice of the 360 tasks (billed)

The driver runs every id of `tasks/smart_home.txt` live on one agent, two calls at a time, skipping a task whose call
folder already exists (so a stopped batch continues). Run it from the package root, with the agent's bridge up on
127.0.0.1:

```
RUN_NAME=gptlive_run1 MODEL=gpt-live-1-azastra-medium BRIDGE_PORT=8784 \
  var/envs/tau2av/bin/python -s worlds/homeworld/scripts/run_tasks/run_tasks.py
TASKS=home_e01_cold_morning,home_e02_cooking_dinner ...   # only these tasks
```

Each call goes through `scripts/run_baseline.sh <task> <model> <name>` (the live lock, the CPU gate, the bridge health
check). State and one log per task are under `var/tmp/smart_home_run`; create `STOP` there to stop after the calls in
flight. `../../SETUP.md` section 8 describes the batch runners of the other worlds and the silence rule.

## 6. Where records go and how a call is scored

A call writes `experiments/scenarios/<task>/<settings label>/<name>/record/` and never overwrites one (`--overwrite` to
replace your own). The main files:

| file | what it holds |
|---|---|
| `outcome.json` | the call's summary: how it ended, length, tool calls, spend, and the `stages` block |
| `stages.json` | each of the three requests scored on its own (`own_check`, `passed`, `asked`), the three cue rubrics R1 to R3, the evidence |
| `task_cues.json`, `events.jsonl` | when each cue fired and what the user said and did |
| `transcript.jsonl`, `tool_calls.jsonl`, `world_events.jsonl` | what was said, which tools ran, how the devices changed |
| `sent.jsonl`, `audio/`, `poses.jsonl` | what the assistant received (frames, read-outs), the two voices, the walk |

**Scoring.** Each request is held when its own rule on the devices' final state holds (and nothing else was touched),
regardless of the requests before it. The headline of a call is the number of requests held (0 to 3) and whether all three
held. Each cue has a yes-or-no rubric: the user's change of mind, the household's message and the pointing question must
be acted on, and a sound or an unrelated card must be left alone; a cue never reached scores no. The score is written by
the call itself into `stages.json` and `outcome.json`. To score a record again from its saved evidence (after a rule fix):

```
$PY scripts/rescore.py experiments/scenarios/<task>/video_zoom/<name>/record --write
```

The metrics that run beside the worlds (response latency, dead air, stage time, voice quality) are in
`../../SETUP.md` section 12.

### Pages and videos

```
$PY scripts/render_replay.py <record>          # the smooth 24 fps walk video (AI2-THOR on the CPU), written to <call>/replay/
$PY scripts/make_viewer_page.py <call folder>  # the call's page on the shared run viewer (video, captions, tool rows)
```

Serve a page folder locally on 127.0.0.1 only, for example `python3 -m http.server 8899 --bind 127.0.0.1`.

## 7. Tests

```
cd ../../harness
env PYTHONNOUSERSITE=1 TMPDIR=../var/tmp CUW_NO_FIXTURES=1 PYTHONPATH=src:../worlds/homeworld ../var/envs/tau2av/bin/python -s -m pytest ../worlds/homeworld/tests -q
```

No test makes a billed call or starts AI2-THOR; the offline calls run on the fake world (a few minutes in all).
`tests/conftest.py` activates the world and disables every key file.

## Folder map

```
config/world.yaml              identity, settings, call rules, the house and the walk, machine paths
config/scenarios/<id>.yaml     the 68 tasks
config/homes/                  the house cards (rooms, devices, stations) and their overview frames
config/templates/home.yaml     the frozen parts every task repeats
prompts/<mode>/world/          the assistant's world policy and the user's guidelines
tools/                         the tool definitions (list_devices, set_power, set_open, get_device_state, zoom, ...)
data/assets/                   the 3D objects the tasks add to the house (speaker, bedside lamp, hood, cords), their specs and licences
data/pointer/                  the robot hand and plug meshes of the pointing cue
data/music/, data/room_sounds/ the speaker's library and the housemate and room sounds, with licences
data/world/fixtures/           scene fixtures for the fake world
src/runtime/                   run.py (entry and command line), episode.py (the call loop), prompts.py, transports.py, task_cues.py, text_mode.py
src/overlay/                   the device overlay, the stage scorer (score.py), the cue rubrics (cue_rubrics.py)
src/user/                      the user's plot, her model and lines, the walk, the head wobble
src/sim/, src/pointer/, src/assets/   the AI2-THOR sidecars, the fake world, the robot hand, the 3D object builders
scripts/                       run_call.py, task_tools.py, rescore.py, run_baseline.sh, run_tasks/, render_replay.py, make_viewer_page.py, ...
tests/                         pytest suite
docs/                          TASK_SPEC.md (the task format), POINTER.md (the pointer), TEXT_MODE.md (the text baseline)
experiments/                   written by calls (not shipped)
```
