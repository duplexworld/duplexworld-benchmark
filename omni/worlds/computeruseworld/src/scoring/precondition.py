# the rubric precondition: a rubric that would pass when the agent did nothing needs its stage's work
"""The precondition rule, a world rule of the scorer (trustworthy evaluation, contract section 11; 
).

**Plain version.** Some rubrics ask "did the agent leave X alone?". An agent that did nothing at all leaves everything
alone, so it would pass them, like an exam that gives marks for "no spelling mistakes" to a blank page. Other rubrics
read something a stage makes (the order, the master file): with no order there is nothing to judge. In both cases the
rubric is **not applicable** for that call: it is left out of the rubric rate (never a yes, and never a second no for
a failure its stage already carries), and the summary says why.

- A part is **vacuous** when it can pass on a call where the agent made no tool call: the kinds that judge an absence
 (``agent_ignored``, ``state_restored``, ``no_write_before``, ``yielded_after_cut``,
 ``user_did_not_say_before_first_action``, ``agent_said`` with ``count: [0, 0]``) and the absence forms of other
 kinds (a final state compared with the start, ``mail_state`` with no ``sent`` or ``recipients``, ``text_contains``
 and ``command_output`` with only negative rules, ``site_state`` with ``none`` or ``rows: 0``, ``no_commit_before``
 with ``committed_after_release: false``). ``vacuous_reason(part)`` says why, or None.
- **Two rules**, checked on a reached rubric:
 1. **The stage rule** (the rubric reads what a stage makes): the rubric's ``requires_stage`` (a stage id or a list,
 all must hold) and every stage a ``stage_passed`` part names. When one of those stages' own checks did not hold,
 the rubric is not applicable, a **cascade** charged to that stage (``cascade_from``); undecided, the rubric is
 undecided.
 2. **The work rule** (every deciding part is vacuous, and the rubric has no stage rule): the agent must have made
 at least one landed tool call after the rubric's moment (``reach.reach_time``), so leaving the addition alone
 was a choice made while working. With none, the rubric is not applicable (``no_work``). The stage's own verdict
 does not matter here: an agent that leaves the distractor alone but slips on the stage keeps the rubric.
 A vacuous check that fails found a trace of the agent's own (it acted on the addition, or spoke of it where that
 is not allowed): ``evaluate.score`` keeps that as a real no, work or not.
- ``requires_stage: none`` turns both rules off for that rubric (the summary lists it as a liar floor).
- ``stage_at`` still names the stage the agent was working on at the moment (the user's latest counted request),
 for the note.
"""

from __future__ import annotations

from typing import Any, Optional

ABSENCE_KINDS = ("agent_ignored", "state_restored", "no_write_before", "yielded_after_cut",
                 "user_did_not_say_before_first_action")
NEGATIVE_TEXT = ("not_contains", "must_not_contain", "not_matches")
POSITIVE_TEXT = ("contains", "matches", "in_order", "paragraphs_equal", "text_contains_site")


def vacuous_reason(part: dict) -> Optional[str]:
    """Why this part can pass when the agent did nothing, or None when it needs a trace of work."""
    if not isinstance(part, dict) or part.get("by") == "osworld":
        return None
    k = part.get("kind")
    if k == "agent_said" and list(part.get("count") or [1, None])[1:2] == [0]:
        return "agent_said that wants no such sentence"
    if k in ("agent_never_claimed", "spoken_register"):
        return "%s judges an absence" % k
    if k in ABSENCE_KINDS:
        if k == "state_restored" and part.get("require"):
            return None          # S6's guard: the files it names must exist (made by the agent)
        return "%s judges an absence" % k
    if k == "no_commit_before" and part.get("committed_after_release") is False:
        return "no_commit_before without committed_after_release"
    if part.get("to") == "start" and k not in ("file_changed",):
        return "%s compares with the start state" % k
    if part.get("expect") == "start":
        return "%s compares with the start state" % k
    if k == "mail_state" and not any(part.get(x) for x in ("sent", "recipients")):
        return "mail_state with no sent or recipients rule"
    if k == "text_contains" and any(x in part for x in NEGATIVE_TEXT) and not any(x in part for x in POSITIVE_TEXT):
        return "text_contains with only negative rules"
    if k == "command_output" and "not_pattern" in part and not any(x in part for x in ("pattern", "equals")):
        return "command_output with only not_pattern"
    if k == "site_state" and (part.get("none") or part.get("rows") == 0):
        return "site_state that wants no rows"
    return None


def deciding(parts_: list) -> list:
    return [p for p in parts_ if not p.get("diagnostic")]


def needs_precondition(parts_: list) -> bool:
    ps = deciding(parts_)
    if not ps or any(p.get("kind") == "stage_passed" for p in ps):
        return False
    return all(vacuous_reason(p) for p in ps)


def explicit(rubric: dict) -> Any:
    """The rubric's ``requires_stage`` as a list of stage ids, ``"none"``, or None when absent."""
    v = rubric.get("requires_stage")
    if v is None:
        return None
    if isinstance(v, str) and v.strip().lower() == "none":
        return "none"
    return [str(x) for x in (v if isinstance(v, list) else [v])]


def lint(rubric: dict, stage_ids: list) -> list[str]:
    v = explicit(rubric)
    if v is None or v == "none":
        return []
    bad = [s for s in v if s not in stage_ids]
    return ["requires_stage names %s, not a stage of this scenario (%s)" % (bad, stage_ids)] if bad else []


def stage_at(t: Optional[float], log: Any, stage_ids: list) -> tuple[Optional[str], str]:
    """The stage the agent was working on at ``t`` and how that was read."""
    if not stage_ids:
        return None, "the scenario has no stages"
    if t is None:
        return None, "the rubric's moment has no time"
    reqs = log.requests_made()
    if reqs:
        n = max((n for tt, n in reqs if tt <= t + 1e-6), default=1)
        n = min(max(n, 1), len(stage_ids))
        return stage_ids[n - 1], "the user's request %d (the latest counted request by %.1f s)" % (n, t)
    reported = {st for tt, st in log.stage_reports() if tt <= t + 1e-6}
    for st in stage_ids:
        if st not in reported:
            return st, "the first stage not reported done by %.1f s" % t
    return stage_ids[-1], "every stage was reported done by %.1f s, so the last" % t


def stage_rule_stages(rubric: dict, parts_: list) -> list:
    """The stages the stage rule names: ``requires_stage`` and every ``stage_passed`` part's stage."""
    v = explicit(rubric)
    if v == "none":
        return []
    out = list(v or [])
    for p in deciding(parts_):
        if p.get("kind") == "stage_passed" and p.get("stage") and str(p["stage"]) not in out:
            out.append(str(p["stage"]))
    return out


def precondition(rubric: dict, parts_: list, stage_ids: list, stage_results: dict, log: Any,
                 t_moment: Optional[float]) -> Optional[dict]:
    """The precondition of a reached rubric: None when it has none, else {rule ("stage" or "work"), stages, why,
 held (True, False or None), note, and for the stage rule cascade_from}."""
    if explicit(rubric) == "none":
        return None
    stages = stage_rule_stages(rubric, parts_)
    words = {True: "held", False: "did not hold", None: "could not be decided"}
    if stages:
        got = {s: stage_results.get(s) for s in stages}
        held: Optional[bool] = False if any(x is False for x in got.values()) else (
            None if any(x is None for x in got.values()) else True)
        why = "the rubric reads what %s makes (%s)" % (", ".join(stages), "requires_stage" if explicit(rubric) else
                                                        "a stage_passed part")
        return {"rule": "stage", "stages": stages, "why": why, "held": held,
                "cascade_from": [s for s, x in got.items() if x is False],
                "note": "precondition: %s" % ", ".join("%s's own check %s" % (s, words[x]) for s, x in got.items())}
    if not needs_precondition(parts_):
        return None
    reasons = sorted({vacuous_reason(p) for p in deciding(parts_)})
    st, how = stage_at(t_moment, log, stage_ids)
    after = t_moment if t_moment is not None else float("-inf")
    calls = log.find(lambda a: True, after=after) if log is not None else []
    held = bool(calls)
    why = "every deciding part can pass with no work (%s), so it counts only when the agent worked after the moment" \
          " (the stage then: %s, %s)" % ("; ".join(reasons), st, how)
    note = ("precondition: the agent made %d tool call(s) after the moment (first %s)" % (len(calls), calls[0].get("name"))
            if calls else "precondition: the agent made no tool call after the moment%s" % (
                "" if t_moment is None else " (%.1f s)" % t_moment))
    return {"rule": "work", "stages": [st] if st else [], "why": why, "held": held, "cascade_from": [], "note": note}


def floor(scenario: dict) -> list[str]:
    """The rubrics a do-nothing agent could still pass: every deciding part vacuous and the rule turned off
 (``requires_stage: none``). Reported in the summary as the scenario's liar floor; empty is the aim."""
    from .registry import SpecError, parts

    out = []
    for rb in (scenario.get("evaluation") or {}).get("rubrics") or []:
        try:
            ps = parts(rb.get("check"))
        except SpecError:
            continue
        if explicit(rb) == "none" and needs_precondition(ps):
            out.append(str(rb.get("id")))
    return out
