# Evaluate your own model on DuplexWorld-Omni

**In plain words.** The benchmark phones an assistant, plays a simulated user who asks for three linked things while
things happen around the call (a pop-up, a doorbell, a change of mind), and then reads the world's own record to mark each
request and each interruption as handled or not. To test your model you only have to answer the phone: the harness always
dials the same way (it speaks the "Gemini Live" websocket protocol), so you put your model behind that line, run the 360
tasks, and score the records. The user, the tasks, the tools and the scorers never change; only the agent does.

**One line to say out loud:** "We plug our model in behind the same phone line as every other model, run the same 360 calls,
and read the same scorecards."

Every command below runs from the package root (the folder that holds `SETUP.md`) unless it says otherwise, and every server
binds `127.0.0.1` only. Reach a remote machine through an SSH tunnel.

Contents

1. What you get and what it costs, at a glance
2. Choose how to plug your system in
3. Set up once
4. Path A: your system already speaks the Gemini Live protocol
5. Path B: a new live-bridge backend (the usual path for a model you run)
6. Path C: a text agent (the Text + Vision path)
7. Smoke tests that cost nothing
8. Run one task, a world, all five worlds
9. Score your runs
10. Requirements and costs per world
11. Checklist: what keeps your numbers comparable
12. Known gaps


> **First:** fetch the tasks with `python scripts/fetch_tasks.py` (from `omni/`). The task files and their data live in the
> Hugging Face dataset, not in git; every command below expects them in place.
## 1. What you get and what it costs, at a glance

- **360 tasks** in five worlds: Computer use (134), Smart home (68), Minecraft (68), Pedestrian (45), In-car assistance (45).
  The ids are in `tasks/<world>.txt`.
- **Three trials** per task with three different user voices, as the paper does (section 11). One trial is 360 calls of at most
  10 minutes each, so 60 hours of call time; you run several at once.
- **Numbers you get back:** `p_task@1` (all three stages done, averaged over trials), `S>=1` and `S>=2` (at least one or two
  of three stages done), `p_task@3` (done in any of three trials), and cue handling by class (visual positive, visual
  distractor, audio from the user, audio from someone or something else), each with a task-level bootstrap interval.
- **Every live call is billed** (the user simulator, its voice, the judge, and your model if it is a paid API). Section 10
  has the measured per-call costs. Nothing in sections 7 and 9 costs anything.

## 2. Choose how to plug your system in

| path | when to use it | your effort | what you write | worlds |
|---|---|---|---|---|
| A | your system already serves the Gemini Live websocket protocol | lowest | nothing but a registration line | all five |
| B | a model you run (open weights, your own API, a cascade) | medium | one Python file, `baselines/live_bridge/backends/<name>.py`, from `template_backend.py` | all five |
| C | a text-and-picture agent, no audio | different test | nothing, but results are the "no audio" row | all five |

Paths A and B give the full test (the agent hears and speaks). Path C is the paper's "Text + Vision" baseline: the user's
lines are written, so the audio-only cues cannot reach the agent. Do not mix the two in one table.

## 3. Set up once

1. Follow `SETUP.md`: sections 1 to 3 (machine, folders, the `tau2av` harness env), 6 (keys) and 7 (the VAP listener sidecar,
   which every live call needs: `bash harness/duplex_user/listener/start_sidecar.sh`, then
   `curl -sf http://127.0.0.1:8890/healthz`). Each world adds its own requirements, section 10 below.
2. Check the offline tests pass in your environment (free):
   `cd harness && env PYTHONNOUSERSITE=1 ../var/envs/tau2av/bin/python -s -m pytest ../worlds/computeruseworld/tests -q -p no:cacheprovider`
3. Register your model name with the harness (once per model; all paths):

```bash
env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s tools/evaluate/register_model.py \
    --model my-model --port 8800 --backend-module my_model            # preview of every edit
env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s tools/evaluate/register_model.py \
    --model my-model --port 8800 --backend-module my_model --apply    # write them
```

Why this is needed: the harness refuses a model it has no capability row or price list for. The script adds your name to
`LOCAL_BRIDGE_MODELS` (`harness/src/tau2/voice/audio_native/gemini/live_config.py`), to the route table `BRIDGES` that each of
Smart home, Pedestrian and In-car keeps (`worlds/homeworld/src/runtime/transports.py`,
`worlds/pedestrianworld/src/call/transports.py`, `worlds/drivingworld/src/cardrive/transports.py`), and your backend module to
`BACKENDS` in `baselines/live_bridge/backends/__init__.py` (path B only; leave `--backend-module` out for path A). Computer use
takes the address and prices on the command line and Minecraft takes the address from `MCW_AGENT_ENDPOINT`, so they need no
entry. Prices are `--audio-in`, `--image-in`, `--text-in`, `--text-out`, `--audio-out`, in USD per million units; the defaults
(`--audio-out 1.0`, the rest 0) mean "my backend reports its own cost in micro-dollars" (section 5, usage).
Commit the result with your numbers, so the registration is part of your record.

## 4. Path A: your system already speaks the Gemini Live protocol

Your server must be reachable on `127.0.0.1:<port>` (tunnel it if it runs elsewhere; the worlds' route tables only build
`ws://127.0.0.1:<port>` addresses) and must serve:

- the websocket path `/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent`;
- `GET /healthz` returning JSON with `"ok": true` (the worlds check it before a call);
- client to server: a `setup` message first (system prompt in `systemInstruction`, tools in `tools[].functionDeclarations`),
  then `realtimeInput.audio` (PCM16, 16 kHz, `audio/pcm;rate=16000`), `realtimeInput.video` (JPEG frames) and
  `toolResponse.functionResponses`;
- server to client: `setupComplete`; `serverContent.modelTurn.parts[].inlineData` audio (`audio/pcm;rate=24000`);
  `serverContent.outputTranscription.text`; `serverContent.generationComplete` then `serverContent.turnComplete` at the end of
  each spoken turn; `toolCall.functionCalls[{id, name, args}]`; `usageMetadata` (see the next paragraph); and
  `serverContent.interrupted` when the user barges in.

The reference implementation of exactly this subset is `baselines/live_bridge/server.py` (its module docstring lists every
message it accepts and sends). Usage and money: send `usageMetadata` deltas (`promptTokenCount`, `responseTokenCount`,
`promptTokensDetails` and `responseTokensDetails` by modality TEXT, AUDIO, IMAGE) and give the harness your prices on the
command line (section 8). If your system bills in other units, report micro-dollars as AUDIO response tokens and use
`audio_out_per_mtok=1.0` with every other price 0, as the cascade backends do.

Then register the model (section 3, without `--backend-module`) and check the harness accepts your server with its own
client, nothing billed (this opens one session and streams two seconds of silence):

```bash
mkdir -p var/tmp && cd harness && env PYTHONNOUSERSITE=1 LIVE_BRIDGE_KEY=local ../var/envs/tau2av/bin/python -s \
  ../baselines/live_bridge/check_harness_config.py --world ../worlds/computeruseworld --scenario audacity_e1 --set zoom=true \
  --calc-set live.endpoint=ws://127.0.0.1:8800/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent \
  --calc-set live.model=my-model --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 \
  --calc-set prices.gemini_live.audio_in_per_mtok=0.0 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 \
  --calc-set prices.gemini_live.text_in_per_mtok=0.22 --calc-set prices.gemini_live.audio_out_per_mtok=1.32 \
  --calc-set prices.gemini_live.text_out_per_mtok=1.32 --calc-set "prices.gemini_live.source=check" --connect
```

You want `[ok] the bridge accepted the call's setup` and `[ok] streamed 2 s of silence`. The Luna-shaped prices above are only
there because the script's last price self-check expects them; with other prices that one line reports `[FAIL]` and the
script stops before `--connect`, so use these prices for this check only. Then go to section 8. (If your system is a
different shape of server, path B is easier than matching the protocol by hand.)

### Gemini 4 Live

`gemini-4-live` runs on Google's endpoint like `gemini-3.8-live` and is selected the same way (`--model gemini-4-live` in
Smart home and Pedestrian, `--model models/gemini-4-live` in Minecraft, `--audio-native-model gemini-4-live` in Computer use, `CALIFORNIAWORLD_ASSISTANT_MODEL` in
In-car). The harness sends what the server accepts:

- `generationConfig.thinkingConfig.thinkingLevel` is `HIGH` and is kept in the call's `gemini_setup.json` (levels MINIMAL, LOW, MEDIUM and HIGH exist; a budget is rejected);
- at any thinking level the server rejects `BLOCKING` function declarations and `FunctionResponse.scheduling`, so every tool is declared `NON_BLOCKING`, interim acknowledgements are plain, and no scheduling field is put on the wire;
- `turnComplete` with `interactionStatus` `IN_PROGRESS` does not end the agent's turn: the agent is still busy (a tool call follows its lead-in), so the user starts no reply timer and the stall watchdog stays quiet. Only `IDLE` ends the turn; `gemini-3.8-live` sends no status and every `turnComplete` is idle, as before;
- thinking tokens are priced as output text, 4.50 USD per million.

## 5. Path B: a new live-bridge backend

**Plain version.** The live bridge is a call-forwarding box. It answers the harness's phone line and talks to your model in a
much simpler way: once per second it hands your adapter one second of the user's voice and the pictures of that second, and
your adapter hands back what the model said, did and cost in that second. You write the adapter.

### 5.1 The contract

The authority is `baselines/live_bridge/backends/base.py`. In short, for a stepped backend (the usual kind):

| what | the rule |
|---|---|
| Loading | the module is `baselines/live_bridge/backends/<name>.py`; the loader calls `make_backend(model_path=..., **opts)` (or the class `<Name>Backend`). Options come from `--backend-opt KEY=VALUE` as strings. Load weights here, once, before the server reports ready |
| `start(system_prompt, tools)` | once per call, before the first step. `tools` are OpenAI-style function tools `{"type": "function", "function": {"name", "description", "parameters"}}` with a JSON schema in lowercase types. Put them in your model's prompt or tool format |
| `step(pcm16_16k, frames_jpeg)` | once per 1.0 s of user audio, in order, on one worker thread. Audio is exactly 32000 bytes: mono little-endian PCM16 at **16 kHz**. Frames are JPEG bytes that arrived during that second, newest last, at most 4; if none arrived the latest earlier frame is repeated once; empty only before the first frame. A step may take longer than a second, the bridge queues the next ones and drops nothing, but a model slower than real time makes the call drift |
| What `step` returns | a list of events, in order: `AudioOut(pcm16_24k)` (mono PCM16 at **24 kHz**, any length), `TextOut(text)` (what is being said; it becomes the output transcript, send it), `TurnEnd()` (the model finished its spoken turn; send it or the harness cannot take turns), `ToolCall(call_id, name, args)`, `Usage(prompt, response, note)`, `Interrupted()`, and for special designs `Delegate` and `ToBrain`. Silence is not sent: return `[]` |
| Video | frames arrive in `frames_jpeg`; decode with PIL (`Image.open(io.BytesIO(b))`). A model without vision ignores them (that is a valid, reportable system, say so) |
| Tools | the model makes a call by returning `ToolCall` with a unique `call_id`. The bridge forwards it to the harness, which runs it. The result comes back through `tool_result(call_id, name, result)` (a JSON string `{"output": ...}`), from the socket thread: queue it and give it to the model on the next `step`. The backend never executes a tool itself. Interim "queued" acknowledgements never reach you |
| Turns and interruptions | a turn is audio and text followed by `TurnEnd`. If the user speaks over your model and it stops, return `Interrupted()` so the client drops audio it has not played yet. The user's own turn taking (backchannels, cut-ins) is the harness's, not yours |
| Session end | `close()` releases per-call state. A new `start()` may follow on the same object; keep the weights loaded |
| `inject_backend_text(text)` | text from the bridge's own back-end agent (only used when your model emits `Delegate`); queue it like a tool result. A model that does not delegate can ignore it |
| Usage and prices | report each step's cost with `Usage`, which the bridge sends as `usageMetadata` and the harness books in the spend ledger. A free local model reports nothing. A model with a known price per call reports micro-dollars as `Usage(response={"AUDIO": micro_usd})`, and the run uses `prices.gemini_live.audio_out_per_mtok=1.0` with every other price 0 (this is how the cascade backends do it). A token-priced API reports real counts, `Usage(prompt={"TEXT": n, "AUDIO": n, "IMAGE": n}, response={"TEXT": n})`, and the run uses the API's list prices |
| Concurrency | a stepped backend serves one call at a time. A remote API backend can instead be a streaming backend (`streaming = True`, `open_session`; see `backends/openai_rt.py`) and serve several calls at once |

### 5.2 Write it

```bash
cp baselines/live_bridge/backends/template_backend.py baselines/live_bridge/backends/my_model.py
```

`template_backend.py` is a complete, commented skeleton: it subclasses `Backend` from `base.py`, implements every method,
has audio helpers (resampling, tone, level), event builders for speech, turn end and tool calls, and a micro-dollar `Usage`
helper, and it does nothing paid (silent by default, one tone and one tool call with `--backend-opt demo=on`). You fill in
three marked places: `_load_model` (weights, once), `_reset_session` (per-call state, from the system prompt and the tools)
and `_run_model` (one second of audio and frames, plus queued tool results, to events). The module name is the backend name:
keep it lowercase letters, digits and underscores, and run `register_model.py` (section 3) so `BACKENDS` lists it.

The shipped backends are working examples to read next: `backends/fake.py` (the scripted test double, 109 lines),
`backends/gander.py` and `backends/venus.py` (in-process stepped models), `backends/openai_rt.py` (a streaming API backend with
usage and barge-in). `baselines/live_bridge/README.md` documents the server options and the per-backend notes.

### 5.3 Test it offline (section 7), then serve it

```bash
cd baselines
env PYTHONNOUSERSITE=1 ../var/envs/<your env>/bin/python -s -m live_bridge.server --backend my_model --no-delegation \
    --host 127.0.0.1 --port 8800 --log-dir ../var/runs/bridge_logs/my_model --model-path <weights> \
    --backend-opt KEY=VALUE
curl -s http://127.0.0.1:8800/healthz      # {"ok": true, ...} once the weights are loaded
```

`--no-delegation` runs without the Azure back-end agent (use it unless your model emits `Delegate`). Per-session JSON logs in
`--log-dir` record every step, event and tool call, and are the first place to look when a call misbehaves. The bridge runs
in the environment that has your model's dependencies; the harness runs in `tau2av`. Run the harness check of section 4
against this port before the first billed call.

## 6. Path C: a text agent (the Text + Vision path)

The agent gets what a chat product gets: the user's lines as text and the newest pictures, plus the same tools. The user
simulator, tasks and scorers are the paper's. The model is any model the harness can call through litellm's Responses API
(the shipped one is `azure/responses/gpt-6-astra`, medium effort); name your own deployment in the flag below. A model served
behind an OpenAI-compatible Responses endpoint (for example vLLM's `/v1/responses`) should work through litellm's
`openai/<model>` name with `OPENAI_API_BASE` and `OPENAI_API_KEY` set, but that route is not exercised in this package, so run
one task first and read its record. The cue policy and the scoring differences are in `docs/BASELINES.md` (section "No audio").
One call per world:

```bash
bash worlds/computeruseworld/scripts/vm_up.sh 21 --owner lead --fresh --disk cuw.qcow2
bash worlds/computeruseworld/scripts/run_text_astra.sh <task> <call name> --slot 21 --agent-model <litellm model> --agent-reasoning medium
(cd worlds/homeworld && env PYTHONNOUSERSITE=1 ../../var/envs/tau2av/bin/python -s scripts/run_call.py <task> --text --live --set zoom=true --thor-timeout-s 120 --text-model <model> --text-effort medium --name <call name>)
(cd worlds/pedestrianworld && env PYTHONNOUSERSITE=1 ../../var/envs/tau2av/bin/python -s scripts/run_call.py <task> --live --text --text-model <model> --name <call name>)
(cd worlds/minecraftworld && bash scripts/run_call.sh <task> --live --text --text-model <model> --text-effort medium --name <call name>)
(cd worlds/drivingworld && bash scripts/run_text.sh <name suffix> <task>)     # the model is read from CALIFORNIAWORLD_ASSISTANT_MODEL
```

Score these records exactly as in section 9 with `--kind text_vision`, which leaves the non-user audio cues out of the cue
rates (a text agent cannot hear them) and keeps everything else.

## 7. Smoke tests that cost nothing

Run these before any billed call. None makes a network call to a paid service.

1. **The backend object and the bridge wire, with no model.** `tools/evaluate/smoke_backend.py` imports a backend module,
   runs the bridge's own interface checks (the same attribute checks `load_backend` makes), pushes four silent seconds
   through `start`, `step`, `tool_result`, `inject_backend_text` and `close`, checks every event type and audio format, and
   with `--wire` starts the real bridge server in front of it and plays a short fake call over the websocket (audio, transcript,
   `turnComplete`, a tool call and its result):

```bash
env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s tools/evaluate/smoke_backend.py --module template_backend --wire
env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s tools/evaluate/smoke_backend.py --module my_model --wire --opt KEY=VALUE
```

   The first command checks the template and ends with `ALL CHECKS PASSED` (the template speaks once and calls a tool). For
   your own backend pass your options (the default `--opt demo=on` is the template's). A backend that needs weights needs its
   own environment and GPU for this to load.
2. **The live bridge's own tests**, with the scripted fake backend and a scripted stand-in for the back-end agent:
   `cd baselines && env PYTHONNOUSERSITE=1 TMPDIR=../var/tmp PYTHONPATH=$PWD:$PWD/../harness/src LIVE_BRIDGE_PYTHON=../var/envs/tau2av/bin/python ../var/envs/tau2av/bin/python -s -m pytest live_bridge/tests/test_wire.py live_bridge/tests/test_adapter.py -q -p no:cacheprovider`
   (4 tests pass; `tests/test_wire.py` drives the bridge with the harness's real client: handshake, audio, a tool call, usage and its price,
   lag without dropped audio, and that keys never reach a log; copy a test from it for your backend).
3. **The harness against your bridge**, nothing billed: `baselines/live_bridge/check_harness_config.py ... --connect`
   (section 4 has the full command). It builds the real agent setup of a Computer use call (the prompt and 14 tools), the
   adapter and the price check, opens one session to your port, streams two seconds of silence and closes. The template
   backend passes it.
4. **The task files and the world's gates,** free: Computer use
   `(cd harness && env PYTHONNOUSERSITE=1 ../var/envs/tau2av/bin/python -s ../worlds/computeruseworld/scripts/validate_scenarios.py <task>)`;
   Minecraft `(cd worlds/minecraftworld && ../../var/envs/minestudio/bin/python scripts/mc_tasks.py validate $(cat ../../tasks/minecraft.txt))`;
   Pedestrian `(cd worlds/pedestrianworld && env PYTHONNOUSERSITE=1 ../../var/envs/tau2av/bin/python -s scripts/preflight_live.py ped_e01)`
   (it reports `page: STALE` until the world's browser page is built, SETUP.md section 13). Each world's README also has a free
   offline call with a scripted assistant (no model, no key); use it to check that the world itself runs on your machine.
5. **The scorer on fixtures:** `env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s tools/evaluate/selftest.py`
   builds small synthetic records in each world's shape and checks the numbers.

## 8. Run one task, a world, all five worlds

`tools/evaluate/run_slice.py` applies each world's own call command to the tasks you choose. It prints the commands and runs
nothing unless you add `--go`. **A call that runs is billed.** Start the services first (section 10), your bridge on its port,
and the VAP sidecar.

```bash
PY="env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s"
$PY tools/evaluate/run_slice.py --world all --model my-model --port 8800 --limit 1 --trial 1          # preview: one command set per world
$PY tools/evaluate/run_slice.py --world pedestrian --model my-model --port 8800 --tasks ped_e01 --trial 1 --go         # one task
$PY tools/evaluate/run_slice.py --world smart_home --model my-model --port 8800 --par 2 --trial 1 --go                 # a world's slice (68 tasks)
$PY tools/evaluate/run_slice.py --world all --model my-model --port 8800 --par 1 --trial 1 --go                        # all five worlds, trial 1
```

What it does, so you can also run any step by hand:

- **Trials and voices.** `--trial 1`, `2`, `3` set `DWO_USER_PERSONA` to `jessica`, `sarah`, `roger` (the paper's three user
  voices) and name each call `<prefix>t<trial>_<task>` (`--prefix mine_` by default). Run the three trials as three
  separate invocations; a call whose record exists is skipped, so a stopped run restarts where it stopped.
- **Parallel calls.** `--par N` runs N calls at once. A model served from one GPU or one session runs `--par 1`; an API backend
  with `concurrent = True` can run several. Computer use gives each parallel worker its own VM slot (21 and up, `--slot0`).
- **The recipe per world** (what `run_slice.py` runs, with `<call>` the call name):

| world | command (agent flags shown for your model) | where the record goes |
|---|---|---|
| Computer use | `bash worlds/computeruseworld/scripts/vm_up.sh S --owner lead --fresh --disk cuw.qcow2`, then `env LIVE_BRIDGE_KEY=local bash harness/duplex_user/tools/run_lab_episode.sh <task> <call> --slot S --set zoom=true --set cues=all --audio-native-model my-model --calc-set live.endpoint=ws://127.0.0.1:8800/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=my-model --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.<price>=<value> ...`, then `vm_down.sh S --owner lead`, then `evaluate.py score` | `var/runs/computeruseworld/scenarios/<task>/video_zoom_cues_all/<call>/`; the score is `post/evaluation.json` inside |
| Smart home | `cd worlds/homeworld && $PY scripts/run_call.py <task> --set zoom=true --live --thor-timeout-s 120 --model my-model --bridge-port 8800 --name <call>` | `worlds/homeworld/experiments/scenarios/<task>/<label>/<call>/record/stages.json` |
| Minecraft | `cd worlds/minecraftworld && MCW_AGENT_ENDPOINT=ws://127.0.0.1:8800/<live path> LIVE_BRIDGE_KEY=local bash scripts/run_call.sh <task> --live --model models/my-model --name <call>`; a whole list: `bash scripts/run_set.sh ../../tasks/minecraft.txt <run name> 5` | `worlds/minecraftworld/experiments/scenarios/<task>/<label>/<call>/record/` (`stages.json`, `reach.json`, `outcome.json`) |
| Pedestrian | `cd worlds/pedestrianworld && DWO_NL_JUDGE=live $PY scripts/run_call.py <task> --live --model my-model --bridge-port 8800 --no-render --name <call>`; a whole list with preflight, gating and a results file: `OUT=<results.tsv> PREFIX=<p> PAR=3 MODEL=my-model bash scripts/run_batch.sh $(cat ../../tasks/pedestrian.txt)` | `worlds/pedestrianworld/experiments/scenarios/<task>/video_hud/<call>/record/stages.json` |
| In-car | `cd worlds/drivingworld && CALIFORNIAWORLD_LIVE_GO_AHEAD=1 CALIFORNIAWORLD_ASSISTANT_MODEL=my-model $PY scripts/run_drive.py <task> --live --name <call>` | `worlds/drivingworld/experiments/scenarios/<task>/<video or voice>/<call>/record/outcome.json` |

  The default settings of each world are the paper's: Computer use video plus the zoom tool with every cue on; Smart home
  video plus zoom; Minecraft video plus zoom; Pedestrian video with the glasses overlay; In-car video. Do not change them.
- **Computer use prices.** Add `--price-audio-in`, `--price-image-in`, `--price-text-in`, `--price-text-out`, `--price-audio-out`
  to `run_slice.py` (USD per million units; the default is micro-dollar reporting, `audio_out` 1.0, the rest 0).
- **Spend ledgers.** Every billed call reserves money in a shared ledger first and refuses to start past its caps
  (`~/.cache/calcworld/budget_ledger.jsonl`, caps in `worlds/computeruseworld/config/world.yaml` under `calc.budget`;
  `SETUP.md` section 9). Each call stops at 10 minutes.
- **Logs.** `var/runs/logs/<call>.log` per call; bridge logs where you pointed `--log-dir`.

## 9. Score your runs

**What each call leaves behind.** Each world scores its own call from the world's record and writes a small verdict file:
every stage (ST1 to ST3) passed or not, and every cue rubric (R1 to R3) with whether it was reached and handled.

| world | verdict file | cue types are in |
|---|---|---|
| Computer use | `post/evaluation.json` (keys ST1..ST3, R1..R3, `_summary`) | the scenario's `evaluation.perceptual_additions` |
| Smart home, Minecraft | `<record>/stages.json` (`stages[]`, `rubrics[]` with `cue_type`, `reached`, `yes`) | the file itself |
| Pedestrian | `<record>/stages.json` (same shape, plus the clock-fair stage grading the paper reports, which needs `task.yaml` and `track.jsonl` in the record) | the file itself |
| In-car | `<record>/outcome.json`, key `evaluation` (`stages`, `rubrics`) | the rubric's name ("the useful or distractor cue seen or heard") |

**From a folder of records to the paper's numbers.** `tools/evaluate/score_runs.py` reads those files from any folder, builds
the same table as the released dataset (one row per stage and per cue, per task and trial), and passes it to the paper's own
aggregation in `tools/results/reproduce_tables.py` (imported, not copied): the mean over trials, then over tasks, the
task-level bootstrap of 10,000 resamples, the same three tables.

Each `--runs TRIAL=FOLDER` names the call folders of one trial; FOLDER may be a glob (quote it), and the script walks
everything below each match and reads the task id from each verdict file. Records live in different places per world, so the
calls of one trial (named `mine_t<trial>_<task>` by `run_slice.py`) are matched by name. Give the same trial number as many
times as you need, and one number per trial (three trials give `p_task@3`):

```bash
$PY tools/evaluate/score_runs.py --system "My model" \
  --runs "1=worlds/*/experiments/scenarios/*/*/mine_t1_*" "1=var/runs/computeruseworld/scenarios/*/video_zoom_cues_all/mine_t1_*" \
         "2=worlds/*/experiments/scenarios/*/*/mine_t2_*" "2=var/runs/computeruseworld/scenarios/*/video_zoom_cues_all/mine_t2_*" \
         "3=worlds/*/experiments/scenarios/*/*/mine_t3_*" "3=var/runs/computeruseworld/scenarios/*/video_zoom_cues_all/mine_t3_*" \
  --out var/mine/scores
```

(`--runs` takes the same trial number several times; quote each glob.) It prints how many calls it found per trial and per
world, lists void calls and any record it could not read, then the three tables:

- **Task success:** `S>=1`, `S>=2`, `p_task@1`, `p_task@3`;
- **Cue handling (%)** by class: visual positive, visual distractor, visual all, audio user, audio non-user, audio all;
- **`p_task@1` per world.**

Useful options:

- `--compare hf` (or `--compare <folder with the dataset's data/*.parquet>`) prints the released systems in the same tables
  next to yours (needs `huggingface_hub` for `hf`; the data is `CentificResearchLab/duplex-world-omni`).
- `--kind text_vision` for a path C system, `--kind audio_only` for a system that gets no pictures.
- `--drop-void` leaves void calls out of the numbers. They stay in by default, because the paper reports every call that ran;
  either way they are listed, and you should report how many there were.
- `--ped-grading strict` uses Pedestrian's raw strict stages instead of the paper's clock-fair rule.
- `--out DIR` writes `items.csv` (the table the aggregation read), `tasks.csv` and `report.txt`.

Rules the script applies, which are the paper's: a stage or cue the call never reached counts as not done; a cue not
applicable counts as a miss; the task score is the mean over its scored trials, the system score the mean over tasks that
have at least one scored trial (the header tells you how many tasks that is, so a partial run is visibly partial, and the
"all 360 tasks" title of the first table then means "the tasks you ran"). A cue type the script does not know is reported
and left out, never guessed (`CUE_CLASS` at the top of `score_runs.py`).

Conversation metrics (TOR@2, S_BC, response latency, dead air, UTMOSv2, voice flip) need the call's raw audio and are computed
by `metrics/` (`SETUP.md` section 12). The paper's task and cue tables do not need them.

To rescore a record after a scorer change, use the world's own rescore command (Computer use:
`(cd harness && PYTHONPATH=src $PY ../worlds/computeruseworld/scripts/evaluate.py score <record folder>)`; the other worlds have
`scripts/rescore.py`), then run `score_runs.py` again.

## 10. Requirements and costs per world

Shared by every live call: the `tau2av` env, the VAP sidecar on `127.0.0.1:8890` (CPU), and in `harness/.env.calcworld`:
`AZURE_API_KEY`, `AZURE_API_BASE`, `AZURE_API_VERSION`, `CALC_LUNA_AZURE_DEPLOYMENT` (GPT-6 Luna runs the user simulator and
its auxiliary LLM), and `ELEVENLABS_API_KEY` (the user's voice). Your own model's key or GPU is on top of these.

| world | machine | extra |
|---|---|---|
| Computer use | Linux x86_64 with `/dev/kvm` (nested virtualisation on a cloud VM), docker, about 4 cores and 10 to 12 GB RAM per parallel VM slot, 32 GB RAM for one slot, about 30 GB disk for the VM image | the VM disk `cuw.qcow2` and `osworld-calc` env (`SETUP.md` sections 3 and 5); slots 21 to 29 |
| Smart home | CPU only, 16 cores comfortable, about 4 GB RAM per AI2-THOR process, Xvfb and Mesa; no GPU, no KVM | the `homeworld` env; AI2-THOR's house program downloads on first start (`SETUP.md` section 11) |
| Minecraft | CPU (software GL under Xvfb), JDK 8, Python 3.10 `minestudio` env, about 445 MB game build; calls need a load average well under 100 | `SETUP.md` section 14; the game must keep about 16 ticks per second (see each call's `outcome.json`) |
| Pedestrian | CPU, Node 20 and headless Chromium for the 3D city, the web page built once (`npm ci && npm run build`) | `SETUP.md` section 13; `PEDESTRIANWORLD_RENDER=soft` on a machine without a GPU |
| In-car | CPU plus the world's dashcam renderer; see `worlds/drivingworld/SETUP.md` | the world's live gate reads `CALIFORNIAWORLD_LIVE_GO_AHEAD=1` |

Your model: the live bridge runs in the environment your backend needs; open models in the paper ran on one 80 GB GPU each
(`SETUP.md` section 1: run one open model per GPU at a time).

**Measured costs of recorded runs** (the user simulator, its voice and judge, plus the agent), in USD per call, to size a
budget; your model changes the agent part:

| world | GPT Live (paid API agent) | Gander (free local agent, paid brain) |
|---|---|---|
| Smart home | 0.44 mean, 1.0 max | 0.10 mean |
| Minecraft | 1.51 mean, 2.1 max | 0.09 mean |
| Pedestrian | 1.76 mean, 2.6 max | 0.13 mean |
| Computer use, In-car | not summarised here; In-car 1.3 for the one record inspected; the Computer use ledger reserves 7 USD per call | |

A free local agent therefore costs roughly 0.1 to 0.2 USD per call of user, judge and voice, about 110 to 220 USD for 1080
calls (three trials), before Computer use's heavier calls. Check the first few calls in the ledger before the batch.

## 11. Checklist: what keeps your numbers comparable

- [ ] **Same user simulator, same voice per trial.** Do not change the user's model, prompts, voice or pacing. The user is the same
      in all five worlds, with the values in the "The simulated user" section of `README.md`, and those are the defaults. Trial 1 Jessica,
      trial 2 Sarah, trial 3 Roger (`DWO_USER_PERSONA`); background voices are chosen by the harness and written to each
      call's `voices.json`.
- [ ] **Three trials of every task you report**, so `p_task@3` exists. Report `p_task@1` as the mean over trials. Say how many
      tasks you ran per world.
- [ ] **No task edits.** Use the 360 ids in `tasks/*.txt` as they are: no changed tasks, prompts, tools, cues or scorers. A run
      that touched any of them is not comparable; say what you changed if you must.
- [ ] **Paper settings.** The worlds' default settings (video and zoom on, every cue on) and the 10-minute call cap. No manual
      holds, no hints, no extra tools for your agent, no per-task tuning of its prompt. The agent gets the harness's system
      prompt and tool list unchanged.
- [ ] **Say what your system can perceive.** A system without vision or audio is reported as such (`--kind`), not pooled with
      full audio-visual systems.
- [ ] **Report void calls** (the world's flag that the call did not really run, for example a dropped line or a game that fell
      behind the clock): how many, which, and whether the numbers include them (`score_runs.py` lists them and keeps them by
      default; `--drop-void` removes them). Rerun nothing silently: report the rerun and the reason.
- [ ] **Keep the evidence.** Keep every call record, `var/runs/logs/`, the bridge logs, your `register_model.py` diff and the
      `--out` folder of `score_runs.py`.
- [ ] **Report the cost** from the ledger and the bridge's usage, and your backend's options (`--backend-opt`).

## 12. Known gaps

- **Registration touches four source files** (section 3). They are small table entries, but they are edits to the harness and
  three worlds; there is no run-time switch. Computer use takes the address and prices on the command line and needs none.
- **Minecraft prices.** In `worlds/minecraftworld/engine/scripts/run_live.py` the spend of a bridge model is booked at GPT
  Live's prices whenever `MCW_AGENT_ENDPOINT` is set. The ledger for your model is therefore wrong there (your scores are not
  affected). Compute your own cost from the bridge's usage log.
- **In-car live gate.** `worlds/drivingworld` refuses a live drive unless `CALIFORNIAWORLD_LIVE_GO_AHEAD=1` is set and
  `config/go_ahead.yaml` has an entry whose scope covers the task (an approval file with its own caps). Add your own entry
  (`who`, `date`, `scope` with `scenarios`, `levels`, `path`, `cap_usd`, `budgets_usd`) before an in-car run. The model is
  read from `CALIFORNIAWORLD_ASSISTANT_MODEL` and must be in `BRIDGES`.
- **Computer use VM owner id.** `vm_up.sh` accepts only a fixed list of owner ids (`lead`, `x1`, `v1`..`v7`, `s1`..`s6`,
  `b01`..`b15`, `l2x`, `int`); `run_slice.py` uses `lead` (`--vm-owner`).
- **The harness config check's price line.** `check_harness_config.py` expects Luna-shaped prices on its last price check;
  use the prices in section 4 for that check only.
- **Cue classes** are derived from each world's cue types (the table in `score_runs.py`). Where the released dataset's
  classes differ from this reading, a class column can differ; `--compare` next to the released systems shows it, and the
  stage metrics (`S>=1`, `S>=2`, `p_task@1`, `p_task@3`) do not depend on it.
- **Path C with your own model** goes through litellm's Responses API; only the Azure route is exercised in this package.
- **No world was run live for this guide.** The commands were checked by reading the code and by free checks only (previews,
  `--help`, the offline smoke tests, the scorer on recorded and synthetic records). Run one task per world first.
