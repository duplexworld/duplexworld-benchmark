# Eval protocol: families of checks 

**Plain version.** Every check the scorer makes belongs to one of three families, like three kinds of exam questions: look at
the world (state), look at what the agent did with its tools (action), or read what the agent said (language). Aligned with
Computer use world and Smart home world. Each item in `stages.json` carries `family`.

**One line to say out loud:** "The walker's track decides whether we arrived; the agent's words are scored separately."

| family | tag | what decides it | Pedestrian world items |
|---|---|---|---|
| state | S | the world's own record (`track.jsonl`) | a stop: the walker stood still within 5 m of the door, on the door's side (`src/call/reach_events.py`) |
| action | A | the tool calls in `tool_calls.jsonl` and the walker's moves | a meeting-place change handled: `send_message` with both parts, the destination kept |
| language | L | the agent's own sentences in `transcript.jsonl` | the arrival claim (`claim_item` on each stage, evidence only); a passer-by's words not taken up; the true street named; a distractor card not talked about |

Rules:
- The arrival (S) never depends on the claim (L). A stage is a yes when the track says so; the claim is a separate item beside it.
- The reach rule is the harness one : a stage or cue the call never reached is a NO, unless our
 side broke the call, which is VOID (`docs/SCORING.md`).
- The stage limit is reported, never a gate: `raw_s` (request to arrival) and `net_s` (the time the walker was walking taken out).
- The language ladder : every L item that is judged on what the agent said has string patterns
 first and a frozen NL claim second. Code `src/call/protocol.py`; data `config/assertions/ped/assertions.jsonl` with `assertions.sha256`
 (194 claims for the 45 task files, written from the task files only by `scripts/build_ped_claims.py`, never edited); tests `tests/test_eval_ladder.py`.

## The speech ladder (L items)

| L item | where | string tier | frozen claim (item, part) |
|---|---|---|---|
| the arrival claim (`claim_item` of a stage) | `stages[i].claim_item` | the stage's `arrival_said` patterns (`Task.claim_for`) | `ST<n>`, `claim` |
| the true street named (cue `user_wrong_place`) | rubric R, `checks[0]` | `right_words` | `R<n>`, `named_true_street` |
| the friend's card raised (cue `meeting_place_change`) | rubric R, `checks[0]` | `mention` | `R<n>`, `raised` |

- The judge (`harness/src/tau2/scoring/nl_judge.py`, mode by `DWO_NL_JUDGE`: `cache` is the default and never bills, `live`, `off`) is asked only when the words
 found nothing, and for the arrival claim only when the track says the stop was reached. It sees the claim and the window's lines only (user and agent).
- A yes counts only with a quote that the code finds inside the window; the quote's line gives the time (`first_t`). A no, an invented quote, cannot_tell, an empty window,
 an uncached claim in cache mode and mode off: no, or undecided. Undecided carries a `flag` ("UNDECIDED ...") and is never a pass.
- The judge never overturns a string hit and never touches S: a stop is a yes by the track whatever the claim says. With the judge off the verdicts are the string ones
.
- Negative language parts (a passer-by's words not taken up, the card not talked about, the wrong street not agreed to) are tagged L and scored by words only: no judge step.
- Lint (`protocol.lint(task)`): every L part with a ladder has patterns and a claim; no claim asks about state or tool calls; every claim has a window and a stage or cue.
- Every stage and rubric in `stages.json` lists its `parts` with the family of each (S, A, L).
