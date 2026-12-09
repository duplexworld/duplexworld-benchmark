# offline tests of ShotcutApp (the running Shotcut as the ops see it): titles, elided paths, launch environment
"""ShotcutApp reads Shotcut's main window title through wmctrl and Shotcut's own log. These tests replace wmctrl with a
fake and write the log by hand. Shotcut 26.9 elides a long path at the left of its title (Qt::ElideLeft at a quarter
of the window's width, MainWindow::updateWindowTitle), so a window that is not maximized shows
"…e/user/Videos/cut/cut.mlt - 1280x720 25.00fps 2ch - Shotcut"; the path is completed from the log or the last
path the ops sent. No Shotcut, no display.
"""
import os

import pytest

from computeruseworld.vm.app_ops import shotcut as sc


def wm_line(title, wid="0x03a00007", wm_class="shotcut.Shotcut"):
    return "%s  0 4242   0 0 1920 1080 %s host %s" % (wid, wm_class, title)


class FakeSh(object):
    def __init__(self, titles):
        self.titles = list(titles)
        self.calls = []

    def __call__(self, argv, timeout=8.0):
        self.calls.append(list(argv))
        if argv[:2] == ["wmctrl", "-l"]:
            return 0, "\n".join(wm_line(t) for t in self.titles) + "\n", ""
        return 0, "", ""


@pytest.fixture
def paths(tmp_path, monkeypatch):
    log = tmp_path / "shotcut-log.txt"
    last = tmp_path / ".cuw" / "shotcut_last_project"
    monkeypatch.setattr(sc, "LOG_PATH", str(log))
    monkeypatch.setattr(sc, "LAST_PROJECT_PATH", str(last))
    return log, last


def test_full_title(paths):
    app = sc.ShotcutApp(sh=FakeSh(["/home/user/Videos/cut/cut.mlt - 1280x720 25.00fps 2ch - Shotcut"]))
    st = app.state()
    assert st["running"] and st["project"] == "/home/user/Videos/cut/cut.mlt" and not st["modified"]
    assert st["elided"] is False


def test_modified_and_a_path_with_a_spaced_hyphen(paths):
    app = sc.ShotcutApp(sh=FakeSh(["/home/user/Videos/Spring - promo/cut.mlt* - 1280x720 25.00fps 2ch - Shotcut"]))
    st = app.state()
    assert st["project"] == "/home/user/Videos/Spring - promo/cut.mlt" and st["modified"]


def test_untitled_and_automatic(paths):
    st = sc.ShotcutApp(sh=FakeSh(["Untitled - Automatic - Shotcut"])).state()
    assert st["running"] and st["project"] is None


def test_not_running(paths):
    st = sc.ShotcutApp(sh=FakeSh(["Terminal"])).state()
    assert not st["running"] and st["project"] is None


@pytest.mark.parametrize("ellipsis", ["…", "..."])
def test_elided_title_completed_from_the_log(paths, ellipsis):
    log, _ = paths
    log.write_text('[Info   ] <MainWindow::open> "/home/user/Videos/other/other.mlt"\n'
                   '[Info   ] <MainWindow::open> "/home/user/Videos/meet_the_team/meet_the_team.mlt"\n')
    title = "%se/user/Videos/meet_the_team/meet_the_team.mlt - 1280x720 25.00fps 2ch - Shotcut" % ellipsis
    st = sc.ShotcutApp(sh=FakeSh([title])).state()
    assert st["project"] == "/home/user/Videos/meet_the_team/meet_the_team.mlt" and st["elided"]


def test_elided_title_prefers_the_newest_open(paths):
    log, _ = paths
    log.write_text('[Info   ] <MainWindow::open> "/a/x/cut.mlt"\n[Info   ] <MainWindow::open> "/b/x/cut.mlt"\n')
    st = sc.ShotcutApp(sh=FakeSh(["…x/cut.mlt - 1280x720 25.00fps 2ch - Shotcut"])).state()
    assert st["project"] == "/b/x/cut.mlt"


def test_elided_title_completed_from_the_remembered_path(paths):
    _, last = paths
    app = sc.ShotcutApp(sh=FakeSh(["…Videos/promo/promo.mlt* - 1280x720 25.00fps 2ch - Shotcut"]))
    app.remember("/home/user/Videos/promo/promo.mlt")
    assert last.read_text() == "/home/user/Videos/promo/promo.mlt"
    st = app.state()
    assert st["project"] == "/home/user/Videos/promo/promo.mlt" and st["modified"]


def test_elided_title_that_fits_nothing_is_no_project(paths):
    log, _ = paths
    log.write_text('[Info   ] <MainWindow::open> "/home/user/Videos/other.mlt"\n')
    st = sc.ShotcutApp(sh=FakeSh(["…Videos/promo/promo.mlt - 1280x720 25.00fps 2ch - Shotcut"])).state()
    assert st["running"] and st["project"] is None


def test_current_refuses_an_unknown_elided_project(paths, monkeypatch):
    monkeypatch.setattr(sc, "APP_CONTROL", sc.ShotcutApp(
        sh=FakeSh(["…Videos/promo/promo.mlt - 1280x720 25.00fps 2ch - Shotcut"])))
    with pytest.raises(Exception) as e:
        sc._current()
    assert e.value.code == "not_found"


def test_launch_env_dummy_audio_only_without_a_sound_server(tmp_path, monkeypatch):
    env = sc.launch_env({"XDG_RUNTIME_DIR": str(tmp_path)})
    assert env["SDL_AUDIODRIVER"] == "dummy" and env["DISPLAY"] == ":0"
    assert env["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"] == "1"
    (tmp_path / "pulse").mkdir()
    (tmp_path / "pulse" / "native").write_text("")
    assert "SDL_AUDIODRIVER" not in sc.launch_env({"XDG_RUNTIME_DIR": str(tmp_path)})
    assert "SDL_AUDIODRIVER" not in sc.launch_env({"PULSE_SERVER": "unix:/x", "XDG_RUNTIME_DIR": str(tmp_path / "n")})
    assert sc.launch_env({"SDL_AUDIODRIVER": "pulse", "XDG_RUNTIME_DIR": str(tmp_path / "n")})["SDL_AUDIODRIVER"] \
        == "pulse"


def test_launch_done_when_the_log_says_so(paths, tmp_path, monkeypatch):
    """A slow start: the window shows an elided title the ops cannot complete yet, but Shotcut logged the open."""
    log, last = paths
    bundle = tmp_path / "Shotcut.app"
    bundle.mkdir()
    (bundle / "shotcut").write_text("#!/bin/sh\n")
    monkeypatch.setattr(sc, "SHOTCUT_DIR", str(bundle))
    monkeypatch.setattr(sc, "SETTLE_S", 0.0)
    started = []

    class P(object):
        def __init__(self, argv, **kw):
            started.append((argv, kw["env"]))
            log.write_text('[Info   ] <MainWindow::open> "/home/user/Videos/cut.mlt"\n')

    monkeypatch.setattr(sc.subprocess, "Popen", P)
    fake = FakeSh(["Shotcut - Automatic - Shotcut"])
    st = sc.ShotcutApp(sh=fake).launch("/home/user/Videos/cut.mlt", timeout=3)
    assert st["running"] and started[0][0][1:] == ["--noupgrade", "/home/user/Videos/cut.mlt"]
    assert last.read_text() == "/home/user/Videos/cut.mlt"
    assert any(c[:2] == ["wmctrl", "-i"] and "add,maximized_vert,maximized_horz" in c for c in fake.calls)


def test_launch_times_out_without_shotcut(paths, tmp_path, monkeypatch):
    bundle = tmp_path / "Shotcut.app"
    bundle.mkdir()
    (bundle / "shotcut").write_text("#!/bin/sh\n")
    monkeypatch.setattr(sc, "SHOTCUT_DIR", str(bundle))
    monkeypatch.setattr(sc.subprocess, "Popen", lambda *a, **k: None)
    with pytest.raises(Exception) as e:
        sc.ShotcutApp(sh=FakeSh([])).launch("/home/user/Videos/cut.mlt", timeout=0.5)
    assert e.value.code == "timeout"


class Node(object):
    """A minimal accessibility node: role, name, children, an action, extents."""

    def __init__(self, role, name, children=(), ext=(0, 0, 10, 10), on_press=None):
        self.role, self.name, self.children, self.ext, self.on_press = role, name, list(children), ext, on_press
        for c in self.children:
            c.parent = self
        self.parent = None

    def getRoleName(self):
        return self.role

    @property
    def childCount(self):
        return len(self.children)

    def getChildAtIndex(self, i):
        return self.children[i]

    def queryAction(self):
        node = self

        class A(object):
            nActions = 1

            def getName(self, i):
                return "Press"

            def doAction(self, i):
                node.on_press()
        return A()

    def queryComponent(self):
        node = self

        class C(object):
            def getExtents(self, coords):
                class E(object):
                    x, y, width, height = node.ext
                return E()
        return C()


def test_show_panel_presses_the_toolbar_button(paths, tmp_path, monkeypatch):
    project = tmp_path / "cut.mlt"
    sc.Project.new(str(project), "HD 720p 25 fps").save(str(project))
    notes = Node("panel", "Notes", ext=(0, 0, 0, 0))

    def press():
        notes.ext = (0, 95, 523, 670)
    button = Node("push button", "Notes", on_press=press)
    app = Node("application", "Shotcut", [Node("frame", "x - Shotcut", [Node("tool bar", "Toolbar", [button]), notes])])

    class Atspi(object):
        DESKTOP_COORDS = 0

        class Registry(object):
            @staticmethod
            def getDesktop(i):
                return [app]
    monkeypatch.setattr(sc, "APP_CONTROL", sc.ShotcutApp(
        sh=FakeSh(["%s - 1280x720 25.00fps 2ch - Shotcut" % project])))
    monkeypatch.setattr(sc, "SETTLE_S", 0.0)
    r = sc.do_show_panel({"panel": "notes"}, atspi=Atspi)
    assert r["summary"] == "Showed the Notes panel." and r["_detail"]["shown"]
    with pytest.raises(Exception) as e:
        sc.do_show_panel({"panel": "Mixer"}, atspi=Atspi)
    assert e.value.code == "bad_argument"
