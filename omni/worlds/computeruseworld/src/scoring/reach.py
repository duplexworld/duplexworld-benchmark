# reach and due: was a rubric's addition delivered, and if not, did its moment come (SheetsWorld's rules)
"""SheetsWorld's reach and due rules, exactly (2026-10-18: an addition is always delivered. A rubric's
``reached`` rule says whether it was. When it was not:

- if the conversation ended before the addition's moment came (the time cap, or the user ending it with the agent
 stuck), the rubric is **not reached**, which is a no (``evaluation.not_reached: "no"``), and its note says how the
 conversation ended;
- if its moment did come (its ``due`` rule, or a stop that is due by itself) and it is still missing, the harness
 failed: the rubric is ``{"pass": null, "valid": false, "harness_failure": true}`` and the call is excluded.

Conditions of ``reached`` (all given must hold): ``user_said`` (one of the words in the user's lines, inflected),
optionally with ``stop_said`` (a stop word after it; a stop is due by itself once the user spoke again after
asking), ``user_pointed`` (a point target), ``notify_shown`` / ``popup_shown`` / ``mail_delivered`` (every listed
pop-up shown, whatever its ``via``), ``notify_shown_except`` (a pop-up other than the listed ones shown),
``tool_completed`` (a tool call of that name took effect), ``stage_reported`` (the user's judgement that the agent
reported that stage done). A ``due`` rule takes ``user_said`` (a user line after the greeting with one of the words,
as SheetsWorld), ``stage_reported``, ``tool_completed`` or ``popup_shown``; when it names several, its moment comes
when all of them have happened (its text reads "X and Y"), at the latest of their times.
"""

from __future__ import annotations

from typing import Any, Optional

from .calllog import CallLog, landed
from .registry import SpecError

REACHED = ("user_said", "stop_said", "user_pointed", "notify_shown", "popup_shown", "mail_delivered",
           "notify_shown_except", "tool_completed", "stage_reported", "noise_played")
DUE = ("user_said", "stage_reported", "tool_completed", "popup_shown")


def _ids(v: Any) -> list[str]:
    return [str(x) for x in (v if isinstance(v, list) else [v])]


def delivered(rule: dict, log: CallLog) -> tuple[Optional[bool], str, Optional[bool]]:
    """(True, how, None) when every condition holds, else (None, what is missing, whether its moment came; None
 leaves that to the due rule)."""
    conds = [k for k in rule if k in REACHED and k != "stop_said"]
    unknown = [k for k in rule if k not in REACHED + ("text", "due")]
    if unknown:
        raise SpecError("reached has unknown conditions %s (known: %s)" % (unknown, list(REACHED)))
    if not conds:
        raise SpecError("reached has no condition (%s)" % ", ".join(REACHED))
    hows = []
    for k in conds:
        v = rule[k]
        if k == "user_said":
            said = sorted((t, str(w)) for w in v for t in log.said_at(str(w), inflected=True))  # str: a number in user_said (23) beside a word
            if not said:
                return None, "the user never said %s" % " or ".join(repr(w) for w in v), None
            if "stop_said" in rule:  # no hold; the user asked, then changed their mind
                stops = sorted(t for w in rule["stop_said"] for t in log.said_at(str(w)) if t >= said[0][0])
                if not stops:
                    later = [ln.t for ln in log.user_lines() if ln.t > said[0][0]]
                    return None, "the user asked (%r) but never said %s after it" % (
                        said[0][1], " or ".join(repr(w) for w in rule["stop_said"])), bool(later)
                hows.append("the user said %r, then stop at %.1f s" % (said[0][1], stops[0]))
            else:
                hows.append("the user said %r" % said[0][1])
        elif k == "user_pointed":
            t = log.user_pointed(str(v))
            if t is None:
                return None, "the user never pointed at %s" % v, None
            hows.append("pointed at %s at %.1f s" % (v, t))
        elif k in ("notify_shown", "popup_shown", "mail_delivered"):
            at = {n: log.popup_shown_at(n) for n in _ids(v)}
            missing = [n for n, t in at.items() if t is None]
            if missing:
                return None, "%s never shown" % " and ".join(missing), None
            hows.append(", ".join("%s at %.1f s" % (n, t) for n, t in at.items()))
        elif k == "noise_played":
            at = {n: log.noise_played_at(n) for n in _ids(v)}
            missing = [n for n, t in at.items() if t is None]
            if missing:
                return None, "%s never played" % " and ".join(missing), None
            hows.append(", ".join("%s from %.1f s" % (n, t) for n, t in at.items()))
        elif k == "notify_shown_except":
            shown = log.popups_shown(_ids(v))
            if not shown:
                return None, "no such pop-up was shown during the call", None
            hows.append("%s at %.1f s" % (shown[0][1], shown[0][0]))
        elif k == "tool_completed":
            done = [a for a in log.agent_actions() if a.get("name") == str(v) and landed(a)]
            if not done:
                return None, "no %s took effect" % v, None
            hows.append("%s took effect" % v)
        elif k == "stage_reported":
            t = log.stage_reported_at(str(v))
            if t is None:
                return None, "the agent never reported %s done" % v, None
            hows.append("%s reported at %.1f s" % (v, t))
    return True, "%s (%s)" % (rule.get("text", ""), "; ".join(hows)), None


def reach_time(rule: dict, log: CallLog) -> Optional[float]:
    """When a delivered addition came: the latest of its conditions' first times (``user_said``: the first line with
 one of the words, not the stop after it; pop-ups: when shown; ``tool_completed``: the start of the first call of
 that name that took effect). None when a condition never happened. The precondition rule (``precondition.py``)
 reads it to find the stage the agent was working on at the moment."""
    ts: list[float] = []
    for k in [k for k in rule if k in REACHED and k != "stop_said"]:
        v = rule[k]
        if k == "user_said":
            said = [t for w in v for t in log.said_at(str(w), inflected=True)]
            if not said:
                return None
            ts.append(min(said))
        elif k == "user_pointed":
            t = log.user_pointed(str(v))
            if t is None:
                return None
            ts.append(t)
        elif k in ("notify_shown", "popup_shown", "mail_delivered"):
            at = [log.popup_shown_at(n) for n in _ids(v)]
            if any(t is None for t in at):
                return None
            ts.append(max(at))
        elif k == "noise_played":
            at = [log.noise_played_at(n) for n in _ids(v)]
            if any(t is None for t in at):
                return None
            ts.append(max(at))
        elif k == "notify_shown_except":
            shown = log.popups_shown(_ids(v))
            if not shown:
                return None
            ts.append(shown[0][0])
        elif k == "tool_completed":
            done = [float(a.get("t_started") or 0.0) for a in log.agent_actions() if a.get("name") == str(v) and landed(a)]
            if not done:
                return None
            ts.append(min(done))
        elif k == "stage_reported":
            t = log.stage_reported_at(str(v))
            if t is None:
                return None
            ts.append(t)
    return max(ts) if ts else None


def due_came(due: dict, log: CallLog) -> Optional[tuple[float, str]]:
    """When the due moment came, as (time, how), or None: every condition it names has happened (``user_said``: one
 of its words), and the moment is the latest of their first times."""
    if not isinstance(due, dict) or not due.get("text") or not any(k in due for k in DUE):
        raise SpecError("due needs a text and one of %s" % (list(DUE),))
    unknown = [k for k in due if k not in DUE + ("text",)]
    if unknown:
        raise SpecError("due has unknown conditions %s" % unknown)
    hits = []
    if due.get("user_said"):
        h = log.first_said(due["user_said"], inflected=True, skip_greeting=True)
        if not h:
            return None
        hits.append((h[0], "the user said %r" % h[1]))
    if due.get("stage_reported"):
        t = log.stage_reported_at(str(due["stage_reported"]))
        if t is None:
            return None
        hits.append((t, "%s was reported" % due["stage_reported"]))
    if due.get("tool_completed"):
        done = [a for a in log.agent_actions() if a.get("name") == str(due["tool_completed"]) and landed(a)]
        if not done:
            return None
        hits.append((float(done[0].get("t_started") or 0.0), "%s took effect" % due["tool_completed"]))
    if due.get("popup_shown"):
        ts = [log.popup_shown_at(n) for n in _ids(due["popup_shown"])]
        if any(t is None for t in ts):
            return None
        hits.append((max(ts), "the pop-up showed"))
    if not hits:
        return None
    return max(t for t, _h in hits), " and ".join(h for _t, h in hits)


def reached(item: dict, log: CallLog, ended: str) -> tuple[Any, str]:
    """(True, how it was reached), (False, why not: the conversation ended before its moment came, a no) or
 ("harness_failure", what is missing although its moment came)."""
    rule = item.get("reached") or {}
    if not isinstance(rule, dict) or not rule.get("text"):
        raise SpecError("%s: reached needs a text and a rule" % item.get("id"))
    ok, note, came = delivered(rule, log)
    if ok:
        return True, note
    due = rule.get("due")
    if came is None and due:
        hit = due_came(due, log)
        if hit:
            came, note = True, "%s, though %s at %.1f s (%s)" % (note, due["text"], hit[0], hit[1])
    if came:
        return "harness_failure", note
    return False, "%s: %s before its moment came" % (note, ended)
