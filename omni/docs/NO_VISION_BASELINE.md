# The no-vision baseline (audio only)

## In plain words

The paper's agents talk to a user and see what the user sees: the desktop, the room, the street through smart glasses,
the road, the game. The no-vision baseline runs the same calls with the same voice agent, but takes the pictures away.
The agent still hears everything and still has its tools; it just cannot look. Comparing it with the normal run shows how
much of each task the agent solved by seeing.

Think of helping a friend over the phone with their camera on, then helping them again with the camera off.

**One line to say out loud:** "We ran the same calls with the agent's eyes closed, so the drop shows what seeing is worth."

What it is, exactly:

- **Agent:** the paper's GPT Live baseline, `gpt-live-1` behind the live bridge, its thinking handed to GPT-6 Astra on Azure at
 medium effort (model id `gpt-live-1-azastra-medium`).
- **User:** the paper calls' user simulator, unchanged: the same audio_visual user prompt, voice, background voices and
 listening layer. The user still sees the world; only the agent does not.
- **No pictures for the agent:** no video frames, no zoom or map-view tool, no screen read-out, no image in any tool reply.
- **Visual cues:** silent visual cues (pop-ups, glasses cards, notifications, pointing, on-screen events) are not fired and
 are not scored. Audio cues and task stages are fired and scored exactly as in the paper calls.
- **One run** per world, the full task set.
- **No spend cap.** The only per-call limit is the paper's 10 minute call cap.

Why: the paper claims real-time audio-visual agents need vision. This row puts a number on it, per world and per skill.

## What changes against a paper call

### The switch, shared by every world

One environment variable, read by `harness/src/tau2/worlds/prompts.py`:

```bash
export DWO_AGENT_PROMPT_MODE=no_vision
```

- The agent's prompts are read from `no_vision/` first, then from the call's own mode, then `shared/`:
 - `harness/prompts/no_vision/agent/system_prompt.md`: the voice template ("a helpful voice assistant in a full-duplex voice
 interaction"), in place of the audio-visual one;
 - `worlds/<world>/prompts/no_vision/world/agent/world_policy.md`: the world's policy with only the lines about what the agent
 receives changed (screen, glasses, camera, pictures, zoom). Every other line is the paper's.
- The user's prompts keep the call's mode, so they are byte-identical to the paper calls.
- The record's prompt manifest (`setup.json`, `prompts.manifest.agent_mode`) says `no_vision`.
- Any other value of the variable is refused; unset, nothing changes.

### Per world

| world | how it switches pictures off | silent visual cues | in this repo |
|---|---|---|---|
| Pedestrian world | frames are still drawn and kept in the record (`frames/`, `frames_clean/`) but never sent; `zoom_map` is removed from the agent's tools (`src/runtime/run.py`); records go under `no_vision/` | the glasses' cards (`meeting_place_change`, `notify_useful`, `notify_distractor`) are not fired and logged as `no_vision_cue_skipped` (`src/call/episode.py`); the capture gap VOID rule does not apply (`src/call/scoring.py`) | yes |
| Computer use world | `--set video=false --set zoom=false`; a fresh VM on the paper's disk image; `scripts/run_novision_call.sh <task> <call name> --slot K` does one call | only the heard cue additions run: `--set cues=<heard ids joined by +>`, per task, from `config/no_vision_heard_cues.json`; pop-ups and pointing are off | yes |
| Smart home world | `DWO_AGENT_PROMPT_MODE=no_vision scripts/run_call.py <task> --set video=false --set zoom=false --live --model gpt-live-1-azastra-medium --ledger-cap-usd 1000000 --name <call name>` (in `worlds/homeworld`); the user's view is still drawn as in a video call, nothing is sent to the agent; the call refuses any picture-carrying setting | the notification cards are not fired and logged as `no_vision_cue_skipped`; the next ask is released as if the card had fired | yes |
| In-car assistance world (In-car) | `scripts/run_drive.py <task> --live --no-vision --name <call name>` (in `worlds/drivingworld`, with `CALIFORNIAWORLD_ASSISTANT_MODEL=gpt-live-1-azastra-medium`): the paper driver's audio_visual call with `video` false; GPT Live is routed to its own bridge on 127.0.0.1:8795 started with `frames=off` (`scripts/start_novision_bridge.sh`); a live drive also needs a go-ahead entry with `scope.path: novision` in `config/go_ahead.yaml`; records go under `novision/` | the seen cues are not put up; their rubrics move to `evaluation.excluded_no_vision` and the rubric counts are the heard cues' only | yes |
| Minecraft world | `DWO_AGENT_PROMPT_MODE=no_vision MCW_AGENT_ENDPOINT=ws://127.0.0.1:8784/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent scripts/run_call.sh <task> --live --model models/gpt-live-1-azastra-medium --set video=false --set zoom=false --name <call name>` (in `worlds/minecraftworld`), with the GPT Live bridge started with `BRIDGE_FRAMES=off`; `read_screen` (a text read-out tool the paper calls had) is kept; the call refuses video or zoom on | the silent visual cues (codes V1, V2, V3: chat notifications and on-screen alerts) are dropped from the task before the call (`src/runtime/run.py`), listed in `no_vision_dropped_cues`; the spoken cues are unchanged | yes |

On top of the switch, the GPT Live bridge can drop frames itself: start it with `BRIDGE_FRAMES=off`
(`baselines/open_runs/start_gptlive_azure_bridge.sh`). With the switch on, no frame reaches the bridge anyway.

### Checking that a call really got no pictures (Pedestrian world)

In the call's record folder:

```bash
R=<experiments>/scenarios/<task>/no_vision/<call name>/record
python3 -c "import json; o = json.load(open('$R/outcome.json')); print(o['no_vision'], o['frames_sent'], o['frames_kept'])"
#   True 0 <about one a second>      : no frame was sent; the kept frames are for the replay only
grep -c '"kind": "frame"' $R/sent.jsonl                    # 0: nothing picture-shaped went to the agent
python3 -c "import json; s = json.load(open('$R/setup.json')); print(s['prompts']['manifest']['agent_mode'], [t if isinstance(t, str) else t.get('name') for t in s['agent_tools']])"
#   no_vision ['get_navigation', 'get_directions', 'send_message']   (no zoom_map)
grep -c no_vision_cue_skipped $R/events.jsonl              # the silent cards that were held back
```

The bridge's own log shows the same from its side: with `BRIDGE_FRAMES=off` or with no frames arriving, each session's
summary line has `frames_in` 0 and `frames_sent` 0.
