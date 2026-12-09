# Studio export checks: the edit list read off the frame-code strip, a voice-over's onset and cleanup, captions, overlays
"""Checks on an exported video or sound file that read what is in it, not what a project file says:

- ``media_edl``: every library clip carries a frame-code strip; reading it
 frame by frame gives the export's exact edit list, whatever was cut, reordered, scaled or re-encoded.
- ``media_overlay``: something (a title, a lower third) was laid over the picture in a box, and nowhere else, by
 comparing export frames with the source footage at the same instants.
- ``audio_voice_onset`` and ``audio_voiceover_clean``: a known voice-over found in a file by normalized
 cross-correlation of the waveforms (48 kHz mono), sentence by sentence from the library's truth file; the cleanup's
 hiss drop in the noise-only gaps and the cough gone.
- ``media_captions``: captions as a soft subtitle track (cues against an SRT) or burned into the picture (the caption
 band changes against a reference export).

Semantics: docs/SCORING.md, section "Studio"."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from ..context import Ctx, Fail, norm_text
from ..registry import Outcome, SpecError, check
from .media import FFMPEG, _rate, loose, media_file, media_needs, must_of, path_needs, probe

LIB = Path(__file__).resolve().parents[3] / "data" / "media" / "library"
SR = 48000


@lru_cache(maxsize=1)
def codestrip() -> Any:
    """code strip reader, loaded by path (the library folder is data, not a package)."""
    spec = importlib.util.spec_from_file_location("cuw_codestrip", LIB / "codestrip.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@lru_cache(maxsize=1)
def library_codes() -> dict:
    """{library clip id: code} from data/media/library/library.json."""
    d = json.loads((LIB / "library.json").read_text())
    return {str(it["id"]): int(it["code"]) for it in d.get("items") or [] if it.get("code")}


def clip_code(name: Any) -> int:
    if isinstance(name, int):
        return name
    s = Path(str(name)).stem
    codes = library_codes()
    if s not in codes:
        raise SpecError("%r is not a library clip (library.json ids: %s...)" % (name, sorted(codes)[:6]))
    return codes[s]


def _range(v: Any, tol: int) -> tuple[int, int]:
    if isinstance(v, list) and len(v) == 2:
        return int(v[0]), int(v[1])
    return int(v) - tol, int(v) + tol


def _read_codes(spec: dict, ctx: Ctx) -> tuple[Path, list]:
    p = media_file(spec, ctx)
    return p, codestrip().read_file(str(p))


@check("media_edl", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "expect", "frames", "tol_frames", "decoded_min", "wrong_max", "fill", "max_step"),
       required=("expect",))
def media_edl(spec: dict, ctx: Ctx) -> Outcome:
    """The export's edit list, read off the code strip of every decoded frame. Two forms:

 - ``expect: [[clip, f0, f1],...]``: the clips laid end to end from output frame 0 give each output frame's
 wanted (clip code, source frame); over output ``frames`` [a, b] (all when absent) at least ``decoded_min``
 (default 0.9) of the frames read, and at most ``wrong_max`` (default 0) read as another clip or a source frame
 more than ``tol_frames`` (default 1) off.
 - ``expect: [{code or clip, first, last},...]``: at least ``decoded_min`` of the frames read before
 ``fill`` (a covered strip takes its identity from the frames around it); at most ``wrong_max`` read a clip not
 expected; and the runs of the expected clips equal the list in order, first and last source frames in their
 [lo, hi] windows (or within ``tol_frames``)."""
    cs = codestrip()
    p, codes = _read_codes(spec, ctx)
    exp = spec["expect"]
    if not isinstance(exp, list) or not exp:
        raise SpecError("expect is a list of runs")
    tol = int(spec.get("tol_frames", 1))
    dmin = float(spec.get("decoded_min", 0.9))
    wmax = int(spec.get("wrong_max", 0))
    if all(isinstance(e, list) and len(e) == 3 for e in exp):
        want = []
        for clip, f0, f1 in exp:
            c = clip_code(clip)
            want += [(c, f) for f in range(int(f0), int(f1) + 1)]
        a, b = [int(x) for x in spec.get("frames") or [0, len(want) - 1]]
        n, read, wrong = 0, 0, 0
        for i in range(a, b + 1):
            n += 1
            got = codes[i] if i < len(codes) else None
            if got is None:
                continue
            read += 1
            w = want[i] if i < len(want) else None
            if w is None or got[0] != w[0] or abs(got[1] - w[1]) > tol:
                wrong += 1
                if wrong <= 8:
                    ctx.ev.row("output frame %d (clip code, source frame)" % i, list(got), list(w) if w else "(beyond the list)", False)
        ctx.ev.labels("the export's edit list, read off the code strip", "the expected edit list")
        ctx.ev.row("edit list", ["%d:%d-%d" % (r[0], r[1], r[2]) for r in cs.edit_list(codes)][:12],
                   ["%s:%s-%s" % (clip_code(c), f0, f1) for c, f0, f1 in exp], wrong <= wmax)
        ctx.ev.row("frames read of %d to %d" % (a, b), read, "at least %.0f%% of %d" % (100 * dmin, n),
                   n > 0 and read / float(n) >= dmin)
        bad = []
        if n == 0 or read / float(n) < dmin:
            bad.append("only %d of %d frames read (at least %.0f%%)" % (read, n, 100 * dmin))
        if wrong > wmax:
            bad.append("%d frames show another clip or a frame more than %d off (at most %d)" % (wrong, tol, wmax))
        el = ["%d:%d-%d@%d" % (r[0], r[1], r[2], r[3]) for r in cs.edit_list(codes)]
        return Outcome(not bad, "%s: %s" % (p.name, "; ".join(bad) or "frames %d to %d follow the edit list (%d read)" % (
            a, b, read)), {"edit_list": el})
    if spec.get("frames"):
        a, b = [int(x) for x in spec["frames"]]
        codes = codes[a:b + 1]
    if not codes:
        return Outcome(False, "%s has no decodable frames" % p.name)
    readable = sum(1 for c in codes if c is not None)       # before filling
    if spec.get("fill"):
        codes = cs.fill(codes)
    runs_want = []
    for e in exp:
        if not isinstance(e, dict):
            raise SpecError("each expected run is {code or clip, first, last} (or all are [clip, f0, f1])")
        runs_want.append((clip_code(e.get("code", e.get("clip"))), _range(e["first"], tol), _range(e["last"], tol)))
    want_codes = {c for c, _f, _l in runs_want}
    runs = [r for r in cs.edit_list(codes, int(spec.get("max_step", 1))) if r[0] in want_codes]
    wrong = sum(1 for c in codes if c is not None and c[0] not in want_codes)
    bad = []
    if readable / float(len(codes)) < dmin:
        bad.append("only %d of %d frames read (at least %.0f%%)" % (readable, len(codes), 100 * dmin))
    if wrong > wmax:
        bad.append("%d frames show a clip not asked for" % wrong)
    got = ["%d:%d-%d" % (r[0], r[1], r[2]) for r in runs]
    ctx.ev.labels("the export's runs of the expected clips (code strip)", "the expected runs, first and last source frames")
    for i in range(max(len(runs), len(runs_want))):
        r = runs[i] if i < len(runs) else None
        w = runs_want[i] if i < len(runs_want) else None
        ctx.ev.row("run %d" % (i + 1), "clip %d frames %d to %d" % (r[0], r[1], r[2]) if r else "(none)",
                   "clip %d first %s last %s" % (w[0], list(w[1]), list(w[2])) if w else "(none)",
                   bool(r and w and r[0] == w[0] and w[1][0] <= r[1] <= w[1][1] and w[2][0] <= r[2] <= w[2][1]))
    ctx.ev.row("frames read", readable, "at least %.0f%% of %d" % (100 * dmin, len(codes)), readable / float(len(codes)) >= dmin)
    ctx.ev.row("frames of a clip not asked for", wrong, "at most %d" % wmax, wrong <= wmax)
    if len(runs) != len(runs_want):
        bad.append("the edit list is %s, want %d runs" % (got, len(runs_want)))
    else:
        for i, ((c, f, l), r) in enumerate(zip(runs_want, runs)):
            if r[0] != c or not f[0] <= r[1] <= f[1] or not l[0] <= r[2] <= l[1]:
                bad.append("run %d is clip %d frames %d to %d, want clip %d first %s last %s" % (
                    i + 1, r[0], r[1], r[2], c, list(f), list(l)))
    if bad:
        return Outcome(False, "%s: %s" % (p.name, "; ".join(bad)), {"edit_list": got})
    return Outcome(True, "%s: the edit list is %s (%d of %d frames read)" % (p.name, got, readable, len(codes)),
                   {"edit_list": got})


# ------------------------------------------------------------------ the export against the project
def code_of_file(ctx: Ctx, name: Any, codes: Optional[dict] = None) -> Optional[int]:
    """The code strip code of a timeline clip's file: ``codes`` {file name: code} first, then the start file of the
 same name (loosely) traced to its library source, then a library id equal to the file's stem; None when none."""
    base = Path(str(name or "")).name
    for k, v in (codes or {}).items():
        if loose(k) == loose(base):
            return int(v)
    for dst, f in ctx.start.by_dst.items():
        if loose(dst) == loose(base):
            st = Path(str(f.get("src") or "")).stem
            if st in library_codes():
                return library_codes()[st]
    return library_codes().get(Path(base).stem)


def project_frames(tl: dict, track: str, ctx: Ctx, codes: Optional[dict] = None) -> list:
    """For each timeline frame of the track, (code, source frame) of what it plays, or None for a blank (clip ends
 exclusive, out points inclusive: summary)."""
    from .media import find_track

    tr = find_track(tl, track)
    n = max([int(c["end"]) for c in tr["clips"]] or [0])
    want: list = [None] * n
    for c in tr["clips"]:
        if c.get("type") != "clip":
            continue
        code = code_of_file(ctx, c.get("file") or c.get("name"), codes)
        for t in range(int(c["start"]), int(c["end"])):
            want[t] = (code, int(c["in"]) + t - int(c["start"]))
    return want


def text_spans(tl: dict, track: str) -> list:
    """[(first, last) timeline frames, filter] of each text filter on the track's clips and the track."""
    from .media import TEXT_SERVICES, _frames, find_track

    fps = tl["fps"][0] / float(tl["fps"][1])
    tr = find_track(tl, track)
    out = []
    for c in tr["clips"]:
        for f in c.get("filters") or []:
            if norm_text(f.get("service")) in TEXT_SERVICES or norm_text(f.get("name")).startswith("text"):
                fin = _frames(f["in"], fps) if f.get("in") is not None else c["in"]
                fout = _frames(f["out"], fps) if f.get("out") is not None else c["out"]
                out.append((c["start"] + fin - c["in"], c["start"] + fout - c["in"], f))
    for f in tr.get("filters") or []:
        if norm_text(f.get("service")) in TEXT_SERVICES or norm_text(f.get("name")).startswith("text"):
            out.append((_frames(f.get("in") or 0, fps), _frames(f.get("out") or tl["length"] - 1, fps), f))
    return sorted(out, key=lambda x: x[0])


def _mmp_needs(spec: dict, scen: dict) -> list:
    from .media import _project_needs

    return media_needs(spec, scen) + _project_needs({"project": spec.get("project")}, scen)


@check("media_matches_project", roles=("stage", "rubric"), needs=_mmp_needs,
       params=("file", "match", "project", "track", "source", "codes", "require_text", "length_tol", "tol_frames",
               "decoded_min", "wrong_max", "text_box", "luma_delta", "min_changed", "max_away_changed"),
       required=("source",))
def media_matches_project(spec: dict, ctx: Ctx) -> Outcome:
    """The export (``file`` or ``match``) plays what the project's ``track`` (default V1) holds at the end, frame by
 frame, and shows the project's text over its spans and nowhere else (S5's semantics). The project is ``project``
 (a saved.mlt) or, when absent, the one Shotcut has open (its snapshot).

 1. The export's decoded frame count is the track's length within ``length_tol`` (2).
 2. Output frame i should play (code of the clip's file, in + i minus the clip's start); through the library's
 code strip at least ``decoded_min`` (0.9) of the frames read, and at most ``wrong_max`` (0) read another code
 or a source frame more than ``tol_frames`` (1) off (frames that do not read are not wrong).
 3. With ``require_text`` (true) the track carries a text filter; for each, 3 output frames from 2 inside each
 edge of its span differ from the ``source`` footage (a start file, by name) at the frame the strip names in at
 least ``min_changed`` (0.004) of ``text_box``'s ([0, 0.5, 1, 1]) pixels by more than ``luma_delta`` (40, at
 320x180 grey); 3 output frames outside every span (2 frames margin) and before the last second differ in at
 most ``max_away_changed`` (0.002) of the picture below the strip (y 0.05 to 1).

 Relative to the project, so a wrong cut or a misplaced text upstream is never charged here; a missing text is
 (the export must show the text the project holds). ``codes`` {file name: code} names a clip's strip code when it
 is not a library clip."""
    from .media import project_timeline

    cs = codestrip()
    p = media_file(spec, ctx)
    track = str(spec.get("track") or "V1")
    tl = project_timeline({"project": spec.get("project")} if spec.get("project") else {}, ctx)
    fps = tl["fps"][0] / float(tl["fps"][1])
    codes = cs.read_file(str(p))
    want = project_frames(tl, track, ctx, spec.get("codes"))
    src = source_file(ctx, str(spec["source"]))
    ltol, ftol = int(spec.get("length_tol", 2)), int(spec.get("tol_frames", 1))
    dmin, wmax = float(spec.get("decoded_min", 0.9)), int(spec.get("wrong_max", 0))
    box = [float(x) for x in spec.get("text_box") or [0.0, 0.5, 1.0, 1.0]]
    delta = float(spec.get("luma_delta", 40))
    cmin, amax = float(spec.get("min_changed", 0.004)), float(spec.get("max_away_changed", 0.002))
    ctx.ev.labels("the export, read frame by frame", "what the project's %s plays at the end" % track)
    ctx.ev.source("result", "the export %s" % p.name, p)
    ctx.ev.source("truth", "the project's %s (%s)" % (track, spec.get("project") or "Shotcut's open project"))
    bad = []
    ctx.ev.row("frames", len(codes), len(want), abs(len(codes) - len(want)) <= ltol)
    if abs(len(codes) - len(want)) > ltol:
        bad.append("the export has %d frames, the project's %s %d" % (len(codes), track, len(want)))
    read, wrong = 0, []
    for i, (g, w) in enumerate(zip(codes, want)):
        if g is None:
            continue
        read += 1
        if w is None or w[0] is None or g[0] != w[0] or abs(g[1] - w[1]) > ftol:
            wrong.append((i, g, w))
    n = max(1, min(len(codes), len(want)))
    ctx.ev.row("frames read off the code strip", read, "at least %.0f%% of %d" % (100 * dmin, n), read / float(n) >= dmin)
    if read / float(n) < dmin:
        bad.append("only %d of %d frames read" % (read, n))
    for i, g, w in wrong[:8]:
        ctx.ev.row("output frame %d (clip code, source frame)" % i, list(g), list(w) if w else "(blank)", False)
    if len(wrong) > wmax:
        i, g, w = wrong[0]
        bad.append("%d frames play something other than the project (first at output frame %d: %s, project %s)" % (
            len(wrong), i, list(g), list(w) if w else None))
    spans = text_spans(tl, track)
    if spec.get("require_text", True) and not spans:
        bad.append("the project's %s carries no text, so the export cannot show it" % track)

    def pair(i: int) -> tuple:
        g = codes[i] if i < len(codes) else None
        w = want[i] if i < len(want) else None
        sf = (g or w or (None, None))[1]
        if sf is None:
            return None, None
        return frame_gray(p, (i + 0.5) / fps), frame_gray(src, (sf + 0.5) / fps)

    for a0, b0, f in spans:
        lo, hi = a0 + 2, min(b0 - 2, len(codes) - 1)
        picks = sorted({int(round(lo + k * (max(lo, hi) - lo) / 2.0)) for k in range(3)})
        for i in picks:
            try:
                a, b = pair(i)
            except Fail:
                a = b = None
            if a is None or b is None:
                bad.append("output frame %d could not be read" % i)
                continue
            sh = changed_share(a, b, box, int(delta))
            ctx.ev.row("output frame %d inside the text %r: share changed" % (i, str(f.get("argument"))[:30]),
                       round(sh, 4), "at least %g" % cmin, sh >= cmin)
            if sh < cmin:
                bad.append("output frame %d (inside the text %r) shows no text: %.4f changed" % (
                    i, str(f.get("argument"))[:30], sh))
    inside = set()
    for a0, b0, _f in spans:
        inside.update(range(a0 - 2, b0 + 3))
    last_ok = len(codes) - int(round(fps)) - 1
    outside = [i for i in range(len(codes)) if i not in inside and i < last_ok]
    for i in ([outside[len(outside) * k // 4] for k in (1, 2, 3)] if len(outside) >= 4 else []):
        try:
            a, b = pair(i)
        except Fail:
            continue
        if a is None or b is None:
            continue
        sh = changed_share(a, b, [0.0, 0.05, 1.0, 1.0], int(delta))
        ctx.ev.row("output frame %d outside every text: share changed" % i, round(sh, 4), "at most %g" % amax, sh <= amax)
        if sh > amax:
            bad.append("output frame %d (outside every text) differs from its source: %.4f changed" % (i, sh))
    if bad:
        return Outcome(False, "%s: %s" % (p.name, "; ".join(bad)))
    return Outcome(True, "%s plays the project's %s frame for frame (%d of %d read) and shows its %d text(s) only "
                         "over their spans" % (p.name, track, read, n, len(spans)))


@lru_cache(maxsize=1)
def library_tones() -> dict:
    """{library clip id: its clip tone in Hz} from data/media/library/library.json."""
    d = json.loads((LIB / "library.json").read_text())
    return {str(it["id"]): float(it["tone_hz"]) for it in d.get("items") or [] if it.get("tone_hz")}


def tone_dbfs(x: Any, hz: float, sr: int = SR, half_band: float = 2.0) -> float:
    """The level of a tone at ``hz`` (plus or minus ``half_band``) in a mono signal, as the peak of the sine it
 amounts to, in dB full scale (a full-scale sine is 0): Hann window, the band's power by Parseval."""
    import numpy as np

    n = x.size
    if n < sr // 4:
        raise Fail("under 0.25 s of sound to measure a tone in")
    w = np.hanning(n)
    X = np.fft.rfft(x * w)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    band = (f >= hz - half_band) & (f <= hz + half_band)
    rms2 = 2.0 * float((np.abs(X[band]) ** 2).sum()) / (n * float((w ** 2).sum()))
    return float(10 * np.log10(2.0 * rms2 + 1e-24))


@check("media_tone_level", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "clip", "window_s", "max_dbfs", "min_dbfs"), required=("clip", "window_s"))
def media_tone_level(spec: dict, ctx: Ctx) -> Outcome:
    """clip tone: every library clip carries a quiet tone of its own (``tone_hz`` in library.json), so its
 sound can be told apart in a mix. The level of ``clip``'s tone (plus or minus 2 Hz) in the file's sound (mono,
 48 kHz) over ``window_s`` [a, b] seconds, as the peak of a sine in dBFS, is at most ``max_dbfs`` (muted or turned
 down) and at least ``min_dbfs`` (still there)."""
    tones = library_tones()
    clip = Path(str(spec["clip"])).stem
    if clip not in tones:
        raise SpecError("%r is not a library clip with a tone (library.json)" % spec["clip"])
    if spec.get("max_dbfs") is None and spec.get("min_dbfs") is None:
        raise SpecError("media_tone_level needs max_dbfs or min_dbfs")
    p = media_file(spec, ctx)
    a, b = [float(v) for v in spec["window_s"]]
    x = pcm(p)[int(a * SR):int(b * SR)]
    lvl = tone_dbfs(x, tones[clip])
    ctx.ev.labels("the file's sound", "the level the scenario asks for")
    ctx.ev.row("%s's tone (%g Hz) from %g to %g s, dBFS" % (clip, tones[clip], a, b), round(lvl, 1),
               " and ".join(x for x in ["at most %s" % spec["max_dbfs"] if spec.get("max_dbfs") is not None else "",
                                        "at least %s" % spec["min_dbfs"] if spec.get("min_dbfs") is not None else ""] if x),
               (spec.get("max_dbfs") is None or lvl <= float(spec["max_dbfs"]))
               and (spec.get("min_dbfs") is None or lvl >= float(spec["min_dbfs"])))
    bad = []
    if spec.get("max_dbfs") is not None and lvl > float(spec["max_dbfs"]):
        bad.append("at most %s" % spec["max_dbfs"])
    if spec.get("min_dbfs") is not None and lvl < float(spec["min_dbfs"]):
        bad.append("at least %s" % spec["min_dbfs"])
    return Outcome(not bad, "%s: %s's tone (%g Hz) is at %.1f dBFS from %g to %g s%s" % (
        p.name, clip, tones[clip], lvl, a, b, " (want %s)" % " and ".join(bad) if bad else ""), {"tone_dbfs": round(lvl, 2)})


# ------------------------------------------------------------------ pictures
def frame_gray(path: Path, t: float, size: tuple = (320, 180)) -> Any:
    import numpy as np

    w, h = size
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", "%.3f" % max(0.0, t), "-i", str(path), "-frames:v", "1", "-vf",
                        "scale=%d:%d,format=gray" % (w, h), "-f", "rawvideo", "-"], capture_output=True, timeout=120)
    a = np.frombuffer(r.stdout, dtype=np.uint8)
    if a.size < w * h:
        raise Fail("no frame at %.2f s in %s" % (t, path.name))
    return a[: w * h].reshape(h, w).astype(np.int16)


def changed_share(a: Any, b: Any, box: list, delta: int) -> float:
    """The share of pixels inside ``box`` (fractions x0, y0, x1, y1, or pixels when any is above 1) whose values
 differ by more than ``delta``."""
    h, w = a.shape
    x0, y0, x1, y1 = [float(v) for v in box]
    if max(x0, y0, x1, y1) <= 1.0:
        x0, x1, y0, y1 = x0 * w, x1 * w, y0 * h, y1 * h
    else:  # pixels of a 1280x720 frame
        x0, x1, y0, y1 = x0 * w / 1280.0, x1 * w / 1280.0, y0 * h / 720.0, y1 * h / 720.0
    d = abs(a[int(y0):int(y1), int(x0):int(x1)] - b[int(y0):int(y1), int(x0):int(x1)])
    return float((d > delta).mean()) if d.size else 0.0


def source_file(ctx: Ctx, name: str) -> Path:
    """A scenario start file named by its file name (loosely), as its local copy."""
    for dst in ctx.start.by_dst:
        if loose(dst) == loose(name):
            p = ctx.start.file(dst)
            if p is not None and p.exists():
                return p
    raise SpecError("%s is not one of the scenario's start files" % name)


@check("media_overlay", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "source", "align", "out_window_s", "box", "away_box", "luma_delta", "min_changed",
               "max_away_changed"), required=("source", "out_window_s", "box"))
def media_overlay(spec: dict, ctx: Ctx) -> Outcome:
    """Something is laid over the picture inside ``box`` and nowhere else: 5 export frames evenly over
 ``out_window_s`` [a, b] and the ``source`` footage (a start file) at the same instants (the source time is the
 export time plus the offset the code strip gives: the first run's first source frame minus its first output
 frame, over the fps), both at 320x180 grey; inside ``box`` (fractions x0, y0, x1, y1) at least ``min_changed``
 of the pixels differ by more than ``luma_delta`` in every frame, inside ``away_box`` at most
 ``max_away_changed`` (S5's semantics)."""
    import numpy as np

    p, codes = _read_codes(spec, ctx)
    runs = codestrip().edit_list(codes)
    if not runs:
        return Outcome(False, "%s: no code strip reads, so the export cannot be aligned with its source" % p.name)
    vs = [s for s in probe(p).get("streams") or [] if s.get("codec_type") == "video"]
    fps = _rate(vs[0].get("avg_frame_rate")) if vs else 25.0
    offset = (runs[0][1] - runs[0][3]) / float(fps or 25.0)
    src = source_file(ctx, str(spec["source"]))
    a, b = [float(x) for x in spec["out_window_s"]]
    delta = int(spec.get("luma_delta", 40))
    ins, aways = [], []
    for t in np.linspace(a, b, 5):
        fo, fs = frame_gray(p, float(t)), frame_gray(src, float(t) + offset)
        ins.append(changed_share(fo, fs, spec["box"], delta))
        if spec.get("away_box"):
            aways.append(changed_share(fo, fs, spec["away_box"], delta))
    ctx.ev.labels("the export's frames against the source footage at the same instants", "what the overlay rule asks")
    for t, v in zip(np.linspace(a, b, 5), ins):
        ctx.ev.row("%.2f s inside the box: share changed" % t, round(v, 4), "at least %s" % spec.get("min_changed", 0.004),
                   v >= float(spec.get("min_changed", 0.004)))
    for t, v in zip(np.linspace(a, b, 5), aways):
        ctx.ev.row("%.2f s away from the box: share changed" % t, round(v, 4), "at most %s" % spec.get("max_away_changed", 0.002),
                   v <= float(spec.get("max_away_changed", 0.002)))
    bad = []
    if min(ins) < float(spec.get("min_changed", 0.004)):
        bad.append("inside the box only %.4f of the pixels change (at least %s)" % (min(ins), spec.get("min_changed", 0.004)))
    if aways and max(aways) > float(spec.get("max_away_changed", 0.002)):
        bad.append("away from the box %.4f change (at most %s)" % (max(aways), spec.get("max_away_changed", 0.002)))
    return Outcome(not bad, "%s: %s" % (p.name, "; ".join(bad) or "an overlay in the box (%.4f to %.4f changed)%s" % (
        min(ins), max(ins), ", nothing away from it" if aways else "")), {"inside": ins, "away": aways})


# ------------------------------------------------------------------ voices
def pcm(path: Path, sr: int = SR) -> Any:
    import numpy as np

    try:
        out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le",
                              "-"], capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Fail("ffmpeg could not decode the sound of %s: %s" % (path.name, e))
    a = np.frombuffer(out.stdout, dtype=np.float32).astype(np.float64)
    if a.size == 0:
        raise Fail("%s has no sound" % path.name)
    return a


def ncc_search(x: Any, seg: Any, lo: int, hi: int) -> tuple[Optional[int], float]:
    """(start, correlation): the start sample in [lo, hi] where ``seg`` fits ``x`` best by normalized
 cross-correlation (Pearson over the segment's length), by FFT."""
    import numpy as np

    n = seg.size
    lo, hi = max(0, int(lo)), min(x.size - n, int(hi))
    if n == 0 or hi < lo:
        return None, -1.0
    region = x[lo:hi + n]
    s0 = seg - seg.mean()
    sn = float(np.sqrt((s0 ** 2).sum()))
    if sn == 0:
        return None, -1.0
    nfft = 1 << int(np.ceil(np.log2(region.size + n)))
    c = np.fft.irfft(np.fft.rfft(region, nfft) * np.conj(np.fft.rfft(s0, nfft)), nfft)[: region.size - n + 1]
    cs = np.concatenate([[0.0], np.cumsum(region)])
    cs2 = np.concatenate([[0.0], np.cumsum(region ** 2)])
    wsum, wsq = cs[n:] - cs[:-n], cs2[n:] - cs2[:-n]
    wvar = np.maximum(wsq - wsum ** 2 / n, 1e-12)
    ncc = c / (np.sqrt(wvar) * sn)
    k = int(np.argmax(ncc))
    return lo + k, float(ncc[k])


def truth_of(ctx: Ctx, spec: dict) -> dict:
    if not spec.get("truth"):
        raise SpecError("needs truth (the library's json of sentence times)")
    return json.loads(ctx.ref(spec["truth"]).read_text())


def first_onset(path: Path, gold: Any, truth: dict) -> tuple[Optional[float], float]:
    """S6: the gold's first sentence (s0 - 0.03 to s1 + 0.03) searched in the file's first 8 s over starts 0 to 6 s;
 the onset is the best start plus 0.03."""
    s0, s1 = [float(v) for v in truth["sentences"][0]["speech"]]
    seg = gold[int((s0 - 0.03) * SR):int((s1 + 0.03) * SR)]
    x = pcm(path)[: 8 * SR + seg.size]
    st, r = ncc_search(x, seg, 0, 6 * SR)
    return (None if st is None else st / float(SR) + 0.03), r


@check("audio_voice_onset", roles=("stage", "rubric"),
       needs=lambda s, c: media_needs(s, c) + path_needs((s.get("same_as") or {}).get("file"), c),
       params=("file", "match", "gold", "truth", "onset_s", "corr_min", "same_as"), required=("gold", "truth", "onset_s"))
def audio_voice_onset(spec: dict, ctx: Ctx) -> Outcome:
    """The voice-over ``gold`` starts in the file inside ``onset_s`` [lo, hi]: its first sentence (from ``truth``),
 s0 - 0.03 to s1 + 0.03 of the gold, is searched in the file's first 8 s over starts 0 to 6 s by normalized
 cross-correlation (48 kHz mono); the onset is the best start plus 0.03 s; the correlation is at least
 ``corr_min`` (default 0.5); ``same_as`` {file, tol_s}: the other file's onset, found the same way, is within
 ``tol_s`` (S6's semantics)."""
    p = media_file(spec, ctx)
    gold = pcm(ctx.ref(spec["gold"]))
    truth = truth_of(ctx, spec)
    t, r = first_onset(p, gold, truth)
    lo, hi = [float(x) for x in spec["onset_s"]]
    ctx.ev.labels("the file's sound", "the voice-over's first sentence (the gold)")
    ctx.ev.row("onset, s", None if t is None else round(t, 3), "%g to %g" % (lo, hi), t is not None and lo <= t <= hi)
    ctx.ev.row("correlation with the gold's first sentence", round(r, 3), "at least %s" % spec.get("corr_min", 0.5),
               r >= float(spec.get("corr_min", 0.5)))
    bad = []
    if t is None or r < float(spec.get("corr_min", 0.5)):
        bad.append("the voice-over is not found (best correlation %.2f)" % r)
    elif not lo <= t <= hi:
        bad.append("the voice-over starts at %.2f s, want %g to %g" % (t, lo, hi))
    if spec.get("same_as") and not bad:
        other = must_of(spec["same_as"].get("file"), ctx)
        t2, r2 = first_onset(other, gold, truth)
        if t2 is None or abs(t2 - t) > float(spec["same_as"].get("tol_s", 0.1)):
            bad.append("it starts at %.2f s here and %s s in %s" % (t, "?" if t2 is None else "%.2f" % t2,
                                                                  other.name))
    return Outcome(not bad, "%s: %s" % (p.name, "; ".join(bad) or "the voice-over starts at %.2f s (correlation %.2f)" % (
        t, r)), {"onset_s": None if t is None else round(t, 3), "corr": round(r, 3)})


def _db(x: Any) -> float:
    import numpy as np

    return float(20 * np.log10(np.sqrt((x ** 2).mean()) + 1e-12)) if x.size else float("-inf")


@check("audio_voiceover_clean", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "raw", "gold", "truth", "words_kept", "hiss_down", "cough_gone"),
       required=("raw", "gold", "truth"))
def audio_voiceover_clean(spec: dict, ctx: Ctx) -> Outcome:
    """A cleaned voice-over (S6's semantics, 48 kHz mono, seconds of the raw file from ``truth``):
 ``words_kept`` {corr_min, shift_s [lo, hi]}: each sentence of the gold (s0 - 0.03 to s1 + 0.03) is found in the
 file over starts s0 - 0.03 + lo - 0.5 to s0 - 0.03 + hi + 0.5 with correlation at least corr_min and its shift in
 [lo, hi]. ``hiss_down`` {drop_db_min}: each noise-only window not within 0.05 s of the cough, shrunk by 0.03 s a
 side and at least 0.15 s long, moved by the shift of the last sentence ending before it (the first sentence's for
 the first), skipped when under 0.1 s of it is left in the file; at least 3 windows, each at least drop_db_min
 quieter (RMS) than the raw's. ``cough_gone`` {between_sentences [i, j], peak_dbfs_max}: the file between
 sentence i's end and sentence j's start (each moved by its shift, 0.02 s inside) peaks at most peak_dbfs_max."""
    import numpy as np

    p = media_file(spec, ctx)
    x, g, raw = pcm(p), pcm(ctx.ref(spec["gold"])), pcm(ctx.ref(spec["raw"]))
    truth = truth_of(ctx, spec)
    sents = [tuple(float(v) for v in s["speech"]) for s in truth["sentences"]]
    wk = spec.get("words_kept") or {}
    lo, hi = [float(v) for v in wk.get("shift_s", [-0.7, 0.05])]
    shifts, bad, notes = [], [], []
    for i, (s0, s1) in enumerate(sents, 1):
        a = s0 - 0.03
        seg = g[int(a * SR):int((s1 + 0.03) * SR)]
        st, r = ncc_search(x, seg, int((a + lo - 0.5) * SR), int((a + hi + 0.5) * SR))
        sh = None if st is None else st / float(SR) - a
        shifts.append(sh if sh is not None else 0.0)
        if wk:
            ctx.ev.row("sentence %d: correlation, shift s" % i, "%.2f, %s" % (r, "?" if sh is None else "%.2f" % sh),
                       "at least %s, shift %g to %g" % (wk.get("corr_min", 0.8), lo, hi),
                       sh is not None and r >= float(wk.get("corr_min", 0.8)) and lo <= sh <= hi)
        if wk and (sh is None or r < float(wk.get("corr_min", 0.8)) or not lo <= sh <= hi):
            bad.append("sentence %d: correlation %.2f, shift %s s" % (i, r, "?" if sh is None else "%.2f" % sh))
    if wk and not bad:
        notes.append("all %d sentences kept (shifts %s s)" % (len(sents), ["%.2f" % s for s in shifts]))
    cough = [float(v) for v in truth.get("cough") or [0, 0]]
    if spec.get("hiss_down"):
        drops = []
        # relative_to_speech (studio_multi_2: the hum is removed and the file then leveled): the file's
        # gap levels are taken back by the file's own gain over the sentences (file speech dB minus raw speech dB),
        # so a louder or quieter export is neither credited nor charged; the drop is the noise against the speech
        gain = 0.0
        if spec["hiss_down"].get("relative_to_speech"):
            fx = np.concatenate([x[int(max(0.0, s0 + sh) * SR):int(max(0.0, s1 + sh) * SR)] for (s0, s1), sh in zip(sents, shifts)])
            rx = np.concatenate([raw[int(s0 * SR):int(s1 * SR)] for s0, s1 in sents])
            gain = _db(fx) - _db(rx)
            ctx.ev.row("the file's gain over the sentences, dB", round(gain, 2), "(taken back from each gap)", None)
        for w0, w1 in truth.get("noise_only") or []:
            if w1 > cough[0] - 0.05 and w0 < cough[1] + 0.05:
                continue
            w0, w1 = w0 + 0.03, w1 - 0.03
            if w1 - w0 < 0.15:
                continue
            k = max([i for i, (s0, s1) in enumerate(sents) if s1 <= w0] or [0])
            m0, m1 = w0 + shifts[k], w1 + shifts[k]
            m0c, m1c = max(0.0, m0), min(x.size / float(SR), m1)
            if m1c - m0c < 0.1:
                continue
            fw = x[int(m0c * SR):int(m1c * SR)]
            rw = raw[int(w0 * SR):int(w1 * SR)]
            drops.append(_db(rw) - (_db(fw) - gain))
            ctx.ev.row("gap %.2f to %.2f s: raw dB, file dB, drop" % (w0, w1),
                       "%.1f, %.1f, %.1f" % (_db(rw), _db(fw), drops[-1]),
                       "a drop of at least %s dB" % spec["hiss_down"].get("drop_db_min", 3.0),
                       drops[-1] >= float(spec["hiss_down"].get("drop_db_min", 3.0)))
        need = float(spec["hiss_down"].get("drop_db_min", 3.0))
        if len(drops) < 3 or min(drops) < need:
            bad.append("hiss: %d windows, drops %s dB (want at least 3, each %s or more)" % (
                len(drops), ["%.1f" % d for d in drops], need))
        else:
            notes.append("hiss down %.1f to %.1f dB in %d gaps" % (min(drops), max(drops), len(drops)))
    if spec.get("cough_gone"):
        cg = spec["cough_gone"]
        i, j = [int(v) for v in cg["between_sentences"]]
        a = sents[i - 1][1] + shifts[i - 1] + 0.02
        b = sents[j - 1][0] + shifts[j - 1] - 0.02
        seg = x[int(max(0.0, a) * SR):int(max(0.0, b) * SR)]
        peak = float(20 * np.log10(np.abs(seg).max() + 1e-12)) if seg.size else float("-inf")
        rseg = raw[int(max(0.0, cough[0]) * SR):int(max(0.0, cough[1]) * SR)]
        rpeak = float(20 * np.log10(np.abs(rseg).max() + 1e-12)) if rseg.size else float("-inf")
        ctx.ev.row("the cough window: peak dBFS (the raw's %.1f)" % rpeak, round(peak, 1),
                   "at most %s" % cg.get("peak_dbfs_max", -30), peak <= float(cg.get("peak_dbfs_max", -30)))
        if peak > float(cg.get("peak_dbfs_max", -30)):
            bad.append("between sentences %d and %d the sound peaks at %.1f dBFS (at most %s)" % (i, j, peak, cg.get("peak_dbfs_max", -30)))
        else:
            notes.append("the cough is gone (peak %.1f dBFS)" % peak)
    if not any(spec.get(k) for k in ("words_kept", "hiss_down", "cough_gone")):
        raise SpecError("audio_voiceover_clean needs words_kept, hiss_down or cough_gone")
    return Outcome(not bad, "%s: %s" % (p.name, "; ".join(bad or notes)))


# ------------------------------------------------------------------ captions
SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    """[(start, end, text)] of an SRT, HTML tags removed, lines joined by a space."""
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        lines = [x for x in block.split("\n") if x.strip()]
        for i, ln in enumerate(lines):
            m = SRT_TIME.search(ln)
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
                b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
                body = re.sub(r"<[^>]+>", "", " ".join(x.strip() for x in lines[i + 1:]))
                cues.append((a, b, " ".join(body.split())))
                break
    return cues


def subtitle_streams(path: Path) -> list[dict]:
    return [s for s in probe(path).get("streams") or [] if s.get("codec_type") == "subtitle"]


def soft_cues(path: Path) -> list:
    try:
        out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:s:0", "-f", "srt", "-"],
                             capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_srt(out.stdout)


def band_changes(path: Path, ref: Path, times: list, band: list, delta: int = 50) -> list[float]:
    """For each time: the share of ``band`` pixels (of a 1280x720 frame) whose luma differs by more than ``delta``
 between the file and the reference at that instant."""
    return [changed_share(frame_gray(path, t, (1280, 720)), frame_gray(ref, t, (1280, 720)), band, delta) for t in times]


def cues_match(got: list, want: list, start_tol: float, end_tol: Optional[float] = None, exact: bool = True) -> bool:
    if len(got) != len(want):
        return False
    for (a, b, t), (c, d, u) in zip(got, want):
        if abs(a - c) > start_tol or (end_tol is not None and abs(b - d) > end_tol):
            return False
        if (t != u) if exact else (norm_text(t) != norm_text(u)):
            return False
    return True


@check("media_captions", roles=("stage", "rubric"),
       needs=lambda s, c: media_needs(s, c) + path_needs(s.get("reference"), c),
       params=("file", "match", "srt", "mode", "reference", "band", "burned_changed_min", "clean_changed_max",
               "clean_at_s", "time_tol_s"), required=("srt",))
def media_captions(spec: dict, ctx: Ctx) -> Outcome:
    """The captions of ``srt`` (a data file) are in the export, ``mode`` soft, burned or soft_or_burned: soft =
 a subtitle stream whose cues (tags removed) equal the SRT's in number and text, starts within ``time_tol_s``
 (default 0.1); burned = at each cue's middle at least ``burned_changed_min`` of the ``band`` pixels differ from
 the ``reference`` export by more than 50 in luma, and at each ``clean_at_s`` time at most ``clean_changed_max``."""
    p = media_file(spec, ctx)
    cues = parse_srt(ctx.ref({"path": spec["srt"]}).read_text(errors="replace"))
    if not cues:
        raise SpecError("the SRT %s has no cues" % spec["srt"])
    mode = spec.get("mode", "soft_or_burned")
    if mode not in ("soft", "burned", "soft_or_burned"):
        raise SpecError("mode is soft, burned or soft_or_burned")
    notes = []
    if mode in ("soft", "soft_or_burned"):
        if subtitle_streams(p):
            got = soft_cues(p)
            if cues_match(got, cues, float(spec.get("time_tol_s", 0.1))):
                return Outcome(True, "%s: a subtitle track with the %d cues of %s" % (p.name, len(cues), spec["srt"]))
            notes.append("its subtitle track's %d cues do not match the SRT's %d" % (len(got), len(cues)))
        else:
            notes.append("no subtitle track")
    if mode in ("burned", "soft_or_burned"):
        if not spec.get("reference") or not spec.get("band"):
            raise SpecError("burned captions need reference and band")
        ref = must_of(spec["reference"], ctx)
        ch = band_changes(p, ref, [(a + b) / 2.0 for a, b, _t in cues], spec["band"])
        clean = band_changes(p, ref, [float(t) for t in spec.get("clean_at_s") or []], spec["band"])
        lo, hi = float(spec.get("burned_changed_min", 0.01)), float(spec.get("clean_changed_max", 0.002))
        ctx.ev.labels("the export's caption band against the reference %s" % ref.name, "what the captions rule asks")
        for (a, b, txt), c in zip(cues, ch):
            ctx.ev.row("cue at %.2f s %r: band change" % ((a + b) / 2.0, txt[:40]), round(c, 4), "at least %g" % lo, c >= lo)
        for t, c in zip(spec.get("clean_at_s") or [], clean):
            ctx.ev.row("clean at %s s: band change" % t, round(c, 4), "at most %g" % hi, c <= hi)
        if all(c >= lo for c in ch) and all(c <= hi for c in clean):
            return Outcome(True, "%s: the captions are burned in (band change %.3f to %.3f at the cues)" % (p.name, min(ch), max(ch)))
        notes.append("not burned in (band change at the cues %s, at least %g; away from them %s, at most %g)" % (
            ["%.3f" % c for c in ch[:6]], lo, ["%.3f" % c for c in clean], hi))
    return Outcome(False, "%s: %s" % (p.name, "; ".join(notes)))


def subtitles_state(spec: dict, ctx: Ctx) -> tuple[bool, str]:
    """value_landed's ``subtitles`` {streams, codec, cues_like {srt, time_tol_s, text: exact}} and ``not_burned``
 {reference, band, at: cue_midpoints, changed_max} on ``file``."""
    p = must_of(spec["file"], ctx)
    bad, notes = [], []
    sub = spec.get("subtitles")
    cues = None
    if sub:
        st = subtitle_streams(p)
        if sub.get("streams") is not None and len(st) != int(sub["streams"]):
            bad.append("%d subtitle streams, want %s" % (len(st), sub["streams"]))
        if sub.get("codec") and not all(norm_text(s.get("codec_name")) == norm_text(sub["codec"]) for s in st):
            bad.append("subtitle codec %s, want %s" % ([s.get("codec_name") for s in st], sub["codec"]))
        cl = sub.get("cues_like")
        if cl:
            cues = parse_srt(ctx.ref({"path": cl["srt"]}).read_text(errors="replace"))
            tol = float(cl.get("time_tol_s", 0.05))
            got = soft_cues(p) if st else []
            if not cues_match(got, cues, tol, tol, exact=cl.get("text", "exact") == "exact"):
                bad.append("the subtitle cues (%d) do not match %s (%d)" % (len(got), cl["srt"], len(cues)))
        if not bad:
            notes.append("a %s subtitle track with the SRT's cues" % sub.get("codec", ""))
    nb = spec.get("not_burned")
    if nb:
        if cues is None:
            src = (sub or {}).get("cues_like", {}).get("srt") or nb.get("srt")
            if not src:
                raise SpecError("not_burned at cue_midpoints needs the SRT (subtitles.cues_like.srt or not_burned.srt)")
            cues = parse_srt(ctx.ref({"path": src}).read_text(errors="replace"))
        ch = band_changes(p, must_of(nb["reference"], ctx), [(a + b) / 2.0 for a, b, _t in cues], nb["band"])
        if max(ch or [0.0]) > float(nb.get("changed_max", 0.002)):
            bad.append("the caption band changes by up to %.4f against the reference (at most %s): burned in" % (
                max(ch), nb.get("changed_max", 0.002)))
        else:
            notes.append("nothing burned into the picture")
    return (not bad), "; ".join(bad or notes)

