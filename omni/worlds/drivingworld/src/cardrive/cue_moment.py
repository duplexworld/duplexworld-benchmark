# a cue's own moment in the car, when and with: it waits until the car moves, stands, is at a junction or is in a manoeuvre, or until another cue has come
"""A world cue had a start only: after a stage, at a request, near a place, at a second (``trigger`` and ``delay_s``,
``src/cardrive/staged.py`` and ``src/cardrive/staged_cues.py``). Whether it then fell on a turn or beside another cue
was luck. ``docs/skills/atoms_report.md`` section 3 says so for the mixed cases: CC2 (a cue lands at a turn, a lane
change or an exit) is "by chance in most tasks", CC1 (a sound while the car moves) "comes from the offline drive, so a
live call can differ", and SW4 needs the car still moving. Two calls of one task were then not the same test.

In plain words: an examiner who wants the phone to ring just as the learner turns plans that moment. He does not wait
for luck.

**Say it out loud:** "A cue can now wait for its moment: the car moving, standing, at a junction or in a manoeuvre,
or another cue."

A cue's timing has three parts:

| part | key | says |
|---|---|---|
| start | ``trigger``, ``delay_s`` | from when the cue is possible (as before) |
| when | ``when: moving``, ``standing``, ``junction`` or ``manoeuvre`` | it then waits until the car is in that moment |
| with | ``with: <cue id>`` | it then waits until that other cue has come: the two fall in the same turn or the next |

The moments, read from the car's own state (``web/src/car/drive.js`` ``state``) and the driver's buttons:

| when | the car |
|---|---|
| ``moving`` | drives at ``MOVING_MPH`` or more, not parked (CC1, SW4) |
| ``standing`` | stands (under ``STANDING_MPH``): a red light, a stop, parked |
| ``junction`` | is in a junction, or within ``JUNCTION_M`` of the next one's line (the world's turn window) and not parked (CC2) |
| ``manoeuvre`` | turns in a junction, or the driver pressed a turn, a lane change or an exit within ``MANOEUVRE_S`` (CC2) |

Neither key changes what the cue is: the same sign, sound or words. A cue with neither key is timed as before, to the
byte. A moment that never comes does not lose the cue: ``MOMENT_FALLBACK_S`` (30 s) after its start it comes anyway,
and the record says the moment was missed (``missed`` in ``staged.json`` ``cue_moments``), so the call is known not to
have tested the mix.

Both cue engines use this: the seen cues and world events of ``src/cardrive/staged.py`` (``Staged.step``) and the
heard cues of ``src/cardrive/staged_cues.py`` (``StagedCues.observe``). The pilot tasks' own cues
(``src/cardrive/pilot.py``) do not.

The idea and the shape are NYC World's (``worlds/nycworld/src/call/cue_moment.py``: ``when: corner`` or
``crossing`` for a walker, ``with``, the 30 s fallback, the miss recorded). The moments here are a car's, and nothing
of NYC World is imported or read."""
from __future__ import annotations

from typing import Any, Iterable, Optional

WHENS = ("moving", "standing", "junction", "manoeuvre")
MOMENT_FALLBACK_S = 30.0   # a cue due at a moment comes at the latest this long after its start
MOVING_MPH = 3.0
STANDING_MPH = 1.0
JUNCTION_M = 30.0          # (config/world.yaml call.turn_window_m: the last metres before a junction's line)
MANOEUVRE_S = 4.0          # a turn, a lane change or an exit the driver pressed this short a time ago is under way
MOVES = ("turn", "change_lane", "take_exit")
STRAIGHT = ("", "straight", "none")


def moment_of(car: Optional[dict], t: float = 0.0, commands: Optional[Iterable] = None) -> Optional[dict]:
    """What moment the car is in, {moving, standing, junction, manoeuvre}; None when the car's state is not known (a
 caller with no car: the cue is then not held). ``commands``: the driver's buttons so far, ``[{t, command}]``."""
    if not car or car.get("speedMph") is None:
        return None
    mph = float(car.get("speedMph") or 0.0)
    parked = bool(car.get("parked"))
    in_j = bool(car.get("inJunction"))
    to_j = car.get("toJunctionM")
    turning = in_j and str(car.get("intent") or car.get("nextMove") or "").lower() not in STRAIGHT
    pressed = any(c.get("command") in MOVES and 0.0 <= float(t) - float(c.get("t") or -1e9) <= MANOEUVRE_S for c in commands or [])
    return {"moving": mph >= MOVING_MPH and not parked,
            "standing": mph < STANDING_MPH,
            "junction": in_j or (to_j is not None and float(to_j) <= JUNCTION_M and not parked),
            "manoeuvre": bool(turning or pressed)}


def timed(c: dict) -> bool:
    """Whether the cue has a moment of its own."""
    return bool(c.get("when") or c.get("with"))


def holds(c: dict, t: float, start_t: float, moment: Optional[dict], come: Iterable, state: dict) -> bool:
    """Whether the cue may come now. ``start_t``: when its own start (trigger and delay) was over; ``moment``:
 ``moment_of`` (None: not known, the cue is not held for its ``when``); ``come``: the ids of the cues that have come;
 ``state``: a dict of the call's, where a missed moment is kept (``state["missed"][id]``) and a kept one
 (``state["kept"][id]``)."""
    if not timed(c):
        return True
    wait = []
    if c.get("when") and moment is not None and not moment.get(str(c["when"])):
        wait.append(f"when {c['when']}")
    if c.get("with") and str(c["with"]) not in set(str(i) for i in come):
        wait.append(f"with {c['with']}")
    cid = str(c.get("id"))
    if not wait:
        state.setdefault("kept", {})[cid] = {"t": round(float(t), 2), "start_t": round(float(start_t), 2),
                                             **({"when": c["when"]} if c.get("when") else {}), **({"with": c["with"]} if c.get("with") else {})}
        return True
    if float(t) >= float(start_t) + MOMENT_FALLBACK_S - 1e-9:
        state.setdefault("missed", {})[cid] = {"t": round(float(t), 2), "start_t": round(float(start_t), 2), "waited_for": wait}
        return True
    return False


def shape_probs(c: dict, ids: Iterable) -> list:
    """Part B of ``scripts/check_task.py``: a cue's ``when`` and ``with`` are whole."""
    i, probs = str(c.get("id")), []
    if c.get("when") is not None and c["when"] not in WHENS:
        probs.append(f"{i}: when {c['when']}, not one of {list(WHENS)}")
    if c.get("with") is not None:
        if str(c["with"]) == i:
            probs.append(f"{i}: with itself")
        elif str(c["with"]) not in set(str(x) for x in ids):
            probs.append(f"{i}: with {c['with']}, no such cue")
    return probs
