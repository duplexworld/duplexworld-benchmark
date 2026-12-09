# offline tests of the HandBrake window in loop 2: it is kept when it already shows the encode, and the size and quality are mirrored
"""the HandBrake window did not show the size or the quality, and it was reopened for every
call. Here the real HandBrakeGui runs with wmctrl and the process launch faked: a second encode with the same
source, preset, folder and settings keeps the window (only "Save As" changes); any change reopens it; the encode's
size and quality reach the mirror."""
import os

import pytest

from computeruseworld.vm.app_ops import handbrake as hb


class Box(object):
    """wmctrl and the ghb process, faked: launching ghb makes a HandBrake window appear."""

    def __init__(self):
        self.window = False
        self.launches = 0
        self.mirrors = []

    def sh(self, argv, timeout=10.0):
        if argv[:2] == ["wmctrl", "-l"] and self.window:
            return 0, "0x01 0 4242 0 0 1920 1080 ghb.Ghb host HandBrake\n", ""
        return 0, "", ""


@pytest.fixture
def box(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Videos").mkdir(parents=True)
    (home / "Videos" / "master.mp4").write_bytes(b"x")
    monkeypatch.setattr(hb, "HOME", str(home))
    monkeypatch.setattr(hb, "STATE_PATH", str(home / ".cuw" / "handbrake_state.json"))
    monkeypatch.setattr(hb, "GHB_PREFS", str(home / ".config" / "ghb" / "preferences.json"))
    b = Box()
    gui = hb.HandBrakeGui(sh=b.sh)

    def close():
        b.window = False

    def launch(argv, **kw):
        b.launches += 1
        b.window = True

    def mirror(dest, start=None, end=None, atspi=None, settings=None, name_only=False):
        b.mirrors.append({"name": os.path.basename(dest), "start": start, "end": end, "settings": settings,
                          "name_only": name_only})
        return {"mirrored": True}

    monkeypatch.setattr(gui, "close", close)
    monkeypatch.setattr(gui, "mirror", mirror)
    monkeypatch.setattr(hb.subprocess, "Popen", launch)
    monkeypatch.setattr(hb, "GUI", gui)
    return b, home


class Ctx(object):
    def __init__(self):
        self.n = 0

    def start_job(self, kind, argv, cwd=None, env=None, outputs=None):
        self.n += 1
        return "job-%d" % self.n


NAMES = ("Fast 720p30", "Fast 480p30")


def enc(home, dest, **kw):
    a = {"source": str(home / "Videos" / "master.mp4"), "destination": str(home / "Videos" / dest),
         "preset": "Fast 720p30"}
    a.update(kw)
    return hb.do_encode(a, ctx=Ctx(), names=NAMES)


def test_the_window_is_kept_when_it_already_shows_the_encode(box):
    b, home = box
    enc(home, "a.mp4", width=854, quality_rf=24)
    assert b.launches == 1 and b.mirrors[-1]["name_only"] is False
    assert b.mirrors[-1]["settings"] == {"width": 854, "height": None, "quality_rf": 24, "video_bitrate_kbps": None}
    enc(home, "b.mp4", width=854, quality_rf=24)          # same settings, another name: Save As only
    assert b.launches == 1 and b.mirrors[-1] == {"name": "b.mp4", "start": None, "end": None, "settings": {
        "width": 854, "height": None, "quality_rf": 24, "video_bitrate_kbps": None}, "name_only": True}
    enc(home, "c.mp4", width=640, quality_rf=24)          # a new size: reopened and mirrored in full
    assert b.launches == 2 and b.mirrors[-1]["name_only"] is False
    enc(home, "d.mp4", width=640, quality_rf=24, preset="Fast 480p30")
    assert b.launches == 3
    b.window = False                                      # someone closed it: reopened
    enc(home, "e.mp4", width=640, quality_rf=24, preset="Fast 480p30")
    assert b.launches == 4


def test_open_source_makes_the_next_encode_mirror_everything(box):
    b, home = box
    enc(home, "a.mp4", start="2", end="10")
    hb.do_open_source({"file": str(home / "Videos" / "master.mp4")})
    n = b.launches
    enc(home, "b.mp4", start="2", end="10")
    assert b.launches == n + 1 and b.mirrors[-1]["name_only"] is False and b.mirrors[-1]["start"] == 2.0


def test_crop_and_frame_rate_reach_the_command_line_and_the_window(box):
    """finding B07-2: crop and a constant frame rate, as the Dimensions and Video tabs show them."""
    b, home = box
    r = enc(home, "bars.mp4", crop="140 140 0 0", frame_rate="25")
    argv = r["_detail"]["argv"]
    assert argv[argv.index("--crop") + 1] == "140:140:0:0"
    assert argv[argv.index("--rate") + 1] == "25" and "--cfr" in argv
    assert b.mirrors[-1]["settings"]["crop"] == [140, 140, 0, 0] and b.mirrors[-1]["settings"]["frame_rate"] == "25"
    n = b.launches
    enc(home, "bars2.mp4", crop="140 140 0 0", frame_rate=25)            # the same settings: kept
    assert b.launches == n and b.mirrors[-1]["name_only"] is True
    enc(home, "bars3.mp4", crop="100 100 0 0", frame_rate=25)            # another crop: reopened
    assert b.launches == n + 1


@pytest.mark.parametrize("kw", [{"crop": "140 140"}, {"crop": "a b c d"}, {"crop": "-2 0 0 0"},
                                {"frame_rate": "26"}, {"frame_rate": "fast"}])
def test_crop_and_frame_rate_refusals(kw):
    with pytest.raises(Exception) as e:
        hb.encode_argv("/s", "/o", "Fast 720p30", **kw)
    assert e.value.code == "bad_argument"


def test_crop_rounds_to_even_and_rates_match_the_list():
    assert hb.parse_crop([141, 0, 3, 0]) == [140, 0, 2, 0]
    assert hb.parse_rate(29.97) == "29.97" and hb.parse_rate("23.976") == "23.976" and hb.parse_rate(None) is None
