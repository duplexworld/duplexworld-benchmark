# a cue's own moment, when and with: it waits for the corner or the crossing, or for another cue 
"""the owner: "its not just the beginning but also triggered based on when and with for the cues in both
the atomic tasks as well as the actual tasks". A cue had a start only (after a request, after some seconds, near a
place). Whether it then fell on a turn, on a crossing or beside another cue was luck: in 33 of the 50 tasks a cue came
at a turn or on a crossing in the scripted run, by design in 5 of them, and two calls of one task were not the same
test. In plain words: an examiner who wants the pedestrian to step out as the learner turns plans that moment, he does
not wait for it.

A cue's timing has three parts now:

| part | key | says |
|---|---|---|
| start | ``trigger``, ``delay_s``, the errand cues' ``stage`` and ``near_at`` | from when the cue is possible (as before) |
| when | ``when: corner`` or ``when: crossing`` | it then waits until he stands at a corner (a kerb, or the far kerb after a crossing), or until he is on a crossing |
| with | ``with: <cue id>`` | it then waits until that other cue has come: the two fall in the same turn or the next |

Neither key changes what the cue is: the same sign, sound or words. A cue with neither key is timed as before, to the
byte. A moment that never comes does not lose the cue: ``MOMENT_FALLBACK_S`` after its start it comes anyway, and the
record says the moment was missed (``missed``), so the call is known not to have tested the mix.

Both cue codes use this: ``src/call/world_cues_extra.py`` (``deliver``) and the errand tasks' ``src/call/errand.py`` and
``src/call/errand_extra.py`` (``tick``)."""
from __future__ import annotations

from typing import Any, Iterable, Optional

WHENS = ("corner", "crossing")
MOMENT_FALLBACK_S = 30.0    # (as world_cues_extra.FALLBACK_S: a cue due at a moment comes at the latest this long after)
CROSS_S = 12.0              # he is on a crossing this long after he stepped on it, when the page gave no time


def moment_of(walker: Any, now: float) -> dict:
    """ merge: what moment the walker is in, read from Pedestrian world's ``Walker``: ``corner`` (it
 stands within 4 m of a crossing's kerb, which is also the far kerb it has just crossed to) and ``crossing`` (it walks,
 and stepped onto a crossing within its crossing time: ``walker.last_crossing``, noted from the city's crossing events)."""
    walking = bool(getattr(walker, "walking", False))
    corner = False
    if not walking:
        try:
            corner = bool(walker.near_kerb())
        except Exception:  # noqa: BLE001 - no position yet: no moment
            corner = False
    on = False
    lc = getattr(walker, "last_crossing", None)
    if walking and isinstance(lc, dict) and float(now) - float(lc.get("t") or -1e9) <= float(lc.get("cross_s") or CROSS_S):
        on = True
    return {"corner": corner, "crossing": on}


def now_of(*clocks: Any) -> float:
    """The time of the first of these that has a clock (the walker's own, else the call's); 0.0 with none."""
    for o in clocks:
        f = getattr(o, "now", None)
        if callable(f):
            return float(f())
    return 0.0


def timed(c: dict) -> bool:
    """Whether the cue has a moment of its own."""
    return bool(c.get("when") or c.get("with"))


def holds(c: dict, t: float, start_t: float, moment: Optional[dict], come: Iterable, state: dict) -> bool:
    """Whether the cue may come now. ``start_t``: when its own start (trigger and delay) was over; ``moment``:
 ``moment_of`` (None: not known, a caller with no walker, the cue is not held); ``come``: the ids of the cues that
 have come; ``state``: a dict of the call's, where a missed moment is kept (``state["missed"][id]``)."""
    if not timed(c):
        return True
    wait = []
    if c.get("when") and moment is not None and not moment.get(str(c["when"])):
        wait.append(f"when {c['when']}")
    if c.get("with") and str(c["with"]) not in set(str(i) for i in come):
        wait.append(f"with {c['with']}")
    if not wait:
        return True
    if float(t) >= float(start_t) + MOMENT_FALLBACK_S - 1e-9:
        state.setdefault("missed", {})[str(c.get("id"))] = {"t": round(float(t), 2), "waited_for": wait}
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
