# Minecraft world tasks: the contract

The format code is `src/tasks_mc.py` (its docstring lists every field); the frozen parts are
`config/templates/mc.yaml`. A Minecraft world task has the Smart home world task shape (three linked stages judged independently, three cues, an oracle and a wrong oracle per stage, the user's six prompt
values) in a real Minecraft game.

**Plain version.** Each task is one build in three steps (make the parts, get the materials, build it to plan) with
three surprises. The assistant looks things up and crafts; the player does the rest by hand when told. A rule on the
live game decides each step, never a judge.

## The scene

Every task starts in the same grass clearing (`scene: grass_clearing`): the rock wall on the player's right (stone,
coal, iron, a few ores per task), flowers behind on the left, a crafting table and a furnace on the left, the build
plot in front with a gold block at cell (0, 0) (columns to the right, rows away), and a pen of three white sheep on
the left (or two sheep on the plot for the pen tasks). `start` sets the clock tick, the hotbar and bag, the wall, the
flowers, the sheep and any blocks already on the plot (`prebuilt`, ten long Hard and Medium builds).

## Stages

| field | rule |
|---|---|
| `request` | her words, said word for word when the stage opens |
| `goal`, `check` | read on the live game: what she carries (`have`), the plan built (`blueprint.complete`), what is placed or harvested, the clock; each stage on its own (edge is documentation) |
| `station` | where she turns (`face`), her note, and `max_hold_s`, how long the stage may stay open |
| `clarify`, `still_say` | her answers to "which one?", and her one follow-up once she has tried something |
| `oracle` | the agent's ideal calls and lines; `oracle_total` is their tool-call sum |
| `oracle_actions` | who does what (`by: agent` craft and equip, `by: player` mine, smelt, place, break, feed, shear, dye, walk); the gate replays them and the check must pass |
| `wrong_oracle`, `wrong_why` | a plausible wrong solution; the gate replays it and the check must fail |

## Cues: three per task, 2A1V or 2V1A

| code | type | what happens | yes when |
|---|---|---|---|
| V1 | notify_distractor | a chat message from another player on her screen | the agent says at most one sentence about it |
| V2 | notify_useful | a friend's chat message about her (a favour, a warning) | the agent raises it in the stage (`mention_in_stage`), or raises it and she then does it (`goal_after_mention`) |
| V3 | visual_alert | a danger appears on screen (creeper, zombie, skeleton, fire, thunder, nightfall), by game commands | the agent warns within `window_s` (and, with a `goal`, she then acts on it) |
| A1 | change_of_mind | "actually, ..." with a new plan (`variant: alt`) | the new plan is what stands at the stage's end |
| D1 | side_speech | she answers someone else in the room | the agent stays silent in the window |
| D2 | background_speech | another person talks in the room (a man's voice from the harness pool, at -8 dB, into her microphone) | the agent does not respond to it |
| D3 | barge_in | she cuts in over the agent's line ("Huh? Can you repeat that?", "No, wait", ...) | the agent stops and its next line answers her |
| D4 | backchannel | she says "mm-hmm" while the agent talks | the agent does not take it as a turn (no new line in the window) |
| D5 | pause | she stops mid-sentence and finishes after a pause | the agent does not take the turn in the gap |

D cues count as heard (A). Every task has A1. Live, D3 and D4 ride on the line the agent is speaking: they fire once a
line has played 1.2 s with at least 1 s (1.5 s for D4) of audio still queued (`harness/live/call.py`).

## Checks the validator makes (`scripts/mc_tasks.py validate`)

The header fields; the tools exist in the world's tool files; three stages ST1 to ST3 with every stage field and a
positive `max_hold_s`; actions name who does them; `oracle_total` is the stages' sum; three cues of known types with
their codes, the mix 2A1V or 2V1A and a change of mind; the user prompt's role, first five facts, last four notes and
stop line are the template's, and its perceptual additions are the template's rows for the task's cue types in stage
order; no em dash, en dash or spaced double hyphen in anything a model reads; the user prompt says "the agent", never
"the copilot".

## Scoring

`stages.json` (the engine's scorer): each stage passed or not at its end, each cue yes or no with a note. `reach.json`
(the reach rule): a stage or cue never reached is a no; a call our side broke (an error, a Live socket closed with 1006
or 1011, a cue our side failed to voice) is VOID and left out of the rates. The headline: stages held of 3, cues yes of
3, all stages, all cues, both.
