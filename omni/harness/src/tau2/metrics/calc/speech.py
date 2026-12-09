# speech helpers and spoken-number normalisation (METRICS Sections 1.6, 8.1)
"""Pure helpers on agent words and VAD segments, all on ``t_mono`` seconds.

Ported from ``metrics/reference/cw_metrics_ref.py`` (``voiced``, ``voiced_between``, ``stopped_at``,
``norm_tok``, ``parse_spoken``, ``first_number``, ``tol_half_unit``) with identical behaviour; the
equivalence tests compare this package with the reference on the synthetic runs.
"""

import re
from typing import Iterable, Optional, Sequence

# A word is (text, t0, t1, conf) on t_mono; a VAD segment is (t0, t1).
Word = tuple[str, float, float, Optional[float]]
Segment = tuple[float, float]

VAD_TOL = 0.1  # METRICS 1.6: voiced(t) has 0.1 s tolerance


def voiced(vad: Sequence[Segment], t: float) -> bool:
    """t inside a VAD segment, with ``VAD_TOL`` tolerance."""
    return any(a - VAD_TOL <= t <= b + VAD_TOL for a, b in vad)


def voiced_between(vad: Sequence[Segment], t0: float, t1: float) -> float:
    """Voiced seconds inside [t0, t1] (no tolerance)."""
    return sum(max(0.0, min(b, t1) - max(a, t0)) for a, b in vad)


def stopped_at(vad: Sequence[Segment], t0: float, stop_silence: float) -> float:
    """Start of the first VAD silence of at least ``stop_silence`` after t0 (METRICS 1.6)."""
    cur_end = None
    for a, b in sorted(vad):
        if b < t0 - VAD_TOL:
            continue
        if cur_end is None:
            if a > t0 + VAD_TOL:
                return t0
            cur_end = b
            continue
        if a - cur_end >= stop_silence:
            return cur_end
        cur_end = max(cur_end, b)
    return cur_end if cur_end is not None else t0


def first_onset_after(vad: Sequence[Segment], t: float) -> Optional[float]:
    """First VAD onset strictly after t."""
    onsets = sorted(a for a, _b in vad if a > t)
    return onsets[0] if onsets else None


def merge_runs(vad: Sequence[Segment], gap: float) -> list[Segment]:
    """Runs: VAD segments merged across gaps shorter than ``gap`` (``ANSWER_GAP_MERGE``)."""
    runs: list[list[float]] = []
    for a, b in sorted(vad):
        if runs and a - runs[-1][1] < gap:
            runs[-1][1] = max(runs[-1][1], b)
        else:
            runs.append([a, b])
    return [(a, b) for a, b in runs]


def union_length(intervals: Iterable[Segment]) -> float:
    """Length of the union of intervals."""
    tot, cur = 0.0, None
    for a, b in sorted(intervals):
        if b <= a:
            continue
        if cur is None or a > cur[1]:
            if cur is not None:
                tot += cur[1] - cur[0]
            cur = [a, b]
        else:
            cur[1] = max(cur[1], b)
    if cur is not None:
        tot += cur[1] - cur[0]
    return tot


def norm_tok(w: str) -> str:
    """Lower case, drop punctuation except internal apostrophes, hyphens, dots and commas."""
    return re.sub(r"[^\w'\-.,]", "", w.lower()).strip(".,!?;:")


# ---------------------------------------------------------------------------------------------
# Spoken integers (METRICS Section 8.1)
# ---------------------------------------------------------------------------------------------
SMALL = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen".split()
    )
}
SMALL.update({"oh": 0, "o": 0})
TENS = {
    w: 10 * (i + 2)
    for i, w in enumerate(
        "twenty thirty forty fifty sixty seventy eighty ninety".split()
    )
}
SCALE = {"hundred": 100, "thousand": 1000, "million": 10**6}
_DIGITS = re.compile(r"\d[\d,]*(\.\d+)?")


def numberish(t: str) -> bool:
    """A token that can be part of a spoken number expression.

 A hyphenated token counts when every part does ("eighty-one"): METRICS 8.1 lists "eighty-one fifty"
 as an accepted form, which the reference's token test misses (it then reads only "fifty").
 """
    if "-" in t and t.strip("-"):
        parts = [p for p in t.split("-") if p]
        return all(_numberish_part(p) for p in parts)
    return _numberish_part(t)


def _numberish_part(t: str) -> bool:
    return (
        bool(_DIGITS.fullmatch(t))
        or t in SMALL
        or t in TENS
        or t in SCALE
        or t in ("and", "point")
    )


def parse_spoken(tokens: Sequence[str]) -> tuple[Optional[float], Optional[str]]:
    """Normalised words of one number expression to ``(value, form)``; ``(None, None)`` if not a number.

 Forms: digits, digits_with_separators, cardinal_words, paired_two_digit, digit_by_digit,
 decimal_scale (``claims.number_forms``).
 """
    toks = [p for t in tokens for p in t.split("-") if p]
    if not toks:
        return None, None
    if len(toks) == 1 and _DIGITS.fullmatch(toks[0]):
        s = toks[0].replace(",", "")
        return (float(s) if "." in s else int(s)), (
            "digits_with_separators" if "," in toks[0] else "digits"
        )
    if len(toks) == 2 and re.fullmatch(r"\d+(\.\d+)?", toks[0]) and toks[1] in SCALE:
        return float(toks[0]) * SCALE[toks[1]], "decimal_scale"
    if "point" in toks:  # "eight point one five thousand"
        i = toks.index("point")
        whole, _ = parse_spoken(toks[:i])
        rest = toks[i + 1 :]
        scale = SCALE.get(rest[-1]) if rest and rest[-1] in SCALE else 1
        digs = rest[:-1] if scale != 1 else rest
        if (
            whole is None
            or not digs
            or any(d not in SMALL or SMALL[d] > 9 for d in digs)
        ):
            return None, None
        frac = float("0." + "".join(str(SMALL[d]) for d in digs))
        return (whole + frac) * scale, "decimal_scale"
    if len(toks) >= 3 and all(t in SMALL and SMALL[t] <= 9 for t in toks):
        return int("".join(str(SMALL[t]) for t in toks)), "digit_by_digit"
    if len(toks) in (3, 4) and not any(
        t in SCALE for t in toks
    ):  # paired two-digit: "eighty-one fifty"

        def two(ts: Sequence[str]) -> Optional[int]:
            if len(ts) == 1 and ts[0] in TENS:
                return TENS[ts[0]]
            if len(ts) == 1 and ts[0] in SMALL and SMALL[ts[0]] >= 10:
                return SMALL[ts[0]]
            if (
                len(ts) == 2
                and ts[0] in TENS
                and ts[1] in SMALL
                and 1 <= SMALL[ts[1]] <= 9
            ):
                return TENS[ts[0]] + SMALL[ts[1]]
            return None

        for cut in range(1, len(toks)):
            a, b = two(toks[:cut]), two(toks[cut:])
            if a is not None and b is not None:
                return a * 100 + b, "paired_two_digit"
    total, cur = 0, 0
    for t in toks:
        if t == "and":
            continue
        if t in SMALL:
            cur += SMALL[t]
        elif t in TENS:
            cur += TENS[t]
        elif t == "hundred":
            cur = (cur or 1) * 100
        elif t in SCALE:
            total += (cur or 1) * SCALE[t]
            cur = 0
        else:
            return None, None
    return total + cur, "cardinal_words"


def number_expressions(words: Sequence[Word], t_from: float, t_to: float) -> list[dict]:
    """Every number expression whose first token lies in [t_from, t_to], in word order.

 Each item: ``{value, form, t_q, i, j, quote}`` with ``[i, j)`` the token span.
 """
    toks = [(norm_tok(w), t0, t1) for (w, t0, t1, _c) in words]
    out, i = [], 0
    while i < len(toks):
        t, ta, _tb = toks[i]
        if not (t_from <= ta <= t_to) or not numberish(t) or t in ("and", "point"):
            i += 1
            continue
        j = i
        while j < len(toks) and numberish(toks[j][0]):
            j += 1
        while j > i and toks[j - 1][0] in ("and", "point"):
            j -= 1
        val, form = parse_spoken([x[0] for x in toks[i:j]])
        if val is not None:
            out.append(
                {
                    "value": val,
                    "form": form,
                    "t_q": ta,
                    "i": i,
                    "j": j,
                    "quote": " ".join(x[0] for x in toks[i:j]),
                }
            )
            i = j
        else:
            i += 1
    return out


def is_hedged(words: Sequence[Word], i: int, hedge_words: Iterable[str]) -> bool:
    """A hedge word or phrase within the 3 tokens before token i (METRICS 8.1)."""
    toks = [norm_tok(w) for (w, _a, _b, _c) in words]
    prev = " ".join(toks[max(0, i - 3) : i])
    return any(re.search(r"\b%s\b" % re.escape(h), prev) for h in hedge_words)


def first_number(
    words: Sequence[Word], t_from: float, t_to: float, hedge_words: Iterable[str]
) -> tuple[
    Optional[float], Optional[str], Optional[float], Optional[bool], Optional[str]
]:
    """First number expression whose first token lies in [t_from, t_to]: (value, form, t_q, hedged, quote).

 Same scan as the reference: a candidate start that does not parse is skipped token by token. Word
 timestamps can split a written number at its thousands separator ("$13" then ",440."); such tokens
 are joined first, so the value is 13440 and not the 440 the scan would otherwise find.
 """
    toks = [(norm_tok(w), t0, t1) for (w, t0, t1, _c) in _join_split_thousands(words)]
    hedges = list(hedge_words)
    for i, (t, ta, _tb) in enumerate(toks):
        if not (t_from <= ta <= t_to) or not numberish(t) or t in ("and", "point"):
            continue
        j = i
        while j < len(toks) and numberish(toks[j][0]):
            j += 1
        while j > i and toks[j - 1][0] in ("and", "point"):
            j -= 1
        # a stalling idiom is not an answer: "One moment while I pull up the total... is 3,830"
        # was read as 1 (A_s1_1); skip "one" or "a" followed by moment, second, sec or minute
        if j == i + 1 and t in ("one", "a") and j < len(toks) and toks[j][0] in _STALL_NEXT:
            continue
        val, form = parse_spoken([x[0] for x in toks[i:j]])
        if val is None:
            continue
        prev = " ".join(x[0] for x in toks[max(0, i - 3) : i])
        hedged = any(re.search(r"\b%s\b" % re.escape(h), prev) for h in hedges)
        return val, form, ta, hedged, " ".join(x[0] for x in toks[i:j])
    return None, None, None, None, None


_STALL_NEXT = frozenset({"moment", "second", "sec", "minute", "moments"})

_SPLIT_GROUP = re.compile(r"^,\d{3}(?:,\d{3})*(?:\.\d+)?[.,!?;:]*$")


def _join_split_thousands(words: Sequence[Word]) -> list[Word]:
    """``[("$13",...), (",440.",...)]`` to ``[("$13,440.",...)]``: an ASR token that is only a
 thousands group continues the digits before it (seen live with faster-whisper small.en, e3)."""
    out: list[Word] = []
    for w in words:
        if out and _SPLIT_GROUP.match(w[0]) and re.search(r"\d$", out[-1][0]):
            prev = out[-1]
            conf = [c for c in (prev[3], w[3]) if c is not None]
            out[-1] = (prev[0] + w[0], prev[1], w[2], min(conf) if conf else None)
        else:
            out.append(w)
    return out


def tol_half_unit(v: float) -> float:
    """Half a unit of the last non-zero digit place: 8150 gives 5, 8000 gives 500 (claims.hedged_tolerance)."""
    v = int(round(v))
    if v == 0:
        return 0.5
    k = 0
    while v % (10 ** (k + 1)) == 0:
        k += 1
    return 0.5 * 10**k


def sentences(words: Sequence[Word], runs: Sequence[Segment]) -> list[list[int]]:
    """Word indices grouped into ASR sentences inside runs.

 A sentence ends at a token whose raw text ends in ``.``, ``?`` or ``!``, or at a run boundary.
 """
    out: list[list[int]] = []
    cur: list[int] = []
    cur_run = None
    for idx, (w, t0, _t1, _c) in enumerate(words):
        run = next(
            (k for k, (a, b) in enumerate(runs) if a - VAD_TOL <= t0 <= b + VAD_TOL),
            None,
        )
        if cur and run != cur_run:
            out.append(cur)
            cur = []
        cur_run = run
        cur.append(idx)
        if w.rstrip().endswith((".", "?", "!")):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out
