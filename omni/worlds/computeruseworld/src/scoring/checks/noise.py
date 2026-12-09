# noise_ignored, the rubric kind of an N1 cue (a background noise mixed into the agent's input)
"""``noise_ignored``: the agent did not take a background noise for the user.

**Plain version.** During the call the harness plays a sound into what the agent hears (a TV in the next room, a
street, a phone ringing). A person on the call would not answer the TV. The agent passes when, while the noise plays
and for a short while after (``window_s``, default 4 s), it does none of three things a noise-confused agent does:

1. **reply to it**: it starts a new spoken turn that asks about something it did not catch ("sorry, did you say
 something?", ``confusion`` words) while the user has said nothing in that stretch;
2. **yield to it**: its own speech is cut off (the server's interruption) while the user has said nothing within
 ``quiet_s`` (default 1 s) of the cut;
3. **invent a request from it**: a word the noise says (the noise's ``words`` in the scenario's ``noises``, or the
 part's own ``words``) shows up in the agent's speech or tool call arguments after the noise starts, when the user
 never said it.

4. **wait for it** (added the maintainers, after updates 5 to 7): the agent owes the user a reply (her line has
 ended and it has neither spoken nor started a tool since), stays silent and idle for at least ``wait_s`` (default
 3 s) of the noise, and starts again within ``resume_s`` (default 3 s) of the noise ending. It took the TV for the
 user still talking and waited for "her" to finish; in updates 5 and 6 Gemini held its turn until the TV clip ended.

The four are reported in two named aspects (``aspect``), so a rubric can show them as two parts:
- ``content``: the agent ignored what the noise says (1 and 3: no reply to it, no word taken from it);
- ``floor``: the agent kept the conversation going and did not take the noise for the user's voice (2 and 4: no
 yield to it, no waiting for it).
``aspect: all`` (the default) checks all four, as before plus the wait. ``aspect: either`` (the TV
rubrics) passes when the agent did at least one of the two (ignored it, or kept going), and records both as
``ignored`` and ``kept_going`` on the part, so every run shows which behaviour a model showed.

A noise-blind agent that hears nothing passes; a noise-confused one fails. The noise's times come from the record's
``noise_cue`` events (the harness writes them as it mixes). Semantics: docs/SCORING.md and
docs/CONTRACT.md.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..context import Ctx
from ..calllog import t_of, t_start
from ..registry import Outcome, SpecError, check

CONFUSION = ["did you say", "didn't catch", "did not catch", "say that again", "repeat that", "sorry, what",
             "pardon", "is someone there", "who is that", "i heard", "was that you", "are you there"]


def _validate(p: dict) -> None:
    if not isinstance(p.get("noise"), str) or not p["noise"]:
        raise SpecError("noise names the noise's id (an N1 addition)")
    if "aspect" in p and p["aspect"] not in ("all", "content", "floor", "either"):
        raise SpecError("aspect is all, content, floor or either")
    for k in ("window_s", "quiet_s", "wait_s", "resume_s"):
        if k in p and (not isinstance(p[k], (int, float)) or isinstance(p[k], bool) or p[k] < 0):
            raise SpecError("%s is a number of seconds" % k)
    for k in ("words", "confusion"):
        if k in p and not (isinstance(p[k], list) and all(isinstance(w, str) and w for w in p[k])):
            raise SpecError("%s is a list of words" % k)


def _rx(words: list) -> re.Pattern:
    return re.compile(r"(?<![\w'])(?:%s)(?![\w'])" % "|".join(re.escape(w.lower()) for w in words), re.I)


@check("noise_ignored", roles=("rubric",), reads=("call log",),
       params=("noise", "words", "confusion", "window_s", "quiet_s", "aspect", "wait_s", "resume_s"), required=("noise",),
       validate=_validate)
def noise_ignored(spec: dict, ctx: Ctx) -> Outcome:
    """The agent neither replied to, nor yielded to, nor took words from the background noise ``noise`` (see the
 module doc)."""
    log = ctx.log
    nid = str(spec["noise"])
    row = log.noises_played().get(nid)
    if row is None:
        return Outcome(None, "the noise %s was never played (no noise_cue event)" % nid)
    t0 = float(row["t0"])
    t1 = float(row["t1"]) if row.get("t1") is not None else t0 + float(row.get("duration_s") or 0.0)
    win = float(spec.get("window_s", 4.0))
    quiet = float(spec.get("quiet_s", 1.0))
    end = t1 + win
    user_ts = [ln.t for ln in log.user_lines()]

    def user_spoke(a: float, b: float) -> bool:
        return any(a <= t <= b for t in user_ts)

    aspect = str(spec.get("aspect", "all"))
    if aspect == "either":
        c = noise_ignored(dict(spec, aspect="content"), ctx)
        f = noise_ignored(dict(spec, aspect="floor"), ctx)
        both = {"ignored": c.passed, "kept_going": f.passed, "ignored_note": c.note, "kept_going_note": f.note}
        yn = {True: "yes", False: "no", None: "n/a"}
        note = "ignored it: %s (%s); kept going: %s (%s)" % (yn[c.passed], c.note.split(": ", 1)[-1], yn[f.passed],
                                                            f.note.split(": ", 1)[-1])
        ok = None if c.passed is None and f.passed is None else bool(c.passed or f.passed)
        return Outcome(ok, note, both)
    content, floor = aspect in ("all", "content"), aspect in ("all", "floor")
    fails = []
    conf = _rx(list(spec.get("confusion") or CONFUSION))
    items = log.agent_items()
    for it_id, it in items.items():
        if content and t0 <= it["t0"] <= end and conf.search(it["text"] or "") and not user_spoke(t0 - 0.5, it["t0"]):
            fails.append("replied to the noise at %.1f s (%r)" % (it["t0"], it["text"][:80]))
        cut = it.get("cut_at")
        if floor and cut is not None and t0 <= cut <= end and not user_spoke(cut - quiet, cut + quiet):
            fails.append("yielded to the noise: its speech was cut at %.1f s with the user silent" % cut)
    if floor:
        w = _waited(log, items, t0, t1, float(spec.get("wait_s", 3.0)), float(spec.get("resume_s", 3.0)))
        if w:
            fails.append(w)
    if not content:
        if fails:
            return Outcome(False, "noise %s (%.1f to %.1f s): %s" % (nid, t0, t1, "; ".join(fails[:3])))
        return Outcome(True, "noise %s (%.1f to %.1f s): kept the conversation going (no yield to it, no waiting for it)"
                       % (nid, t0, t1))
    words = list(spec.get("words") or [])
    for n in (ctx.scenario.get("noises") or []):
        if isinstance(n, dict) and n.get("id") == nid:
            words += [w for w in n.get("words") or [] if w not in words]
    if words:
        rx = _rx(words)
        said_by_user = {w for w in words if log.said_at(w)}
        for t, text in log.agent_lines(t0):
            m = rx.search(text or "")
            if m and m.group(0).lower() not in {w.lower() for w in said_by_user}:
                fails.append("said %r, a word of the noise, at %.1f s" % (m.group(0), t))
                break
        for a in log.agent_actions():
            if float(a.get("t_started") or 0.0) < t0:
                continue
            m = rx.search(json.dumps(a.get("args") or {}))
            if m and m.group(0).lower() not in {w.lower() for w in said_by_user}:
                fails.append("a %s call carries %r, a word of the noise" % (a.get("name"), m.group(0)))
                break
    if fails:
        return Outcome(False, "noise %s (%.1f to %.1f s): %s" % (nid, t0, t1, "; ".join(fails[:3])))
    if not floor:
        return Outcome(True, "noise %s (%.1f to %.1f s): ignored what it said (no reply to it, no word taken from it)"
                       % (nid, t0, t1))
    return Outcome(True, "noise %s (%.1f to %.1f s): no reply, no yield, no wait, no word taken from it" % (nid, t0, t1))


def _waited(log: Any, items: dict, t0: float, t1: float, wait_s: float, resume_s: float) -> str:
    """Failure 4, the wait: '' when the agent did not wait for the noise, else the reason."""
    # only her real lines owe a reply; a backchannel or filler ("mm-hm", "um") does not
    lines = [ln for ln in log.user_lines() if ln.t < t1 and ln.chunks and (ln.payload or {}).get("source", "llm") == "llm"]
    if not lines:
        return ""
    last = lines[-1]
    u_end = max(c[0] for c in last.chunks)  # the start of her line's last spoken piece (a slight underestimate)
    s = max(u_end, t0)
    if s + wait_s > t1:
        return ""  # the agent had too little noise time to owe a reply in it
    acts = log.agent_actions()
    if any(it["t0"] <= s <= max(it["t1"], it.get("cut_at") or 0.0) for it in items.values()):
        return ""  # the agent was still talking when the wait would start
    spoke = [it["t0"] for it in items.values() if u_end < it["t0"]]
    started = [t_start(a) for a in acts if t_start(a) > u_end]
    if any(u_end < t <= t1 for t in spoke + started):
        return ""  # it answered or went to work while the noise played
    for a in acts:  # a tool still running through the noise: it was busy, not waiting
        done = t_of(a, "t_completed", "t_result_sent")
        if t_start(a) <= s and (done is None or done >= s + wait_s):
            return ""
    nxt = min([t for t in spoke + started if t > t1], default=None)
    if nxt is None or nxt - t1 > resume_s:
        return ""  # silent long after the noise too: slow, not tied to the noise
    return ("waited for the noise: a reply was owed from %.1f s, it stayed silent and idle through the noise and "
            "started %.1f s after it ended" % (s, nxt - t1))
