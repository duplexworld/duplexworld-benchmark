# replay every solvable oracle of data/apps/coverage_shotcut.json through the shotcut op code and check its expect
"""coverage_shotcut.json says which Studio task ideas the Shotcut tools can do; this test makes that a measurement.

Every solvable idea's oracle runs through the real op bodies on real MLT files, with library media in a temporary
home, the Shotcut window faked (reopen requests recorded) and media lengths taken from library.json (no ffprobe).
Exports are prepared (melt's command line built and checked), not run. Then the saved project must show what the
idea's `expect` says: clip names in order per track, in points and start frames, filters per clip, the frame size.
"""
import json
import os
import shutil

import pytest

from computeruseworld.vm.app_ops import shotcut as sc

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COV = os.path.join(WORLD, "data", "apps", "coverage_shotcut.json")
LIB = os.path.join(WORLD, "data", "media", "library")

with open(COV) as f:
    COVERAGE = json.load(f)
with open(os.path.join(LIB, "library.json")) as f:
    LIBRARY = {it["id"]: it for it in json.load(f)["items"]}
SOLVABLE = [t for t in COVERAGE["tasks"] if t["status"] == "solvable"]
OUTSIDE = COVERAGE["outside"]["tasks"]
# loop 2: the Studio ideas plus the tasks drawn from Shotcut's own User Guide
ALL_SOLVABLE = SOLVABLE + [t for t in OUTSIDE if t["status"] == "solvable"]

OPS = {"shotcut_open_project": sc.do_open_project, "shotcut_add_clip": sc.do_add_clip,
       "shotcut_trim_clip": sc.do_trim_clip, "shotcut_split_clip": sc.do_split_clip,
       "shotcut_seek": None, "shotcut_remove_clip": sc.do_remove_clip,
       "shotcut_set_filter": sc.do_set_filter, "shotcut_export": sc.do_export}


class FakeApp(object):
    def __init__(self):
        self.project = None
        self.reopened = []

    def state(self):
        return {"running": True, "project": self.project, "modified": False, "title": "x - Shotcut", "windows": 1}

    def reopen(self, path):
        self.reopened.append(path)
        self.project = path
        return self.state()

    def dialogs(self):
        return []


def _library_item(media_id):
    if media_id in LIBRARY:
        return LIBRARY[media_id]
    return LIBRARY["logo_png_" + media_id]


def fake_probe(path):
    name = os.path.basename(path)
    it = [x for x in LIBRARY.values() if os.path.basename(x["file"]) == name][0]
    if it["kind"] in ("still", "logo"):
        return {"kind": "image", "duration_s": None, "has_video": True, "has_audio": False}
    if it["kind"] == "video":
        return {"kind": "video", "duration_s": it["frames"] / 25.0, "has_video": True, "has_audio": True,
                "video_index": 0, "audio_index": 1}
    return {"kind": "audio", "duration_s": it["seconds"], "has_video": False, "has_audio": True,
            "video_index": None, "audio_index": 0}


def test_coverage_file_is_consistent():
    tools = json.load(open(os.path.join(WORLD, "tools", "apps", "shotcut", "agent", "tools.json")))["tools"]
    names = set(t["name"] for t in tools)
    s = COVERAGE["summary"]
    assert s["ideas"] == len(COVERAGE["tasks"]) and s["solvable"] == len(SOLVABLE)
    for t in COVERAGE["tasks"]:
        assert t["status"] in COVERAGE["statuses"]
        if t["status"] == "solvable":
            assert t["oracle"] and all(c["tool"] in names for c in t["oracle"])
        else:
            assert t.get("missing") and not t.get("oracle")
    o = COVERAGE["outside"]
    assert o["summary"]["tasks"] == len(OUTSIDE) >= 15
    # loop 3: each solvable task says whether it is done as asked, and how if not
    for summ, tasks in ((s, COVERAGE["tasks"]), (o["summary"], OUTSIDE)):
        solv = [t for t in tasks if t["status"] == "solvable"]
        assert all(isinstance(t["as_asked"], bool) for t in solv)
        assert all(t.get("intent") for t in solv if not t["as_asked"])
        assert summ["yes_as_asked"] == sum(1 for t in solv if t["as_asked"])
        assert summ["yes_by_workaround"] == len(solv) - summ["yes_as_asked"]
    assert o["summary"]["solvable"] == sum(1 for t in OUTSIDE if t["status"] == "solvable")
    for t in OUTSIDE:
        assert t["source_url"].startswith("https://forum.shotcut.org/t/") and t["task"]
        if t["status"] == "solvable":
            assert t["oracle"] and all(c["tool"] in names for c in t["oracle"])
        else:
            assert t.get("missing") and not t.get("oracle")
    for t in ALL_SOLVABLE:      # B13: the files each solvable task reads and writes, absolute VM paths
        assert t["writes"] and all(x.startswith("/home/user/") for x in t["reads"] + t["writes"]), t["id"]
    text = json.dumps(COVERAGE)
    assert "\u2014" not in text and "\u2013" not in text and "-" * 2 not in text


@pytest.mark.parametrize("task", ALL_SOLVABLE, ids=[t["id"] for t in ALL_SOLVABLE])
def test_oracle_replays(task, tmp_path, monkeypatch):
    home = tmp_path / "home"
    videos = home / "Videos"
    videos.mkdir(parents=True)
    for mid in task["media"]:
        it = _library_item(mid)
        shutil.copy(os.path.join(LIB, it["file"]), str(videos / os.path.basename(it["file"])))
    monkeypatch.setattr(sc, "HOME", str(home))
    monkeypatch.setattr(sc, "probe_media", fake_probe)
    app = FakeApp()
    monkeypatch.setattr(sc, "APP_CONTROL", app)
    exports = []
    for c in task["oracle"]:
        args = {k: (v.replace("/home/user", str(home)) if isinstance(v, str) else v) for k, v in c["args"].items()}
        r = OPS[c["tool"]](args)
        if c["tool"] == "shotcut_export":
            exports.append(r["_detail"]["argv"])
    p = sc.Project.load(app.project)
    exp = task["expect"]

    def clips(track):
        return [it for it in p.items(p.find_track(track)) if it["type"] == "clip"]

    for key, want in exp.items():
        if key in ("V1", "V2", "A1", "A2"):
            assert [c["name"] for c in clips(key)] == want, key
        elif key.endswith("_in"):
            assert [c["in"] for c in clips(key[:-3])] == want, key
        elif key.endswith("_start"):
            assert [c["start"] for c in clips(key[:-6])] == want, key
        elif key == "filters":
            for where, names in want.items():
                if "@" in where:
                    track, k = where.split("@")
                    prod = clips(track)[int(k)]["producer"]
                else:
                    track, name = where.split("/", 1)
                    prod = [c for c in clips(track) if c["name"] == name][0]["producer"]
                assert [sc.filter_name(f) for f in p.clip_filters(prod)] == names, where
        elif key == "transitions":     # loop 3: [name, frames, clip before, clip after] per track, in order
            for track, rows in want.items():
                its = p.items(p.find_track(track))
                got = [[it["name"], it["length"], its[k - 1]["name"], its[k + 1]["name"]]
                       for k, it in enumerate(its) if it["type"] == "transition"]
                assert got == rows, (track, got)
        elif key == "size":
            assert [p.width, p.height] == want
        elif key == "export":
            assert exports and any(a for a in exports[-1] if a.endswith("/" + want)), exports
        else:
            raise AssertionError("unknown expect key %s" % key)
    # every edit reached the (fake) Shotcut window
    assert len(app.reopened) >= len([c for c in task["oracle"] if c["tool"] != "shotcut_export"])
