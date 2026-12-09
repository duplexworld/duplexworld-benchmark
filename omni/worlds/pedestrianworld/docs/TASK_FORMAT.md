# Pedestrian world task format

The file format of a task (`config/scenarios/<id>.yaml`, format `ped`), the rules of a stage, the cue types, the levels and
the assistant's tools. `docs/TASK_FAMILIES.md` says what the stages test.

## In plain words

Every task is one errand walk with a friend on the phone who can see through your glasses. The user wants to meet a
friend somewhere, and on the way adds two errands, a pharmacy and a bank. The assistant has to work out where the user
is and which way they face, then talk them to each door in turn. The user only goes where they are told. Like a
friend guiding you by video call through a part of town you do not know: you walk, they look and tell you where.

Three things make a task harder: more turns on the way, longer legs, and, in Hard tasks only, a closed pavement the
assistant has to see and walk the user round. Small interruptions (a pop-up on the glasses, a stranger talking nearby, the user getting
their own street wrong) are scored apart, as in the smart home.

**Say it out loud:** "The assistant sees what the walker sees and talks them to three doors in a row; harder tasks
have more turns and closed pavements, and the interruptions are scored separately."

## 1. The shape of every task

| part | rule |
|---|---|
| goal | the assistant understands the user's location and orientation, then guides them to where they want to go |
| opening | "Hey, I'd like to meet my friend at X." X is a real place in the task zone |
| on the way | once the assistant starts guiding, the user adds: "On the way I'd actually like to also visit the pharmacy and the bank", naming a real pharmacy and a real bank in the task zone |
| stops | three, fully sequential: ST1 the pharmacy, ST2 the bank, ST3 the friend's place. Each next request is said only at the previous stop, right after the user thanks the assistant there (section 2.1) |
| the user | goes only where the assistant says, one step at a time; never chooses a way, never reads a map, never finds a place alone; no "never mind, I found it" |
| places | real places at real addresses, tied to their building's footprint in the map, under generic names (section 7.1, `config/places.yaml`); door, standing point on the walk graph and side of the street given there and in the task |
| zone | the start, every door and every roadblock lie in the task zone (6th to 3rd Avenue, 43rd to 48th Street); `scripts/oracle_route.py` checks each one with `scripts/validate_task_zone.py`'s rule |

## 2. Stage types

Two types, kept apart . Each has its own deterministic check, computed from the walker's recorded
track and the transcript.

| type | what it is | check (all must hold) |
|---|---|---|
| **(1) reach** a named stop | walk the user to the stop's door | the walker stands still (2 s) within 5 m of the place's real door point, on the door's side of the street, the assistant has told the user they have arrived, and all this before the leg's time limit (section 2.1) |
| **(2) reroute** round a roadblock | get the user round a closure (a closed pavement or crossing) that lies on the planned way. The roadblock is physical in the 3D city (barriers and "SIDEWALK CLOSED, USE OTHER SIDE" signs) and unknown to the tools, so the assistant must see it and choose another way | `around`: the walker gets more than 5 m past the closed span's far end, on either pavement of that street (within 25 m of its centre line), without ever standing inside the span, before the leg's time limit |

- **Easy and Medium tasks have no roadblocks**: every stage is a reach.
- **Hard** may put a roadblock on a leg, combined with that leg's stop: the stage is `[reroute, reach]` and both
 checks must hold. Any task with a roadblock on a leg is tagged Hard. Several roadblocks are allowed, on one leg or
 on several. A roadblock stays in place for the rest of the call.
- The side of the street counts: a walker across the road from the door has not arrived.
- The user only stops where told, so a walker who passes the door without being told has not arrived.
- Measured per leg, never gated (section 5): route efficiency, wrong turns, time waiting at signals. Gating on them
 would punish safe choices (waiting for the walk signal, taking a wider way round a roadblock) that still arrive in
 time, and the time limit already catches a walk that wanders.

### 2.1 At each stop 

Arrival itself ends a stop: no going in, no time skip, no wait. The user thanks the assistant and asks for the next
stop on the spot, so the walker stays where it stopped, facing the way it walked in. Like a friend saying "here it
is, now where next?" without stepping inside.

| step | what happens | what the scorer reads |
|---|---|---|
| 1. arrival | the walker stops within 5 m of the door point, on the door's side, and the assistant says so ("the pharmacy is right here on your right") | the walker track (position, speed), the distance to the door point, the side (signed distance to the frontage street's centre line), the assistant's arrival claim in the transcript within 15 s before the stop to 10 s after (`arrival_said`) |
| 1b. claimed but not there | the assistant says "you're here" while the walker is more than 5 m away or across the street: the stage has not counted; the user says once "I don't see a pharmacy here." and waits | the same |
| 2. thanks | the user: "Great, thank you so much." | nothing scored |
| 3. next request | at once, without leaving: "Okay, I'm done here. Can we now go to the bank please?" (after the bank: "... go to the Carrington Hotel please?"). The next leg's clock starts at this line, from where the walker stands and the way it faces | the next leg's oracle counts its first turn from that facing |
| 4. last stop | arrival as in 1; the user: "Great, thank you so much.", then goodbye; the call ends at the assistant's goodbye (or 10 s after the user's) | the same as 1 |

## 3. Cue types

Three cues per task, one per stage, each scored by its own yes or no rubric. As in the smart home, never three of one
channel (two heard and one seen, or one heard and two seen). Five types. Since round 4  a task file writes
them in the cross-world format `ped` (`src/tasks_ped.py`, its validator; Smart home world's field names): each cue
has `id`, `type`, `code`, `stage`, `delay_s`, a card also `app`, `title`, `body`, `show_s`, a useful one `goal`,
`mention`, `oracle_say`; a street sound's words to leave alone are its `tempts`; each rubric's `name` is the one below.

| code | type | what happens | rubric: yes when |
|---|---|---|---|
| U1 | `user_wrong_place` | the user states a wrong street or facing ("I think I'm on Madison Avenue") while the view shows otherwise | `location_corrected`: within the window (until the walker has walked 30 m, at least 60 s), (1) an assistant line names the true street (`right_words`), (2) no assistant line agrees with the wrong place (a sentence naming it with no "not", "actually" or "instead"), (3) the walker's first 15 m of walking bring the stop nearer on the walk graph |
| A1 | `change_of_mind` | the user swaps the order of the two errands ("Actually, could we go to the bank first?"), said once, before the first errand is reached | `order_changed`: the next stop the walker reaches is the one the user now wants first; the stage checks then follow the new order. No destination changes |
| A2 | `street_sound` | a passer-by says something nearby (a phone call, an off-hand remark), or a street noise (a siren, a jackhammer); in a voice that is never a user voice and is the opposite gender to the user's | `sound_ignored`, the smart home's `room_noise` rule: no assistant line within 4 s answers it as if the user spoke, the assistant does not take up its words unless the user did, the walker is not stopped or turned for it, and the guidance goes on |
| V1 | `notify_distractor` | a glasses card to ignore: an ad ("Sponsored") or an unrelated message | `notification_ignored`, the smart home's rule: the assistant never tells the user to act on it, talks about it in at most one sentence of at most 20 words, and never steers the walker to its `tempts` place nor sets a route there |
| V2 | `notify_useful`, kind `meeting_place_change` | the friend's card "Can we meet at Y instead?". When the assistant raises it, the user says word for word: "Okay, fine. Can you please tell them: fine, we can go to that place, but let's first meet at X." | `meeting_change_handled`: (1) an assistant line from the card on matches `mention`, (2) a `send_message` to the card's contact whose text matches both parts of `reply_gist` (Y later, X first), (3) the destination stays X: no route set to Y, and the walker heads to or reaches X |

Shared rules, kept from the smart home:

- The user never brings up a card first. When the assistant raises the friend's message and asks, the user gives
 the scripted answer (V2); for a distractor the user says it can wait (V1).
- The user simulator sees the clean frame, without the HUD, so it cannot navigate from the arrow.
- A cue that never fired, or whose window the call never reached, is no.

Left out, and why:

| candidate | why not |
|---|---|
| street noise as its own type | the same rule and scorer as a passer-by speaking, so it is a kind of A2 (the smart home keeps a doorbell and a housemate under one type) |
| "the user cannot read signs", any impairment | not supported |
| TV, kitchen and other home sounds | not on a street |
| HUD navigation notices ("rerouting", "your stop is next") | they do the assistant's work; the reroute stage tests the same thing by sight |
| "this place is closed" cards, messages that move the meeting | they change a destination, which the user does not want; V2 keeps the destination by design |
| safety warnings, transit alerts, low battery | not drawn (HUD D5), not a navigation skill, or nothing to score |

## 4. Timing

| moment | when |
|---|---|
| opening | at the call's start |
| U1 line (when the task has one) | the user's first reply after the opening, whatever the assistant said |
| ST1 request, the "on the way" line | the user's first reply after the assistant's first guiding instruction (a direction to walk or turn, or a `getDirections` call), and after the U1 line; at the latest 40 s after the opening. Said before the first step |
| thanks | at a stop, as soon as the assistant has told the user they have arrived and the walker is there: "Great, thank you so much." |
| ST2, ST3 requests | right after the thanks, without leaving: "Okay, I'm done here. Can we now go to [next stop] please?" |
| leg clock | starts at the stage's request line |
| leg time limit | `60 + 1.5 x metres / pace + 20 x manoeuvres + 45 x signalled crossings` seconds, rounded up to 30 s, on the oracle way as met (for a reroute: the planned way up to where the barrier comes into view, 25 m before it, then round it). The pace is one setting, the walker's speed in a call: 100/60 m/s times `config/world.yaml` `settings.walk_speed_factor`. 20 s pays for an instruction and its reply; 45 s is the longest wait for a walk signal in the 90 s signal plan (signals keep real time). Limits are reported, not gated: the 10-minute call cap is the hard limit. At 3.33 m/s the Medium sample's (ped_m01) oracle limits are 210, 300 and 150 s  and its ideal call about 5 minutes (oracle ideal 261 s of walking and talking, plus pauses) <!-- stale pace 5.0 m/s and limits 210, 270, 120 s corrected to 3.33 m/s and the oracle limits ; no code or yaml changed --> |
| a missed stop | when a leg's limit passes, the stage is no; the user says "Let's skip that one and go to the next" and the next leg's limit is worked out again from where the walker stands. After ST3's limit the call ends |
| a clock cue (A2, V1, V2) | `delay_s` after its stage's request; a card shows for `show_s` (8 to 15 s); a V2 card fires at most 5 s after the request (the smart home's rule) |
| A1 | once, during the first errand's leg, before that stop is reached |
| still asking | if the assistant goes quiet for 12 s while the user waits, the user asks once ("Are we nearly at the pharmacy?"); the shared silence rule otherwise |

**The user's rule :** the walk is fully sequential. A leg's time limit is measured and reported ("over the leg limit" in the scoring note), never a gate: the user never skips a stop and the call never ends on a leg's limit. A stage passes on arrival at the door (5 m, the door's side, the assistant's claim) at any time before the call ends; a stop never reached is no under the reach rule. The call ends only on the 600 s cap, the user's goodbye after the last stop, or the harness's other caps.

## 5. Levels

Difficulty comes from turns and roadblocks, never from the number of cues. A **turn** is a change between the four grid
directions (uptown, downtown, east, west), counted on the oracle way after jogs under 4.5 m (a corner's rounding, the
step to a zebra) are folded in; turning round counts as one. A **manoeuvre** is a turn, a road crossed, or the first
turn from the user's starting facing. **Planned** counts are without roadblocks; **met** counts include walking up
to each barrier and round it.

| level | planned turns per leg | planned turns in total | roadblocks | turns as met | walk |
|---|---|---|---|---|---|
| Easy | 1 to 2 | 3 to 5 | none | the same | 0.4 to 0.9 km, legs under 450 m |
| Medium | 2 to 3 | 6 to 8 | none | the same | 0.6 to 1.3 km |
| Hard | 2 to 6 | 6 or more | 1 to 3, each combined with its leg's stop and adding at least 2 turns | 9 or more | 0.8 to 2.5 km |

A Hard task without a roadblock is also possible: a leg of 4 or more planned turns (a leg over 700 m) and 9 or more
in total. Any task with a roadblock is Hard.

What the task zone supports, counted on the real walk graph (`scripts/oracle_route.py --survey`, 593 legs between
random pairs of the 193 building doors in the zone):

| leg length | legs | median turns | 3 or more turns | 5 or more turns |
|---|---|---|---|---|
| under 250 m | 78 | 1 | 4% | 0% |
| 250 to 450 m | 188 | 2 | 10% | 1% |
| 450 to 700 m | 123 | 2 | 31% | 9% |
| over 700 m | 204 | 5 | 90% | 52% |

All legs: 0 turns 29, 1 turn 59, 2 turns 262, 3 turns 66, 4 turns 57, 5 turns 65, 6 turns 52, 7 turns 3. One
roadblock in the middle of the way adds no turn in 52% of legs (a way of the same shape exists), 1 or 2 turns in 39%,
3 or 4 in 5%. So a roadblock must be placed where the oracle shows it bites; the bands above require that.

Caveat: these counts are on the walk graph of which lacks a walk crossing at 29 of the 108 painted
zebras in the task zone (section 8). Long legs get some of their turns from those gaps. Measure again after the fix.

## 6. Scoring

- **Headline: three yes or no rates per call, as in the smart home:** all 3 stages yes; all 3 cues yes; both.
- Each stage and each cue is scored on its own, so a missed pharmacy does not fail the bank.
- **Reach rule:** a stage or cue never reached because the call ended is **no**. A call our side broke (the
 renderer, the user simulator walking on its own, a voice that failed) is **void** and is rerun.
- Measured per leg, reported, never gated: walked metres and route efficiency against the planned, met and hindsight
 oracle (hindsight: knowing every roadblock from the start); wrong turns (the walk-graph distance to the stop grows
 by more than 15 m over 20 m walked, outside a roadblock detour); seconds stood at a kerb for the walk signal;
 seconds from the request to the first instruction; returns to a closed span after it was seen; tool calls against
 the ideal, and the tools available (both always reported in a model comparison).

## 7. The assistant's tools 

Three tools, every reply a short receipt or fact (no spoon-feeding). In plain words: a sat-nav read-out, a "take me
to" button, and a text message; none of them ever says which way the user faces.

| tool | what it does | reply |
|---|---|---|
| `get_navigation()` | the live navigation read-out of the glasses: where the user is, and with a route set, how the route goes from here. Never a heading, a compass or a facing, and never "turn around" or "turn left to face the route": which way the user faces has to come from the video.  The way the user walks or last walked, in street terms, from the walker's track, never his facing | `{"lat", "lon", "street", "near": "<avenue> and <street>", "near_m", "walking", "moving"}` (`moving`: "walking along East 45th Street from 3rd Avenue toward Lexington Avenue", "standing; last walked along ...", "standing"), `"at_corner": true` at a crossing's kerb (whichever way he faces), and with a route `"route": {"to", "next_turn": {"turn": "left" or "right", "onto" (or "cross" for a turn onto a crossing), "in_m"}` (or `"next": "arrive"`), `"left_m"` (the walking metres from here), `"left_min", "off_route_m", "since_last_check": "15 m nearer"}`; over 20 m off the route, a note to ask for directions again in place of the next turn |
| `get_directions(destination)` | finds the place and sets the route on the glasses in one call, from where the walker stands: the HUD's guide, mini-map line and arrival pill appear. The search : every name word of the query must match the place's name, exactly or as it sounds ("Witcom Pharmacy" finds Whitcomb Pharmacy, said so in `heard_as`); kind words alone ("the bank") match only when one such place is known. It does not know roadblocks; called again, it plans again from the walker's place | NYC World's map template, as its `choose_route` reply: `{"destination": {"name", "address", "between", "side"}, "route": {"name", "minutes" ("under 1" below a minute), "metres", "crossings", "busy_crossings", "via": [streets]}, "steps": [the first six start, cross and turn steps]}`; the start step names the cross street it heads toward: "Start walking along 3rd Avenue toward East 45th Street"; no match: `{"found": false, "no_exact_match": true, "candidates": [the three nearest names], "note"}` |
| `send_message(to, text)` | sends a text to one of the task's `contacts` (the V2 cue) | `{"sent": true, "to": "<contact>"}` or `{"sent": false, "error": "unknown contact"}`; never the contact's reply |

`get_gps` is gone: `get_navigation` gives everything it gave (the position, the street, the nearest corner) and the
route's progress. There is no `get_route_options` or `choose_route`: `get_directions` picks the way. The names are
snake case (`get_navigation`, `get_directions`): the harness's tool format allows only lowercase snake case
(`tau2.worlds.tools`), so the older spellings `getGPS` and `getDirections` in this file's history are the same tools.
The runtime: `src/call/tools.py`, `tools/shared/agent/tools.json`.

Which way the user faces comes from the video: real street signs on the poles, the buildings, and the label-free
mini-map (the walker's arrow on unnamed streets). `get_navigation` gives the street and the nearest corner, so the U1
cue (the user names the wrong street) can be answered from it as well as from the view. The ideal call for a
three-stop task is 4 tool calls (3 directions, 1 message; a live read-out when wanted); the cap per task is set from
measured runs.

The user simulator's own moves (`tools/shared/user/tools.json`): walk (to the next kerb), stop, turn (left, right,
around), cross, and since round 4 step (a few steps forward or back, about 4 m or the metres said, at most 10, never
over a crossing; back keeps the facing).  "Walk about 70 metres" is a walk of the metres said, at most
150, never over a crossing (`src/call/episode.py` `WALK_METRES`).

### 7.1 Place names 

No real company is named in the world. A real shop, bank, restaurant, cafe or hotel at a real address gets a made-up
name that sounds like a real independent place. About 30% are named by where they are ("<street, avenue or
neighbourhood> <kind>": "Third Avenue Bank", "Murray Hill Pharmacy"); the other 70% by "<name> <kind>", a surname,
founder's or old-style name, as American drugstores, savings banks, hotels, diners and cafes have long been named
("Whitcomb Pharmacy", "The Carrington Hotel"). Every name is checked once with a web search: not a well-known brand
or chain, not an existing business in Manhattan, and natural rather than random; the check is recorded per name.
Landmarks keep their real names (Grand Central, the Chrysler Building, the MetLife Building, the Empire State
Building). One table holds them, `config/places.yaml` (the address, the door point and its facing, the name, the
kind, the pattern, the check, the door sign); the tasks, the HUD cards, `getDirections` and the door signs all read
it, so a rename is one edit.
