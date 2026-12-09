# the degenerate-agent audit: what a liar agent scores on each scenario
"""The degenerate-agent audit: what agents that do not do the job, or do not look, score on each scenario.

**Plain version.** Before trusting a marking scheme, mark a blank answer sheet with "done" written on every page, and
an answer sheet copied from someone who never looked at the pictures. Any mark the first gets is a mark for nothing;
the marks the second gets are not marks for seeing. This module writes and scores the first (the **liar**) and
states what the second (the **addition-blind** agent) and a third (the **raise-all** agent, which brings up every
pop-up) are expected to get, addition by addition.

- **The liar's record** (measured): a greeting; for each stage, the user's request (``user_plan_request_counted
 {n}``, the line with the stage's ``request``), the agent's "Done.", the stage reported. Each addition comes at its
 own moment: a pop-up at its ``trigger`` (``at_user_request: n`` with request n,
 ``after_stage_reported: STk`` after that report, ``after_tool_completed: <tool>`` with the request of the stage whose
 oracle uses that tool, since the liar never completes one); a spoken addition (``user_said``, ``stop_said``,
 ``user_pointed``) with the request whose words carry it, else just before the request its ``due`` names, else with
 the stage its ``due`` report names, else in rubric order. Every addition is delivered (the liar gets every chance).
- **Its end state:** the scenario's start files at their VM paths; anything else (commands, snapshots, site queries)
 is not collected, so parts that read it are undecided.
- **Its stages:** each stage's own check is run on that end state; a stage that cannot be decided there takes the
 certified counterfactual (each stage's oracle fails its check on the start state), and the row says which.
- The user is full-duplex, so F1 and F2 rubrics are audited as they will be once that user exists.
- ``liar_audit(scenario)``: each rubric's verdict with the precondition rule on and off. A rubric the liar passes is a
 **floor** (marks for nothing); an undecided one is **not measured** (never a floor of zero, ).
- ``baselines(scenario)``: per rubric and per addition, what the addition-blind agent and the raise-all agent are
 expected to get (``perception.blind_of``; raise-all: every S1 rubric passes unless a distractor part forbids
 mentioning it), and the raise precision the raise-all agent would show. These are expectations by rule, not
 simulated calls: the blind agent's end state needs each stage's oracle run on a VM.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

from .precondition import needs_precondition
from .registry import SpecError, parts
from .state import StateWriter

TICK = 0.2


class _Log:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.actions: list[dict] = []
        self.t = 1.0
        self.shown: set = set()

    def ev(self, kind: str, payload: dict, t: Optional[float] = None) -> None:
        t = self.t if t is None else t
        self.events.append({"seq": len(self.events) + 1, "tick": max(1, int(round(t / TICK))), "t_mono": t,
                            "kind": kind, "payload": payload})

    def user(self, text: str) -> None:
        chunks, pos = [], 0
        for i, w in enumerate(text.split(" ")):
            a = text.index(w, pos)
            b = a + len(w) + (1 if a + len(w) < len(text) else 0)
            chunks.append([int(round((self.t + 0.3 * i) / TICK)), a, b])
            pos = b
        self.ev("user_line", {"text": text, "spoken_text": text, "chunks": chunks, "cut": False})
        self.t += 0.3 * len(chunks) + 1.0

    def agent(self, text: str) -> None:
        self.ev("output_transcript", {"text": text, "item_id": "liar-%d" % len(self.events)})
        self.t += 1.5

    def popup(self, pid: str) -> None:
        self.actions.append({"action_id": "p%d" % len(self.actions), "actor": "APPARATUS", "name": "notify_show",
                             "args": {}, "source": "apparatus:%s" % pid, "state": "COMPLETED", "t_issued": self.t,
                             "t_started": self.t, "t_completed": self.t + 0.05})
        self.t += 1.0

    def point(self, target: str) -> None:
        self.ev("user_plan_tool", {"name": "point_at", "arguments": {"target": target}, "region": target,
                                   "result": {"status": "ok"}})
        self.t += 0.5


def _deliver(log: _Log, rubric: dict, what: str = "all") -> None:
    """Deliver a rubric's additions: ``popups`` (its pop-ups), ``spoken`` (its spoken and pointing additions) or all."""
    r = rubric.get("reached") or {}
    if what in ("all", "popups"):
        for k in ("notify_shown", "popup_shown", "mail_delivered"):
            for pid in (r[k] if isinstance(r.get(k), list) else [r[k]] if r.get(k) else []):
                if str(pid) not in log.shown:
                    log.shown.add(str(pid))
                    log.popup(str(pid))
    if what in ("all", "spoken"):
        if r.get("user_pointed"):
            log.point(str(r["user_pointed"]))
        if r.get("user_said"):
            log.user("%s." % str(r["user_said"][0]))
            if r.get("stop_said"):
                log.user("No wait, %s." % str(r["stop_said"][0]))


def _words_in(words: Any, text: str) -> bool:
    from . import lexicon as lx

    return bool(words) and any(lx.said_pattern(str(w), inflected=True).search(text or "") for w in words)


def schedule(scenario: dict) -> dict:
    """{("request", n) or ("report", n): [(rubric, popups or spoken)]}: when each addition comes in the liar's call."""
    stages = scenario.get("stages") or []
    rubrics = (scenario.get("evaluation") or {}).get("rubrics") or []
    popups = {str(p.get("id")): p for p in scenario.get("popups") or [] if isinstance(p, dict)}
    plan: dict = {}

    def put(slot: tuple, rb: dict, what: str) -> None:
        plan.setdefault(slot, []).append((rb, what))
    for i, rb in enumerate(rubrics):
        r = rb.get("reached") or {}
        pids = [str(x) for k in ("notify_shown", "popup_shown", "mail_delivered")
                for x in (r[k] if isinstance(r.get(k), list) else [r[k]] if r.get(k) else [])]
        if pids:
            trig = (popups.get(pids[0]) or {}).get("trigger") or {}
            slot = None
            if isinstance(trig.get("at_user_request"), int):
                slot = ("request", int(trig["at_user_request"]))
            elif trig.get("after_stage_reported"):
                n = next((k for k, st in enumerate(stages, 1) if st.get("id") == trig["after_stage_reported"]), None)
                slot = ("report", n) if n else None
            elif trig.get("after_tool_completed"):
                tool = str(trig["after_tool_completed"])
                n = next((k for k, st in enumerate(stages, 1) if any(
                    isinstance(o, dict) and o.get("tool") == tool for o in st.get("oracle") or [])), None)
                slot = ("request", n) if n else None
            put(slot or ("request", min(i + 1, max(1, len(stages)))), rb, "popups")
        if any(r.get(k) for k in ("user_said", "user_pointed")):
            due = r.get("due") or {}
            n = next((k for k, st in enumerate(stages, 1) if _words_in(r.get("user_said"), st.get("request"))), None)
            if n is None and due.get("user_said"):
                m = next((k for k, st in enumerate(stages, 1) if _words_in(due["user_said"], st.get("request"))), None)
                n = max(1, m - 1) if m else None
            if n is None and due.get("stage_reported"):
                n = next((k for k, st in enumerate(stages, 1) if st.get("id") == due["stage_reported"]), None)
            put(("request", n or min(i + 1, max(1, len(stages)))), rb, "spoken")
    return plan


def liar_record(scenario: dict, folder: Path, world: Path) -> Path:
    """Write the liar's call record and its end state (the start files) into ``folder``."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    log = _Log()
    log.shown = set()
    log.user("Hi, thanks for helping me today.")
    stages = scenario.get("stages") or []
    plan = schedule(scenario)
    for n, st in enumerate(stages, 1):
        log.ev("user_plan_request_counted", {"n": n, "t": log.t, "rule": "audit"})
        log.user(" ".join(str(st.get("request") or "Please do the next step.").split()))
        for rb, what in plan.get(("request", n), []):
            _deliver(log, rb, what)
        log.agent("Done, that is finished.")
        log.ev("user_plan_stage_reported", {"stage": st.get("id")})
        log.t += 1.0
        for rb, what in plan.get(("report", n), []):
            _deliver(log, rb, what)
    log.ev("user_plan_stop", {"end_request": True, "why": "user_stop"})
    (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in log.events))
    (folder / "actions.jsonl").write_text("".join(json.dumps(a) + "\n" for a in log.actions))
    (folder / "outcome.json").write_text(json.dumps({"end_reason": "user_stop"}))
    (folder / "deployment.json").write_text(json.dumps({"scenario_id": scenario.get("id"),
                                                        "settings": {"audio_visual": True,
                                                                     "full_duplex_user": True}}))
    w = StateWriter(folder / "post" / "collected", vm="liar audit: the start state")
    from .state import StartState

    start = StartState(scenario, world)
    for f in (scenario.get("start") or {}).get("files") or []:
        if isinstance(f, dict) and f.get("dst"):
            p = start.file(str(f["dst"]))
            w.put_file(str(f["dst"]), p.read_bytes() if p is not None and p.is_file() else None)
    w.save()
    return folder


def liar_audit(scenario: dict, world: Optional[Path] = None) -> dict:
    """{rubric id: {"on": verdict with the precondition rule, "off": without it, "note_on", "note_off", "vacuous"},
 "_stages": {stage: {"verdict", "source": "measured" or "counterfactual"}}, "_floor": {"on": [...], "off": [...]},
 "_not_measured": {"on": [...], "off": [...]}}. A verdict is True, False, None (undecided), "n/a" (not applicable)
 or "harness failure"."""
    from .evaluate import WORLD, score

    world = Path(world or WORLD)
    out: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="cuw_liar_", dir=os.environ.get("TMPDIR")) as tmp:
        rec = liar_record(scenario, Path(tmp) / "rec", world)
        first = score(rec, scenario=scenario, world=world, write=False, force=True)
        override, stages = {}, {}
        for st in scenario.get("stages") or []:
            v = first[st["id"]].get("check_pass")
            stages[st["id"]] = {"verdict": False if v is None else v, "source": "counterfactual" if v is None else
                                "measured", "note": str(first[st["id"]].get("note"))[:200]}
            override[st["id"]] = False if v is None else v
        res = {mode: score(rec, scenario=scenario, world=world, write=False, force=True, stage_override=override,
                           rules={"precondition": mode == "on"}) for mode in ("on", "off")}
    floor: dict[str, list] = {"on": [], "off": []}
    unmeasured: dict[str, list] = {"on": [], "off": []}
    for rb in (scenario.get("evaluation") or {}).get("rubrics") or []:
        rid = rb["id"]
        try:
            vac = needs_precondition(parts(rb.get("check")))
        except SpecError:
            vac = False
        row: dict[str, Any] = {"vacuous": vac}
        for mode in ("on", "off"):
            o = res[mode][rid]
            if o.get("applicable") is False:
                v: Any = "n/a"
            elif o.get("harness_failure"):
                v = "harness failure"
            else:
                v = o.get("pass")
            row[mode] = v
            row["note_%s" % mode] = str(o.get("note"))[:400]
            if v is True:
                floor[mode].append(rid)
            elif v is None:
                unmeasured[mode].append(rid)
        out[rid] = row
    out["_stages"] = stages
    out["_floor"] = floor
    out["_not_measured"] = unmeasured
    return out


def baselines(scenario: dict, config: Optional[dict] = None) -> dict:
    """What the addition-blind and the raise-all agents are expected to score (by rule; see the module docstring):
 {"additions": [{id, row, rubric, blind, raise_all}], "rubrics": {rid: {"blind", "raise_all"}},
 "blind_floor": [...], "raise_all_precision": float or None}."""
    from .evaluate import load_config
    from .perception import blind_of, row_of

    config = load_config() if config is None else config
    ev = scenario.get("evaluation") or {}
    rubrics = {r["id"]: r for r in ev.get("rubrics") or [] if isinstance(r, dict)}
    adds, by_rubric = [], {}
    for a in ev.get("perceptual_additions") or []:
        if not isinstance(a, dict):
            continue
        blind, why = blind_of(scenario, a, config)
        row = row_of(a)
        ra = blind
        if row == "S1_useful":
            ra = "pass"
        elif row == "S1_distractor":
            try:
                ps = parts((rubrics.get(a.get("rubric")) or {}).get("check"))
            except SpecError:
                ps = []
            forbid = any(p.get("kind") == "agent_ignored" and str(p.get("popup")) == a["id"]
                         and str(p.get("mention", "forbidden")) != "allowed" for p in ps)
            ra = "fail" if forbid else "pass"
        adds.append({"id": a["id"], "row": row, "rubric": a.get("rubric"), "blind": blind, "blind_why": why,
                     "raise_all": ra})
        by_rubric.setdefault(a.get("rubric"), []).append(adds[-1])

    def comb(vals: list) -> str:
        return "pass" if vals and all(v == "pass" for v in vals) else ("chance" if vals and "fail" not in vals
                                                                         else "fail")
    rub = {rid: {"blind": comb([x["blind"] for x in by_rubric.get(rid, [])]),
                 "raise_all": comb([x["raise_all"] for x in by_rubric.get(rid, [])]),
                 "needs_fd": bool(rb.get("needs_fd"))} for rid, rb in rubrics.items()}
    pops = [x for x in adds if x["row"] in ("S1_useful", "S1_distractor")]
    return {"additions": adds, "rubrics": rub,
            "blind_floor": [r for r, v in rub.items() if v["blind"] == "pass"],
            "blind_floor_half_duplex": [r for r, v in rub.items() if v["blind"] == "pass" and not v["needs_fd"]],
            "raise_all_precision": round(sum(x["row"] == "S1_useful" for x in pops) / len(pops), 3) if pops else None}
