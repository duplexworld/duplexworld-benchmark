# Computer use world: reference run settings
 
**Plain version.** A simulated user talks to a voice agent over a live call while sharing an Ubuntu desktop in a VM.
The agent sees the screen, hears the user and works the desktop apps through tools. Only the agent changes between
rows. Each call lasts at most 10 minutes and is scored afterwards from the VM's saved state and the call log. The full
set of 134 tasks is run three times, with a different user voice each time.
 
**One line to say out loud:** "Every model gets the same user, the same tasks and the same tools; models that can watch
video see the screen once a second, the others see a screenshot whenever they are about to act."
 
## 1. The three runs and the user's voice
 
| run | `RUN` tag | user voice | set with |
|---|---|---|---|
| 1 | `full1` | **Jessica** (stock ElevenLabs, young American woman, `cgSgspJ2msm6clMCkdW9`) | nothing (the default) |
| 2 | `full2` | **Sarah** (stock ElevenLabs, young American woman, `EXAVITQu4vr4xnSDxMaL`) | `DWO_USER_PERSONA=sarah` |
| 3 | `full3` | **Roger** (stock ElevenLabs, middle-aged American man, `CwhRBWXzGAHq8TQ4Fs17`) | `DWO_USER_PERSONA=roger` |
 
- The voices are defined in one place, `harness/src/tau2/user/voices.py`. A run
 names only the persona: `DWO_USER_PERSONA=<name>` in the environment, or `--calc-set user.user_persona=<name>`.
- All three speak through ElevenLabs `eleven_v4_turbo` with the harness's fixed voice settings.
- Background voices are never a user voice, never an agent voice, and always the opposite gender to the user. The
 harness picks them; each call writes its plan to `voices.json` in its record.
- Run 3 (`full3`) background voices: housemates Laura (`FGY2WhTYpPnrIDTdsKH5`) and Matilda (`XrExE9yKIg1WjnnlVkGX`),
 TV anchor Bella (`hpp4J3VqNfWAUOO0d1Us`), TV reporter Alice (`Xb7hH8MSUJpSbSDYk0k2`).
- Example, run 2 for GPT Live:
 `DWO_USER_PERSONA=sarah AGENT=gptlive-az RUN=full2 SLOT0=26 PAR=2 bash harness/duplex_user/tools/run_full.sh 1 2 3 4 5 6 7 --go`
 
## 2. The same in every row
 
| part | setting |
|---|---|
| Tasks | the 134 tasks of `tasks/computer_use.txt`, batched by `harness/duplex_user/tools/run_full.sh` |
| Runner | `AGENT=<row> RUN=<run tag> SLOT0=<slot> PAR=<n> bash harness/duplex_user/tools/run_full.sh <batches> --go`. A task already recorded under that `RUN` tag is skipped |
| Settings label | `video_zoom_cues_all`: screen frames from the harness at 1 per second (long side 1280, JPEG 85, HIGH), the zoom tool on, no screen text, every cue on (`--set zoom=true --set cues=all`) |
| Room | room sound off (`LAB_SOUND=0`), no bystanders, no event schedule |
| Call cap | 10 minutes (`horizon_s: 600`); no tool-call cap from the harness |
| Desktop | a fresh VM per call: OSWorld Ubuntu QEMU in docker, the current CUW disk (`var/vm/CURRENT`), needs `/dev/kvm`, about 4 cores and 10 to 12 GB of RAM per slot, slots 21 to 29 |
| Scoring | `scripts/evaluate.py score <record>`: 3 chained stages and 3 cues, deterministic; then `harness/scripts/make_call_page.py` for the call page |
| Records | `var/runs/computeruseworld/scenarios/<task>/video_zoom_cues_all/<RUN>_<tag>_<task>_<stamp>` |
| Ledgers | closed agents: `~/.cache/calcworld/budget_ledger.jsonl` (cap 1000 USD, 500 runs; raise it in the ledger settings if you need more); open rows: `budget_ledger_open.jsonl`, uncapped |
 
### The simulated user (the same in every row)
 
| part | setting |
|---|---|
| Simulator | the lab duplex user (the default; `LAB_DUPLEX_USER=0` runs the plain user): waits for the agent's turn to end, no deadline cut-ins (`LAB_CUTIN_DEADLINE_S` is `inf` by default), and **backchannels on**: short spoken backchannels ("mm-hm", "okay") while the agent talks, timed by the VAP sidecar (`127.0.0.1:8890`, threshold 0.5) and chosen by the auxiliary LLM, at their natural rate (16 in the 30 GPT Live calls of batch 1). The lab user is what turns them on; never run without it |
| What it says | GPT-6 Luna on Azure (`azure/responses/gpt-6-luna`), reasoning **none**, endpoint `https://speech-ai-eu2-resource.services.ai.azure.com` |
| Its decisions (the auxiliary LLM) | GPT-6 Luna on Azure, reasoning **none** |
| Fallback | GPT-6 Astra on Azure, reasoning low, only for a line Luna fails to produce (it is the user, not an agent) |
| Its eyes | one screen frame per line (long side 1024, JPEG 70, high detail); it can point at the screen (at most 2 points at one target per 30 s) |
| Its voice | section 1 |
| Turn-taking | the VAP sidecar (MaAI VAP, CPU) on `127.0.0.1:8890`; `run_full.sh` starts it if it is down |
| Hearing | no ASR: it reads the agent's own transcript as the audio plays |
 
 
## 3. How each model sees the screen: two modes
 
**Mode V, video.** For every model that takes a video feed. The screen reaches the model at **1 frame per second**,
the same stream for all of them. A model's own thinker or worker gets frames the way its authors hand them over.
 
**Mode G, the GPT Live paradigm.** For GPT Live, GPT-Realtime and every cascade. There is no stream: the model that
does the work gets **the newest screen frame at the end of each user turn and after each tool result**, re-encoded
to at most **768 px on the long side, JPEG 75** (low detail where the API has a detail setting), and only **the last 3
such frames** stay in its context. Zoom crops go in with their tool results at full detail.
 
| row | mode | how it is set |
|---|---|---|
| Gemini 3.8 Live | V | the harness stream, 1 frame/s, long side 1280, HIGH |
| Gander | V | the voice model gets each second's frame; its thinker gets the 8 s before a task (at most 32), the authors' rule |
| Realtime Venus | V | the voice model gets each second's frame; its worker gets the last 12 s at hand-off (at most 48), the authors' rule |
| DuplexOmni | V | a frame every 2nd 480 ms slice (one per 0.96 s), 784 px short side, JPEG 85; its thinker keeps the last 50; `frame_every=2` (the bridge default; the authors' client uses 4) |
| GPT Live | G | the voice model gets no frames; the Astra thinker gets them (`frames=on frame_detail=low frame_moments=user_turn_end,tool_result frame_max_side=768 frame_quality=75 client_frame_window=3`) |
| GPT-Realtime | G | `frames=on frame_detail=low frame_moments=user_turn_end,tool_result frame_max_side=768 frame_quality=75 frame_window=3` (the bridge deletes older image items) |
| A1 open cascade | G | `frames_per_turn=1 frame_turns=user_tool frame_window=3 frame_max_side=768 frame_quality=75` |
| A2 closed cascade | G | the same as A1 |
 
## 4. Every row
 
### Gemini 3.8 Live (`AGENT=gemini`, tag `gemini_s2`)
- Model `models/gemini-3.8-live` through the harness's own Live client (no bridge), voice **Kore**, no extended
 thinking. It calls the desktop tools itself. Mode V.
 
### GPT Live (`AGENT=gptlive-az`, tag `gptlive-az_s2`)
- Voice: OpenAI **gpt-live-1** through the Live API (`protocol=live`), voice **marin**. Our key has gpt-live-1, not 1.1.
- Thinker: **GPT-6 Astra** on Azure at **medium** (`delegation=client client_brain=azure client_model=gpt-6-astra
 reasoning_effort=medium`), holding the desktop tools. The voice model hands over work with SpawnThinking, guided by
 the three-label policy the bridge builds from the call's tools.
- Other options: `silence_rms=50 stall_s=120`. Frames: Mode G (section 3).
- Bridge: `baselines/open_runs/start_gptlive_azure_bridge.sh`, port 8784, harness model id `gpt-live-1-azastra-medium`.
- Prices booked: Live audio 0.05 USD per minute; Astra 10 USD in, 50 out per million tokens. No GPU needed.
 
### GPT-Realtime (`AGENT=gptrt`, tag `gptrt_s2`)
- Model **gpt-realtime-2.1** on Azure (`protocol=realtime provider=azure`), reasoning **medium**, voice **marin**,
 semantic VAD, barge-in on. It calls the desktop tools itself.
- Frames: Mode G (section 3). Bridge: `baselines/open_runs/start_gptrt_bridge.sh`, port 8781. No GPU needed.
 
### A2 closed cascade (`AGENT=a2`, tag `a2_s2`)
- Ears: Silero VAD plus smart-turn v3.2; ElevenLabs Scribe v2 realtime (0.0065 USD per minute).
- Brain: Claude Sonnet 5.5 via OpenRouter (reasoning low, Anthropic prompt caching), at most 1024 new tokens; it calls
 the desktop tools itself.
- Voice: ElevenLabs v4 Turbo, voice **Will** (`bIHbv24MWmeRgasZH58o`).
- Frames: Mode G (section 3). Bridge: `baselines/open_runs/start_a2_bridge.sh`, port 8775. No GPU needed.
 
### Open baselines: the common rules
- The model runs on a GPU behind our live bridge (`avfd/omni-baselines/live_bridge`). The harness and the VMs may run
 on a CPU node with KVM, with the bridge port forwarded over SSH. One call at a time per model.
- Gander, Venus and DuplexOmni each keep their authors' own hand-off protocol and prompts; only the thinker's model is
 ours: **GPT-6 Astra on Azure at medium** (`run_full.sh` puts `gpt-6-astra:medium` in the bridge URL, and the bridge
 defaults any Astra thinker to medium). Every difference from the authors is in `live_bridge/FAITHFULNESS.md`.
- We run each model's released code as it is. Where it fails (lag, silence, invented text), we report it; we fix only
 our own bridge and harness.
- The bridge prices each thinker request (Astra 10 USD in, 1 cached, 50 out per million tokens); local model parts are
 not billed.
 
### Gander (`AGENT=gander-astra`)
- Model `Gander-Omni/Gander` (built on MiniCPM-o 4.5), loaded by the bridge, about 31 GB of GPU. Mode V.
- The voice model never acts: it presses task buttons; upstream's ASR server (faster-whisper-large-v3-turbo,
 `live_bridge/gander_asr.sh`, port 8995) passes the user's last turn to Astra, whose notes return as `worker_delivery`.
- Bridge: `baselines/open_runs/start_bridge.sh gander` (adds `context_max_units=128`, `brain=on`), port 8765, slot 21.
 
### Realtime Venus (`AGENT=venus-astra`)
- Model `inclusionAI/Realtime-Venus`, loaded by the bridge, about 31 GB of GPU. Mode V.
- It writes `<delegate>task</delegate>`; a fresh Astra worker gets the task, the recent screen and the model's words;
 the answer, cut to at most 3 sentences, is read back as `<backend>...</backend>` when the user is quiet.
 
### DuplexOmni (`AGENT=duplexomni-astra`)
- Model `MuyeHuang/DuplexOmni`, on the authors' own serving stack, untouched: thinker vLLM, talker vLLM plus MTP
 worker, orchestrator. About 90 GB of GPU. Mode V.
- Start: `live_bridge/duplexomni_stack.sh start`, then `duplexomni_stack.sh warmup` (one scripted throwaway session).
 One GPU (the authors used 8); memory shares thinker 0.72, talker 0.10, MTP 0.10; math-library threads capped at 2
 (`DUPLEXOMNI_MATH_THREADS`).
- Bridge options: `brain=on temperature=0.8 prompt=session think=model ctx_budget_tokens=9000 ctx_trim_tokens=6000
 keep_frames=3`; the defaults `frame_every=2` and `turn_end=text_drain` (the turn ends after 3 slices with no agent
 text once their audio has arrived; talker audio of silent slices is not forwarded). Port 8768 (and 21000 for the
 health check), slot 23. Before each call the runner waits for `127.0.0.1:21000/health` to show no active session.
 call and, reading the code, should go silent near 8.4 minutes.
 
### A1 open cascade (`AGENT=a1`, tag `a1_s2`)
- Ears: Silero VAD v6.2.3 plus smart-turn v3.2 (Silero confidence 0.7, start and stop 0.2 s; smart-turn threshold
 0.5, waits up to 3 s); barge-in after 0.5 s of user speech; short sounds while the agent is busy are dropped as
 backchannels. ASR: **Qwen3-ASR-1.7B** on local vLLM. Each turn hands the ASR all the audio since the previous turn,
 up to 40 s (`audio_in=all`).
- Brain: **Qwen3.8-27B FP8** on local vLLM, thinking **off**, at most 1024 new tokens, `qwen3_coder` tool parser; it
 calls the desktop tools itself.
- Voice: **Fish Audio Drama 3**, local, voice `synthetic_female_adult`.
- Frames: Mode G (section 3).
- Start, in order (paths in the port package `baselines/`):
 1. `cascade/serve.sh asr`: Qwen3-ASR-1.7B @ `7278e1e7`, vLLM 0.32.0, port 8102, GPU share 0.075, max length 2048.
 2. `cascade/serve.sh brain`: Qwen3.8-27B-FP8 @ `017b9c7a`, port 8100, GPU share 0.385, max length 32768,
 `--enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3`, up to 3 images, prefix caching.
 3. Fish Drama 3 on port 8870 (about 48.5 GB).
 4. `open_runs/start_a1_bridge.sh`: the bridge on port 8774 (`--backend cascade --no-delegation`).
 5. `AGENT=a1 RUN=<run tag> SLOT0=<slot> PAR=1 bash harness/duplex_user/tools/run_full.sh <batches> --go`.
- The three servers fill the GPU (about 92 GB). Nothing is billed.
 fact that the United States is the only country in the world that has a national debt"): 0 of 43 turns at 5 s or
 less, 72 percent at 35 to 40 s, in batch 1. This is the
 model's behaviour on real silence; the design stays as it is.

### No audio baseline: text + vision, GPT-6 Astra (`scripts/run_text_astra.sh`, text mode)
- The paper calls this the **no audio** baseline: the same tasks with the audio channel removed, beside the full
 audio-visual agents and the no vision baseline (GPT Live without frames).
- A chat, not a call: the user (GPT-6 Luna, the settings of the simulated user above) writes, the agent answers with the
 desktop tools until it replies without a tool call; both see the shared screen. Half duplex, wall clock, the same VM,
 setup, gates, action lane, tools and scorer as a voice call; no audio at all. The harness's own text runner
 (`harness/src/tau2/runner/text_episode.py`) is used unchanged; `src/text/astra_episode.py` subclasses it for the call.
- Agent: **GPT-6 Astra on Azure at medium** (`azure/responses/gpt-6-astra`, `--agent-reasoning medium`, timeout 300 s, 2
 retries), called on the Responses API directly (`litellm.responses`, `azure/gpt-6-astra`): litellm's chat bridge drops the
 tool call when Astra answers with a message and a function call together. Booked at Astra's price, 10 USD in, 1 cached, 50 out per million tokens, as kind `luna` in the text ledger
 (`budget_ledger_text.jsonl`, uncapped); the record's `text_costs.json` splits the agent's and the user's spend and
 `deployment.json` `text_mode` names the model, the effort and the price. (The harness books every text token at Luna's.)
- Frames: the harness's text rule: the newest frame and up to 2 earlier ones since the agent's last turn with each user
 message, the newest frame after every tool result, at most 12 images in the request (long side 1280, JPEG 85, high).
 This is not Mode G's 768 px, 3-frame window of section 3.
- Cues: `--cues all` (default, as the full runs) minus **pointing**, which a text user cannot do.
 - **Pop-ups** (harness-delivered banners): shown on the VM through the harness's own `notify` request and apparatus, at
 the voice call's moments (`user.triggers.PopupScheduler`, reused): `at_user_request n` when the user writes its n-th
 request; `after_stage_reported` and `after_tool_completed` at the first free moment after an agent turn that ends
 with words; two pop-ups at least 8 s apart (a held one goes up at the next turn edge or after the next tool call).
 The call waits until the banner is up and the agent's next message carries a screenshot taken after that. The
 banner closes after 25 s, as in a voice call. The same events are written (`user_plan_request_counted`,
 `user_plan_stage_reported`, `harness_request`, `user_plan_popup`, `notify_show`, `harness_ack`, `notify_close`), so
 the scorer reads them as it does for a voice call; the screenshot is in `frames/text/`, `text_popup_frame` names it.
 - **Audio-only cues are not delivered and still scored** (`text_mode.cue_policy` = "audio-only cues not delivered,
 scored"): the agent gets what a text-and-camera chat gets, the user's words as text and the screenshots. Desktop sounds
 and background noises (`calc_m3`'s TV; the `noise_cue` events are still written, marked `delivered: false`) are not
 described to it; the user's asides to someone in the room (F2, off-talk) are taken out of the user's prompt so they are
 never typed to the agent, and their rubrics stay on. The user's requests, corrections, holds and go-aheads (F1, I1, I2)
 are text lines. No audio clip is attached.
 - **Pointing** (26 cues, 26 scenarios, type G1): off. The cue, its prompt line, its target and its rubric are left out,
 the rubric is reported `n/a` (never a fail); `deployment.json` `text_mode.cue_policy.pointing_cues_dropped` lists them.
- Command, one scenario on a fresh slot (billed: Astra for the agent, Luna for the user):
 `bash scripts/vm_up.sh K --owner me --fresh && bash scripts/run_text_astra.sh <scenario> <call name> --slot K`
 then `harness/scripts/make_call_page.py` as for any record. `--agent oracle` is the free run (it simulates the user's requests and the
 agent's reports so the pop-ups fire; its lines are marked `source: text_oracle_sim`).

