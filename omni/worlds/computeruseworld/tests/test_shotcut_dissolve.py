# offline tests of the Shotcut dissolve (trim_clip dissolve_s, remove_clip on a dissolve) against Shotcut's own saved file
"""no Shotcut tool could make a dissolve. Loop 3 adds `dissolve_s` to shotcut_trim_clip and lets
shotcut_remove_clip take a dissolve out. The structure is checked against a project Shotcut 26.9.27 saved itself
after a user dragged clip B onto clip A in the the owner container (fixtures/shotcut/shotcut_saved_dissolve.mlt; its
start, ours_two_clips.mlt, was written by these ops). No VM, no Shotcut: the app is a fake that records reopens."""
import os
import shutil

import pytest

from computeruseworld.vm.app_ops import shotcut as sc

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "shotcut")
MEDIA = {"a.mp4": 8.0, "b.mp4": 8.0, "c.mp4": 5.0}


class FakeApp(object):
    def __init__(self, project=None):
        self.project = project
        self.reopened = []

    def state(self):
        return {"running": True, "project": self.project, "modified": False, "title": "x - Shotcut", "windows": 1}

    def reopen(self, path):
        self.reopened.append(path)
        self.project = path
        return self.state()

    def dialogs(self):
        return []


def fake_probe(path):
    return {"kind": "video", "duration_s": MEDIA[os.path.basename(path)], "has_video": True, "has_audio": True,
            "audio_index": 1, "video_index": 0}


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Videos").mkdir(parents=True)
    for n in MEDIA:
        (home / "Videos" / n).write_bytes(b"x" * 64)
    monkeypatch.setattr(sc, "HOME", str(home))
    monkeypatch.setattr(sc, "probe_media", fake_probe)
    app = FakeApp()
    monkeypatch.setattr(sc, "APP_CONTROL", app)
    sc.do_open_project({"path": str(home / "Videos" / "cut.mlt"), "video_mode": "HD 720p 25 fps"})
    for n in ("a.mp4", "b.mp4", "c.mp4"):
        sc.do_add_clip({"file": n, "track": "V1", "start": "end"})
    return app, home


def v1(app):
    p = sc.Project.load(app.project)
    return [(c["type"], c["name"], c["start"], c["length"], c["in"], c["out"]) for c in p.items(p.find_track("V1"))]


def structure(path):
    """The transition tractor and the V1 entries, without ids: what Shotcut and the ops must agree on."""
    p = sc.Project.load(path)
    tr = p.find_track("V1")
    ids = p.by_id()
    out = []
    for e in tr.playlist.findall("entry"):
        prod = ids[e.get("producer")]
        row = [prod.tag, e.get("in"), e.get("out")]
        if prod.tag == "tractor":
            row.append(sc.props(prod))
            row.append([(ids[t.get("producer")].get("id") == t.get("producer"), sc.get_prop(ids[t.get("producer")],
                         "resource"), t.get("in"), t.get("out")) for t in prod.findall("track")])
            row.append([{k: v for k, v in sc.props(t).items()} for t in prod.findall("transition")])
        else:
            row.append(sc.get_prop(prod, "resource"))
        out.append(row)
    return out, p.length()


def test_the_ops_write_the_dissolve_shotcut_writes(tmp_path, monkeypatch):
    path = str(tmp_path / "t.mlt")
    shutil.copy(os.path.join(FIX, "ours_two_clips.mlt"), path)
    app = FakeApp(path)
    monkeypatch.setattr(sc, "APP_CONTROL", app)
    r = sc.do_trim_clip({"track": "V1", "clip": "B_kitchen.mp4", "dissolve_s": 0.4})
    assert r["summary"] == "Added a 0.4 s dissolve before B_kitchen.mp4 on V1." and app.reopened == [path]
    ours, n_ours = structure(path)
    theirs, n_theirs = structure(os.path.join(FIX, "shotcut_saved_dissolve.mlt"))
    assert n_ours == n_theirs == 390
    # Shotcut's mix transition gains nothing more on save; property order aside, the two files agree entry by entry
    assert [r[:3] for r in ours] == [r[:3] for r in theirs]
    t_ours, t_theirs = ours[1], theirs[1]
    assert t_ours[3] == t_theirs[3] == {"shotcut:transition": "lumaMix"}
    assert t_ours[4] == t_theirs[4]
    assert t_ours[5] == t_theirs[5]


def test_shotcut_saved_dissolve_reads_as_a_dissolve(tmp_path, monkeypatch):
    path = str(tmp_path / "t.mlt")
    shutil.copy(os.path.join(FIX, "shotcut_saved_dissolve.mlt"), path)
    s = sc.Project.load(path).summary()
    rows = [c for c in s["tracks"][0]["clips"]]
    assert [c["type"] for c in rows] == ["clip", "transition", "clip"]
    t = rows[1]
    assert (t["name"], t["transition"], t["frames"], t["seconds"], t["from"], t["to"], t["file"]) == (
        "Dissolve", "dissolve", 10, 0.4, "A_intro.mp4", "B_kitchen.mp4", "")
    # taken out with the tool on Shotcut's own file: both clips get their frames back
    app = FakeApp(path)
    monkeypatch.setattr(sc, "APP_CONTROL", app)
    r = sc.do_trim_clip({"track": "V1", "clip": "B_kitchen.mp4", "dissolve_s": 0})
    assert r["summary"] == "Took out the dissolve before B_kitchen.mp4 on V1."
    p = sc.Project.load(path)
    assert [(c["type"], c["in"], c["out"]) for c in p.items(p.find_track("V1"))] == [
        ("clip", 0, 199), ("clip", 0, 199)]
    assert not [el for el in p.root.findall("tractor") if sc.get_prop(el, "shotcut:transition")]


def test_make_change_and_take_out(env):
    app, _ = env
    sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "dissolve_s": 1})
    assert v1(app) == [("clip", "a.mp4", 0, 175, 0, 174), ("transition", "Dissolve", 175, 25, 0, 24),
                       ("clip", "b.mp4", 200, 175, 25, 199), ("clip", "c.mp4", 375, 125, 0, 124)]
    r = sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "dissolve_s": 0.6})
    assert r["summary"] == "Changed the dissolve before b.mp4 on V1 to 0.6 s." and r["_detail"]["was_frames"] == 25
    assert v1(app)[1] == ("transition", "Dissolve", 185, 15, 0, 14)
    sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "dissolve_s": 0})
    assert v1(app) == [("clip", "a.mp4", 0, 200, 0, 199), ("clip", "b.mp4", 200, 200, 0, 199),
                       ("clip", "c.mp4", 400, 125, 0, 124)]
    with pytest.raises(Exception) as e:
        sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "dissolve_s": 0})
    assert e.value.code == "not_found"


def test_remove_a_dissolve_or_a_clip_with_its_dissolves(env):
    app, _ = env
    sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "dissolve_s": 1})
    sc.do_trim_clip({"track": "V1", "clip": "c.mp4", "dissolve_s": 1})
    assert [x[0] for x in v1(app)] == ["clip", "transition", "clip", "transition", "clip"]
    r = sc.do_remove_clip({"track": "V1", "clip": "00:00:07.500"})     # a time inside the first dissolve
    assert r["summary"].startswith("Removed the dissolve from V1")
    assert [x[:2] for x in v1(app)] == [("clip", "a.mp4"), ("clip", "b.mp4"), ("transition", "Dissolve"),
                                        ("clip", "c.mp4")]
    sc.do_remove_clip({"track": "V1", "clip": "b.mp4"})                 # takes the second dissolve with it
    assert v1(app) == [("clip", "a.mp4", 0, 200, 0, 199), ("clip", "c.mp4", 200, 125, 0, 124)]
    p = sc.Project.load(app.project)
    assert not [el for el in p.root.findall("tractor") if sc.get_prop(el, "shotcut:transition")]


def test_edits_keep_the_dissolve_joined(env):
    app, _ = env
    sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "dissolve_s": 1})
    # a split of the clip before gives the half next to the dissolve its own producer: the dissolve follows it
    sc.do_split_clip({"track": "V1", "at": "00:00:03.000"})
    p = sc.Project.load(app.project)
    segs = p.items(p.find_track("V1"))
    t = [s for s in segs if s["type"] == "transition"][0]
    a = segs[segs.index(t) - 1]
    tracks = t["producer"].findall("track")
    assert tracks[0].get("producer") == a["producer"].get("id")
    assert (p.frames(tracks[0].get("in")), p.frames(tracks[0].get("out"))) == (175, 199)
    # a ripple trim of b's start moves the dissolve's source frames with it
    sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "new_start": "00:00:08.000", "ripple": True})
    p = sc.Project.load(app.project)
    segs = p.items(p.find_track("V1"))
    t = [s for s in segs if s["type"] == "transition"][0]
    b = segs[segs.index(t) + 1]
    tr1 = t["producer"].findall("track")[1]
    assert (p.frames(tr1.get("in")), p.frames(tr1.get("out"))) == (b["in"] - 25, b["in"] - 1)


def test_refusals(env):
    app, _ = env
    before = open(app.project).read()
    with pytest.raises(Exception) as e:                               # nothing before the first clip
        sc.do_trim_clip({"track": "V1", "clip": "a.mp4", "dissolve_s": 1})
    assert e.value.code == "app_error" and "does not follow another clip" in e.value.message
    with pytest.raises(Exception) as e:                               # longer than a clip
        sc.do_trim_clip({"track": "V1", "clip": "c.mp4", "dissolve_s": 6})
    assert e.value.code == "bad_argument"
    with pytest.raises(Exception) as e:
        sc.do_trim_clip({"track": "V1", "clip": "c.mp4", "dissolve_s": "soon"})
    assert e.value.code == "bad_argument"
    assert open(app.project).read() == before
    sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "dissolve_s": 1})
    with pytest.raises(Exception) as e:                               # a time inside the dissolve is not a clip
        sc.do_split_clip({"track": "V1", "at": "00:00:07.500"})
    assert "transition" in e.value.message
    with pytest.raises(Exception) as e:                               # an edge in the dissolve, without ripple
        sc.do_trim_clip({"track": "V1", "clip": "b.mp4", "new_start": "00:00:09.000"})
    assert e.value.code == "app_error" and "dissolve" in e.value.message
    with pytest.raises(Exception) as e:
        sc.do_set_filter({"track": "V1", "clip": "00:00:07.500", "filter": "Mute"})
    assert "transition" in e.value.message


def test_trim_dissolve_is_in_the_tool_and_the_op():
    import json
    from computeruseworld.vm.app_ops import core
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tools = json.load(open(os.path.join(here, "tools", "apps", "shotcut", "agent", "tools.json")))["tools"]
    trim = [t for t in tools if t["name"] == "shotcut_trim_clip"][0]
    assert "dissolve_s" in trim["parameters"]["properties"] and len(tools) == 10  # 8 + shotcut_properties and shotcut_play
    ops = {r["name"]: r for r in core.op_table()}
    assert "dissolve_s" in ops["shotcut.trim_clip"]["optional"]
