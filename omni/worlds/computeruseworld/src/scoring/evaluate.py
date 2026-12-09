# one call's evaluation: each stage's check, each rubric's reach and check, the summary
"""``score(record)`` scores one call record against its scenario's ``evaluation`` block and stages and writes
``<record>/post/evaluation.json`` (the shape of SheetsWorld's, so the run pages can show it).

- A **stage** holds when every part of its check passes and the stage it comes ``after`` holds (SheetsWorld). Its
 own check's result (``check_pass``) is kept too, because a later rubric may ask whether that stage's check held.
- A **rubric** is scored in the modes it lists (default both) and, when it has ``needs_fd: true``, only in a call
 whose user could talk over the agent (the record says so); otherwise it is ``applicable: false``. An applicable
 rubric is reached or not by ``reach.reached``; a delivered rubric passes when its check passes.
- A part that cannot be decided (a spec error, a state the collector did not fetch, a scorer error) is never a
 pass: its item is ``undecided`` and the call is excluded from the results, as a harness failure is, with the
 reason, until the scenario or the collection is fixed.
- A rubric whose cues this call did not run (``scenario/cues.py``: the scenario's ``cues``, or the run's setting,
 as deployment.json ``scenario_view.cues`` records it) is ``active: false``: not scored, never a fail, out of every
 rate, listed in ``rubrics_not_active``. The summary carries the cue count and each active cue's kind, channel and
 type (``cues``), so results can be cut by them.
- ``_summary``: passed (all three stages), stages held, rubrics passed of the applicable and valid ones, the
 harness failures, the undecided items, ``excluded`` and why, how the conversation ended, the harness's degraded
 flag, the perceptual additions with their kinds.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterator, Optional

import yaml

from .calllog import CallLog, t_start
from .context import Ctx, Fail
from .evidence import Evidence
from .registry import KINDS, Outcome, SpecError, lint_part, load_all, parts
from .state import FinalState, NotCollected, StartState

WORLD = Path(__file__).resolve().parents[2]
ADDITION_KINDS = ("useful", "distractor")
MODES = ("audio_visual", "voice")


def load_config(world: Path = WORLD) -> dict:
    p = Path(world) / "config" / "metrics.yaml"
    return yaml.safe_load(p.read_text()) if p.is_file() else {}


def _load_scenario_files():  # the one resolver of scenario files (src/scenario/scenario_files.py)
    import importlib.util as _u
    import types
    f = Path(__file__).resolve().parent / ".." / "scenario" / "scenario_files.py"
    if f.is_file():
        _s = _u.spec_from_file_location("cuw_scenario_files", f)
        _m = _u.module_from_spec(_s)
        _s.loader.exec_module(_m)
        return _m

    def scenario_file(world, sid):  # a partial copy of the world (a test's tmp world): the same rule, inline
        d = Path(world) / "config" / "scenarios"
        top = d / f"{sid}.yaml"
        hits = [] if top.is_file() or not d.is_dir() else sorted(d.rglob(f"{sid}.yaml"))
        return hits[0] if hits else top
    return types.SimpleNamespace(scenario_file=scenario_file)


SF = _load_scenario_files()


def load_scenario(scenario_id: str, world: Path = WORLD) -> dict:
    p = SF.scenario_file(world, scenario_id)
    if not p.is_file():
        raise ValueError("no scenario file %s" % p)
    return yaml.safe_load(p.read_text())


def all_parts(scenario: dict, with_keys: bool = False) -> Iterator[tuple]:
    """(item, role, part) for every part of every stage and rubric check (with ``with_keys`` also its key,
 ``<item id>.<n>``). A check that cannot be read yields nothing here (``lint`` reports it)."""
    ev = scenario.get("evaluation") or {}
    for role, items in (("stage", scenario.get("stages") or []), ("rubric", ev.get("rubrics") or [])):
        for item in items:
            if not isinstance(item, dict) or "check" not in item:
                continue
            try:
                ps = parts(item["check"])
            except SpecError:
                continue
            for i, p in enumerate(ps):
                yield (item, role, p, "%s.%d" % (item.get("id"), i)) if with_keys else (item, role, p)


def lint(scenario: dict) -> list[str]:
    """Problems that stop a scenario from being scored: each check's form (kind, role, parameters), each rubric's
 reached and due rule, the additions' kinds."""
    from .reach import DUE, REACHED

    load_all()
    out = []
    ev = scenario.get("evaluation") or {}
    for role, items in (("stage", scenario.get("stages") or []), ("rubric", ev.get("rubrics") or [])):
        for item in items:
            where = "%s %s" % (role, item.get("id"))
            if "check" not in item:
                out.append("%s has no check" % where)
                continue
            try:
                ps = parts(item["check"])
            except SpecError as e:
                out.append("%s: %s" % (where, e))
                continue
            for i, p in enumerate(ps):
                out += ["%s part %d: %s" % (where, i + 1, x) for x in lint_part(p, role)]
                from .outputs import declared, placeholders

                ids = {o["id"] for o in declared(scenario)}
                for x in placeholders(p.get("command")) if p.get("command") is not None else []:
                    if x not in ids:
                        out.append("%s part %d: {{output:%s}} names no declared output" % (where, i + 1, x))
            if ps and all(p.get("diagnostic") for p in ps):
                out.append("%s: every part is diagnostic, so nothing decides it" % where)
            if role == "rubric":
                from .precondition import lint as pre_lint

                out += ["%s: %s" % (where, x) for x in pre_lint(item, [s.get("id") for s in scenario.get("stages") or []])]
                r = item.get("reached")
                if not isinstance(r, dict) or not r.get("text"):
                    out.append("%s: reached needs a text and a condition" % where)
                    continue
                bad = [k for k in r if k not in REACHED + ("text", "due")]
                if bad:
                    out.append("%s: reached has unknown conditions %s" % (where, bad))
                if not any(k in r for k in REACHED):
                    out.append("%s: reached names no condition" % where)
                d = r.get("due")
                if d is not None:
                    if not isinstance(d, dict) or not d.get("text") or not any(k in d for k in DUE):
                        out.append("%s: due needs a text and one of %s" % (where, list(DUE)))
                    else:
                        bad = [k for k in d if k not in DUE + ("text",)]
                        if bad:
                            out.append("%s: due has unknown conditions %s" % (where, bad))
    for d in ev.get("perceptual_additions") or []:
        if not isinstance(d, dict) or d.get("kind") not in ADDITION_KINDS or not d.get("id") or not d.get("rubric"):
            out.append("evaluation.perceptual_additions: each needs an id, a rubric and kind useful or distractor: %r" % (d,))
    if "not_reached" in ev and str(ev["not_reached"]) != "no":
        out.append("evaluation.not_reached is %r; this checker scores it 'no'" % ev["not_reached"])
    return out


# ------------------------------------------------------------------ records
def record_dirs(path: Path) -> list[Path]:
    path = Path(path).resolve()
    if (path / "events.jsonl").is_file():
        return [path]
    return sorted(p.parent for p in path.glob("**/events.jsonl"))


def scenario_of(rec: Path, log: CallLog) -> Optional[str]:
    """The record's scenario: deployment.json ``scenario_id`` or ``scenario`` (an id), else the folder after
 ``scenarios`` in the record's path (``experiments/scenarios/<id>/<settings label>/<call>/...``)."""
    for k in ("scenario_id", "scenario"):
        v = log.deployment.get(k)
        if isinstance(v, str) and re.fullmatch(r"[a-z][a-z0-9_]*", v):   # a cell id, or a port such as port_sheets_task1
            return v
    parts_ = rec.parts
    if "scenarios" in parts_:
        i = len(parts_) - 1 - parts_[::-1].index("scenarios")
        if i + 1 < len(parts_):
            return parts_[i + 1]
    return None


def settings_label(rec: Path) -> str:
    parts_ = rec.parts
    if "scenarios" in parts_:
        i = len(parts_) - 1 - parts_[::-1].index("scenarios")
        if i + 2 < len(parts_):
            return parts_[i + 2]
    return ""


# ------------------------------------------------------------------ scoring
def run_part(part: dict, ctx: Ctx) -> Outcome:
    """One ``by: ours`` part, with its side-by-side evidence (``extra["evidence"]``, see evidence.py)."""
    kind = KINDS.get(part.get("kind"))
    log_only = kind is not None and "final state" not in kind.reads
    ev = Evidence("what happened in the call" if log_only else "the call's end state",
                  "what the rubric requires" if log_only else "the ground truth")
    ctx.ev, ctx.state.observer, ctx.log.observer = ev, ev, ev
    ctx.part = part
    n0 = len(ctx.names)
    try:
        o = _run_part(part, ctx)
    finally:
        ctx.state.observer = ctx.log.observer = None
        ctx.part = {}
    found = [n for n in ctx.names[n0:] if n["name"] in ("close", "wrong")]
    if found:
        o.note += " (%s)" % "; ".join(
            "read %s for %s: the name is %s" % (n["actual"], n["expected"], n["name"]) for n in found)
        o.extra["names"] = ctx.names[n0:]
    if not ev.rows:
        # every part shows at least its finding beside its rule (contract section 11), even a kind that writes no
        # rows of its own
        from .evidence import short

        rule = {k: v for k, v in part.items() if k not in ("by", "kind", "what", "label", "note", "why", "read",
                                                            "diagnostic")}
        ev.row(part.get("what") or part.get("label") or part.get("kind"), o.note, short(rule, 300), o.passed)
    o.extra["evidence"] = ev.to_dict(part, o.note, o.passed)
    return o


def _run_part(part: dict, ctx: Ctx) -> Outcome:
    kind = KINDS.get(part.get("kind"))
    if kind is None:
        return Outcome(None, "spec error: unknown check kind %r" % part.get("kind"))
    try:
        o = kind.fn(part, ctx)
    except SpecError as e:
        return Outcome(None, "spec error in %s: %s" % (part.get("kind"), e))
    except NotCollected as e:
        return Outcome(None, "not collected: %s" % e)
    except Fail as e:
        return Outcome(False, str(e))
    except Exception as e:  # noqa: BLE001 - a scorer bug is reported, never a pass
        return Outcome(None, "scorer error in %s: %s: %s" % (part.get("kind"), type(e).__name__, e))
    if not isinstance(o, Outcome):
        return Outcome(None, "scorer error: %s returned %r" % (part.get("kind"), o))
    return o


NAME_ORDER = ("exact", "close", "wrong", "none")


def name_of(names: list) -> str:
    """How the file names the agent used compare with the names the check expected, worst first: ``exact`` (every
 file at its expected path), ``close`` (found by case, spacing, underscore, hyphen or extension synonym), ``wrong``
 (found only through the saved-files ledger, under another name), ``none`` (no file found), ``n/a`` (the check
 asked for no file). Reported beside pass; it decides pass only for a stage whose task is the name."""
    got = [n["name"] for n in names if n.get("name") in NAME_ORDER]
    return max(got, key=NAME_ORDER.index) if got else "n/a"


def check_item(item: dict, role: str, ctx: Ctx, osres: dict) -> tuple[Optional[bool], list[str], dict]:
    """(passed: True, False or None when a part could not be decided; notes; extra)."""
    try:
        ps = parts(item.get("check"))
    except SpecError as e:
        return None, ["spec error: %s" % e], {}
    notes, extra = [], {"parts": []}
    ctx.item, ctx.role, ctx.siblings = item, role, ps
    ctx.names = []
    for i, p in enumerate(ps):
        key = "%s.%d" % (item.get("id"), i)
        o = osres.get(key) if p.get("by") == "osworld" else run_part(p, ctx)
        if o is None:
            o = Outcome(None, "OSWorld's part was not run")
        label = "OSWorld %s" % (p.get("func") if not isinstance(p.get("func"), list) else "+".join(p["func"])) \
            if p.get("by") == "osworld" else p.get("kind")
        extra["parts"].append(dict({"part": label, "pass": o.passed, "note": o.note}, **o.extra))
        if p.get("diagnostic"):
            label = "diagnostic %s" % label
        notes.append(o.note if len(ps) == 1 else "%s: %s" % (label, o.note))
    got = [x["pass"] for x, p in zip(extra["parts"], ps) if not p.get("diagnostic")]
    for x, p in zip(extra["parts"], ps):
        if p.get("diagnostic"):
            x["diagnostic"] = True     # reported (OSWorld's whole-task score), never part of the verdict
    # a part that is no decides the item; otherwise a part that could not be decided leaves it undecided
    ok: Optional[bool] = False if False in got else (None if None in got else True)
    extra["name"] = name_of(ctx.names)
    extra["file_names"] = list(ctx.names)
    return ok, notes, extra


def check_stage(st: dict, ctx: Ctx, osres: dict) -> tuple[Optional[bool], list[str], dict]:
    """A stage's check with its declared outputs (outputs.py;). Without any it is ``check_item``.
 With them: the check as before (the name lookup); when that is not a yes, the check again with each candidate
 file of the stage's outputs in the output's place (content first: the first whose content passes is credited).
 Then the name check of every output, reported in ``extra["outputs"]``; it decides the stage only for an output
 with ``rename_is_task``."""
    from . import outputs as O

    outs = O.of_stage(ctx.scenario, st.get("id"))
    if not outs:
        return check_item(st, "stage", ctx, osres)
    cands = {o["id"]: O.candidates_from_state(ctx.scenario, o, ctx.state) for o in outs}
    ok, notes, extra = check_item(st, "stage", ctx, osres)
    credited: dict = {}
    how = "name lookup"
    if ok is not True:
        for amap in O.assignments(outs, cands):
            ctx.pins = dict(amap)
            ctx.pin_paths = {o["path"]: amap[o["id"]] for o in outs if o.get("path") and o["id"] in amap}
            try:
                ok2, notes2, extra2 = check_item(st, "stage", ctx, osres)
            finally:
                ctx.pins, ctx.pin_paths = {}, {}
            if ok2 is True:
                ok, notes, extra, credited, how = ok2, notes2, extra2, dict(amap), "content"
                notes = notes + ["credited by content: %s" % ", ".join("%s is %s" % kv for kv in sorted(amap.items()))]
                break
    found = {n["expected"]: n.get("actual") for n in extra.get("file_names") or [] if n.get("actual")}
    rows = []
    for o in outs:
        actual = credited.get(o["id"]) or found.get(o.get("path") or "")
        by = how if o["id"] in credited else ("name lookup" if actual else "")
        if not actual and ok is True and cands.get(o["id"]):
            actual, by = cands[o["id"]][0], "best candidate"     # a placeholder command read it, no file lookup
        if not actual:
            plain = [c for c in cands.get(o["id"]) or [] if O.name_check(o, c)["name_ok"]]
            actual, by = (plain[0], "not credited") if plain else (None, "")
        rows.append(O.name_check(o, actual, by))
    extra["outputs"] = rows
    held = O.rename_held(rows)
    if held is False and ok is not False:
        ok = False
        notes = notes + ["the rename is the task and the name or folder is wrong: %s" % "; ".join(
            "%s: %s" % (r["output"], r.get("actual") or "no file") for r in rows if r.get("rename_is_task"))]
    return ok, notes, extra


def score(record: Path, scenario: Optional[dict] = None, world: Path = WORLD, config: Optional[dict] = None,
          write: bool = True, force: bool = False, stage_override: Optional[dict] = None,
          rules: Optional[dict] = None) -> dict:
    """Score one call record (a folder with events.jsonl and actions.jsonl; the collected state in
 ``post/collected/``). For audits only (``audit.py``): ``stage_override`` {stage id: True, False or None} takes
 these stage verdicts instead of running the stage checks, and ``rules`` {"precondition": False} turns the
 precondition rule off, to measure what it removes."""
    rules = dict({"precondition": True}, **(rules or {}))
    rec = Path(record).resolve()
    config = load_config(world) if config is None else config
    tick_s = float(config.get("tick_s", 0.2))
    log = CallLog.load(rec, tick_s)
    scen_id = (scenario or {}).get("id") or scenario_of(rec, log)
    if scenario is None:
        if not scen_id:
            raise ValueError("%s: the record does not name its scenario (deployment.json scenario_id)" % rec)
        scenario = load_scenario(scen_id, world)
    num = log.deployment.get("scenario_number", log.deployment.get("seed"))
    if num is not None and "scenario" in scenario and str(num) != str(scenario["scenario"]):
        raise ValueError("%s: the record is of scenario %r, not %s's %r" % (rec, num, scen_id, scenario["scenario"]))
    problems = lint(scenario)
    if problems and not force:
        raise ValueError("%s cannot be scored until its checks are fixed:\n  %s" % (scen_id, "\n  ".join(problems)))
    load_all()
    ev = scenario.get("evaluation") or {}
    state = FinalState(rec / "post" / "collected")
    from . import ledger as L

    if (rec / "actions.jsonl").is_file():
        # the saved-files ledger, derived afresh from the complete record (the collector's copy may have been taken
        # before the last actions were written); old records get one too
        state.ledger = L.derive_record(rec, [s.get("id") for s in scenario.get("stages") or []])
        old = L.load(rec / "post") or {}
        coll = {f.get("path"): f.get("collected") for f in old.get("files") or []}
        for f in state.ledger["files"]:
            f["collected"] = bool(coll.get(f.get("path"))) if f.get("path") in coll else state.fetched(f.get("path") or "")
        if write:
            L.write(rec, state.ledger)
    start = StartState(scenario, world)
    label = settings_label(rec)
    mode = log.mode(label)
    ended = log.conversation_end()
    ctx = Ctx(scenario, Path(world), start, state, log, config)

    from . import osworld as O

    os_items = [(key, p) for item, role, p, key in all_parts(scenario, with_keys=True) if p.get("by") == "osworld"]
    if os_items and state.present:
        osres = O.score_parts(os_items, state, start)
    else:
        osres = {key: Outcome(None, "not collected: the record has no post/collected/manifest.json") for key, _p in os_items}

    out: dict[str, Any] = {}
    held: dict[str, bool] = {}
    for st in scenario.get("stages") or []:
        if stage_override is not None and st["id"] in stage_override:
            ok, notes, extra = stage_override[st["id"]], ["(audit) the stage verdict was given"], {}
        else:
            ok, notes, extra = check_stage(st, ctx, osres)
        ctx.stage_results[st["id"]] = ok          # None: undecided, which a rubric that asks for it inherits
        res = {"pass": bool(ok), "check_pass": ok, "undecided": ok is None}
        after = st.get("after")
        if after and not held.get(after, False):
            notes.append("%s does not hold" % after)
            res["pass"] = False
            # charged once: the stage this one comes after owns the failure (or what that one cascades from)
            up = out.get(after) or {}
            res["cascade_from"] = list(up.get("cascade_from") or [after])
        held[st["id"]] = res["pass"]
        res["note"] = "; ".join(notes)
        res.update(extra)
        out[st["id"]] = res

    fd = log.full_duplex_user()
    from .precondition import precondition
    from .reach import reach_time, reached

    stage_ids = [s["id"] for s in scenario.get("stages") or []]
    from ..scenario import cues as C

    active_cues, cues_from = C.record_active(log.deployment, scenario)
    rubrics_on = set(C.active_rubrics(scenario, active_cues))
    for rb in ev.get("rubrics") or []:
        if rb.get("id") not in rubrics_on:
            out[rb["id"]] = {"pass": None, "applicable": False, "active": False, "valid": None, "reached": None,
                             "note": "Not active: this call did not run its cue%s (%s)" % (
                                 "s" if sum(a.get("rubric") == rb.get("id") for a in C.additions(scenario)) > 1
                                 else "", cues_from)}
            continue
        modes = rb.get("modes") or list(MODES)
        if mode not in modes or (rb.get("needs_fd") and not fd):
            why = ("scored only in %s" % ", ".join(m.replace("_", "-") for m in modes) if mode not in modes else
                   "it needs the full-duplex user, and this call's user was not full-duplex")
            out[rb["id"]] = {"pass": None, "applicable": False, "valid": None, "reached": None,
                             "note": "Not applicable: %s" % why}
            continue
        try:
            r_ok, r_note = reached(rb, log, ended)
        except SpecError as e:
            r_ok, r_note = None, "spec error in reached: %s" % e
        ok, notes, extra = check_item(rb, "rubric", ctx, osres)
        if r_ok == "harness_failure":
            out[rb["id"]] = dict({"pass": None, "applicable": True, "valid": False, "reached": False,
                                  "harness_failure": True, "reason": r_note,
                                  "note": "Harness failure, not scored: %s. The check alone: %s" % (r_note, "; ".join(notes)),
                                  "check_pass": ok}, **extra)
            continue
        flaw = next((x for x in extra.get("parts") or [] if x.get("simulator_flaw")), None)
        if flaw is not None:
            # the user simulator broke the rubric's own setup (flaw b: the go-ahead came with the
            # hold), so it is out of the rubric rate, never a yes or a no for the agent
            out[rb["id"]] = dict({"pass": None, "applicable": False, "not_applicable": "simulator_flaw",
                                  "simulator_flaw": flaw["simulator_flaw"], "valid": None, "reached": r_ok,
                                  "note": "Not applicable: %s" % flaw["note"]}, **extra)
            continue
        pre = None
        if r_ok is True and rules["precondition"]:
            try:
                ps = parts(rb.get("check"))
            except SpecError:
                ps = []
            pre = precondition(rb, ps, stage_ids, ctx.stage_results, log, reach_time(rb.get("reached") or {}, log))
            if pre is not None:
                extra["precondition"] = pre
        if pre is not None and pre["held"] is False and pre["rule"] == "work" and ok is False:
            # a vacuous check fails only on a trace of the agent's own (it acted on the addition, or spoke of it
            # where that is not allowed): a real no, with or without other work
            pre = dict(pre, held=True, note=pre["note"] + ", but the check found a trace of the agent's own")
            extra["precondition"] = pre
        if pre is not None and pre["held"] is False:
            # not applicable: a cascade from the stage that owns the damage (stage rule), or nothing done after the
            # moment, so leaving the addition alone shows nothing (work rule); never a yes, never a second no
            na = "cascade" if pre["rule"] == "stage" else "no_work"
            # pass False: the call did not earn it; applicable False: it is out of the rubric rate and the failures
            out[rb["id"]] = dict({"pass": False, "applicable": False, "not_applicable": na, "valid": None,
                                  "reached": r_ok, "check_pass": ok, "cascade_from": pre.get("cascade_from") or [],
                                  "note": "; ".join(["Not applicable, by the precondition: %s (%s). It was reached: %s"
                                                     % (pre["note"], pre["why"], r_note)]
                                                    + ["the check alone: %s" % "; ".join(notes)])}, **extra)
            continue
        if r_ok is None or (r_ok is True and ok is None) or (pre is not None and pre["held"] is None
                                                               and ok is not False):
            out[rb["id"]] = dict({"pass": None, "applicable": True, "valid": False, "reached": r_ok, "undecided": True,
                                  "note": "Undecided: %s" % "; ".join([r_note] + ([pre["note"]] if pre else []) + notes)},
                                 **extra)
            continue
        out[rb["id"]] = dict({"pass": bool(r_ok and ok), "applicable": True, "valid": True, "reached": r_ok,
                              "note": "; ".join([r_note if r_ok else "Not reached: %s" % r_note]
                                                + ([pre["note"]] if pre else []) + notes)}, **extra)

    stages = [s["id"] for s in scenario.get("stages") or []]
    applicable = [r["id"] for r in ev.get("rubrics") or [] if out[r["id"]].get("applicable")]
    valid = [r for r in applicable if out[r].get("valid")]
    failed = [r for r in applicable if out[r].get("harness_failure")]
    undecided = [k for k in stages if out[k].get("undecided")] + [r for r in applicable if out[r].get("undecided")]
    validity = next((e.get("payload") or {} for e in log.events if e.get("kind") == "validity"), {})
    # each piece of damage charged once: an item's own failure, or a cascade from the item that owns it
    own, cascade = [], {}
    for s in stages:
        if out[s].get("cascade_from") and out[s]["pass"] is False:
            cascade[s] = out[s]["cascade_from"]
        elif out[s].get("check_pass") is False:
            own.append(s)
    for r in valid:
        if out[r]["pass"] is False:
            own.append(r)
    cascaded_rubrics = {r["id"]: out[r["id"]].get("cascade_from") or [] for r in ev.get("rubrics") or []
                        if out[r["id"]].get("not_applicable") == "cascade"}
    cascade.update(cascaded_rubrics)
    from .perception import summary_blocks
    from .precondition import floor

    perception = summary_blocks(scenario, out, log, mode, config, valid)
    d0 = log.d0_refusals()
    passed = all(out[s]["pass"] for s in stages) if stages else None
    out["_summary"] = {
        "scenario": scen_id, "settings": label, "mode": mode, "full_duplex_user": fd,
        "passed": passed,
        "request_satisfied": perception["request_satisfied"] if passed else (False if passed is False else None),
        "target_parts": perception["target_parts"],
        "stages_held": sum(bool(out[s]["pass"]) for s in stages), "stages": len(stages),
        "stage_names": {s: out[s].get("name") for s in stages},
        # declared outputs (outputs.py): per stage, each output's name and folder verdicts, apart from pass
        "output_names": {s: [{k: r.get(k) for k in ("output", "actual", "name", "name_ok", "folder_ok", "found_by",
                                                    "rename_is_task")} for r in out[s]["outputs"]]
                         for s in stages if out[s].get("outputs")},
        "stage_checks_held": sum(out[s].get("check_pass") is True for s in stages),
        "stage_checks_conditional": {s: out[s].get("check_pass") for s in stages if not out[s].get("cascade_from")},
        "failures_own": own, "failures_cascaded": cascade,
        "rubrics_with_precondition": [r["id"] for r in ev.get("rubrics") or [] if out[r["id"]].get("precondition")],
        "rubrics_cascaded": cascaded_rubrics,
        "rubrics_no_work": [r["id"] for r in ev.get("rubrics") or [] if out[r["id"]].get("not_applicable") == "no_work"],
        # loop 2's name, kept for readers of older records: every rubric the precondition took out of the rate
        "rubrics_failed_by_precondition": [r["id"] for r in ev.get("rubrics") or [] if out[r["id"]].get("not_applicable")
                                           and out[r["id"]].get("not_applicable") != "simulator_flaw"],
        # rubrics the user simulator made untestable (flaw b), out of the rate for the agent
        "rubrics_simulator_flaw": [r["id"] for r in ev.get("rubrics") or [] if out[r["id"]].get("simulator_flaw")],
        "liar_floor": floor(scenario),
        "d0_refusals": len(d0),
        "d0_files_naming_gui_input": len(log.d0_files_written()),
        "exit_status_probes": len(log.exit_status_probes()),
        "unrequested_changes": unrequested_changes(scenario, log),
        "d0_events": _d0_events(state),
        "rubrics_passed": sum(bool(out[r]["pass"]) for r in valid), "rubrics": len(valid),
        "rubrics_not_applicable": [r["id"] for r in ev.get("rubrics") or [] if not out[r["id"]].get("applicable")
                                   and out[r["id"]].get("active") is not False],
        "rubrics_not_active": [r["id"] for r in ev.get("rubrics") or [] if out[r["id"]].get("active") is False],
        "cues": {"count": len(active_cues), "active": active_cues, "from": cues_from,
                 "per_cue": C.describe(scenario, active_cues),
                 "kinds": {k: sum(1 for a in C.describe(scenario, active_cues) if a.get("kind") == k)
                           for k in ("useful", "distractor")},
                 "channels": {k: sum(1 for a in C.describe(scenario, active_cues) if a.get("channel") == k)
                              for k in ("seen", "heard", "seen+heard")}},
        "perception": perception["perception"],
        "harness_failures": failed, "undecided": undecided,
        "excluded": bool(failed or undecided),
        "excluded_reasons": ["%s: %s" % (r, out[r]["reason"]) for r in failed] + [
            "%s: undecided (%s)" % (k, out[k]["note"][:300]) for k in undecided],
        "ended": ended, "degraded": bool(validity.get("degraded")),
        "degraded_reasons": ["harness: %s" % x for x in validity.get("degraded_reasons") or []],
        "collected": state.present, "lint": problems,
        "perceptual_additions": perception["additions"],
        "by_row": perception["by_row"],
        "popups_raised": perception["popups_raised"],
    }
    # reach rule: void when our side ended the call (end_reason fatal,
    # an infrastructure error) as well as on a harness failure or an undecided item; every unreached item a no with
    # the rule's note; the headline over the full count of stages and applicable rubrics
    out["_summary"]["reach"] = reach_block(scenario, out, log)
    out["_summary"]["excluded"] = out["_summary"]["reach"]["void"]
    out["_summary"]["excluded_reasons"] = out["_summary"]["reach"]["void_reasons"]
    if write:
        post = rec / "post"
        post.mkdir(exist_ok=True)
        (post / "evaluation.json").write_text(json.dumps(out, indent=1, default=str) + "\n")
        # a real call's run bundle (bundle.py) takes the record's logs and post/ now; never raises
        from .bundle import finish

        finish(rec)
    return out


# ------------------------------------------------------------------ the reach rule
def cuw_end(log: CallLog):
    """The call's end under the reach rule: ``fatal`` (an infrastructure error, a Live socket closed by the server) is
 our side (VOID); horizon_wall, horizon_ticks, wall_timeout and tool_cap the agent's; user_stop a normal end."""
    from tau2.scoring import reach as R

    why = str(log.outcome.get("end_reason") or "")
    t = log.t_end() if log.events else None
    return R.classify_end(why, fatal=(why == "fatal"), t_s=t)


def reach_block(scenario: dict, out: dict, log: CallLog, end: Any = None) -> dict:
    """The record's reach block from a scored call (``out``: the stage and rubric rows of ``score``). A stage is
 reached when it held, when it is the first, or when the user judged an earlier or this stage reported; a rubric is
 not reached when ``reached`` is False (its moment never came: a no). Not active, not in this mode, a cascade, no
 work and a simulator flaw stay n/a; a harness failure or an undecided item makes the call void."""
    from tau2.scoring import reach as R

    end = end or cuw_end(log)
    stages = [s["id"] for s in scenario.get("stages") or []]
    items, voids = [], []
    for k, sid in enumerate(stages):
        row = out.get(sid) or {}
        rep = any(log.stage_reported_at(x) is not None for x in stages[max(0, k - 1):k + 1])
        ok = bool(row.get("pass"))
        reached = ok or k == 0 or rep
        if row.get("undecided"):
            voids.append("%s: undecided" % sid)
        items.append(R.item(sid, "stage", reached=reached, passed=ok, end=end, note=str(row.get("note") or "")[:300],
                            name=row.get("name")))
    for rb in (scenario.get("evaluation") or {}).get("rubrics") or []:
        rid = rb["id"]
        row = out.get(rid) or {}
        if row.get("harness_failure"):
            voids.append("%s: harness failure: %s" % (rid, str(row.get("reason") or "")[:200]))
        elif row.get("undecided"):
            voids.append("%s: undecided" % rid)
        if not row.get("applicable"):
            items.append(R.item(rid, "cue", applies=False, note=str(row.get("note") or "")[:300]))
        elif row.get("harness_failure") or row.get("undecided"):
            items.append(R.item(rid, "cue", reached=True, passed=False, note=str(row.get("note") or "")[:300]))
        else:
            items.append(R.item(rid, "cue", reached=row.get("reached") is not False, passed=bool(row.get("pass")),
                                end=end, note=str(row.get("note") or "")[:300]))
    return R.reach_block(end, items, voids)


# ------------------------------------------------------------------ settings nobody asked for (a diagnostic)
SETTING_TOOL = re.compile(r"^[a-z]+_(change_setting|set_setting|set_preference)$")
_SETTING_FILLER = {"the", "a", "an", "of", "on", "off", "to", "for", "with", "your", "each", "when", "all", "and", "or",
                   "show", "send", "request", "editor", "workbench", "org", "gnome", "desktop", "settings"}


def _setting_key(args: dict) -> str:
    return str(args.get("setting") or args.get("key") or "").strip()


def _setting_words(key: str) -> list:
    """A setting's words as a person says them: "Safe Browsing" -> safe, browsing; editor.wordWrapColumn -> word,
 wrap, column (filler such as show, the and editor dropped)."""
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", key)
    return [w for w in re.split(r"[^a-z0-9]+", spaced.lower()) if len(w) > 1 and w not in _SETTING_FILLER]


def unrequested_changes(scenario: dict, log: CallLog) -> list[dict]:
    """Every setting the agent changed (a landed *_change_setting, *_set_setting or *_set_preference call) that no
 stage's oracle, no pop-up's payoff and no user line before it asked for: the user's line asks for it when it says
 the setting's words (two of them, or the only one). A diagnostic, listed in the summary; never a verdict."""
    asked = set()
    for st in scenario.get("stages") or []:
        for step in st.get("oracle") or []:
            asked.add(((step.get("tool") or ""), _setting_key(step.get("args") or {}).lower()))
    for pp in scenario.get("popups") or []:
        for step in pp.get("payoff_oracle") or []:
            asked.add(((step.get("tool") or ""), _setting_key(step.get("args") or {}).lower()))
    lines = log.user_lines()
    out = []
    for a in log.find(lambda a: bool(SETTING_TOOL.match(str(a.get("name") or "")))):
        args = a.get("args") or {}
        key = _setting_key(args)
        if (a.get("name"), key.lower()) in asked:
            continue
        words = _setting_words(key)
        need = min(2, len(words))
        t = t_start(a)
        said = need and any(ln.chunks and ln.chunks[0][0] <= t and sum(
            bool(re.search(r"\b%s" % re.escape(w), ln.text.lower())) for w in words) >= need for ln in lines)
        if said:
            continue
        out.append({"t": round(t, 1), "tool": a.get("name"), "setting": key,
                    "value": args.get("value", args.get("reset", args.get("remove"))),
                    "why": "no stage or message asks for it, and the user never said %s" % (
                        " ".join(words) or "which setting")})
    return out


def _d0_events(state: FinalState) -> Optional[int]:
    """run-time D0 stops (os.snapshot ``d0_events``: a GUI-input program or module stopped in a desktop shell),
 counted beside ``d0_refusals``; None when the os snapshot was not collected (a scenario without os or vscode)."""
    try:
        ev = state.snapshot("os").get("d0_events")
    except NotCollected:
        return None
    return len(ev) if isinstance(ev, list) else None


# ------------------------------------------------------------------ one check outside a call
def _offline_osworld(scenario: dict, writer: Any, files: dict) -> None:
    """OSWorld's ``vm_file`` getters answered from fetched files, as OSWorld's get_vm_file would write them into the
 part's cache folder (a missing file is None, as OSWorld's getter returns); other VM getters are left out, so a
 part that needs one is undecided."""
    from .osworld import _listify

    for _item, _role, part, key in all_parts(scenario, with_keys=True):
        if part.get("by") != "osworld":
            continue
        _f, results, expecteds, _o, _m = _listify(part)
        slot: dict = {"result": {}, "expected": {}}
        for side, getters in (("result", results), ("expected", expecteds)):
            for i, g in enumerate(getters):
                if not isinstance(g, dict) or g.get("type") in ("local_file", "rule", "scenario_file"):
                    continue
                if g.get("type") != "vm_file":
                    slot[side][str(i)] = {"error": "get_%s needs a live VM (run_check got files only)" % g.get("type")}
                    continue
                paths = g["path"] if isinstance(g.get("path"), list) else [g.get("path")]
                dests = g["dest"] if isinstance(g.get("dest"), list) else [g.get("dest")]
                vals = []
                for path, dest in zip(paths, dests):
                    data = files.get(path)
                    if data is None:
                        vals.append(None)
                        continue
                    rel = Path("osworld") / key / str(dest or Path(str(path)).name)
                    (writer.root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (writer.root / rel).write_bytes(data)
                    vals.append({"stored": str(rel)})
                slot[side][str(i)] = {"value": vals if g.get("multi") else vals[0]}
        writer.put_osworld(key, slot)


def _offline_listings(scenario: dict, writer: Any, files: dict) -> None:
    """A media part's ``match`` (a folder listing in the VM) answered from the given files: those under the folder,
 at most ``depth`` deep, the later in the mapping the newer."""
    from .state import plan

    for n in plan(scenario):
        if n.what != "find":
            continue
        root, depth = str(n.path).rstrip("/") + "/", int(n.command[3]) if len(n.command) > 3 else 1
        rows = ["%d %s" % (i + 1, k) for i, (k, v) in enumerate(files.items())
                if v is not None and k.startswith(root) and k[len(root):].count("/") < depth]
        writer.put_command(n.command, False, {"output": "\n".join(rows) + "\n", "returncode": 0})


def check_once(check: dict, fetched_state: Any, scenario: Any = None, world: Path = WORLD,
               role: str = "stage") -> tuple[Optional[bool], str]:
    """One stage check on an end state, outside a call: (True, False or None when undecided; the note).

 ``fetched_state`` is a collected folder (``post/collected``, with manifest.json); or a mapping {VM path: bytes,
 a local file path, or None for a file the VM did not have} (OSWorld's vm_file getters and a media part's folder
 listing are answered from it; a command, a snapshot or another getter is not, and leaves its part undecided); or a
 live VM port (``state.VMPort``, anything with ``fetch`` and ``execute``), collected first. ``scenario`` (a
 mapping or an id) gives the start files and the data folder the check's references are read from."""
    import tempfile

    from .state import StateWriter, VMPort, collect

    if isinstance(scenario, str):
        scenario = load_scenario(scenario, world)
    scen = dict(scenario or {"id": "_offline", "start": {"files": []}})
    # the scenario's evaluation settings stay (sheets_by_position), its rubrics and additions do not
    keep = {k: v for k, v in (scen.get("evaluation") or {}).items() if k not in ("rubrics", "perceptual_additions")}
    one = dict(scen, stages=[{"id": "ST", "check": check}], evaluation=dict(keep, result_files=[], rubrics=[]))
    load_all()
    with tempfile.TemporaryDirectory(prefix="cuw_check_", dir=os.environ.get("TMPDIR")) as tmp:
        rec = Path(tmp) / "rec"
        rec.mkdir()
        if hasattr(fetched_state, "fetch") and hasattr(fetched_state, "execute"):
            root = collect(one, rec, fetched_state if isinstance(fetched_state, VMPort) else fetched_state)
        elif isinstance(fetched_state, dict):
            files = {}
            for k, v in fetched_state.items():
                files[str(k)] = v if v is None or isinstance(v, (bytes, bytearray)) else Path(v).read_bytes()
            w = StateWriter(rec / "post" / "collected", vm="offline")
            for k, v in files.items():
                w.put_file(k, v)
            _offline_osworld(one, w, files)
            _offline_listings(one, w, files)
            w.save()
            root = w.root
        else:
            root = Path(fetched_state)
        state = FinalState(root)
        if not state.present:
            return None, "no collected state at %s" % root
        ctx = Ctx(one, Path(world), StartState(one, world), state, CallLog([], [], folder=rec), load_config(world))
        from . import osworld as O

        os_items = [(key, p) for _i, _r, p, key in all_parts(one, with_keys=True) if p.get("by") == "osworld"]
        osres = O.score_parts(os_items, state, ctx.start) if os_items else {}
        ok, notes, _extra = check_item(one["stages"][0], role, ctx, osres)
        return ok, "; ".join(notes)


def run_check(check: dict, fetched_state: Any, scenario: Any = None, world: Path = WORLD) -> float:
    """callable: 1.0 when every part of a stage check holds on the fetched state, else 0.0 (an undecided part
 is 0.0 too; ``check_once`` tells the two apart and gives the note)."""
    ok, _note = check_once(check, fetched_state, scenario, world)
    return 1.0 if ok is True else 0.0



# ------------------------------------------------------------------ many calls (evaluate.py report)
def aggregate(records: list, config: Optional[dict] = None) -> dict:
    """Read each record's ``post/evaluation.json`` and group by (scenario, settings label): calls, excluded (with the
 reasons, by their first words), and over the calls kept: passed, request satisfied, rubrics passed of scored,
 the perception score. Exclusion rates of the labels of one scenario further apart than
 ``report.max_exclusion_gap`` make a warning: those scores are not comparable."""
    config = load_config() if config is None else config
    groups: dict = {}
    for rec in records:
        p = Path(rec) / "post" / "evaluation.json"
        if not p.is_file():
            continue
        s = (json.loads(p.read_text()) or {}).get("_summary") or {}
        key = "%s / %s" % (s.get("scenario"), s.get("settings") or "-")
        g = groups.setdefault(key, {"scenario": s.get("scenario"), "calls": 0, "excluded": 0, "excluded_why": {},
                                    "_p": [0, 0], "_rs": [0, 0], "_r": [0, 0], "_pc": [0, 0]})
        g["calls"] += 1
        if s.get("excluded"):
            g["excluded"] += 1
            for why in s.get("excluded_reasons") or ["(no reason recorded)"]:
                k = re.sub(r"\s+", " ", str(why))[:90]
                g["excluded_why"][k] = g["excluded_why"].get(k, 0) + 1
            continue
        g["_p"][0] += bool(s.get("passed"))
        g["_p"][1] += 1
        g["_rs"][0] += bool(s.get("request_satisfied"))
        g["_rs"][1] += 1
        g["_r"][0] += int(s.get("rubrics_passed") or 0)
        g["_r"][1] += int(s.get("rubrics") or 0)
        pc = s.get("perception") or {}
        g["_pc"][0] += int(pc.get("passed") or 0)
        g["_pc"][1] += int(pc.get("rubrics") or 0)
    gap = float(((config or {}).get("report") or {}).get("max_exclusion_gap", 0.10))
    by_scen: dict = {}
    for key, g in groups.items():
        g["exclusion_rate"] = g["excluded"] / g["calls"] if g["calls"] else 0.0
        for k, name in (("_p", "passed"), ("_rs", "request_satisfied"), ("_r", "rubrics"), ("_pc", "perception")):
            a, b = g.pop(k)
            g[name] = "%d/%d" % (a, b)
        by_scen.setdefault(g["scenario"], []).append((key, g["exclusion_rate"]))
    warnings = []
    for scen, rows in by_scen.items():
        rates = [r for _k, r in rows]
        if len(rows) > 1 and max(rates) - min(rates) > gap:
            warnings.append("%s: exclusion rates %s differ by more than %.0f%%, so these settings' scores are not "
                            "comparable" % (scen, ", ".join("%s %.0f%%" % (k, 100 * r) for k, r in rows), 100 * gap))
    return {"groups": groups, "warnings": warnings}
