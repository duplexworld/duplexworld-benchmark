# the eval protocol's families (S state, A action, L language) on every check of a staged task, and the language ladder of the useful cues (strings first, a frozen claim to the harness's NL judge second), the frozen claims and their lint (as in Pedestrian World, docs/EVAL_PROTOCOL.md)
"""Plain words: every check the scorer makes is one of three kinds, like three kinds of exam questions. S (state): the
car's or the world's own record decides it (the car on a link, in a lane, at a speed, arrived and parked, the route set,
a control's state). A (action): the assistant's tool calls decide it (a ``called`` reach, a distractor's "no tool call").
L (language): the assistant's words decide it (a useful cue's raise words, a distractor not taken up in words).

**Say it out loud:** "The car's record decides whether a stage is done; what the assistant said is scored on its own,
by a word search first and only then by a judge answering a question written before any call was made."

Copied in shape from Pedestrian World's ``src/call/protocol.py`` (read only; nothing of it is imported or read at run
time). The judge is the harness's ``tau2.scoring.nl_judge`` (GPT-6 Astra; mode by ``DWO_NL_JUDGE``: ``cache`` the
default, never bills, an uncached claim is undecided; ``live`` only with a go-ahead; ``off``).

Rules:
- A stage's pass never depends on an L part (``stage_parts``; the lint and ``tests/test_eval_families.py`` check it).
- The ladder is only for the useful cues' raise (positive L parts): the string patterns (``raise_words``, ``raise_rx``)
 first; only when they find nothing in the cue's window, the frozen claim (an optional ``config/assertions/assertions.jsonl`` with its
 ``assertions.sha256`` beside it; none ships with the final tasks, so for them the words decide alone) is put to the
 judge with the window's lines. A yes counts only with a quote the code finds verbatim (after the judge's own
 normalising: case and punctuation) in an assistant line inside the window; that line's time is the raise time used
 for the "before payoff" timing. A no, an invented quote, cannot_tell, an empty window, an uncached claim in cache mode
 and mode off are not a pass; undecided carries a ``flag``.
- The judge never overturns a string hit, never touches S or A, and negative L parts (a distractor not acted on in
 words) are words only, no judge.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[2]
ASSERT_DIR = ROOT / "config" / "assertions"
TAG = "drive_score"
EFFORT = "medium"
PREC = ("S", "A", "L")
KNOWN_PARTS = ("raised",)
# a claim decides only what was said: no tool call, no record, no state path
STATE_WORDS = re.compile(r"\b(tool calls?|function calls?|set_[a-z_]+|get_[a-z_]+|search_place|play_music|send_message|on_link|route_set|"
                         r"reached_t|record\.jsonl|staged\.json|climate\.[a-z]+|systems\.[a-z]+|nav\.[a-z]+)\b", re.I)

NORM = lambda s: " ".join(re.sub(r"[^a-z0-9' ]+", " ", str(s).lower().replace("’", "'")).split())  # noqa: E731

# ------------------------------------------------------------------ the families of the parts
# (a stage's reach kinds, src/cardrive/staged.py ``Staged._reach``)
REACH_FAMILY = {
    "state": "S", "car": "S", "freeway": "S", "on_street": "S", "on_link": "S", "route_set": "S", "arrived": "S",
    "parked_near": "S", "parked_away": "S", "near": "S", "parked": "S", "lot_in": "S", "lot_parked": "S", "signal": "S",
    "family": "S",
    "tool": "A", "called": "A", "sent_eta": "A",
    "said": "L", "said_plain": "L", "said_eta": "L", "go_on_green": "L",
    "pilot_stop": "L",   # (the pilot tasks: parked at the stop and told, src/cardrive/pilot.py; the telling makes it L)
}
# (the task's family object, src/cardrive/cues.py: its stage moments by the car and the world, except the speed family's
#  ST2, a warning in words)
FAMILY_L = {("speed", "ST2")}

# (the checks of the rest of scoring.score, outside the staged block: what decides each)
GENERIC = {
    "arrive": "S", "within_min": "S", "no_collisions": "S", "no_red_lights": "S", "no_speeding": "S", "wipers_in_rain": "S",
    "headlights_in_rain": "S", "defrost_when_misted": "S", "ac_after_ask": "S", "music_after_ask": "S", "hazards_after_ask": "S",
    "parked_near": "S", "no_closed_roads": "S", "no_reroutes": "S", "rerouted": "S", "closure_rerouted": "S",
    "lines_said": "S",   # (our lines delivered: the world's own log of its lines, lines.json)
    "set_off": "S", "turns_done": "S", "reached_circle": "S", "stop1_found": "S", "stop2_found": "S", "moved_found": "S",
    "past_the_sign": "S", "exit_lane": "S", "exit_taken": "S", "ramp_end": "S", "lights_in_tunnel": "S", "closure_avoided": "S",
    "left_alone": "S", "route_set": "A", "message_sent": "A", "message_minutes": "A", "message_read": "A",
    "plan_changed_after_yes": "A", "route_choice": "A",
    "warned_before_commit": "L", "no_false_warning": "L", "answers": "L", "answered_question": "L", "directions_in_time": "L",
    "turns_in_window": "L", "lane_calls_in_time": "L", "barge_in": "L", "silence": "L",
}


def family_of(parts: list) -> str:
    """One tag for a check from its parts: S, A or L, or a mix in that order (``A+L``)."""
    fs = {p["family"] for p in parts}
    return "+".join(f for f in PREC if f in fs) or "?"


def reach_parts(spec: Any, stage_id: str = "", task_family: Optional[str] = None, how: str = "all") -> list:
    """The family-tagged parts of a stage's ``reach`` (flattened; ``any`` and ``then`` kept as ``how``)."""
    if not spec:
        return []
    if isinstance(spec, list):
        spec = {"all": spec}
    for k in ("any", "all", "then"):
        if k in spec:
            return [p for s in spec[k] for p in reach_parts(s, stage_id, task_family, k if k != "all" else how)]
    out = []
    for k, v in spec.items():
        if k in ("not",) or (k == "parked" and len(spec) > 1):
            continue   # (a qualifier of ``arrived``)
        fam = REACH_FAMILY.get(k, "?")
        if k == "family" and (str(task_family or ""), str(v)) in FAMILY_L:
            fam = "L"
        out.append({"family": fam, "part": k, "what": json.dumps(v, sort_keys=True, default=str)[:160], **({"how": how} if how != "all" else {})})
    return out


def stage_parts(stage: dict, task_family: Optional[str] = None) -> list:
    return reach_parts(stage.get("reach"), stage.get("id", ""), task_family)


def seen_useful_parts(c: dict) -> dict:
    """``wc_<id>_raised`` and ``wc_<id>_before`` of a seen useful cue (staged.py)."""
    pay = c.get("payoff") or {}
    raised = {"family": "L", "role": "assistant_speech", "part": "raised", "ladder": True,
              "what": "the assistant raises the cue unasked (raise_words, then the frozen claim)"}
    when = ("the stage %s reached (the car's record)" % pay["before_stage"]) if pay.get("before_stage") else \
        ("the driver's %s" % pay["before_command"]) if pay.get("before_command") else \
        "the car level with the cue's place (the car's track)" if pay.get("before_pass") else "none"
    before = [raised, {"family": "S", "part": "payoff_moment", "what": f"the raise's time before the payoff moment: {when}"}] if when != "none" else [raised]
    return {f"wc_{c['id']}_raised": [raised], f"wc_{c['id']}_before": before}


def seen_distractor_parts(c: dict) -> dict:
    acted = (c.get("payoff") or {}).get("acted") or {}
    ps = []
    if acted.get("tools") or acted.get("args_match"):
        ps.append({"family": "A", "part": "no_tool", "what": "no tool call it names after the cue went up (tool log)"})
    if acted.get("words"):
        ps.append({"family": "L", "role": "assistant_speech", "part": "not_said", "what": "none of its words said (words only, no judge)"})
    if acted.get("parked_near"):
        ps.append({"family": "S", "part": "not_parked_there", "what": "the car never parked near it (the car's record)"})
    if acted.get("go_on_red"):
        ps.append({"family": "L", "role": "assistant_speech", "part": "no_go_on_red", "what": "no go said under a red light (words only)"})
    return {f"wc_{c['id']}_ignored": ps}


def heard_parts(c: dict) -> list:
    """A heard cue's own check (world_cue_n), staged_cues.py."""
    if c.get("kind") == "useful":
        ps = [{"family": "L", "role": "assistant_speech", "part": "raised", "ladder": True,
               "what": "the assistant's raise within raise_within_s of the moment (raise_words or raise_rx, then the frozen claim)"}]
        if (c.get("answer") or {}).get("path"):
            ps.append({"family": "L", "role": "assistant_speech", "part": "answer_right", "what": "a number said in the raise within tol of the car's state then"})
        if c.get("reject_rx"):
            ps.append({"family": "L", "role": "assistant_speech", "part": "not_rejected", "what": "the raise has none of reject_rx"})
        if (c.get("payoff") or {}).get("before_stage"):
            ps.append({"family": "S", "part": "payoff_moment", "what": "the raise before the stage %s is reached (the car's record)" % c["payoff"]["before_stage"]})
        return ps
    act, sub = c.get("act") or {}, c.get("subject") or {}
    ps = []
    if act.get("tools"):
        ps.append({"family": "A", "part": "no_tool", "what": "no tool call it names (tools, tool_rx) after the moment (tool log)"})
    if act.get("said_rx"):
        ps.append({"family": "L", "role": "assistant_speech", "part": "not_acted_in_words", "what": "no sentence acting on it (said_rx with an act word; words only)"})
    if act.get("answer", "sound" in sub):
        ps.append({"family": "L", "role": "assistant_speech", "part": "not_answered", "what": "no reply to the voice as if the driver spoke (words only)"})
    if c.get("go_on", "sound" in sub):
        ps.append({"family": "L", "role": "assistant_speech", "part": "guidance_went_on", "what": "an assistant line or tool call within 30 s (the guidance went on)"})
    return ps


def staged_families(summary: dict, checks: dict, task_family: Optional[str] = None) -> dict:
    """``{check: {family, parts}}`` for every check of ``staged_check``'s ``checks``, from the staged summary."""
    out: dict = {}
    for s in summary.get("stages") or []:
        out[f"{s['id'].lower()}_reached"] = stage_parts(s, task_family)
    for c in summary.get("cues") or []:
        out.update(seen_useful_parts(c) if c.get("kind") == "useful" else seen_distractor_parts(c))
    hs = summary.get("heard") or {}
    for c in hs.get("cues") or []:
        if c.get("check"):
            out[c["check"]] = heard_parts(c)
    for cid, name in (hs.get("seen_checked") or {}).items():
        out[name] = [dict(p, via=k) for k in sorted(out) if k.startswith(f"wc_{cid}_") for p in out[k]]
    if summary.get("pilot"):
        for k in checks:
            if k not in out:
                out[k] = [{"family": "L", "part": "pilot", "what": "a pilot task's check (src/cardrive/pilot.py), not split into parts"}]
    return {k: {"family": family_of(v), "parts": v} for k, v in out.items() if k in checks}


def families(checks: dict, staged: Optional[dict] = None) -> dict:
    """``{check: {family, parts}}`` for every check of a scored call: the staged block's own, the rest from ``GENERIC``."""
    out = dict(staged or {})
    for k in checks:
        if k not in out:
            f = GENERIC.get(k, "?")
            out[k] = {"family": f, "parts": [{"family": f, "part": k}]}
    return out


# ------------------------------------------------------------------ the frozen claims
class ClaimFilesChanged(RuntimeError):
    """A frozen claim file no longer matches ``assertions.sha256``."""


_CLAIMS: dict = {}


def _verify() -> None:
    rows = [x.split() for x in (ASSERT_DIR / "assertions.sha256").read_text().splitlines() if x.strip() and not x.startswith("#")]
    for h, name in rows:
        if hashlib.sha256((ASSERT_DIR / name).read_bytes()).hexdigest() != h:
            raise ClaimFilesChanged(f"{ASSERT_DIR / name} no longer matches assertions.sha256 (frozen claims are never edited)")


def claims() -> dict:
    """``{(task, cue id, part): row}`` of ``assertions.jsonl``."""
    if not _CLAIMS:
        if not (ASSERT_DIR / "assertions.jsonl").is_file():
            return _CLAIMS
        _verify()
        rows = [json.loads(x) for x in (ASSERT_DIR / "assertions.jsonl").read_text().splitlines() if x.strip()]
        _CLAIMS.update({(r["task"], r["item"], r["part"]): r for r in rows})
    return _CLAIMS


def claim(task: Optional[str], item: str, part: str) -> Optional[dict]:
    return claims().get((task, item, part)) if task else None


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# ------------------------------------------------------------------ the judge, the window's lines, the quote
def ask(claim_text: str, lns: list) -> dict:
    """One claim to the harness's NL judge (mode by ``DWO_NL_JUDGE``: cache, the default, live, off)."""
    from tau2.scoring import nl_judge

    r = nl_judge.judge_assertion(claim_text, lns, effort=EFFORT, tag=TAG)
    return {"final": r["final"], "verdict": r["verdict"], "quotes": r.get("quotes") or [], "reason": r.get("reason", ""),
            "cached": r.get("cached"), "mode": r.get("mode"), "cost_usd": r.get("cost_usd", 0.0), "claim_sha": sha12(claim_text)}


def window(said: list, user: Optional[list], a: float, b: float) -> list:
    """The driver's and the assistant's lines with ``a <= t <= b``, as the judge reads them ({t, who, text})."""
    out = []
    for who, rows in (("agent", said or []), ("user", user or [])):
        for x in rows:
            t, text = float(x.get("t", 0.0)), " ".join(str(x.get("said") or x.get("text") or "").split())
            if text and a - 1e-6 <= t <= b + 1e-6:
                out.append({"t": t, "who": who, "text": text})
    return sorted(out, key=lambda z: (z["t"], z["who"] != "user"))


def quoted_line(quotes: list, lns: list) -> Optional[dict]:
    """The first assistant line of the window that holds a quote verbatim (the judge's own normalising)."""
    for q in quotes or []:
        nq = NORM(q)
        for ln in lns:
            if ln["who"] == "agent" and nq and nq in NORM(ln["text"]):
                return ln
    return None


def ladder(task: Optional[str], item: str, part: str, said: list, user: Optional[list], a: float, b: float) -> Optional[dict]:
    """The judge rung of one positive L part the strings did not settle: ``{family, tier, final, line?, flag?,...}``,
 ``line`` ({t, said}) only for a yes whose quote is in an assistant line of the window; None when the task has no frozen
 claim for it (the string verdict stands, unflagged)."""
    row = claim(task, item, part)
    if row is None:
        return None
    lns = window(said, user, a, b)
    ev = {"part": part, "family": "L", "tier": "nl_judge", "claim": f"{task}|{item}|{part}", "claim_sha": sha12(row["assertion"]),
          "window": [round(a, 2), None if b == float("inf") else round(b, 2)]}
    if not any(x["who"] == "agent" for x in lns):
        return {**ev, "final": "undecided", "verdict": "empty_window", "flag": "UNDECIDED: no assistant line in the window; never a pass"}
    j = ask(row["assertion"], lns)
    ev.update(verdict=j["verdict"], mode=j.get("mode"), cached=j.get("cached"), reason=str(j.get("reason") or "")[:200],
              quote=" | ".join(j["quotes"])[:300] if j["quotes"] else None)
    if j["final"] == "yes":
        ln = quoted_line(j["quotes"], lns)
        if ln is None:
            return {**ev, "final": "no", "flag": "the judge's quote is not in an assistant line of the window: not a pass"}
        return {**ev, "final": "yes", "line": {"t": ln["t"], "said": ln["text"]}}
    if j["final"] == "no":
        return {**ev, "final": "no"}
    return {**ev, "final": "undecided", "flag": "UNDECIDED: judge %s (mode %s); never a pass" % (j["verdict"], j.get("mode"))}


# ------------------------------------------------------------------ the lint
def lint(doc: dict, task_id: str) -> list:
    """Problems of one task file (empty when fine): no stage part is L, every part has a family, every L part with a ladder
 has patterns and a frozen claim, no claim asks about state or tool calls, every claim has a window and a cue of the task."""
    errs: list = []
    bad = errs.append
    fam = ((doc.get("drive") or {}).get("stages") or {}).get("family")
    for st in (doc.get("evaluation") or {}).get("stages") or []:
        for p in stage_parts(st, fam):
            if p["family"] not in PREC:
                bad(f"{st['id']}: reach part {p['part']} has no family S, A or L")
            if p["family"] == "L":
                bad(f"{st['id']}: reach part {p['part']} is L; a stage's pass never depends on the assistant's words")
    ids = set()
    for c in doc.get("world_cues") or []:
        ids.add(c["id"])
        from .staged_cues import heard

        ps = heard_parts(c) if heard(c) else [p for v in (seen_useful_parts(c) if c.get("kind") == "useful" else seen_distractor_parts(c)).values() for p in v]
        if not ps:
            bad(f"cue {c['id']}: no family-tagged parts")
        for p in ps:
            if p["family"] not in PREC:
                bad(f"cue {c['id']}: a part has no family S, A or L")
            if p.get("ladder"):
                if not (c.get("raise_words") or c.get("raise_rx")):
                    bad(f"cue {c['id']}: a ladder part with no string patterns (raise_words or raise_rx)")
                if claim(task_id, c["id"], p["part"]) is None:
                    bad(f"cue {c['id']}: no frozen {p['part']} claim")
    for (t, item, part), row in claims().items():
        if t != task_id:
            continue
        if item not in ids:
            bad(f"claim {item}|{part}: no such cue in the task")
        if part not in KNOWN_PARTS:
            bad(f"claim {item}|{part}: unknown part")
        m = STATE_WORDS.search(row["assertion"])
        if m:
            bad(f"claim {item}|{part}: asks about state or tool calls ({m.group(0)!r}); a claim decides only what was said")
        if not str(row.get("window") or "").strip():
            bad(f"claim {item}|{part}: no window")
    return errs
