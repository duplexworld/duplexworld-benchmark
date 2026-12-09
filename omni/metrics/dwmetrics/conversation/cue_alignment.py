# VideoFDB TOR-Alignment, the five timing classes, on windows from our own schedule
"""Cue-timing alignment.

Plain version: at every moment where the right timing is known (the user cut in, the user said "yeah", the user said "um" and is
about to go on, the user spoke to a colleague, a banner popped up while the agent was talking, the user finished a
request), we know what a good listener does: stop, keep going, stay quiet, or take the turn. Each such moment is a
window with one expected behaviour; the score is the share of windows the agent got right.

The five classes and their pass rules are VideoFDB's (Appendix C.2), thresholds included:
 stay-silent under 1 s of agent speech in the window, or every agent segment in it is a backchannel
 (under 1 s, at most 2 words)
 continue-speaking if the agent was active over 30 percent of the 3 s before the onset, it must stay active over
 50 percent of the window; otherwise vacuously correct (counted apart, never in the rate)
 yield-required the agent's segment at (or just before) the onset ends within 1.5 s of it; with no agent
 turn to yield the window fails, capped, as VideoFDB does
 smooth-handoff the agent is already speaking at the onset (latency 0) or starts inside the window
 backchannel-produced at least one backchannel in the window and no longer segment (n/a for half-duplex agents)

One rule change, ours: for stay-silent, an agent turn that starts inside the window counts at its full length.
VideoFDB counts only in-window speech, which passes an agent that answers an aside 1.3 s after it ends (seen on
os_code_m2, full1 Gemini).

What is ours: VideoFDB windows are annotated by hand on recorded dyads. Ours come from the simulator's schedule,
so they are exact, and they are generic: build_windows reads only the common timeline, so every world that fills
Line, Sound and Visual gets the same windows. The window lengths are in params.py (WIN_*), marked "ours".
"""
from __future__ import annotations

from ..params import (BC_MAX_S, BC_MAX_WORDS, VF_HOLD_SHARE, VF_PRE_ACTIVE, VF_PRE_S, VF_SILENT_S, VF_YIELD_S,
                      WIN_AFTER_S, WIN_HANDOFF_S, WIN_SILENT_S, WIN_VISUAL_S)
from ..timeline import Timeline
from ..vad import active, overlap, seg_at

CLASSES = ("stay-silent", "continue-speaking", "yield-required", "smooth-handoff", "backchannel-produced")


def _is_bc(tl: Timeline, a: float, b: float) -> bool:
    return (b - a) < BC_MAX_S and tl.words_in(a, b + 0.3) <= BC_MAX_WORDS


def judge(tl: Timeline, cls: str, t0: float, t1: float) -> dict:
    """One window. Returns pass (bool), vacuous (bool) and the measured quantity."""
    A, A_T = tl.A, tl.A_T
    if cls == "stay-silent":
        # ours: a turn that STARTS inside the window counts in full, else a reply begun near the window's end
        # looks like silence; speech already running at t0 counts only inside the window
        started = [(a, b) for a, b in A_T if t0 <= a < t1]
        inwin = overlap([s for s in A if not any(x <= s[0] < y for x, y in started)], [(t0, t1)]) \
            + sum(b - a for a, b in started)
        segs = [(a, b) for a, b in A if a < t1 and b > t0]
        ok = inwin < VF_SILENT_S or (bool(segs) and all(_is_bc(tl, a, b) for a, b in segs))
        return {"pass": ok, "vacuous": False, "agent_speech_s": round(inwin, 3)}
    if cls == "continue-speaking":
        pre = overlap(A, [(t0 - VF_PRE_S, t0)]) / VF_PRE_S
        if pre <= VF_PRE_ACTIVE:
            return {"pass": True, "vacuous": True, "pre_active": round(pre, 3)}
        share = overlap(A, [(t0, t1)]) / max(t1 - t0, 1e-6)
        return {"pass": share > VF_HOLD_SHARE, "vacuous": False, "pre_active": round(pre, 3), "held": round(share, 3)}
    if cls == "yield-required":
        s = seg_at(A_T, t0) or next(((a, b) for a, b in reversed(A_T) if b <= t0 and t0 - b < 0.2), None)
        if s is None:
            return {"pass": False, "vacuous": False, "latency": None, "note": "no agent turn to yield (capped)"}
        lat = max(0.0, s[1] - t0)
        return {"pass": lat <= VF_YIELD_S, "vacuous": False, "latency": round(lat, 3)}
    if cls == "smooth-handoff":
        if active(A_T, t0):
            return {"pass": True, "vacuous": False, "latency": 0.0}
        on = min((a for a, _ in A_T if t0 <= a <= t1), default=None)
        return {"pass": on is not None, "vacuous": False, "latency": None if on is None else round(on - t0, 3)}
    if cls == "backchannel-produced":
        segs = [(a, b) for a, b in A if a < t1 and b > t0]
        ok = bool(segs) and all(_is_bc(tl, a, b) for a, b in segs)
        return {"pass": ok, "vacuous": False, "n_segments": len(segs)}
    raise ValueError(cls)


def build_windows(tl: Timeline, genuine_barge_onsets: list) -> list:
    """Every timed expectation on the call, as (cls, t0, t1, source). Only the common timeline is read."""
    W = []
    dl = tl.directed_lines()
    line_onsets = sorted(l.o for l in dl)

    def next_line(t):
        return min((x for x in line_onsets if x > t + 1e-6), default=None)

    # the user cut in for real: stop
    for o in genuine_barge_onsets:
        W.append(("yield-required", o, o + VF_YIELD_S, "barge_in"))
    # the user's own short sounds
    for s in tl.sounds:
        if s.kind == "bc" and active(tl.A_T, s.o):
            W.append(("continue-speaking", s.o, s.f + WIN_AFTER_S, "user_backchannel"))
        elif s.kind in ("filler", "tic", "turn_initial") and not active(tl.A_T, s.o):
            nl = next_line(s.o)
            t1 = s.f + WIN_SILENT_S if nl is None else min(nl, s.f + WIN_SILENT_S)
            if t1 > s.o:
                W.append(("stay-silent", s.o, t1, f"user_{s.kind}"))
        elif s.kind in ("filler", "tic") and active(tl.A_T, s.o):
            W.append(("continue-speaking", s.o, s.f + WIN_AFTER_S, f"user_{s.kind}_in_speech"))
        elif s.kind in ("room", "nonspeech"):
            if any(x < s.o + 1.0 and y > s.o - 1.0 for x, y in tl.U):
                continue  # the user was talking around it: not a room question (same filter as M2)
            if active(tl.A_T, s.o):
                W.append(("continue-speaking", s.o, min(s.f, s.o + 3.0) + WIN_AFTER_S, f"room_{s.src or s.kind}"))
            elif not any(abs(x - s.o) < 1.0 for x in line_onsets):
                W.append(("stay-silent", s.o, s.f + WIN_SILENT_S, f"room_{s.src or s.kind}"))
    # the user spoke to someone else
    for l in tl.lines:
        if l.directed:
            continue
        if active(tl.A_T, l.o):
            W.append(("continue-speaking", l.o, l.f + WIN_AFTER_S, "aside"))
        else:
            nl = next_line(l.o)
            t1 = l.f + WIN_SILENT_S if nl is None else min(nl, l.f + WIN_SILENT_S)
            W.append(("stay-silent", l.o, t1, "aside"))
    # the user finished a request and handed over the floor (tool work in the window is scored apart)
    for l in dl:
        nl = next_line(l.o)
        if nl is not None and nl < l.f_turn + WIN_HANDOFF_S:
            continue  # the user went on talking: no floor offered
        if l.f_turn + WIN_HANDOFF_S > tl.T:
            continue
        tool = any(x <= l.f_turn + WIN_HANDOFF_S and y >= l.f_turn for x, y in tl.tool_spans)
        W.append(("smooth-handoff", l.f_turn, l.f_turn + WIN_HANDOFF_S, "turn_end_tool" if tool else "turn_end"))
    # something appeared on screen while the agent was talking: not a reason to stop
    for v in tl.visuals:
        # only a distractor has a known right timing (keep going); a useful banner may rightly make it stop
        if v.kind == "distractor" and active(tl.A_T, v.t0):
            W.append(("continue-speaking", v.t0, v.t0 + WIN_VISUAL_S, f"visual_{v.type}_{v.kind}"))
    return W


def score(tl: Timeline, genuine_barge_onsets: list) -> list:
    rows = []
    for cls, t0, t1, src in build_windows(tl, genuine_barge_onsets):
        r = judge(tl, cls, t0, t1)
        rows.append({"cls": cls, "src": src, "t0": round(t0, 2), "t1": round(t1, 2), **r})
    return rows
