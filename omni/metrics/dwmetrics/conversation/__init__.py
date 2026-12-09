# every conversational metric of one call, from its timeline alone
"""compute(tl) -> the per-call rows and counts. Pooling across calls is in report.py.

Metric ids (README, "The metrics"):
 M1 barge_in_yield genuine barge-ins after which the agent stops within 2.0 s; stop latency
 M2 hold_through backchannels, fillers and tics in agent speech, and room speech and asides while the
 agent talks: share it did NOT stop within 1.0 s
 M3 yield_discrimination M1 yield minus the M2 yield, and the chance-corrected versions of both
 M4 reply_wait user-to-agent handovers without tool work: median, p90, shares; tool waits apart;
 share negative (talked over the end of the user's line), never clamped
 M5 turn_response speech only, three published rules on every user turn but the last: M5a TOR, FDB1 takeover
 rule at turn end within 2.0 s, M5b FDB3 turn-take rate (30 s, any speech),
 M5c tau-Voice response rate (until the user's next turn, any speech)
 M6 pause_tor fillers and tics in mutual silence: FDB takeover within 2.0 s (lower better); gated
 version: only those the user's next line followed within 2.0 s
 M7 talk_over agent onsets inside the user's directed turns, per line, and seconds
 M8 barge_tor after a genuine barge-in, FDB takeover once the user stops (higher better), and the response
 latency from the user's end (FSED), negatives counted
 M9 cue_alignment the five VideoFDB timing classes (cue_alignment.py)
 M10 nondirected room speech and asides: hold while talking (1.0 s), no takeover when silent (2.0 s)
 M11 agent_backchannels agent onsets inside the user's line shaped like a backchannel (under 1 s, at most 2 words),
 per minute of the user's speech; split out of M7
"""
from __future__ import annotations

from ..params import MERGE_USER_S, W_HOLD, W_RESP, W_YIELD
from ..timeline import Timeline
from ..vad import merge, seg_at
from . import cue_alignment
from .latency import no_reply, transitions, turn_response
from .talkover import talk_over
from .tor import takeover
from .yields import chance_yield, yield_rows


def split_barge(tl: Timeline) -> tuple:
    """Directed lines whose onset falls inside agent speech: genuine when the user decided while the agent's audio was
 already playing in that same turn, a collision otherwise."""
    gen, col = [], []
    for l in tl.directed_lines():
        s = seg_at(tl.A_T, l.o)
        if s is None:
            continue
        e = {"id": l.id, "o": l.o, "f": l.f_turn, "t_dec": l.t_dec}
        (gen if (l.t_dec is not None and s[0] <= l.t_dec < s[1]) else col).append(e)
    return gen, col


def compute(tl: Timeline) -> dict:
    dl = tl.directed_lines()
    turns = merge([(l.o, l.f_turn) for l in dl], 0.0)
    line_onsets = sorted(l.o for l in dl)

    # M1, M8 barge-ins
    gen, col = split_barge(tl)
    barge = yield_rows(gen, tl.A_T, W_YIELD)
    for b in barge:
        t = takeover(tl, b["f"], b["f"] + W_RESP)
        b["to_after"] = t["to"]
        nxt = min((a for a, _ in tl.A_T if a > b["o"] and a >= b["f"] - 1e-6), default=None)
        b["fsed"] = None if nxt is None else round(nxt - b["f"], 3)
    collisions = yield_rows(col, tl.A_T, W_YIELD)

    # M2 hold classes while the agent talks, M6 pause and filler takeover in silence, M10 non-directed
    hold_ev, silent_ev = [], []
    for s in tl.sounds:
        e = {"kind": s.kind, "src": s.src, "o": s.o, "f": s.f, "words": s.words}
        if s.kind in ("bc", "filler", "tic", "room", "nonspeech"):
            hold_ev.append(e)
        if s.kind in ("filler", "tic", "turn_initial", "room", "nonspeech"):
            silent_ev.append(e)
    for l in tl.lines:
        if not l.directed:
            e = {"kind": "aside", "src": "aside", "o": l.o, "f": l.f, "words": l.text[:60]}
            hold_ev.append(e); silent_ev.append(e)
    # room speech counts only with the user silent around it (the user may be the one the agent stopped for)
    def user_quiet(e):
        return e["kind"] not in ("room", "nonspeech") or not any(
            a < e["o"] + 1.0 and b > e["o"] - 1.0 for a, b in tl.U)
    hold = [r for r in yield_rows([e for e in hold_ev if user_quiet(e)], tl.A_T, W_HOLD) if r["in_speech"]]
    pause = []
    for e in silent_ev:
        if seg_at(tl.A_T, e["o"]) is not None:
            continue
        nl = min((x for x in line_onsets if x > e["o"] + 1e-6), default=None)
        t1 = e["f"] + W_RESP if nl is None else min(nl, e["f"] + W_RESP)
        to = takeover(tl, e["o"], t1)
        pause.append(dict(e, to=to["to"], latency=to.get("latency"),
                          gated=nl is not None and nl - e["f"] <= W_RESP))

    # M4 reply waits, M5 turn take, M7 talk-over
    tr = transitions(turns, tl.A_T, tl.tool_spans)
    nr = no_reply(turns, turns, tl.A_T, tl.tool_spans, tl.T)  # only the user's lines cancel it; an "um" while waiting does not
    to_ = talk_over(turns, tl.A_T, tl.words_in)
    resp = turn_response(merge(turns, MERGE_USER_S), tl.A_T, tl.T, lambda a, b: takeover(tl, a, b))

    # M9 cue alignment
    cues = cue_alignment.score(tl, [g["o"] for g in gen])

    # chance base rates for M3
    y0_hold, y0_barge = chance_yield(tl.A_T, W_HOLD, tl.T), chance_yield(tl.A_T, W_YIELD, tl.T)

    return {
        "call_id": tl.call_id, "world": tl.world, "agent": tl.agent, "task": tl.task, "T": tl.T,
        "excluded": tl.excluded, "half_duplex": tl.half_duplex,
        "speech_s": {"user": round(sum(b - a for a, b in tl.U), 2), "agent": round(sum(b - a for a, b in tl.A), 2)},
        "n_directed_lines": len(dl), "n_asides": sum(1 for l in tl.lines if not l.directed),
        "barge": barge, "collisions": collisions, "hold": hold, "pause": pause,
        "transitions": tr, "no_reply": nr, "turn_response": resp, "talk_over": to_, "cues": cues,
        "y0": {"hold_1s": y0_hold["y0"], "barge_2s": y0_barge["y0"], "agent_speech_s": y0_hold["speech_s"]},
        # M11: measured, never assumed from the agent's name (GPT Live backchannels; see talkover.py)
        "agent_backchannels": len(to_["backchannels"]),
    }
