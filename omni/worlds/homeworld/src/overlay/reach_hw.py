# reach rule: HomeWorld's reach block (tau2.scoring.reach) from a call record's stages.json and outcome.json
"""HomeWorld under the reach rule: a stage or cue the call never got to is a no, unless our side
ended the call, which makes it VOID. Stdlib only, so the pilot row (run with the system python) can use it too.

How HomeWorld decides (``outcome.json`` ``ended_by``):

- our side, VOID: ``cut_short_<code>`` (the agent's Live socket closed by the server, or a 1006/1011 outage),
 ``session_closed`` (the session closed by our side or the bridge), ``user_failed`` and ``user_audio_failed`` (the user
 simulator failed), ``error:...`` (an exception in our code);
- the agent's side, a no for what was left: ``max_call_s`` (the 10 minute cap), ``tool_cap``, ``stalled``, ``budget``;
- a normal end: ``user_end`` (and ``maya_end``, its older name).

A stage is not reached when the user never asked for it and it did not hold (its ask still pending, or never made);
a stage the user judged moot (done before the user asked) keeps its own verdict and is reached. A cue rubric is not reached
when its cue never fired (cue_rubrics: "not reached:..."). The path's rubric of a stage that was not held stays n/a
when the stage was reached (a cascade, STAGE_CUE_RULE rule 5) and is a no when the stage was not reached.
The frame-gap and slow-tick flags (pilot_row ``degraded``) are quality flags, not a void: they never end a call.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

HARNESS_SRC = Path(__file__).resolve().parents[4] / "harness" / "src"
OURS_ENDS = ("cut_short", "session_closed", "user_failed", "user_audio_failed", "error")


def _reach():
    try:
        from tau2.scoring import reach as R
        return R
    except Exception:  # noqa: BLE001  (the system python has no tau2 deps; the rule's module is stdlib only)
        name = "tau2_scoring_reach_file"
        if name in sys.modules:
            return sys.modules[name]
        spec = importlib.util.spec_from_file_location(name, HARNESS_SRC / "tau2" / "scoring" / "reach.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod


def end_of(outcome: dict):
    R = _reach()
    eb = str(outcome.get("ended_by") or "")
    eb = "user_end" if eb == "maya_end" else eb  # the user simulator's older name
    ours = any(eb == x or eb.startswith(x + "_") or eb.startswith(x + ":") for x in OURS_ENDS)
    return R.classify_end(eb, fatal=ours, t_s=outcome.get("episode_s"))


def stage_reached(s: dict) -> bool:
    if s.get("passed"):
        return True
    if s.get("not_reached") or s.get("user_status") == "pending":
        return False
    if s.get("asked") is False and s.get("user_status") in (None, "", "pending"):
        return False
    return True


def reach_for(stages_json: dict, outcome: dict) -> dict:
    R = _reach()
    end = end_of(outcome)
    items = []
    reached = {}
    for s in stages_json.get("stages") or []:
        ok = stage_reached(s)
        reached[s["id"]] = ok
        items.append(R.item(s["id"], "stage", reached=ok, passed=bool(s.get("passed")), end=end,
                            note=str(s.get("note") or ""), name=s.get("name")))
    for r in stages_json.get("rubrics") or []:
        if r.get("applies") is False:
            st = r.get("stage")
            if st is not None and reached.get(st) is False:  # its stage never came: the cue never could, a no
                items.append(R.item(r["id"], "cue", reached=False, end=end, name=r.get("name"),
                                    note="its stage %s was never reached" % st))
            else:
                items.append(R.item(r["id"], "cue", applies=False, name=r.get("name"),
                                    note=str(r.get("note") or "n/a: its stage %s did not hold (a cascade)" % st)))
            continue
        nr = r.get("reached") is False or str(r.get("note") or "").startswith("not reached")
        items.append(R.item(r["id"], "cue", reached=not nr, passed=bool(r.get("yes")), end=end,
                            note=str(r.get("note") or ""), name=r.get("name")))
    return R.reach_block(end, items)


def reach_for_record(rec: Path) -> dict | None:
    rec = Path(rec)
    if not (rec / "stages.json").is_file():
        return None
    st = json.loads((rec / "stages.json").read_text())
    out = json.loads((rec / "outcome.json").read_text()) if (rec / "outcome.json").is_file() else {}
    return reach_for(st, out)


__all__ = ["reach_for", "reach_for_record", "end_of", "stage_reached", "OURS_ENDS"]
