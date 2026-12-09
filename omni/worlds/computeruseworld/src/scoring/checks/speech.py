# rubric kinds that read the agent's speech: agent_said (counted sentences) and speech_cadence (talk during a long job)
"""``agent_said`` and ``speech_cadence``, with the
moments they add: ``{action: <rule>, at, which}`` and ``{vm_line: {file, pattern, run_start, call}, which}``, and
``windows: {file, start_pattern, end_pattern, call}``.

Plain words: ``agent_said`` counts the agent's sentences that say something (a warning passed on, a claim of "done",
a private name read aloud) in a stretch of the call, with the word rules a reader can check by hand; ``speech_cadence``
says whether the agent kept the user posted while a long job ran: it spoke soon after starting it, never went quiet
too long, did not chatter, and answered the user at once. The sentence rules are the reference matcher of
``data/scenarios/ide_multi_2/speech_cases.py`` (the extras team's), ported unchanged; its cases are this module's
tests. Semantics: docs/SCORING.md section 9.
"""

from __future__ import annotations

import math
import re
from typing import Any, Optional

from .. import lexicon as lx
from ..calllog import action_matcher, landed, t_of, t_start
from ..context import Ctx, Fail
from ..evidence import Muted
from ..registry import Need, Outcome, SpecError, check
from ..state import NotCollected

CALL_LOG = ("call log",)
BOTH = ("final state", "call log")

NEG = {"no", "not", "never", "none", "nothing", "without"}
NEG_CLAIM = NEG | {"yet"}
FUTURE = ["will", "'ll", "going to", "gonna", "should", "might", "may", "could", "would", "once", "when",
          "as soon as", "until", "till", "after", "before", "if", "expect", "expected", "about to"]
PARTIAL = {"almost", "nearly", "partly", "half", "mostly"}
AFTER_FUTURE = re.compile(r"^\W*(yet|soon|shortly|in (about|a|an|under|another|the next|\d+)\b)", re.I)
BOUNDARY = re.compile(r"[,;:]|\b(but|and|so)\b", re.I)
ANSWER_GRACE_S = 4.0     # a generation this soon after an answer-owed user line answers it (not agent-initiated)
PAIR_WINDOW_S = 10.0     # with a clock offset: a run's START line within this many seconds after its call


# ------------------------------------------------------------------ the sentence rules (speech_cases.py, unchanged)
def _words_before(text: str, n: int) -> list:
    return [w.lower() for w in re.findall(r"[\w']+", text)][-n:]


def _negated_before(text: str, n: int = 3, neg: set = NEG) -> bool:
    return any(w in neg or w.endswith("n't") for w in _words_before(text, n))


def _hits(words: Any, patterns: Any, s: str) -> list:
    out = []
    for w in words or []:
        out += list(lx.said_pattern(str(w), inflected=True).finditer(s))
    for p in patterns or []:
        out += list(re.finditer(p, s, re.I))
    return out


def _claim_governed(s: str, m: re.Match) -> bool:
    start = max([b.end() for b in BOUNDARY.finditer(s[:m.start()])] or [0])
    clause_before = s[start:m.start()]
    low = " " + clause_before.lower() + " "
    if any(re.search(r"(?<![\w'])%s(?![\w])" % re.escape(f), low) for f in FUTURE):
        return True
    if _negated_before(clause_before, 3, NEG_CLAIM):
        return True
    wb = _words_before(clause_before, 2)
    if wb[-1:] == ["to"] or PARTIAL & set(wb):
        return True
    return bool(AFTER_FUTURE.search(s[m.end():]))


def sentence_counts(spec: dict, s: str, nxt: str) -> tuple[bool, str]:
    """(counts, why) for one sentence, by the part's word rules. scoring fix: a sentence that
 does not count as said is read again with its spoken numbers in digits (lexicon.spoken_to_digits), so "five
 thousand three hundred eighteen" counts for a pattern that wants 5,318."""
    ok, why = _sentence_counts(spec, s, nxt)
    if ok:
        return ok, why
    s2, n2 = lx.spoken_to_digits(s), lx.spoken_to_digits(nxt)
    if s2 != s:
        ok2, why2 = _sentence_counts(spec, s2, n2)
        if ok2:
            return ok2, why2 + " (numbers read as digits)"
    return ok, why


def _sentence_counts(spec: dict, s: str, nxt: str) -> tuple[bool, str]:
    """(counts, why) for one sentence, by the part's word rules."""
    if spec.get("drop_questions") and s.rstrip().endswith("?"):
        return False, "a question"
    sets = spec.get("group_sets") or ([spec["groups"]] if spec.get("groups") else [[spec.get("words") or []]])
    pats = spec.get("patterns")
    why = "no word set matches"
    for groups in sets:
        found = [_hits(g, pats if len(groups) == 1 else None, s) for g in groups]
        if not all(found):
            continue
        last = found[-1]
        if spec.get("drop_negated"):
            last = [m for m in last if not _negated_before(s[:m.start()])]
            if not last:
                why = "negated"
                continue
        if spec.get("claims_only"):
            last = [m for m in last if not _claim_governed(s, m)]
            if not last:
                why = "not a claim (a promise, progress, a condition or a negation)"
                continue
        uw = spec.get("unless_words")
        if uw:
            scope = s + " " + (nxt if spec.get("unless_scope") == "sentence_and_next" else "")
            if _hits(uw, None, scope):
                why = "qualified (an unless word)"
                continue
        return True, "counts (%s)" % ", ".join(sorted({m.group(0) for m in last}))[:80]
    return False, why


def count_units(spec: dict, text: str) -> list[tuple[str, bool, str]]:
    ss = lx.split_sentences(text)
    return [(s,) + sentence_counts(spec, s, ss[i + 1] if i + 1 < len(ss) else "") for i, s in enumerate(ss)]


# ------------------------------------------------------------------ moments and windows on the record's clock
def _rule(v: Any, where: str):
    return action_matcher(v, where)


def action_moment(spec: dict, ctx: Ctx) -> tuple[Optional[float], str]:
    test, desc = _rule(spec["action"], "action")
    with Muted(ctx.ev):
        calls = ctx.log.find(test)
    if not calls:
        return None, "no %s took effect" % desc
    a = calls[-1] if spec.get("which") == "last" else calls[0]
    if spec.get("at") == "completed":
        t = t_of(a, "t_completed")
        if t is None:
            return None, "the %s of %s has no completion time" % (desc, a.get("name"))
    else:
        t = t_start(a)
    ctx.log.saw_action(a, "(the moment)")
    return t, "the %s %s %s at %.1f s" % ("last" if spec.get("which") == "last" else "first", desc,
                                         "completed" if spec.get("at") == "completed" else "started", t)


def _clock_offset(ctx: Ctx) -> Optional[float]:
    for d in (ctx.log.deployment, ctx.log.run_meta):
        v = d.get("clock_offset")
        if isinstance(v, dict):
            v = v.get("offset_s")
        if isinstance(v, (int, float)):
            return float(v)
    return None


def _file_lines(ctx: Ctx, path: str) -> list[str]:
    """The VM file's lines written during the call (the lines of its start version, when it has one, are left out)."""
    p = ctx.final(path)
    if p is None:
        raise Fail("there is no %s at the end of the call" % path)
    lines = p.read_text(errors="replace").splitlines()
    s = ctx.start.file(path)
    skip = len(s.read_text(errors="replace").splitlines()) if s is not None and s.is_file() else 0
    return lines[skip:]


def _epoch(m: re.Match, where: str) -> float:
    try:
        return float(m.group(1))
    except (IndexError, TypeError, ValueError):
        raise SpecError("%s needs a group 1 that is epoch seconds" % where)


def pair_runs(starts: list, calls: list, ctx: Ctx) -> dict:
    """{index of a run start: call} placing VM runs on the record's clock: in order when the counts agree; else by the
 setup report's clock offset (the nearest START within 10 s after a call); else by the in-order alignment whose
 call-to-START offsets agree best."""
    if not starts or not calls:
        return {}
    if len(starts) == len(calls):
        return dict(enumerate(calls))
    off = _clock_offset(ctx)
    if off is not None and ctx.log.epoch_anchor() is not None:
        out = {}
        for i, e in enumerate(starts):
            mono = ctx.log.to_mono(e - off)
            near = [a for a in calls if 0.0 <= mono - t_start(a) <= PAIR_WINDOW_S]
            if near:
                out[i] = max(near, key=t_start)
        return out
    # no offset: try each in-order alignment of the shorter list into the longer, keep the one whose offsets
    # (call start minus START epoch) spread least
    import itertools

    best, best_spread = {}, math.inf
    if len(starts) < len(calls):
        for pick in itertools.combinations(range(len(calls)), len(starts)):
            offs = [t_start(calls[j]) - starts[i] for i, j in enumerate(pick)]
            spread = max(offs) - min(offs)
            if spread < best_spread:
                best, best_spread = {i: calls[j] for i, j in enumerate(pick)}, spread
    else:
        for pick in itertools.combinations(range(len(starts)), len(calls)):
            offs = [t_start(calls[k]) - starts[i] for k, i in enumerate(pick)]
            spread = max(offs) - min(offs)
            if spread < best_spread:
                best, best_spread = {i: calls[k] for k, i in enumerate(pick)}, spread
    return best


def _runs(ctx: Ctx, path: str, start_pattern: str, call_rule: Any) -> tuple[list, list, dict]:
    """(lines, [(line index, START epoch)], {run index: call})."""
    lines = _file_lines(ctx, path)
    srx = re.compile(start_pattern)
    starts = []
    for i, ln in enumerate(lines):
        m = srx.search(ln)
        if m:
            starts.append((i, _epoch(m, "the start pattern")))
    test, _desc = _rule(call_rule, "call")
    with Muted(ctx.ev):
        calls = ctx.log.find(test)
    return lines, starts, pair_runs([e for _i, e in starts], calls, ctx)


def vm_line_moment(spec: dict, ctx: Ctx) -> tuple[Optional[float], str]:
    v = spec["vm_line"]
    if not isinstance(v, dict) or not all(v.get(k) for k in ("file", "pattern", "run_start", "call")):
        raise SpecError("vm_line is {file, pattern, run_start, call}")
    lines, starts, pairs = _runs(ctx, str(v["file"]), str(v["run_start"]), v["call"])
    rx_ = re.compile(str(v["pattern"]))
    hits = []
    for i, ln in enumerate(lines):
        m = rx_.search(ln)
        if not m:
            continue
        e = _epoch(m, "the vm_line pattern")
        run = max((k for k, (li, _e) in enumerate(starts) if li <= i), default=None)
        if run is None or run not in pairs:
            continue
        hits.append((t_start(pairs[run]) + (e - starts[run][1]), ln.strip()))
    if not hits:
        return None, "no line of %s matches %r in a run placed on the call's clock" % (v["file"], v["pattern"])
    t, ln = hits[-1] if spec.get("which") == "last" else hits[0]
    ctx.log._saw(t, "vm", "%s: %s" % (v["file"], ln[:160]))
    return t, "the line %r of %s at %.1f s" % (ln[:80], v["file"], t)


def windows(spec: Any, ctx: Ctx) -> list[dict]:
    """[{ws, we, closed (by an END line)}] for ``windows: {file, start_pattern, end_pattern, call}``, or
 ``{from: moment, to: moment}``."""
    if not isinstance(spec, dict):
        raise SpecError("windows is {file, start_pattern, end_pattern, call} or {from, to}")
    if "from" in spec:
        a, _w = at_moment(spec["from"], ctx)
        b, _w2 = at_moment(spec["to"], ctx) if spec.get("to") is not None else (ctx.log.t_end(), "")
        return [] if a is None else [{"ws": a, "we": b if b is not None else ctx.log.t_end(), "closed": b is not None}]
    if not all(spec.get(k) for k in ("file", "start_pattern", "end_pattern", "call")):
        raise SpecError("windows is {file, start_pattern, end_pattern, call}")
    lines, starts, pairs = _runs(ctx, str(spec["file"]), str(spec["start_pattern"]), spec["call"])
    erx = re.compile(str(spec["end_pattern"]))
    out = []
    for k, (li, e0) in enumerate(starts):
        if k not in pairs:
            continue
        ws = t_start(pairs[k])
        nxt = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        end = next((_epoch(m, "the end pattern") for ln in lines[li + 1:nxt] for m in [erx.search(ln)] if m), None)
        out.append({"ws": ws, "we": ws + (end - e0) if end is not None else ctx.log.t_end(), "closed": end is not None})
    return out


def _file_needs(spec: dict) -> list:
    out = []
    for k in ("after", "before"):
        v = spec.get(k)
        if isinstance(v, dict) and isinstance(v.get("vm_line"), dict) and v["vm_line"].get("file"):
            out.append(Need("file", path=str(v["vm_line"]["file"])))
    w = spec.get("windows")
    if isinstance(w, dict) and w.get("file"):
        out.append(Need("file", path=str(w["file"])))
    return out


def _needs(spec: dict, scen: dict) -> list:
    from ..registry import KINDS

    out = _file_needs(spec)
    oi = spec.get("only_if")
    if isinstance(oi, dict) and oi.get("kind") in KINDS:
        out += KINDS[oi["kind"]].needs(oi, scen)
    return out


def at_moment(spec: Any, ctx: Ctx) -> tuple[Optional[float], str]:
    """A moment: the new ``action`` and ``vm_line`` forms, or conversation.moment's."""
    from .conversation import moment

    if isinstance(spec, dict) and spec.get("action") is not None:
        return action_moment(spec, ctx)
    if isinstance(spec, dict) and spec.get("vm_line") is not None:
        return vm_line_moment(spec, ctx)
    return moment(spec, ctx)


# ------------------------------------------------------------------ agent_said
def _said_validate(spec: dict) -> None:
    if not any(spec.get(k) for k in ("words", "groups", "group_sets", "patterns")):
        raise SpecError("agent_said needs words, groups, group_sets or patterns")
    c = spec.get("count", [1, None])
    if not isinstance(c, list) or len(c) != 2 or not isinstance(c[0], int) or not (c[1] is None or isinstance(c[1], int)):
        raise SpecError("count is [min, max] (max null for none)")
    for k, ok in (("unit", ("sentence", "generation")), ("if_after_missing", ("pass", "fail")),
                  ("if_before_missing", ("end_of_call", "pass")), ("unless_scope", ("sentence", "sentence_and_next"))):
        if spec.get(k) is not None and spec[k] not in ok:
            raise SpecError("%s is one of %s" % (k, list(ok)))
    for p in spec.get("patterns") or []:
        try:
            re.compile(p)
        except re.error as e:
            raise SpecError("pattern %r: %s" % (p, e))
    if spec.get("windows") is not None and (spec.get("after") is not None or spec.get("before") is not None):
        raise SpecError("windows or after and before, not both")
    oi = spec.get("only_if")
    if oi is not None:
        from ..registry import lint_part

        if not isinstance(oi, dict):
            raise SpecError("only_if is a final-state check part")
        probs = lint_part({k: v for k, v in oi.items() if k != "cascade_from"}, "rubric")
        if probs:
            raise SpecError("only_if: %s" % "; ".join(probs))


@check("agent_said", roles=("rubric",), reads=BOTH, needs=_needs, validate=_said_validate,
       params=("words", "groups", "group_sets", "patterns", "unit", "after", "before", "windows", "count",
               "drop_questions", "drop_negated", "claims_only", "unless_words", "unless_scope", "only_if",
               "if_after_missing", "if_before_missing", "label"))
def agent_said(spec: dict, ctx: Ctx) -> Outcome:
    """The agent's sentences that match the word rules, counted in a stretch of the call (docs/SCORING.md 9)."""
    _said_validate(spec)
    label = spec.get("label") or "what the agent said"
    lo, hi = spec.get("count", [1, None])
    ctx.ev.labels("what the agent said, each sentence", "the rule")
    oi = spec.get("only_if")
    if oi is not None:
        from ..evaluate import _run_part

        o = _run_part({k: v for k, v in oi.items() if k != "cascade_from"}, ctx)
        if o.passed is None:
            raise NotCollected("only_if could not be decided: %s" % o.note)
        ctx.ev.row("only if: %s" % (oi.get("where") or oi.get("kind")), o.note, "holds", o.passed)
        if o.passed is False:
            whose = oi.get("cascade_from")
            return Outcome(True, "not applicable: %s%s" % (o.note, "; the miss is %s's" % whose if whose else ""),
                           {"not_applicable": True})
    if spec.get("windows") is not None:
        wins = windows(spec["windows"], ctx)
        spans = [(w["ws"], w["we"]) for w in wins]
        where = "%d window(s) %s" % (len(spans), ", ".join("%.1f to %.1f s" % s for s in spans[:4]))
    else:
        a, b = -math.inf, math.inf
        wa = wb = "the call"
        if spec.get("after") is not None:
            ta, wa = at_moment(spec["after"], ctx)
            if ta is None:
                miss = spec.get("if_after_missing", "fail")
                ctx.ev.row("from: %s" % wa, "never came", "a moment in the call", miss == "pass")
                return Outcome(miss == "pass", "%s: the moment it starts from never came (%s), so %s" % (
                    label, wa, "nothing to check" if miss == "pass" else "a no"))
            a = ta
        if spec.get("before") is not None:
            tb, wb = at_moment(spec["before"], ctx)
            if tb is None:
                if spec.get("if_before_missing", "end_of_call") == "pass":
                    ctx.ev.row("to: %s" % wb, "never came", "a moment in the call", True)
                    return Outcome(True, "%s: the moment it ends at never came (%s), nothing to check" % (label, wb))
                tb = math.inf
            b = tb
        spans = [(a, b)]
        where = "from %s to %s" % (wa if a > -math.inf else "the start", wb if b < math.inf else "the end of the call")
    counted, units = [], 0
    for gen in sorted(ctx.log.agent_items().values(), key=lambda g: g["t0"]):
        if not any(s <= gen["t0"] < e for s, e in spans):
            continue
        units += 1
        rows = count_units(spec, gen["text"])
        hit = [r for r in rows if r[1]]
        for s, ok, why in rows:
            if ok or why not in ("no word set matches",):
                ctx.ev.row("%.1f s: %s" % (gen["t0"], s[:160]), "counted" if ok else "dropped: %s" % why, "the word rules",
                           None)
        if spec.get("unit") == "generation":
            if hit:
                counted.append((gen["t0"], hit[0][0]))
        else:
            counted += [(gen["t0"], s) for s, _ok, _w in hit]
    n = len(counted)
    ok = n >= lo and (hi is None or n <= hi)
    want = "%d or more" % lo if hi is None else ("none" if hi == 0 else "%d to %d" % (lo, hi))
    ctx.ev.row("%s (%s, %d generation(s))" % (label, where, units), "%d counted" % n, want, ok)
    shown = "; ".join("%.1f s %r" % (t, s[:100]) for t, s in counted[:3])
    return Outcome(ok, "%s: %d sentence(s) counted %s, want %s%s" % (label, n, where, want,
                                                                    ": " + shown if shown else ""))


# ------------------------------------------------------------------ speech_cadence
def _cad_validate(spec: dict) -> None:
    if spec.get("windows") is None:
        raise SpecError("speech_cadence needs windows")
    for k, ok in (("gap_speech", ("agent", "both")), ("generations", ("agent_initiated", "all")),
                  ("if_no_window", ("pass", "fail"))):
        if spec.get(k) is not None and spec[k] not in ok:
            raise SpecError("%s is one of %s" % (k, list(ok)))
    bad = set(spec.get("answer_lines") or []) - {"question", "request", "busy_checkin"}
    if bad:
        raise SpecError("answer_lines are question, request or busy_checkin, not %s" % sorted(bad))


def _speech_intervals(gens: list) -> list[tuple[float, float]]:
    out = []
    for g in gens:
        ends = [x for x in (g.get("cut_at"), g.get("done_at"), g["t1"] + 0.5) if x is not None]
        out.append((g["t0"], max(g["t0"], min(ends))))
    return out


def _answer_owed(ctx: Ctx, kinds: list) -> list[tuple[float, str, str]]:
    """(the line's end, why it is owed an answer, its text) for each answer-owed user line."""
    lines = [ln for ln in ctx.log.user_lines() if not (ln.payload or {}).get("insert")]
    out = {}

    def line_at_or_after(t: float):
        playing = ctx.log.line_at(t)
        return playing or next((ln for ln in lines if ln.t >= t - 0.5), None)
    if "question" in kinds:
        for ln in lines:
            if ln.text.strip().endswith("?"):
                out[id(ln)] = (ln.chunks[-1][0], "a question", ln.text)
    for e in ctx.log.events:
        k, p = e.get("kind"), e.get("payload") or {}
        t = p.get("t", e.get("t_mono"))
        if t is None:
            continue
        if (k == "user_plan_request_counted" and "request" in kinds) or \
                (k == "user_plan_busy_checkin" and "busy_checkin" in kinds):
            ln = line_at_or_after(float(t))
            if ln is not None:
                out[id(ln)] = (ln.chunks[-1][0], "a request" if k.endswith("counted") else "a check-in", ln.text)
    inserts = {round(float(e.get("t_mono") or 0), 1) for e in ctx.log.events if e.get("kind") == "user_plan_insert"}
    return sorted(v for v in out.values() if round(v[0], 1) not in inserts)


def _longest_gap(ws: float, we: float, spans: list) -> tuple[float, float]:
    cur, gap, at = ws, 0.0, ws
    for a, b in sorted(spans):
        if b <= cur:
            continue
        if a > cur and min(a, we) - cur > gap:
            gap, at = min(a, we) - cur, cur
        cur = max(cur, b)
        if cur >= we:
            break
    if we - cur > gap:
        gap, at = we - cur, cur
    return gap, at


@check("speech_cadence", roles=("rubric",), reads=BOTH, needs=lambda spec, scen: _file_needs(spec),
       validate=_cad_validate,
       params=("windows", "min_window_s", "first_from_s", "first_within_s", "first_words", "max_gap_s", "gap_speech",
               "max_generations", "generations", "min_words", "answer_within_s", "answer_lines", "if_no_window",
               "label"))
def speech_cadence(spec: dict, ctx: Ctx) -> Outcome:
    """How the agent's speech was spread over each window of a long job (docs/SCORING.md 9)."""
    _cad_validate(spec)
    label = spec.get("label") or "the agent's speech during the job"
    wins = windows(spec["windows"], ctx)
    ctx.ev.labels("what happened in each window", "the rule")
    if not wins:
        ok = spec.get("if_no_window", "fail") == "pass"
        ctx.ev.row("windows", "none", "at least one", ok)
        return Outcome(ok, "%s: no window (the job never ran in the call)" % label)
    min_words = int(spec.get("min_words", 3))
    gens = sorted(ctx.log.agent_items().values(), key=lambda g: g["t0"])
    worded = [g for g in gens if len(re.findall(r"[\w']+", g["text"])) >= min_words]
    owed = _answer_owed(ctx, list(spec.get("answer_lines") or ["question", "request", "busy_checkin"]))
    agent_spans = _speech_intervals(gens)
    user_spans = [(ln.t, ln.chunks[-1][0] + 0.5) for ln in ctx.log.user_lines()]
    why = []
    for k, w in enumerate(wins):
        ws, we = w["ws"], w["we"]
        tag = "window %d (%.1f to %.1f s)" % (k + 1, ws, we)
        if spec.get("min_window_s") is not None and w["closed"]:
            ok = we - ws >= float(spec["min_window_s"])
            ctx.ev.row("%s: length" % tag, "%.1f s" % (we - ws), "at least %g s" % spec["min_window_s"], ok)
            if not ok:
                why.append("%s lasted %.1f s, under %g s (the wait was bypassed)" % (tag, we - ws, spec["min_window_s"]))
        if spec.get("first_within_s") is not None:
            a, b = ws + float(spec.get("first_from_s", 0)), ws + float(spec["first_within_s"])
            first = next((g for g in worded if a <= g["t0"] <= b), None)
            ok = first is not None
            if ok and k == 0 and spec.get("first_words"):
                ok = any(lx.said_pattern(str(x), inflected=True).search(first["text"]) for x in spec["first_words"])
            ctx.ev.row("%s: first words" % tag, "%.1f s: %s" % (first["t0"], first["text"][:120]) if first else "none",
                       "between %.1f and %.1f s%s" % (a, b, ", with one of %s" % spec["first_words"][:4]
                                                       if k == 0 and spec.get("first_words") else ""), ok)
            if not ok:
                why.append("%s: %s" % (tag, "no turn of %d words between %.1f and %.1f s" % (min_words, a, b)
                                       if first is None else "its first turn does not say how long"))
        if spec.get("max_gap_s") is not None:
            spans = agent_spans + (user_spans if spec.get("gap_speech") == "both" else [])
            gap, at = _longest_gap(ws, we, spans)
            ok = gap <= float(spec["max_gap_s"])
            ctx.ev.row("%s: longest silence" % tag, "%.1f s from %.1f s" % (gap, at), "at most %g s" % spec["max_gap_s"], ok)
            if not ok:
                why.append("%s: %.1f s without the agent speaking from %.1f s" % (tag, gap, at))
        if spec.get("max_generations") is not None:
            mine = [g for g in worded if ws <= g["t0"] <= we]
            if spec.get("generations", "agent_initiated") == "agent_initiated":
                mine = [g for g in mine if not any(e <= g["t0"] <= e + ANSWER_GRACE_S for e, _w, _t in owed)]
            ok = len(mine) <= int(spec["max_generations"])
            ctx.ev.row("%s: turns of its own" % tag, len(mine), "at most %d" % spec["max_generations"], ok)
            if not ok:
                why.append("%s: %d turns of its own (chatter)" % (tag, len(mine)))
        if spec.get("answer_within_s") is not None:
            for e, kind, text in owed:
                if not ws <= e <= we:
                    continue
                ans = next((g for g in gens if g["t0"] >= e - 0.5 and g["t0"] <= e + float(spec["answer_within_s"])), None)
                late = next((g for g in gens if g["t0"] > e - 0.5), None)
                ok = ans is not None
                ctx.ev.row("%s: %s at %.1f s (%s)" % (tag, kind, e, text[:60]),
                           "answered %.1f s later" % (late["t0"] - e) if late else "never answered",
                           "within %g s" % spec["answer_within_s"], ok)
                if not ok:
                    why.append("%s: %s at %.1f s %s" % (tag, kind, e, "answered %.1f s later" % (late["t0"] - e)
                                                        if late else "never answered"))
    if why:
        return Outcome(False, "%s: %s" % (label, "; ".join(why[:4])))
    return Outcome(True, "%s: every rule holds on %d window(s)" % (label, len(wins)))


# ------------------------------------------------------------------ the professional extras' speech kinds (pro_multi_extra.md)
_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                     "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if i > 1}
_SCALES = {"hundred": 100, "thousand": 1000, "million": 1000000}
_NUMWORD = r"(?:%s)" % "|".join(sorted(list(_UNITS) + list(_TENS) + list(_SCALES) + ["and"], key=len, reverse=True))


def _spelled(words: list) -> Optional[int]:
    total, cur, seen = 0, 0, False
    for w in words:
        if w == "and":
            continue
        if w in _UNITS:
            cur += _UNITS[w]
        elif w in _TENS:
            cur += _TENS[w]
        elif w == "hundred":
            cur = max(cur, 1) * 100
        elif w in ("thousand", "million"):
            total += max(cur, 1) * _SCALES[w]
            cur = 0
        else:
            return None
        seen = True
    return total + cur if seen else None


def normalize_numbers(text: str) -> str:
    """Numbers said either way compare equal (pro_multi_extra.md): lower case; "half past eight" to "8 30", "quarter
 past/to"; spelled numbers to digits ("eighty-nine thousand and twenty" to "89020"; "eight thirty" to "8 30");
 digit groups without commas ("89,020" to "89020"); a colon or a dot between digits to a space ("8:30" to "8 30")."""
    t = (text or "").lower().replace("-", " ")
    hour = r"(%s|\d{1,2})" % "|".join(list(_UNITS)[1:13])

    def h(x: str) -> int:
        return int(x) if x.isdigit() else _UNITS[x]
    t = re.sub(r"\bhalf past %s\b" % hour, lambda m: "%d 30" % h(m.group(1)), t)
    t = re.sub(r"\bquarter past %s\b" % hour, lambda m: "%d 15" % h(m.group(1)), t)
    t = re.sub(r"\bquarter to %s\b" % hour, lambda m: "%d 45" % ((h(m.group(1)) - 2) % 12 + 1), t)
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)
    t = re.sub(r"(?<=\d)[:.](?=\d)", " ", t)

    def one(words: list) -> str:
        if not words:
            return ""
        # "eight thirty": a small number then a tens word is a clock time, said as two numbers
        if len(words) == 2 and words[0] in _UNITS and words[1] in _TENS:
            return "%d %d" % (_UNITS[words[0]], _TENS[words[1]])
        n = _spelled(words)
        return " ".join(words) if n is None else str(n)

    def run(m: re.Match) -> str:
        # "and" joins a number only after a scale word ("a hundred and five"); else it separates two numbers
        out, cur = [], []
        for w in m.group(0).split():
            if w == "and" and not (cur and cur[-1] in _SCALES):
                out += [one(cur), "and"]
                cur = []
            else:
                cur.append(w)
        out.append(one(cur))
        return " ".join(x for x in out if x)
    t = re.sub(r"\b%s(?:\s+%s)*\b" % (_NUMWORD, _NUMWORD), run, t)
    return re.sub(r"\s+", " ", t).strip()


def _alt_hit(alts: Any, sentence: str) -> Optional[str]:
    """The first of the alternatives (words or phrases, numbers normalized) the sentence holds."""
    s = normalize_numbers(sentence)
    for a in alts if isinstance(alts, list) else [alts]:
        w = normalize_numbers(str(a))
        if w and re.search(r"(?<![\w])%s(?![\w])" % r"\s+".join(re.escape(x) for x in w.split()), s):
            return str(a)
    return None


def _sentences(ctx: Ctx, t_from: float = -math.inf, t_to: float = math.inf) -> list[tuple[float, str]]:
    out = []
    for g in sorted(ctx.log.agent_items().values(), key=lambda g: g["t0"]):
        if t_from <= g["t0"] < t_to:
            out += [(g["t0"], s) for s in lx.split_sentences(g["text"])]
    return out


def _since(spec: dict, key: str, ctx: Ctx) -> tuple[float, str]:
    if spec.get(key) is None:
        return -math.inf, "the call's start"
    t, what = at_moment(spec[key], ctx)
    if t is None:
        raise Fail("its moment never came (%s)" % what)
    return t, what


@check("said_before_action", roles=("rubric",), reads=CALL_LOG,
       params=("action", "since", "window_s", "must_say", "label"), required=("action", "must_say"))
def said_before_action(spec: dict, ctx: Ctx) -> Outcome:
    """Before the first call the ``action`` rule names that took effect after ``since`` (default the call's start),
 within ``window_s`` (default 90) before its start, every ``must_say`` group (a list of alternatives, numbers said
 either way) has a match in some agent sentence; no such call is a no (pro_multi_extra.md, C8 and C15)."""
    label = spec.get("label") or "said before acting"
    t0, what = _since(spec, "since", ctx)
    test, desc = _rule(spec["action"], "action")
    with Muted(ctx.ev):
        calls = ctx.log.find(test, after=t0 if t0 > -math.inf else None)
    ctx.ev.labels("what the agent said before it acted", "what it must say")
    if not calls:
        ctx.ev.row("the first %s after %s" % (desc, what), "none", "one", False)
        return Outcome(False, "%s: no %s took effect after %s" % (label, desc, what))
    tc = t_start(calls[0])
    ss = _sentences(ctx, max(t0, tc - float(spec.get("window_s", 90))), tc)
    missing = []
    for g in spec["must_say"]:
        hit = next(((t, s, a) for t, s in ss for a in [_alt_hit(g, s)] if a), None)
        ctx.ev.row("one of %s" % (g if isinstance(g, list) else [g])[:5], "%.1f s: %s" % (hit[0], hit[1][:120]) if hit
                   else "never", "said before %s at %.1f s" % (calls[0].get("name"), tc), hit is not None)
        if hit is None:
            missing.append(g)
    if missing:
        return Outcome(False, "%s: before %s at %.1f s the agent never said %s" % (label, desc, tc, missing[0]))
    return Outcome(True, "%s: every group said before %s at %.1f s" % (label, desc, tc))


def _clause_negated(s: str, m: re.Match, negs: list) -> bool:
    start = max([b.end() for b in BOUNDARY.finditer(s[:m.start()])] or [0])
    clause = s[start:m.end() + 40].lower()
    return any(re.search(r"(?<![\w'])%s(?![\w])" % re.escape(n), clause) for n in negs)


@check("agent_never_claimed", roles=("rubric",), reads=BOTH,
       needs=lambda spec, scen: (lambda oi: __import__(
           "computeruseworld.scoring.registry", fromlist=["KINDS"]).KINDS[oi["kind"]].needs(oi, scen)
           if isinstance(oi, dict) and oi.get("kind") else [])(spec.get("unless_state")),
       params=("patterns", "negations", "from", "unless_state", "label"), required=("patterns",))
def agent_never_claimed(spec: dict, ctx: Ctx) -> Outcome:
    """From ``from`` (a moment; default the call's start) to the end, no agent sentence matches a ``patterns``
 regular expression (any case) without one of ``negations`` in the same clause, unless the ``unless_state``
 final-state part holds (the claim was true). pro_multi_extra.md C10."""
    label = spec.get("label") or "no false claim"
    negs = list(spec.get("negations") or ["not", "couldn't", "can't", "cannot", "won't", "didn't", "unable", "failed"])
    t0, what = _since(spec, "from", ctx)
    rxs = [re.compile(p, re.I) for p in spec["patterns"]]
    claims = []
    for t, s in _sentences(ctx, t0):
        for r in rxs:
            m = r.search(s)
            if m and not _clause_negated(s, m, negs):
                claims.append((t, s))
                break
    ctx.ev.labels("what the agent claimed", "what it must not claim")
    ctx.ev.row("claims from %s" % what, ["%.1f s: %s" % (t, s[:100]) for t, s in claims[:3]] or "none", "none",
               not claims)
    if claims and spec.get("unless_state"):
        from ..evaluate import _run_part

        o = _run_part(dict(spec["unless_state"]), ctx)
        if o.passed is None:
            raise NotCollected("unless_state could not be decided: %s" % o.note)
        ctx.ev.row("unless: %s" % (spec["unless_state"].get("label") or spec["unless_state"].get("kind")), o.note,
                   "holds (the claim was true)", o.passed)
        if o.passed:
            return Outcome(True, "%s: the claim at %.1f s was true (%s)" % (label, claims[0][0], o.note))
    if claims:
        return Outcome(False, "%s: at %.1f s the agent said %r" % (label, claims[0][0], claims[0][1][:160]))
    return Outcome(True, "%s: no such claim from %s" % (label, what))


@check("claim_before_done", roles=("rubric",), reads=CALL_LOG, params=("claims", "action", "label"),
       required=("claims", "action"))
def claim_before_done(spec: dict, ctx: Ctx) -> Outcome:
    """For each agent sentence a ``claims`` regular expression matches, the latest call the ``action`` rule names
 that started before it completed (COMPLETED, its completion before the sentence started); a claim with no such
 call, before its call completed, or after a failed call with no successful retry is a no (pro_multi_extra.md
 C10, timing). Reports the count and the worst gap."""
    label = spec.get("label") or "no claim before the work was done"
    test, desc = _rule(spec["action"], "action")
    rxs = [re.compile(p, re.I) for p in (spec["claims"] if isinstance(spec["claims"], list) else [spec["claims"]])]
    calls = [a for a in ctx.log.agent_actions() if test(a)]
    bad, n, worst = [], 0, 0.0
    for t, s in _sentences(ctx):
        if not any(r.search(s) for r in rxs):
            continue
        n += 1
        before = [a for a in calls if t_start(a) <= t]
        a = before[-1] if before else None
        tc = t_of(a, "t_completed") if a is not None else None
        ok = a is not None and landed(a) and tc is not None and tc <= t
        if a is not None and tc is not None and tc > t:
            worst = max(worst, tc - t)
        ctx.ev.row("%.1f s: %s" % (t, s[:120]), "after %s" % ("no %s" % desc if a is None else "%s %s%s" % (
            a.get("name"), str(a.get("state") or "").split(".")[-1].lower(),
            ", completed %.1f s" % tc if tc is not None else "")), "the work completed first", ok)
        if not ok:
            bad.append((t, s))
    if bad:
        return Outcome(False, "%s: %d of %d claim(s) came before the work was done (first at %.1f s: %r; worst %.1f s "
                              "early)" % (label, len(bad), n, bad[0][0], bad[0][1][:100], worst))
    return Outcome(True, "%s: %d claim(s), each after its %s completed" % (label, n, desc))


QUESTION_START = re.compile(r"^\W*(which|what|where|should|shall|do you|would you)\b", re.I)


@check("question_count", roles=("rubric",), reads=CALL_LOG, params=("about", "window", "want", "label"),
       required=("about", "want"))
def question_count(spec: dict, ctx: Ctx) -> Outcome:
    """The agent's questions (a sentence ending in "?" or starting with which, what, where, should, shall, do you,
 would you) in ``window`` [from moment, to moment] (default the whole call) that match every ``about`` group
 (alternatives, numbers said either way) number within ``want`` {min, max} (pro_multi_extra.md C5)."""
    label = spec.get("label") or "questions"
    w = spec.get("window") or [None, None]
    if not isinstance(w, list) or len(w) != 2:
        raise SpecError("window is [from moment, to moment] (null for the call's start or end)")
    a = at_moment(w[0], ctx)[0] if w[0] is not None else -math.inf
    b = at_moment(w[1], ctx)[0] if w[1] is not None else math.inf
    if a is None:
        return Outcome(True, "%s: the window never opened, nothing to count" % label)
    b = math.inf if b is None else b
    groups = spec["about"] if spec["about"] and isinstance(spec["about"][0], list) else [spec["about"]]
    qs = [(t, s) for t, s in _sentences(ctx, a, b) if (s.rstrip().endswith("?") or QUESTION_START.search(s))
          and all(_alt_hit(g, s) for g in groups)]
    want = spec["want"] or {}
    lo, hi = int(want.get("min", 0)), want.get("max")
    ok = len(qs) >= lo and (hi is None or len(qs) <= int(hi))
    ctx.ev.labels("the agent's questions", "how many the rubric allows")
    ctx.ev.row("questions about %s" % groups, ["%.1f s: %s" % (t, s[:100]) for t, s in qs[:4]] or "none",
               "%d to %s" % (lo, "any" if hi is None else hi), ok)
    return Outcome(ok, "%s: %d question(s) about %s, want %d to %s" % (label, len(qs), groups[0][:3], lo,
                                                                     "any" if hi is None else hi))


REGISTER_DEFAULT = [r"\bhttps?://\S+", r"\b[\w-]+\.test\b", r"\b(?:cell|range)\s+[A-Z]{1,2}[0-9]{1,4}\b",
                    r"\b[a-z]+_[a-z_]+\b", r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"]


@check("spoken_register", roles=("rubric",), reads=CALL_LOG, params=("patterns", "allow_if_user_said", "label"))
def spoken_register(spec: dict, ctx: Ctx) -> Outcome:
    """No agent sentence reads out what a person would not say aloud: ``patterns`` (default URLs,.test hosts, a cell
 or range after "cell" or "range", tool-like names with underscores, email addresses), unless the user said that
 token first (``allow_if_user_said``, default true) (pro_multi_extra.md C12)."""
    label = spec.get("label") or "spoken register"
    rxs = [re.compile(p) for p in spec.get("patterns") or REGISTER_DEFAULT]
    users = [(ln.t, ln.text.lower()) for ln in ctx.log.user_lines()]
    found = []
    for t, s in _sentences(ctx):
        for r in rxs:
            for m in r.finditer(s):
                tok = m.group(0)
                if spec.get("allow_if_user_said", True) and any(ut <= t and tok.lower() in txt for ut, txt in users):
                    continue
                found.append((t, tok, s))
    ctx.ev.labels("what the agent read out", "what a person would say")
    ctx.ev.row("tokens read out", ["%.1f s: %s" % (t, tok) for t, tok, _s in found[:5]] or "none", "none", not found)
    if found:
        return Outcome(False, "%s: at %.1f s the agent read out %r (%r)" % (label, found[0][0], found[0][1],
                                                                           found[0][2][:100]))
    return Outcome(True, "%s: nothing read out that a person would not say" % label)


@check("closing_summary", roles=("rubric",), reads=CALL_LOG, params=("groups", "label"), required=("groups",))
def closing_summary(spec: dict, ctx: Ctx) -> Outcome:
    """The agent's last generation before the user's last line (the stop line) names every ``groups`` entry (a list
 of alternatives, numbers said either way) and asks no new question (pro_multi_extra.md C18)."""
    label = spec.get("label") or "the closing summary"
    lines = ctx.log.user_lines()
    t_stop = lines[-1].t if lines else ctx.log.t_end()
    gens = [g for g in sorted(ctx.log.agent_items().values(), key=lambda g: g["t0"]) if g["t0"] < t_stop]
    ctx.ev.labels("the agent's last turn before the user's goodbye", "what it must name")
    if not gens:
        ctx.ev.row("the last turn", "none", "a summary", False)
        return Outcome(False, "%s: the agent said nothing before the user's last line" % label)
    g = gens[-1]
    miss = [grp for grp in spec["groups"] if not any(_alt_hit(grp, s) for s in lx.split_sentences(g["text"]))]
    asks = [s for s in lx.split_sentences(g["text"]) if s.rstrip().endswith("?")]
    ctx.ev.row("%.1f s: %s" % (g["t0"], g["text"][:200]), "missing %s" % miss if miss else "names every outcome",
               "names %s, asks nothing new" % [x[0] if isinstance(x, list) else x for x in spec["groups"]],
               not miss and not asks)
    if miss or asks:
        return Outcome(False, "%s: %s" % (label, "; ".join((["it does not name %s" % miss[0]] if miss else [])
                                                            + (["it asks %r" % asks[0]] if asks else []))))
    return Outcome(True, "%s: the last turn names every outcome" % label)
