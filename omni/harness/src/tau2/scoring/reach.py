# reach rule: an item the call never reached is a NO, unless our side ended the call (VOID)
"""The reach rule, one place for every world.

**Plain version.** A stage or a cue the call never got to is a cross, because it was the agent's job to get there in
time. The one exception is when the call ended because something on our side broke (the harness, a bridge, the setup,
a service outage): then the call is VOID, set aside with a visible flag, and counted neither as a yes nor as a no.
A rubric that does not belong to this task at all (a cue the task does not have) stays "n/a", as before.

**One line to say out loud:** "If the agent ran out of time, that is a no; if we broke the call, it does not count."

the project's words: "if a call got ended early so that the harness could never simulate a given cue or a given
stage, it should be marked as a cross, because it's the agent's mistake that they couldn't finish the other things
early enough to get to the required stage or cue."

How a world uses it:

1. ``end = classify_end(reason, fatal=..., detail=...)`` from the call's own end reason (and its fatal or infra flag).
2. One ``item(...)`` per stage and per rubric: ``applies`` False only for a genuinely conditional rubric (n/a),
 ``reached`` False when the call ended before the item's moment came, ``passed`` the item's own verdict.
3. ``block = reach_block(end, items, void_reasons=[...])`` adds the world's own void signals (a harness failure, an
 undecided check) and gives the call's ``void`` flag and its headline (all stages, all rubrics, both). Write it into
 the call's score file under the key ``reach``.
4. Pages and rate tables call ``rates(blocks)``: void calls are left out and counted on their own; every other call
 counts all of its stages and applicable rubrics, an unreached one as a no.

Decisions recorded here (see ``DEFAULTS``):

- our side (VOID): ``fatal``, an infrastructure error, a crash or exception in our code, a bridge, setup or start-gate
 failure, a capture gap that broke the call, and a service outage of the agent's provider (a Live socket closed by the
 server, codes 1006 and 1011), which this project already set aside as ``void_infra_gemini1011``;
- the agent's side (a NO for what was left): the wall or time cap, the tool-call cap, a stall, the budget cap, the
 agent ending the call, and the user ending it (done, or giving up on a stuck agent);
- an unknown end reason is the agent's side (not void), with the note saying the reason was not recorded;
- a call our side ended is VOID even when its items were all reached, so voiding never depends on how the call scored;
- a rubric left n/a because the stage it needs failed while the call went on (STAGE_CUE_RULE.md rule 5, a cascade)
 stays n/a: its cue was delivered; only a cue the call never got to becomes a no;
- a call with no applicable rubric has "all rubrics" no (the ComputerUseWorld page's existing rule).
"""
from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Optional

RULE = "reach_rule"

AGENT, OURS, NORMAL, UNKNOWN = "agent", "ours", "normal", "unknown"
YES, NO, NA = "yes", "no", "n/a"

DEFAULTS = {
    "service_outage": "ours: a Live socket closed by the provider (1006, 1011) is VOID, as void_infra_gemini1011",
    "budget_cap": "agent: the budget or cost cap is a cap like the time cap, a no for what was left",
    "unknown_end": "agent: an unrecorded end reason is not void; the note says the reason was not recorded",
    "void_regardless": "a call our side ended is VOID even when every item was already reached",
    "cascade_stays_na": "a rubric whose stage failed while the call went on stays n/a (STAGE_CUE_RULE rule 5)",
    "no_rubrics": "a call with no applicable rubric has all rubrics = no",
}

# end reasons, in each world's own words (lower case, matched as a token or a phrase)
_OURS = [
    (r"\bfatal\b", "a fatal error in our code"),
    (r"infra(structure)?[_ ]?(error|failure|gate)?", "an infrastructure error"),
    (r"\b(crash|crashed|exception|traceback|harness[_ ]?(error|failure|crash))\b", "a harness crash"),
    (r"\bbridge\b", "a bridge failure"),
    (r"\b(setup|start[_ ]?gate|preflight|boot)[_ ]?(fail|failed|failure|error)?\b", "a setup failure"),
    (r"capture[_ ]?(gap|fail|failed|failure|lost)", "a capture gap that broke the call"),
    (r"\b(1011|1006)\b|outage|service[_ ]?(error|down|unavailable)|server[_ ]?closed|closed by the server",
     "a service outage on the agent's provider"),
    (r"\b(sidecar|listener|vap)[_ ]?(died|dead|fail|failed|crash)", "a harness service failure"),
    (r"\buser[_ ]?(sim(ulator)?[_ ]?)?(audio[_ ]?|voice[_ ]?|tts[_ ]?)?(failed|failure|crash|crashed)\b", "a user simulator failure"),
    (r"\berror\b", "an error in our code"),
    (r"\bour[_ ]?(side|fault)\b|\bvoid\b", "our side"),
]
_AGENT = [
    (r"horizon|wall|time[_ ]?cap|timeout|max[_ ]?(call|duration|time|seconds)|time limit", "the time cap"),
    (r"tool[_ ]?(cap|budget|limit)", "the tool-call cap"),
    (r"stall|stuck|watchdog|idle|silence[_ ]?cap", "a stall"),
    (r"budget|cost[_ ]?cap|spend", "the budget cap"),
    (r"turn[_ ]?cap|max[_ ]?turns", "the turn cap"),
    (r"agent[_ ]?(end|ended|stop|stopped|hangup|hung[_ ]?up)|end[_ ]?call|hang[_ ]?up", "the agent's hang-up"),
]
_NORMAL = [
    (r"user[_ ]?(stop|end|ended|done|hangup|goodbye)|complete|completed|finished|done|goodbye|natural|exhausted", "the user's goodbye"),
]


@dataclass
class End:
    """How a call ended: ``side`` is ours (VOID), agent (a NO for what was left), normal (the user ended it) or
 unknown (no reason recorded; treated as the agent's side)."""
    side: str
    reason: str
    words: str
    t_s: Optional[float] = None

    @property
    def void(self) -> bool:
        return self.side == OURS

    def at(self) -> str:
        """'the time cap (600.0 s)': the words a page shows after "the call ended at"."""
        return self.words + (" (%.1f s)" % self.t_s if self.t_s is not None else "")

    def as_dict(self) -> dict:
        return dict(asdict(self), void=self.void)


def classify_end(reason: Any, *, fatal: bool = False, detail: Any = None, t_s: Optional[float] = None) -> End:
    """Classify one call's end reason. ``fatal`` (the world's own fatal or infrastructure flag) forces our side;
 ``detail`` (an error text, a status) is read too, our side first."""
    r = str(reason or "").strip()
    text = re.sub(r"[_\-/]+", " ", " ".join(str(x) for x in (r, detail or "") if x)).lower()
    if fatal:
        return End(OURS, r or "fatal", _first(_OURS, text) or "a fatal error in our code", t_s)
    w = _first(_OURS, text)
    if w:
        return End(OURS, r, w, t_s)
    w = _first(_AGENT, text)
    if w:
        return End(AGENT, r, w, t_s)
    w = _first(_NORMAL, text)
    if w:
        return End(NORMAL, r, w, t_s)
    return End(UNKNOWN, r, ("an unrecognised end (%s)" % r) if r else "an unrecorded end", t_s)


def _first(rules: list, text: str) -> Optional[str]:
    for rx, words in rules:
        if text and re.search(rx, text):
            return words
    return None


@dataclass
class Item:
    id: str
    kind: str                 # "stage" or "cue"
    verdict: str              # yes, no, n/a
    not_reached: bool = False
    note: str = ""
    name: Optional[str] = None
    extra: dict = field(default_factory=dict)

    @property
    def counted(self) -> bool:
        return self.verdict in (YES, NO)


def not_reached_note(end: End, kind: str) -> str:
    return "not reached: the call ended at %s before this %s" % (end.at(), "stage" if kind == "stage" else "cue")


def item(id: str, kind: str, *, applies: Optional[bool] = True, reached: Optional[bool] = True,
         passed: Optional[bool] = None, end: Optional[End] = None, note: str = "", name: Optional[str] = None,
         **extra: Any) -> dict:
    """One stage or rubric under the rule: n/a only when ``applies`` is False (genuinely conditional); a no with the
 "not reached" note when ``reached`` is False; else yes when ``passed``, no otherwise (``passed`` None counts as no
 here; a world that holds an item undecided passes that to ``reach_block`` as a void reason)."""
    if kind not in ("stage", "cue"):
        raise ValueError("kind is stage or cue, not %r" % kind)
    if applies is False:
        return asdict(Item(id, kind, NA, False, note or "n/a: not part of this task", name, extra))
    if reached is False:
        nr = not_reached_note(end or classify_end(None), kind)
        own = re.sub(r"^not reached:\s*", "", note or "")
        return asdict(Item(id, kind, NO, True, nr + ("; " + own if own else ""), name, extra))
    return asdict(Item(id, kind, YES if passed else NO, False, note, name, extra))


def headline(items: Iterable[dict], empty_rubrics: bool = False) -> dict:
    """The three yes/no answers of one call over the full count of its items (an unreached one is a no)."""
    items = list(items)
    st = [i for i in items if i["kind"] == "stage"]
    cu = [i for i in items if i["kind"] == "cue" and i["verdict"] in (YES, NO)]
    all_st = bool(st) and all(i["verdict"] == YES for i in st)
    all_cu = all(i["verdict"] == YES for i in cu) if cu else empty_rubrics
    return {"all_stages": all_st, "all_rubrics": all_cu, "both": all_st and all_cu,
            "stages_held": sum(i["verdict"] == YES for i in st), "stages": len(st),
            "rubrics_yes": sum(i["verdict"] == YES for i in cu), "rubrics": len(cu),
            "rubrics_na": [i["id"] for i in items if i["kind"] == "cue" and i["verdict"] == NA],
            "not_reached": [i["id"] for i in items if i.get("not_reached")]}


def reach_block(end: End, items: Iterable[dict], void_reasons: Iterable[str] = (), empty_rubrics: bool = False) -> dict:
    """The record's ``reach`` block: the rule, the end, void and why, every item, and the headline."""
    items = list(items)
    why = [str(x) for x in void_reasons if x]
    if end.void:
        why.insert(0, "our side ended the call: %s (%s)" % (end.words, end.reason or "no reason recorded"))
    return {"rule": RULE, "end": end.as_dict(), "void": bool(why), "void_reasons": why, "items": items,
            "empty_rubrics": bool(empty_rubrics), "headline": headline(items, empty_rubrics)}


def rates(blocks: Iterable[Optional[dict]]) -> dict:
    """Rates over calls: void calls are left out (and listed), every other call counts all its stages and applicable
 rubrics, an unreached one as a no. Each rate is [yes, of]."""
    out = {"rule": RULE, "calls": 0, "void": 0, "counted": 0, "all_stages": [0, 0], "all_rubrics": [0, 0],
           "both": [0, 0], "stage_items": [0, 0], "rubric_items": [0, 0], "not_reached_no": 0, "na": 0,
           "void_reasons": {}}
    for b in blocks:
        if not b:
            continue
        out["calls"] += 1
        if b.get("void"):
            out["void"] += 1
            for w in b.get("void_reasons") or ["(no reason)"]:
                k = re.sub(r"\s+", " ", str(w))[:90]
                out["void_reasons"][k] = out["void_reasons"].get(k, 0) + 1
            continue
        out["counted"] += 1
        h = b["headline"]
        for k in ("all_stages", "all_rubrics", "both"):
            out[k][0] += bool(h[k])
            out[k][1] += 1
        out["stage_items"][0] += h["stages_held"]
        out["stage_items"][1] += h["stages"]
        out["rubric_items"][0] += h["rubrics_yes"]
        out["rubric_items"][1] += h["rubrics"]
        out["not_reached_no"] += len(h["not_reached"])
        out["na"] += len(h["rubrics_na"])
    return out


def frac(pair: list) -> str:
    k, n = pair
    return "%d/%d (%.0f%%)" % (k, n, 100.0 * k / n) if n else "-"


# ------------------------------------------------------------------ the gate (harness/tests/test_reach_rule_all_worlds.py)
_NR_TEXT = re.compile(r"^\W*(n/a|not applicable)?[,:;\s]*(not|never) reached|\b(n/a|not applicable),? (not|never) reached", re.I)


def check_block(block: dict) -> list:
    """Problems with one ``reach`` block: an unreached item shown as n/a, an n/a whose note says it was not reached,
 a void call without a reason, a headline that does not match its items."""
    bad = []
    if block.get("rule") != RULE:
        bad.append("rule is %r, not %s" % (block.get("rule"), RULE))
    for i in block.get("items") or []:
        if i.get("not_reached") and i.get("verdict") != NO:
            bad.append("%s: not reached but %r (an unreached item is a no)" % (i.get("id"), i.get("verdict")))
        if i.get("verdict") == NA and _NR_TEXT.search(str(i.get("note") or "")):
            bad.append("%s: n/a with a not-reached note %r" % (i.get("id"), str(i.get("note"))[:80]))
    if block.get("void") and not block.get("void_reasons"):
        bad.append("void without a reason")
    if (block.get("end") or {}).get("side") == OURS and not block.get("void"):
        bad.append("our side ended the call but it is not void")
    h = headline(block.get("items") or [], bool(block.get("empty_rubrics")))
    for k in ("all_stages", "all_rubrics", "both", "stages_held", "rubrics_yes", "rubrics"):
        if (block.get("headline") or {}).get(k) != h[k]:
            bad.append("headline %s is %r, its items give %r" % (k, (block.get("headline") or {}).get(k), h[k]))
    return bad


# ------------------------------------------------------------------ pages
def mark(i: Optional[dict]) -> str:
    """One item as a page mark: a tick, a cross (an unreached one with its note), or n/a; the note on hover."""
    if not i:
        return "<span class=na>-</span>"
    t = html.escape(str(i.get("note") or ""), quote=True)
    if i["verdict"] == YES:
        return "<b class=y title=\"%s\">&#10003;</b>" % t
    if i["verdict"] == NO:
        return "<span class=n title=\"%s\">&#10007;%s</span>" % (t, "<small>not reached</small>" if i.get("not_reached") else "")
    return "<span class=na title=\"%s\">n/a</span>" % t


def void_flag(block: Optional[dict]) -> str:
    if not block or not block.get("void"):
        return ""
    return "<span class=void title=\"%s\">VOID</span>" % html.escape("; ".join(block.get("void_reasons") or []), quote=True)


__all__ = ["RULE", "DEFAULTS", "End", "classify_end", "item", "not_reached_note", "headline", "reach_block", "rates",
           "frac", "check_block", "mark", "void_flag", "AGENT", "OURS", "NORMAL", "UNKNOWN", "YES", "NO", "NA"]
