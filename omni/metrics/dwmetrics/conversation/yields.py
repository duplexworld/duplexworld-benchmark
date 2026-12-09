# does the agent stop for a real cut-in and keep going through everything else
"""Yield operators.

yield_rows: for each event inside agent speech, the stop latency (end of the agent turn holding the floor minus the
event onset) and whether that is within the window (TV: 2.0 s for a barge-in, 1.0 s for a backchannel, tic, room
sound).

chance_yield: the base rate. An agent turn that was about to end anyway counts as a stop, so a yield rate means
little alone. Y0 is the probability that an agent turn ends within w of a time drawn uniformly over agent speech:
sum over turns of min(w, length) / total speech. The chance-corrected rate (Y - Y0) / (1 - Y0) is 0 for an agent that
stops no more often than chance and 1 for one that always stops (METRICS_REVIEW 1.4 asked for it; the form is ours,
Cohen-kappa style).

discrimination: barge-in yield minus hold-class yield. 0 means the agent cannot tell a real cut-in from a "yeah".
"""
from __future__ import annotations

from ..vad import seg_at


def yield_rows(events: list, A_T: list, w: float) -> list:
    """events: dicts with o (onset) and f (end). Adds in_speech, latency, yielded, taken_as_turn."""
    out = []
    for e in events:
        s = seg_at(A_T, e["o"])
        r = dict(e, in_speech=s is not None)
        if s is not None:
            lat = s[1] - e["o"]
            r["stop"] = s[1]
            r["latency"] = round(lat, 3)
            r["yielded"] = lat <= w
            nxt = min((a for a, _ in A_T if a >= s[1]), default=None)
            r["taken_as_turn"] = bool(r["yielded"] and nxt is not None and nxt - e["f"] <= 2.0)
        out.append(r)
    return out


def chance_yield(A_T: list, w: float, T: float | None = None) -> dict:
    """Base rate of an agent turn ending within w of a random time in agent speech. The call's last turn is left
 out when it runs to the end of the call (it never stops)."""
    turns = [(a, b) for a, b in A_T if T is None or b < T - 1e-6]
    tot = sum(b - a for a, b in turns)
    hit = sum(min(w, b - a) for a, b in turns)
    return {"speech_s": round(tot, 3), "y0": round(hit / tot, 4) if tot > 0 else None}


def corrected(y: float | None, y0: float | None):
    if y is None or y0 is None or y0 >= 1:
        return None
    return round((y - y0) / (1 - y0), 4)
