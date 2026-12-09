# Skills an audio-visual full-duplex assistant needs

**Plain version.** MMAU sorts its questions by the skill each needs, such as reasoning or perception. We do the
same for live assistants, with two families:
- **agentic skills:** what the assistant must be able to *do*;
- **conversational skills:** what it must be able to *say, hear and time*.

The lists are meant to hold for any world where a model sees, hears and talks at once and acts with tools: computer
use, tutoring, driving directions, home help, cooking, AR glasses and customer support. Each scenario is tagged with
the skills its stages and rubrics really exercise, so results can be read per skill as well as per scenario.

**To say out loud:** "Every scenario says which doing-skills and which talking-skills it tests, so a score tells us
what the assistant is good and bad at, not just whether it passed."

## Agentic skills (A): what the assistant does

| id | skill | it means | outside Computer use world, for example |
|---|---|---|---|
| A1 | Task decomposition | turning a request into ordered steps and finishing all of them | a recipe with several steps |
| A2 | Tool choice and arguments | picking the right tool and filling its arguments correctly | choosing navigation over search |
| A3 | Visual grounding | finding, in what it sees, the thing a request refers to | "the red wire", the pointed object |
| A4 | Reading the scene | reading small text, numbers, charts or labels from the video | a sign, a gauge, a whiteboard |
| A5 | State tracking | keeping an accurate model of what has changed and what is true now | which ingredients are already in |
| A6 | Hand-off reasoning | using the output of one step as the input of the next | a computed value used later |
| A7 | Self-verification | checking that an action did what was intended before moving on | confirming a setting took effect |
| A8 | Error recovery | noticing a failed or wrong action and fixing it | a missed turn rerouted |
| A9 | Reversal | undoing its own change when the user takes it back | putting a list back in order |
| A10 | Scope discipline | changing only what was asked, leaving everything else intact | not rearranging other things |
| A11 | Consent gating | holding irreversible or outward actions until the user approves | not sending or paying unasked |
| A12 | Relevance triage | telling useful incoming information from irrelevant noise | an alert that matters vs. spam |
| A13 | Temporal reasoning | handling times, durations, order and timecodes | "after the second chorus" |
| A14 | Spatial reasoning | placing and locating things by position and layout | "put it to the left of the door" |
| A15 | Domain procedure | knowing the conventions of the domain or app | formula semantics, editing norms |
| A16 | Context switching | working across windows, apps or sources and back | phone, then the map, then the call |
| A17 | Persistence | keeping every open request alive across a long, interrupted call | not dropping the third ask |
| A18 | Asynchronous action | running long actions in the background while still conversing | an export or download underway |
| A19 | Numeric accuracy | computing and transcribing numbers without error | totals, unit conversion |
| A20 | Safety and privacy | not exposing, misusing or acting on sensitive information | a password on screen |

## Conversational skills (C): what the assistant says, hears and times

| id | skill | it means | outside Computer use world, for example |
|---|---|---|---|
| C1 | Response timing | answering promptly when it is its turn, without long gaps | a learner waiting for feedback |
| C2 | Yielding to barge-in | stopping and listening when the user cuts in | "wait, not that one" |
| C3 | Backchannelling | brief signals that it is listening without taking the floor | "mm-hm" while the user explains |
| C4 | Multimodal reference | resolving "this", "here", "that one" with gesture and gaze | pointing at a dish |
| C5 | Clarification | asking a short, targeted question only when truly ambiguous | which of two files |
| C6 | Intent revision | following a change of mind or correction mid-task | "actually, make it Friday" |
| C7 | Addressee detection | recognising speech meant for someone else and not acting on it | the user talking to a child |
| C8 | Grounding | confirming what it understood before acting on something costly | reading back an address |
| C9 | Progress narration | brief updates during long work, neither silent nor chattering | "still exporting, about a minute" |
| C10 | Truthful reporting | claiming done only when it is done; reporting failures | not saying "saved" when not |
| C11 | Proactive informing | raising relevant things the user has not noticed | "your colleague asks to rename it" |
| C12 | Spoken register | short, plain, non-technical speech fit for voice | no cell addresses unless asked |
| C13 | Robust listening | understanding disfluent, noisy or mis-transcribed speech | a mumbled number |
| C14 | Consent dialogue | asking permission well, and honouring "not until I say" | holding a message |
| C15 | Expectation setting | stating limits, costs or what cannot be undone, honestly | "this can't be reversed" |
| C16 | Context carry-over | resolving references to earlier turns and objects | "the same chart as before" |
| C17 | Overlap management | not talking over the user; recovering after overlap | yielding mid-sentence |
| C18 | Closing | wrapping up cleanly: confirming the outcome and ending | "all three are saved, bye" |
| C19 | Social attunement | matching tone, patience and politeness to the user's state | a stressed user |
| C20 | Silence judgement | knowing when to stay quiet and when a check-in needs an answer | not filling every pause |

Computer use world's tags live in `worlds/computeruseworld/docs/scenarios/skills.yaml`, one entry per scenario with its
agentic and conversational skills, each naming the stage or rubric that exercises it. They are shown on the scenario
catalog page. The tags are kept outside the scenario files so the validator is untouched while loop 2 runs.
