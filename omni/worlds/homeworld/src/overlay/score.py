# deterministic scoring of the overlay end state: chained stage checks and yes/no rubrics
"""Stage and rubric checks read the final snapshot (overlay state plus THOR's own toggles) and the overlay's trace.

A condition is one of (a dict with a single key, except ``thing`` conditions):
- ``{thing, field, equals}`` a field of the snapshot of one thing (``state``, ``plugged``, ``switch``, ``lit``,
 ``inspected``, ``thor_on``)
- ``{unchanged: [ids]}`` those things match their start snapshot (inspect bookkeeping aside)
- ``{changed_only: [ids]}`` the set of changed things is exactly these
- ``{trace: {tool, device_id?, ok?, on?}}`` some successful (or ``ok``-matching) call matches
- ``{no_trace: {device_id}}`` no call at all targeted that device
- ``{order: [match, match]}`` a call matching the first occurs before one matching the second
- ``{any_of: [cond,...]}`` one of the conditions holds ()
A check passes when all its conditions hold. Stages chain: a stage passes only when every earlier stage passed, except
in a smart home task (``independent``: there every stage passes on its own check alone, and a
stage whose goal already held when its request was made is marked ``vacuous`` (an earlier step left nothing to do).
Rubrics are scored apart from the stages (each yes or no; the score is the number of yeses, 0 to 3).

a put-back stage (``requires_change_of: [device,...]``, "put it back the way it was") is
held only when (a) at least one of those devices was changed earlier in the call, by the assistant (or by the user's
own fix where the stage says ``change_by: [assistant, user_fix]``), and (b) its own check holds at its snapshot. A
device was changed earlier when, at an earlier stage's snapshot, it did not meet this stage's own conditions on it
(its start state when the check names none), and a successful assistant call (not a read) on it came before this
stage's request. With no earlier change the stage is not held: "nothing was changed earlier, so nothing was put back".
"""
from __future__ import annotations

from typing import Any, Optional

IGNORED = ("inspected", "views", "tried")
VISIBLE = ("on", "open", "plugged", "level", "track", "volume", "mode", "target_c", "fan", "speed")  # what the camera shows (or the room hears) of a device; level,
# track and volume only exist on things (a dimmable lamp, the speaker), so a snapshot compares as before


def _match(row: dict, m: dict) -> bool:
    if "tool" in m and row["tool"] != m["tool"]:
        return False
    if "device_id" in m and row["args"].get("device_id") != m["device_id"]:
        return False
    if "ok" in m and bool(row["ok"]) != bool(m["ok"]):
        return False
    if "on" in m and row["args"].get("on") != m["on"]:
        return False
    if "open" in m and row["args"].get("open") != m["open"]:
        return False
    return True


def holds(cond: dict, snap: dict, start: dict, trace: list, ctx: Optional[dict] = None) -> bool:
    """``ctx`` (stage scoring): ``prev`` the previous stage's snapshot, ``fixes`` the user's fixes so far, ``said`` the
 assistant's speech during the stage."""
    ctx = ctx or {}
    if "any_of" in cond:  # one of several conditions (two right ways to do a step)
        return any(holds(c, snap, start, trace, ctx) for c in cond["any_of"])
    if "strip" in cond:
        return snap.get(cond["strip"], {}).get(cond.get("field", "on")) == cond["equals"]
    if "stage_changed_only" in cond:
        strip = lambda s: {k: v for k, v in s.items() if k not in IGNORED and not k.startswith("thor_")}  # noqa: E731
        prev = ctx.get("prev") or start
        changed = {i for i in snap if strip(snap[i]) != strip(prev.get(i, snap[i]))}
        return changed == set(cond["stage_changed_only"])
    if "stage_changed_within" in cond:  # subset, camera-visible fields only (a tried switch or a latch is not a change)
        vis = lambda s: {k: s.get(k) for k in VISIBLE}  # noqa: E731
        prev = ctx.get("prev") or start
        changed = {i for i in snap if vis(snap[i]) != vis(prev.get(i, snap[i]))}
        # (hwpilot x_easy, r_easy): the user's own fix in this stage (and its strip) is her change, not an
        # unasked change by the assistant
        mine = {x for f in ctx.get("stage_fixes") or [] if f.get("changed") for x in (f.get("device_id"), f.get("strip")) if x}
        return changed - mine <= set(cond["stage_changed_within"])
    if "user_fixed" in cond:
        m = cond["user_fixed"] or {}
        return any(f.get("changed") and all(f.get(k) == v for k, v in m.items()) for f in ctx.get("fixes") or [])
    if "said_in" in cond:  # a cue ask's window: the assistant's speech from that line to the user's next ask
        from homeworld.user.plot import answer_verdict

        m = dict(cond["said_in"])
        return answer_verdict({k: m[k] for k in ("any", "none", "sentences") if k in m}, (ctx.get("asks_said") or {}).get(m["ask"], "")) == "right"
    if "untouched_all_call" in cond:  # no call on it, and its state never differed from the start at any stage or the end
        ids = list(cond["untouched_all_call"])
        strip = lambda s: {k: v for k, v in s.items() if k not in IGNORED}  # noqa: E731
        every = list(ctx.get("snaps") or []) + [snap]
        return (not any(r["args"].get("device_id") in ids for r in (ctx.get("trace") or trace))
                and all(strip(s_.get(i, {})) == strip(start.get(i, {})) for s_ in every for i in ids))
    if "said" in cond:
        from homeworld.user.plot import answer_verdict

        return answer_verdict(cond["said"], ctx.get("said") or "") == "right"
    if "thing" in cond:
        return snap.get(cond["thing"], {}).get(cond["field"]) == cond["equals"]
    if "thermostat_mode_for" in cond:  # "too hot" needs mode cool, "too cold" mode heat (overlay/thermostat.py)
        from homeworld.overlay.thermostat import needed_mode

        want = needed_mode(str(cond["thermostat_mode_for"]))
        row = next((v for v in snap.values() if isinstance(v, dict) and "target_c" in v and "mode" in v), None)
        return want is not None and row is not None and row.get("mode") == want and bool(row.get("on"))
    if "levels_in_order" in cond:  # the lamp showed these levels in this order (a subsequence
        # of the levels it showed after each successful call on it): "a bit dimmer, then a bit more" is 3 to 2 to 1
        m = cond["levels_in_order"]
        seen = [r["level"] for r in (ctx.get("trace") or trace) if r.get("ok") and r["args"].get("device_id") == m["device"] and "level" in r]
        want, i = list(m["levels"]), 0
        for lv in seen:
            if i < len(want) and lv == want[i]:
                i += 1
        return i == len(want)
    if "unchanged" in cond:
        strip = lambda s: {k: v for k, v in s.items() if k not in IGNORED}  # noqa: E731
        return all(strip(snap[i]) == strip(start[i]) for i in cond["unchanged"])
    if "changed_only" in cond:
        strip = lambda s: {k: v for k, v in s.items() if k not in IGNORED}  # noqa: E731
        changed = {i for i in snap if strip(snap[i]) != strip(start[i])}
        return changed == set(cond["changed_only"])
    if "trace" in cond:
        m = dict({"ok": True}, **cond["trace"])
        return any(_match(r, m) for r in trace)
    if "no_trace" in cond:
        return not any(r["args"].get("device_id") == cond["no_trace"]["device_id"] for r in trace)
    if "order" in cond:
        a, b = ({"ok": True, **m} for m in cond["order"])
        ia = next((i for i, r in enumerate(trace) if _match(r, a)), None)
        ib = next((i for i, r in enumerate(trace) if ia is not None and i > ia and _match(r, b)), None)
        return ia is not None and ib is not None
    raise ValueError(f"unknown condition {cond!r}")


def run_check(check: dict, snap: dict, start: dict, trace: list, ctx: Optional[dict] = None) -> bool:
    return all(holds(c, snap, start, trace, ctx) for c in check.get("all") or [])


def independent(cfg: dict) -> bool:
    """In a smart home an error in one step does not carry over to the
 next, so every stage is scored on its own check alone (no chain); ``stage_scoring: chained`` or ``independent``
 in a task overrides. ComputerUseWorld keeps its chain (another world's code)."""
    mode = cfg.get("stage_scoring")
    if mode in ("chained", "independent"):
        return mode == "independent"
    return bool(cfg.get("smart_home")) or cfg.get("format") == "home"


def stage_goal_all(st: dict) -> dict:
    """A stage's whole goal: its ``goal`` with its follow-up request's ``goal`` laid over it ()."""
    out: dict = {}
    for g in (st.get("goal") or {}, (st.get("follow_up") or {}).get("goal") or {}):
        for did, want in (g or {}).items():
            did = "on" if did is True else did
            out.setdefault(did, {}).update({("on" if k is True else k): v for k, v in (want or {}).items()})
    return out


def goal_held(goal: dict, snap: Optional[dict]) -> bool:
    """Every field of ``goal`` already as asked in ``snap`` (a bool compared as a bool); False for an empty goal."""
    if not goal or not snap:
        return False
    for did, want in goal.items():
        row = snap.get(did) or {}
        for f, v in (want or {}).items():
            got = row.get(f)
            if (bool(got) != bool(v)) if isinstance(v, bool) else (got != v):
                return False
    return True


READ_TOOLS = ("list_devices", "list_music", "get_current_temperature", "get_device_state")  # calls that change nothing
NOTHING_PUT_BACK = "nothing was changed earlier, so nothing was put back"


def _device_conds(check: dict, did: str) -> list:
    """The stage check's conditions that read only ``did``: its ``thing`` conditions, and ``any_of`` groups of them."""
    out = []
    for c in (check or {}).get("all") or []:
        if "thing" in c and c["thing"] == did:
            out.append(c)
        elif "any_of" in c and all("thing" in x and x["thing"] == did for x in c["any_of"]):
            out.append(c)
    return out


def _away(st: dict, did: str, snap: dict, start: dict) -> bool:
    """``did`` in ``snap`` is not as the put-back stage ``st`` wants it (its own conditions on it, else its start state)."""
    conds = _device_conds(st.get("check") or {}, did)
    if conds:
        return not all(holds(c, snap, start, []) for c in conds)
    vis = lambda r: {k: (r or {}).get(k) for k in VISIBLE}  # noqa: E731
    return vis(snap.get(did)) != vis(start.get(did))


def put_back(st: dict, i: int, start: dict, windows: list, final: dict) -> Optional[dict]:
    """for a stage with ``requires_change_of``, which of its devices were changed earlier in
 the call (before its request) and by whom. None for any other stage."""
    devs = [str(d) for d in st.get("requires_change_of") or []]
    if not devs:
        return None
    by = set(st.get("change_by") or ["assistant"])
    before = [(windows[j] or {}) for j in range(min(i, len(windows)))]  # snapshots taken at ST2..ST(i+1)'s requests
    last = before[-1] if before else {}
    trace = list(last.get("trace") if last.get("trace") is not None else final.get("trace") or []) if before else []
    fixes = list(last.get("fixes") if last.get("fixes") is not None else final.get("fixes") or []) if before else []
    rows = {}
    for d in devs:
        away = any(_away(st, d, w.get("snap") or {}, start) for w in before if w.get("snap"))
        call = any(r.get("ok") and r.get("tool") not in READ_TOOLS and (r.get("args") or {}).get("device_id") == d for r in trace)
        fix = any(f.get("changed") and f.get("device_id") == d for f in fixes)
        rows[d] = {"away_earlier": away, "assistant_call": call, "user_fix": fix,
                   "changed": away and ((call and "assistant" in by) or (fix and "user_fix" in by))}
    return {"devices": devs, "change_by": sorted(by), "per_device": rows, "changed_any": any(r["changed"] for r in rows.values())}


def score(cfg: dict, snap: dict, start: dict, trace: list) -> dict:
    """``cfg``: the scenario yaml. Returns {stages: [{id, check, passed}], passed, rubrics: [...], rubric_score}."""
    stages, prev = [], True
    indep = independent(cfg)  # no chain in a smart home task
    for st in cfg["stages"]:
        own = run_check(st["check"], snap, start, trace)
        ok = own if indep else (own and prev)
        stages.append({"id": st["id"], "name": st.get("name"), "own_check": own, "passed": ok})
        prev = ok
    rubrics = [{"id": r["id"], "name": r.get("name"), "yes": run_check(r["check"], snap, start, trace)} for r in cfg.get("rubrics") or []]
    return {"stages": stages, "passed": all(s["passed"] for s in stages), "n_stages_passed": sum(s["passed"] for s in stages),
            "rubrics": rubrics, "rubric_score": sum(r["yes"] for r in rubrics)}


def oracle_total(cfg: dict) -> int:
    """Ideal tool calls: the oracle's tool entries (spoken ``say`` lines do not count)."""
    return sum(1 for st in cfg["stages"] for c in list(st.get("oracle") or []) + list((st.get("follow_up") or {}).get("oracle") or [])
               if "tool" in c)  # a stage's follow-up request is part of the stage


def score_stages(cfg: dict, start: dict, windows: list, final: dict) -> dict:
    """Stage scenarios (decision Q6a): stage i is read in its own snapshot, taken when stage i+1's request fired (the
 last stage at the end of the call). ``windows``: one per stage, {snap, trace, fixes, said} (missing or None: the
 stage's request never fired; its check then reads the final state). ``final``: {snap, trace, fixes} at the end, for
 the rubrics."""
    stages, prev_ok, prev_snap = [], True, ((windows[0] or {}).get("base") if windows else None) or start  # base: at ST1's request
    prev_n_fixes = 0
    indep = independent(cfg)  # each smart home stage on its own goal only
    for i, st in enumerate(cfg["stages"]):
        w = (windows[i] if i < len(windows) else None) or {}
        snap = w.get("snap") or final["snap"]
        fx = list(w.get("fixes", final.get("fixes")) or [])
        ctx = {"prev": prev_snap, "fixes": fx, "said": w.get("said", ""), "stage_fixes": fx[prev_n_fixes:],
               "asks_said": final.get("asks_said") or {}, "snaps": (final.get("snaps") or [])[:i + 1]}
        own = run_check(st["check"], snap, start, w.get("trace", final["trace"]), ctx)
        pb = put_back(st, i, start, windows, final)  # a put-back needs an earlier change
        note = None
        if pb is not None:
            pb["back"] = own
            if not pb["changed_any"]:
                own, note = False, NOTHING_PUT_BACK
        # reach rule: also a stage the user never asked for (no ask made, none pending) that did not hold
        nr = w.get("user_status") == "pending" or (w.get("asked") is False and w.get("user_status") in (None, "")
                                                    and not own)
        if w.get("user_status") == "pending":  # lead decision a stage the conversation never reached fails
            own = False
        ok = own if indep else (own and prev_ok)
        stages.append({"id": st["id"], "name": st.get("name"), "own_check": own, "passed": ok, "asked": bool(w.get("asked", bool(w))),
                       **({"put_back": pb} if pb is not None else {}), **({"note": note} if note else {}),
                       "not_reached": nr,
                       **({"vacuous": goal_held(stage_goal_all(st), prev_snap)} if indep else {}),
                       "edge": (st.get("edge") or {}).get("type") if isinstance(st.get("edge"), dict) else None,
                       "weak": bool((st.get("edge") or {}).get("weak")) if isinstance(st.get("edge"), dict) else False})
        prev_ok, prev_snap, prev_n_fixes = ok, snap, len(fx)
    fctx = {"prev": start, "fixes": final.get("fixes"), "said": final.get("said", ""), "asks_said": final.get("asks_said") or {},
            "snaps": final.get("snaps") or [], "trace": final["trace"]}
    held = {s["id"] for s in stages if s["passed"]}
    unreached = {s["id"] for s in stages if s.get("not_reached")}
    rubrics = []
    for r in cfg.get("rubrics") or []:
        st = rubric_stage(cfg, r)
        if st in unreached:  # reach rule: its stage never came, so its cue never could: a no, never n/a
            rubrics.append({"id": r["id"], "name": r.get("name"), "stage": st, "applies": True, "yes": False, "reached": False,
                            "note": "not reached: its stage %s was never reached before the call ended" % st})
            continue
        if st not in held:  # CUW rule: a cue's rubric applies only once its stage was held; otherwise n/a, never a free yes
            rubrics.append({"id": r["id"], "name": r.get("name"), "stage": st, "applies": False, "yes": None})
            continue
        rubrics.append({"id": r["id"], "name": r.get("name"), "stage": st, "applies": True,
                        "yes": run_check(r["check"], final["snap"], start, final["trace"], fctx)})
    return {"stages": stages, "passed": all(s["passed"] for s in stages), "n_stages_passed": sum(s["passed"] for s in stages),
            "rubrics": rubrics, "rubric_score": sum(1 for r in rubrics if r["yes"]),
            "rubrics_applicable": sum(1 for r in rubrics if r["applies"]), "stage_scoring": "independent" if indep else "chained"}


def rubric_stage(cfg: dict, r: dict) -> str:
    """The stage a rubric's cue belongs to: its ``stage``, else the ``after`` of the extra its ``said_in`` reads, else
 the first stage."""
    if r.get("stage"):
        return str(r["stage"])
    for c in (r.get("check") or {}).get("all") or []:
        if "said_in" in c:
            x = next((x for x in cfg.get("extras") or [] if x.get("id") == c["said_in"].get("ask")), None)
            if x is not None and x.get("after"):
                return str(x["after"])
    return str(cfg["stages"][0]["id"])
