# media_iou and media_still_in on synthetic clips carrying frame code band
"""Cuts and stills asked for by what they show. Synthetic clips carry the library's code band for the real sintel_selects
(code 53), so the check reads them as it reads an agent's export. Cases: cut exactly, cut a little early, cut late and
wide, cut the wrong shot, a cut with a hole, another clip, no file; a Shotcut project's trim; stills inside and outside a
cue; and the cue files themselves (every interval is a measured shot)."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import numpy as np
import yaml
from scoring_kit import WORLD, Rec, ctx, run

LIB = WORLD / "data" / "media" / "library"
FIX = WORLD / "tests" / "fixtures" / "shotcut"
PROJ = "/home/user/Videos/p/p.mlt"
DESERT = {"cue": "sintel_selects/desert"}          # frames 194 to 282


def _cs():
    spec = importlib.util.spec_from_file_location("cs", LIB / "codestrip.py")
    cs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cs)
    return cs


def coded(path: Path, runs: list, size=(640, 360), fps=24):
    """A video whose frames carry the code band: runs [(code, first source frame, last)]."""
    cs = _cs()
    w, h = size
    frames = []
    for code, f0, f1 in runs:
        for f in range(f0, f1 + 1):
            frames.append(cs.draw(np.full((h, w, 3), 90, np.uint8), code, f).tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (w, h), "-r",
                    str(fps), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16", str(path)],
                   input=b"".join(frames), check=True)
    return path


def put(tmp_path, name, runs):
    r = Rec(tmp_path / "r")
    if runs is not None:
        v = coded(tmp_path / (name + ".mp4"), runs)
        r.state.put_file("/home/user/%s.mp4" % name, v.read_bytes())
    return r


def score(r, name="out", **spec):
    return run("media_iou", dict({"file": "/home/user/%s.mp4" % name}, **spec), ctx(r))


def test_cut_exactly_the_shot_passes_with_iou_one(tmp_path):
    r = put(tmp_path, "out", [(53, 194, 282)])
    o = score(r, **DESERT)
    assert o.passed is True, o.note
    assert o.extra["iou"]["iou"] == 1.0 and o.extra["iou"]["found"] == [194, 282] and o.extra["iou"]["gold"] == [194, 282]


def test_cut_a_little_early_and_a_little_inside_still_pass(tmp_path):
    # the oracle's old stretch (8.5 to 11.5 s, frames 204 to 275) sits inside the shot: IoU 72 / 89 = 0.81
    o = score(put(tmp_path, "out", [(53, 204, 275)]), **DESERT)
    assert o.passed is True and 0.8 < o.extra["iou"]["iou"] < 0.83, o.note
    o = score(put(tmp_path / "b", "out", [(53, 186, 262)]), **DESERT)       # starts 8 frames early, ends 20 early
    assert o.passed is True and o.extra["iou"]["start_error_s"] < 0, o.note


def test_cut_late_and_wide_fails_by_the_threshold_and_the_end_error(tmp_path):
    # the whole selects reel from the desert on: 194 to 557 against 194 to 282: IoU 89 / 364 = 0.24
    o = score(put(tmp_path, "out", [(53, 194, 557)]), **DESERT)
    assert o.passed is False and o.extra["iou"]["iou"] < 0.3 and "IoU" in o.note
    # the shot plus the next one: IoU 89 / 158 = 0.56 passes the default, and fails with an end error cap of 1 s
    r = put(tmp_path / "c", "out", [(53, 194, 351)])
    assert score(r, **DESERT).passed is True
    o = score(r, max_end_error_s=1.0, **DESERT)
    assert o.passed is False and "end is" in o.note and "late" in o.note
    assert score(r, min_iou=0.8, **DESERT).passed is False                      # a per-check threshold


def test_cut_the_wrong_shot_fails_with_iou_zero(tmp_path):
    o = score(put(tmp_path, "out", [(53, 34, 108)]), **DESERT)                  # the snow walk
    assert o.passed is False and o.extra["iou"]["iou"] == 0.0
    ev = " ".join(str(x) for x in o.extra["iou"].values())
    assert "34" in ev and "194" in ev                                           # the found and the true interval are reported


def test_other_clip_a_hole_and_no_file_fail(tmp_path):
    assert score(put(tmp_path, "out", [(1, 194, 282)]), **DESERT).passed is False             # another library clip
    o = score(put(tmp_path / "h", "out", [(53, 194, 220), (53, 250, 282)]), **DESERT)       # scattered, not one cut
    assert o.passed is False and "not one cut" in o.note
    o = score(put(tmp_path / "n", "nothing", None), name="nothing", **DESERT)                # no file written
    assert o.passed is not True and "not collected" in o.note                               # nothing to read is never a pass


def test_literal_gold_and_the_spec_errors(tmp_path):
    r = put(tmp_path, "out", [(53, 100, 150)])
    assert score(r, clip="sintel_selects", gold=[100, 150]).passed is True
    for bad, why in ((dict(), "names its stretch"), (dict(cue="sintel_selects/shaman"), "not usable"),
                     (dict(cue="sintel_selects/nope"), "no cue")):
        o = score(r, **bad)                                                       # a spec error is never a pass
        assert o.passed is not True and why in o.note, o.note


def test_project_trim_is_scored_from_the_projects_in_and_out(tmp_path):
    import computeruseworld.vm.app_ops.shotcut as sc

    p = sc.Project.load(str(FIX / "shotcut_saved_v1v2a1.mlt"))
    out = tmp_path / "p.mlt"
    p.save(str(out))
    tl = sc.Project.load(str(out)).summary()
    v1 = [t for t in tl["tracks"] if t["name"] == "V1"][0]
    c = [x for x in v1["clips"] if x["type"] == "clip"][0]
    r = Rec(tmp_path / "r")
    r.state.put_file(PROJ, out.read_bytes())
    spec = {"project": PROJ, "track": "V1", "source": c["name"], "clip": "x", "gold": [c["in"], c["out"]]}
    o = run("media_iou", spec, ctx(r))
    assert o.passed is True and o.extra["iou"]["iou"] == 1.0, o.note
    o = run("media_iou", dict(spec, gold=[c["in"] + 400, c["out"] + 800]), ctx(r))
    assert o.passed is False and o.extra["iou"]["iou"] == 0.0
    assert run("media_iou", dict(spec, source="not_there.mp4"), ctx(r)).passed is False


def _png(path: Path, code, frame, size=(1280, 720)):
    from PIL import Image

    img = np.full((size[1], size[0], 3), 90, np.uint8)
    _cs().draw(img, code, frame)
    Image.fromarray(img).save(path)


def test_still_inside_and_outside_a_cue(tmp_path):
    r = Rec(tmp_path / "r")
    for name, f in (("in", 240), ("edge", 194), ("out", 150), ("other", 240)):
        _png(tmp_path / ("%s.png" % name), 1 if name == "other" else 53, f)
        r.state.put_file("/home/user/%s.png" % name, (tmp_path / ("%s.png" % name)).read_bytes())
    c = ctx(r)
    o = run("media_still_in", {"file": "/home/user/in.png", "cue": "sintel_selects/desert"}, c)
    assert o.passed is True and o.extra["frame"] == 240, o.note
    assert run("media_still_in", {"file": "/home/user/edge.png", "cue": "sintel_selects/desert"}, c).passed is True
    o = run("media_still_in", {"file": "/home/user/out.png", "cue": "sintel_selects/desert"}, c)
    assert o.passed is False and "outside" in o.note
    assert run("media_still_in", {"file": "/home/user/out.png", "cue": "sintel_selects/desert", "margin_frames": 50}, c).passed is True
    # any of several cues
    assert run("media_still_in", {"file": "/home/user/out.png", "cues": ["sintel_selects/desert", "sintel_selects/closeup_dark"]},
               c).passed is False
    assert run("media_still_in", {"file": "/home/user/in.png", "cues": ["sintel_selects/snow_walk", "sintel_selects/desert"]},
               c).passed is True
    # the code band of another clip: nearest-frame search does not apply to a band that reads as another clip's frame
    assert run("media_still_in", {"file": "/home/user/other.png", "cue": "sintel_selects/desert"}, c).passed is False


def test_the_cue_files_are_measured_shots_with_evidence():
    for f in sorted((LIB / "cues").glob("*.cues.yaml")):
        d = yaml.safe_load(f.read_text())
        shots = [tuple(s) for s in d["shots"]]
        for name, c in d["cues"].items():
            assert c["first"] <= c["last"] < d["frames"], (f.name, name)
            if c["measured_by"] == "shot":
                assert (c["first"], c["last"]) in shots, (f.name, name, "not a detected shot")
            if c["usable"]:
                assert c["seconds"] >= 1.5, (f.name, name)
            for e in c["evidence"]:
                assert (LIB / e["file"]).is_file(), e["file"]
        assert (LIB / d["contact_sheet"]).is_file()
