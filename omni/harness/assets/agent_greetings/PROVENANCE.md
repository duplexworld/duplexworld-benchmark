# Agent greetings: where each recording comes from

Plain version: each file is the agent saying "Hi! How can I help you today?" once, in its own voice. The harness plays
it the moment a call starts (the scripted agent opening, `tau2.opening`), the way a phone line plays a recorded hello. One short real session per voice made it.

Recorded by `harness/duplex_user/tools/record_agent_greetings.py`. Each model was asked, in a short real session, to say exactly the line: its setup or session
instructions were "You are a friendly voice assistant answering a phone call." plus the prompted opening line
(`tau2.opening.instruction_line`). The raw audio was then trimmed (10 ms windows below -45 dBFS cut at both ends, 30 ms
kept, 10 ms fades) and normalised to -20 dBFS RMS over the voiced part, peak held at or below -1 dBFS. Every file is
24 kHz mono PCM16 WAV. Each `<key>.json` beside it holds the full record: model, voice, the transcript the model
reported, timings, usage, the trim and the gain.

| key | agent (setup model) | model and voice | how | recorded (UTC) | length | transcript reported | USD |
|---|---|---|---|---|---|---|---|
| `gemini_live_kore` | `gemini-3.8-live` with voice Kore (CUW, SheetsWorld, Smart home world default) | Gemini 3.8 Live, prebuilt voice Kore | Live session: setup with the line, then the kickoff `realtimeInput.text`; first audio 0.52 s after it | 21:05:43 | 1.58 s | Hi! How can I help you today? | 0.0010 |
| `gpt_live_marin` | `gpt-live-1-azastra-medium` (bridge 8784), `gpt-live-1-astra-medium` (8782), `gpt-live-1-sol-low` | OpenAI `gpt-live-1`, voice marin (the bridge default) | Live session, no delegation, silence streamed in; the model greeted on its own 0.48 s after `session.started`; `session.close` after | 21:05:46 | 1.42 s | Hi! How can I help you today? | 0.0033 |
| `gpt_realtime_marin` | `gpt-realtime-2.1-medium` (bridge 8781) | Azure OpenAI `gpt-realtime-2.1`, voice marin (the bridge default) | Realtime session: `session.update` with the line, then `response.create`; first audio 0.62 s | 21:05:54 | 2.20 s | Hi! How can I help you today? | 0.0040 |
| `cascade_a2_sarah` | `cascade-a2-closed` (bridge 8775) | ElevenLabs `eleven_v3`, stock voice Sarah `EXAVITQu4vr4xnSDxMaL` (A2's voice until ; kept for the old records) | one text-to-speech request with the line as input | 21:05:56 | 1.87 s | the input text (TTS) | 0.0029 |
| `cascade_a2_will` | `cascade-a2-closed` (bridge 8775) | ElevenLabs `eleven_v4_turbo`, stock voice Will `bIHbv24MWmeRgasZH58o` (A2's voice and model the voice policy makes Sarah a user persona; A2 moves to v4 Turbo at 0.04 USD per 1,000 characters) | one text-to-speech request with the line as input | 21:58:29 | 1.81 s | the input text (TTS) | 0.0012 |


## Not recorded (these agents run the prompted opening)

| agent | why |
|---|---|
| `cascade-a1-open` (Fish Drama 3, reference voice `synthetic_female_adult`) | the local Fish server is not running (127.0.0.1:8870 is held by a `python -m http.server` for the lab review pages) and the GPU had about 3 GB free (92.6 of 95.8 GB used), so nothing new was loaded; the hosted Fish model through OpenRouter refused with "Key limit exceeded (total limit)". Record it with `--only cascade_a1_fish` once either is back. |
| Qwen3-Omni (`qwen3omni*`), Gander, Realtime Venus, DuplexOmni, OmniFlow | their servers were down and the GPU was full; their own voices need the model loaded. |
| `gpt-realtime-2-medium`, `gpt-live-1.1-astra-medium` | older routes, not in use; no recording made. |

To add a voice: record it with the tool (`--only <key>`), add the agent to `tau2.opening.GREETING_KEYS`, and add a row
here. An agent missing from `GREETING_KEYS`, or whose file is missing, runs the prompted opening.
