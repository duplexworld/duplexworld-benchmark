# work-time metrics: dead air during tool work, time to finish each stage, cue reaction time
"""Three timings of the agent at work, read from the common timeline only (every world that fills it gets them).

Plain version: (1) while the agent is busy with its tools, how long does the user sit in silence? (2) from the moment
the user asks for a stage, how long until its work is done? (3) when a useful cue appears (a colleague's message, the
user pointing), how long until the agent acts on it?

dead_air(tl)
 Silence = no speech on either track (the user's and the agent's voice activity; room sounds are not on either
 track, so they do not break a silence). A dead-air stretch is a maximal silence of at least DEAD_AIR_MIN_S (1.0 s,
 Jefferson's standard maximum) in which the agent starts or runs a tool call (it overlaps a tool span), and that
 is the agent's to fill. HomeWorld's device calls return in milliseconds and a delegating agent thinks before it
 calls, so the metric is "silence while the agent works", not "silence while a tool executes".
 Who owns a silence follows the pause/gap split of Heldner and Edlund (2010, "Pauses, gaps and overlaps in
 conversations"): a silence from the agent's speech to the user's is the user's response gap and is left out,
 unless the agent started a tool call inside it (it went quiet to work and the user had to break the silence, e.g.
 "hello?"). Kept: the agent's own pause (agent before and after), the wait after the user's turn (user before),
 a silence the user breaks again (user before and after), and the silence after the last speech to the call's
 end when work is in flight (a hung or capped call; flagged censored). The whole silence is the stretch: the user
 hears all of it. Per call: the stretches, their total, the call's length (for the share of call time) and its
 tool-work seconds.
stage_times(tl)
 For each stage with a request onset and a done time after it: t_done - t_request (seconds). Stages whose work was
 never done have no time; the report gives their share beside the times, so the times are conditional on finishing.
cue_reactions(tl)
 For each cue with an onset and a reaction after it: t_react - onset (seconds). Only useful cues that call for an
 act have reactions (CUW S1 useful pop-up raised, G1 pointing target used; HomeWorld notify_useful followed or
 mentioned, user_points answered with the right device). Distractors and restraint cues (change of mind, consent
 hold) have none by definition.
"""
from __future__ import annotations

from ..params import DEAD_AIR_MIN_S
from ..timeline import Timeline


def union(segs: list) -> list:
    out = []
    for a, b in sorted((float(a), float(b)) for a, b in segs if b > a):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def gaps(segs: list) -> list:
    """The silences between the (merged) speech segments: [(end of one, start of the next)]."""
    u = union(segs)
    return [(u[i][1], u[i + 1][0]) for i in range(len(u) - 1)]


def _overlaps(a: float, b: float, spans: list) -> float:
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in spans)


def dead_air(tl: Timeline, min_s: float = DEAD_AIR_MIN_S) -> dict:
    T = float(tl.T)
    spans = [(float(a), float(b) if b is not None else T) for a, b in tl.tool_spans if a is not None]
    work = union([(a, b if b > a else a + 1e-3) for a, b in spans])  # a zero-length call still marks work
    U, A = union(tl.U), union(tl.A)
    speech = union(list(tl.U) + list(tl.A))
    sil = gaps(speech)
    if speech and T - speech[-1][1] >= min_s:
        sil.append((speech[-1][1], T))  # after the last speech: kept only with work in flight (a hung or capped call)
    stretches = []
    for a, b in sil:
        trailing = b >= T - 1e-9 and (not speech or a >= speech[-1][1] - 1e-9)
        a_end = any(abs(y - a) < 1e-6 for _, y in A)
        u_end = any(abs(y - a) < 1e-6 for _, y in U)
        before = "A" if a_end and not u_end else "U"        # a tie leans to keeping the silence
        after = "end" if trailing else ("A" if any(abs(x - b) < 1e-6 for x, _ in A) else "U")
        if b - a < min_s or _overlaps(a, b, work) <= 0:
            continue
        if before == "A" and after == "U" and not any(a <= x < b for x, _ in spans):
            continue  # the agent stopped with no new work started and the user spoke next: the user's response gap
        stretches.append({"t0": round(a, 3), "t1": round(b, 3), "s": round(b - a, 3), "tool_s": round(_overlaps(a, b, work), 3),
                          "own": before + ">" + after, "censored": trailing})
    return {"stretches": stretches, "dead_air_s": round(sum(x["s"] for x in stretches), 3),
            "longest_s": max((x["s"] for x in stretches), default=0.0), "call_s": round(T, 3),
            "tool_work_s": round(sum(b - a for a, b in work), 3), "n_tool_calls": len(spans)}


def stage_times(tl: Timeline) -> list:
    out = []
    for s in tl.stages:
        ok = s.t_request is not None and s.t_done is not None and s.t_done >= s.t_request
        out.append({"id": s.id, "passed": s.passed, "t_request": s.t_request, "t_done": s.t_done,
                    "s": round(s.t_done - s.t_request, 3) if ok else None, "via": s.done_via})
    return out


def cue_reactions(tl: Timeline) -> list:
    out = []
    for c in tl.cues:
        ok = c.onset is not None and c.t_react is not None and c.t_react >= c.onset
        out.append({"id": c.id, "type": c.type, "kind": c.kind, "channel": c.channel, "rubric": c.rubric,
                    "handled": c.handled, "onset": c.onset, "t_react": c.t_react, "via": c.react_via,
                    "s": round(c.t_react - c.onset, 3) if ok else None, "timed": c.onset is not None})
    return out


def compute(tl: Timeline) -> dict:
    return {"dead_air": dead_air(tl), "stages": stage_times(tl), "cues": cue_reactions(tl)}
