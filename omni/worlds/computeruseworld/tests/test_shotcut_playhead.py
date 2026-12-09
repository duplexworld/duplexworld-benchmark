# offline tests of the shotcut playhead (seek, kept across an edit), the project-folder file lookup and terse errors
"""Loop 2 findings, tested offline with a fake Shotcut that has a playhead: shotcut_seek moves it, an edit keeps it
(clamped to the new length), a bare file name is read from the project's folder only, and errors never list the
rest of the timeline."""
import os

import pytest

from computeruseworld.vm.app_ops import core, shotcut as sc

MEDIA = {"a.mp4": 8.0, "b.mp4": 8.0}


class PlayheadApp(object):
    def __init__(self, can_seek=True):
        self.project = None
        self.reopened = []
        self.pos = 0
        self.can_seek = can_seek
        self.seeks = []
        self.tab = "already"              # the player's tab in front: "already" (Project) or "source"

    def state(self):
        return {"running": True, "project": self.project, "modified": False, "title": "x - Shotcut", "windows": 1}

    def reopen(self, path):
        self.reopened.append(path)
        self.project = path
        self.pos = 0                      # Shotcut puts the playhead at the start when it reopens a project
        self.tab = "already"              # and shows its Project tab
        return self.state()

    def dialogs(self):
        return []

    def player_tab(self):
        return self.tab

    def player_position(self):
        return self.pos if self.can_seek else None

    def seek(self, frame):
        self.seeks.append(frame)
        if not self.can_seek:
            return False
        self.pos = frame
        return True


def fake_probe(path):
    return {"kind": "video", "duration_s": MEDIA[os.path.basename(path)], "has_video": True, "has_audio": True,
            "audio_index": 1, "video_index": 0}


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    proj = home / "Videos" / "promo"
    (proj / "footage").mkdir(parents=True)
    for n in MEDIA:
        (proj / "footage" / n).write_bytes(b"x" * 64)
    (home / "Videos" / "a.mp4").write_bytes(b"x" * 64)
    monkeypatch.setattr(sc, "HOME", str(home))
    monkeypatch.setattr(sc, "probe_media", fake_probe)
    app = PlayheadApp()
    monkeypatch.setattr(sc, "APP_CONTROL", app)
    sc.do_open_project({"path": str(proj / "promo.mlt"), "video_mode": "HD 720p 25 fps"})
    return app, home, proj


def test_seek_moves_the_playhead_and_changes_nothing(env):
    app, _, proj = env
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    before = open(app.project).read()
    r = sc.do_seek({"time": "00:00:06.000"})
    assert r["summary"] == "Moved the playhead to 00:00:06.000." and app.pos == 150
    assert open(app.project).read() == before
    with pytest.raises(Exception) as e:
        sc.do_seek({"time": "00:00:09.000"})
    assert e.value.code == "bad_argument" and "00:00:08.000" in e.value.message


def test_seek_without_the_accessibility_bus_is_unavailable(env, monkeypatch):
    app, _, _ = env
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    app.can_seek = False
    with pytest.raises(Exception) as e:
        sc.do_seek({"time": "2"})
    assert e.value.code == "unavailable"


def test_an_edit_keeps_the_playhead_clamped_to_the_new_length(env):
    app, _, _ = env
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    sc.do_add_clip({"file": "footage/b.mp4", "track": "V1", "start": "end"})
    sc.do_seek({"time": "00:00:12.000"})
    sc.do_split_clip({"track": "V1", "at": "00:00:04.000"})
    assert app.pos == 300                      # back where it was after the reopen
    sc.do_remove_clip({"track": "V1", "clip": "b.mp4"})
    assert app.pos == 199                      # the timeline is 8 s now: the last frame
    app.can_seek = False                       # no bus: the edit still lands
    sc.do_remove_clip({"track": "V1", "clip": "00:00:01.000"})


def test_a_bare_name_is_read_from_the_project_folder_only(env):
    app, home, proj = env
    with pytest.raises(Exception) as e:
        sc.do_add_clip({"file": "a.mp4", "track": "V1", "start": "0"})   # only in ~/Videos, not the project folder
    assert e.value.code == "not_found" and "full path" in e.value.message
    r = sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    assert r["_detail"]["path"] == str(proj / "footage" / "a.mp4")
    r = sc.do_add_clip({"file": str(home / "Videos" / "a.mp4"), "track": "V1", "start": "end"})
    assert r["_detail"]["path"] == str(home / "Videos" / "a.mp4")


def test_errors_name_only_what_was_asked(env):
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    with pytest.raises(Exception) as e:
        sc.do_trim_clip({"track": "V7", "clip": "a.mp4", "new_end": "2"})
    assert e.value.message == "there is no track V7 on the timeline"
    with pytest.raises(Exception) as e:
        sc.do_trim_clip({"track": "V1", "clip": "nope.mp4", "new_end": "2"})
    assert e.value.message == "no clip named nope.mp4 on V1"


def test_seek_is_an_agent_op_and_move_is_internal():
    ops = {r["name"]: r for r in core.op_table()}
    assert not ops["shotcut.seek"]["internal"] and ops["shotcut.seek"]["args"] == ["time"]
    assert ops["shotcut.move_clip"]["internal"]


def test_seek_with_the_source_tab_in_front_reopens_the_project_first(env):
    """finding B07-3: with the Source tab in front the position box moves the source clip. Probed on
 26.9.27: pressing the Project tab leaves the box with the source's range, so the project is opened again."""
    app, _, _ = env
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    sc.do_add_clip({"file": "footage/b.mp4", "track": "V1", "start": "end"})
    n = len(app.reopened)
    r = sc.do_seek({"time": "00:00:03.000"})
    assert len(app.reopened) == n and r["_detail"]["from_source_tab"] is False
    app.tab = "source"
    r = sc.do_seek({"time": "00:00:12.000"})
    assert len(app.reopened) == n + 1 and app.tab == "already" and app.pos == 300
    assert r["_detail"]["from_source_tab"] is True


def test_ambiguity_errors_do_not_count(env):
    """finding B07-4: "more than one", never a count of what is on the timeline."""
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "end"})
    with pytest.raises(Exception) as e:
        sc.do_trim_clip({"track": "V1", "clip": "a.mp4", "new_end": "2"})
    assert e.value.code == "ambiguous" and e.value.message.startswith("more than one clip on V1 is named a.mp4")
    assert "2 clips" not in e.value.message


class PlayApp(PlayheadApp):
    """The fake with a Play/Pause button: every press is recorded (the button shows no state, as in Shotcut)."""

    def __init__(self):
        super().__init__()
        self.presses = 0
        self.raised = 0

    def press_play(self):
        self.presses += 1
        return True

    def raise_window(self):
        self.raised += 1
        return True

    def playhead(self):
        return self.pos


def test_play_is_a_view_op_and_changes_nothing(env, monkeypatch, tmp_path):
    """2026-10-21: an editing task must involve playing the media, so shotcut.play is an agent tool. It raises the
 window, seeks (when given a time), presses Play/Pause, and writes no project change; pause presses only after a play."""
    app0, _, _ = env
    app = PlayApp()
    app.project = app0.project
    monkeypatch.setattr(sc, "APP_CONTROL", app)
    monkeypatch.setattr(sc, "PLAY_STATE", str(tmp_path / "play.json"))
    monkeypatch.setattr(sc, "PLAY_START_S", 0)
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    before = open(app.project).read()
    assert sc.do_play({"pause": True})["summary"] == "Nothing was playing." and app.presses == 0
    r = sc.do_play({"time": "00:00:02.000"})
    assert r["summary"].startswith("Started playing from 00:00:02.000") and app.pos == 50
    assert app.presses == 1 and app.raised == 1
    assert sc.do_play({"pause": True})["summary"].startswith("Paused the playback") and app.presses == 2
    assert sc.do_play({"pause": True})["summary"] == "Nothing was playing." and app.presses == 2
    sc.do_play({})                          # from the playhead: no seek, one press
    assert app.pos == 50 and app.presses == 3
    sc.do_play({"time": "4"})               # while playing: pause, seek, play again
    assert app.pos == 100 and app.presses == 5
    sc.do_seek({"time": "1"})               # a seek pauses the player: the next pause has nothing to do
    assert sc.do_play({"pause": True})["summary"] == "Nothing was playing." and app.presses == 5
    with pytest.raises(Exception) as e:
        sc.do_play({"time": "00:00:30.000"})
    assert e.value.code == "bad_argument"
    assert open(app.project).read() == before


def test_play_at_the_end_starts_over(env, monkeypatch, tmp_path):
    app0, _, _ = env
    app = PlayApp()
    app.project = app0.project
    monkeypatch.setattr(sc, "APP_CONTROL", app)
    monkeypatch.setattr(sc, "PLAY_STATE", str(tmp_path / "play.json"))
    monkeypatch.setattr(sc, "PLAY_START_S", 0)
    sc.do_add_clip({"file": "footage/a.mp4", "track": "V1", "start": "0"})
    app.pos = 199
    sc.do_play({})
    assert app.pos == 0 and app.presses == 1
