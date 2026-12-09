# Minecraft world

**In plain words.** Minecraft world tests whether a live voice assistant that sees a game screen can help someone
build in a survival game while the call keeps throwing things at it. A simulated player shares their Minecraft screen
on a live call and asks the assistant for three linked steps ("can I make five fences from what I've got?", "and a
gate?", "now walk me through putting it up"). The assistant can look things up (the bag, recipes, the plan, the time)
and craft for the player or put a tool in their hand; everything else the player does with their own hands, when the
assistant says what to do. Along the way three surprises come: a chat message to ignore or to act on, a danger on
screen (a creeper, a fire, nightfall), the player changing their mind, someone else talking in the room, the player
cutting in, saying "mm-hmm", or pausing mid-sentence. A checker reads the live game and the call record and marks each
step done or not, and each surprise handled or not.

Think of it as a screen-share call with a friend who knows the game: you never say how to make a fence, you just ask,
and halfway through the gate someone shouts across the room.

**One line to say out loud:** Minecraft world checks whether a voice assistant can guide a build in a real game from
what it sees and hears, while the call keeps interrupting.

The 68 tasks (25 Easy, 18 Medium, 25 Hard; ids in `../../tasks/minecraft.txt`) are `config/scenarios/`; the task format is [CONTRACT.md](CONTRACT.md).

Minecraft is a trademark of Mojang AB; this project is not affiliated with Mojang or Microsoft. See [../../THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md).

## How it sits in the package

Minecraft world is an external-runtime world, like Smart home world: `config/world.yaml` names `runtime.run:run` as its entry,
and the harness's `tau2.worlds` builds every call's prompts and tools from this folder:

| harness piece | Minecraft world file |
|---|---|
| agent prompt `harness/prompts/audio_visual/agent/system_prompt.md` `{world_policy}` | `prompts/audio_visual/world/agent/world_policy.md` |
| user prompt `harness/prompts/audio_visual/user/system_prompt.md` `<scenario>` | `prompts/audio_visual/world/user/world_guidelines.md`, its six blanks filled from the task's `user_prompt.audio_visual` |
| tools `duplexworld-tools/1`, packed by `to_gemini` | `tools/shared/agent/tools.json` (nine), `tools/audio_visual/agent/tools.json` (zoom), `tools/shared/user/tools.json` (the player's) |
| settings and the label (`video_zoom`) | `config/world.yaml` `settings` |
| the voice policy (`tau2.user.voices`) | the player is the default persona (Jessica, eleven_v4_turbo); a background voice is a man from the harness's pool |
| the listening layer (`tau2.user.listening`) | the player backchannels, says a thinking sound, cuts in and yields while the agent speaks (VAP ears on 127.0.0.1:8890, GPT-6 Luna at effort none as the auxiliary LLM), as in every world |
| the reach rule (`tau2.scoring.reach`) | `src/scoring/reach_mc.py`, written to each record's `reach.json` |

The game is the real Minecraft Java 1.16.5 through MineStudio, which needs Python 3.10 and Java 8 in its own venv
(`paths.engine_python`). As Smart home world runs AI2-THOR in its own interpreter, the game and the call loop are the
Minecraft world engine (`engine/`, `paths.engine_root`: `harness/build.py` the build world, `harness/stages.py` the stage and cue
loop, `harness/live/call.py` the Gemini Live rig, `scripts/run_live.py` the record); `src/runtime/harness_link.py` makes
the harness modules a call needs importable inside that venv without the harness's full stack (two small packages,
deepdiff and python-dotenv, live in `var/pylib_mc`).

The engine's code lives in `engine/` (without runs, logs or caches). The game itself (MCP-Reborn on Java 8 and MineStudio's venv) stays
machine-local: `paths.engine_python` and the engine's `MC_ENGINE_WORK` (default `var/minestudio` in the package root; SETUP.md section 14).
The world adds to the engine the live barge-in, backchannel and background-voice cues (`engine/harness/live/call.py`), the world's prompts,
tools and settings passed into the live runner (`engine/scripts/run_live.py`, `engine/harness/stages.py`), the `video=false` (blind) and
`screen_text` ablation switches, and a retry while ElevenLabs is at its concurrent-request limit.

## Running

Set up first: SETUP.md section 14 (the game, its venv, keys, the listening server). Then:

```
cd worlds/minecraftworld
PY=${MCW_ENGINE_PY:-../../var/envs/minestudio/bin/python}   # the game's venv (SETUP.md section 14)
$PY scripts/mc_tasks.py validate $(cat ../../tasks/minecraft.txt)      # validate every task offline: format and template checks, free
$PY scripts/mc_tasks.py prompts mc_e05_fence_a                      # the prompts exactly as sent
scripts/run_call.sh mc_e05_fence_a --name gate_try                  # one task offline: oracle and wrong-oracle replay in the real game, free
scripts/run_call.sh mc_e05_fence_a --live --name gemini_try         # one live call, billed (Gemini Live, GPT-6 Luna, ElevenLabs)
bash scripts/run_set.sh ../../tasks/minecraft.txt run1 5               # all 68 tasks as live calls, 5 at a time, billed
$PY scripts/summarize.py experiments run1                              # score: the rates by level and by cue
scripts/run_call.sh mc_e05_fence_a --live --text --text-effort medium --name text_try   # text + vision: GPT-6 Astra, billed
SETS="--set video=false --set zoom=false" bash scripts/run_set.sh ../../tasks/minecraft.txt blind1 4   # blind ablation
SETS="--set screen_text=true" bash scripts/run_set.sh ../../tasks/minecraft.txt text1 4                # screen events as text
$PY scripts/requeue_slow.py blind1 <video dir>                          # move aside void calls and calls whose game ran slow
```

Records go to `experiments/` (`MCW_RUNS`). Scoring: each call writes `reach.json` under the harness's reach rule (a step is held if its
check on the live game passed at the step's end, a cue is yes if handled; a cue not reached is a no, a void call is flagged), and
`scripts/summarize.py` aggregates a set by level and by cue. `scripts/rescore.py <run>` redoes the duplex cues from the records.

A call writes `experiments/scenarios/<task>/video_zoom/<name>/record/` (setup, transcript, tool_calls, events,
user_prompts, stages, outcome, timeline, `reach.json`, `prompts/` as sent, audio, frames) and `page/call.mp4` (the game
with both voices, nothing drawn on it). Offline tests: `PYTHONPATH=../../var/pylib_mc_test $PY -m pytest tests -q -p no:cacheprovider`.

## No audio mode (text + vision)

`--text` (with `--live`) runs the text + vision baseline, the paper's **no audio** baseline (`engine/scripts/run_text.py`):
GPT-6 Astra on the Azure Responses API (effort medium by default, `--text-effort`) gets the player's lines as text and a picture of the game screen with each turn,
the same tools, the same player simulator (written, no voice) and the same scorer. It is the engine's own text path
(`harness/stages.py` `StageCall`) with `harness/duplex.py` `DuplexCall` as a synthetic call clock: a line takes its words / 2.8 (player)
or 2.6 (agent) seconds, an agent tool call one second plus a 0.4 s gap, the game is stepped to that clock, and the clock does
not run while the model thinks. Chat messages and screen dangers arrive as picture-only turns; background speech and side
speech exist only as sound and are not delivered (still fired and scored). The record is the live call's layout, with
`text_mode` in `setup.json` and `outcome.json`.

## Settings

`config/world.yaml` `settings` (a run overrides any of them with `--set key=value`): `audio_visual` (true; no voice
prompts are written yet), `video` (the game screen at 1 frame a second), `zoom` (the close-up tool), and one switch per
agent tool. The call rules are the `call` section: Gemini 3.8 Live (or Gemini 4 Live), voice Kore, 1280 x 720 frames, high media
resolution, a 10 minute cap, tool caps 80 in all and 20 per tool, context compression at 110k tokens.

## Prompts

The in-story name is "Overworld Survival"; the prompts never say Minecraft world, never name a tool and never name the
user. The policy keeps Smart home world's policy layout (General instructions, Do, Don't, Basics, Input, Output,
Precautions) and its proactivity line; its Basics give what the game is (the hotbar and the bag, the crafting grid,
tool strength, the day cycle, the build plot's cells from the gold block) and what the agent can and cannot do
(craft and equip only). The guidelines keep Smart home world's (Instructions, Basics of the world, Input, Output, Notes,
Perceptual additions) with a shared game screen for the glasses and one Minecraft world rule: the player's hands follow
the agent. The frozen parts every task repeats (the five common facts, the four common notes, the role, the stop line,
one perceptual addition per cue type) are `config/templates/mc.yaml`, checked by the validator.
