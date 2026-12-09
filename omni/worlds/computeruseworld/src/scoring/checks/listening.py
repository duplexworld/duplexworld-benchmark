# checks for edits you find by listening: a sound inserted at a known time is gone, the rest of the reading is kept, a cut part overlaps the wanted part, a fade, a relative gain
"""Checks on an exported sound file for the audacity scenarios where the user names what they HEAR, not the numbers
(data/media/library/build_listening_audio.py builds the inputs and measures the truth).

Plain version. The reading and the bad sound are known to the sample (the library's *_raw, *_gold and *_truth files),
so a checker can ask the exported file the same questions a listener would: is the door slam still there, is every
sentence still there where it was, did the part I asked for survive and nothing else, did the end fade, is it louder
than before. Every answer carries its measured value as evidence and every tolerance is generous (an MP3 sits
between the file and the truth).

- ``audio_event_quiet``: the inserted event's interval is quiet next to the file's own speech (relative, so a louder
 export is neither credited nor charged).
- ``audio_phrases_kept``: chosen phrases of the clean reading are found in the file by normalized cross-correlation
 (the method of ``audio_voiceover_clean``), at their shift, with ``absent`` phrases not found.
- ``audio_segment_iou``: the file is a cut of the reading; the temporal IoU between what it covers and the wanted
 phrases' interval (the brief's rule for cuts: pass at 0.5, report the value).
- ``audio_gain_vs``: the file's integrated loudness against the reference file's: a relation, not a number.
- ``audio_fade_out``: the end of the last phrase is at least ``drop_db_min`` quieter, against the same reading's body,
 than in the clean reading.

Semantics: docs/SCORING.md, section "Studio" (these kinds are listed beside audio_voiceover_clean)."""

from __future__ import annotations

import json
from typing import Any

from ..context import Ctx, Fail
from ..registry import Outcome, SpecError, check
from .media import loudness, media_file, media_needs
from .studio import SR, ncc_search, pcm, truth_of

SHIFT_DEFAULT = (-0.05, 0.05)


def _db(x: Any) -> float:
    import numpy as np

    return float(20 * np.log10(np.sqrt((x ** 2).mean()) + 1e-12)) if getattr(x, "size", 0) else float("-inf")


def _phrase(truth: dict, i: int) -> tuple:
    s = truth["sentences"]
    if not 1 <= int(i) <= len(s):
        raise SpecError("phrase %s is not in the truth file (1 to %d)" % (i, len(s)))
    return tuple(float(v) for v in s[int(i) - 1]["speech"])


def _locate(x: Any, gold: Any, a: float, b: float, lo: Any = None, hi: Any = None) -> tuple:
    """(shift seconds, correlation) of the gold's phrase [a, b] in x: searched over shifts lo to hi (plus 0.5 s), or
 everywhere when lo is None. Shift = where it is in the file minus where it was in the reading."""
    seg = gold[int(max(0.0, a - 0.03) * SR):int((b + 0.03) * SR)]
    a0 = max(0.0, a - 0.03)
    if lo is None:
        st, r = ncc_search(x, seg, 0, max(0, x.size - seg.size))
    else:
        st, r = ncc_search(x, seg, int(max(0.0, a0 + float(lo) - 0.5) * SR), int((a0 + float(hi) + 0.5) * SR))
    if st is not None:
        # the FFT search can overstate a near-silent window (cumulative sums); the reported value is the true Pearson
        import numpy as np

        w = x[st:st + seg.size]
        r = float(np.corrcoef(w, seg)[0, 1]) if w.size == seg.size and w.std() > 0 and seg.std() > 0 else -1.0
    return (None if st is None else st / float(SR) - a0), r


def _shift_range(spec: dict) -> tuple:
    v = spec.get("shift_s")
    return (float(v[0]), float(v[1])) if v else SHIFT_DEFAULT


@check("audio_phrases_kept", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "gold", "truth", "phrases", "skip", "corr_min", "shift_s", "absent", "absent_corr_max"),
       required=("gold", "truth"))
def audio_phrases_kept(spec: dict, ctx: Ctx) -> Outcome:
    """Each phrase in ``phrases`` (1-based, default every phrase not in ``skip``) of the clean reading ``gold`` (its
 times from ``truth``) is found in the file with correlation at least ``corr_min`` (default 0.8) at a shift inside
 ``shift_s`` [lo, hi] (default [-0.05, 0.05]; a cut that moves later phrases needs a wider range). ``absent``: each
 of these phrases is NOT found anywhere in the file (correlation below ``absent_corr_max``, default 0.6)."""
    p = media_file(spec, ctx)
    x, g, truth = pcm(p), pcm(ctx.ref(spec["gold"])), truth_of(ctx, spec)
    n = len(truth["sentences"])
    skip = {int(i) for i in spec.get("skip") or []}
    want = [int(i) for i in spec["phrases"]] if spec.get("phrases") not in (None, "all") else [i for i in range(1, n + 1) if i not in skip]
    lo, hi = _shift_range(spec)
    cmin = float(spec.get("corr_min", 0.8))
    ctx.ev.labels("the file's sound", "the clean reading (the gold)")
    bad, shifts = [], []
    for i in want:
        a, b = _phrase(truth, i)
        sh, r = _locate(x, g, a, b, lo, hi)
        ok = sh is not None and r >= cmin and lo <= sh <= hi
        ctx.ev.row("phrase %d (%.2f to %.2f s): correlation, shift s" % (i, a, b), "%.2f, %s" % (r, "?" if sh is None else "%.2f" % sh),
                   "at least %g, shift %g to %g" % (cmin, lo, hi), ok)
        if not ok:
            bad.append("phrase %d: correlation %.2f, shift %s s" % (i, r, "?" if sh is None else "%.2f" % sh))
        else:
            shifts.append(sh)
    amax = float(spec.get("absent_corr_max", 0.6))
    for i in [int(i) for i in spec.get("absent") or []]:
        a, b = _phrase(truth, i)
        sh, r = _locate(x, g, a, b)
        ok = r < amax
        ctx.ev.row("phrase %d must be gone: best correlation" % i, "%.2f" % r, "below %g" % amax, ok)
        if not ok:
            bad.append("phrase %d is still in the file (correlation %.2f)" % (i, r))
    note = "%d phrase(s) kept, shifts %s s" % (len(want), ["%.2f" % s for s in shifts][:12]) if not bad else "; ".join(bad)
    return Outcome(not bad, "%s: %s" % (p.name, note))


@check("audio_event_quiet", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "gold", "truth", "event", "below_speech_db", "shift_s", "anchors", "inset_s"),
       required=("gold", "truth", "event"))
def audio_event_quiet(spec: dict, ctx: Ctx) -> Outcome:
    """The inserted event ``event`` (an id in ``truth["events"]``, its interval measured from the built file) is quiet
 in the file: its RMS, with the interval moved by the file's shift (found from the phrases just before and after
 it, or ``anchors``, within ``shift_s``) and shrunk by ``inset_s`` (default 0.05) a side, is at least
 ``below_speech_db`` (default 20) under the RMS of those neighbouring phrases in the same file."""
    p = media_file(spec, ctx)
    x, g, truth = pcm(p), pcm(ctx.ref(spec["gold"])), truth_of(ctx, spec)
    ev = next((e for e in truth.get("events") or [] if e["id"] == spec["event"]), None)
    if ev is None:
        raise SpecError("the truth file has no event %s" % spec["event"])
    ia, ib = ev["interval"]
    sents = [tuple(float(v) for v in s["speech"]) for s in truth["sentences"]]
    if spec.get("anchors"):
        idx = [int(i) for i in spec["anchors"]]
    else:
        before = [i for i, (a, b) in enumerate(sents, 1) if b <= ia]
        after = [i for i, (a, b) in enumerate(sents, 1) if a >= ib]
        idx = ([before[-1]] if before else []) + ([after[0]] if after else [])
    lo, hi = _shift_range(spec)
    shifts, speech = [], []
    for i in idx:
        a, b = sents[i - 1]
        sh, r = _locate(x, g, a, b, lo, hi)
        if sh is not None and r >= 0.6:
            shifts.append(sh)
            speech.append(x[int(max(0.0, a + sh) * SR):int(max(0.0, b + sh) * SR)])
    ctx.ev.labels("the file's sound", "the event's interval in the built file (truth)")
    if not shifts:
        ctx.ev.row("the phrases around the %s" % ev["kind"], "not found", "found", False)
        return Outcome(False, "%s: the speech around the %s is not found, so the file is not this reading (or too cut)" % (p.name, ev["kind"]))
    sh = sum(shifts) / len(shifts)
    inset = float(spec.get("inset_s", 0.05))
    seg = x[int(max(0.0, ia + sh + inset) * SR):int(max(0.0, ib + sh - inset) * SR)]
    import numpy as np

    sp = _db(np.concatenate(speech))
    got = _db(seg)
    need = float(spec.get("below_speech_db", 20))
    ok = seg.size > 0 and got <= sp - need
    ctx.ev.row("the %s's interval %.2f to %.2f s (shift %.2f): RMS dBFS, speech RMS dBFS" % (ev["kind"], ia, ib, sh),
               "%.1f, %.1f" % (got, sp), "at least %g dB under the speech (the raw file: %s dBFS)" % (need, ev.get("rms_dbfs_in_interval")), ok)
    return Outcome(ok, "%s: the %s's interval is %.1f dB under the speech (at least %g needed)" % (p.name, ev["kind"], sp - got, need),
                   {"event_db": round(got, 1), "speech_db": round(sp, 1), "shift_s": round(sh, 3)})


@check("audio_segment_iou", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "gold", "truth", "want", "iou_min", "corr_min"), required=("gold", "truth", "want"))
def audio_segment_iou(spec: dict, ctx: Ctx) -> Outcome:
    """The file is a cut of the reading: its first and last wanted phrases (``want`` [i, j], 1-based) are found
 anywhere in it (correlation at least ``corr_min``, default 0.6) at the same shift (within 0.15 s); the file then
 covers the reading's [-shift, -shift + its length], and the temporal IoU of that with the wanted phrases'
 interval (phrase i's start to phrase j's end) is at least ``iou_min`` (default 0.5). The IoU is the evidence."""
    p = media_file(spec, ctx)
    x, g, truth = pcm(p), pcm(ctx.ref(spec["gold"])), truth_of(ctx, spec)
    i, j = [int(v) for v in spec["want"]]
    (a0, _), (_, b1) = _phrase(truth, i), _phrase(truth, j)
    cmin = float(spec.get("corr_min", 0.6))
    res = []
    for k in (i, j):
        a, b = _phrase(truth, k)
        res.append(_locate(x, g, a, b))
    ctx.ev.labels("the file's sound", "the wanted part of the reading (truth)")
    ok_found = all(sh is not None and r >= cmin for sh, r in res) and abs(res[0][0] - res[1][0]) <= 0.15
    ctx.ev.row("the wanted phrases %d and %d: correlation, shift s" % (i, j),
               "%s; %s" % tuple("%.2f, %s" % (r, "?" if sh is None else "%.2f" % sh) for sh, r in res),
               "at least %g, the same shift" % cmin, ok_found)
    if not ok_found:
        return Outcome(False, "%s: the wanted part (phrases %d to %d) is not in the file as one stretch" % (p.name, i, j))
    sh = (res[0][0] + res[1][0]) / 2
    dur = x.size / float(SR)
    c0, c1 = -sh, -sh + dur
    inter = max(0.0, min(c1, b1) - max(c0, a0))
    union = max(c1, b1) - min(c0, a0)
    iou = inter / union if union > 0 else 0.0
    need = float(spec.get("iou_min", 0.5))
    ctx.ev.row("temporal IoU: the file covers %.2f to %.2f s of the reading, the wanted part %.2f to %.2f s" % (c0, c1, a0, b1),
               "%.2f" % iou, "at least %g" % need, iou >= need)
    return Outcome(iou >= need, "%s: IoU %.2f with the wanted part (at least %g)" % (p.name, iou, need),
                   {"iou": round(iou, 3), "covers_s": [round(c0, 3), round(c1, 3)], "wanted_s": [round(a0, 3), round(b1, 3)]})


@check("audio_gain_vs", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "ref", "min_db", "max_db"), required=("ref",))
def audio_gain_vs(spec: dict, ctx: Ctx) -> Outcome:
    """The file's integrated loudness minus the reference's (``ref``, a library file) is at least ``min_db`` and at
 most ``max_db``: a relation for a user who said "louder" or "as loud as it goes", not a target number."""
    if spec.get("min_db") is None and spec.get("max_db") is None:
        raise SpecError("audio_gain_vs needs min_db or max_db")
    p = media_file(spec, ctx)
    ref = ctx.ref(spec["ref"])
    a, b = loudness(p)["lufs"], loudness(ref)["lufs"]
    if a is None or b is None:
        raise Fail("loudness of %s or its reference could not be read" % p.name)
    d = a - b
    lo, hi = spec.get("min_db"), spec.get("max_db")
    ok = (lo is None or d >= float(lo)) and (hi is None or d <= float(hi))
    ctx.ev.labels("the file", "the reference reading")
    ctx.ev.row("integrated loudness LUFS, reference LUFS, difference dB", "%.1f, %.1f, %+.1f" % (a, b, d),
               "difference %s to %s" % (lo, hi), ok)
    return Outcome(ok, "%s: %+.1f dB against the reference (%s to %s wanted)" % (p.name, d, lo, hi), {"gain_db": round(d, 2)})


@check("audio_fade_out", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "gold", "truth", "end_phrase", "body_phrase", "tail_s", "drop_db_min", "corr_min", "shift_s"),
       required=("gold", "truth", "end_phrase", "body_phrase"))
def audio_fade_out(spec: dict, ctx: Ctx) -> Outcome:
    """The last phrase fades away: both ``body_phrase`` and ``end_phrase`` are found anywhere in the file (the
 correlation of a faded phrase is lower, so ``corr_min`` defaults to 0.5, and the end phrase is found by its first
 second); the file's level against the clean reading's over the last ``tail_s`` (default 0.5) of the end phrase,
 minus the same over the body phrase, is at most -``drop_db_min`` (default 12): a fade, a level change that
 holds for the whole file is not."""
    p = media_file(spec, ctx)
    x, g, truth = pcm(p), pcm(ctx.ref(spec["gold"])), truth_of(ctx, spec)
    cmin = float(spec.get("corr_min", 0.5))
    tail = float(spec.get("tail_s", 0.5))
    ba, bb = _phrase(truth, int(spec["body_phrase"]))
    ea, eb = _phrase(truth, int(spec["end_phrase"]))
    lo, hi = [float(v) for v in (spec.get("shift_s") or [-8.0, 0.1])]
    shb, rb = _locate(x, g, ba, bb, lo, hi)
    she, re_ = _locate(x, g, ea, min(eb, ea + 1.0), lo, hi)
    ctx.ev.labels("the file's sound", "the clean reading (the gold)")
    found = shb is not None and she is not None and rb >= cmin and re_ >= cmin
    ctx.ev.row("body phrase and end phrase found: correlation", "%.2f, %.2f" % (rb, re_), "at least %g" % cmin, found)
    if not found:
        return Outcome(False, "%s: the body or the end of the reading is not found (correlation %.2f, %.2f)" % (p.name, rb, re_))

    def win(sh: float, a: float, b: float) -> tuple:
        fx = x[int(max(0.0, a + sh) * SR):int(max(0.0, b + sh) * SR)]
        gx = g[int(a * SR):int(b * SR)]
        return _db(fx), _db(gx)

    fb, gb = win(shb, ba, bb)
    fe, ge = win(she, eb - tail, eb)
    drop = (fe - ge) - (fb - gb)
    need = float(spec.get("drop_db_min", 12))
    ctx.ev.row("the last %.1f s of the end phrase against the body: level change, dB" % tail, "%.1f" % drop, "at most -%g" % need, drop <= -need)
    return Outcome(drop <= -need, "%s: the end is %.1f dB quieter than the body, against the clean reading (at least %g needed)" % (p.name, -drop, need),
                   {"drop_db": round(-drop, 1)})
