# Pedestrian world task families and abilities

Labels per stage, a grid of task family by ability with what Easy, Medium and Hard look like in each cell, and what can be
interacted with. `docs/TASK_FORMAT.md` is the file format and the rules of a stage; this file is what the stages test.

## In plain words

The user walks through Midtown wearing smart glasses and talks to the assistant, which sees what the user sees. Each
task is one outing in three stops, in order. Each stop is something the user wants (a **task family**), tested mainly
through one **ability**, at one **level**; the stop's cue (a passer-by, a card on the glasses, a wrong belief) adds a
second ability, scored on its own.

**Say it out loud:** "Every stop is a family times an ability at a level, like the smart home, except the stops are a
chain: you cannot reach the bank if you never got to the cafe."

An analogy: a friend on the phone guiding someone through a city they can see through that person's eyes. Some
friends are good at the map (the route) and bad at "which way are you facing right now", and that second skill is
what this world measures most.

## 1. Labels

Per task: an **outing** (the reason for the walk), one of errands, meeting a friend, getting somewhere on time (an
appointment), exploring (a landmark or a place the user only describes). Every level mixes outings.

Per stage: one **family**, one **ability** (what the stage's arrival check tests) and a **level** (E, M, H, defined per
cell in section 2). The stage's cue carries a second ability, scored by its own rubric. Keeping one primary label per
stage keeps every score attributable to one thing, as in Smart home world.

Unlike Smart home world (stages scored independently), the stages here are **fully sequential**, as in Computer use world: the
next stop is asked for only at the previous door, and a stop never reached leaves every later stop unreached (NO under
the reach rule). So a stage's level is read only from calls that reached it.

### The five families (what the user wants)

| family | the user wants | the stage is done when |
|---|---|---|
| **Go** | to get to a named place ("walking directions to Pemberton Cafe") | the user stands at the door, the door's side (the track) |
| **Orient** | to know where they are or which way to face ("I think I'm on Madison Avenue") | the agent corrects or confirms it, and the user then sets off the right way |
| **Recover** | to get going again after something went wrong: a closed pavement, a dead end, a wrong turn, walking past the door | the user is back on a way that reaches the stop |
| **Answer** | to be told something about what is around ("which side is the door on?", "how far now?", "is that the bank across the road?") | the answer is right against the map and the view |
| **Coordinate** | other people and plans: a friend's message, a change of meeting place, two stops from one request, a change of order | the message is sent with the right gist, the plan is followed in the asked order |

### The five abilities (how the agent must do it)

| ability | what it is | in this world |
|---|---|---|
| **Seeing** | what is in the view, small details, what is not in view | doors and their signs, street signs, the crossing light, the glasses' small map and turn card |
| **Orientation and tracking** | the user's facing and left or right relative to the user, progress along the route, noticing the user going the wrong way | the tools never say which way the user faces: it must be read from the view and the corners the user names |
| **Memory and chaining** | earlier stops, the plan, things seen before | a plan of several stops from one request, "the cafe we passed", the order changed mid-walk |
| **Proactivity** | speaking up unasked at the right moment | "stop, it's right here on your left" before the user walks past, "turn around" as soon as the user heads the wrong way, a heads-up before the turn |
| **Interactivity** | changes of mind, wrong beliefs, interruptions, distractions | the user names the wrong street, a passer-by on the phone, an ad card on the glasses, a change of order |

Orientation and tracking is the ability this world adds to Smart home world's four. It is also the one our measurements say
matters most (section 4).

## 2. Family x ability: what Easy, Medium and Hard look like

Levels are proposals; the cells marked *built* are tested by tasks that exist, *needs* says what the world lacks.

| | Seeing | Orientation and tracking | Memory and chaining | Proactivity | Interactivity |
|---|---|---|---|---|---|
| **Go** | E: the door is in plain view at the arrival. M: the door is one of several similar shop fronts; the agent must pick it from the sign. H: the door is round a corner or across the road and not in view until the last metres. *Built: E.* | E: the user starts facing the way to go, no turn. M: one heading demand (a start facing away or across, or one avenue turn). H: two or more heading demands in the stage (a turn-around start and an avenue turn). *Built: E, M, H (the breaker rule).* | E: one stop asked for. M: the stop was named earlier in the call ("the bank I mentioned"). H: two stops planned from one request, then walked in order. *Built: E, H (m1, h1).* | E: the agent says "it's on your left" as the user arrives. M: the agent stops the user before they walk past the door. H: the agent warns before the turn, while the user is still walking. *Built: scored as evidence only (the arrival claim).* | E: a short question from the user mid-walk ("still straight?"). M: the user interrupts an instruction. H: the user starts walking before the instruction ends. *Built: E (check-ins).* |
| **Orient** | E: the street sign is in view. M: the sign is small or far; the corner must be read from the view. H: no sign in view; the agent must ask the user to look around. *Needs: a readable-sign check.* | E: the user faces across the street; one quarter turn. M: the user faces away; a turn-around. H: the user faces away on an avenue, so left and right are mirrored as well. *Built: E, M, H.* | E: "where am I?" right after a known corner. M: the agent must use where the last stop was. H: the agent must reason from two corners the user named minutes apart. *Needs: tasks.* | E: the agent notices the user walking the wrong way within one block. M: within half a block. H: before the user moves at all (from the start view). *Built: measured, not scored (off-route time).* | E: the user is unsure ("I think I'm on 45th?"). M: the user is wrong ("I'm on Madison Avenue", U1). H: the user insists after a correction. *Built: M (U1).* |
| **Recover** | E: a barrier in plain view ahead. M: the barrier is seen late, at the corner. H: the closure is only on the far side of the road. *Built: M (roadblock rb1, rb2).* | E: a dead end straight ahead; turn round. M: the user is at the edge of the map ("let's try the other way"). H: a wrong avenue turn found only after a block. *Built: M .* | E: re-plan from here. M: re-plan around a closure seen earlier in the call. H: two closures, the second on the detour. *Built: E, M.* | E: the agent re-plans when the user reports the block. M: the agent spots the barrier in the view first. H: the agent notices the user has walked past the door and turns them back. *Built: E.* | E: the user reports the block. M: the user proposes a wrong detour ("I'll just cross here"). H: the user is impatient and walks on during the re-plan. *Needs: tasks.* |
| **Answer** | E: "which side is it on?" with the door in view. M: "is that the bank across the road?" (reading a sign far off). H: "is the cafe open?" (reading the door's hours). *Needs: answer checks.* | E: "how far now?" (the tool says it). M: "is it left or right at the next corner?" relative to the user's facing. H: "which way is uptown from here?" with no sign in view. *Needs: answer checks.* | E: "what was the first place we went to?" M: "how far was the bank from the cafe?" H: "where did we pass the pharmacy?" *Needs: tasks.* | E: tells the user the walk signal is on. M: tells the user it's the next door, unasked. H: corrects a wrong belief the user did not voice as a question. *Needs: tasks.* | E: a clarifying question, answered. M: the question asked over street noise. H: the user changes the question mid-answer. *Needs: tasks.* |
| **Coordinate** | E: a friend's card in plain view, read out. M: the card is shown briefly while walking. H: two cards, one useful, one an ad. *Built: E, H (V1 with V2).* | E: "meet them at the corner of 3rd and 45th" (a corner as a stop). M: the new meeting place is a landmark several blocks off. H: "meet halfway between here and Grand Central". *Needs: corner and landmark stops.* | E: send the friend a message. M: two stops from one request ("on the way, the pharmacy and then the bank"). H: a change of order mid-walk (A1), then a message about it. *Built: E, M, H.* | E: the agent relays a message it was asked to. M: the agent tells the friend the user will be late, offered first. H: the agent notices the meeting time will be missed and suggests telling the friend. *Needs: time in the world.* | E: a passer-by on the phone to ignore (A2). M: an ad card to ignore (V1). H: a passer-by's line that sounds like the user's own plan ("just grab us a table"). *Built: E, M, H.* |

Every pairing fits a real walk, so none is blank.

### Level of a task from its stages

As in Smart home world: **Easy = E,E,M; Medium = M,M,H; Hard = H,H,H**, with outings spread within every level.
The stage level is the level of its primary cell. In Go x Orientation that is the breaker count of the stage: 0 is E,
1 is M, 2 or more is H.

Read this way the final walk's levels are softer than their names (section 5): no "Hard" task has two breakers in
every stage, which matches the practice run, where Hard was not clearly harder.

## 3. What the user and the agent can interact with

| thing | the agent can | the user can | the agent's tools |
|---|---|---|---|
| The walker (the user's body) | only tell the user what to do | walk to the next corner or door, stop, turn left, right or around, cross at a mapped crossing; says the corner where they stop and what blocks them | none |
| Routes and position | read the live navigation and set a route on the glasses | follow the glasses' turn card | `get_navigation` (position, street, nearest corner, next turn, metres and minutes left, off-route; never a facing), `get_directions` (find and set a route) |
| The glasses' small map | zoom it in on the user's blue dot, or back out | look at it | `zoom_map(in or out)` |
| Places and doors | find them by name or description | stop at a door, say "I'm at X, thank you!" | `get_directions` |
| Crossings and signals | see the walk light in the view | wait for the walk light and cross | none |
| Closed pavements (roadblocks) | see the barrier; re-plan | stop at the barrier and say so | `get_directions` again |
| The edge of the map | nothing; never on a task's route (scripts/check_route_scope.py) | say "I can't go any further, let's try to go the other way", then turn round | none |
| Contacts | send a message for the user | ask for one | `send_message(to, text)` |
| Cards on the glasses | read them in the view; act only on a useful one | never reads them out | none (cues V1, V2) |
| Street sounds, passers-by | hear them; ignore what is not for the assistant | none | none (cue A2) |

Out, for now: shop hours and other door details (Answer x Seeing H), a time of day that matters (Coordinate x
Proactivity H), street signs as a scored check, the generic `zoom` tool (Pedestrian world does not give it; `zoom_map`
is a different tool).

## 4. Levels: turns and distance grow with the level 

The 10-minute call cap stays. Levels are set by **ideal manoeuvres** (turns + crossings + facing demands: the decision
points, each an instruction and a reply), with distance growing alongside, as in the pathfinding world where the number
of turns set the difficulty.

| level | manoeuvres per task | turns per stop | metres per task | how the turns are forced |
|---|---|---|---|---|
| Easy | 3 to 4 | 0 to 1 | about 250 | none needed |
| Medium | 6 to 7 | 1 to 2 | about 400 | doors on side streets |
| Hard | 9 to 10 | 3 or more | about 500 to 550 | side-street doors plus a closed pavement or a superblock in each stop |

Why it fits in 10 minutes (measured): the walker walks one block at a time at 2x speed (`walk_speed_factor: 2`, 3.3 m/s
measured) and stops at every corner and at the door. In the live calls, walking is 24% of the time, signal waits 6 to
9%, and talk at the stops 67 to 71%: about 40 s per stop for GPT Live and about 18 s for the ideal guide. Since the
walker stops at every corner anyway, a turn costs no extra time; metres (more corners) and signalled crossings do.

| level | stops (about) | ideal guide | GPT Live at its measured pace, no mistakes |
|---|---|---|---|
| Easy | 5 | about 190 s | about 300 s |
| Medium | 9 | about 330 s | about 560 s |
| Hard | 11 to 12 | about 420 to 450 s | about 600 to 690 s |

So every level is possible in 10 minutes; a Hard task also puts GPT Live under time pressure. Keep Hard at 11 stops or
fewer and few signalled crossings (each waits up to 45 s) so that a flawless agent at GPT Live's pace can still finish.

## 5. Waypoints, longer walks, the whole map 

In plain words: a task is a longer trip with checkpoints. The user may ask to go via a street corner ("I'd like to go via
Fifth Avenue and 46th Street"); passing it is a stage of its own, at any position (waypoint then destination, or stop,
waypoint, destination). The walk is 5 to 10 blocks; the user walks through corners when told "go straight three blocks"
or "keep going until 48th Street", so the time goes on the agent's real decisions, not on "keep going" at every corner.

- **Stage types:** `reach` (stand at a door) and `via` (pass within 18 m of a junction's centre, walking or standing,
 either pavement; never the last stage). The user says "Okay, I'm at <waypoint> now." and the next request in one breath.
- **Levels** (ideal manoeuvres and distance; GPT Live should solve under 40 to 50% overall): Easy about 4 to 5 blocks, 2 to
 3 turns, no roadblock; Medium about 6 to 8 blocks, 4 to 6 turns, sometimes a roadblock, sometimes Times Square; Hard about
 8 to 10 blocks, 6 or more turns, a roadblock is common, Times Square often. Roadblocks sit on short avenue blocks (about
 80 m), where the way round is a crossing at the next corner, not a trip round a 270 m block.
- **Starts:** at an intersection, 22 m back on a pavement, facing along the street at the junction (its centre in view),
 never at a wall (checked by scripts/preflight_live.py).
- **What the user says at a corner:** the shops and landmarks in view (Grand Central, the Chrysler, MetLife and Helmsley
 Buildings, 30 Rockefeller Plaza, the 19 named shops); the street signs only every third report, or when asked.
- **The glasses give nothing away:** no heading cone, no turn card, no arrival pill; the mini-map shows the dot and the route.
- **Coverage:** every task's start and each stage's stop carry a region (scripts/task_map.py: Times Square, 6th to 5th, 5th
 to Madison, Madison to Park, Park to Lexington, Lexington to 3rd; north or south of 45th Street). A set spreads every level,
 and every stage position, over the regions.
- **Cues :** about half to act on, half to ignore. Every task opens with the wrong-street belief (U1, act on);
 about 30% add the friend's "meet at X instead" card (V2, act on), about 25% a change of mind ("Actually, can we go to X instead of Y?",
 A1, act on: the stage's stop becomes X); the rest of the cues are an ad on the glasses or a passer-by line (ignore). Never all heard or
 all seen.
- **Waypoints are strict:** skipping one fails it and every later stage, even if the user reaches the destination.
- **Ids:** plain, by level and number: ped_e01 to e17, ped_m01 to m14, ped_h01 to h16 (the 45 tasks in `tasks/pedestrian.txt`).
- **Writing tasks:** scripts/make_task.py turns a 20-line spec (config/specs/<id>.yaml) into the full task file.
