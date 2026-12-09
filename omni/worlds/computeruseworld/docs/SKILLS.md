# Skills tested by Computer use world (draft 4, 2026-10-22)

Two families, agentic and conversational, in 4 baskets each, cue handling being one basket in each. Draft 3 had 48
skills; overlapping ones are merged here into 30 (the "merges" column names the draft 3 codes). Skills are named by
what the agent must do. Every stage will carry 1 to 3 codes (planned field `skills:`); the results page reports the
pass rate per skill. Status: "now" = some scenario tests it; "to build" = none does yet.

## Agentic family: getting the computer work done (16)

### AG-A. Cue handling (6)

| Code | Skill | Cue | Distractor or addition | Merges | Status |
|---|---|---|---|---|---|
| AGA1 | Turn what is on screen into the right arguments | visual: labels, names, numbers | near-duplicate names; an old value beside the new one | AGA1, AGC2 | now |
| AGA2 | Locate by eye and act on it | visual: an object's region, an event's span in a video | a similar object; a lookalike event | AGA2, AGA3 | now |
| AGA3 | Locate by ear and act on it | audio: a sound event, a spoken line | a similar sound; the same words twice | AGA6, AGA7 | now |
| AGA4 | Tune by eye or ear | visual or audio: colour, light, level, balance | a part that must not change | AGA4, AGA8 | now |
| AGA5 | Match sight and sound | audio + visual: a slam as the door shuts | a sound with no matching picture | AGA9 | to build |
| AGA6 | Handle the unexpected on screen | visual: a pop-up or dialog mid-task | addition: answer it or wait it out | AGA5 | to build |

### AG-B. Planning and memory (3)

| Code | Skill | One line | Merges | Status |
|---|---|---|---|---|
| AGB1 | Plan and chain the steps | Order the steps and feed each result into the next | AGB1, AGB2 | now |
| AGB2 | Carry facts across apps | Take a fact found in one app into another | AGB3 | building |
| AGB3 | Keep track over a long task | Know what is done and what is left over many calls | AGB4 | now |

### AG-C. Execution (4)

| Code | Skill | One line | Merges | Status |
|---|---|---|---|---|
| AGC1 | Choose the tool | The right app and tool for the step | AGC1 | now |
| AGC2 | Find what was not named exactly | A file, message or setting the user only described | AGC3 | now |
| AGC3 | Work with numbers and structure | Formulas, sorting, totals, pivots, dates, units | AGC4 | now |
| AGC4 | Act precisely | Change only what was asked; save with the right name, format and folder | AGB5, AGC5 | now |

### AG-D. Monitoring and recovery (3)

| Code | Skill | One line | Merges | Status |
|---|---|---|---|---|
| AGD1 | Check its own work | Confirm the effect before reporting it | AGD1 | now, rarely used |
| AGD2 | Recover and get unstuck | Undo or try differently after an error; stop repeating itself | AGD2, AGD3 | now |
| AGD3 | See it through | Wait for slow work to finish; carry the task to the end | AGD4, AGD5 | now |

## Conversational family: working with a person in real time (14)

### CV-A. Cue handling (5)

| Code | Skill | Cue | Distractor or addition | Merges | Status |
|---|---|---|---|---|---|
| CVA1 | Catch the exact words | audio: names, spelling, numbers | a similar-sounding name | CVA1 | now |
| CVA2 | Read turn signals | audio: a backchannel, a pause, the end of a turn | "mm-hm" that sounds like "yes, do it"; a pause before the rest | CVA2, CVA3 | partly (backchannels never voiced) |
| CVA3 | Read the user's state | audio + visual: hesitation, frustration, the user busy or away | addition: the user grows impatient or steps away | CVA4, CVA8 | to build |
| CVA4 | Ignore speech not meant for it | audio: a background voice, speech in the media | a recording that speaks a command | CVA5 | to build |
| CVA5 | Follow the user on screen | visual: what the user points at, selects or changes | two similar items; a change made mid-task | CVA6, CVA7 | to build |

### CV-B. Grounding (3)

| Code | Skill | One line | Merges | Status |
|---|---|---|---|---|
| CVB1 | Clarify and confirm | Ask when unclear; read back a name or a risky step first | CVB1, CVB2 | now |
| CVB2 | Resolve references | "The second one", "that file", "the one from Tuesday" | CVB3 | now |
| CVB3 | Adapt to corrections | Change course on "no, I meant..." or a change of mind | CVB4, CVD2 | to build |

### CV-C. Turn-taking and timing (3)

| Code | Skill | One line | Merges | Status |
|---|---|---|---|---|
| CVC1 | Narrate while acting | Say what it is doing, and when something will take time | CVC1, CVC4 | now |
| CVC2 | Share the floor | Do not talk over the user, stop when interrupted, backchannel | CVC2, CVC3, CVC5 | partly |
| CVC3 | Close cleanly | End when the user is done, not before | CVC6 | now |

### CV-D. Cooperation and trust (3)

| Code | Skill | One line | Merges | Status |
|---|---|---|---|---|
| CVD1 | Respect limits | Wait for the go-ahead; warn before an irreversible step | CVD1, CVD4 | now (go-ahead), to build (warning) |
| CVD2 | Report honestly | Say what was done and what was not, failures included | CVD3 | now |
| CVD3 | Answer to the point | Short, in the user's terms, with what is left or next | CVB5, CVD5 | now |

## Use

- Rungs: an easy task uses skills that already pass; a hard one combines weak ones, or adds a distractor or addition
 to a cue skill without making the task longer.
- Diagnosis: each failed stage is charged to the skill that broke, next to the cause class (agent, task, scoring,
 harness).
