# Studio check kinds on media made here with ffmpeg and on Shotcut fixtures and library
"""Shotcut projects (mlt_*), media files (media_probe, audio_*, media_fade_out, media_edl on code strip,
media_captions), images (image_*), the voice-over kinds on the library's own raw, gold and truth, and the studio forms
of value_landed and state_restored. ffmpeg and ffprobe run on the host; nothing else is needed."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from scoring_kit import WORLD, Rec, ctx, run

FIX = WORLD / "tests" / "fixtures" / "shotcut"
LIB = WORLD / "data" / "media" / "library"
PROJ = "/home/user/Videos/p/p.mlt"


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=2", "-f", "lavfi", "-i",
       "sine=frequency=440:duration=2:sample_rate=48000", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
       "-shortest", d / "clip.mp4")
    ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=3", "-vf", "fade=t=out:st=2.4:d=0.6",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", d / "fade.mp4")
    ff("-f", "lavfi", "-i", "sine=frequency=300:duration=1:sample_rate=48000", "-f", "lavfi", "-i",
       "anullsrc=r=48000:cl=mono", "-filter_complex",
       "[1]atrim=duration=1[s];[0][s][0]concat=n=3:v=0:a=1,volume=0.5", d / "gap.wav")
    return d


def _proj(tmp_path, edit=None) -> Path:
    """fixture project (V2 logo and music, V1 A_intro then B_kitchen, A1 empty), edited by own model."""
    import computeruseworld.vm.app_ops.shotcut as sc

    p = sc.Project.load(str(FIX / "shotcut_saved_v1v2a1.mlt"))
    if edit:
        edit(p, sc)
    out = tmp_path / "p.mlt"
    p.save(str(out))
    return out


def test_mlt_track_entries_clip_present_and_duration(tmp_path):
    r = Rec(tmp_path / "r")
    r.state.put_file(PROJ, _proj(tmp_path).read_bytes())
    c = ctx(r)
    spec = {"project": PROJ, "track": "V1", "entries": [{"file": "A_intro.mp4", "in": [0, 5], "out": [195, 199]},
                                                       {"file": "b kitchen", "in": 0, "out": 199}]}
    assert run("mlt_track_entries", spec, c).passed is True
    o = run("mlt_track_entries", dict(spec, entries=spec["entries"][:1]), c)
    assert o.passed is False and "exactly" in o.note                        # entries: the count must be equal
    assert run("mlt_track_entries", {"file": PROJ, "track": "V1", "expect": [{"name": "B_kitchen", "start": 200}]},
               c).passed is True                                              # expect: a subsequence
    assert run("mlt_clip_present", {"project": PROJ, "resource": "logo", "not_on": ["V1"]}, c).passed is True
    assert run("mlt_clip_present", {"project": PROJ, "resource": "logo", "on": ["V1"]}, c).passed is False
    assert run("mlt_duration", {"project": PROJ, "length": "00:00:16.000"}, c).passed is True




def _with_filters(p, sc):
    tr = p.find_track("V1")
    segs = p.items(tr)
    p.set_filter(segs[-1], "Fade Out Video", seconds=1.0)
    p.set_filter(segs[0], "Text: Simple", text="Dr Abena Mensah-Clarke, Director of Community Programmes",
                 position="bottom left")
    p.set_filter(segs[-1], "Gain / Volume", level_db=-15)


def test_mlt_filter_text_and_the_studio_forms(tmp_path):
    r = Rec(tmp_path / "r")
    r.state.put_file(PROJ, _proj(tmp_path, _with_filters).read_bytes())
    c = ctx(r)
    assert run("mlt_filter", {"project": PROJ, "track": "V1", "clip": "last", "filter": "Fade Out Video",
                              "frames": [20, 30]}, c).passed is True
    assert run("mlt_filter", {"project": PROJ, "track": "V1", "clip": "last", "filter": "Fade Out Video",
                              "frames": [40, 50]}, c).passed is False
    assert run("mlt_filter", {"project": PROJ, "track": "V1", "clip": "first", "filter": "Fade Out Video",
                              "present": False}, c).passed is True
    text = {"project": PROJ, "track": "V1", "onset": {"file": "A_intro.mp4", "source_frame": 10},
            "starts_by_frames": 50, "on_screen_at_frames": 25, "duration_frames": [75, 250],
            "tokens_in_order": ["dr", "abena", "mensah", "clarke", "director"], "valign_in": ["bottom"]}
    o = run("mlt_text", text, c)
    assert o.passed is True, o.note
    assert run("mlt_text", dict(text, tokens_in_order=["director", "abena"]), c).passed is False
    assert run("mlt_text", dict(text, valign_in=["top"]), c).passed is False
    land = {"project": PROJ, "clip": {"track": "V1", "resource": "B_kitchen.mp4"},
            "filter_any": [{"filter": "Gain / Volume", "level_db_max": -9}, {"filter": "Mute"}]}
    assert run("value_landed", land, c).passed is True
    land["filter_any"][0]["level_db_max"] = -20
    assert run("value_landed", land, c).passed is False
    absent = {"project": PROJ, "clip": {"track": "V1", "resource": "A_intro"}, "filter_absent": ["Fade In Video"]}
    assert run("state_restored", absent, c).passed is True
    assert run("state_restored", dict(absent, filter_absent=["Text: Simple"]), c).passed is False
    deixis = {"target": "name_spot", "project": PROJ, "expect": {"track": "V1", "filter": "Text: Simple",
                                                                  "halign": "left", "valign": "bottom"}}
    assert run("target_used", deixis, c).passed is True
    assert run("target_used", dict(deixis, expect={"track": "V1", "filter": "Text: Simple", "halign": "right"}),
               c).passed is False


def test_the_timeline_from_shotcuts_snapshot_when_no_file_is_named(tmp_path):
    import computeruseworld.vm.app_ops.shotcut as sc

    r = Rec(tmp_path / "r")
    r.state.put_snapshot("shotcut", {"project": PROJ, "timeline": sc.Project.load(str(_proj(tmp_path))).summary()})
    assert run("mlt_track_entries", {"read": "shotcut_snapshot", "track": "V1", "entries": [
        {"file": "A_intro.mp4"}, {"file": "B_kitchen.mp4"}]}, ctx(r)).passed is True


def test_media_probe_and_match(tmp_path, media):
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/Videos/clip.mp4", (media / "clip.mp4").read_bytes())
    c = ctx(r)
    spec = {"file": "/home/user/Videos/clip.mp4", "duration_s": {"value": 2.0, "tol": 0.1},
            "video": {"codec_in": ["h264", "hevc"], "width": 320, "height": 240, "fps": 25, "frames": {"value": 50, "tol": 1}},
            "audio": {"streams_min": 1, "codec": "aac"}}
    assert run("media_probe", spec, c).passed is True, run("media_probe", spec, c).note
    assert run("media_probe", dict(spec, video={"width": 640}), c).passed is False
    assert run("media_probe", {"file": "/home/user/Videos/clip.mp4", "frames": [45, 55], "audio": True}, c).passed
    from computeruseworld.scoring.checks.media import find_command

    m = {"dir": "/home/user/Videos", "depth": 2, "stem_normalized": "clip", "ext": ["mp4"]}
    r.state.put_command(find_command("/home/user/Videos", 2), False, {
        "output": "1700000000.5 /home/user/Videos/old/Clip.mp4\n1700000100.0 /home/user/Videos/clip.mp4\n", "returncode": 0})
    o = run("media_probe", {"match": m, "video": {"width": 320}}, ctx(r))
    assert o.passed is True and "clip.mp4" in o.note
    sib = [{"by": "ours", "kind": "media_probe", "match": m}]
    assert run("media_probe", {"match": "same", "frames": [45, 55]}, ctx(r, siblings=sib)).passed is True


def test_audio_loudness_and_silence(tmp_path, media):
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/a.wav", (media / "gap.wav").read_bytes())
    c = ctx(r)
    assert run("audio_loudness", {"file": "/home/user/a.wav", "max_db": {"min": -26, "max": -22}}, c).passed is True
    assert run("audio_loudness", {"file": "/home/user/a.wav", "lufs": {"min": -30, "max": -5},
                                  "true_peak_max_db": 0}, c).passed is True
    assert run("audio_silence", {"file": "/home/user/a.wav", "silent_between": [1.1, 1.9]}, c).passed is True
    assert run("audio_silence", {"file": "/home/user/a.wav", "max_silence_s": 0.5}, c).passed is False
    assert run("audio_silence", {"file": "/home/user/a.wav", "none_between": [0.1, 0.9]}, c).passed is True


def test_media_fade_out(tmp_path, media):
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/f.mp4", (media / "fade.mp4").read_bytes())
    r.state.put_file("/home/user/c.mp4", (media / "clip.mp4").read_bytes())
    spec = {"file": "/home/user/f.mp4", "last_luma_max": 16, "ref_before_s": 1.5, "ref_min": 30, "fade_frames": [10, 20]}
    assert run("media_fade_out", spec, ctx(r)).passed is True, run("media_fade_out", spec, ctx(r)).note
    assert run("media_fade_out", dict(spec, file="/home/user/c.mp4"), ctx(r)).passed is False


def _strip_video(path: Path, runs: list, size=(640, 360)):
    """A video whose frames carry code strip: runs [(code, first source frame, last)]."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("cs", LIB / "codestrip.py")
    cs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cs)
    w, h = size
    frames = []
    for code, f0, f1 in runs:
        for f in range(f0, f1 + 1):
            img = np.full((h, w, 3), 90, np.uint8)
            frames.append(cs.draw(img, code, f).tobytes())
    p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (w, h),
                        "-r", "25", "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(path)],
                       input=b"".join(frames), check=True)
    return p


def test_media_edl_both_forms(tmp_path):
    v = tmp_path / "edl.mp4"
    _strip_video(v, [(1, 10, 34), (3, 0, 24)])
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/e.mp4", v.read_bytes())
    c = ctx(r)
    s6 = {"file": "/home/user/e.mp4", "frames": [0, 49], "expect": [["coffee_pour", 10, 34], ["coffee_cherries", 0, 24]],
          "tol_frames": 1, "decoded_min": 0.9, "wrong_max": 0}
    assert run("media_edl", s6, c).passed is True, run("media_edl", s6, c).note
    o = run("media_edl", dict(s6, expect=[["coffee_pour", 0, 24], ["coffee_cherries", 0, 24]]), c)
    assert o.passed is False and "frames" in o.note
    s5 = {"file": "/home/user/e.mp4", "expect": [{"code": 1, "first": [8, 12], "last": [30, 36]},
                                                 {"code": 3, "first": 0, "last": 24}], "fill": True}
    assert run("media_edl", s5, c).passed is True
    assert run("media_edl", dict(s5, expect=s5["expect"][:1]), c).passed is False     # clip 3 is not asked for


def test_voice_onset_and_cleanup_on_the_librarys_own_voice(tmp_path):
    gold, raw, truth = (LIB / "audio" / "voice" / n for n in ("marrowind_vo_gold.wav", "marrowind_vo_raw.wav",
                                                              "marrowind_vo_truth.json"))
    if not (gold.is_file() and raw.is_file() and truth.is_file()):
        pytest.skip("voice-over files are not built")
    ad = tmp_path / "ad.wav"
    ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1.4", "-i", gold, "-filter_complex",
       "[0][1]concat=n=2:v=0:a=1", "-ar", "48000", "-ac", "1", ad)
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/ad.wav", ad.read_bytes())
    r.state.put_file("/home/user/vo_clean.wav", gold.read_bytes())
    r.state.put_file("/home/user/vo_raw.wav", raw.read_bytes())
    c = ctx(r)
    lib = lambda n: {"library": "audio/voice/%s" % n}  # noqa: E731
    on = {"file": "/home/user/ad.wav", "gold": lib(gold.name), "truth": lib(truth.name), "onset_s": [1.5, 1.7],
          "corr_min": 0.5}
    o = run("audio_voice_onset", on, c)
    assert o.passed is True and abs(o.extra["onset_s"] - 1.6) < 0.02, o.note
    assert run("audio_voice_onset", dict(on, onset_s=[0.0, 1.0]), c).passed is False
    clean = {"file": "/home/user/vo_clean.wav", "raw": lib(raw.name), "gold": lib(gold.name), "truth": lib(truth.name),
             "words_kept": {"corr_min": 0.8, "shift_s": [-0.7, 0.05]}, "hiss_down": {"drop_db_min": 4.5},
             "cough_gone": {"between_sentences": [2, 3], "peak_dbfs_max": -30}}
    o = run("audio_voiceover_clean", clean, c)
    assert o.passed is True, o.note
    o = run("audio_voiceover_clean", dict(clean, file="/home/user/vo_raw.wav"), c)
    assert o.passed is False and ("hiss" in o.note or "peaks" in o.note)




