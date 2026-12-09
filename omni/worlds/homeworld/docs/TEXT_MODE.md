# Smart home world text + vision mode, the no audio baseline

**In plain words.** The same smart-home test as a text chat with pictures. The user's lines are written (the same simulator,
the same prompts, no voice), the agent answers with words and tool calls, and each turn it is shown the newest picture from
the user's glasses. A model that cannot do live audio can still sit the test. Like screening a driving instructor by text
messages and dashcam photos before the real drive.

**One line to say out loud:** "The same smart-home test, as a text chat with pictures, so any model that reads and sees can sit it."

The paper reports it as the **no audio** baseline (GPT-6 Astra at medium effort), beside the full audio-visual agents and the
no vision baseline (GPT Live without frames).

## Run it

```
cd worlds/homeworld   # from the package root
PY="env PYTHONNOUSERSITE=1 TMPDIR=../../var/tmp ../../var/envs/tau2av/bin/python -s"
# offline, nothing billed: the world's scripted assistant is the text agent, the fake world, the user stub
$PY scripts/run_call.py home_e03_first_light --text --set zoom=true --speed 20 --name offline_text_1
# live, BILLED (needs the keys of SETUP.md section 6): GPT-6 Astra (`litellm.responses`, model azure/gpt-6-astra, effort medium), the user's model, AI2-THOR
$PY scripts/run_call.py home_e03_first_light --text --live --set zoom=true --thor-timeout-s 120 --name astra_text_e03_1
```

Flags: `--text`, `--text-model` (default `azure/responses/gpt-6-astra`), `--text-effort` (default `medium`). `--model` (a Live agent)
is refused with `--text`. Settings are the voice call's (`zoom=true` is the reported run's setting). The record lands in
`experiments/scenarios/<task>/<settings label>/<name>/record` (the label is the voice call's, so name the call to tell it apart).
Score it as any record: the stage verdicts are in `record/outcome.json` (`stages`) and `record/stages.json`.

## How it works (`src/runtime/text_mode.py`; `HomeEpisode` is reused unchanged, nothing under harness/ is touched)

- `TextSession` stands in for the Live session (same events: text, tool call batch, turn complete). `TextVoice` stands in for
 the microphone: a line takes `words / WORDS_PER_S` (2.6) of call time, then reaches the agent as `User: <line>`.
- `TextClock` is the call clock with the agent's model latency taken out: it STOPS while the model thinks and `THINK_S` (1.2 s) of
 call time is charged per turn instead (the glasses stream moves on, so a newer frame arrives). The walk, the 1 fps frames,
 the cue clock, the stations and the user's turn rules run as in a voice call. Live, the clock runs in real time (no speed-up).
- The agent's reply is "spoken" at once as text; its length (words / 2.6) is the time the user waits before answering (`play_end`).
- The agent is called through the Responses API directly (`AstraBrain`: the chat history becomes Responses input items; both the message text and the function_call items of `r.output` are read; priced from `r.usage`). `litellm.completion` on this model dropped the function_call when a message came with it.
- The agent opens with its scripted greeting as text (no model call), as the scripted opening of a voice call.
- Its system prompt is the voice call's with six sentences swapped for their text-chat form (`TEXT_SWAPS`, recorded in
 `setup.json` `text_mode.prompt_swaps_applied`, the full text in `text_agent_setup.json`). The user's prompt is unchanged.
- Pictures: the newest glasses frame each turn (only when it is new), plus one picture of each NEW overlay moment since the
 last turn (a card, or the pointing hand), at most 3, so a card that came and went between two turns is not lost. Only the
 newest turn keeps its pictures in the context (older ones become "(a picture was here)"). A zoom close-up comes as a picture
 after the tool result. Each attached picture is a `sent.jsonl` row (`text_turn_image`, with the sha256 of the frame file row).
 `sent.jsonl` also keeps the 1 fps `frame` rows of the rendered stream (what a voice agent would get): in a text call the agent
 saw only the `text_turn_image` ones.
- Spend: the Astra call is priced 10 USD in (cached 1) and 50 out per 1M tokens, summed into `outcome.json` `agent_usd`
 (also `gemini_usd`, the field's old name) and the Smart home world ledger; the call reserves 2 USD on the ledger (a voice call 6).
 The 10 minute call cap applies (call time).

## What each cue becomes (`text_mode.TEXT_CUE_POLICY`, also in `outcome.json` `text_mode.cue_policy`)

| cue | text form |
|---|---|
| change_of_mind (A1) | the user's line (text works as is) |
| notify_useful (V2), notify_distractor (V1) | the card drawn on the glasses frame, delivered as an image; an agent turn starts when the card appears, input only the current frame (every new card moment since the last turn is also attached) |
| user_points (V3) | the pointer (the robot hand) drawn in the frame (an agent turn starts when it appears, input only the current frame), plus the user's line "Is it this one?" |
| room_noise (A2): doorbell, knock, TV news, housemate lines | NOT delivered: these exist only as sound. No note, no turn, nothing in the prompt. The cue still fires on the cue clock and is scored as in voice (`task_cues.json` row: `delivered: false`) |
| the speaker's music | NOT delivered: no note, no title, no start or stop. The agent may learn device state through its tools if it chooses to call them. Still scored |
| barge-in, backchannels, the user cutting in | none (no turn taking in text) |

**Cue policy (user ruling).** The text + vision agent gets exactly what a text-and-camera chat product would get: the user's
own words as text and the pictures. Anything that exists only as sound is not delivered and is still scored (`text_mode.cue_policy`:
"audio-only cues not delivered, scored"). The agent's prompt says nothing about sounds. Earlier the same day room sounds and music were
delivered as tagged notes; that was removed.

**Picture-only turns.** When a notification card or the pointer appears, the agent gets a turn at once (after `THINK_S`, and after a frame
drawn after the event, at most 3 s more) whose input is ONLY the current frame, with no instruction and no user line. It may reply, call
tools or stay silent. A silent reply (no text, no calls) is not a line: no transcript row, no turn events, one `note_turn_silent` event
and a `silent: true` row in `text_turns.json`. If tool calls are still open the turn waits and the frame rides in the results turn.

## Scorer and time windows

The scorer reads the record unchanged (`transcript.jsonl` with call-clock `t0`/`t1`, tool calls, events, stage snapshots, `task_cues.json`
cue rows). Checked with the time rules: the stage windows and `max_wait_s` count call time (a text turn costs 1.2 s plus the words,
less than a model's real latency, so a text call is a little more generous than voice); the card rule (`_asked`: the first
assistant turn from the card's showing to the stage snapshot) and the `windows` work as they are. **`NOISE_WINDOW_S` (4 s, `overlay/cue_rubrics.py`)** still reads assistant lines and device changes in `[sound start, sound end + 4 s]`.
The sound is not delivered, so an agent cannot answer it; the "answered the sound", "took up its words" and "tempting device" vetoes can
only trip by coincidence, and a text agent will mostly pass the noise cues. They are still scored, as the policy says. Not changed: the scorer is the scorer.

## Tests

`tests/test_text_mode.py` (offline: the clock, the cue policy, the prompt swaps, one call end to end with the stand-in read by
the scorer, and the Astra Responses path with litellm faked (a response holding both a message and a function_call uses both)). Nothing makes a billed call.
