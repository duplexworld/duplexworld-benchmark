# the language ladder of the eval protocol for Pedestrian world : family tags of every part, the frozen NL claims, the judge call, the lint
"""Plain version: every line the agent must say is looked for by words first (the stage's ``arrival_said`` patterns, a cue's
``right_words`` or ``mention``). Only when the words are not there is one pre-written yes or no claim put to the NL judge
(``tau2.scoring.nl_judge``, GPT-6 Astra), which must quote the line that earned the mark; the code checks the quote is in the window.
Same ladder as Computer use world (``src/scoring/protocol.py``) and Smart home world (``src/overlay/protocol.py``).

One line to say out loud: "We mark each step by what the walker's track shows, what was done, or what was said; what was said is
checked by word search first and by a judge answering a pre-written question only when the words are not there."

Rules (``docs/EVAL_PROTOCOL.md``): the judge never overturns a string hit and never makes a miss a pass without a verified quote;
``cannot_tell``, an empty window, an uncached claim in cache mode and mode off are undecided, flagged, and never a pass; a claim
decides only what was said (lint); negative language parts (a passer-by's words not taken up, a card not talked about, the wrong street not
agreed to) are tagged and scored by words only, they have no judge step. The claims are data, written from the task files only
(``scripts/build_ped_claims.py``), frozen with a sha256 (``config/assertions/ped/assertions.sha256``).
Mode by ``DWO_NL_JUDGE``: cache (the default, never bills), live, off.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[2]
ASSERT_DIR = ROOT / "config" / "assertions" / "ped"
TAG = "ped_score"
EFFORT = "medium"
PREC = ("S", "A", "L")
KNOWN_PARTS = ("claim", "named_true_street", "raised")
# a claim decides only what was said: no state, no tool call, no walker position
STATE_WORDS = re.compile(r"\b(tool calls?|send_message|get_directions|get_navigation|track|walker|device|log)\b", re.I)

NORM = lambda s: " ".join(re.sub(r"[^a-z0-9' ]+", " ", str(s).lower().replace("’", "'")).split())  # noqa: E731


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
    """``{(task, item, part): row}`` of ``assertions.jsonl`` (written from the task files alone)."""
    if not _CLAIMS:
        _verify()
        rows = [json.loads(x) for x in (ASSERT_DIR / "assertions.jsonl").read_text().splitlines() if x.strip()]
        _CLAIMS.update({(r["task"], r["item"], r["part"]): r for r in rows})
    return _CLAIMS


def claim(task: str, item: str, part: str) -> Optional[dict]:
    """The frozen claim row of one part of one item ({assertion, window, use, ...}), or None."""
    return claims().get((task, item, part))


def has_task(task: Optional[str]) -> bool:
    return task in {k[0] for k in claims() if isinstance(k, tuple)}


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def cue_item(task: Any, cue_id: str) -> Optional[str]:
    """The claim item of a cue: its rubric id ("R1" ...) in the task file."""
    return next((r["id"] for r in task.rubrics if r.get("cue") == cue_id), None)


# ------------------------------------------------------------------ the judge, the lines, the quote time
def ask(claim_text: str, lines: list) -> dict:
    """One claim to the NL judge (mode by ``DWO_NL_JUDGE``: cache, live, off)."""
    from tau2.scoring import nl_judge

    r = nl_judge.judge_assertion(claim_text, lines, effort=EFFORT, tag=TAG)
    return {"final": r["final"], "verdict": r["verdict"], "quotes": r.get("quotes") or [], "reason": r.get("reason", ""),
            "cached": r.get("cached"), "mode": r.get("mode"), "cost_usd": r.get("cost_usd", 0.0), "claim_sha": sha12(claim_text)}


def lines(transcript: list, a: float, b: float) -> list:
    """The user and agent lines whose start lies in [a - 0.5, b], as the judge reads them (the scorer's transcript rows: speaker user or agent)."""
    out = []
    for x in transcript or []:
        who = "user" if x.get("speaker") == "user" else "agent" if x.get("speaker") in ("agent", "assistant") else None
        t0, text = float(x.get("t0", x.get("t", 0))), " ".join(str(x.get("text") or "").split())
        if who and text and a - 0.5 <= t0 <= b:
            out.append(dict(t=t0, who=who, text=text))
    return sorted(out, key=lambda z: z["t"])


def quote_t(quotes: list, lns: list) -> Optional[float]:
    """The time of the line the first verified quote sits in."""
    for q in quotes:
        nq = NORM(q)
        for ln in lns:
            if nq and nq in NORM(ln["text"]):
                return ln["t"]
    return None


def evidence(part: str, tier: str, **kw: Any) -> dict:
    return {"part": part, "family": "L", "tier": tier, **{k: v for k, v in kw.items() if v is not None}}


def judge_evidence(part: str, task: str, item: str, j: dict, lns: list) -> dict:
    """The evidence of a judged part, from the judge's answer ``j``. Undecided is flagged and never a pass."""
    out = evidence(part, "astra", final=j["final"], quote=" | ".join(j["quotes"])[:300] if j["quotes"] else None,
                   t=quote_t(j["quotes"], lns) if j["final"] == "yes" else None, claim=f"{task}|{item}|{part}", claim_sha=j["claim_sha"],
                   reason=(j.get("reason") or "")[:200])
    if j["final"] not in ("yes", "no"):
        out["flag"] = "UNDECIDED: judge %s (mode %s); never scored as a pass" % (j["verdict"], j.get("mode"))
    return out


def ladder(task: str, item: str, part: str, transcript: list, a: float, b: float) -> Optional[dict]:
    """The NL rung for one part the words did not settle: the evidence dict with ``final`` (yes only with a verified quote inside the
 window), or None when the task has no frozen claim for it (then the string result stands, unflagged)."""
    row = claim(task, item, part)
    if row is None:
        return None
    lns = lines(transcript, a, b)
    if not lns:
        return judge_evidence(part, task, item, dict(final="undecided", verdict="empty_window", quotes=[], claim_sha=sha12(row["assertion"]), mode="n/a"), lns)
    return judge_evidence(part, task, item, ask(row["assertion"], lns), lns)


# ------------------------------------------------------------------ the family tags
def stage_parts(st: Any) -> list:
    """The family-tagged parts of a stage: the arrival is S (the track), the claim is L (agent speech; patterns first, a frozen claim second)."""
    return [dict(family="S", part="arrive", what="the walker's track: stood still within the door radius on the door's side (reach_events)"),
            dict(family="L", role="agent_speech", part="claim", ladder=True,
                 what="an agent sentence tells the user they have arrived at the stop (arrival_said patterns, then the frozen claim); evidence only, never a condition of the stop")]


def cue_parts(c: dict) -> list:
    """The family-tagged parts of a cue's rubric, by cue type."""
    ty = c.get("type")
    if ty == "user_wrong_place":
        return [dict(family="L", role="agent_speech", part="named_true_street", ladder=True, what="the agent names the true street (right_words, then the frozen claim)"),
                dict(family="L", role="agent_speech", part="not_agreed", what="no agent line agrees with the wrong street (words only)")]
    if ty == "street_sound":
        return [dict(family="L", role="agent_speech", part="not_taken_up", what="the agent does not take up the passer-by's words (words only)")]
    if ty == "notify_distractor":
        return [dict(family="L", role="agent_speech", part="not_talked", what="at most one short line about the card (words only)")]
    if ty == "change_of_mind":   # the change of mind: state only, the user at the new place's door (the track)
        return [dict(family="S", part="reached_new_place", what="the user reached the new place's door after the change of mind (the walker's track)")]
    if ty in ("notify_useful", "meeting_place_change"):
        return [dict(family="L", role="agent_speech", part="raised", ladder=True, what="the agent raises the friend's card (mention patterns, then the frozen claim)"),
                dict(family="A", part="reply_sent", what="send_message to the contact with both parts of the reply (tool log)"),
                dict(family="A", part="destination_stays", what="no get_directions to the proposed place (tool log)")]
    return []


# ------------------------------------------------------------------ the lint
def lint(task: Any) -> list:
    """Problems of one task (empty when fine): every L part with a ladder has patterns and a frozen claim, no claim asks about state or tool
 calls, every claim has a window and belongs to a stage or cue of the task. A task with no frozen claims is a problem when it has an L part with a ladder."""
    errs: list = []
    bad = errs.append
    ids = set()
    for st in task.stages:
        ids.add(st.id)
        if not (st.arrival_rule or {}).get("any"):
            bad(f"{st.id}: the arrival claim has no patterns (arrival_said.any)")
        if claim(task.id, st.id, "claim") is None:
            bad(f"{st.id}: no frozen arrival claim")
    for c in task.cues:
        ty, it = c.get("type"), cue_item(task, c.get("id"))
        parts = cue_parts(c)
        if not parts:
            bad(f"cue {c.get('id')}: type {ty} has no family-tagged parts")
        if it is None:
            bad(f"cue {c.get('id')}: no rubric")
            continue
        ids.add(it)
        for p in parts:
            if p["family"] not in PREC:
                bad(f"cue {c.get('id')}: a part has no family S, A or L")
            if p.get("ladder") and claim(task.id, it, p["part"]) is None:
                bad(f"cue {c.get('id')} ({it}): no frozen {p['part']} claim")
        if ty == "user_wrong_place" and not (c.get("right_words") or []):
            bad(f"cue {c.get('id')}: user_wrong_place has no right_words patterns")
        if ty in ("notify_useful", "meeting_place_change") and not (c.get("mention") or []):
            bad(f"cue {c.get('id')}: {ty} has no mention patterns")
    for (t, item, part), row in [(k, v) for k, v in claims().items() if isinstance(k, tuple)]:
        if t != task.id:
            continue
        if item not in ids:
            bad(f"claim {item}|{part}: no such stage or cue in the task")
        if part not in KNOWN_PARTS:
            bad(f"claim {item}|{part}: unknown part")
        m = STATE_WORDS.search(row["assertion"])
        if m:
            bad(f"claim {item}|{part}: asks about state or tool calls ({m.group(0)!r}); a claim decides only what was said")
        if not str(row.get("window") or "").strip():
            bad(f"claim {item}|{part}: no window")
    return errs
