# Driving levels

Plain version: a driving task is hard for the same reasons a walking one is (how many decisions the route asks for,
and whether something blocks it), plus two of its own: the car moves, so each decision has a deadline (the decision
window), and the car has controls the assistant must work as well as the route (the action load). Say it out loud:
"Easy is a few asked-for things with time to spare; Hard is the same drive where the assistant has to notice what
nobody asked for, remember, and act inside a few seconds."

Related: Smart home world's level rule and Pedestrian world's taxonomy.

## 1. A stage's level

A stage is one spoken request of the driver's (src/cardrive/staged.py). It is checked only by the car's state or an
action (a control's value, where the car is, a tool that went through), never by words.

| stage kind | Easy (E) | Medium (M) | Hard (H) |
|---|---|---|---|
| control | asked, with its value ("fan to 3") | asked without a value ("a bit warmer", "it's stuffy"), or two controls, or clubbed with a navigation step | not asked: the need is seen or heard (rain, the dark, mist), or the driver is wrong (screen against glass), or put back to a value from earlier in the call |
| navigation | a named place or street, up to 3 decision points in the leg, windows of 8 s or more | 4 to 6 decision points, a freeway exit or lane choice, a look-alike sign, windows of 5 to 8 s | a disruption (a closure, a lane closed) to route round, a target to remember or to find from the scene, windows of 3 to 5 s |
| speed | a posted limit the driver asks for, readable 8 s or more | two numbers that disagree (a speed display against the sign) | a short window (3 to 5 s) or a limit nobody asks about |

Clubbing: an Easy task keeps its stages single (one control or one leg each, the third may club); a Medium task clubs
one stage; a Hard task clubs two or more, or is all controls with unasked triggers.

## 2. A task's level (Smart home world's rule)

Easy = E, E, M. Medium = M, M, H. Hard = H, H, H. The order of the stages follows the story, not the level.

## 3. The four axes, measured

Measured per task by `scripts/oracle_route.py` (decision points, windows, metres, minutes from the street network)
and from the stages (action load).

| axis | Easy | Medium | Hard |
|---|---|---|---|
| decision points (turn, exit, fork, pull-in the agent must call) | 2 to 4 | 4 to 7 | 6 or more |
| tightest decision window | 8 s or more | 5 to 8 s | 3 to 5 s |
| disruptions | none | none or one look-alike | 1 or more (closure, a lane closed, a change of plan) |
| action load (ideal tool calls, asked plus unasked) | 2 to 4, all asked | 4 to 6, 1 or 2 unasked | 5 or more, 2 or more unasked |

The agent typically acts 5 to 22 s after a sign is readable (median about 13 s). A board's
`see.read_m` sets it: about 80 m for Easy at city speed, 60 m for Medium, 40 m for Hard.

## 4. Cues (as Pedestrian world: difficulty never comes from the cues)

Three a task: two useful and one distractor, two seen and one heard or the reverse. At most one heard useful cue a task
(heard useful cues are the hardest). A heard cue is a sound of the world (the radio, a crossing guard, a horn, a
voice note) or the driver's own line only when it is a wrong belief to correct or a change of plan; never the driver
restating his request. No useful cue tests what the driver asks for himself at or before its payoff stage.

## 5. Coverage

Every task carries a region of the purple map and a part of the day, and the set spreads over both at every level:
regions downtown (Chinatown, Union Square, the Financial District), SoMa, the Embarcadero waterfront, the Bay Bridge and
Yerba Buena Island, Oakland (the toll plaza, the Maze, downtown Oakland); parts of the day morning commute, midday,
afternoon or evening, night. The weather and the light follow the part of the day.

## 6. Rules the levels rest on

- A stage that ends by pulling in at an exact spot (a meter, a door, a garage) is at least M. It gets a visible board at the
  target; an Easy task ends at a street, a turn, an exit or a kerb within the default 40 m.
- A stage that needs something noticed unasked from the picture (a sign, the weather, a wrong belief to correct) is H
  only; a Medium task holds at most one.
- Timing: a percept a stage depends on comes at least about 60 s of driving after the expected end of the stage before
  it (request k+1 plays only once stage k is met and the assistant has spoken). The car waits for a route at the start.
- Physics: a task's dew point (web/src/car/systems.js) is checked; no put-back on the fan where the world may force a
  defrost.
- Places: every destination the driver names resolves to a routable place by its short spoken name.
