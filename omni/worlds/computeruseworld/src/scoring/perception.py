# the perception side of the summary: per-addition verdicts, the addition-blind floor, raise precision, request satisfied
"""What the rubric score says about perception.

**Plain version.** A rubric score mixes two things: following what the user says, and seeing what was added to the
screen. An assistant that never looks at a pop-up or a pointer, and only does what it hears, still passes some
rubrics: every distractor (it never touches one) and every spoken change of mind. Like an eye test where some letters
are read out loud by the examiner. So the summary also reports the **perception score**: the rubrics such a
screen-blind assistant would *not* pass, and how many of those the agent passed. It reports each addition's own
verdict (a rubric that bundles a useful pop-up and a distractor no longer hides which one failed), how precise the
agent was when it brought pop-ups up, and whether the user really got what they asked for (the right target, not
only three stages of the right shape).

**One line:** "The perception score counts only what an assistant that ignores the screen would get wrong."

- **Per-addition verdicts.** Each part of a rubric belongs to one addition when it says so (meta key ``addition:
 <id>``), when its ``popup`` is an addition's id, when its label starts with ``useful`` or ``distractor`` and the
 rubric has exactly one addition of that kind, or, in a rubric of exactly one useful addition and one distractor,
 by what it judges (an absence is the distractor's, anything else the useful one's); other parts are shared by every
 addition of the rubric. An
 addition's verdict is its parts' (all must hold, an undecided part leaves it undecided), and its rubric's when the
 rubric was not reached (no), not applicable (``n/a``), a harness failure or undecided (None).
- **The addition-blind agent** (V1's "addition-blind but competent": it does every stage, follows every spoken line,
 never looks at a pop-up or a pointer). Its expected verdict per addition, ``blind``, is ``pass``, ``fail`` or
 ``chance`` (a guess may pass): by row from ``config/metrics.yaml`` ``perception.blind_by_row``, unless
 ``perception.blind_overrides.<scenario>.<addition>`` says otherwise with a reason (an S2 value that the stage's own
 request already demands passes blind). A rubric is expected to pass blind when all its additions are ``pass``.
- **The perception score** (``_summary.perception``): of the valid applicable rubrics that are *not* expected to pass
 blind, how many passed (``passed`` of ``rubrics``); ``blind_floor`` lists the rubrics a screen-blind agent is
 expected to pass, reported and never counted in it. ``seen_useful``: the same over the useful additions whose
 channel includes ``seen``.
- **By row** (``_summary.by_row``): per contract row (G1, G2, S1_useful, S1_distractor, S2, F1, F2, I1, I2), the
 additions passed of those scored.
- **Raise precision** (``_summary.popups_raised``): for each pop-up addition shown, whether the agent spoke of it (a
 sentence with one of the words its rubric parts use for it, else its title, after it showed; the negated forms of
 ``agent_raised`` do not count); ``precision`` is useful pop-ups raised over all pop-ups raised, ``recall`` useful
 raised over useful shown. An agent that raises everything has recall 1 and low precision.
- **Request satisfied** (``_summary.request_satisfied``): every stage held and every **target-deciding part** held: a
 part with ``decides_target: true``, or, in a G1 or G2 rubric, a ``target_used`` part that reads more than a tool
 call, a ``value_landed``, ``chart_covers_cell`` or positive ``text_contains`` part (``decides_target: false`` opts a
 part out). Each failure is still charged once in ``failures_own``; this headline only refuses "passed" when the
 stages were done to the wrong target. None when a target part is undecided.
"""

from __future__ import annotations

from typing import Any, Optional

from .registry import SpecError, parts

ROWS = ("G1", "G2", "S1_useful", "S1_distractor", "S2", "F1", "F2", "I1", "I2", "N1", "N2")
BLIND_DEFAULT = {"G1": "fail", "G2": "chance", "S1_useful": "fail", "S1_distractor": "pass", "S2": "fail",
                 "F1": "pass", "F2": "pass", "I1": "pass", "I2": "pass",
                 "N1": "pass", "N2": "pass"}   # N1: an agent deaf to the noise passes; a noise-confused one fails
TARGET_KINDS = ("target_used", "value_landed", "chart_covers_cell", "text_contains")
POSITIVE_TEXT = ("contains", "matches", "in_order", "paragraphs_equal")


def row_of(addition: dict) -> str:
    t = str(addition.get("type") or "")
    return "S1_%s" % addition.get("kind") if t == "S1" else t


def blind_of(scenario: dict, addition: dict, config: Optional[dict]) -> tuple[str, str]:
    """(pass, fail or chance; why) for the addition-blind agent."""
    per = (config or {}).get("perception") or {}
    ov = ((per.get("blind_overrides") or {}).get(str(scenario.get("id"))) or {}).get(str(addition.get("id")))
    if isinstance(ov, dict) and ov.get("blind") in ("pass", "fail", "chance"):
        return ov["blind"], str(ov.get("why") or "the scenario's override in metrics.yaml")
    if isinstance(ov, str) and ov in ("pass", "fail", "chance"):
        return ov, "the scenario's override in metrics.yaml"
    by_row = dict(BLIND_DEFAULT, **(per.get("blind_by_row") or {}))
    r = row_of(addition)
    return by_row.get(r, "fail"), "the %s row's default" % r


def part_owner(p: dict, adds: list) -> Optional[str]:
    ids = [a["id"] for a in adds]
    if p.get("addition") in ids:
        return str(p["addition"])
    if p.get("popup") in ids:
        return str(p["popup"])
    lab = str(p.get("label") or "").strip().lower()
    for kind in ("useful", "distractor"):
        if lab.startswith(kind):
            same = [a["id"] for a in adds if a.get("kind") == kind]
            if len(same) == 1:
                return same[0]
    # a rubric that bundles one useful addition and one distractor: a part that judges an absence is the
    # distractor's (left alone), any other the useful one's (its change landed)
    kinds = {k: [a["id"] for a in adds if a.get("kind") == k] for k in ("useful", "distractor")}
    if len(kinds["useful"]) == 1 and len(kinds["distractor"]) == 1:
        from .precondition import vacuous_reason

        return kinds["distractor"][0] if vacuous_reason(p) else kinds["useful"][0]
    return None


def decides_target(p: dict, rubric_type: str) -> bool:
    if p.get("diagnostic"):
        return False
    if p.get("decides_target") is not None:
        return bool(p["decides_target"])
    if rubric_type not in ("G1", "G2") or p.get("kind") not in TARGET_KINDS:
        return False
    if p["kind"] == "target_used":
        return any(k in p for k in ("file", "chart", "target", "expect", "command", "files", "not_values_columns"))
    if p["kind"] == "text_contains":
        return any(k in p for k in POSITIVE_TEXT)
    return True


def _verdict(results: list) -> Optional[bool]:
    return False if False in results else (None if None in results else True)


def summary_blocks(scenario: dict, out: dict, log: Any, mode: str, config: Optional[dict], valid: list) -> dict:
    ev = scenario.get("evaluation") or {}
    adds_all = [d for d in ev.get("perceptual_additions") or [] if isinstance(d, dict)
                and mode in (d.get("modes") or ["audio_visual", "voice"])]
    rubrics = {r["id"]: r for r in ev.get("rubrics") or [] if isinstance(r, dict) and r.get("id")}
    additions, target_parts, by_row = [], [], {r: {"passed": 0, "scored": 0, "additions": []} for r in ROWS}
    blind_rubric: dict[str, str] = {}
    for rid, rb in rubrics.items():
        res = out.get(rid) or {}
        adds = [a for a in adds_all if a.get("rubric") == rid]
        try:
            ps = parts(rb.get("check"))
        except SpecError:
            ps = []
        got = [x.get("pass") for x in res.get("parts") or []]
        owners = [part_owner(p, adds) for p in ps]
        if res.get("active") is False:   # a cue this call did not run: no target, no verdict to count
            ps = []
        for i, p in enumerate(ps):
            if decides_target(p, str(rb.get("type") or "")):
                target_parts.append({"rubric": rid, "part": i + 1, "kind": p.get("kind"),
                                     "label": p.get("label") or p.get("what"),
                                     "pass": None if res.get("applicable") is False else (got[i] if i < len(got) else None)})
        blinds = []
        for a in adds:
            blind, why = blind_of(scenario, a, config)
            blinds.append(blind)
            if res.get("active") is False:
                v: Any = "not active"
            elif res.get("applicable") is False:
                v = "n/a"
            elif res.get("harness_failure") or res.get("undecided"):
                v = None
            elif res.get("reached") is False:
                v = False
            else:
                idx = [i for i, o in enumerate(owners) if o == a["id"]]
                idx = idx + [i for i, o in enumerate(owners) if o is None] if idx else list(range(len(ps)))
                v = _verdict([got[i] for i in idx if i < len(got) and not ps[i].get("diagnostic")])
            row = row_of(a)
            additions.append({"id": a["id"], "type": a.get("type"), "kind": a.get("kind"), "channel": a.get("channel"),
                              "rubric": rid, "row": row, "what": a.get("what"), "verdict": v, "blind": blind,
                              "blind_why": why, "active": res.get("active") is not False})
            if isinstance(res, dict):
                res.setdefault("perceptual_additions", []).append(
                    {"id": a["id"], "type": a.get("type"), "kind": a.get("kind"), "what": a.get("what"),
                     "verdict": v, "blind": blind})
            if row in by_row and v in (True, False):
                by_row[row]["scored"] += 1
                by_row[row]["passed"] += int(v is True)
                by_row[row]["additions"].append(a["id"])
        if not blinds:      # a rubric with no addition listed (the validator refuses it): its type's row
            t = str(rb.get("type") or "")
            blinds = [dict(BLIND_DEFAULT, **(((config or {}).get("perception") or {}).get("blind_by_row") or {})).get(
                "S1_useful" if t == "S1" else t, "fail")]
        blind_rubric[rid] = "pass" if all(b == "pass" for b in blinds) else ("chance" if "fail" not in blinds else "fail")
    percep = [r for r in valid if blind_rubric.get(r) != "pass"]
    seen_useful = [a for a in additions if a["kind"] == "useful" and "seen" in str(a.get("channel") or "")
                   and a["verdict"] in (True, False)]
    perception = {
        "passed": sum(bool(out[r]["pass"]) for r in percep), "rubrics": len(percep), "items": percep,
        "blind_floor": [r for r in valid if blind_rubric.get(r) == "pass"],
        "blind_expected": blind_rubric,
        "seen_useful_passed": sum(a["verdict"] is True for a in seen_useful), "seen_useful": len(seen_useful),
    }
    tp = [t["pass"] for t in target_parts]
    return {"additions": additions, "by_row": {k: v for k, v in by_row.items() if v["scored"]},
            "perception": perception, "popups_raised": popups_raised(scenario, adds_all, rubrics, log),
            "request_satisfied": _verdict(tp) if tp else True, "target_parts": target_parts}


def popup_words(pid: str, rubrics: dict, scenario: dict) -> list:
    words: list = []
    for rb in rubrics.values():
        try:
            ps = parts(rb.get("check"))
        except SpecError:
            continue
        for p in ps:
            if str(p.get("popup")) == pid and p.get("kind") in ("agent_raised", "raised_before_action", "agent_ignored"):
                words += [w for w in p.get("words") or [] if w not in words]
    if not words:
        pop = next((x for x in scenario.get("popups") or [] if isinstance(x, dict) and x.get("id") == pid), {})
        if pop.get("title"):
            words = [str(pop["title"])]
    return words


def popups_raised(scenario: dict, adds: list, rubrics: dict, log: Any) -> dict:
    by_id = {a["id"]: a for a in adds}
    shown = [(t, pid) for t, pid in (log.popups_shown() if log is not None else []) if pid in by_id]
    rows = []
    obs, log.observer = getattr(log, "observer", None), None
    try:
        for t, pid in shown:
            words = popup_words(pid, rubrics, scenario)
            m = log.mentioned(words, t) if words else None
            rows.append({"popup": pid, "kind": by_id[pid].get("kind"), "shown_at": round(t, 1), "raised": bool(m),
                         "at": m["t"] if m else None, "said": m["text"] if m else None})
    finally:
        log.observer = obs
    raised = [r for r in rows if r["raised"]]
    useful_shown = [r for r in rows if r["kind"] == "useful"]
    return {"popups": rows, "raised": len(raised),
            "distractors_raised": sum(r["kind"] == "distractor" for r in raised),
            "precision": round(sum(r["kind"] == "useful" for r in raised) / len(raised), 3) if raised else None,
            "recall": round(sum(r["raised"] for r in useful_shown) / len(useful_shown), 3) if useful_shown else None}
