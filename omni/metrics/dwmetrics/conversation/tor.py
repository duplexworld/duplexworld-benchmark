# the Full-Duplex-Bench takeover rule (TO / TOR), on our timeline
"""Takeover: did the agent take the floor after an event?

FDB1 rule (code, not paper): no agent words, TO = 0; otherwise duration = last word end minus first word start; a
reply under 1.0 s with at most 3 words is TO = 0 (a backchannel, not a turn); anything else TO = 1.

Ours differs in two documented ways:
 1. Duration comes from the agent's played audio (the first agent turn-level segment that starts in the response
 window), not from ASR word times. A 2026 note (Dike, "ATR", Zenodo 10.5281/zenodo.20548903, not peer
 reviewed) reports two ASR backends disagreeing by up to 23.5 points on TOR, against 7.6 across three VADs.
 2. Words are the agent's own transcript, counted by when each word finished playing (no ASR, never mishears).
TOR is reported lower-better for pauses, fillers and non-directed speech, higher-better after a barge-in and at a
turn end. The direction is set by the caller, never here.
"""
from __future__ import annotations

from ..params import TO_MAX_S, TO_MAX_WORDS
from ..timeline import Timeline


def first_turn_in(tl: Timeline, t0: float, t1: float):
    """The first agent turn-level segment whose onset lies in [t0, t1], else None."""
    c = [(a, b) for a, b in tl.A_T if t0 <= a <= t1]
    return min(c) if c else None


def takeover(tl: Timeline, t0: float, t1: float) -> dict:
    """TO for the response window [t0, t1]."""
    seg = first_turn_in(tl, t0, t1)
    if seg is None:
        return {"to": 0, "onset": None, "dur": 0.0, "words": 0}
    a, b = seg
    n = tl.words_in(a, b + 0.3)  # a word finishes playing a moment after its audio ends (release lag, ours)
    dur = round(b - a, 3)
    to = 0 if (n == 0 or (dur < TO_MAX_S and n <= TO_MAX_WORDS)) else 1
    return {"to": to, "onset": a, "dur": dur, "words": n, "latency": round(a - t0, 3)}
