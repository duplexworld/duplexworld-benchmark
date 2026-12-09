# the one arrival function of a stop, used by the scorer (and by the call's own check through door_ok); the track decides, the claim is a separate language item
"""The reach rule at one door, written once .

In plain words: a stop counts when the walker, by its own track, stands still for ``still_s`` within ``within_m`` of the
door, on the door's side of the street. That is the S (state) check and nothing the agent says can move it. What the agent
says, "you have arrived", is a separate L (language) item, recorded beside it and scored on its own. Like a delivery: the
parcel is at the door (the track), and whether the driver rang the bell (the claim) is a different question.

Design after the original Midtown world's ``reach_events`` (``src/call/errand.py``: events of a claim and a stop, a check ``still_s`` after the
later, each check kept with its time, metres and trigger); the code is written here for this world's track rows, and it
no longer needs a claim: NYC's function needed both (```` pick 4: "adapted to a track only S mode plus a
separate claim item").

``reach_events(rows, ...)`` returns the first arrival: ``{t, door_m, stood_since, trigger, claim, claim_t}`` or None, where
``trigger`` is ``scripted`` (the user's own arrival line, which the runtime says when the same test passed), ``claim``
(the old rule's claim standing, kept as evidence) or ``track`` (the track alone)."""
from __future__ import annotations

import math
from typing import Any, Callable, Optional


def door_ok(d_door: float, within_m: float, side_ok: bool) -> bool:
    """The state test of one stop, shared by the call's check and the scorer: within the radius, on the door's side."""
    return d_door <= within_m and bool(side_ok)


def reach_events(rows: list, *, door: tuple, still_s: float, within_m: float, side_of: Callable[[float, float], bool],
                 claims: Optional[list] = None, scripted_t: Optional[float] = None, claim_before_s: float = 15.0) -> Optional[dict]:
    """The first moment the walker stood still ``still_s`` within ``within_m`` of ``door`` on its side. ``rows``: the track
 rows of the leg (``t``, ``x``, ``z``, ``state``); ``side_of(x, z)``: whether a point is on the door's side;
 ``claims``: ``[(t, sentence)]`` of the agent's arrival claims for this stage (evidence only, never needed);
 ``scripted_t``: when the user's scripted arrival line was queued, if it was."""
    s0, last = None, None
    for r in rows:
        moving = last is not None and math.dist((r["x"], r["z"]), (last["x"], last["z"])) > 0.02
        if r.get("state") != "stand" or moving:
            s0 = None
        elif s0 is None:
            s0 = r
        last = r
        if s0 is None or r["t"] - s0["t"] < still_s:
            continue
        d = math.dist((s0["x"], s0["z"]), door)
        if not door_ok(d, within_m, side_of(s0["x"], s0["z"])):
            continue
        c = next(((t, s) for t, s in (claims or []) if s0["t"] - claim_before_s <= t <= r["t"]), None)
        out = {"t": round(max(r["t"], c[0] if c else 0.0), 3), "door_m": round(d, 2), "stood_since": s0["t"],
               "claim": c[1] if c else None, "claim_t": c[0] if c else None,
               "trigger": "scripted" if scripted_t is not None and not c else ("claim" if c else "track")}
        return out
    return None
