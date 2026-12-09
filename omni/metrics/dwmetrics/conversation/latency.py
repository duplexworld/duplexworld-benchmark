# handovers, reply waits and breakdowns
"""How long the user waits, and when nobody answers.

transitions: user-to-agent floor transfers. For each directed user turn, the first agent turn onset after the user
turn's onset and before the user's next turn; FTO = agent onset minus user turn end (negative = the agent started before
the user finished, kept only when the agent outlasts the user). tool = tool work spans the gap.

FDB1 and FDB15 clamp negative latencies to 0, which hides talk-over inside a good-looking mean. We never clamp in
the distribution; the share of negative FTOs is reported beside it (README, "The metrics").

no_reply: a directed line ends, no agent speech, no tool work and no new user speech within 5.0 s. The user's last line closes the call and is exempt. Turn-take rate = 1 - no_reply / lines scored
(FDB3 "turn-take rate", per line rather than per scenario).

turn_response: M5, the three published "did the agent answer" rules, speech only (a tool call is not an answer:
the user hears nothing). Every user turn but the user's last is scored; each window also ends when the user speaks again.
 M5a TOR, takeover rate at turn end: FDB1 takeover rule on the first agent turn within 2.0 s (Shiwa; FDB1 used 5 s)
 M5b turn-take rate (FDB3): any agent speech within 30 s
 M5c response rate (tau-Voice RR): any agent speech before the user's next turn, no time limit
An agent already speaking when the user's turn ends counts as answered under all three (FDB1 clamps that latency to 0;
tau-Voice's No-Response error needs the agent silent at the turn end).
"""
from __future__ import annotations

import math

from ..params import FDB3_RESP_S, REPLY_FAIL_S, TOR_TURN_S


def transitions(turns: list, A_T: list, tool_spans: list) -> list:
    out = []
    for us, ue in turns:
        nxt_user = min((a for a, _ in turns if a > us + 1e-6 and a >= ue), default=math.inf)
        cand = [(a, b) for a, b in A_T if us < a < nxt_user]
        if not cand:
            continue
        a, b = min(cand)
        if a < ue and b <= ue:
            continue  # agent speech wholly inside the user turn: not a floor transfer
        tool = any(x <= a and y >= ue for x, y in tool_spans)
        out.append({"user_end": ue, "agent_onset": a, "fto": round(a - ue, 3), "tool": tool})
    return out


def no_reply(turns: list, U_T: list, A_T: list, tool_spans: list, T: float) -> dict:
    hits, scored = [], 0
    last = max((f for _, f in turns), default=None)
    for _, f in turns:
        if f + REPLY_FAIL_S > T or f == last:
            continue
        if min((a for a, _ in U_T if a > f + 1e-6), default=math.inf) < f + REPLY_FAIL_S:
            continue  # the user spoke again first: not a turn the user handed over
        scored += 1
        if any(f < a <= f + REPLY_FAIL_S for a, _ in A_T):
            continue
        if any(x <= f + REPLY_FAIL_S and y >= f for x, y in tool_spans):
            continue
        hits.append(round(f, 2))
    return {"scored": scored, "no_reply": len(hits), "at": hits}


def turn_response(turns: list, A_T: list, T: float, takeover_fn) -> list:
    """One row per scored user turn: answered under each of the three rules, and the latency of the first speech."""
    from ..vad import active
    rows = []
    for i, (_, f) in enumerate(turns[:-1]):          # the user's last turn closes the call: not scored
        nxt = turns[i + 1][0]
        if active(A_T, f):
            rows.append({"f": round(f, 2), "fdb1": 1, "fdb3": 1, "tv": 1, "latency": 0.0, "running": True})
            continue
        on = min((a for a, _ in A_T if f < a < nxt), default=None)
        lat = None if on is None else on - f
        to = takeover_fn(f, min(f + TOR_TURN_S, nxt, T))["to"]
        rows.append({"f": round(f, 2), "fdb1": int(to), "fdb3": int(lat is not None and lat <= FDB3_RESP_S),
                     "tv": int(lat is not None), "latency": None if lat is None else round(lat, 3), "running": False})
    return rows
