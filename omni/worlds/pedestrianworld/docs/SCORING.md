# Scoring 

**Plain version.** A stop counts when the walker, by its own track, stands still at the right door. A call that our side broke is
thrown out (VOID), never scored against the agent. Like a race timed by a sensor at the finish line, not by what the runner says.

- Code: `src/call/scoring.py` (`score`), `src/call/reach_events.py` (the one arrival function), `src/call/void_rules.py` (VOID).
- Arrival (S): still for `still_s` (2 s) within 5 m of the door, on the door's side. Trigger kinds: `scripted` (the user's own arrival
 line, said when the same test passed), `claim` (the old evidence), `track` (the track alone).
- The agent's claim is the separate L item `claim_item` on each stage.
- A cue whose moment came and never fired is a NO (the reach rule), not n/a.
- Time: the leg limit is reported with `raw_s`, `walking_s` and `net_s`; no checkpoint, no teleport to the next stage.
- VOID rules (our side): an undelivered fixed line of ours, a card never in a picture the agent got, no picture for over 5 s in a voice
 call, a microphone more than 3 s behind (when the steady microphone is on), a provider failure (Gemini close codes 1006 and 1011; GPT
 Live error event, dropped socket, 5xx), our own error, an operator `--stop-usd` stop .
- Still the agent's, scored: the 600 s call cap, the tool-call caps (80 and 20), a stall, the agent's hang up, a normal close.
