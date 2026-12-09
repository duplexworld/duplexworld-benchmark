# live_bridge: a local stand-in for Gemini Live

**Plain version.** The benchmark harness phones Gemini 3.8 Live over a websocket. This bridge answers that
same phone line on this machine and puts an open model (Gander or Realtime-Venus) on the other end. The
harness does not know the difference: only the number it dials, the model name and the prices change.
Think of it as a call-forwarding box: the caller keeps dialling the same way, the call is answered by
someone else.

One line to say out loud: *"the open models sit behind a Gemini-shaped socket, so every model takes the
exact same test through the exact same harness code."*

## Run

```bash
cd baselines
PYTHONNOUSERSITE=1 var/envs/minicpmo/bin/python -s -m live_bridge.server \
    --backend venus --host 127.0.0.1 --port 8765 \
    --env-file harness/.env.calcworld \
    --log-dir var/tmp/live_bridge/logs --model-path <weights>
curl -s http://127.0.0.1:8765/healthz      # {"ok": true, ...} once the weights are loaded
```

`--backend {fake,gander,venus,duplexomni,openai,qwen3omni,qwen3omni_fish,qwen3omni_el,cascade}`; `--backend-opt KEY=VALUE` passes options to the backend; `--no-delegation`
runs without Luna. The host must be a loopback address; anything else is refused. The `key` query
parameter is ignored and never logged.

## Harness side (no shared file edited)

Extra arguments to `worlds/computeruseworld/scripts/run_scenario_episode.sh` (it passes them through), with
`LIVE_BRIDGE_KEY=local` exported so the real Gemini key is not sent to the bridge:

```
--audio-native-model gander
--calc-set live.endpoint=ws://127.0.0.1:8765/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent
--calc-set live.model=gander
--calc-set live.api_key_env=LIVE_BRIDGE_KEY
--calc-set live.setup_timeout_s=60
--calc-set prices.gemini_live.audio_in_per_mtok=0.0
--calc-set prices.gemini_live.image_video_in_per_mtok=0.0
--calc-set prices.gemini_live.text_in_per_mtok=0.22
--calc-set prices.gemini_live.audio_out_per_mtok=1.32
--calc-set prices.gemini_live.text_out_per_mtok=1.32
--calc-set "prices.gemini_live.source=local live bridge, only the back-end Luna tokens are billed"
```

For Realtime-Venus use `realtime-venus-omni` in place of `gander`. `audio_out_per_mtok` carries the Luna
output rate because the harness's gate charges every output token at `audio_out` (`text_out` is recorded
only). `gemini_setup.model` follows `live.model` for these two names (harness change below), so G23 holds.

`check_harness_config.py` (harness env) loads a call's config with these items, builds the agent setup and
the adapter, runs the price checks and, with `--connect`, opens one real session to a running bridge.

### The harness change (smallest that works)

The harness accepted only `gemini-3.8-live`, and `gemini_setup.model` cannot be set from the command line.
Two hunks, both inert for every Gemini run, the originals are the upstream copies:

- `voice/audio_native/gemini/live_config.py`: `LOCAL_BRIDGE_MODELS = {"gander", "realtime-venus-omni"}`;
 `model_caps` gives them the 3.8 capability row under their own name.
- `voice/audio_native/gemini/arms.py` `_build_message`: for those names the built setup's `model` is
 `models/<live.model>`.

## DuplexOmni backend (`--backend duplexomni`, harness model id `duplexomni`)

DuplexOmni (arXiv 2606.09186, MuyeHuang/DuplexOmni, Qwen3-Omni-30B-A3B based) is served by its own stack
(thinker vLLM, talker vLLM, orchestrator) from the vanilla clone `../DuplexOmni` in the env built by
`avfd/tools/setup_duplexomni_env.sh`. Start it first, then the bridge; `backends/duplexomni.py` is an
orchestrator client and loads no weights itself.

```bash
bash live_bridge/duplexomni_stack.sh start     # one GPU, about 88 GB free needed; all on 127.0.0.1
bash live_bridge/duplexomni_stack.sh stop      # SIGTERM to each wrapper
```

The model never calls tools. Its `[THINK]` control becomes a Delegate (Luna with the session tools), and
Luna's answer returns to it as short 【...】 phrases in `from_s2`, which is upstream's System 2 channel.
The module docstring lists every difference from upstream's `simulate_video_v8.py`. Smoke:
`smoke/duplexomni_smoke.py` (no billed call).

## OmniFlow backend (`--backend omniflow`, harness model id `omniflow`)

JoyFox OmniFlow 9B (`joyfox/JoyFox-OmniFlow-9B`, revision `7c2caefd`, Apache-2.0 metadata on top of MiniCPM-o 4.5's
licence) is a LLaMA-Factory fine-tune of MiniCPM-o 4.5: only the LLM weights differ (about 2 to 3 percent relative change);
the audio and vision encoders, the TTS and token2wav are byte-identical. `backends/omniflow.py` runs it in-process on the
stock `as_duplex()` path (1 s units, OMNI mode, newest frame per unit), env `minicpmo` (transformers 4.51.0).

- **Code.** The release's own Python files cannot run the duplex path under any transformers version: under 4.51 its
 edited audio encoder layer raises TypeError (`past_key_values`), under 4.57 (its config.json) the streaming encoder and
 StreamDecoder raise AttributeError (`get_usable_length`, `key_cache`). The backend therefore loads the release's
 weights, tokenizer and configs with MiniCPM-o 4.5's Python files (revision 503e7542), the code the fine-tune came from,
 through a symlink directory built by `assemble_model_dir()` (`var/.../full-duplex/models/joyfox-omniflow-9b-basecode`).
- **Tools.** The tool list goes into the system prompt as the release's chat template renders it. A `<tool_call>` span in the
 speech stream becomes a `ToolCall` (its unit's audio withheld, JSON kept out of the text); results return as one TEXT unit
 `<tool_response>...</tool_response>`. **Measured `smoke/omniflow_smoke.py --device cpu`: the model never
 writes `<tool_call>` from the duplex path**, with one tool or with CUW's 23, although the same request as text gets a
 correct call every time. With the CUW prompt it says in Chinese that the window has been brought to the front, without
 calling anything. That is INFRA-9 again: the tool skill is real, the duplex audio path does not reach it.
 Half-duplex does reach it: the same spoken request as one audio turn through `model.chat()` (tools in the system
 turn) gave a correct `focus_window` call with one tool and with 23 (`--probes chat_min,chat_cuw`). A turn-based
 backend (VAD plus `chat()`, the qwen3omni design) is the path that would use OmniFlow's tools; it is not built.
- **Memory.** 21.8 GB right after load; the CUW tool prompt (8.8k tokens) and the window need more, so about 26 GB free.
- Server: `servers.sh start omniflow` (port 8769, `--no-delegation`); batch: `runs_base/driver.sh omniflow` (slot 24, all
 prices 0, `Usage` reports local tokens). Tests: `tests/test_omniflow.py` (fake duplex, no GPU).

## OpenAI backend (`--backend openai`, voice only by default, optional screen frames)

**Plain version.** The same call-forwarding box, but the call is passed on over the internet to OpenAI's
speech model instead of a model on this machine. One line: *"GPT Live sits behind the same Gemini-shaped
socket, so it takes the exact same test through the exact same harness code."*

`backends/openai_rt.py` is a streaming backend: it is not stepped; user audio is forwarded as it arrives
(resampled to 24 kHz, 100 ms per message) and events are passed on as OpenAI sends them. Several calls can
share one bridge (one OpenAI websocket each). Frames are dropped unless `frames=on` (see below). The key is read from
`OPENAI_API_KEY` (loaded by `--env-file`, never logged; key-shaped text in OpenAI errors is masked).

- `protocol=live` (default): OpenAI Live (`wss://api.openai.com/v1/live/sessions`, `session.start`). The Live
 voice model (`model`, default `gpt-live-1.1`) delegates to a Responses model (`reasoning_model`, default
 `gpt-6-astra`) at `reasoning_effort` (default `medium`), which holds the function tools. The setup's system
 instruction is both the Live instructions and the backend instructions (`backend_instructions=none` drops
 the second). Live has no turn-end event: `turn_gap_ms` (800) of output silence ends a turn.
- `protocol=realtime`: OpenAI Realtime (`/v1/realtime?model=`), one model with the tools,
 `session.reasoning.effort`, server VAD (`vad=semantic_vad` to change).
- Usage: Responses and Realtime tokens by modality; Live audio seconds as AUDIO prompt units of 1 ms each,
 so `audio_in_per_mtok` is USD per 1000 s of Live audio.

```bash
# bridge (no Luna; the env file supplies OPENAI_API_KEY)
env -u OPENAI_API_KEY PYTHONNOUSERSITE=1 var/envs/minicpmo/bin/python -s \
    -m live_bridge.server --backend openai --no-delegation --host 127.0.0.1 --port 8767 \
    --env-file harness/.env.calcworld \
    --backend-opt model=gpt-live-1.1 --backend-opt reasoning_model=gpt-6-astra --backend-opt reasoning_effort=medium
# one short billed session without the harness (smoke/openai_smoke.py)
env -u OPENAI_API_KEY PYTHONNOUSERSITE=1 var/envs/minicpmo/bin/python -s \
    -m live_bridge.smoke.openai_smoke --env-file harness/.env.calcworld
```

**Screen frames (`--backend-opt frames=on`, default off).** Plain version: the agent is handed a photo of the
shared screen at two moments only, when the user finishes speaking and right after a tool result comes back, so
it never watches a video, it gets a still when a person would glance at the screen. Options: `frame_detail`
(`low` default, `high`, `auto`), `max_frames_per_send` (default 1, the newest unsent frames), `user_turn_gap_ms`
(Live only, default 500). A frame is never sent twice, and a frame that arrives while the agent works waits
for the next moment. Each send is logged as `openai_frame_sent` (seq, bytes, detail, protocol, moment,
age_ms) in the session log.

- `protocol=realtime`: `conversation.item.create` with a user message holding an `input_image` part (JPEG data
 URI, `detail`). The user's turn ends at `input_audio_buffer.speech_stopped`; with `frames=on` the session
 sets `turn_detection.create_response=false` and the bridge sends the image and then `response.create`, so the
 image is always in the conversation before the answer. After a tool result: output item, image, `response.create`.
 Image tokens are counted as IMAGE from `usage.input_token_details.image_tokens`.
- `protocol=live`: the Live voice model (`gpt-live-1`) has no image input in the openai 3.29.0 SDK
 (`types/live`), so it does not see the screen. The frame goes to the Responses backend (`gpt-6-astra`, which
 holds the tools) as `response.item.create` with `item` = user message holding an `input_image` part. Live has
 no speech-stopped event, so the turn end is `user_turn_gap_ms` after the last input transcript delta; the
 frame may therefore land a little after a very fast delegation starts. Responses usage does not split image
 tokens, they are inside the TEXT input count.
- Prices: the harness prices IMAGE with `prices.gemini_live.image_video_in_per_mtok`; set it to the real image
 rate for the model (see `runs_base/driver.sh`, which refuses to start a GPT model without it).
- **GPT Live sees the screen only at the end of each user turn** (a stated property of this baseline,
 not a bug). The CUW runs use `frame_moments=user_turn_end`, `frame_detail=low`, `frame_max_side=768`, and a
 history budget (`frame_item_budget`, `frame_byte_budget`), because the Live Responses backend keeps at most
 128 items and 4,194,304 UTF-8 bytes per session and then refuses every new item (`response_input_buffer_full`;
 the first CUW sample hit it after about 27 high-detail frames and went blind). The Live API has no event to
 delete a Responses-backend item (only `decision.item.delete`, for decisions delegation), so a rolling window is
 not possible: once the budget is spent the backend gets no new frames for the rest of the call, and the bridge
 logs each skipped frame (`openai_frame_skipped`, reason `history budget`).
- GPT Live output audio is a continuous stream with digital silence between words. `silence_rms` (CUW: 50) ends
 the turn `turn_gap_ms` after the last non-silent chunk and drops silence between turns; without it the harness
 hears one agent turn for the whole call.
- GPT-Realtime turn taking (CUW): `vad=semantic_vad` and `barge_in=on`. On `speech_started` while
 model audio may still be playing at the client, the bridge sends `serverContent.interrupted` (the harness drops
 unplayed audio) and `conversation.item.truncate` to the played length. Azure: `provider=azure` (GA websocket
 `/openai/v1/realtime?model=<deployment>`, `api-key` header, endpoint and key from `AZURE_OPENAI_ENDPOINT` and
 `AZURE_OPENAI_API_KEY`).

**Who hears the call (`listening=voice`, default off).** Plain version: GPT Live is the ear and the
voice; the backend that writes its answers is deaf. No GPT-6 model takes audio input (astra, sol, 6.1-sol, 6.1-terra
on OpenAI's Responses API, astra and luna on Azure: "Audio input is not available."; Chat Completions takes
only text and image parts for them), so `client_audio=on` cannot reach any GPT-6 backend. The OpenAI models that do take
audio (gpt-audio, gpt-audio-1.5, gpt-audio-mini, gpt-realtime-2.1, gpt-live-1 itself) did not tell G G G E from G A G E
on recorded piano takes. With `listening=voice` (Live only) the Live delegation section adds that the voice answers
how something sounded itself (`LISTEN_POLICY_LINES`), and the backend gets `NO_EAR_NOTE` (client delegation: at each
hand-off; Responses delegation: in its instructions), so it no longer says "I'm not receiving the sound, check
your microphone". Pass `--backend-opt listening=voice` to the bridge to turn it on (`start_gptlive_azastra.sh` leaves it off). Tests: `tests/test_openai_listening.py`.

Harness side: `live.model=gpt-live-1.1-astra-medium` (in `LOCAL_BRIDGE_MODELS`), the rest as above.
`tests/test_openai_rt.py` drives both protocols against a fake OpenAI server on 127.0.0.1.

## Qwen3-Omni backends (`--backend qwen3omni`, `--backend qwen3omni_fish`; harness ids `qwen3omni`, `qwen3omni-fish`)

**Plain version.** Qwen3-Omni-30B-A3B-Instruct is a very good listener that takes turns, like a person on a walkie-talkie:
it waits until you stop, then hears your voice, looks at the screen, decides, presses buttons (native tool calls) and
answers. Not full duplex. One line: *"one open model hears, sees, acts and, in A, speaks; in B the same brain borrows
Fish Drama 3's voice."*

- **A, `qwen3omni`**: the model's own talker speaks, one fixed speaker (`Ethan`, the model's default). **B, `qwen3omni_fish`**:
 thinker only (the talker and code2wav are not loaded), the text goes to Fish Drama 3 sentence by sentence while the model is still writing.
- **Sidecar, not in-process.** The model lives in `qwen3omni_sidecar.py` (qwen3omni env, transformers 4.57.6, HTTP on
 127.0.0.1:8771 for A, 8772 for B). The bridge env has websockets and the bridge deps but not this transformers; two envs
 cannot share an interpreter, and the weights stay loaded across bridge restarts. The backend (`backends/qwen3omni.py`) is a
 stdlib client that owns the conversation and turn-taking, so all of that is tested without a GPU. The sidecar is stateless
 per request (it gets the whole conversation, answers one turn, streams JSON lines). `torchvision==0.29.1` was added to the
 qwen3omni env (the processor refuses to load without it; no other package moved).
- **Turn-taking.** Energy VAD with an adaptive noise floor (20 ms frames, 100 ms onset, `eot_silence_s` 0.8 hangover,
 0.4 s pre-roll, clicks under 0.3 s ignored). No Silero in the env. The bridge hands audio over in 1 s units, so the end of a
 turn is known up to 1 s late; the turn log records the audio-clock time of the end of speech.
- **Model turn.** The user's audio of that turn, the newest 3 distinct frames (user turns and tool-result turns; older turns keep
 no images), the conversation so far, the tools, tool results. Tool results are waited for (all outstanding calls, 45 s cap)
 before the next turn. The harness system prompt is passed unchanged.
- **Tools.** The bridge's OpenAI-style tools go straight into Qwen's chat template; `<tool_call>` JSON is parsed
 (string arguments, truncated JSON, numbers and booleans sent as strings are repaired against the schema) into `ToolCall`.
 No Luna delegate: the backend never emits `Delegate`; start the bridge with `--no-delegation`.
- **Speech and barge-in.** Audio is released paced in real time with a 1.5 s lead (`lead_s`). The user starting to talk drops what
 has not been released, and the history keeps only the text the user would have heard (proportional to the audio played).
 In A the talker is run on the speech text only: the tool-call JSON is cut off before the talker sees it.
- **Log per turn** (`metrics_path`, jsonl, also logger `live_bridge.qwen3omni`): trigger, user audio seconds, `eot_audio_t`,
 `first_token_s`, `model_full_s`, `thinker_s`, `talker_s` (A), `tts_first_audio_s` (B), prompt/audio/image/completion tokens,
 `frames_sent`, `audio_out_s`, `turn_wall_s`, tool calls, parse errors; plus `barge_in` lines.
- **Tests**: `tests/test_qwen3omni.py` (VAD, parsing, conversation, pacing, barge-in, sidecar and Fish HTTP layers) and
 `tests/test_qwen3omni_wire.py` (the real bridge, a fake sidecar, the websocket: spoken request, tool call, tool response, spoken reply).
- **Run**: `runs_base/driver.sh qwen3omni|qwen3omni_fish [SCEN]` (slots 29 and 30, ports 8767 and 8768);
 `runs_base/wait_and_run_qwen.sh` waits for GPU room first.
- **Memory.** A: about 66 GB of weights, so about 70 to 80 GB. B: thinker only, about 62 GB, and nothing else on the GPU.
- **B's voice is Fish Drama 3 through OpenRouter** (`fish-audio/drama-3`, `POST /api/v1/audio/speech`, `response_format=pcm`, a
 raw byte stream read as it arrives, sentence by sentence). Billed: the endpoint lists USD 0.000002 per input character (USD 2 per 1M
 characters, OpenRouter's `discount: 0.8` field is not applied, so the ledger is conservative). The key is read from
 `OPENROUTER_API_KEY` (loaded by `--env-file`, sent only in the Authorization header, never logged); `fish_usd_per_char` is required and
 a missing rate or key refuses to start. Each turn reports the characters as one `Usage` AUDIO unit each (the driver prices AUDIO out at
 2.0 USD per Mtok) and writes `tts_chars`, `tts_usd`, `tts_firsts_s`, `tts_total_s` to turns.jsonl. OpenRouter documents no sample rate for
 this model: an `X-Sample-Rate` header is honoured, else `or_pcm_rate` (44100, Fish's native); check it on the first call by ear. The local
 Fish server is still available as `fish_mode=local`.
- **Checked live.** OpenRouter answers `Content-Type: audio/pcm;rate=44100;channels=1` (the client now reads that rate; an mp3 of the
 same line also decodes at 44100). With no voice it speaks in a male default voice. `or_ref_voice=<name>` clones from
 `<fish_voices_dir>/<name>.wav` plus its `.txt`, sent as `input_references` (one clip): `synthetic_female_adult` came back female (median
 f0 201 Hz against the clip's 211; the default voice is 101 Hz). First byte 0.56 to 1.6 s with the clip (it is uploaded every request,
 about 870 kB base64), 0.26 s without.
- **ElevenLabs voice (`tts=elevenlabs`, backend `qwen3omni_el`).** The same sentence path, `POST /v1/text-to-speech/{el_voice}/stream`
 with `output_format=pcm_24000` (the bridge's rate, so no resampling), model `eleven_flash_v2_5` (world.yaml's user model; run_scenario_episode.sh runs the user on eleven_v3). Key
 `ELEVENLABS_API_KEY` (the harness's name) from `--env-file`; `el_usd_per_char` is required (0.00005, the harness's
 `prices.tts.per_kchar_usd` 0.05). Characters go out as `Usage` AUDIO units like Fish, so the driver prices AUDIO out at 50 USD per Mtok.
 Under the harness's voice policy (`tau2.user.voices`; constants copied here, not imported) A2 speaks as stock
 "Will" (`bIHbv24MWmeRgasZH58o`, young American man) on `eleven_v4_turbo` at
 `el_usd_per_char=0.00004`; Sarah is one of the three user persona voices and is never an agent's voice. The launchers
 are `baselines/open_runs/start_a2_bridge.sh` and `baselines/cascade/serve.sh`.
- **Streaming playback (`stream_play`, default true).** The model turn runs in its own thread; each sentence is queued
 for playback as soon as its voice comes back, while the thinker is still generating, and `step()` releases it. A gap between
 sentences is not an end of turn: `TurnEnd` waits for the model and the voice to finish. The user cutting in while the model is
 still generating drops every sentence not yet played (logged `barge_in` with `while_generating`, then `barge_in_tail` for the
 sentences that arrived after), the history keeps only what was heard, and tool calls still go out when the turn ends. Each
 sentence is voiced whole (one request per sentence), not released chunk by chunk. New per-turn metrics: `first_audio_play_s`
 (the end of the user's speech to the first agent audio released, the wait the user feels) and `ready_to_first_play_s` (turn start
 to first audio, also for tool-result turns). **`stream_play=false` is the old behaviour: the turn's audio is queued only after the
 whole model turn and every sentence's voice are done. Every FP8 run up to the `qwen_s2_*` batch used it.**
- **Several env files.** `--env-file` can be repeated; a later file wins for a name both set (the process environment still wins over
 all, as before). The bf16 samples load `.env.calcworld` and then `var/keys/openrouter.env`.

### Turn detection (`turn=energy|silero|smart_turn`)

Plain version: deciding "the user has finished" is a choice that changes every latency number, so it is an option, logged in
`session_start` (`turn`, `turn_params` with every threshold) and per signal (`kind: vad` lines: start, end, noise, and whether the
agent was busy; `kind: smart_turn` lines: the model's probability at each pause). Code: `backends/turn_detect.py`; tests:
`tests/test_turn_detect.py` (speech then pause, mid-sentence pause, noise burst, backchannel, barge-in, smart turn complete and
incomplete, plus the real ONNX models on a real voice clip when present).

| mode | speech detector | end of turn | source of the numbers |
|---|---|---|---|
| `energy` (default) | RMS energy over an adaptive floor, 100 ms onset | 0.8 s of quiet | this README, above |
| `silero` | Silero VAD v6: confidence 0.7, volume 0.6, start 0.2 s, stop 0.2 s | VAD stop plus 0.6 s (0.8 s of non-speech) | Pipecat 1.15.0 `audio/vad/vad_analyzer.py`, `turns/user_stop/speech_timeout_user_turn_stop_strategy.py` |
| `smart_turn` (EVA-Bench / Pipecat default) | the same Silero | at each VAD stop Smart Turn v3.2 scores the turn's last 8 s; p > 0.5 ends it, else 3.0 s of silence does | Pipecat 1.15.0 `audio/turn/smart_turn/base_smart_turn.py` (STOP_SECS 3, PRE_SPEECH_MS 500, MAX_DURATION_SECONDS 8), `local_smart_turn_v3.py` (threshold 0.5, front zero-pad, Whisper log-mel 80x800 normalised) |

- **Backchannels and noise (ours, both new modes).** While the agent is speaking or generating, speech must last 0.5 s before it is a
 barge-in, and a shorter segment is dropped as a backchannel ("mm-hm"), never a turn. With the agent silent, any segment of at least
 0.2 s is a turn, so a short "yes" still counts. Pipecat only rejects backchannels with transcripts or Krisp, so this rule is ours.
 Desktop noise is left to Silero (it scores non-speech low) plus the volume floor.
- **Volume.** Pipecat measures BS.1770 loudness (pyloudnorm) over 0.4 s mapped from -110..-10 LUFS to 0..1, smoothed by 0.2. The bridge env
 has no pyloudnorm, so RMS dBFS over 0.4 s is mapped the same way (0.6 is about -50 dBFS). The smoothing makes the onset about 0.1 s late,
 as in Pipecat.
- **Pins.** Silero: `silero-vad` 6.2.3 (MIT), `silero_vad/data/silero_vad.onnx` sha256 `1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3`,
 byte-identical to Pipecat 1.15.0's copy, run with onnxruntime 1.21.0 (minicpmo env) on CPU, 1 thread, as Pipecat runs it (512-sample
 windows plus 64 samples of context, state reset every 2 s while quiet). Smart Turn: `pipecat-ai/smart-turn-v3` revision
 `f766f81d3cfdf7737ac64aad813d91bbfd56bf93` (BSD-2), `smart-turn-v3.2-cpu.onnx` (int8, 8,679,182 bytes) sha256
 `2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f`, features from transformers 4.51.0 `WhisperFeatureExtractor(chunk_length=8)`
 (the same log-mel as Pipecat's numpy copy). Both files in `var/models/turn_models/` (ephemeral disk: re-fetch
 from the pins). Pipecat itself is not installed; its source was read at tag v1.15.0 (commit `fda1d5e0cde9625c8dcef7b653ed731c2ce63672`).
- **LiveKit turn detector: not built.** The weights on HF `livekit/turn-detector` (English tag `v1.2.2-en`, multilingual `v0.4.1-intl`) are under
 the LiveKit Model License: "you may use these LiveKit models freely but can only use them together with the LiveKit Agents framework. You
 cannot use the LiveKit models on a standalone basis or with any other frameworks." The plugin (`livekit-plugins-turn-detector` 1.8.10)
 only runs inside a LiveKit Agents job (`get_job_context()` raises outside one), and this harness is not a LiveKit Agents app, so
 `turn=livekit` refuses to start rather than lift the weights. Its defaults, for reference (livekit-agents 1.8.10 `voice/turn.py`,
 plugin `languages.json`): min_endpointing_delay 0.5 s, max 3.0 s, English threshold 0.0289, 6 turns or 128 tokens of context.

### FP8 checkpoint and GPU fit

- **Why.** Local Fish Drama 3 needs about 49.7 GB (its weights alone are 36.07 GB, so it cannot be shrunk below about 41 to 43 GB; a 12 GB
 attempt failed at startup: "Colocated GPU memory budget leaves no KV-cache headroom"). Qwen3-Omni in bf16 is 66 GB, so the two do not
 share the 95.8 GB H100. Qwen in FP8 does.
- **Source.** There is no official Qwen FP8 release of Qwen3-Omni. Used: `marksverdhei/Qwen3-Omni-30B-A3B-FP8`, revision
 `042db39a102171d5994b72ab717fade92e80061a` (about 28k downloads, the most used; the alternative `sammysun0711/...-Instruct-FP8-Dynamic`
 is compressed-tensors, per-channel). Method (the repo's card): block-wise FP8 E4M3, 128x128 blocks, `weight_scale_inv`, thinker and
 talker MoE layers quantized; vision encoder, audio tower, code2wav, embeddings, norms, MoE routers and lm_head stay bf16. Its config
 equals the original's except `quantization_config`. It ships no `chat_template.json`, so the processor is always loaded from the
 original checkpoint (`--processor-path`).
- **Runtime.** Loads in the existing qwen3omni env (transformers 4.57.6, `FineGrainedFP8Config`, Triton block-FP8 kernels), no new package.
 The checkpoint's `ignored_layers` key is not read by transformers 4.57, so the sidecar rebuilds the skip list from the safetensors index
 (every Linear without a `weight_scale_inv`, 475 of them) and passes it as `modules_to_not_convert`; checked on the meta device: the
 converted set equals the checkpoint's scaled set (26,484 layers). `python -s -m live_bridge.qwen3omni_sidecar --quant fp8 --model-path <FP8 dir>`.
 Default (`--quant none`) is unchanged bf16.
- **Memory from the checkpoint.** 34.8 GiB of weights on disk (thinker 28.45 + lm_head 0.58 + audio 1.21 + vision 1.00, talker 2.96 + code
 predictor 0.19, code2wav 0.4), so about 36 to 42 GiB at peak against about 45 GiB left beside Fish (93.6 GiB card, Fish 48.5 GiB).
- Fit test, FP8-vs-bf16 agreement and the setting used for the run: see below (filled in after the GPU tests).

## Cascade backend (`--backend cascade`; harness ids `cascade-a1-open`, `cascade-a2-closed`)

**Plain version.** A relay team instead of one model: a small listener decides you have finished, a transcriber writes
down what you said, a text model reads it, looks at the newest screen pictures and presses the buttons, and a voice
reads its answer aloud sentence by sentence. Like a call centre where the receptionist, the note taker, the expert and
the announcer are four different people. One line: *"ears, brain and voice are three separate models, and each is a
config switch."*

`backends/cascade.py` subclasses `Qwen3OmniBackend` (turn detection, the frame rule, sentence-streaming voice with
streaming playback, barge-in that keeps only the heard text, tool-result waiting, turns.jsonl) and replaces its sidecar
with `CascadeClient`: each new user audio turn is transcribed once (the transcript replaces the audio in the history),
then the brain gets the system prompt, the history, the tools and the newest 1 to 3 distinct frames (on the user's turn,
or after a "Current screen:" label on a tool-result turn, as the Qwen sidecar does) and streams text and native tool
calls back. Options: `asr=qwen3_asr|scribe`, `brain=openai|anthropic`, `voice=fish_local|fish_openrouter|elevenlabs`,
plus `turn`, `frames_per_turn`, `max_new_tokens`, and the `brain_*`, `asr_*`, `el_*`, `fish_*` settings below.

- **Cancel on barge-in (shared, qwen3omni.py).** When the user talks over a turn that is still generating,
 the model request is aborted (its socket is shut from the bridge's worker thread: vLLM, OpenRouter, Anthropic and the
 Qwen sidecar all stop streaming), the sentences not yet sent to the voice are dropped and the voice requests not yet
 started are cancelled; one already running is let finish (one sentence). The turn keeps the heard text, and tool calls
 that had not been emitted are dropped. Logged as `barge_in` with `cancelled: true` and `cancelled` on the turn. Before
 this the generation ran on and the next turn waited for it.
- **Money.** Every billed part (ASR seconds, brain tokens or OpenRouter's reported `usage.cost`, voice characters) is
 converted to USD in the bridge and sent as one `Usage` per turn in micro-USD (`AUDIO` response units), so the run
 scripts set `prices.gemini_live.audio_out_per_mtok=1.0` and every other gemini_live price to 0. Per turn,
 turns.jsonl has `asr_usd`, `brain_usd` (`usd_source` reported or rates), `tts_usd`, `turn_usd`. Scribe audio streamed
 after the last user turn is not reported to the harness (`asr_unreported_tail` at session end, a fraction of a cent).
- **Per-turn metrics added** to qwen3omni's: `asr_final_s` (end of turn decided to final transcript), `asr_text`,
 `brain_ttft_s` (brain request to its first answer token, text or tool call; reasoning excluded),
 `brain_first_reasoning_s`, `brain_s`, `brain_wait_s` (turn start to brain request, the ASR time), prompt, cached,
 reasoning and completion tokens, `asr_errors` (an ASR failure loses that turn's words, not the call).
 `first_token_s` is from the turn start (ASR included); `first_audio_play_s` is still the end of the user's speech to
 the first agent audio released, the wait the user feels.
- **Tests**: `tests/test_cascade.py` (each client against loopback fakes: multipart ASR, Scribe session, OpenAI and
 Anthropic streams with tool calls, reasoning replay, prices, key masking; the turn loop with fakes; cancel on barge-in
 on a real socket and in the loop) and `tests/test_cascade_wire.py` (the real bridge over the websocket, fake ASR, brain
 and Fish servers: spoken request, tool call, tool response, spoken reply).
- **Run**: `baselines/cascade/serve.sh asr|brain` (A1 GPU servers), `cascade/bridge.sh a1|a2`
 (bridges on 8774 and 8775), `open_runs/a1_s2.sh` and `a2_s2.sh SCEN...` (slots 27 and 26, `--set cues=all`, records
 in `video_zoom_cues_all/`, prefixes `a1_s2_`, `a2_s2_`; A1 on the open ledger, A2 on the shared ledger),
 `cascade/summarize_turns.py` for the per-call latency table.

### A1, all open

| part | model and revision | where | settings |
|---|---|---|---|
| turn | Silero VAD v6.2.3 + `pipecat-ai/smart-turn-v3` rev f766f81d, `smart-turn-v3.2-cpu.onnx` | CPU | `turn=smart_turn`, thresholds in "Turn detection" above (confidence 0.7, volume 0.6, start 0.2 s, stop 0.2 s, Smart Turn p > 0.5, fallback 3.0 s, barge-in after 0.5 s while the agent is busy) |
| ASR | `Qwen/Qwen3-ASR-1.7B` rev `7278e1e70fe206f11671096ffdd38061171dd6e5` (Apache 2.0) | vLLM 0.32.0, 127.0.0.1:8102 | `/v1/audio/transcriptions` on the detector's segment, `language=en`, temperature 0; `--gpu-memory-utilization 0.075 --max-model-len 2048 --max-num-seqs 2 --max-num-batched-tokens 2048 --limit-mm-per-prompt {"audio": 1}`; the raw `language X<asr_text>` prefix is stripped |
| brain | `Qwen/Qwen3.8-27B-FP8` rev `017b9c7af6b5689d5dd426a76e0bc077eb5ca20a` (Apache 2.0, official FP8) | vLLM 0.32.0, 127.0.0.1:8100 | thinking off (`chat_template_kwargs.enable_thinking=false`), the card's non-thinking sampling (temperature 0.7, top_p 0.8, top_k 20, min_p 0, presence_penalty 1.5), `--reasoning-parser qwen3 --enable-auto-tool-choice --tool-call-parser qwen3_coder` (the vLLM recipe's parser), `--max-model-len 32768 --max-num-seqs 4 --limit-mm-per-prompt {"image": 3, "video": 0} --enable-prefix-caching --gdn-prefill-backend triton`, `--gpu-memory-utilization 0.385`; max 1024 new tokens |
| voice | `fishaudio/drama-3` rev 78e5ab79 (Fish Audio Community License), reference voice `synthetic_female_adult` | local, 127.0.0.1:8870 (`A1_VOICE=fish_openrouter` for the hosted model, USD 2 per 1M characters) | sentence by sentence, streaming playback |

Env `envs/cascade-vllm` (Python 3.12, `vllm[audio]==0.32.0`, `transformers==5.19.0`, lock in `requirements.lock.txt`;
build script `baselines/cascade/build_env.sh`). Traps met on this box, all handled in `serve.sh`:
`~/.triton` points at a missing directory (set `TRITON_CACHE_DIR`), FlashInfer's JIT sampler needs `ninja` on PATH
(`VLLM_USE_FLASHINFER_SAMPLER=0`, env bin on PATH), and DeepGEMM's JIT wants nvcc 12.9 or newer while the system nvcc is
older (`VLLM_USE_DEEP_GEMM=0`, so FP8 GEMMs use vLLM's CUTLASS or Triton kernels). Qwen3-ASR smoke:
0.08 s for a 7.4 s clip, transcript equal to the reference apart from punctuation.

### A2, all closed

| part | model | price used | settings |
|---|---|---|---|
| turn | the same local Silero + Smart Turn v3.2 | free | as A1 |
| ASR | ElevenLabs `scribe_v2_realtime`, websocket, `commit_strategy=manual`, `language_code=en`, `pcm_16000` | USD 0.0065 per minute of audio fed (Artificial Analysis, 6.50 per 1000 min; ElevenLabs' models page gives no USD rate) | streamed: every bridge unit is fed as it arrives (100 ms chunks), the end of turn sends a commit (20 ms of silence) and waits for that commit's transcript; a dropped segment (backchannel, noise) is committed and thrown away. **A segment sent faster than real time and committed at once comes back cut short, and a second commit on the session came back empty (measured ), so segment mode is not used.** Streamed smoke: 0.05 to 0.12 s from commit to final, four different sentences correct. (Two identical sentences in a row gave an empty second transcript; not seen with different sentences.) |
| brain | Claude Sonnet 5.5 through OpenRouter, `anthropic/claude-sonnet-5.5` (slug `anthropic/claude-sonnet-5.5-20260928`) | OpenRouter models list: USD 2 / 10 per 1M in / out, cache read 0.10, cache write 2.50; the ledger gets OpenRouter's reported `usage.cost` | OpenAI-compatible chat with `tools`, images as data URIs, `reasoning: {effort: low}`, `usage: {include: true}`, no sampling parameters (non-default values are a 400 on this model), the system prompt as a text part with `cache_control` (tools render before it, so both are cached), `reasoning_details` sent back unchanged on the turn they came with |
| voice | ElevenLabs `eleven_v3`, stock voice Sarah `EXAVITQu4vr4xnSDxMaL`, `POST /v1/text-to-speech/{voice}/stream`, `pcm_24000` | USD 0.0001 per character (1 credit per character, twice Flash v2.5, which the harness prices at 0.05 per 1000) | sentence by sentence. **ElevenLabs does not call v3 a real-time model** (models page: v3 "can also be used with the Text to Speech API", no latency given; real-time: `eleven_v4_turbo` about 100 ms, `eleven_flash_v2_5` about 100 ms, `eleven_v3_conversational` about 165 ms). The HTTP stream works with v3; measured first byte 0.34 and 0.44 s against 0.15 and 0.18 s for Flash v2.5 on the same lines |

`brain=anthropic` (the Messages API directly, raw HTTP, `thinking: {type: between_tools}` with `output_config.effort`,
`cache_control` on the tools and system prompt, thinking blocks replayed unchanged unless barge-in cut the turn,
`tool_result` ids mapped to Claude's own `tool_use` ids) is built and tested against a fake server only: there is no
`ANTHROPIC_API_KEY` in the env files the bridge or harness load. `asr=qwen3_asr` with `brain=anthropic` and so on are
all valid combinations; a swap is a `--backend-opt` change.

## Wire contract (what the adapter reads, what the bridge sends)

| server message | adapter use | bridge |
|---|---|---|
| `setupComplete` | required within `live.setup_timeout_s` | sent after `backend.start` returns |
| `serverContent.modelTurn.parts[].inlineData` (`audio/*`, base64 PCM16 24 kHz) | played audio | 200 ms parts |
| `serverContent.outputTranscription.text` | transcript, released with the audio | each `TextOut` |
| `serverContent.generationComplete`, then `turnComplete` | item rotation, turn tracking | at `TurnEnd` after speech |
| `toolCall.functionCalls[{id, name, args}]` | dispatched on arrival; an id is required for a response | front calls and delegated calls |
| `usageMetadata` (`promptTokenCount`, `responseTokenCount`, `totalTokenCount`, `promptTokensDetails` and `responseTokensDetails` as `[{modality, tokenCount}]`) | summed as deltas, priced by `BudgetGate.price_gemini` | one per Luna call, modality TEXT |
| `interrupted`, `inputTranscription`, `voiceActivity`, `toolCallCancellation`, `goAway`, `sessionResumptionUpdate`, `turnCompleteReason`, `waitingForInput` | optional; absent is handled | never sent |

Client messages accepted: `setup` (system instruction and `functionDeclarations`, `parametersJsonSchema` or
`parameters`, converted to OpenAI function tools with lower-case types), `realtimeInput.audio` (any rate,
resampled to 16 kHz), `realtimeInput.video` and `mediaChunks` (JPEG; PNG converted), `toolResponse`
(`willContinue: true` acks are logged and not passed on; the final goes to the backend or the delegation),
`clientContent` (logged only).

## Decisions

- **Stepping.** Audio is cut into 1.0 s units; each unit gets the frames that arrived during it (newest
 last, at most 4), or the previous frame repeated. One worker thread steps the model; the socket loop never
 waits for it. A slow step queues later units: nothing is dropped, `lag_s` (wait before a step started) and
 `step_s` are logged per step, with a warning when a step exceeds 1.0 s.
- **One session at a time.** A second socket waits up to 8 s for the first to finish, then is closed with
 1013. The RTT gate's close and reconnect fits inside that.
- **No resumption.** A setup with a resumption handle starts a fresh model session (logged). The bridge
 never sends a handle, so the harness never asks for one.
- **Never `interrupted`.** The models handle barge-in themselves; at most about one unit of already sent
 speech still plays after they stop.
- **Delegation.** One at a time; one more waits, a newer request replaces it. Up to 12 tool calls and 120 s
 each. Each tool result goes back to Luna with the newest screen (waiting up to 1.5 s for a frame after the
 result); older screen images are replaced by a note, which bounds the cost. At the call limit Luna is asked
 once more with `tool_choice: none`; at the time limit the front model is told what was done. Luna runs
 without `reasoning_effort` (the deployment's default): litellm sends a gpt-5.4+ call that has both tools
 and `reasoning_effort` to the Responses API, and this Azure resource answers that with 404. The back-end prompt (`delegate.BACKEND_AGENT_PROMPT`) is new and needs review
 before scored runs.
- **Usage.** Only Luna tokens are reported (prompt and completion, reasoning included in completion, cached
 tokens not discounted); local models are free.

## DuplexOmni: session hand-over

**Plain version.** DuplexOmni's server takes one caller at a time, and hanging up waits until its speech engine has
said everything still queued, which can take minutes on one GPU. If the next call starts before that, its voice
channel is refused and the call runs with no agent audio. The bridge therefore makes a call either wait for a free
line or fail loudly, never run silent.

**In the bridge** (`backends/duplexomni.py`, tests in `tests/test_duplexomni.py`):
- The talker audio websocket retries a 409 three times, clearing the active session in between, as upstream's
 `simulate_video_v8.py:684-728` does.
- `start()` polls the orchestrator's `/health` until no session is active, for at most `free_wait_s` (default 40 s,
 inside the harness's 60 s setup timeout; `--backend-opt free_wait_s=<s>`), and raises if it stays busy or the audio
 stream did not open. The harness then sees a failed setup instead of a silent call.
- `duplexomni_stack.sh` keeps a restarted process's previous log as `<name>.<UTC stamp>.log` instead of overwriting it.

Order on a machine:

```bash
bash baselines/live_bridge/duplexomni_stack.sh start
bash baselines/open_runs/start_bridge.sh duplexomni --backend-opt temperature=0.8 --backend-opt prompt=session \
    --backend-opt think=model --backend-opt ctx_budget_tokens=9000 --backend-opt ctx_trim_tokens=6000 --backend-opt keep_frames=3
# one test call (SETUP.md, "Open-model baselines"), one call at a time, each only after the previous call has ended
```

What a test call must show before a series: agent audio over 0 s, the talker's median per-slice time under 0.48 s
(real-time factor under 1) with the GPU to itself, the talker finishing within seconds of the call's end, at least one
[THINK], and System 2 tool calls that act.

## Files

`server.py` (server, CLI), `backends/base.py` (the backend contract), `backends/fake.py` (scripted test
backend), `delegate.py` (Luna back-end agent), `check_harness_config.py`, `tests/` (`test_wire.py`,
`test_adapter.py` with the harness's real client and adapter; `smoke_luna.py`, billed, not collected).

Tests, in the harness env:

```bash
cd baselines
PYTHONNOUSERSITE=1 TMPDIR=var/tmp \
    var/envs/tau2av/bin/python -s -m pytest live_bridge/tests -q
```

The minicpmo env gained `litellm==1.82.6` and `openai==3.29.0` (the harness env's versions) plus their new
dependencies, installed against a constraints file of the env's own freeze, so nothing already there moved.
