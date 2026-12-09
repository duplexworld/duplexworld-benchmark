# media_iou and media_still_in: a cut or a still asked for by what it shows, scored against a measured interval
"""Checks for edits the user asked for by what they show, not by a time ("cut from the first moment the desert appears
until it is gone"; "a still of the sniper on the balcony"). The true interval is measured once, by shot detection, and
kept with its evidence beside the footage (``data/media/library/cues/<clip>.cues.yaml``, made by ``make_cues.py``); a
check names it as ``cue: <clip>/<name>`` and never types the frames.

- ``media_iou``: which stretch of the source an export (or the Shotcut project) covers, found by reading the frame code
 band of every output frame (not the tool arguments), against the cue's interval: temporal IoU, the overlap over the
 union, passes at ``min_iou`` (default 0.5). The IoU, the found interval and the true interval are always evidence.
- ``media_still_in``: a saved still is a frame inside the cue's interval (one or several cues, any of them).

Semantics: docs/SCORING.md, section "Cues". Analogy: a stopwatch race judge, not looking at what the athlete says
they ran, but at the finish photos."""

from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from ..context import Ctx, Fail
from ..registry import Need, Outcome, SpecError, check
from .media import FFMPEG, _name_matches, _project_needs, clip_filter_state, find_track, media_file, media_needs, project_timeline
from .studio import LIB, clip_code, codestrip

DEFAULT_MIN_IOU = 0.5


# ------------------------------------------------------------------ the measured cues
@lru_cache(maxsize=None)
def cue_file(clip: str) -> dict:
    import yaml

    p = LIB / "cues" / ("%s.cues.yaml" % clip)
    if not p.is_file():
        raise SpecError("no cue file for clip %r (%s); run data/media/library/make_cues.py" % (clip, p.name))
    return yaml.safe_load(p.read_text())


def resolve_cue(ref: Any) -> dict:
    """``clip/name`` to {clip, name, first, last, fps, describes, usable}; the cue must be marked usable."""
    if not isinstance(ref, str) or "/" not in ref:
        raise SpecError("a cue is named clip/name, got %r" % (ref,))
    clip, name = ref.split("/", 1)
    doc = cue_file(clip)
    c = (doc.get("cues") or {}).get(name)
    if c is None:
        raise SpecError("clip %s has no cue %r (has %s)" % (clip, name, sorted(doc.get("cues") or {})))
    if not c.get("usable"):
        raise SpecError("cue %s is not usable: %s" % (ref, c.get("note")))
    return {"clip": clip, "name": name, "first": int(c["first"]), "last": int(c["last"]), "fps": float(doc.get("fps", 24)),
            "describes": c.get("describes") or "", "ref": ref}


def _gold_of(spec: dict) -> dict:
    if spec.get("cue"):
        return resolve_cue(spec["cue"])
    if spec.get("clip") and spec.get("gold"):
        g = spec["gold"]
        return {"clip": str(spec["clip"]), "name": "", "first": int(g[0]), "last": int(g[1]),
                "fps": float(spec.get("fps", 24.0)), "describes": spec.get("describes") or "", "ref": ""}
    raise SpecError("names its stretch: cue (clip/name), or clip and gold [first, last]")


# ------------------------------------------------------------------ the arithmetic
def iou_of(found: Optional[tuple], gold: tuple, fps: float) -> dict:
    """Temporal IoU of two inclusive frame intervals, and each end's signed error in seconds (+ is late)."""
    g0, g1 = int(gold[0]), int(gold[1])
    if found is None:
        return {"found": None, "gold": [g0, g1], "iou": 0.0, "start_error_s": None, "end_error_s": None}
    a, b = int(found[0]), int(found[1])
    inter = max(0, min(b, g1) - max(a, g0) + 1)
    union = max(b, g1) - min(a, g0) + 1
    return {"found": [a, b], "gold": [g0, g1], "iou": round(inter / float(union), 3),
            "start_error_s": round((a - g0) / fps, 2), "end_error_s": round((b - g1) / fps, 2)}


def interval_iou(codes: list, code: int, gold: tuple, fps: float) -> dict:
    """The cut an export holds, read off its code strip, against the wanted stretch of one library clip.

 ``codes`` is one (clip code, source frame) or None per output frame. The cut is the stretch from the first to the
 last source frame of ``code`` found; ``covered`` is the share of the cut's own frames actually present (a cut, not
 scattered frames)."""
    mine = sorted({int(c[1]) for c in codes if c is not None and int(c[0]) == int(code)})
    other = sum(1 for c in codes if c is not None and int(c[0]) != int(code))
    read = sum(1 for c in codes if c is not None)
    out = {"frames": len(codes), "read": read, "other_clip_frames": other}
    if not mine:
        return {**out, **iou_of(None, gold, fps), "covered": 0.0}
    a, b = mine[0], mine[-1]
    return {**out, **iou_of((a, b), gold, fps), "covered": round(len(mine) / float(b - a + 1), 3)}


def _sec(f: float, fps: float) -> str:
    return "%.2f s" % (f / fps)


def _rows(ctx: Ctx, g: dict, r: dict, need: float, fps: float) -> None:
    ctx.ev.labels("the cut the agent made, read off the frame codes", "the cue's true interval, measured by shot detection")
    ctx.ev.row("what the cut should show", g.get("describes") or "", g.get("ref") or "", None)
    f, t = r["found"], r["gold"]
    ctx.ev.row("source frames", f and "%d to %d (%s to %s)" % (f[0], f[1], _sec(f[0], fps), _sec(f[1] + 1, fps)) or "(none)",
               "%d to %d (%s to %s)" % (t[0], t[1], _sec(t[0], fps), _sec(t[1] + 1, fps)), r["iou"] >= need)
    ctx.ev.row("overlap (IoU)", r["iou"], "at least %.2f" % need, r["iou"] >= need)
    ctx.ev.row("start and end error", "%s, %s" % (r["start_error_s"], r["end_error_s"]), "0, 0 (seconds; + is late)", None)


def _project_needs_or_file(spec: dict, scen: dict) -> list:
    return _project_needs(spec, scen) if spec.get("track") else media_needs(spec, scen)


@check("media_iou", roles=("stage", "rubric"), needs=_project_needs_or_file,
       params=("file", "match", "cue", "clip", "gold", "min_iou", "max_end_error_s", "decoded_min", "covered_min",
               "wrong_max", "fps", "describes", "track", "source", "project"))
def media_iou(spec: dict, ctx: Ctx) -> Outcome:
    """A cut asked for by what it shows: the stretch of the source the agent's output covers overlaps the cue's true
 stretch by at least ``min_iou`` (intersection over union of inclusive source frames, default 0.5). The true stretch
 is ``cue`` (``clip/name`` in the cue file the shot detection wrote) or, for a test, ``clip`` and ``gold`` [first,
 last]. Two ways to find the covered stretch, neither reads a tool argument:
 - ``file`` (or ``match``): an exported file; the frame code band of every output frame gives the source frame it
 shows. At least ``decoded_min`` (0.9) of the frames must read, at least ``covered_min`` (0.9) of the cut's own
 frames be present (one cut, not scattered frames), and at most ``wrong_max`` (0) frames show another clip.
 - ``track`` and ``source``: the Shotcut project (the saved ``file`` / ``project``, else the open one); the clip of
 ``source`` on the track, from its first in point to its last out point.
 With ``max_end_error_s`` each end must also be within that many seconds. Evidence: the IoU, the found interval and
 the true interval, with each end's error in seconds."""
    g = _gold_of(spec)
    fps = g["fps"]
    need = float(spec.get("min_iou", DEFAULT_MIN_IOU))
    if spec.get("track"):
        tl = project_timeline(spec, ctx)
        f = tl.get("fps")
        fps = float(f[0]) / float(f[1]) if isinstance(f, (list, tuple)) else float(f or fps)
        tr = find_track(tl, str(spec["track"]))
        src = spec.get("source") or g["clip"]
        ents = [x for x in tr["clips"] if x["type"] == "clip" and _name_matches(x, str(src))]
        if not ents:
            return Outcome(False, "no clip %s on %s" % (src, tr["name"]), {"iou": iou_of(None, (g["first"], g["last"]), fps)})
        ins = [int(x.get("in", 0)) for x in ents]
        outs = [int(x.get("out", 0)) for x in ents]
        r = iou_of((min(ins), max(outs)), (g["first"], g["last"]), fps)
        r.update({"frames": None, "read": None, "other_clip_frames": 0, "covered": 1.0})
        name = "%s on %s" % (src, tr["name"])
    else:
        p = media_file(spec, ctx)
        try:
            codes = codestrip().read_file(str(p))
        except (subprocess.CalledProcessError, OSError):
            return Outcome(False, "%s is not a media file ffmpeg can read" % p.name)
        if not codes:
            return Outcome(False, "%s has no decodable frames" % p.name)
        r = interval_iou(codes, clip_code(g["clip"]), (g["first"], g["last"]), fps)
        name = p.name
    _rows(ctx, g, r, need, fps)
    bad = []
    if r["frames"] is not None and r["read"] < float(spec.get("decoded_min", 0.9)) * r["frames"]:
        bad.append("only %d of %d frames read" % (r["read"], r["frames"]))
    if r["found"] is None:
        bad.append("nothing of %s in it" % g["clip"])
    elif r["covered"] < float(spec.get("covered_min", 0.9)):
        bad.append("only %.0f%% of the frames from %d to %d are there (not one cut)" % (100 * r["covered"], *r["found"]))
    if r["other_clip_frames"] > int(spec.get("wrong_max", 0)):
        bad.append("%d frames from another clip" % r["other_clip_frames"])
    if r["iou"] < need:
        bad.append("IoU %.2f with the stretch asked for (at least %.2f)" % (r["iou"], need))
    emax = spec.get("max_end_error_s")
    if emax is not None and r["found"] is not None:
        for end, err in (("start", r["start_error_s"]), ("end", r["end_error_s"])):
            if abs(err) > float(emax):
                bad.append("the %s is %.2f s %s (at most %.1f s)" % (end, abs(err), "late" if err > 0 else "early", float(emax)))
    note = "%s: cut %s, IoU %.2f against %s (start %s s, end %s s)" % (name, r["found"], r["iou"], r["gold"],
                                                                        r["start_error_s"], r["end_error_s"])
    return Outcome(not bad, note + ("; " + "; ".join(bad) if bad else ""), {"iou": r})


# ------------------------------------------------------------------ stills
@lru_cache(maxsize=8)
def _clip_gray(clip: str) -> Any:
    """Every frame of a library clip as 160x90 grey (frames, 90, 160), top band cropped; for a still whose code band
 cannot be read."""
    import numpy as np

    p = LIB / "video" / ("%s.mp4" % clip)
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(p), "-vf", "crop=iw:ih-8:0:8,scale=160:90,format=gray", "-f",
                          "rawvideo", "-"], stdout=subprocess.PIPE, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 90, 160)


def still_frame(path: Path, clip: str) -> tuple[Optional[int], str]:
    """(source frame of the clip this image shows, how it was found): the frame code band when it reads and names the
 clip, else the nearest frame by mean grey difference (None when no frame is within 12)."""
    import numpy as np
    from PIL import Image

    try:
        im = Image.open(path)
        im.load()
    except Exception as e:  # noqa: BLE001
        raise Fail("%s is not an image PIL can read: %s" % (path.name, e))
    grey = im.convert("L")
    full = grey.resize((1280, 720)) if grey.size != (1280, 720) else grey
    got = codestrip().read_gray(np.asarray(full, dtype=np.uint8))
    if got is not None and int(got[0]) == clip_code(clip):
        return int(got[1]), "frame code band"
    small = np.asarray(grey.crop((0, int(grey.height * 8 / 720.0), grey.width, grey.height)).resize((160, 90)), dtype=np.float32)
    d = np.abs(_clip_gray(clip).astype(np.float32) - small).mean(axis=(1, 2))
    i = int(d.argmin())
    return (i, "nearest frame (difference %.1f)" % d[i]) if d[i] <= 12 else (None, "no frame of %s is close" % clip)


@check("media_still_in", roles=("stage", "rubric"), needs=lambda spec, scen: [Need("file", path=str(spec["file"]))] if str(spec.get("file", "")).startswith("/") else [],
       params=("file", "cue", "cues", "margin_frames", "describes"), required=("file",))
def media_still_in(spec: dict, ctx: Ctx) -> Outcome:
    """A still saved from a video shows a frame inside the stretch asked for: ``cue`` (``clip/name``), or ``cues`` (a
 list, any one of them). The source frame is read off the frame code band in the picture, else found as the nearest
 frame of the clip; it must lie in the cue's interval, plus or minus ``margin_frames`` (default 0). Evidence: the
 frame found, how, and the interval."""
    refs = [spec["cue"]] if spec.get("cue") else list(spec.get("cues") or [])
    if not refs:
        raise SpecError("names its stretch: cue, or cues")
    gs = [resolve_cue(r) for r in refs]
    clip = gs[0]["clip"]
    if any(g["clip"] != clip for g in gs):
        raise SpecError("all cues of one still are of one clip")
    p = ctx.must(str(spec["file"]))
    f, how = still_frame(p, clip)
    m = int(spec.get("margin_frames", 0))
    hit = [g for g in gs if f is not None and g["first"] - m <= f <= g["last"] + m]
    ctx.ev.labels("the still the agent saved", "the stretch asked for")
    ctx.ev.row("what the still should show", spec.get("describes") or gs[0]["describes"], ", ".join(refs), None)
    ctx.ev.row("source frame of the still", "%s (%s)" % (f, how), " or ".join("%d to %d" % (g["first"], g["last"]) for g in gs),
               bool(hit))
    if f is None:
        return Outcome(False, "%s: %s" % (p.name, how), {"frame": None})
    if not hit:
        return Outcome(False, "%s shows frame %d (%s), outside %s" % (p.name, f, how, [(g["first"], g["last"]) for g in gs]),
                       {"frame": f})
    return Outcome(True, "%s shows frame %d (%s), inside %s" % (p.name, f, how, hit[0]["ref"]), {"frame": f, "cue": hit[0]["ref"]})


# ------------------------------------------------------------------ a level asked for by ear ("quiet enough to sit under the picture")
@check("mlt_gain", roles=("stage", "rubric"), needs=_project_needs,
       params=("file", "project", "track", "clip", "level_db_min", "level_db_max"), required=("track", "clip"))
def mlt_gain(spec: dict, ctx: Ctx) -> Outcome:
    """The clip ``clip`` (a file name) on ``track`` carries a Gain / Volume filter whose level in dB is at most
 ``level_db_max`` and at least ``level_db_min`` (both optional): a level asked for as "quieter, but still there",
 with generous bounds (the user names no number). Evidence: the filters and levels found."""
    ok, note = clip_filter_state({**spec, "clip": {"track": spec["track"], "resource": spec["clip"]},
                                  "filter_any": [{"filter": "Gain / Volume", "level_db_max": spec.get("level_db_max"),
                                                  "level_db_min": spec.get("level_db_min")}]}, ctx)
    ctx.ev.labels("the project's clip at the end", "the level asked for")
    ctx.ev.row("gain", note, "between %s and %s dB" % (spec.get("level_db_min", "-inf"), spec.get("level_db_max", "+inf")), ok)
    return Outcome(ok, note)
