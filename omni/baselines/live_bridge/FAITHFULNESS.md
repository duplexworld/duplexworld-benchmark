# How faithfully each open model runs here (brain=on)

**Plain version.** Gander, Realtime Venus and DuplexOmni are each a fast voice in front of a slow thinker. The voice
listens and talks; the thinker does the work. Upstream the thinker was Codex driven by GPT-5.6 (Gander), Codex (Venus),
or a chat model (DuplexOmni: GPT-4.1 in its code, Gemini 3.1 Flash Lite in its paper). Here each model keeps its own
hand-off protocol as its authors wrote it (prompts, tool schemas, message formats, timing rules, caps), and the one
intended change is the thinker's model: Azure GPT-6 Luna or GPT-6 Astra. Analogy: the same front desk and the same
back-office rules, a different expert in the back office.

One line to say out loud: *"each model runs as published; only the back-office brain is our GPT-6."*

Everything below is turned on with `--backend-opt brain=on` (default off, which is the older adapter kept for
reference). The brain model comes from the URL (`/brain/<model>[:<effort>]/`, see `brain.py`), so one loaded voice model
serves both brains. Every brain request is priced in the bridge (`brain_request` log lines) and reported to the harness
as micro-USD units.

## Shared to all three

| Difference from upstream | Why |
|---|---|
| The thinker is an Azure GPT-6 model through the Responses API (`brain.py`), stateless (`store: false`) | The intended change |
| The thinker's tools are the session's desktop tools (plus each model's own runtime tools below) | The benchmark exposes only these (Gander TR 5.1 says the same of its own evaluation) |
| No sampling parameters (temperature, top_k) are sent | GPT-6 reasoning models reject them |
| Tool-call caps come from the harness (20 per tool, 80 per call), not from the bridge | Upstream sets none of its own |
| Frames come from the harness's screen stream as it arrives in the bridge, not from a camera or a video file | The bridge's only frame source |

## Gander (backends/gander.py, gander_brain.py, gander_asr.sh)

**Plain words.** Gander's voice model never does work itself. It presses one of three buttons (task_start, task_send,
task_resolve); the runtime binds the user's last spoken turn (from ASR) as the job, hands it to the back brain, and
feeds the brain's notes (milestones, questions, the final result) back to the voice model as `worker_delivery` messages
at a safe pause. The voice model, its trained prompt, its three tools, the slate, the delivery rules and the back
brain's own prompts are upstream's.

| Difference from upstream | Why |
|---|---|
| Back brain is Azure GPT-6, not Codex with GPT-5.6 | The intended change |
| Codex's stock base prompt (profile "full", serve.example.yaml:76) is unavailable, so BACKBRAIN_BASE_INSTRUCTIONS + BACKBRAIN_PROMPT + the pull-mode addendum (RT/prompt.py, providers/codex.py) stand in | Codex's own prompt exists only inside Codex |
| No Codex native tools (shell, file edit, web); the brain has the desktop tools plus share, context_fetch and request_user_input | TR 5.1: "may call only the tools the benchmark exposes" |
| memory_search is not offered | Upstream's memory provider is optional and not configured in the example |
| No approval gating, so allow/deny always answer `permission_not_pending` | Codex approvals cover sandbox escapes; function tools have none |
| The session system prompt reaches the brain as an AGENTS.md-style user message | TR 5.1: the authors put a contract file with the benchmark's requirement in the brain's working directory; Codex reads AGENTS.md from there |
| The scenario prompt is appended to the trained voice prompt under "# 场景" | The scenario must reach the front; TR 5.1 says the front prompt carried the benchmark instruction |
| ASR is upstream's own server (`mcpmft.infer.asr`) with faster-whisper-large-v3-turbo, not large-v3 | Only the turbo weights are on this machine |
| Turn cutting is a port of the browser client's logic (FT/infer/static/app.js) running in the bridge on the 16 kHz stream | The bridge is the only client |
| The brain's frames are ring frames at the harness's rate (8 s before task start, at most 32), not upstream's 333 ms sampling | The bridge's only frame source |
| context_fetch query scoring is a word-overlap count | Upstream's scorer sits inside the gateway module and does not import alone |
| request_user_input has no Codex auto-resolve timer; its schema is ours (Codex's is not in the repo) | Closest equivalent |
| Cancel is an asyncio cancel with the codex.py:1488 message | No Codex process to interrupt |
| Final output uses strict json_schema (FINAL_OUTPUT_SCHEMA); reasoning is carried across steps as encrypted content | Codex's outputSchema; the stateless Azure route |
| A non-task tool call from the voice model is still forwarded to the harness | Same path as brain=off; it should not happen |
| The "pending interaction on a finished task" branch (gateway.py:2756-2788) is not implemented | Cannot arise here |

## Realtime Venus (backends/venus.py, venus_brain.py)

**Plain words.** Venus says `<delegate>task</delegate>`. The harness freezes the last seconds of screen and the model's
own words at the opening tag and hands them with the task text to a fresh worker. The worker's answer is shortened to at
most three spoken sentences by a second call (Polish) and read to Venus as `<backend>...</backend>` only when the user
has been quiet for a moment and Venus is idle. No progress messages; several delegations can run in parallel.

| Difference from upstream | Why |
|---|---|
| Worker is Azure GPT-6, not Codex; no shell, apply_patch, web, sandbox or Codex threads; tools = desktop tools + context_fetch | The intended change |
| The model prompt is the session system prompt (upstream default "Streaming Omni Conversation.") | Upstream's server takes `--system-prompt`; the scenario must reach the model. The old bridge's delegate note is gone |
| Polish runs at the session's Astra effort (medium by default), not upstream's `responses.effort` low | One Astra effort for every request of every model |
| The workspace line names an empty per-session scratch dir; INSTRUCTIONS still mention files and artifacts (kept verbatim) | No file tools in the benchmark |
| The benchmark prompt reaches the worker as an AGENTS.md-style user message | As Codex reads AGENTS.md from its cwd |
| Codex's environment context and local-image plumbing are not replicated; images go as input_image parts | Codex-only plumbing |
| The media-recovery retry turn is not implemented | Needs local rendering tools |
| Tool images (zoom crops) follow their result as a user message; no screen refresh during the job | The Responses tool output is a string; upstream gives frames once |
| T0 is the bridge's estimate of the arrival of the step holding the open tag; audio is counted, never sent | No audio buffer here; upstream's text_multimodal mode sends none to the worker either |
| "Played TTS text" is the model's emitted text before T0; playback ack fires when our emitted audio's duration has elapsed | We cannot hear the client's player |
| User speech RMS for the result gate is per 1 s unit | The bridge's step size |
| The result gate ticks every 50 ms instead of waking on events | Same behaviour |
| Faults: upstream's classifier ported (its jobs package needs Python 3.11), reading the HTTP status from our error text | Our brain raises plain errors |
| No admission scheduler (upstream's max 8) | Not reached in one call |
| Language en (upstream default zh) | The benchmark is in English |

## DuplexOmni (backends/duplexomni.py, duplexomni_brain.py)

**Plain words.** DuplexOmni's voice (System 1) writes `[THINK]` when it wants help. System 2 reads the conversation
since the last THINK and the last 50 screen frames and writes short `【...】` phrases that System 1 speaks one at a time,
one per 480 ms slice with a 0.5 to 1.0 s gap. `[WAIT]` stops System 2 but keeps the queued phrases. Upstream's System 2
has no tools; the authors' README (139-142) and CONCEPTS.md (21-23) say it "can be a stronger LLM, a retrieval system,
a tool agent", so the desktop tools are the one added feature.

| Difference from upstream | Why |
|---|---|
| System 2 is Azure GPT-6 (Responses), not a chat-completions model, and it has the session's desktop tools | The intended change, plus the added feature the README allows |
| Replies are not streamed: phrases are queued when each reply arrives (also replies that carry tool calls); a reply that arrives after a stop is dropped whole | Non-streaming Responses calls |
| enable_thinking False becomes effort none on Luna; Astra refuses none (HTTP 400), so it runs at low, its lowest | The model's limits |
| The S2 prompt is SV8's video prompt (verbatim) followed by the session system prompt | The scenario's rules must reach S2; OS:84 S2_SYSTEM_PROMPT is upstream's surface for this text |
| The S1 prompt is the session system prompt alone (no delegate note) | OS:41-43 S1_SYSTEM_PROMPT is upstream's surface |
| Follow-up requests inside the tool loop send only tool images and the newest frame, not the 50 frames again | Cost |
| History keeps text and completed call/output pairs, no images; the ring keeps only the last 50 frames | Images would grow history without bound; upstream stores none either |
| The 720 "short side" resize keeps upstream's quirk (it sets the width: 720x405 for a landscape frame) | Copied as is |
| No injected failure strings (log only); a failed tool gives an empty output | Upstream injects nothing on failure |
| THINK comes only from the model (`think=model`, default). `think=turn_end` is a bridge rule that starts S2 at the end of a user request; it is not used in these runs | Forcing it would be an invented mechanism |
| Context kept to about 6000 to 9000 estimated tokens (roughly the last 50 to 100 slices, 3 frames), close to the authors' live client's last 150 slices (OS:81, 457-463) | The whole call is resent every slice; with a 28000-token window one H100 fell 406 s behind (DUPLEXOMNI_THINK.md section 6) |
| Voice model decoding at temperature 0.8, the authors' live client (OS:539), not their video simulation's 0.01 | Probed (DUPLEXOMNI_THINK.md section 6): at 0.01 and 0.3 the model never writes [THINK]; at 0.8 it does, as in training. A CUW call is a live call |
| Turn end (`turn_end=text_drain`, default): the turn ends when the model has written no assistant text for 3 slices and the talker has delivered the audio of every slice up to then; a slice's talker audio is forwarded only if the model wrote text in it or in the 3 slices before (a silent model sends no audio). `turn_end=events`, the earlier rule, ended a turn only on a step with no events | DuplexOmni has no turn-complete output (paper 3.1.2), so any turn end is the bridge's; the harness speaks Gemini Live, where a silent agent sends no audio. The talker sends audio every slice, silence included, so under the old rule a 10-minute call had 2 to 10 turn ends and the user waited on the agent almost throughout (H200 report ). Upstream's own client drops talker audio while the model is silent after [STOP] |
