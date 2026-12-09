# offline tests of the vlc backend: times, status parsing, preferences, every tool op on a fake VLC, the seek bar finder
"""src/vm/app_ops/vlc.py without a VM: VLC's HTTP interface is a fake player that answers status.xml and
playlist.json as VLC 3.0.16 does and writes a vlcsnap file for a snapshot; vlcrc is a copy of the real file's lines."""
import json
import os
import re
import urllib.parse

import pytest

from computeruseworld.vm.app_ops import core
from computeruseworld.vm.app_ops import vlc as v

# lines of the VM's vlcrc (OSWorld's image), as VLC writes them
VLCRC = """\
# Display background cone or art (boolean)
#qt-bgcone=1

# Maximum Volume displayed (integer)
#qt-max-volume=125

# Password (string)
http-password=password

# Video snapshot directory (or filename) (string)
#snapshot-path=

# Play and exit (boolean)
#play-and-exit=0

# Play/Pause (string)
#global-key-play-pause=

# Play/Pause (string)
#key-play-pause=Space\tMedia Play Pause
"""


class FakeVLC(object):
    """VLC's player state behind its HTTP interface."""

    def __init__(self, snapdir):
        self.snapdir = snapdir
        self.items = []    # {id, name, uri, options}
        self.cur = -1
        self.state = "stopped"
        self.time = 0.0
        self.length = 100
        self.rate = 1.0
        self.fullscreen = False
        self.loop = self.repeat = False
        self.calls = []
        self.next_id = 4

    def get(self, path, params=None):
        params = list(params or [])
        self.calls.append((path, params))
        if path == "playlist.json":
            return json.dumps({"type": "node", "children": [{"type": "node", "name": "Playlist", "children": [
                {"type": "leaf", "id": str(i["id"]), "name": i["name"], "uri": i["uri"], "duration": self.length,
                 **({"current": "current"} if i["id"] == self.cur else {})} for i in self.items]}]})
        p = dict(params)
        c = p.get("command")
        if c == "in_play":
            uri = "file://" + urllib.parse.quote(p["input"])
            self.items.append({"id": self.next_id, "name": os.path.basename(p["input"]), "uri": uri,
                               "options": [x for k, x in params if k == "option"]})
            self.cur, self.next_id, self.state, self.time = self.next_id, self.next_id + 1, "playing", 0.0
        elif c == "pl_forcepause":
            self.state = "paused" if self.state == "playing" else self.state
        elif c in ("pl_forceresume", "pl_play"):
            self.state = "playing"
        elif c == "pl_stop":
            self.state = "stopped"
        elif c == "seek":
            self.time = float(p["val"])
        elif c == "rate":
            self.rate = float(p["val"])
        elif c == "fullscreen":
            self.fullscreen = not self.fullscreen
        elif c == "pl_loop":
            self.loop = not self.loop
        elif c == "pl_repeat":
            self.repeat = not self.repeat
        elif c == "pl_delete":
            self.items = [i for i in self.items if i["id"] != int(p["id"])]
        elif c == "snapshot":
            with open(os.path.join(self.snapdir, "vlcsnap-2026-10-19-00h00m%02ds000.png" % len(self.calls)), "wb") as f:
                from PIL import Image
                Image.new("RGB", (64, 36), (10, 200, 30)).save(f, "PNG")
        cur = next((i for i in self.items if i["id"] == self.cur), None)
        meta = '<info name="filename">%s</info>' % cur["name"] if cur else ""
        return ("<?xml version=\"1.0\" encoding=\"utf-8\" standalone=\"yes\" ?><root><fullscreen>%s</fullscreen>"
                "<time>%d</time><length>%d</length><state>%s</state><rate>%s</rate><volume>0</volume>"
                "<loop>%s</loop><repeat>%s</repeat><currentplid>%d</currentplid><position>%s</position>"
                "<version>3.0.16 Vetinari</version><information><category name=\"meta\">%s</category>"
                "<category name=\"Stream 0\"><info name=\"Video resolution\">1280x720</info></category></information>"
                "</root>" % ("true" if self.fullscreen else "false", int(self.time), self.length, self.state,
                             self.rate, "true" if self.loop else "false", "true" if self.repeat else "false",
                             self.cur, self.time / self.length, meta))


class Ctx(object):
    def __init__(self):
        self.jobs = []

    def start_job(self, kind, argv, cwd=None, env=None, outputs=None):
        self.jobs.append({"kind": kind, "argv": argv, "outputs": outputs})
        return "vlc-convert-%010d" % len(self.jobs)

    def budget_s(self):
        return 20.0


@pytest.fixture
def fake(tmp_path, monkeypatch):
    snaps = tmp_path / "Pictures"
    snaps.mkdir()
    f = FakeVLC(str(snaps))
    monkeypatch.setattr(v, "LINK", f)
    rc = tmp_path / "vlcrc"
    rc.write_text(VLCRC)
    monkeypatch.setattr(v, "VLCRC", str(rc))
    monkeypatch.setattr(v, "snapshot_dirs", lambda: [str(snaps)])
    monkeypatch.setattr(v, "ffprobe_duration", lambda p: 100.0)
    monkeypatch.setattr(v.time, "sleep", lambda s: None)
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"mp4")
    f.media = str(media)
    f.rc = rc
    return f


def run(op, args):
    return core.DEFAULT.handle({"op": op, "args": args})


# == values
@pytest.mark.parametrize("s,want", [(72.5, 72.5), ("1:12", 72.0), ("1:12.5", 72.5), ("0:01:12.500", 72.5),
                                    ("1h2m3s", 3723.0), ("72.5 s", 72.5), ("90", 90.0)])
def test_parse_time(s, want):
    assert v.parse_time(s) == pytest.approx(want)


@pytest.mark.parametrize("s", ["soon", True, "1:2:3:4", -3])
def test_parse_time_refuses(s):
    with pytest.raises(v.OpError):
        v.parse_time(s)


@pytest.mark.parametrize("t,want", [(72.5, "1:12.5"), (3725, "1:02:05"), (5, "0:05"), (0.25, "0:00.25")])
def test_fmt_tc_as_vlc_shows_it(t, want):
    assert v.fmt_tc(t) == want


def test_parse_status():
    f = FakeVLC("/tmp")
    f.items.append({"id": 4, "name": "clip.mp4", "uri": "file:///x/clip.mp4"})
    f.cur, f.state, f.time, f.fullscreen = 4, "paused", 12, True
    st = v.parse_status(f.get("status.xml"))
    assert (st["state"], st["time"], st["length"], st["plid"], st["filename"], st["fullscreen"]) == (
        "paused", 12.0, 100.0, 4, "clip.mp4", True)
    with pytest.raises(v.OpError):
        v.parse_status("<root><state>")


def test_vlcrc_settings_by_label_or_key():
    s = v.vlcrc_settings(VLCRC)
    assert v.find_setting(s, "Display background cone or art")["key"] == "qt-bgcone"
    assert v.find_setting(s, "maximum volume displayed")["key"] == "qt-max-volume"
    assert v.find_setting(s, "qt-max-volume")["type"] == "integer"
    assert v.find_setting(s, "Global Play/Pause")["key"] == "global-key-play-pause"
    assert v.find_setting(s, "Play/Pause")["key"] == "key-play-pause"
    with pytest.raises(v.OpError) as e:
        v.find_setting(s, "Turbo mode")
    assert e.value.code == "not_found"
    assert v.setting_value(v.find_setting(s, "Play and exit"), "off") == "0"
    assert v.setting_value(v.find_setting(s, "Maximum Volume displayed"), "200%") == "200"


# == tool ops
def test_ops_are_registered():
    names = {r["name"] for r in core.op_table() if r["app"] == "vlc"}
    for x in ("open_media", "set_playback", "seek", "set_rate", "snapshot_frame", "convert", "set_fullscreen",
              "set_preference", "locate", "snapshot"):
        assert "vlc." + x in names
    assert core.DEFAULT.ops["vlc.convert"].long_running


def test_open_media_plays_or_holds_it_paused(fake):
    rep = run("vlc.open_media", {"path": fake.media})
    assert rep["ok"] and rep["receipt"]["summary"] == "Opened clip.mp4 in VLC; it is playing."
    rep = run("vlc.open_media", {"path": fake.media, "start": "1:12", "paused": True})
    assert rep["receipt"]["summary"] == "Opened clip.mp4 in VLC from 1:12; it is paused."
    assert any(("option", ":start-time=72") in c[1] for c in fake.calls)
    assert fake.state == "paused" and fake.time == 72.0
    assert run("vlc.open_media", {"path": "/no/clip.mp4"})["error"]["code"] == "not_found"
    assert run("vlc.open_media", {"path": fake.rc.as_posix()})["error"]["code"] == "bad_argument"


def test_playback_seek_rate_fullscreen(fake):
    assert run("vlc.set_playback", {"state": "pause"})["error"]["code"] == "not_found"  # nothing open
    run("vlc.open_media", {"path": fake.media})
    assert run("vlc.set_playback", {"state": "pause"})["receipt"]["summary"] == "Paused VLC."
    assert run("vlc.set_playback", {"state": "play"})["receipt"]["summary"] == "VLC is playing."
    assert run("vlc.seek", {"time": "1:05"})["receipt"]["summary"] == "Moved VLC to 1:05."
    assert fake.time == 65.0
    assert run("vlc.seek", {"time": "2:00"})["error"]["code"] == "bad_argument"   # past the 100 s end
    assert run("vlc.set_rate", {"rate": "2x"})["receipt"]["summary"] == "Set VLC's speed to 2x."
    assert run("vlc.set_rate", {"rate": 8})["error"]["code"] == "bad_argument"
    assert run("vlc.set_fullscreen", {"on": "on"})["receipt"]["summary"] == "VLC's fullscreen is on."
    assert fake.fullscreen
    assert run("vlc.set_playback", {"state": "rewind"})["error"]["code"] == "bad_argument"


def test_snapshot_frame_png_and_jpg(fake, tmp_path):
    run("vlc.open_media", {"path": fake.media})
    out = tmp_path / "frame.png"
    rep = run("vlc.snapshot_frame", {"path": str(out)})
    assert rep["ok"] and out.exists() and rep["detail"]["snap_by"] == "vlc"
    assert rep["receipt"]["summary"] == "Saved a snapshot of the frame on screen to %s." % out
    jpg = tmp_path / "frame.jpg"
    assert run("vlc.snapshot_frame", {"path": str(jpg)})["ok"] and jpg.read_bytes()[:2] == b"\xff\xd8"
    assert run("vlc.snapshot_frame", {"path": str(tmp_path / "f.gif")})["error"]["code"] == "bad_argument"
    assert run("vlc.snapshot_frame", {"path": "/no/dir/f.png"})["error"]["code"] == "not_found"


def test_convert_starts_a_job_with_vlcs_own_chain(fake, tmp_path, monkeypatch):
    ctx = Ctx()
    out = tmp_path / "turned.mp4"
    res = v.convert({"path": fake.media, "output": str(out), "transform": "flip vertical"}, ctx)
    assert res["state"] == "running" and res["_detail"]["poll"] == {"op": "core.job", "args": {"id": res["id"]}}
    assert res["summary"] == "Converting clip.mp4 to turned.mp4, flip vertical in VLC."
    sout = res["_detail"]["sout"]
    assert sout.startswith("#transcode{vcodec=h264") and "vfilter=transform{type=vflip}" in sout
    assert "mux=mp4" in sout and str(out) in sout
    job = ctx.jobs[-1]
    assert job["argv"][-4:-1] == ["--wait-convert", str(out), str(res["_detail"]["plid"])]
    item = fake.items[-1]
    assert ":no-sout-all" in item["options"] and ":start-time=0" in item["options"]
    res = v.convert({"path": fake.media, "output": str(tmp_path / "song.mp3")}, ctx)
    assert ":no-sout-video" in fake.items[-1]["options"] and "aenc=shine" in res["_detail"]["sout"]
    for bad in ({"output": str(tmp_path / "x.mkv")}, {"output": str(tmp_path / "x.mp3"), "transform": "rotate_90"},
                {"output": fake.media}, {"output": "/no/dir/x.mp4"}):
        with pytest.raises(v.OpError):
            v.convert(dict({"path": fake.media}, **bad), ctx)


def test_convert_turns_off_loop_and_repeat_first(fake, tmp_path):
    run("vlc.open_media", {"path": fake.media})
    fake.loop = fake.repeat = True
    v.convert({"path": fake.media, "output": str(tmp_path / "a.wav")}, Ctx())
    assert not fake.loop and not fake.repeat


def test_wait_convert_finishes_when_the_item_is_done(fake, tmp_path):
    out = tmp_path / "a.mp3"
    seq = iter([("playing", 0), ("playing", 10), ("stopped", 20), ("stopped", 20), ("stopped", 20),
                ("stopped", 20), ("stopped", 20)])
    fake.items.append({"id": 9, "name": "clip.mp4", "uri": "file://" + fake.media, "options": []})
    fake.cur = 9

    def step(path, params=None):
        try:
            st, size = next(seq)
        except StopIteration:
            st, size = "stopped", 20
        fake.state = st
        with open(out, "wb") as f:
            f.write(b"x" * size)
        return FakeVLC.get(fake, path, params)
    fake.get = step
    assert v.wait_convert(str(out), 9, 30) == 0
    assert all(i["id"] != 9 for i in fake.items)   # the convert item left the playlist


def test_set_preference_writes_vlcrc(fake):
    rep = run("vlc.set_preference", {"setting": "Display background cone or art", "value": "off"})
    assert rep["receipt"]["summary"] == "Set VLC's preference Display background cone or art to off and saved it."
    text = fake.rc.read_text()
    assert "\nqt-bgcone=0\n" in text and "#qt-bgcone" not in text
    run("vlc.set_preference", {"setting": "Global Play/Pause", "value": "Ctrl+Alt+p"})
    assert "\nglobal-key-play-pause=Ctrl+Alt+p\n" in fake.rc.read_text()
    assert run("vlc.set_preference", {"setting": "Maximum Volume displayed", "value": "lots"})["error"]["code"] == \
        "bad_argument"


def test_receipts_and_snapshot(fake):
    run("vlc.open_media", {"path": fake.media})
    rep = run("vlc.seek", {"time": 30})
    assert set(rep["receipt"]) == {"summary", "id"} and re.match(r"^vlc-[0-9a-f]{6}$", rep["receipt"]["id"])
    snap = run("vlc.snapshot", {})
    assert snap["ok"] and snap["receipt"]["current"] == fake.media and snap["receipt"]["status"]["state"] == "playing"


# == the seek bar
def test_find_groove():
    bg, groove = (240, 240, 240), (120, 120, 120)
    w = 400
    rows = [[bg] * w for _ in range(30)]
    for y in (20, 21, 22):
        for x in range(30, 370):
            rows[y][x] = groove
    for x in range(10, 60):   # a shorter dark run above (a button)
        rows[5][x] = (60, 60, 60)
    assert v.find_groove(rows, w) == (20, 30, 369)
    assert v.find_groove([[bg] * w for _ in range(10)], w) is None


def test_now_ignores_a_stale_position(monkeypatch):
    monkeypatch.setattr(v, "media_length", lambda st: 20.0)
    assert v._now({"time": 3, "length": 20, "position": 0.75}) == 3.0      # measured: stale after a paused seek
    assert v._now({"time": 12, "length": 20, "position": 0.624}) == pytest.approx(12.48)
    assert v._now({"time": 0, "length": 0, "position": 0}) == 0.0


def test_seek_value_keeps_sub_seconds_as_a_percentage():
    assert v.seek_value(12, 20.0) == "12" and v.seek_value(0, 20.0) == "0"
    assert v.seek_value(12.5, 20.0) == "62.5%"        # VLC reads "12.5" as 5 s (measured)
    assert v.seek_value(7.25, 0) == "7"               # no length known: whole seconds
    assert v.seek_value(1 / 3.0, 10.0) == "3.333333%"


def test_seek_sends_a_percentage_for_sub_seconds(fake):
    run("vlc.open_media", {"path": fake.media})
    run("vlc.seek", {"time": "0:12.5"})
    assert ("val", "12.5%") in fake.calls[-1][1] or any(("val", "12.5%") in c[1] for c in fake.calls[-3:])


def test_setting_ambiguity_carries_no_count():
    import re as _re
    from computeruseworld.vm.app_ops import vlc as _v
    import inspect
    src = inspect.getsource(_v)
    assert "more than one VLC setting is named" in src and "%d VLC settings" not in src
    assert not _re.search(r"OpError\(\"ambiguous\", \"%d", src)


def test_convert_a_part_sets_vlcs_start_and_stop_and_refuses_what_it_cannot_cut(fake, tmp_path, monkeypatch):
    """vlc_convert start and stop (the watch-and-cut scenarios; reviewed): VLC's Start Time and Stop
 Time cut the picture only, so a part of a file with sound, of an audio-only output, past the end, or backwards is refused."""
    monkeypatch.setattr(v, "has_audio", lambda p: False)
    ctx = Ctx()
    out = tmp_path / "part.mp4"
    res = v.convert({"path": fake.media, "output": str(out), "start": "4.5", "stop": "0:11.75"}, ctx)
    opts = fake.items[-1]["options"]
    assert ":start-time=4.5" in opts and ":stop-time=11.75" in opts
    assert res["summary"].startswith("Converting clip.mp4 to part.mp4, from ")
    for bad in ({"start": "5", "stop": "5"}, {"start": "200"}, {"start": "1", "output": str(tmp_path / "p.mp3")}):
        with pytest.raises(v.OpError):
            v.convert(dict({"path": fake.media, "output": str(tmp_path / "q.mp4")}, **bad), ctx)
    monkeypatch.setattr(v, "has_audio", lambda p: True)
    with pytest.raises(v.OpError) as e:
        v.convert({"path": fake.media, "output": str(tmp_path / "r.mp4"), "start": "1"}, ctx)
    assert "sound" in str(e.value)
