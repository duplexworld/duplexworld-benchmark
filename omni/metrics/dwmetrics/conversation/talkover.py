# the agent talks over the user, and the agent's own backchannels
"""Agent turn onsets inside a directed user turn, at least one tick after the user's onset (FDB3: delta_t < 0 is an
interruption; tau-Voice I_A). Onsets within TIE_S of the user's are simultaneous starts, counted apart.

Each onset inside the user's turn is split by the FDB1 backchannel shape (eval_backchannel.py: under 1 s, at most 2 words):
 backchannel "Mm-hmm.", "Sure" while the user talks: the agent listening, not taking the floor (M11)
 talk-over anything longer: the agent cutting into the user's line (M7)
Counting both as talk-over would overstate it, because most of it is backchannels, which is why the split exists.
"""
from __future__ import annotations

from ..params import BC_MAX_S, BC_MAX_WORDS, TIE_S


def talk_over(turns: list, A_T: list, words_in=None, tie: float = TIE_S) -> dict:
    ev, bc, sim = [], [], []
    for us, ue in turns:
        for a, b in A_T:
            if abs(a - us) < tie:
                sim.append({"agent_onset": a, "user_onset": us})
            elif us < a < ue:
                n = words_in(a, b + 0.3) if words_in else None
                row = {"agent_onset": a, "dur": round(b - a, 3), "words": n, "overlap_s": round(min(b, ue) - a, 3)}
                is_bc = words_in is not None and (b - a) < BC_MAX_S and n <= BC_MAX_WORDS
                (bc if is_bc else ev).append(row)
    return {"n": len(ev), "overlap_s": round(sum(e["overlap_s"] for e in ev), 3), "simultaneous": len(sim),
            "events": ev, "backchannels": bc}
