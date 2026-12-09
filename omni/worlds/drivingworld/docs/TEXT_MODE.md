<!-- In-car (driving) world text + vision baseline, GPT-6 Astra medium -->
# In-car text + vision mode, the no audio baseline 

**In plain words.** The same drive as a text chat with pictures. The driver's words reach the assistant as text, with the
dashcam picture and the car's screen each time it is asked, and it answers with words and tool calls. A model that cannot do
live audio can still sit the test. Like screening a driving instructor by text messages and dashcam photos before the real drive.

The paper reports it as the **no audio** baseline (GPT-6 Astra at medium effort), beside the full audio-visual agents and the
no vision baseline (GPT Live without frames).

**One line to say out loud:** "The same drive as a text chat with photos: the assistant reads what the driver says and looks at
the camera; anything that only exists as sound never reaches it, and is still scored."

## Run it

```
cd worlds/drivingworld   # from the package root
# one task (BILLED: needs the opt-in, set by the script)
scripts/run_text.sh <name suffix> dr-e01 [dr-e02 ...]
# which is, per task:
CALIFORNIAWORLD_LIVE_GO_AHEAD=1 CALIFORNIAWORLD_ASSISTANT_MODEL=azure/gpt-6-astra-medium DWO_NL_JUDGE=live DUPLEX_BLOB_BACKUP=0 \
  $PY scripts/run_drive.py dr-e01 --live --name textastra_dr-e01_<suffix>
```

`CALIFORNIAWORLD_ASSISTANT_MODEL=azure/gpt-6-astra-<effort>` sends the call down the existing text path (`runtime.run.path_of`
returns "text" for any non-Live id); the Astra assistant is chosen by `cardrive.astra_text.is_astra_text`. Without `--live` the
mode refuses (it is always billed). The record lands in `experiments/scenarios/<task>/video/<name>/record/` (Level 2).
`DWO_NL_JUDGE=live` lets the scorer's language ladder call the judge (billed, small); `cache` (the default) never bills and
leaves an uncached claim undecided.

## How it works (`src/cardrive/astra_text.py`; the drive loop `cardrive/episode.py` is reused)

- `AstraAssistant` has the Gemini text assistant's `decide(obs)` contract (`said`, `tools`, `usd`, `tokens`), called again with
 the tool results (up to 3 rounds a turn). One `litellm.responses` call per round: model `azure/gpt-6-astra`, reasoning effort
 medium. Not `litellm.completion`: that route drops Astra's function_call when the reply also has a message. Both the message and
 the function_call items of `output` are read.
- Same tools (the harness's, as chat-completions schemas turned into Responses tools) and the same agent system prompt as the
 Live calls (it still says "audio-visual voice assistant"; left as is, as in the Pedestrian text mode).
- Each turn's text is the Gemini text assistant's: `Navigation: <alert>`, `The driver said: "..."`, `At t s. The car now (what
 changed): <json>`, plus the dashcam and the car's screen as images (`detail: high`). Only the newest turn keeps its pictures. The
 chat keeps 8 to 16 turns (cut back in one go so the prompt cache holds), with a one-line note of the turns let go.
- Spend: 10 USD in, 1 USD cached input, 50 USD out per 1M tokens (as the other worlds' text modes). Token counts incl. cached are
 in `outcome.json` `text_mode.assistant_tokens`; `astra_text.jsonl` has one row per model call (time, usage, words, calls).
 Three tries on a passing fault (time out, 429, 5xx); the last try drops the pictures.
- The driver is the same Luna as in every call, on the same prompts, as text. No TTS.

## Cue policy (ruling)

The assistant gets what a text-and-camera chat product gets: the driver's words and the pictures. Recorded as
`cue_policy: "audio-only cues not delivered, scored"` in `task.json`, `outcome.json`, `call.json` and `outcome.json` `text_mode`.

| cue | form in this mode |
|---|---|
| driver's own aside (`subject.line`), stage requests, every spoken line | text, as `The driver said` |
| seen cues (`sense: vis`: boards, screen text, mist, signs) | in the pictures; see "Wakes" |
| sound clips (`subject.sound`: radio adverts, horns, sirens, overheard speech) | NOT delivered, no note, no turn. Still fire on the cue clock and are scored unchanged. `outcome.json` `text_mode.audio_only_cues` lists them with `delivered: false` |

On the text path the loop never delivered a clip (`staged_cues.py`: the offline text path has no microphone), so no loop change
was needed for this; `AstraAssistant` additionally reads only `heard`, `alert`, the pictures, `state` and `results` of the turn's
`obs`, so stand-in-only keys (`world_cues`, `cue`, `stage_oracle`) can never leak (tested). The scorers are untouched: a text agent
can only miss a useful sound cue, and that is counted wrong at aggregation.

## Clock (decision)

The text path ran on the wall clock when live (the world moves on while a model thinks). Astra mode is the STEPPED clock
(`wall_clock` false): the world is paused while Astra and the driver think, each turn is `turn_s` (2 s; 0.25 s near a junction or
a cue) of world time, and the call ends at 600 s of WORLD time (the same 10 minute cap, `max_call_s`). So model latency costs the
baseline nothing. `outcome.json` `clock` is `step`; `world_s` is in `text_mode`. Ease-off pacing (which slows the car while a
reply is owed) only runs on the wall clock, so it is not used here.

## Wakes (what asks the assistant)

The world's `events` wake is unchanged for: the driver speaking, the next manoeuvre changing, off route, a miss, a stop at a
light, arrival, highway alerts, 30 s quiet. Two wakes fire every tick in a Live call and would be a billed call each here:
the approach tick (0.25 s) and "a new dashcam picture" (every picture turn of a staged task). In this mode only, they fire at most
once per `text_wake` world seconds since the assistant's last request: approach 1.0 s, picture 4.0 s, picture while a visual cue
is within its read distance 1.0 s (`astra_text.WAKE_GAPS`; env `CALIFORNIAWORLD_TEXT_WAKE_{APPROACH,PICTURE_FAR,PICTURE_NEAR}_S`;
recorded in `task.json` `text_mode.wake_gaps_s`). A visual cue appearing with nothing said therefore still wakes the assistant for
a new picture, within 1 s while near it. This is a design choice of this mode and a possible difference from the Live calls.

## Ledger

Its own: `experiments/text_ledger.jsonl` (a reserve row of 2 USD when the record folder is made, then the measured spend). No
per-call stop; an optional cap on this ledger alone, `CALIFORNIAWORLD_TEXT_LEDGER_CAP_USD` (unset: none). The live ledger
(`live_ledger.jsonl`, `config/go_ahead.yaml`) is neither read nor changed, and no cap was raised.

## Running many

Each call is its own process with its own sidecar and chunk; calls in separate shells are independent and the ledger is append
only, so parallel runs are safe (names must differ; never reuse one). They share the GPU renderer and the machine with any other
batch, and a call is SLOW on wall time: the stepped clock takes 0.25 s ticks near a junction or a cue, and each tick asks the
driver model. The first live call (dr-e01, 248 s of world time) took 24 minutes on a machine at load 40 and cost about 6 USD, so
budget roughly 300 USD and several hours for the 50, and run 4 to 6 at a time. The script's `timeout` is 7200 s.

## First live call

`textastra_dr-e01_1` : every stage reached (ST1, ST2, ST3), verdict pass, ended "every stage reached", 248 s of world
time, 314 turns, 111 Astra requests, 6 tool calls, 6.08 USD (Astra 5.83 of it; 965k input tokens, 447k cached, 4k output),
1426 s wall. The one sound clip (the radio advert) is listed in `text_mode.audio_only_cues` with `delivered: false`.

## Tests

`tests/test_astra_text.py` (offline, `litellm.responses` replaced): the reply keeps function calls beside a message, the call and
its reply go back in the next request, audio-only cues are not delivered, old pictures dropped, retries, model id routing, the cue
policy and withheld clips recorded, the text ledger, no dashes.
