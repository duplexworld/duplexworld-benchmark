# Studio check kinds: Shotcut projects (MLT), media files (ffprobe, ffmpeg), images (PIL, numpy)
"""Checks on what the Studio apps leave behind. A Shotcut project is read with own MLT model
(``vm/app_ops/shotcut.Project``: the same reading the tools use, so a check and a tool never disagree about the
timeline). Media files are probed with the host's ffprobe and ffmpeg; images with PIL and numpy. Times on a timeline
are frames at the project's rate. Semantics: docs/SCORING.md, section "Studio"."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Optional

from ..context import Ctx, Fail, file_needs, norm_text, param
from ..registry import Need, Outcome, SpecError, check

FFPROBE, FFMPEG = "ffprobe", "ffmpeg"


# ------------------------------------------------------------------ Shotcut projects
def timeline(path: Path) -> dict:
    """summary of a Shotcut project: {fps, width, height, length, tracks: [{name, kind, clips: [{name, start,
 end, in, out, file, filters}], filters}]} (frames)."""
    from ...vm.app_ops import shotcut  # noqa: the VM module, stdlib only

    try:
        return shotcut.Project.load(str(path)).summary()
    except Exception as e:  # noqa: BLE001 - a project that cannot be read is a no
        raise Fail("the project %s cannot be read: %s" % (Path(path).name, getattr(e, "message", e)))


def _project_needs(spec: dict, scen: dict) -> list:
    """The project file named by ``file`` or ``project``; with neither, Shotcut's snapshot (its open project)."""
    p = spec.get("file") or spec.get("project")
    if isinstance(p, str) and p.startswith("/"):
        return [Need("file", path=p)]
    return [Need("snapshot", app="shotcut")]


def project_timeline(spec: dict, ctx: Ctx) -> dict:
    """The timeline a part reads: the saved project at ``file`` / ``project``, else the project Shotcut has open (its
 ``shotcut.snapshot``), which may hold edits not saved yet."""
    p = spec.get("file") or spec.get("project")
    if p:
        return timeline(ctx.must(str(p)))
    snap = ctx.state.snapshot("shotcut")
    if not snap.get("timeline"):
        raise Fail("Shotcut had no project open at the end of the call")
    return snap["timeline"]


def start_timeline(spec: dict, ctx: Ctx) -> dict:
    p = spec.get("file") or spec.get("project")
    if not p:
        snap = ctx.state.snapshot("shotcut")
        p = snap.get("project") or (snap.get("timeline") or {}).get("path")
    return timeline(ctx.ref("start", str(p)))


def _range_ok(got: int, want: Any, tol: int, fps: float) -> bool:
    """A frame against a number (within tol) or an inclusive [lo, hi] range."""
    if isinstance(want, list) and len(want) == 2:
        return _frames(want[0], fps) <= got <= _frames(want[1], fps)
    return abs(got - _frames(want, fps)) <= tol


def merged(clips: list[dict]) -> list[dict]:
    """Adjacent clips of the same file whose source and timeline frames both run on (a split left in place) as one."""
    out: list[dict] = []
    for c in clips:
        if out and out[-1].get("file") == c.get("file") and out[-1]["end"] == c["start"] and \
                out[-1]["out"] is not None and c["in"] == out[-1]["out"] + 1:
            out[-1] = dict(out[-1], end=c["end"], out=c["out"], filters=(out[-1].get("filters") or []) + (c.get("filters") or []))
        else:
            out.append(dict(c))
    return out


def find_track(tl: dict, name: str) -> dict:
    tracks = tl.get("tracks") or []
    if name in ("first_audio", "first_video"):
        kind = name.split("_")[1]
        ts = [t for t in tracks if t["kind"] == kind]
        if kind == "video":
            ts = list(reversed(ts))     # display order is top first; V1 is the last video track
        if not ts:
            raise Fail("the project has no %s track" % kind)
        return ts[0]
    for t in tracks:
        if norm_text(t["name"]) == norm_text(name):
            return t
    raise Fail("the project has no track %s (tracks %s)" % (name, [t["name"] for t in tracks]))


def _clip_name(c: dict) -> str:
    return norm_text(c.get("name"))


def fold(text: str) -> str:
    """Accents folded away ("café" to "cafe", S6 loop 3): NFKD, combining marks dropped."""
    import unicodedata

    return "".join(ch for ch in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(ch))


def loose(name: Any) -> str:
    """A file name compared loosely: no folder, no extension, accents folded, lower case, letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", fold(Path(str(name or "")).stem).lower())


def _name_matches(c: dict, want: str) -> bool:
    w = loose(want)
    return bool(w) and w in (loose(c.get("name")), loose(c.get("file")))


def _frames(v: Any, fps: float) -> int:
    """Frames from an int, a float of seconds suffixed s ("8.8s"), or a clock time ("00:00:08.80")."""
    if isinstance(v, bool):
        raise SpecError("a time is frames or a clock time, not %r" % v)
    if isinstance(v, int):
        return v
    s = str(v).strip()
    if s.endswith("s"):
        return int(round(float(s[:-1]) * fps))
    if ":" in s:
        parts = [float(x) for x in s.split(":")]
        secs = sum(x * 60 ** i for i, x in enumerate(reversed(parts)))
        return int(round(secs * fps))
    return int(round(float(s)))


@check("mlt_track_entries", roles=("stage", "rubric"), needs=_project_needs,
       params=("file", "project", "track", "expect", "entries", "exactly", "tol", "no_filters_on", "merge_contiguous",
               "no_leading_gap", "compare"), required=("track",))
def mlt_track_entries(spec: dict, ctx: Ctx) -> Outcome:
    """The track's clips in order match ``expect`` (alias ``entries``): each {``name`` or ``file`` (the clip's name
 or its file's, extension optional), any of ``start``, ``end``, ``in``, ``out``, ``length`` as frames or clock
 times within ``tol`` (default 0), or an inclusive [lo, hi]}; ``expect: start``: the same clips, files and frames as
 the start project's track. ``merge_contiguous``: a split left in place counts as one clip. ``no_leading_gap``: the
 first clip starts at frame 0. ``exactly``: no other clip on the track (``expect: start`` implies it).
 ``no_filters_on``: these 1-based clips carry no filter. The timeline is ``file`` / ``project``, else the
 project Shotcut has open."""
    tl = project_timeline(spec, ctx)
    fps = tl["fps"][0] / tl["fps"][1]
    tr = find_track(tl, str(spec["track"]))
    clips = [c for c in tr["clips"] if c["type"] == "clip"]
    if spec.get("merge_contiguous"):
        clips = merged(clips)
    exp = spec.get("expect", spec.get("entries"))
    exactly = bool(spec.get("exactly")) or "entries" in spec      # S5: the count equals the entries
    if exp == "start":   # S6: every timeline frame plays the same file and source frame as at the start
        clips = merged(clips)
        st = find_track(start_timeline(spec, ctx), str(spec["track"]))
        exp = [{"file": Path(str(c.get("file") or c["name"])).name, "start": c["start"], "end": c["end"],
                "in": c["in"], "out": c["out"]} for c in merged([c for c in st["clips"] if c["type"] == "clip"])]
        exactly = True
    if not isinstance(exp, list):
        raise SpecError("expect (or entries) is a list of clips, or start")
    tol_all = int(spec.get("tol", 0))
    bad, j = [], 0
    ctx.ev.labels("track %s of the project at the end (frames)" % tr["name"],
                  "the start project's track" if spec.get("expect") == "start" else "the clips the scenario names")
    for k in range(max(len(clips), len(exp))):
        c = clips[k] if k < len(clips) else None
        e = exp[k] if k < len(exp) else None
        ctx.ev.row("clip %d" % (k + 1),
                   {"name": c["name"], "start": c["start"], "end": c["end"], "in": c["in"], "out": c["out"]}
                   if c else "(none)", e if e is not None else "(none)", None)
    if spec.get("no_leading_gap") and clips and clips[0]["start"] != 0:
        bad.append("track %s starts with a gap of %d frames" % (tr["name"], clips[0]["start"]))
    for k, e in enumerate(exp):
        want = e.get("name") or e.get("file") if isinstance(e, dict) else None
        if not want:
            raise SpecError("each expected clip has a name or file")
        while j < len(clips) and not _name_matches(clips[j], want) and not exactly:
            j += 1
        if j >= len(clips) or not _name_matches(clips[j], want):
            bad.append("clip %d is not %s (track %s holds %s)" % (k + 1, want, tr["name"], [c["name"] for c in clips]))
            break
        c = clips[j]
        tol = int(e.get("tol", tol_all))
        got = {"start": c["start"], "end": c["end"], "in": c["in"], "out": c["out"], "length": c["end"] - c["start"]}
        for f in ("start", "end", "in", "out", "length"):
            if f in e and not _range_ok(got[f], e[f], tol, fps):
                bad.append("%s %s is frame %d, want %s" % (want, f, got[f], e[f]))
        j += 1
    if exactly and not bad and len(clips) != len(exp):
        bad.append("track %s holds %d clips, want exactly %d" % (tr["name"], len(clips), len(exp)))
    for n in spec.get("no_filters_on") or []:
        if 1 <= int(n) <= len(clips) and clips[int(n) - 1].get("filters"):
            bad.append("clip %d (%s) carries filters %s" % (int(n), clips[int(n) - 1]["name"],
                                                           [f["name"] for f in clips[int(n) - 1]["filters"]]))
    ctx.ev.row("the verdict", "; ".join(bad) or "as asked", "every clip as named, in order", not bad)
    if bad:
        return Outcome(False, "; ".join(bad))
    return Outcome(True, "track %s holds %s as asked" % (tr["name"], [
        "%s %d-%d" % (c["name"], c["in"], c["out"]) for c in clips]))


def pick_clip(tr: dict, which: Any) -> Optional[dict]:
    clips = [c for c in tr["clips"] if c["type"] == "clip"]
    if not clips:
        return None
    if which in ("last", -1):
        return clips[-1]
    if which == "first":
        return clips[0]
    if isinstance(which, int):
        return clips[which - 1] if 1 <= which <= len(clips) else None
    if isinstance(which, dict):
        which = which.get("resource") or which.get("file") or which.get("name")
    return next((c for c in clips if _name_matches(c, str(which))), None)


def filter_frames(f: dict, fps: float) -> Optional[int]:
    """A fade's length (shotcut:animIn / animOut), else the filter's span in frames."""
    for k in ("shotcut:animOut", "shotcut:animIn"):
        if f.get(k) and _frames(f[k], fps) > 0:
            return _frames(f[k], fps)
    if f.get("in") is not None and f.get("out") is not None:
        return _frames(f["out"], fps) - _frames(f["in"], fps) + 1
    return None


@check("mlt_filter", roles=("stage", "rubric"), needs=_project_needs,
       params=("file", "project", "track", "clip", "filter", "params", "present", "frames"), required=("track", "filter"))
def mlt_filter(spec: dict, ctx: Ctx) -> Outcome:
    """The clip (``clip``: its name or file, a 1-based number, first or last; the track itself when absent) carries
 a filter named ``filter`` (the Filters panel name or its MLT service, any case) whose ``params`` each equal
 (numbers within 1e-6, else text, any case) and, with ``frames`` (a number or [lo, hi]), whose fade length (or
 span) in frames fits; ``present: false``: it carries none."""
    tl = project_timeline(spec, ctx)
    fps = tl["fps"][0] / tl["fps"][1]
    tr = find_track(tl, str(spec["track"]))
    if spec.get("clip") is None:
        owner, where = tr, "track %s" % tr["name"]
    else:
        hit = pick_clip(tr, spec["clip"])
        if hit is None:
            return Outcome(False, "no clip %s on %s" % (spec["clip"], tr["name"]))
        owner, where = hit, "%s on %s" % (hit["name"], tr["name"])
    fs = [f for f in owner.get("filters") or [] if norm_text(f.get("name")) == norm_text(spec["filter"])
          or norm_text(f.get("service")) == norm_text(spec["filter"])]
    ctx.ev.labels("the project's %s at the end" % where, "the filter the scenario asks for")
    ctx.ev.row("filters on %s" % where, [f.get("name") for f in owner.get("filters") or []] or "(none)",
               "%s %s" % ("no" if spec.get("present") is False else "a", spec["filter"]),
               (not fs) if spec.get("present") is False else bool(fs))
    for f in fs[:3]:
        n = filter_frames(f, fps)
        ctx.ev.row("%s: %s" % (f.get("name"), ", ".join("%s %s" % (k, f.get(k)) for k in (spec.get("params") or {}))
                               or "frames"),
                   ", ".join(str(f.get(k)) for k in (spec.get("params") or {})) or n,
                   ", ".join(str(v) for v in (spec.get("params") or {}).values()) or spec.get("frames", "(any)"), None)
    if spec.get("present") is False:
        return Outcome(not fs, "%s %s" % (where, "carries %s" % spec["filter"] if fs else "carries no %s" % spec["filter"]))
    if not fs:
        return Outcome(False, "%s carries no %s filter (filters %s)" % (where, spec["filter"],
                                                                        [f.get("name") for f in owner.get("filters") or []]))
    want = spec.get("params") or {}
    for f in fs:
        if not all(same_param(f.get(k), v) for k, v in want.items()):
            continue
        if spec.get("frames") is not None:
            n = filter_frames(f, fps)
            if n is None or not _range_ok(n, spec["frames"], 0, fps):
                return Outcome(False, "%s carries %s lasting %s frames, want %s" % (where, spec["filter"], n, spec["frames"]))
        return Outcome(True, "%s carries %s%s" % (where, spec["filter"], " with %s" % want if want else ""))
    return Outcome(False, "%s carries %s, but not with %s (it has %s)" % (
        where, spec["filter"], want, {k: fs[0].get(k) for k in want}))


def same_param(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) <= 1e-6
    except (TypeError, ValueError):
        return norm_text(a) == norm_text(b)


@check("mlt_clip_present", roles=("stage", "rubric"), needs=_project_needs,
       params=("file", "project", "resource", "on", "not_on", "count"), required=("resource",))
def mlt_clip_present(spec: dict, ctx: Ctx) -> Outcome:
    """A clip of ``resource`` (its file's name, extension optional) is on some track (``on``: one of these tracks;
 ``not_on``: none of these), ``count`` times when given (at least once otherwise)."""
    tl = project_timeline(spec, ctx)
    on = [norm_text(t) for t in spec.get("on") or []]
    not_on = [norm_text(t) for t in spec.get("not_on") or []]
    hits = [(t["name"], c) for t in tl.get("tracks") or [] for c in t["clips"]
            if c["type"] == "clip" and _name_matches(c, str(spec["resource"]))]
    good = [(n, c) for n, c in hits if (not on or norm_text(n) in on) and norm_text(n) not in not_on]
    bad = [(n, c) for n, c in hits if norm_text(n) in not_on]
    want = spec.get("count")
    ok = (len(good) == int(want)) if want is not None else bool(good)
    ok = ok and not bad
    where = ", ".join("%s at frame %d" % (n, c["start"]) for n, c in hits) or "nowhere"
    return Outcome(ok, "%s is on %s" % (spec["resource"], where))


TEXT_SERVICES = ("dynamictext", "qtext", "text", "kdenlivetitle")


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(text or "").lower())


@check("mlt_text", roles=("stage", "rubric"), needs=_project_needs,
       params=("file", "project", "track", "onset", "starts_by_frames", "on_screen_at_frames", "duration_frames",
               "tokens_in_order", "contains", "valign_in", "halign_in"), required=("track",))
def mlt_text(spec: dict, ctx: Ctx) -> Outcome:
    """The text filters (Text: Simple and the like) on the track's clips (or the track) whose text holds
 ``tokens_in_order`` in that order (lower case, hyphens as spaces, other words between allowed; ``contains``: as
 one string) and whose alignment is in ``valign_in`` / ``halign_in``: the union of their spans lasts
 ``duration_frames`` ([lo, hi]) in all and, with ``onset`` {file, source_frame, at_or_after} (the timeline frame
 where that frame of that clip plays; with ``at_or_after: true`` the first timeline frame playing that file at a
 source frame at or after it), starts at most ``starts_by_frames`` after the onset and covers ``on_screen_at_frames`` after
 it (S5's semantics)."""
    tl = project_timeline(spec, ctx)
    fps = tl["fps"][0] / tl["fps"][1]
    tr = find_track(tl, str(spec["track"]))
    spans = []
    for c in tr["clips"]:
        for f in c.get("filters") or []:
            if norm_text(f.get("service")) in TEXT_SERVICES or norm_text(f.get("name")).startswith("text"):
                fin = _frames(f["in"], fps) if f.get("in") is not None else c["in"]
                fout = _frames(f["out"], fps) if f.get("out") is not None else c["out"]
                spans.append((c["start"] + fin - c["in"], c["start"] + fout - c["in"], f))
    for f in tr.get("filters") or []:
        if norm_text(f.get("service")) in TEXT_SERVICES or norm_text(f.get("name")).startswith("text"):
            spans.append((_frames(f.get("in") or 0, fps), _frames(f.get("out") or tl["length"] - 1, fps), f))
    if not spans:
        return Outcome(False, "no text on track %s" % tr["name"])
    onset = None
    if spec.get("onset"):
        o = spec["onset"]
        src = int(o["source_frame"])
        if o.get("at_or_after"):
            # S5: the first timeline frame that plays that file at a source frame at or after source_frame
            cand = [c["start"] + max(src, c["in"]) - c["in"] for c in tr["clips"] if c["type"] == "clip"
                    and _name_matches(c, str(o["file"])) and c["out"] is not None and c["out"] >= src]
            if not cand:
                return Outcome(False, "no frame of %s at or after %d is on track %s, so the text has no onset" % (
                    o["file"], src, tr["name"]))
            onset = min(cand)
        else:
            hit = next((c for c in tr["clips"] if c["type"] == "clip" and _name_matches(c, str(o["file"]))
                        and c["in"] <= src <= c["out"]), None)
            if hit is None:
                return Outcome(False, "frame %d of %s is not on track %s, so the text has no onset" % (
                    src, o["file"], tr["name"]))
            onset = hit["start"] + src - hit["in"]
    want = [str(t).lower() for t in spec.get("tokens_in_order") or []]
    keep, fails = [], []
    for a, b, f in spans:
        why = []
        it = iter(_tokens(str(f.get("argument") or "").replace("-", " ")))
        if want and not all(any(w == t for t in it) for w in want):
            why.append("its words miss %s in order" % want)
        if spec.get("contains") and norm_text(spec["contains"]) not in norm_text(f.get("argument")):
            why.append("it does not hold %r" % spec["contains"])
        for k, key in (("valign_in", "valign"), ("halign_in", "halign")):
            if spec.get(k) and norm_text(f.get(key)) not in [norm_text(x) for x in spec[k]]:
                why.append("%s is %s, want %s" % (key, f.get(key), spec[k]))
        if why:
            fails.append("%r: %s" % (f.get("argument"), "; ".join(why)))
        else:
            keep.append((a, b, f))
    ctx.ev.labels("the texts on the project's %s at the end" % tr["name"], "the text the scenario asks for")
    for a, b, f in spans:
        ctx.ev.row("text frames %d to %d" % (a, b), "%r (%s/%s)" % (f.get("argument"), f.get("halign"), f.get("valign")),
                   "words %s%s%s" % (want or "(any)", ", valign %s" % spec["valign_in"] if spec.get("valign_in") else "",
                                      ", halign %s" % spec["halign_in"] if spec.get("halign_in") else ""),
                   any(f is k[2] for k in keep))
    if not keep:
        return Outcome(False, "no text on %s as asked (%s)" % (tr["name"], " | ".join(fails[:3])))
    # S5: the union of the matching texts' spans (a clip split under a text keeps one text on both pieces)
    iv: list = []
    for a, b, _f in sorted(keep, key=lambda x: x[0]):
        if iv and a <= iv[-1][1] + 1:
            iv[-1][1] = max(iv[-1][1], b)
        else:
            iv.append([a, b])
    first, total = iv[0][0], sum(b - a + 1 for a, b in iv)
    if spec.get("duration_frames") is not None:
        ctx.ev.row("frames on screen", total, spec["duration_frames"], _range_ok(total, spec["duration_frames"], 0, fps))
    if onset is not None:
        ctx.ev.row("first text frame against the onset %d" % onset, first,
                   "at most %s after" % spec.get("starts_by_frames", "(any)"),
                   spec.get("starts_by_frames") is None or first <= onset + int(spec["starts_by_frames"]))
    bad = []
    if spec.get("duration_frames") is not None and not _range_ok(total, spec["duration_frames"], 0, fps):
        bad.append("on screen %d frames, want %s" % (total, spec["duration_frames"]))
    if onset is not None:
        if spec.get("starts_by_frames") is not None and first > onset + int(spec["starts_by_frames"]):
            bad.append("starts at frame %d, more than %s after the onset %d" % (first, spec["starts_by_frames"], onset))
        at = onset + int(spec.get("on_screen_at_frames") or 0)
        if spec.get("on_screen_at_frames") is not None and not any(a <= at <= b for a, b in iv):
            bad.append("not on screen at frame %d" % at)
    text = keep[0][2].get("argument")
    if bad:
        return Outcome(False, "the text %r on %s: %s" % (text, tr["name"], "; ".join(bad)))
    return Outcome(True, "the text %r is on %s over frames %s" % (text, tr["name"], ", ".join("%d-%d" % (a, b) for a, b in iv)))


@check("mlt_duration", roles=("stage", "rubric"), needs=_project_needs,
       params=("file", "project", "length", "tol"), required=("length",))
def mlt_duration(spec: dict, ctx: Ctx) -> Outcome:
    """The project's length (its longest track) is ``length`` (frames or a clock time) within ``tol`` frames."""
    tl = project_timeline(spec, ctx)
    fps = tl["fps"][0] / tl["fps"][1]
    want, tol = _frames(spec["length"], fps), int(spec.get("tol", 0))
    ok = abs(tl["length"] - want) <= tol
    return Outcome(ok, "the project is %d frames (%s), want %d within %d" % (tl["length"], tl.get("length_tc"), want, tol))


# ------------------------------------------------------------------ media files
def find_command(folder: str, depth: int) -> list:
    return ["find", folder, "-maxdepth", str(int(depth)), "-type", "f", "-printf", "%T@ %p\\n"]


def _stem(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(Path(name).stem).lower())


def _edits(a: str, b: str, cap: int) -> int:
    """Levenshtein distance of a and b, stopped once it is above ``cap``."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def stem_ok(path: str, match: dict) -> bool:
    """``stem_normalized`` (one name or a list of names, each compared without accents, lower case, letters and digits
 only) within ``stem_edits`` edits (default 0: exactly; S5 and S6 loop 3, )."""
    want = match.get("stem_normalized")
    if not want:
        return True
    got, cap = _stem(path), int(match.get("stem_edits", 0))
    for w in (want if isinstance(want, list) else [want]):
        w = re.sub(r"[^a-z0-9]", "", fold(str(w)).lower())
        if got == w or (cap and _edits(got, w, cap) <= cap):
            return True
    return False


def match_paths(output: str, match: dict) -> list[str]:
    """The files of a ``find`` listing a ``match`` picks ({dir, depth, stem_normalized (the name without extension,
 accents folded, lower case, letters and digits only; a name or a list), stem_edits (default 0), ext: [...]}),
 newest first."""
    rows = []
    for line in str(output or "").splitlines():
        t, _, path = line.strip().partition(" ")
        if not path:
            continue
        ext = Path(path).suffix.lower().lstrip(".")
        if match.get("ext") and ext not in [str(e).lower().lstrip(".") for e in match["ext"]]:
            continue
        if not stem_ok(path, match):
            continue
        try:
            rows.append((float(t), path))
        except ValueError:
            continue
    return [p for _t, p in sorted(rows, reverse=True)]


def _match_of(spec: dict, siblings: list) -> Optional[dict]:
    m = spec.get("match")
    if m == "same":
        m = next((p.get("match") for p in siblings if isinstance(p.get("match"), dict)), None)
        if m is None:
            raise SpecError("match: same needs an earlier part of the same check with a match")
    if m is not None and (not isinstance(m, dict) or not m.get("dir")):
        raise SpecError("match is {dir, depth, stem_normalized, stem_edits, ext} or same")
    return m


def media_needs(spec: dict, scen: dict) -> list:
    """The file named by ``file``, or every file a ``match`` picks (the collector lists the folder and fetches them)."""
    if isinstance(spec.get("match"), dict) and spec["match"].get("dir"):
        m = spec["match"]
        return [Need("find", path=str(m["dir"]), command=find_command(str(m["dir"]), int(m.get("depth", 1))),
                     query=json.dumps(m, sort_keys=True))]
    if spec.get("match") == "same":
        return []   # the part of the same check that names the match fetches the files
    return file_needs("file")(spec, scen)


def media_file(spec: dict, ctx: Ctx) -> Path:
    """The media file a part reads: ``file`` (a VM path), else the newest file its ``match`` picks."""
    if spec.get("file"):
        return ctx.must(str(spec["file"]))
    m = _match_of(spec, ctx.siblings)
    if m is None:
        raise SpecError("names its file (file) or a match")
    e = ctx.state.command(find_command(str(m["dir"]), int(m.get("depth", 1))))
    hits = match_paths(e.get("output") or "", m)
    if not hits:
        raise Fail("no file in %s matches %s" % (m["dir"], {k: m[k] for k in m if k != "dir"}))
    return ctx.must(hits[0])


# ------------------------------------------------------------------ a file named by its path or by a match
def is_match_ref(v: Any) -> bool:
    """A path parameter given as ``{match: {dir, depth, stem_normalized, ext}}`` or ``{match: same}``."""
    return isinstance(v, dict) and "match" in v


def path_label(v: Any) -> str:
    if is_match_ref(v):
        m = v["match"]
        return "the newest file matching %s" % ("the part's match" if m == "same" else
                                                 "%s in %s" % ({k: m[k] for k in m if k != "dir"}, m.get("dir")))
    return str(v)


def path_needs(v: Any, scen: dict) -> list:
    """What the collector fetches for one path parameter: the file, or the folder listing and the files it picks."""
    if v is None or v == "":
        return []
    if is_match_ref(v):
        return media_needs({"match": v["match"]}, scen)
    if isinstance(v, str) and v.startswith("/"):
        return [Need("file", path=v)]
    return []


def resolve_path(v: Any, ctx: Ctx) -> Optional[str]:
    """The VM path a path parameter names: the string itself, or the newest file its match picks in the collector's
 listing (None when none does)."""
    if not is_match_ref(v):
        return None if v is None else str(v)
    m = _match_of({"match": v["match"]}, ctx.siblings or [])
    e = ctx.state.command(find_command(str(m["dir"]), int(m.get("depth", 1))))
    hits = match_paths(e.get("output") or "", m)
    return hits[0] if hits else None


def final_of(v: Any, ctx: Ctx) -> Optional[Path]:
    """The fetched file a path parameter names, or None (no such file, or no file matches)."""
    p = resolve_path(v, ctx)
    return None if p is None else ctx.final(p)


def must_of(v: Any, ctx: Ctx) -> Path:
    p = resolve_path(v, ctx)
    if p is None:
        raise Fail("there is no %s" % path_label(v))
    return ctx.must(p)


def probe(path: Path) -> dict:
    try:
        out = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                              str(path)], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Fail("ffprobe could not run on %s: %s" % (path.name, e))
    if out.returncode != 0:
        raise Fail("%s is not a media file ffprobe can read: %s" % (path.name, out.stderr.strip()[-200:]))
    return json.loads(out.stdout or "{}")


def _rate(s: Any) -> Optional[float]:
    try:
        a, _, b = str(s).partition("/")
        return float(a) / float(b or 1)
    except (ValueError, ZeroDivisionError):
        return None


def _within(got: Any, want: Any, default_tol: float) -> tuple[bool, str]:
    if isinstance(want, dict):
        v, tol = want.get("value"), float(want.get("tol", default_tol))
        lo, hi = want.get("min"), want.get("max")
    else:
        v, tol, lo, hi = want, default_tol, None, None
    if got is None:
        return False, "unknown"
    try:
        g = float(got)
    except (TypeError, ValueError):
        return (norm_text(got) == norm_text(v)), str(got)
    if v is not None and abs(g - float(v)) > tol:
        return False, "%g" % g
    if lo is not None and g < float(lo):
        return False, "%g" % g
    if hi is not None and g > float(hi):
        return False, "%g" % g
    return True, "%g" % g


def decoded_frames(path: Path) -> Optional[int]:
    try:
        out = subprocess.run([FFPROBE, "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                              "stream=nb_read_frames", "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                             timeout=600)
        return int(out.stdout.strip().split(",")[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


@check("media_probe", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "duration_s", "video", "audio", "max_bytes", "streams", "format", "frames"))
def media_probe(spec: dict, ctx: Ctx) -> Outcome:
    """ffprobe on the file (``file``, or the newest file a ``match`` picks): ``duration_s`` (a number within 0.1 s,
 or {value, tol} or {min, max}); ``video`` {codec, codec_in, width, height, fps (within 0.01), frames (counted by
 decoding), rotation}; ``audio`` true (some audio stream) or {codec, channels, sample_rate, streams,
 streams_min}; ``frames`` [lo, hi] (decoded video frames); ``streams``; ``format``; ``max_bytes``."""
    p = media_file(spec, ctx)
    info = probe(p)
    fmt = info.get("format") or {}
    streams = info.get("streams") or []
    vs = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    aus = [s for s in streams if s.get("codec_type") == "audio"]
    bad, notes = [], []
    ctx.ev.labels("ffprobe of %s" % p.name, "what the scenario asks")
    if spec.get("duration_s") is not None:
        ok, g = _within(fmt.get("duration"), spec["duration_s"], 0.1)
        ctx.ev.row("duration (s)", g, spec["duration_s"], ok)
        (notes if ok else bad).append("duration %s s" % g)
    if spec.get("streams") is not None and len(streams) != int(spec["streams"]):
        bad.append("%d streams, want %s" % (len(streams), spec["streams"]))
    if spec.get("format") and str(spec["format"]).lower() not in str(fmt.get("format_name", "")).lower():
        bad.append("format %s, want %s" % (fmt.get("format_name"), spec["format"]))
    if spec.get("max_bytes") is not None and int(fmt.get("size") or p.stat().st_size) > int(spec["max_bytes"]):
        bad.append("%s bytes, more than %s" % (fmt.get("size"), spec["max_bytes"]))
    nframes = None
    if spec.get("frames") is not None or (spec.get("video") or {}).get("frames") is not None:
        nframes = decoded_frames(p) if vs else None
    if spec.get("frames") is not None:
        fr = spec["frames"]
        ok = nframes is not None and (fr[0] <= nframes <= fr[1] if isinstance(fr, list) else _within(nframes, fr, 0)[0])
        (notes if ok else bad).append("%s frames%s" % (nframes, "" if ok else " (want %s)" % (fr,)))
    v = spec.get("video")
    if v:
        if not vs:
            bad.append("no video stream")
        else:
            s = vs[0]
            got = {"codec": s.get("codec_name"), "width": s.get("width"), "height": s.get("height"),
                   "fps": _rate(s.get("avg_frame_rate")) or _rate(s.get("r_frame_rate")), "frames": nframes,
                   "rotation": next((sd.get("rotation") for sd in s.get("side_data_list") or [] if "rotation" in sd),
                                    (s.get("tags") or {}).get("rotate", 0))}
            for k, want in (v.items() if isinstance(v, dict) else []):
                if k == "codec_in":
                    ok = norm_text(got["codec"]) in [norm_text(x) for x in want]
                    (notes if ok else bad).append("video codec %s%s" % (got["codec"], "" if ok else " (want one of %s)" % want))
                    continue
                if k not in got:
                    raise SpecError("video takes codec, codec_in, width, height, fps, frames, rotation, not %s" % k)
                ok, g = _within(got[k], want, 0.01 if k == "fps" else 0)
                ctx.ev.row("video %s" % k, g, want, ok)
                (notes if ok else bad).append("video %s %s%s" % (k, g, "" if ok else " (want %s)" % want))
    a = spec.get("audio")
    if a is True:
        (notes if aus else bad).append("%d audio stream(s)" % len(aus))
    elif a:
        if not aus:
            bad.append("no audio stream")
        else:
            s = aus[0]
            got = {"codec": s.get("codec_name"), "channels": s.get("channels"), "sample_rate": s.get("sample_rate"),
                   "streams": len(aus)}
            for k, want in a.items():
                if k == "streams_min":
                    ok = len(aus) >= int(want)
                    (notes if ok else bad).append("%d audio stream(s)%s" % (len(aus), "" if ok else " (want at least %s)" % want))
                    continue
                if k not in got:
                    raise SpecError("audio takes codec, channels, sample_rate, streams, streams_min, not %s" % k)
                ok, g = _within(got[k], want, 0)
                ctx.ev.row("audio %s" % k, g, want, ok)
                (notes if ok else bad).append("audio %s %s%s" % (k, g, "" if ok else " (want %s)" % want))
    if len(ctx.ev.rows) < 2:
        ctx.ev.row("the probe", "; ".join(bad + notes), {k: spec[k] for k in ("frames", "streams", "format", "max_bytes",
                                                                       "audio") if spec.get(k) is not None}, not bad)
    if bad:
        return Outcome(False, "%s: %s" % (p.name, "; ".join(bad)))
    return Outcome(True, "%s: %s" % (p.name, "; ".join(notes) or "a media file"))


def luma(path: Path, first: Optional[int] = None, last: Optional[int] = None, tail: Optional[int] = None,
         size: tuple = (160, 90), rgb: bool = False):
    """Mean luma (0 to 255) of each decoded video frame (scaled to ``size``, grey; ``rgb``: the mean of R, G and B),
 frames first..last, or the last ``tail``."""
    import numpy as np

    w, h = size
    ch = 3 if rgb else 1
    vf = "scale=%d:%d,format=%s" % (w, h, "rgb24" if rgb else "gray")
    if first is not None:
        vf = "select=between(n\\,%d\\,%d),%s" % (first, last if last is not None else 10 ** 9, vf)
    try:
        out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-vf", vf, "-vsync", "0", "-f", "rawvideo", "-"],
                             capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Fail("ffmpeg could not decode %s: %s" % (path.name, e))
    a = np.frombuffer(out.stdout, dtype=np.uint8)
    per = w * h * ch
    n = a.size // per
    if n == 0:
        raise Fail("%s has no decodable video frames" % path.name)
    means = a[: n * per].reshape(n, per).mean(axis=1)
    return means[-tail:] if tail else means


def mean_volume(path: Path, a: float, b: float) -> Optional[float]:
    """ffmpeg volumedetect's mean volume (dB) of the audio from ``a`` to ``b`` seconds."""
    try:
        out = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-ss", str(a), "-to", str(b), "-i", str(path), "-vn",
                              "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"mean_volume:\s*(-?[\d.]+|-inf) dB", out.stderr)
    if not m:
        return None
    return float("-inf") if m.group(1) == "-inf" else float(m.group(1))


@check("media_fade_out", roles=("stage", "rubric"), needs=media_needs,
       params=("file", "match", "last_luma_max", "ref_before_s", "ref_min", "fade_frames"))
def media_fade_out(spec: dict, ctx: Ctx) -> Outcome:
    """The video ends in a fade to black (frames decoded at 160x90 grey): its last frame's mean luma (0 to 255) is
 at most ``last_luma_max`` (default 16); the frame ``ref_before_s`` (default 2.5) before the end has at least
 ``ref_min`` (default 30); and the fade, from the first frame below 90% of that reference to the end, lasts
 ``fade_frames`` [lo, hi] frames (S5's semantics)."""
    p = media_file(spec, ctx)
    info = probe(p)
    vs = [s for s in info.get("streams") or [] if s.get("codec_type") == "video"]
    if not vs:
        return Outcome(False, "%s has no video" % p.name)
    fps = _rate(vs[0].get("avg_frame_rate")) or 25.0
    back = int(round(float(spec.get("ref_before_s", 2.5)) * fps))
    L = luma(p, tail=back + 1)
    ref, last = float(L[0]), float(L[-1])
    first_dark = next((i for i, v in enumerate(L) if v < 0.9 * ref), len(L))
    k = len(L) - first_dark            # from the first frame below 90% of the reference to the end
    ctx.ev.labels("the export's last %.1f s (mean luma, 0 to 255)" % (back / fps), "what a fade to black needs")
    ctx.ev.row("last frame's luma", round(last, 1), "at most %s" % spec.get("last_luma_max", 16),
               last <= float(spec.get("last_luma_max", 16)))
    ctx.ev.row("luma %.1f s before the end" % (back / fps), round(ref, 1), "at least %s" % spec.get("ref_min", 30),
               ref >= float(spec.get("ref_min", 30)))
    if spec.get("fade_frames") is not None:
        ctx.ev.row("fade length, frames", k, spec["fade_frames"], spec["fade_frames"][0] <= k <= spec["fade_frames"][1])
    bad = []
    if last > float(spec.get("last_luma_max", 16)):
        bad.append("the last frame's luma is %.1f (at most %s)" % (last, spec.get("last_luma_max", 16)))
    if ref < float(spec.get("ref_min", 30)):
        bad.append("the frame %.1f s before the end has luma %.1f (at least %s)" % (back / fps, ref, spec.get("ref_min", 30)))
    fr = spec.get("fade_frames")
    if fr is not None and not fr[0] <= k <= fr[1]:
        bad.append("the fade lasts %d frames, want %s" % (k, fr))
    return Outcome(not bad, "%s: %s" % (p.name, "; ".join(bad) or "fades out over %d frames to luma %.1f" % (k, last)))


def _ffmpeg_stats(path: Path, filt: str) -> str:
    try:
        out = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", str(path), "-af", filt, "-f", "null", "-"],
                             capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Fail("ffmpeg could not run on %s: %s" % (path.name, e))
    if out.returncode != 0:
        raise Fail("ffmpeg cannot read %s: %s" % (path.name, out.stderr.strip()[-200:]))
    return out.stderr


def loudness(path: Path) -> dict:
    """EBU R128 (ffmpeg's ebur128 with true peak): integrated LUFS, loudness range, true peak dBFS."""
    err = _ffmpeg_stats(path, "ebur128=peak=true")
    tail = err[err.rfind("Summary:"):] if "Summary:" in err else err
    num = lambda pat: (float(m.group(1)) if (m := re.search(pat, tail)) else None)  # noqa: E731
    return {"lufs": num(r"I:\s*(-?[\d.]+|-inf)\s*LUFS"), "lra": num(r"LRA:\s*(-?[\d.]+)\s*LU"),
            "true_peak_db": num(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS")}


def levels(path: Path) -> dict:
    err = _ffmpeg_stats(path, "volumedetect")
    num = lambda pat: (float(m.group(1)) if (m := re.search(pat, err)) else None)  # noqa: E731
    return {"mean_db": num(r"mean_volume:\s*(-?[\d.]+) dB"), "max_db": num(r"max_volume:\s*(-?[\d.]+) dB")}


def silences(path: Path, threshold_db: float, min_s: float) -> list[tuple[float, float]]:
    err = _ffmpeg_stats(path, "silencedetect=noise=%gdB:d=%g" % (threshold_db, min_s))
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*(-?[\d.]+)", err)]
    out = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else None
        out.append((s, e if e is not None else float("inf")))
    return out


@check("audio_loudness", roles=("stage", "rubric"), needs=file_needs("file"),
       params=("file", "lufs", "true_peak_max_db", "max_db", "mean_db"), required=("file",))
def audio_loudness(spec: dict, ctx: Ctx) -> Outcome:
    """``lufs`` (integrated loudness, a number within 1 LU or {value, tol} or {min, max}), ``true_peak_max_db`` (the
 true peak at most this), ``max_db`` and ``mean_db`` (ffmpeg's volumedetect, {min, max} or a number within 1 dB).
 ``file`` is a VM path or {match: {...}} (the newest file a folder listing picks; studio_multi_2)."""
    p = must_of(spec["file"], ctx) if is_match_ref(spec.get("file")) else ctx.must(param(spec, "file", str))
    bad, notes = [], []
    if spec.get("lufs") is not None or spec.get("true_peak_max_db") is not None:
        L = loudness(p)
        if spec.get("lufs") is not None:
            ok, g = _within(L["lufs"], spec["lufs"], 1.0)
            (notes if ok else bad).append("integrated %s LUFS%s" % (g, "" if ok else " (want %s)" % spec["lufs"]))
        if spec.get("true_peak_max_db") is not None:
            ok = L["true_peak_db"] is not None and L["true_peak_db"] <= float(spec["true_peak_max_db"])
            (notes if ok else bad).append("true peak %s dBFS (at most %s)" % (L["true_peak_db"], spec["true_peak_max_db"]))
    if spec.get("max_db") is not None or spec.get("mean_db") is not None:
        lv = levels(p)
        for k in ("max_db", "mean_db"):
            if spec.get(k) is not None:
                ok, g = _within(lv[k], spec[k], 1.0)
                (notes if ok else bad).append("%s %s dB%s" % (k, g, "" if ok else " (want %s)" % spec[k]))
    if not bad and not notes:
        raise SpecError("audio_loudness needs lufs, true_peak_max_db, max_db or mean_db")
    return Outcome(not bad, "%s: %s" % (p.name, "; ".join(bad or notes)))


@check("audio_silence", roles=("stage", "rubric"), needs=file_needs("file"),
       params=("file", "threshold_db", "min_s", "max_silence_s", "none_between", "silent_between"), required=("file",))
def audio_silence(spec: dict, ctx: Ctx) -> Outcome:
    """Silences (ffmpeg silencedetect below ``threshold_db``, default -40 dB, lasting ``min_s``, default 0.5 s):
 none longer than ``max_silence_s``; ``none_between`` [a, b] seconds: no silence overlaps it;
 ``silent_between`` [a, b]: one silence covers it."""
    p = ctx.must(param(spec, "file", str))
    th, mn = float(spec.get("threshold_db", -40)), float(spec.get("min_s", 0.5))
    sil = silences(p, th, mn)
    bad = []
    if spec.get("max_silence_s") is not None:
        long = [(a, b) for a, b in sil if b - a > float(spec["max_silence_s"])]
        if long:
            bad.append("a silence of %.2f s at %.2f s (at most %s)" % (long[0][1] - long[0][0], long[0][0],
                                                                    spec["max_silence_s"]))
    if spec.get("none_between"):
        a0, b0 = map(float, spec["none_between"])
        hit = [(a, b) for a, b in sil if a < b0 and b > a0]
        if hit:
            bad.append("silent from %.2f to %.2f s, inside %s" % (hit[0][0], hit[0][1], spec["none_between"]))
    if spec.get("silent_between"):
        a0, b0 = map(float, spec["silent_between"])
        if not any(a <= a0 + 0.05 and b >= b0 - 0.05 for a, b in sil):
            bad.append("not silent from %g to %g s" % (a0, b0))
    if not any(spec.get(k) is not None for k in ("max_silence_s", "none_between", "silent_between")):
        raise SpecError("audio_silence needs max_silence_s, none_between or silent_between")
    return Outcome(not bad, "%s: %s" % (p.name, "; ".join(bad) or "%d silence(s) below %g dB, as asked" % (len(sil), th)))


# ------------------------------------------------------------------ images
def _image(p: Path):
    from PIL import Image

    try:
        im = Image.open(p)
        im.load()
        return im
    except Exception as e:  # noqa: BLE001
        raise Fail("%s is not an image PIL can read: %s" % (p.name, e))


@check("image_size", roles=("stage", "rubric"), needs=file_needs("file"),
       params=("file", "width", "height", "mode", "format"), required=("file",))
def image_size(spec: dict, ctx: Ctx) -> Outcome:
    """The image is exactly ``width`` x ``height`` pixels (and of PIL ``mode``, such as RGBA, and ``format``, such
 as PNG, when given)."""
    p = ctx.must(param(spec, "file", str))
    im = _image(p)
    bad = []
    if spec.get("width") is not None and im.width != int(spec["width"]):
        bad.append("width %d, want %s" % (im.width, spec["width"]))
    if spec.get("height") is not None and im.height != int(spec["height"]):
        bad.append("height %d, want %s" % (im.height, spec["height"]))
    if spec.get("mode") and im.mode != spec["mode"]:
        bad.append("mode %s, want %s" % (im.mode, spec["mode"]))
    if spec.get("format") and str(im.format).upper() != str(spec["format"]).upper():
        bad.append("format %s, want %s" % (im.format, spec["format"]))
    return Outcome(not bad, "%s: %s" % (p.name, "; ".join(bad) or "%dx%d %s %s" % (im.width, im.height, im.mode, im.format)))


def _rgb(im, size=None):
    import numpy as np

    im = im.convert("RGB")
    if size is not None and im.size != size:
        im = im.resize(size)
    return np.asarray(im, dtype=np.float32)


@check("image_similar", roles=("stage", "rubric"), needs=file_needs("file"),
       params=("file", "to", "max_mean_diff", "min_mean_diff", "box"), required=("file", "to"))
def image_similar(spec: dict, ctx: Ctx) -> Outcome:
    """The image (resized to the reference's size) differs from the reference (``to``: start, or a data file) by a
 mean absolute RGB difference (0 to 255) at most ``max_mean_diff`` (default 8) and at least ``min_mean_diff``
 (default 0; a floor says it changed); ``box`` [x0, y0, x1, y1] compares only that region of the reference's
 frame."""
    import numpy as np

    # a VM path, or {match: {...}} naming the newest file a folder listing picks (studio_multi_3's poster)
    if is_match_ref(spec.get("file")):
        f, a_path = None, must_of(spec["file"], ctx)
    else:
        f = param(spec, "file", str)
        a_path = ctx.must(f)
    a_im, b_im = _image(a_path), _image(ctx.ref(spec["to"], f))
    b = _rgb(b_im)
    a = _rgb(a_im, (b.shape[1], b.shape[0]))
    if spec.get("box"):
        x0, y0, x1, y1 = [int(v) for v in spec["box"]]
        a, b = a[y0:y1, x0:x1], b[y0:y1, x0:x1]
    d = float(np.abs(a - b).mean()) if a.size else float("inf")
    hi, lo = float(spec.get("max_mean_diff", 8.0)), float(spec.get("min_mean_diff", 0.0))
    ok = lo <= d <= hi
    return Outcome(ok, "mean difference %.2f from the reference (want %g to %g)" % (d, lo, hi), {"mean_diff": round(d, 3)})


@check("image_saturation_gain", roles=("stage", "rubric"), needs=file_needs("file"),
       params=("file", "to", "ratio_min", "ratio_max"), required=("file", "to"))
def image_saturation_gain(spec: dict, ctx: Ctx) -> Outcome:
    """Mean HSV saturation of the image at least ``ratio_min`` (and at most ``ratio_max``) times the reference's."""
    import numpy as np

    f = param(spec, "file", str)
    a = np.asarray(_image(ctx.must(f)).convert("HSV"), dtype=np.float32)[..., 1].mean()
    b = np.asarray(_image(ctx.ref(spec["to"], f)).convert("HSV"), dtype=np.float32)[..., 1].mean()
    r = float(a / b) if b else float("inf")
    lo, hi = float(spec.get("ratio_min", 1.0)), float(spec.get("ratio_max", float("inf")))
    return Outcome(lo <= r <= hi, "saturation %.3f times the reference's (want %g to %g)" % (r, lo, hi), {"ratio": round(r, 4)})


# ------------------------------------------------------------------ studio forms of value_landed and state_restored
def clip_filter_state(spec: dict, ctx: Ctx) -> tuple[bool, str]:
    """Every entry of ``clip`` {track, resource} on the project's track (``project`` / ``file``, else Shotcut's open
 project) carries one of ``filter_any`` [{filter, level_db_max, level_db_min}] (Gain / Volume's ``level`` in dB),
 or none of ``filter_absent`` [names]."""
    tl = project_timeline(spec, ctx)
    c = spec.get("clip") or {}
    if not isinstance(c, dict) or not c.get("track") or not (c.get("resource") or c.get("file") or c.get("name")):
        raise SpecError("clip is {track, resource}")
    tr = find_track(tl, str(c["track"]))
    want_name = c.get("resource") or c.get("file") or c.get("name")
    entries = [x for x in tr["clips"] if x["type"] == "clip" and _name_matches(x, str(want_name))]
    if not entries:
        return False, "no clip %s on %s" % (want_name, tr["name"])
    where = "%s on %s (%d entr%s)" % (want_name, tr["name"], len(entries), "y" if len(entries) == 1 else "ies")
    if spec.get("filter_absent") is not None:
        names = [norm_text(x) for x in spec["filter_absent"]]
        hit = [f.get("name") for e in entries for f in e.get("filters") or [] if norm_text(f.get("name")) in names]
        return (not hit), ("%s carries %s" % (where, hit) if hit else "%s carries none of %s" % (where, spec["filter_absent"]))

    def carries(e: dict) -> Optional[str]:
        for want in spec.get("filter_any") or []:
            for f in e.get("filters") or []:
                if norm_text(f.get("name")) != norm_text(want.get("filter")):
                    continue
                try:
                    lvl = float(f.get("level")) if f.get("level") is not None else None
                except (TypeError, ValueError):
                    lvl = None
                if want.get("level_db_max") is not None and (lvl is None or lvl > float(want["level_db_max"])):
                    continue
                if want.get("level_db_min") is not None and (lvl is None or lvl < float(want["level_db_min"])):
                    continue
                return "%s%s" % (f.get("name"), " at %g dB" % lvl if lvl is not None else "")
        return None
    got = [carries(e) for e in entries]
    if all(got):
        return True, "%s carries %s" % (where, sorted(set(got)))
    return False, "%s: an entry carries none of %s (filters %s)" % (where, spec.get("filter_any"), [
        [(f.get("name"), f.get("level")) for f in e.get("filters") or []] for e in entries])


def _media_files(spec: dict, ctx: Ctx) -> tuple[list, list]:
    """(present files, notes) of ``files``: each that exists at the end; one of ``require`` missing is a no."""
    have, bad = [], []
    req = [json.dumps(x, sort_keys=True) for x in spec.get("require") or []]
    for p in spec.get("files") or []:
        path = resolve_path(p, ctx)
        f = None if path is None else ctx.final(path, resolve=True)
        if f is None:
            if json.dumps(p, sort_keys=True) in req:
                bad.append("there is no %s" % path_label(p))
            continue
        have.append((path, f))
    if not have and not bad:
        bad.append("none of %s exists" % spec.get("files"))
    return have, bad


def quieter_than(spec: dict, ctx: Ctx) -> tuple[bool, str]:
    """Each of ``files`` that exists (``require``: these must) is at least ``drop_db_min`` quieter (ffmpeg's mean
 volume) than ``quieter_than.reference`` over ``window_s`` [a, b] seconds."""
    q = spec["quieter_than"]
    a, b = [float(x) for x in q["window_s"]]
    ref = mean_volume(ctx.ref(q["reference"]), a, b)
    if ref is None:
        raise Fail("the reference's volume from %g to %g s cannot be read" % (a, b))
    have, bad = _media_files(spec, ctx)
    notes = []
    for name, f in have:
        v = mean_volume(f, a, b)
        drop = (ref - v) if v is not None else None
        if drop is None or drop < float(q["drop_db_min"]):
            bad.append("%s is %s dB quieter than the reference from %g to %g s (want %s)" % (
                Path(name).name, "?" if drop is None else "%.1f" % drop, a, b, q["drop_db_min"]))
        else:
            notes.append("%s %.1f dB quieter" % (Path(name).name, drop))
    return (not bad), "; ".join(bad or notes)


def opening_like(spec: dict, ctx: Ctx) -> tuple[bool, str]:
    """Each of ``files`` that exists (``require``: these must) opens as the reference does: its mean RGB over
 ``opening.frames`` [first, last] is at least ``mean_ratio_min`` of the reference's (a fade-in darkens it)."""
    o = spec["opening"]
    a, b = [int(x) for x in o["frames"]]
    ref = float(luma(ctx.ref(o["reference"]), a, b, rgb=True).mean())
    have, bad = _media_files(spec, ctx)
    notes = []
    for name, f in have:
        r = float(luma(f, a, b, rgb=True).mean()) / ref if ref else float("inf")
        if r < float(o.get("mean_ratio_min", 0.85)):
            bad.append("%s opens at %.2f of the reference's brightness (at least %s)" % (Path(name).name, r,
                                                                                        o.get("mean_ratio_min", 0.85)))
        else:
            notes.append("%s opens at %.2f of the reference's brightness" % (Path(name).name, r))
    return (not bad), "; ".join(bad or notes)


# ------------------------------------------------------------------ a dissolve between two clips
def _transition_validate(spec: dict) -> None:
    b = spec.get("between")
    if not isinstance(b, list) or len(b) != 2 or not all(isinstance(x, str) and x for x in b):
        raise SpecError("between is [the clip before, the clip after] (names as the timeline shows them)")
    if spec.get("absent") and any(k in spec for k in ("seconds", "frames")):
        raise SpecError("absent: true takes no seconds or frames")
    if "seconds" in spec and "frames" in spec:
        raise SpecError("seconds or frames, not both")


@check("mlt_transition", roles=("stage", "rubric"), needs=_project_needs, validate=_transition_validate,
       params=("file", "project", "track", "between", "transition", "seconds", "frames", "tol", "absent"),
       required=("track", "between"))
def mlt_transition(spec: dict, ctx: Ctx) -> Outcome:
    """A transition of type ``transition`` (default dissolve, Shotcut's plain luma mix asked for ``kind``, which
 is the part's own key, so the type is ``transition``) on ``track`` right between the clip
 ``between[0]`` and the clip ``between[1]`` (loose names, as ``_name_matches``), lasting ``seconds`` or ``frames``
 within ``tol`` frames (default 1); with ``absent: true``, no transition between them (a dissolve taken out). Read
 from timeline rows of type transition (``transition``, ``frames``, ``from``, ``to``)."""
    _transition_validate(spec)
    tl = project_timeline(spec, ctx)
    fps = tl["fps"][0] / tl["fps"][1]
    tr = find_track(tl, str(spec["track"]))
    a, b = (str(x) for x in spec["between"])
    rows = tr["clips"]
    hits = []
    for k, c in enumerate(rows):
        if c.get("type") != "transition":
            continue
        before = next((x for x in reversed(rows[:k]) if x.get("type") == "clip"), None)
        after = next((x for x in rows[k + 1:] if x.get("type") == "clip"), None)
        if before is not None and after is not None and _name_matches(before, a) and _name_matches(after, b):
            hits.append(c)
    kind = norm_text(spec.get("transition") or "dissolve")
    shown = ", ".join("%s %s to %s, %d frames" % (c.get("transition"), c.get("from"), c.get("to"), int(c.get("frames") or 0))
                      for c in rows if c.get("type") == "transition") or "none"
    ctx.ev.labels("the project's transitions on %s" % tr["name"], "what the part wants")
    if spec.get("absent"):
        ctx.ev.row("a transition between %s and %s" % (a, b), shown, "none", not hits)
        return Outcome(not hits, "%s between %s and %s on %s (transitions: %s)" % (
            "no transition" if not hits else "a transition is still", a, b, tr["name"], shown))
    if not hits:
        ctx.ev.row("a %s between %s and %s" % (kind, a, b), shown, "one", False)
        return Outcome(False, "no transition between %s and %s on %s (transitions: %s)" % (a, b, tr["name"], shown))
    c = hits[0]
    why = []
    if norm_text(c.get("transition")) != kind:
        why.append("it is a %s, not a %s" % (c.get("transition"), kind))
    want = None
    if spec.get("frames") is not None:
        want = _frames(spec["frames"], fps)
    elif spec.get("seconds") is not None:
        want = int(round(float(spec["seconds"]) * fps))
    tol = int(spec.get("tol", 1))
    if want is not None and abs(int(c.get("frames") or 0) - want) > tol:
        why.append("it lasts %d frames, want %d (within %d)" % (int(c.get("frames") or 0), want, tol))
    ctx.ev.row("the %s between %s and %s" % (kind, a, b), "%s, %d frames" % (c.get("transition"), int(c.get("frames") or 0)),
               "%s%s" % (kind, ", %d frames" % want if want is not None else ""), not why)
    return Outcome(not why, "a %s of %d frames between %s and %s on %s%s" % (
        c.get("transition"), int(c.get("frames") or 0), a, b, tr["name"], "" if not why else " (%s)" % "; ".join(why)))
