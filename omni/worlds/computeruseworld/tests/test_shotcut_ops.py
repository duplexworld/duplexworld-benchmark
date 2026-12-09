# offline tests of the shotcut ops (open, add, trim, split, move, remove, filters, export, locate, snapshot) with a fake Shotcut
"""The shotcut op bodies end to end on real files, with the running Shotcut replaced by a fake that records the
reopen requests, and the media probe replaced by fixed answers. No VM, no Shotcut, no network.
"""
import json
import os

import pytest

from computeruseworld.vm.app_ops import core, shotcut as sc

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "shotcut")
MEDIA = {"a.mp4": 8.0, "b.mp4": 8.0, "c.mp4": 5.0, "music.wav": 6.0, "logo.png": None}


class FakeApp(object):
    """Shotcut as the ops see it: a title with the project path, and reopen requests."""

    def __init__(self, project=None, modified=False):
        self.project = project
        self.modified = modified
        self.reopened = []

    def state(self):
        return {"running": True, "project": self.project, "modified": self.modified,
                "title": "%s - 1280x720 25.00fps 2ch - Shotcut" % self.project, "windows": 1}

    def reopen(self, path):
        self.reopened.append(path)
        self.project = path
        return self.state()

    def dialogs(self):
        return []


def fake_probe(path):
    name = os.path.basename(path)
    if name.endswith(".png"):
        return {"kind": "image", "duration_s": None, "has_video": True, "has_audio": False}
    if name.endswith(".wav"):
        return {"kind": "audio", "duration_s": MEDIA[name], "has_video": False, "has_audio": True,
                "audio_index": 0, "video_index": None}
    return {"kind": "video", "duration_s": MEDIA[name], "has_video": True, "has_audio": True, "audio_index": 1,
            "video_index": 0}


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Videos").mkdir(parents=True)
    for n in MEDIA:
        (home / "Videos" / n).write_bytes(b"x" * 64)
    monkeypatch.setattr(sc, "HOME", str(home))
    monkeypatch.setattr(sc, "probe_media", fake_probe)
    monkeypatch.setattr(sc, "SETTLE_S", 0.0)
    app = FakeApp()
    monkeypatch.setattr(sc, "APP_CONTROL", app)
    sc.do_open_project({"path": str(home / "Videos" / "cut.mlt"), "video_mode": "HD 720p 25 fps"})
    return app, home


def add(file, track, start, **kw):
    a = {"file": file, "track": track, "start": start}
    a.update(kw)
    return sc.do_add_clip(a)


def layout(app, track="V1"):
    p = sc.Project.load(app.project)
    return [(c["name"], sc.fmt_clock(c["start"], 25), sc.fmt_clock(c["start"] + c["length"], 25),
             c["in"], c["out"]) for c in p.items(p.find_track(track)) if c["type"] == "clip"]


def test_open_project_creates_then_reopens(env):
    app, home = env
    path = str(home / "Videos" / "cut.mlt")
    assert app.reopened == [path] and os.path.exists(path)
    r = sc.do_open_project({"path": "cut"})
    assert r["summary"] == "Opened cut.mlt in Shotcut." and app.reopened[-1] == path
    with pytest.raises(Exception) as e:
        sc.do_open_project({"path": str(home / "Videos" / "new.mlt")})
    assert e.value.code == "bad_argument" and "video_mode" in e.value.message


def test_rough_cut_sequence(env):
    app, home = env
    add("a.mp4", "V1", "0")
    add("b.mp4", "V1", "end")
    r = add("c.mp4", "V1", "end", source_in="00:00:01.000", source_out="00:00:04.000")
    assert r["summary"] == "Added c.mp4 to V1 after the last clip."
    assert layout(app) == [("a.mp4", "00:00:00.000", "00:00:08.000", 0, 199),
                           ("b.mp4", "00:00:08.000", "00:00:16.000", 0, 199),
                           ("c.mp4", "00:00:16.000", "00:00:19.000", 25, 99)]
    # put c first (an insert move closes its gap and pushes the others)
    sc.do_move_clip({"track": "V1", "clip": "c.mp4", "to_start": "00:00:00.000"})
    assert [x[0] for x in layout(app)] == ["c.mp4", "a.mp4", "b.mp4"]
    # move a after b: the time is read on the Timeline before the move (b ends at 00:00:19.000)
    sc.do_move_clip({"track": "V1", "clip": "a.mp4", "to_start": "00:00:19.000"})
    assert [(x[0], x[1]) for x in layout(app)] == [("c.mp4", "00:00:00.000"), ("b.mp4", "00:00:03.000"),
                                                   ("a.mp4", "00:00:11.000")]
    # every edit reopened the project in Shotcut
    assert len(app.reopened) == 1 + 3 + 2


def test_split_trim_remove(env):
    app, _ = env
    add("a.mp4", "V1", "0")
    add("b.mp4", "V1", "end")
    sc.do_split_clip({"track": "V1", "at": "00:00:03.000"})
    assert layout(app)[:2] == [("a.mp4", "00:00:00.000", "00:00:03.000", 0, 74),
                               ("a.mp4", "00:00:03.000", "00:00:08.000", 75, 199)]
    with pytest.raises(Exception) as e:
        sc.do_split_clip({"track": "V1", "at": "00:00:03.000"})
    assert e.value.code == "bad_argument"
    # ripple delete the head: the second part now starts the cut
    sc.do_remove_clip({"track": "V1", "clip": "00:00:01.000"})
    assert layout(app) == [("a.mp4", "00:00:00.000", "00:00:05.000", 75, 199),
                           ("b.mp4", "00:00:05.000", "00:00:13.000", 0, 199)]
    # trim b's head by 2 s with ripple: b keeps its start, plays from 2 s
    sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "new_start": "00:00:07.000", "ripple": True})
    assert layout(app)[1] == ("b.mp4", "00:00:05.000", "00:00:11.000", 50, 199)
    # trim without ripple opens a gap; an edge cannot run into the neighbour or past the media
    sc.do_trim_clip({"track": "V1", "clip": "a.mp4", "new_end": "00:00:04.000"})
    assert layout(app)[0] == ("a.mp4", "00:00:00.000", "00:00:04.000", 75, 174)
    with pytest.raises(Exception) as e:
        sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "new_start": "00:00:03.000"})
    assert e.value.code == "app_error" and "a.mp4" in e.value.message
    with pytest.raises(Exception) as e:
        sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "new_end": "00:00:30.000"})
    assert e.value.code == "bad_argument"
    # lift leaves a gap
    sc.do_remove_clip({"track": "V1", "clip": "a.mp4", "close_gap": False})
    p = sc.Project.load(app.project)
    kinds = [(c["type"], c["start"], c["length"]) for c in p.items(p.find_track("V1"))]
    assert kinds == [("blank", 0, 125), ("clip", 125, 150)]


def test_tracks_images_audio_and_overwrite(env):
    app, _ = env
    add("a.mp4", "V1", "0")
    r = add("logo.png", "V2", "00:00:02.000")
    assert r["summary"].endswith("a new track.")
    add("music.wav", "A1", "0")
    assert layout(app, "V2") == [("logo.png", "00:00:02.000", "00:00:06.000", 0, 99)]
    assert layout(app, "A1") == [("music.wav", "00:00:00.000", "00:00:06.000", 0, 149)]
    # overwrite in the middle of a.mp4 on V1
    add("c.mp4", "V1", "00:00:02.000", source_out="00:00:01.000", mode="overwrite")
    assert layout(app) == [("a.mp4", "00:00:00.000", "00:00:02.000", 0, 49),
                           ("c.mp4", "00:00:02.000", "00:00:03.000", 0, 24),
                           ("a.mp4", "00:00:03.000", "00:00:08.000", 75, 199)]
    # move the logo to a new track V3
    sc.do_move_clip({"track": "V2", "clip": "logo.png", "to_track": "V3", "to_start": "00:00:01.000"})
    assert layout(app, "V2") == [] and layout(app, "V3")[0][:2] == ("logo.png", "00:00:01.000")
    with pytest.raises(Exception) as e:
        add("missing.mp4", "V1", "0")
    assert e.value.code == "not_found"
    with pytest.raises(Exception) as e:
        add("a.mp4", "V1", "0", source_in="00:00:05.000", source_out="00:00:02.000")
    assert e.value.code == "bad_argument"
    with pytest.raises(Exception) as e:
        add("a.mp4", "Music", "0")
    assert e.value.code == "not_found"


def test_filters_through_the_op(env):
    app, _ = env
    add("a.mp4", "V1", "0")
    r = sc.do_set_filter({"track": "V1", "clip": "a.mp4", "filter": "fade in video", "seconds": 1})
    assert r["summary"] == "Added Fade In Video on a.mp4 on V1."
    r = sc.do_set_filter({"track": "V1", "clip": "a", "filter": "Text: Simple", "text": "Spring launch"})
    assert r["filter"] == "Text: Simple"
    r = sc.do_set_filter({"track": "V1", "clip": "a.mp4", "filter": "Fade In Video", "remove": True})
    assert r["summary"].startswith("Removed Fade In Video from")
    snap = sc.do_snapshot({})["timeline"]
    fs = snap["tracks"][0]["clips"][0]["filters"]
    assert [f["name"] for f in fs] == ["Text: Simple"] and fs[0]["argument"] == "Spring launch"
    with pytest.raises(Exception) as e:
        sc.do_set_filter({"track": "V1", "clip": "a.mp4", "filter": "Sepia"})
    assert e.value.code == "bad_argument"


def test_receipts_are_receipts(env):
    """Receipts echo the target as given; never a measured length or what lies under a time."""
    app, _ = env
    add("a.mp4", "V1", "0")
    add("b.mp4", "V1", "end")
    receipts = [
        sc.do_split_clip({"track": "V1", "at": "00:00:12.000"}),
        sc.do_trim_clip({"track": "V1", "clip": "00:00:13.000", "new_end": "00:00:15.000"}),
        sc.do_move_clip({"track": "V1", "clip": "00:00:13.000", "to_start": "end"}),
        sc.do_remove_clip({"track": "V1", "clip": "00:00:01.000"}),
    ]
    for r in receipts:
        visible = {k: v for k, v in r.items() if k != "_detail"}
        text = json.dumps(visible)
        assert "b.mp4" not in text and "a.mp4" not in text and " s long" not in text
        assert len(text) < core.RECEIPT_MAX_CHARS


def test_refuses_when_shotcut_is_not_ready(env, monkeypatch):
    app, _ = env
    app.modified = True
    with pytest.raises(Exception) as e:
        add("a.mp4", "V1", "0")
    assert e.value.code == "app_error" and "unsaved" in e.value.message
    app.modified = False
    app.project = None
    with pytest.raises(Exception) as e:
        add("a.mp4", "V1", "0")
    assert e.value.code == "not_found"


def test_export_starts_a_job(env):
    app, home = env
    add("a.mp4", "V1", "0")

    class Ctx(object):
        started = []

        def start_job(self, kind, argv, cwd=None, env=None, outputs=None):
            self.started.append((kind, argv, outputs))
            return "shotcut-export-0123456789"

    ctx = Ctx()
    r = sc.do_export({"file": "final", "preset": "YouTube"}, ctx=ctx)
    assert r["id"] == "shotcut-export-0123456789" and r["file"] == "final.mp4"
    kind, argv, outputs = ctx.started[0]
    assert outputs == [str(home / "Videos" / "final.mp4")]
    assert "avformat:%s" % outputs[0] in argv and "properties=YouTube" in argv
    with pytest.raises(Exception) as e:
        sc.do_export({"file": "/nowhere/x.mp4"}, ctx=ctx)
    assert e.value.code == "not_found"


def test_locate_with_ruler_labels_and_with_the_layout(env):
    app, _ = env
    add("a.mp4", "V1", "0")
    add("b.mp4", "V1", "end")
    add("music.wav", "A1", "0")
    live = {"ruler": [("00:00:00", (168, 860, 54, 14)), ("00:00:05", (294, 860, 54, 14)),
                      ("00:00:10", (421, 860, 54, 14))],
            "heads": [("V1", (8, 878, 153, 17)), ("A1", (8, 978, 153, 17))],
            "panel": [0, 799, 1920, 1055]}
    r = sc.do_locate({"anchor": {"track": "V1", "clip": "b.mp4"}}, live=live)
    x0, y0, x1, y1 = r["rect"]
    # two tracks: fit_view made the rows 80 px (shotcut:trackHeight 40) so both fit the Timeline panel
    assert abs(x0 - 368) <= 2 and abs(x1 - 568) <= 3 and (y0, y1) == (879, 955) and r["visible"]
    r = sc.do_locate({"anchor": {"time": "00:00:10.000"}}, live=live)
    assert abs((r["rect"][0] + r["rect"][2]) / 2.0 - 419.5) <= 1.5
    r = sc.do_locate({"anchor": {"track": "A1", "clip": "music.wav"}}, live=live)
    assert r["rect"][1] == 979 and r["visible"]
    # no accessibility tree: the layout file and the project's zoom
    r = sc.do_locate({"anchor": {"track": "V1", "clip": "a.mp4"}}, live={})
    assert r["_detail"]["source"] == "layout" and abs(r["rect"][0] - 166) <= 1 and abs(r["rect"][2] - 368) <= 2
    r = sc.do_locate({"anchor": {"player": [0.5, 0.5]}}, live={})
    cx = (r["rect"][0] + r["rect"][2]) / 2.0
    assert abs(cx - 1030) <= 2
    with pytest.raises(Exception) as e:
        sc.do_locate({"anchor": {"clip": "a.mp4"}}, live={})
    assert e.value.code == "bad_argument"


def test_ops_are_registered_with_the_dispatcher():
    ops = {r["name"]: r for r in core.op_table()}
    for verb in ("open_project", "add_clip", "trim_clip", "split_clip", "move_clip", "remove_clip", "set_filter",
                 "export", "locate", "snapshot", "status"):
        assert "shotcut.%s" % verb in ops
    assert ops["shotcut.export"]["long_running"] and ops["shotcut.locate"]["internal"]
    assert ops["shotcut.snapshot"]["internal"] and not ops["shotcut.add_clip"]["internal"]
    assert "shotcut" not in core.DEFAULT.missing_required()


def test_a_real_request_through_core(env, tmp_path, monkeypatch):
    """One request as /run_python sends it, through the dispatcher's lock and reply shape."""
    app, _ = env
    d = core.Dispatcher(autoload=False, lock_path=str(tmp_path / "lock"), job_dir=str(tmp_path / "jobs"))
    spec = core.DEFAULT.ops["shotcut.add_clip"]
    d.ops["shotcut.add_clip"] = spec
    reply = json.loads(d.run(json.dumps({"op": "shotcut.add_clip", "args": {"file": "a.mp4", "track": "V1",
                                                                             "start": "0"}, "lock_wait_s": 2,
                                         "id": "r1"})))
    assert reply["ok"] and reply["receipt"]["summary"] == "Added a.mp4 to V1 at 0." and "detail" in reply
    reply = json.loads(d.run(json.dumps({"op": "shotcut.add_clip", "args": {"file": "a.mp4", "track": "V9",
                                                                             "start": "0"}, "lock_wait_s": 2,
                                         "id": "r2"})))
    assert not reply["ok"] and reply["error"]["code"] == "not_found" and reply["effect"] == "none"


def test_brightness_opacity_and_size_position(env):
    """The three filters added in loop 1, written as Shotcut 26.9 writes them (shotcut:filter, mlt_service, props)."""
    app, _ = env
    add("a.mp4", "V1", "0")
    add("logo.png", "V2", "00:00:01.000")
    sc.do_set_filter({"track": "V1", "clip": "a.mp4", "filter": "Fade In Video", "seconds": 1})
    r = sc.do_set_filter({"track": "V1", "clip": "a.mp4", "filter": "brightness", "percent": 140})
    assert r["filter"] == "Brightness"
    sc.do_set_filter({"track": "V2", "clip": "logo.png", "filter": "Opacity", "percent": 60})
    sc.do_set_filter({"track": "V2", "clip": "logo.png", "filter": "Size, Position & Rotate",
                      "rect": "960, 40, 280, 158"})
    p = sc.Project.load(app.project)
    a = [c for c in p.items(p.find_track("V1")) if c["type"] == "clip"][0]["producer"]
    names = [sc.filter_name(f) for f in a.findall("filter")]
    assert names == ["Fade In Video", "Brightness"]
    br = a.findall("filter")[1]
    assert sc.props(br) == {"level": "1.4", "mlt_service": "brightness", "rgb_only": "1"}
    lg = [c for c in p.items(p.find_track("V2")) if c["type"] == "clip"][0]["producer"]
    op, sp = lg.findall("filter")
    assert sc.props(op)["shotcut:filter"] == "brightnessOpacity" and sc.props(op)["alpha"] == "0.6"
    assert sc.props(op)["opacity"] == "0.6"
    assert sc.props(sp)["shotcut:filter"] == "affineSizePosition" and sc.props(sp)["mlt_service"] == "affine"
    assert sc.props(sp)["transition.rect"] == "960 40 280 158 1"
    # setting Brightness again changes the same filter; the fade is still told apart from it
    sc.do_set_filter({"track": "V1", "clip": "a.mp4", "filter": "Brightness", "percent": 80})
    p = sc.Project.load(app.project)
    a = [c for c in p.items(p.find_track("V1")) if c["type"] == "clip"][0]["producer"]
    assert [sc.props(f).get("level") for f in a.findall("filter")][1] == "0.8"
    snap = sc.do_snapshot({})["timeline"]
    v2 = [t for t in snap["tracks"] if t["name"] == "V2"][0]["clips"][0]["filters"]
    assert [f["name"] for f in v2] == ["Opacity", "Size, Position & Rotate"]
    assert v2[1]["transition.rect"] == "960 40 280 158 1"
    for bad in ({"filter": "Brightness"}, {"filter": "Brightness", "percent": 250},
                {"filter": "Opacity", "percent": -5}, {"filter": "Size, Position & Rotate", "rect": "10 10"},
                {"filter": "Size, Position & Rotate", "rect": "2000 10 50 50"}):
        args = {"track": "V1", "clip": "a.mp4"}
        args.update(bad)
        with pytest.raises(Exception) as e:
            sc.do_set_filter(args)
        assert e.value.code == "bad_argument", bad
    # a refused setting leaves no half-made filter behind
    p = sc.Project.load(app.project)
    a = [c for c in p.items(p.find_track("V1")) if c["type"] == "clip"][0]["producer"]
    assert [sc.filter_name(f) for f in a.findall("filter")] == ["Fade In Video", "Brightness"]


def test_locate_anchor_aliases(env):
    """S6's anchor names: timeline_clip and player_frame_xy resolve like {track, clip} and {player}."""
    app, _ = env
    add("a.mp4", "V1", "0")
    r1 = sc.do_locate({"anchor": {"track": "V1", "clip": "a.mp4"}}, live={})
    r2 = sc.do_locate({"anchor": {"timeline_clip": {"track": "V1", "clip": "a.mp4"}}}, live={})
    assert r1["rect"] == r2["rect"]
    r3 = sc.do_locate({"anchor": {"player": [0.75, 0.25]}}, live={})
    r4 = sc.do_locate({"anchor": {"player_frame_xy": [960, 180]}}, live={})
    assert r3["rect"] == r4["rect"]


def test_locate_player_from_the_accessibility_tree(env):
    """The player's video area read live (a window that is not maximized) wins over the layout file, and the
 picture is letterboxed inside it at the project's shape."""
    app, _ = env
    add("a.mp4", "V1", "0")
    live = {"ruler": [], "heads": [], "panel": None, "player": [260, 120, 660, 420]}   # 400x300: bars top and bottom
    r = sc.do_locate({"anchor": {"player": [0.5, 0.5]}}, live=live)
    assert r["_detail"]["source"] == "atspi" and r["_detail"]["frame_rect"] == [260, 158, 660, 382]
    assert r["rect"] == [456, 266, 464, 274]
    r = sc.do_locate({"anchor": {"player": [0.0, 0.0]}}, live=live)
    assert r["rect"][:2] == [256, 153]        # the frame starts at y 157.5
    r = sc.do_locate({"anchor": {"player": [0.5, 0.5]}}, live={})
    assert r["_detail"]["source"] == "layout"


def test_fit_view_keeps_tracks_and_timeline_in_view(env):
    """The agent cannot scroll the Timeline, so an edit that adds a track or runs past the panel's right edge
 shrinks the rows or zooms out, as far as needed and never the other way."""
    app, _ = env
    add("a.mp4", "V1", "0")
    p = sc.Project.load(app.project)
    assert sc.get_prop(p.tractor, "shotcut:trackHeight") is None          # one track at the default 50 fits
    add("music.wav", "A1", "0")
    add("logo.png", "V2", "0")
    p = sc.Project.load(app.project)
    assert sc.get_prop(p.tractor, "shotcut:trackHeight") == "26"           # three rows of 52 px in 160
    for _ in range(9):                                                     # 8 s clips: 80 s, past 1550 px at 1.01
        add("b.mp4", "V1", "end")
    p = sc.Project.load(app.project)
    scale = float(sc.get_prop(p.tractor, "shotcut:scaleFactor"))
    assert abs(p.length() * scale - 1550) < 1 and scale < 1.01
    sc.do_remove_clip({"track": "V1", "clip": "00:01:10.000"})
    p = sc.Project.load(app.project)
    assert float(sc.get_prop(p.tractor, "shotcut:scaleFactor")) == scale   # never zooms back in by itself
    assert sc.fit_view(p) == {}
