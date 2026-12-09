# offline tests of the handbrake backend: times, presets, the HandBrakeCLI command, open, encode, stop, locate
"""src/vm/app_ops/handbrake.py without a VM: the HandBrake window and the job runner are fakes."""
import os

import pytest

from computeruseworld.vm.app_ops import core, handbrake as hb

CLI_LIST = """[07:26:38] Compile-time hardening features are enabled
Cannot load libnvidia-encode.so.1
General/
    Very Fast 1080p30
        Small H.264 video (up to 1080p30) and AAC stereo audio, in
        an MP4 container.
    Fast 720p30
        H.264 video (up to 720p30) and AAC stereo audio, in an MP4
        container.
Web/
    Discord Small 2 Minutes 360p30
        H.264 video (up to 360p30) and AAC stereo audio, in an MP4
        container.
Hardware/
    H.265 NVENC 1080p
        H.265 video (up to 1080p) using NVIDIA NVENC.
"""


class FakeGui(object):
    def __init__(self):
        self.shown = []
        self.mirrored = []

    def show(self, source, preset=None, dest=None):
        self.shown.append((source, preset))
        return True

    def mirror(self, dest, start=None, end=None):
        self.mirrored.append((os.path.basename(dest), start, end))
        return {"mirrored": True, "save_as": os.path.basename(dest)}

    def preview_rect(self):
        return None

    def main_windows(self):
        return [{"id": "0x1", "pid": 42, "rect": [10, 20, 995, 740], "wm_class": "ghb.Ghb", "title": "HandBrake"}]


class FakeDispatcher(object):
    def __init__(self):
        self.states = {}
        self.cancelled = []

    def job(self, jid):
        return {"id": jid, "state": self.states.get(jid, "lost")}

    def cancel_job(self, jid):
        self.cancelled.append(jid)
        self.states[jid] = "cancelled"
        return self.job(jid)


class FakeCtx(object):
    def __init__(self):
        self.dispatcher = FakeDispatcher()
        self.started = []

    def start_job(self, kind, argv, cwd=None, env=None, outputs=None):
        jid = "handbrake-encode-%010d" % len(self.started)
        self.started.append({"kind": kind, "argv": argv, "outputs": outputs})
        self.dispatcher.states[jid] = "running"
        return jid


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Videos").mkdir(parents=True)
    (home / "Videos" / "master.mp4").write_bytes(b"x")
    (home / "Videos" / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
    monkeypatch.setattr(hb, "HOME", str(home))
    monkeypatch.setattr(hb, "STATE_PATH", str(home / ".cuw" / "handbrake_state.json"))
    gui = FakeGui()
    monkeypatch.setattr(hb, "GUI", gui)
    return gui, home


@pytest.mark.parametrize("text,secs", [("12.5", 12.5), ("00:01:05", 65), ("01:05.5", 65.5), (30, 30),
                                       ("00:00:01:15", 1.5)])
def test_parse_seconds(text, secs):
    assert float(hb.parse_seconds(text, "t")) == secs


def test_preset_list_parsing_and_names():
    hb._PRESET_CACHE.clear()
    got = hb.preset_names(sh=lambda argv, timeout=0: (0, "", CLI_LIST))
    hb._PRESET_CACHE.clear()
    assert got == ("Very Fast 1080p30", "Fast 720p30", "Discord Small 2 Minutes 360p30", "H.265 NVENC 1080p")
    assert hb.canonical_preset("official > web > discord small 2 minutes 360p30", got) == \
        "Discord Small 2 Minutes 360p30"
    with pytest.raises(Exception) as e:
        hb.canonical_preset("H.265 NVENC 1080p", got)
    assert e.value.code == "app_error"
    with pytest.raises(Exception) as e:
        hb.canonical_preset("Fast 720", got)
    assert e.value.code == "not_found" and "Fast 720p30" in e.value.message
    # when HandBrakeCLI cannot run, the 1.5.1 list stands in
    assert hb.preset_names(sh=lambda argv, timeout=0: (127, "", "")) == hb.PRESETS_151
    hb._PRESET_CACHE.clear()


def test_encode_argv():
    argv = hb.encode_argv("/s.mp4", "/o.mp4", "Fast 720p30", start="00:00:12.5", end="00:01:05", width=1279,
                          quality_rf=20, subtitle_file="/c.srt")
    assert argv[:6] == [hb.HB_CLI, "-i", "/s.mp4", "-o", "/o.mp4", "--preset"]
    s = " ".join(argv)
    assert "--start-at seconds:12.5" in s and "--stop-at seconds:52.5" in s and "--width 1278" in s
    assert "--quality 20" in s and "--srt-file /c.srt --srt-lang eng --srt-default" in s
    assert "--srt-burn" in hb.encode_argv("/s", "/o", "Fast 720p30", subtitle_file="/c.srt", burn_subtitles=True)
    for kw in ({"start": "10", "end": "5"}, {"quality_rf": 20, "video_bitrate_kbps": 900}, {"burn_subtitles": True},
               {"width": 4}, {"quality_rf": 80}):
        with pytest.raises(Exception) as e:
            hb.encode_argv("/s", "/o", "Fast 720p30", **kw)
        assert e.value.code == "bad_argument"


def test_open_source_then_encode_then_stop(env):
    gui, home = env
    r = hb.do_open_source({"file": "master.mp4"})
    assert r["summary"] == "Opened master.mp4 as the source in HandBrake."
    assert gui.shown == [(str(home / "Videos" / "master.mp4"), None)]
    (home / "Videos" / "web.mp4").write_bytes(b"old")
    ctx = FakeCtx()
    names = ("Fast 720p30", "Discord Small 2 Minutes 360p30")
    r = hb.do_encode({"destination": "/".join([str(home), "Videos", "web"]), "preset": "fast 720p30",
                      "end": "00:00:10", "subtitle_file": "captions.srt"}, ctx=ctx, names=names)
    assert r["file"] == "web.mp4" and r["id"].startswith("handbrake-encode-") and r["state"] == "running"
    assert r["_detail"]["poll"] == {"op": "core.job", "args": {"id": r["id"]}}
    job = ctx.started[0]
    assert job["argv"][:2] == ["flock", hb.QUEUE_LOCK] and job["outputs"] == [str(home / "Videos" / "web.mp4")]
    assert "--stop-at" in job["argv"] and "Fast 720p30" in job["argv"]
    assert not (home / "Videos" / "web.mp4").exists()  # the old output was replaced
    assert gui.shown[-1] == (str(home / "Videos" / "master.mp4"), "Fast 720p30")
    snap = hb.do_snapshot({})
    assert snap["preset"] == "Fast 720p30" and len(snap["jobs"]) == 1
    # a partly written file is deleted by stop
    (home / "Videos" / "web.mp4").write_bytes(b"partial")
    r = hb.do_stop_encode({}, ctx=ctx, complete=lambda path: False)
    assert r["summary"] == "Stopped encoding; the unfinished file was deleted."
    assert not (home / "Videos" / "web.mp4").exists()
    assert ctx.dispatcher.cancelled == [r_id for r_id in ctx.dispatcher.states]
    with pytest.raises(Exception) as e:
        hb.do_stop_encode({}, ctx=ctx)
    assert e.value.code == "not_found"


def test_encode_refusals(env):
    gui, home = env
    ctx = FakeCtx()
    names = ("Fast 720p30",)
    with pytest.raises(Exception) as e:
        hb.do_encode({"destination": "a.mp4", "preset": "Fast 720p30"}, ctx=ctx, names=names)
    assert e.value.code == "not_found"  # no source open yet
    hb.do_open_source({"file": str(home / "Videos" / "master.mp4")})
    for args, code in (({"destination": "a.avi", "preset": "Fast 720p30"}, "bad_argument"),
                       ({"destination": str(home / "Videos" / "master.mp4"), "preset": "Fast 720p30"},
                        "bad_argument"),
                       ({"destination": "/nowhere/a.mp4", "preset": "Fast 720p30"}, "not_found"),
                       ({"destination": "a.mp4", "preset": "Ultra 8K"}, "not_found")):
        with pytest.raises(Exception) as e:
            hb.do_encode(args, ctx=ctx, names=names)
        assert e.value.code == code, args
    assert ctx.started == []
    with pytest.raises(Exception) as e:
        hb.do_open_source({"file": str(home / "Videos" / "captions.srt")})
    assert e.value.code == "bad_argument"


def test_locate_window_and_preview(env):
    gui, _ = env
    r = hb.do_locate({"anchor": {"window": True}})
    assert r["rect"] == [10, 20, 1005, 760]
    r = hb.do_locate({"anchor": {"preview": [0.5, 0.5]}})
    cx, cy = (r["rect"][0] + r["rect"][2]) / 2.0, (r["rect"][1] + r["rect"][3]) / 2.0
    assert 10 + 373 < cx < 10 + 963 and 20 + 268 < cy < 20 + 599


def test_registered():
    ops = {r["name"]: r for r in core.op_table()}
    assert ops["handbrake.encode"]["long_running"]
    assert ops["handbrake.start_queue"]["long_running"] and not ops["handbrake.add_to_queue"]["long_running"]
    assert {"handbrake.open_source", "handbrake.encode", "handbrake.add_to_queue", "handbrake.start_queue",
            "handbrake.stop_encode", "handbrake.locate", "handbrake.snapshot", "handbrake.presets"} <= set(ops)
    assert "handbrake" not in core.DEFAULT.missing_required()


def test_queue_add_start_and_stop_keeps_finished_files(env):
    """Add To Queue waits; Start Queue runs every waiting encode in order as one job; Stop deletes only the
 unfinished outputs."""
    gui, home = env
    names = ("Fast 1080p30", "Fast 720p30", "Gmail Small 10 Minutes 288p30")
    hb.do_open_source({"file": "master.mp4"})
    ctx = FakeCtx()
    with pytest.raises(Exception) as e:
        hb.do_start_queue({}, ctx=ctx)
    assert e.value.code == "not_found"
    r = hb.do_add_to_queue({"destination": "web_720.mp4", "preset": "Fast 720p30"}, names=names)
    assert r["waiting"] == 1 and "not started" in r["summary"] and ctx.started == []
    hb.do_add_to_queue({"destination": "mail.mp4", "preset": "Gmail Small 10 Minutes 288p30", "end": "60"},
                       names=names)
    with pytest.raises(Exception) as e:
        hb.do_add_to_queue({"destination": "mail.mp4", "preset": "Fast 720p30"}, names=names)
    assert e.value.code == "bad_argument"
    snap = hb.do_snapshot({})
    assert [q["preset"] for q in snap["queue"]] == ["Fast 720p30", "Gmail Small 10 Minutes 288p30"]
    r = hb.do_start_queue({}, ctx=ctx)
    assert r["summary"] == "Started the queue: 2 encodes, one at a time." and r["state"] == "running"
    job = ctx.started[0]
    assert job["argv"][:2] == ["/bin/sh", "-c"] and len(job["outputs"]) == 2
    script = job["argv"][2]
    assert script.index("web_720.mp4") < script.index("mail.mp4") and script.count("flock") == 2
    assert script.splitlines()[-1] == "exit $rc" and "|| rc=1" in script
    assert hb.do_snapshot({})["queue"] == []
    # one output finished, one cut short: Stop keeps the first and deletes the second
    (home / "Videos" / "web_720.mp4").write_bytes(b"finished")
    (home / "Videos" / "mail.mp4").write_bytes(b"partial")
    r = hb.do_stop_encode({}, ctx=ctx, complete=lambda path: path.endswith("web_720.mp4"))
    assert (home / "Videos" / "web_720.mp4").exists() and not (home / "Videos" / "mail.mp4").exists()
    assert r["summary"] == "Stopped encoding; the unfinished file was deleted."


def test_queue_script_runs_in_a_shell(tmp_path):
    """The queue script itself, with stand-in commands: it goes on after a failure and exits 1."""
    import subprocess
    items = [{"dest": str(tmp_path / "a.mp4"), "argv": ["sh", "-c", "echo a > %s" % (tmp_path / "a.mp4")]},
             {"dest": str(tmp_path / "b.mp4"), "argv": ["false"]},
             {"dest": str(tmp_path / "c.mp4"), "argv": ["sh", "-c", "echo c > %s" % (tmp_path / "c.mp4")]}]
    script = hb.queue_script(items, lock=str(tmp_path / "lock"))
    rc = subprocess.run(["/bin/sh", "-c", script]).returncode
    assert rc == 1 and (tmp_path / "a.mp4").exists() and (tmp_path / "c.mp4").exists()


# ============================================================================================== the window mirror
def test_ghb_prefs_set_the_folder_and_mp4_and_keep_the_rest(tmp_path):
    import json
    path = tmp_path / "ghb" / "preferences.json"
    assert hb.set_ghb_prefs("/home/user/Videos/ad", path=str(path))
    assert json.loads(path.read_text()) == {"Preferences": {"UseM4v": False, "preview_count": 30, "destination_dir": "/home/user/Videos/ad"}}
    path.write_text(json.dumps({"Preferences": {"UseM4v": True, "auto_name": True, "destination_dir": "/x"}}))
    hb.set_ghb_prefs(None, path=str(path))
    assert json.loads(path.read_text())["Preferences"] == {"UseM4v": False, "preview_count": 30, "auto_name": True, "destination_dir": "/x"}


class N(object):
    """An accessibility node with the interfaces the mirror uses."""
    OFF = -2147483648

    def __init__(self, role, name="", children=(), ext=(10, 10, 100, 30), text=None, value=None, image=None):
        self.role, self.name, self.children, self.ext = role, name, list(children), ext
        self.text, self.value, self.image, self.selected = text, value, image, None
        self.parent = None
        for c in self.children:
            c.parent = self

    def getRoleName(self):
        return self.role

    @property
    def childCount(self):
        return len(self.children)

    def getChildAtIndex(self, i):
        return self.children[i]

    def queryComponent(self):
        node = self

        class C(object):
            def getExtents(self, coords):
                class E(object):
                    x, y, width, height = node.ext
                return E()
        return C()

    def queryText(self):
        node = self

        class T(object):
            def getText(self, a, b):
                return node.text
        return T()

    def queryEditableText(self):
        node = self

        class T(object):
            def setTextContents(self, t):
                node.text = t
                return True
        return T()

    def querySelection(self):
        node = self

        class S(object):
            def selectChild(self, i):
                node.selected = node.children[0].children[i].name
                node.name = "<small>%s</small>" % node.selected
                return True
        return S()

    def queryValue(self):
        return self.value

    def queryImage(self):
        node = self

        class I(object):
            def getImagePosition(self, coords):
                return node.image[:2]

            def getImageSize(self):
                return node.image[2:]
        return I()


class V(object):
    def __init__(self, cur, mx):
        self.currentValue, self.maximumValue, self.minimumValue = cur, mx, 0.0


def ghb_tree():
    start, end = V(0.0, 61.0), V(31.0, 62.0)
    rng = N("combo box", "<small>Chapters:</small>", [N("menu", "", [N("menu item", "Chapters:"),
                                                                     N("menu item", "Seconds:"),
                                                                     N("menu item", "Frames:")])])
    row = N("filler", "", [N("label", "Range:"), rng, N("spin button", "", value=start), N("label", "-"),
                           N("spin button", "", value=end)])
    save = N("text", "", text="master.m4v")
    bottom = N("panel", "", [N("label", "To:"), save, N("label", "Save As:")])
    scanning = N("label", "Scanning ...", ext=(N.OFF, N.OFF, 320, 34))
    preview = N("icon", "", ext=(467, 361, 623, 384), image=(467, 361, 591, 332))   # GTK: the widget origin
    app = N("application", "ghb", [N("frame", "HandBrake", [row, scanning, bottom, preview])])

    class Atspi(object):
        DESKTOP_COORDS = 0

        class Registry(object):
            @staticmethod
            def getDesktop(i):
                return [app]
    return Atspi, rng, start, end, save


def test_mirror_window_sets_range_and_save_as(monkeypatch):
    Atspi, rng, start, end, save = ghb_tree()
    out = hb.mirror_window("/home/user/Videos/web copy.mp4", 2.0, 10.5, atspi=Atspi, settle_s=0)
    assert out == {"mirrored": True, "range": [2.0, 10.5], "save_as": "web copy.mp4"}
    assert rng.selected == "Seconds:" and save.text == "web copy.mp4"
    Atspi, rng, start, end, save = ghb_tree()
    out = hb.mirror_window("/home/user/Videos/whole.mp4", atspi=Atspi, settle_s=0)
    assert "range" not in out and rng.selected is None and save.text == "whole.mp4"
    assert hb.preview_rect(atspi=Atspi) == [483, 387, 1074, 719]


def test_mirror_never_fails_an_encode(env, monkeypatch):
    monkeypatch.setattr(hb, "MIRROR_WAIT_S", 0.3)

    class Empty(object):
        DESKTOP_COORDS = 0

        class Registry(object):
            @staticmethod
            def getDesktop(i):
                return []
    r = hb.HandBrakeGui(sh=lambda argv, timeout=10.0: (0, "", "")).mirror("/x/y.mp4", atspi=Empty)
    assert r["mirrored"] is False


def test_encode_mirrors_its_name_and_seconds(env, monkeypatch):
    gui, home = env
    monkeypatch.setattr(hb, "_PRESET_CACHE", {"names": hb.PRESETS_151})
    hb.do_open_source({"file": "master.mp4"})
    ctx = FakeCtx()
    r = hb.do_encode({"destination": "web.mp4", "preset": "Fast 720p30", "start": "00:00:02", "end": "8.5"}, ctx=ctx)
    assert gui.mirrored[-1] == ("web.mp4", 2.0, 8.5) and r["_detail"]["window"]["mirrored"]
    hb.do_add_to_queue({"destination": "mail.mp4", "preset": "Fast 480p30"})
    assert gui.mirrored[-1] == ("mail.mp4", None, None)


def test_preview_checks_its_arguments_before_touching_the_window():
    """handbrake_preview: the position is a percent; a bad one or no source is refused with nothing opened."""
    from computeruseworld.vm.app_ops import handbrake as hb

    class NoWindow(object):
        def show(self, *a, **k):
            raise AssertionError("the window must not be opened for a bad call")

    for bad in ({"position": 120, "file": "/tmp/x.mp4"}, {"position": "middle", "file": "/tmp/x.mp4"}, {"file": "/tmp/x.mp4"}):
        with pytest.raises(Exception) as e:
            hb.do_preview(bad, gui=NoWindow())
        assert getattr(e.value, "code", "") in ("bad_argument", "not_found")
    assert hb.PREVIEW_COUNT == 30


def test_play_checks_its_arguments_and_presses_the_preview_play_button(monkeypatch):
    """handbrake_play: seconds is 1 to 30; stop only presses Play while ghb has a sound stream; a play
 puts the Duration box to the seconds (10 by default), ends a running playback first, then presses Play once."""
    from computeruseworld.vm.app_ops import handbrake as hb

    class Node(object):
        def __init__(self, role, name="", desc=""):
            self.role, self.name, self.description, self.kids, self.pressed, self.value = role, name, desc, [], 0, None

        def getRoleName(self):
            return self.role

        @property
        def childCount(self):
            return len(self.kids)

        def getChildAtIndex(self, i):
            return self.kids[i]

        def queryAction(self):
            node = self

            class A(object):
                nActions = 1

                def getName(self, i):
                    return "click"

                def doAction(self, i):
                    node.pressed += 1
            return A()

        def queryValue(self):
            node = self

            class V(object):
                minimumValue, maximumValue = 1.0, 60.0

                @property
                def currentValue(self):
                    return node.value

                @currentValue.setter
                def currentValue(self, v):
                    node.value = v
            return V()

    frame, play, spin = Node("frame", "HandBrake Preview"), Node("push button", "", "Encode and play a short sequence"), Node("spin button")
    frame.kids = [play, spin]
    monkeypatch.setattr(hb, "_preview_frame", lambda atspi: frame)
    monkeypatch.setattr(hb, "PLAY_START_S", 0)
    state = {"playing": False}
    monkeypatch.setattr(hb, "_playing", lambda: state["playing"])

    class Gui(object):
        def windows(self):
            return []
    assert hb.do_play({"stop": True}, gui=Gui(), atspi=object())["summary"] == "Nothing was playing." and play.pressed == 0
    state["playing"] = True
    assert hb.do_play({"stop": "true"}, gui=Gui(), atspi=object())["summary"] == "Stopped the playback." and play.pressed == 1
    state["playing"] = False
    with pytest.raises(Exception) as e:
        hb.do_play({"seconds": 99}, gui=Gui(), atspi=object())
    assert e.value.code == "bad_argument" and play.pressed == 1
    r = hb.do_play({}, gui=Gui(), atspi=object())
    assert r["summary"].startswith("Started playing the Preview") and play.pressed == 2 and spin.value == 10.0
    hb.do_play({"seconds": 6}, gui=Gui(), atspi=object())
    assert spin.value == 6.0 and play.pressed == 3
