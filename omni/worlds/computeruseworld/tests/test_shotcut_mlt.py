# offline tests of the shotcut backend's MLT model: times, Shotcut-saved files, new projects, tracks, edits
"""The MLT project model in src/vm/app_ops/shotcut.py, without a VM or Shotcut.

The fixtures in tests/fixtures/shotcut/ are real files: one saved by Shotcut 26.9.27 itself (V1 with two clips, V2
with a still image and a WAV, an empty A1), one this backend wrote, and the same file after Shotcut opened and
re-saved it (the owner test container).
"""
import os
import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest

from computeruseworld.vm.app_ops import shotcut as sc

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "shotcut")


# ================================================================================================ times
@pytest.mark.parametrize("text,fps,frames", [
    ("00:00:07.960", 25, 199), ("00:00:04.000", 25, 100), ("00:00:04:12", 25, 112), ("4", 25, 100),
    ("4.5", 25, 112), ("01:05", 25, 1625), ("01:05.5", 25, 1638), (2.0, 25, 50), (0, 25, 0),
    ("00:00:01.001", Fraction(30000, 1001), 30), ("00:01:00:00", 30, 1800),
])
def test_parse_time(text, fps, frames):
    assert sc.parse_time(text, fps) == frames


@pytest.mark.parametrize("bad", ["", "abc", "-1", "00:00:04:30", "1:2:3:4:5", True, -2])
def test_parse_time_refuses(bad):
    with pytest.raises(Exception) as e:
        sc.parse_time(bad, 25)
    assert getattr(e.value, "code", None) == "bad_argument"


def test_clock_round_trip_at_ntsc_rates():
    fps = Fraction(30000, 1001)
    for f in (0, 1, 29, 30, 1799, 17982, 107892):
        assert sc.parse_time(sc.fmt_clock(f, fps), fps) == f
    assert sc.fmt_clock(199, 25) == "00:00:07.960"
    assert sc.fmt_clock(25 * 3661, 25) == "01:01:01.000"
    assert sc.fmt_timecode(112, 25) == "00:00:04:12"


# ================================================================================================ Shotcut's own files
def test_reads_a_project_shotcut_saved():
    p = sc.Project.load(os.path.join(FIX, "shotcut_saved_v1v2a1.mlt"))
    assert (p.width, p.height, p.fps) == (1280, 720, 25)
    assert [t.name for t in p.display_tracks()] == ["V2", "V1", "A1"]
    assert [(t.name, t.kind) for t in p.tracks()] == [("V1", "video"), ("V2", "video"), ("A1", "audio")]
    v1 = p.find_track("v1")
    clips = [(c["name"], c["start"], c["length"], c["in"], c["out"]) for c in p.items(v1) if c["type"] == "clip"]
    assert clips == [("A_intro.mp4", 0, 200, 0, 199), ("B_kitchen.mp4", 200, 200, 0, 199)]
    v2 = [c for c in p.items(p.find_track("V2")) if c["type"] == "clip"]
    assert [c["name"] for c in v2] == ["logo.png", "music.wav"]
    assert p.length() == 400


def test_shotcut_keeps_what_we_write():
    """Our file and Shotcut's re-save of it describe the same timeline and the same filters."""
    ours = sc.Project.load(os.path.join(FIX, "ours_written.mlt")).summary()
    theirs = sc.Project.load(os.path.join(FIX, "shotcut_resaved_ours.mlt")).summary()

    def norm(summary):
        out = []
        for t in summary["tracks"]:
            for c in t["clips"]:
                fs = sorted((f["name"], f.get("level"), f.get("gain"), f.get("argument"), f.get("geometry"),
                             f.get("shotcut:animIn"), f.get("shotcut:animOut")) for f in c["filters"])
                out.append((t["name"], c["name"], c["start"], c["end"], c["in"], c["out"], fs))
        return out

    assert norm(ours) == norm(theirs)
    names = {f["name"] for t in ours["tracks"] for c in t["clips"] for f in c["filters"]}
    assert names == {"Fade In Video", "Fade Out Video", "Text: Simple", "Gain / Volume", "Fade Out Audio", "Mute"}


# ================================================================================================ new projects
def test_new_project_is_shotcut_shaped(tmp_path):
    path = str(tmp_path / "p.mlt")
    p = sc.Project.new(path, "HD 1080p 30 fps")
    p.save()
    root = ET.parse(path).getroot()
    assert root.get("producer") == "main_bin" and root.get("title").startswith("Shotcut version")
    assert root.find("profile").get("description") == "HD 1080p 30 fps"
    ids = [el.get("id") for el in root]
    assert ids.index("main_bin") < ids.index("black") < ids.index("background") < ids.index("playlist0") < \
        ids.index("tractor0")
    q = sc.Project.load(path)
    assert [t.name for t in q.tracks()] == ["V1"] and q.length() == 0
    with pytest.raises(Exception):
        sc.Project.new(path, "HD 900p")


def test_add_tracks_like_shotcut(tmp_path):
    p = sc.Project.new(str(tmp_path / "p.mlt"), "HD 720p 25 fps")
    a1, made = p.track_or_create("A1")
    assert made and a1.kind == "audio" and a1.track_el.get("hide") == "video"
    v2, made = p.track_or_create("V2")
    assert made and v2.kind == "video"
    trans = [{x.get("name"): x.text for x in t.findall("property")} for t in p.tractor.findall("transition")]
    blends = [(t["a_track"], t["b_track"], t["disable"]) for t in trans if t["mlt_service"] == "qtblend"]
    assert blends == [("0", "1", "1"), ("1", "3", "0")]
    mixes = sorted(t["b_track"] for t in trans if t["mlt_service"] == "mix")
    assert mixes == ["1", "2", "3"]
    assert [t.name for t in p.display_tracks()] == ["V2", "V1", "A1"]
    with pytest.raises(Exception) as e:
        p.track_or_create("V4")
    assert e.value.code == "not_found"
    with pytest.raises(Exception):
        p.track_or_create("Music")


# ================================================================================================ edits on segments
def _project_with(tmp_path, clips, fps_mode="HD 720p 25 fps"):
    """A project with clips on V1: [(name, frames)], each from its file's start."""
    p = sc.Project.new(str(tmp_path / "p.mlt"), fps_mode)
    v1 = p.find_track("V1")
    t = 0
    for name, n in clips:
        media = {"kind": "video", "duration_s": n / 25.0, "audio_index": 1, "video_index": 0}
        prod, length = p.make_producer("/media/%s" % name, media, v1)
        p.insert_producer(prod, v1)
        seg = {"type": "clip", "start": t, "length": n, "in": 0, "out": n - 1,
               "entry": ET.Element("entry", {"producer": prod.get("id")}), "producer": prod, "name": name}
        sc.place(p, v1, seg, t, "insert")
        t += n
    p.save()
    return sc.Project.load(p.path)


def _layout(p, track="V1"):
    return [(c["type"], c.get("name"), c["start"], c["length"], c.get("in"), c.get("out"))
            for c in p.items(p.find_track(track))]


def test_split_gives_each_half_its_own_producer(tmp_path):
    p = _project_with(tmp_path, [("a.mp4", 200), ("b.mp4", 100)])
    seg = p.find_clip(p.find_track("V1"), "a.mp4")
    p.set_filter(seg, "Fade In Video", seconds=1)
    p.set_filter(seg, "Mute")
    v1 = p.find_track("V1")
    before, _, after = sc._cut_range(p, v1, p.items(v1), 80, 80)
    p.write_items(v1, before + after)
    p.save()
    q = sc.Project.load(p.path)
    assert _layout(q) == [("clip", "a.mp4", 0, 80, 0, 79), ("clip", "a.mp4", 80, 120, 80, 199),
                          ("clip", "b.mp4", 200, 100, 0, 99)]
    its = [c for c in q.items(q.find_track("V1")) if c["type"] == "clip"]
    assert its[0]["producer"].get("id") != its[1]["producer"].get("id")
    fids = [f.get("id") for el in q.root for f in el.findall("filter")]
    assert len(fids) == len(set(fids))
    # the filters follow each half's new in and out points
    f2 = [f for f in its[1]["producer"].findall("filter")]
    assert {f.get("in") for f in f2} == {"00:00:03.200"} and {f.get("out") for f in f2} == {"00:00:07.960"}
    with pytest.raises(Exception) as e:
        q.find_clip(q.find_track("V1"), "a.mp4")
    assert e.value.code == "ambiguous"
    assert q.find_clip(q.find_track("V1"), "00:00:05.000")["in"] == 80


def test_insert_and_overwrite(tmp_path):
    p = _project_with(tmp_path, [("a.mp4", 100), ("b.mp4", 100)])
    v1 = p.find_track("V1")
    media = {"kind": "video", "duration_s": 2.0, "audio_index": 1, "video_index": 0}
    prod, _ = p.make_producer("/media/c.mp4", media, v1)
    p.insert_producer(prod, v1)
    seg = {"type": "clip", "start": 50, "length": 50, "in": 0, "out": 49,
           "entry": ET.Element("entry", {"producer": prod.get("id")}), "producer": prod, "name": "c.mp4"}
    sc.place(p, v1, dict(seg), 50, "overwrite")
    assert _layout(p) == [("clip", "a.mp4", 0, 50, 0, 49), ("clip", "c.mp4", 50, 50, 0, 49),
                          ("clip", "b.mp4", 100, 100, 0, 99)]
    prod2, _ = p.make_producer("/media/d.mp4", media, v1)
    p.insert_producer(prod2, v1)
    seg2 = dict(seg, entry=ET.Element("entry", {"producer": prod2.get("id")}), producer=prod2, name="d.mp4")
    sc.place(p, v1, seg2, 25, "insert")
    assert _layout(p) == [("clip", "a.mp4", 0, 25, 0, 24), ("clip", "d.mp4", 25, 50, 0, 49),
                          ("clip", "a.mp4", 75, 25, 25, 49), ("clip", "c.mp4", 100, 50, 0, 49),
                          ("clip", "b.mp4", 150, 100, 0, 99)]


def test_insert_past_the_end_leaves_a_gap(tmp_path):
    p = _project_with(tmp_path, [("a.mp4", 100)])
    v1 = p.find_track("V1")
    media = {"kind": "video", "duration_s": 2.0, "audio_index": 1, "video_index": 0}
    prod, _ = p.make_producer("/media/c.mp4", media, v1)
    p.insert_producer(prod, v1)
    seg = {"type": "clip", "start": 150, "length": 50, "in": 0, "out": 49,
           "entry": ET.Element("entry", {"producer": prod.get("id")}), "producer": prod, "name": "c.mp4"}
    sc.place(p, v1, seg, 150, "insert")
    assert _layout(p) == [("clip", "a.mp4", 0, 100, 0, 99), ("blank", None, 100, 50, None, None),
                          ("clip", "c.mp4", 150, 50, 0, 49)]


def test_normalize_keeps_background_as_long_as_the_timeline(tmp_path):
    p = _project_with(tmp_path, [("a.mp4", 100), ("b.mp4", 60)])
    ids = p.by_id()
    assert ids["black"].get("out") == "00:00:06.360"
    assert p.tractor.get("out") == "00:00:06.360"


# ================================================================================================ filters
def test_fades_follow_shotcut_keyframes(tmp_path):
    p = _project_with(tmp_path, [("a.mp4", 200)])
    seg = p.find_clip(p.find_track("V1"), "a.mp4")
    assert p.set_filter(seg, "Fade In Video", seconds=1.5) == "added"
    assert p.set_filter(seg, "Fade Out Audio", seconds=2) == "added"
    assert p.set_filter(seg, "Fade In Video", seconds=1) == "changed"
    fs = {sc.get_prop(f, "shotcut:filter"): sc.props(f) for f in seg["producer"].findall("filter")}
    assert fs["fadeInBrightness"]["level"] == "00:00:00.000=0;00:00:00.960=1"
    assert fs["fadeInBrightness"]["shotcut:animIn"] == "00:00:01.000"
    assert fs["fadeOutVolume"]["level"] == "00:00:06.000=0;00:00:07.960=-60"
    with pytest.raises(Exception) as e:
        p.set_filter(seg, "Fade Out Video", seconds=9)
    assert e.value.code == "bad_argument"


def test_gain_mute_text_and_remove(tmp_path):
    p = _project_with(tmp_path, [("a.mp4", 200)])
    seg = p.find_clip(p.find_track("V1"), "a.mp4")
    p.set_filter(seg, "Gain / Volume", level_db=-12)
    p.set_filter(seg, "Mute")
    p.set_filter(seg, "Text: Simple", text="Riverside Park", position="top right")
    fs = {sc.get_prop(f, "shotcut:filter"): sc.props(f) for f in seg["producer"].findall("filter")}
    assert fs["audioGain"]["level"] == "-12" and fs["audioGain"]["mlt_service"] == "volume"
    assert fs["muteVolume"]["gain"] == "0"
    t = fs["dynamicText"]
    assert (t["argument"], t["geometry"], t["halign"], t["valign"]) == ("Riverside Park", "50%/0%:50%x50%", "right",
                                                                         "top")
    assert p.set_filter(seg, "Mute", remove=True) == "removed"
    assert not p.find_filter(seg["producer"], "Mute")
    for bad in ({"level_db": None}, {"level_db": 99}):
        with pytest.raises(Exception):
            p.set_filter(seg, "Gain / Volume", **bad)
    with pytest.raises(Exception):
        p.set_filter(seg, "Text: Simple", text="x", position="middle left")
    with pytest.raises(Exception) as e:
        p.set_filter(seg, "Mute", remove=True)
    assert e.value.code == "not_found"


def test_lower_third_is_shotcuts_preset(tmp_path):
    p = _project_with(tmp_path, [("a.mp4", 50)])
    seg = p.find_clip(p.find_track("V1"), "a.mp4")
    p.set_filter(seg, "Text: Simple", text="Dana Reyes\nField producer")
    f = p.find_filter(seg["producer"], "Text: Simple")[0]
    assert sc.get_prop(f, "geometry") == "0%/76%:100%x14%"
    assert sc.get_prop(f, "size") == "360"  # profile height over two lines: MLT fits the text into the box


# ================================================================================================ export command
def test_export_argv_uses_shotcut_presets(tmp_path):
    p = _project_with(tmp_path, [("a.mp4", 250)])
    argv, ext = sc.export_argv(p, "/out/x.mp4", "YouTube")
    assert argv[1:3] == ["-quiet", p.path] and "properties=YouTube" in argv and ext == "mp4"
    argv, ext = sc.export_argv(p, "/out/x.mp3", "MP3", start="00:00:02.000", end="00:00:06.000")
    assert "properties=MP3" in argv and "in=50" in argv and "out=149" in argv and ext == "mp3"
    argv, _ = sc.export_argv(p, "/out/x.mp4", "Default", resolution="1280x720")
    assert "vcodec=libx264" in argv and "crf=23" in argv and "g=125" in argv
    assert "width=1280" in argv and "height=720" in argv
    for bad in ({"preset": "Hollywood"}, {"preset": "Default", "resolution": "big"},
                {"preset": "Default", "start": "00:00:05.000", "end": "00:00:02.000"}):
        with pytest.raises(Exception):
            sc.export_argv(p, "/out/x.mp4", bad.pop("preset"), **bad)


def test_save_keeps_the_file_mode(tmp_path):
    """An edit replaces the file atomically but keeps its permissions (mkstemp alone would leave 0600)."""
    import stat
    path = str(tmp_path / "p.mlt")
    sc.Project.new(path, "HD 720p 25 fps").save(path)
    um = os.umask(0)
    os.umask(um)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o666 & ~um
    os.chmod(path, 0o640)
    sc.Project.load(path).save()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o640
