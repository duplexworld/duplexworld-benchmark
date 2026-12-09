# Modality ablations: the no audio and no vision baselines

**In plain words.** Every paper call has three channels: the user's speech (audio), what the user sees (vision) and the
words of the conversation (text). Two extra baselines each take one channel away, so the paper can show what each channel
is worth: the **no audio** baseline is a text chat with pictures, and the **no vision** baseline is a voice call with no
pictures. Like testing a driving instructor once by text messages with dashcam photos and once by phone with no camera.

**One line to say out loud:** "We ran the same tasks once without sound and once without pictures, so the drop shows what each sense is worth."

## No audio: text + vision (GPT-6 Astra, medium effort)

The agent gets exactly what a text-and-camera chat product gets: the user's own words as text and the pictures. The
user simulator, the tasks, the tools and the scorers are the paper calls' own; the user's lines are written, not spoken.

| world | how to run one call | details |
|---|---|---|
| Computer use world | `bash worlds/computeruseworld/scripts/run_text_astra.sh <scenario> <call name> --slot K` | `worlds/computeruseworld/docs/RUN_SETTINGS.md`, section "No audio baseline" |
| Smart home world | `scripts/run_call.py <task> --text --live --set zoom=true --text-effort medium --name <call name>` (in `worlds/homeworld`) | `worlds/homeworld/docs/TEXT_MODE.md` |
| Pedestrian world | `scripts/run_call.py <task> --live --text --name <call name>` (in `worlds/pedestrianworld`) | `worlds/pedestrianworld/README.md` |
| Minecraft world | `scripts/run_call.sh <task> --live --text --text-effort medium --name <call name>` (in `worlds/minecraftworld`) | `worlds/minecraftworld/README.md`, section "No audio mode" |
| In-car assistance world (In-car) | `scripts/run_text.sh <name suffix> <task> [more tasks]` (in `worlds/drivingworld`) | `worlds/drivingworld/docs/TEXT_MODE.md` |

Cue policy, the same in every world:

- **Audio-only cues are not delivered and are still scored.** Background speech, off-target speech (an aside to someone in
 the room, a passer-by) and ambient sound (a TV, a doorbell, desktop sounds, music) exist only as sound, so a text agent never
 hears of them. They are never described in a note or the prompt.
- Cues that the user says (a change of mind, a hold, a correction) are text lines, as any user line.
- Visual cues (pop-ups, cards, notifications, the pointing hand, what is in view) are in the pictures. Computer use world's
 pointing cues need a pointer the user moves, so they are left out there and reported n/a. In Minecraft world a chat
 message or a danger on screen starts a picture-only turn.

Scoring in the paper tables. Every audio-only cue is a distractor, which an agent that cannot hear would pass for free, so
it is never counted as handled. Two readings are reported: the per-modality tables score the no audio row on **visual cues
only** (its audio cue columns are shown as "-"), and the pooled tables mark every audio-only cue wrong. Stages are scored as in any call. The baseline has no conversation metrics (no turn taking in a text
chat). Its spend is booked in a text ledger beside the voice one.

## No vision: voice only (GPT Live with GPT-6 Astra, medium effort)

The full guide, with what changes per world, how to check a call got no pictures: [NO_VISION_BASELINE.md](NO_VISION_BASELINE.md).

The agent is the paper's GPT Live baseline (`gpt-live-1`, its thinking handed to GPT-6 Astra at medium) with every picture taken
away: no frames, no zoom or map tool, no screen read-out, no image in a tool reply. The user simulator is the paper calls' own,
unchanged (the audio_visual user prompt, the same voice and listening layer), so only the agent's side differs.

The switch is one environment variable, `DWO_AGENT_PROMPT_MODE=no_vision` (`harness/src/tau2/worlds/prompts.py`):

- the agent's prompts are read from `no_vision/` first (`harness/prompts/no_vision/agent/system_prompt.md`, the voice template, and
 each world's `prompts/no_vision/world/agent/world_policy.md`, where only the lines about what the agent receives change), then
 from the call's mode, then `shared/`;
- the user's prompts keep the call's mode, so they stay byte-identical to the paper runs;
- the record's prompt manifest carries `agent_mode: no_vision`;
- any other value is refused.

Cue policy, the same in every world:

- **Silent visual cues are not fired** (pop-ups, cards on the glasses, notifications, pointing, on-screen events), and are not scored.
- A visual cue that starts as a user line keeps the line but is not scored.
- Audio cues and stages are scored as in any call.

| world | how to run | what the world switches off |
|---|---|---|
| Pedestrian world | `OUT=<results.tsv> PAR=3 scripts/run_novision.sh <task> ...` (in `worlds/pedestrianworld`) | frames drawn and kept in the record but never sent, `zoom_map` removed, the glasses' cards (`meeting_place_change`, `notify_useful`, `notify_distractor`) not fired; the capture gap VOID rule does not apply (`src/call/scoring.py`) |
| Computer use world | `scripts/run_novision_call.sh <task> <call name> --slot K` (in `worlds/computeruseworld`; the bridge on 8784 and the VAP listener up) | `--set video=false --set zoom=false`, only the heard cue additions (`config/no_vision_heard_cues.json`), so pop-ups and pointing are not fired; `prompts/no_vision` adds the voice Visual line and the voice Basics paragraphs |
| Smart home world | `scripts/run_call.py <task> --set video=false --set zoom=false --live --model gpt-live-1-azastra-medium --name <call name>` with the switch set (in `worlds/homeworld`) | the user's view is drawn but never sent, the notification cards are not fired (`src/runtime/v3.py`), and any picture-carrying setting is refused (`src/runtime/run.py`) |
| In-car assistance world (In-car) | `scripts/run_drive.py <task> --live --no-vision --name <call name>` (in `worlds/drivingworld`; `scripts/start_novision_bridge.sh` first, port 8795, frames off) | `video` false, GPT Live on the frames-off bridge, the seen cues not put up and their rubrics moved to `evaluation.excluded_no_vision` (`src/runtime/run.py`) |
| Minecraft world | `scripts/run_call.sh <task> --live --model models/gpt-live-1-azastra-medium --set video=false --set zoom=false --name <call name>` with the switch and `MCW_AGENT_ENDPOINT` set to the frames-off GPT Live bridge (in `worlds/minecraftworld`) | no frames, no zoom, `read_screen` kept; the silent visual cues (V codes) dropped before the call |

Calls are recorded under `<experiments>/scenarios/<task>/no_vision/<call name>/record/`. A machine without a GPU sets
`PEDESTRIANWORLD_RENDER=soft` (docs/NO_VISION_BASELINE.md). In the paper tables the row is "Audio only (GPT Live, no
vision)"; its visual cue items are dropped and its cue rates are out of the cues each call has.
