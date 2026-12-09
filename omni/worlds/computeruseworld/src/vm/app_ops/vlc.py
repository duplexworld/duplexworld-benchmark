#!/usr/bin/env python3
# ComputerUseWorld vlc backend (VM side): VLC 3 HTTP interface; open, play or pause, seek, rate, snapshot, convert, fullscreen, preferences, locate, snapshot state
"""vlc: the VM-side backend of the `vlc` app (VLC 3.0.16, live, through its HTTP interface).

Plain version. The agent's VLC tools land here. Each one is a request to the VLC on screen through VLC's own web
remote control (the HTTP interface OSWorld's image already turns on, port 8080, the same channel the VLC MCP
servers use), so the player on screen opens, pauses, jumps or converts at once. The reply is a receipt ("paused
VLC at 1:12.5"), never what the agent should read from the screen.

Control. GET http://127.0.0.1:8080/requests/status.xml?command=... with HTTP basic auth (empty user, the password
from vlcrc `http-password`, else "password", OSWorld's). Commands used: in_play (with:sout options for Convert),
pl_forceresume, pl_forcepause, pl_stop, seek, rate, snapshot, pl_delete, pl_loop and pl_repeat (read state, toggle).
A snapshot lands where VLC puts snapshots (vlcrc `snapshot-path`, else ~/Pictures or ~) as vlcsnap-*.png; the op
moves it to the file the agent named (converting the format when the extension asks for it).
Convert is VLC's Media > Convert / Save: the source plays through a transcode chain to the file, and VLC on screen
shows it running. It is a job: the op starts it and returns; a waiter (this file run with --wait-convert) tells
the harness when the file is complete and removes the convert item from the playlist, so Play cannot run it again.

Tool ops (tool `vlc_<verb>` is op `vlc.<verb>`):
 open_media set_playback seek set_rate snapshot_frame convert set_fullscreen set_preference
Other ops: locate (a time on the seek bar, or the video picture), snapshot (state for the checker).

Targets are as on screen: a time as the time display shows it (1:12, 0:01:12.5) or in seconds, a file by its path.

Python >= 3.8, standard library; Pillow (in the OSWorld VM) for locate and for snapshots saved as.jpg;
ffprobe for exact durations.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

if __package__:
    from . import core
else:
    try:
        import core  # noqa: F401
    except ImportError:
        core = None

APP = "vlc"
VERSION = "vlc_ops-1.2"
HOST = os.environ.get("CUW_VLC_HOST", "127.0.0.1")
PORT = int(os.environ.get("CUW_VLC_PORT", "8080"))
VLCRC = os.path.expanduser(os.environ.get("CUW_VLCRC", "~/.config/vlc/vlcrc"))
HTTP_TIMEOUT_S = 5.0
MEDIA_IN = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".ts", ".flv", ".wmv", ".ogv",
            ".mp3", ".wav", ".flac", ".ogg", ".oga", ".m4a", ".aac", ".opus", ".wma")
SNAP_OUT = (".png", ".jpg", ".jpeg")
TRANSFORMS = {"none": None, "rotate_90": "90", "rotate_180": "180", "rotate_270": "270",
              "flip_horizontal": "hflip", "flip_vertical": "vflip"}
# Convert profiles, keyed by the output's extension, as VLC's own Video - H.264 + MP3 (MP4) and Audio - MP3, Audio -
# Vorbis (OGG) and Audio - CD. Measured on the VM's VLC 3.0.16 (Ubuntu 22.04, ffmpeg 4.4): its avcodec AAC and MP3
# encoders fail on every frame ("cannot send one frame to encoder -22"), so MP3 is VLC's shine encoder; vcodec=none
# is read as a codec named "none" and fails, so an audio-only output drops the picture with :no-sout-video; the
# Matroska and WebM muxers write a wrong duration, so they are not offered.
PROFILES = {
    ".mp4": "vcodec=h264,venc=x264{preset=veryfast},acodec=mp3,aenc=shine,ab=128,channels=2,samplerate=44100",
    ".mp3": "acodec=mp3,aenc=shine,ab=192,channels=2,samplerate=44100",
    ".ogg": "acodec=vorb,ab=128,channels=2,samplerate=44100",
    ".wav": "acodec=s16l,channels=2,samplerate=44100",
}
MUX = {".mp4": "mp4", ".mp3": "raw", ".ogg": "ogg", ".wav": "wav"}
AUDIO_ONLY = (".mp3", ".ogg", ".wav")
CONVERT_TIMEOUT_S = 900.0
STALL_S = 20.0

if core is not None:
    OpError = core.OpError
    _op = core.op
else:
    class OpError(Exception):
        def __init__(self, code, message, effect="none", **extra):
            Exception.__init__(self, message)
            self.code, self.message, self.effect, self.extra = code, message, effect, extra

    LOCAL_OPS = {}

    def _op(name, cls, args=(), optional=(), internal=False, long_running=False):
        def reg(fn):
            LOCAL_OPS[name] = fn
            return fn
        return reg


# == time
def parse_time(v, name="time"):
    """Seconds from 72.5, '72.5', '1:12', '1:12.5', '0:01:12.500', '1h2m3s', '72.5 s'."""
    if isinstance(v, bool):
        raise OpError("bad_argument", "%s must be a time, for example 1:12 or 72.5" % name)
    if isinstance(v, (int, float)):
        t = float(v)
    elif isinstance(v, str):
        s = " ".join(v.strip().lower().replace(",", ".").split())
        t = None
        if ":" in s:
            parts = s.split(":")
            if 2 <= len(parts) <= 3 and all(re.match(r"^\d+(\.\d+)?$", p.strip()) for p in parts) and \
                    all("." not in p for p in parts[:-1]):
                t = 0.0
                for p in parts:
                    t = t * 60.0 + float(p)
        else:
            m = re.match(r"^(?:(\d+)h)?(?:(\d+)m(?:in)?)?(\d+(?:\.\d+)?)?s?$", s.replace(" ", "").replace("sec", "s"))
            if m and any(m.groups()):
                t = float(m.group(3) or 0) + 60.0 * int(m.group(2) or 0) + 3600.0 * int(m.group(1) or 0)
        if t is None:
            raise OpError("bad_argument", "%s %r is not a time; use 1:12 or 72.5" % (name, v))
    else:
        raise OpError("bad_argument", "%s must be a time, for example 1:12 or 72.5" % name)
    if t != t or t < 0 or t > 48 * 3600:
        raise OpError("bad_argument", "%s %r is out of range" % (name, v))
    return t


def fmt_tc(t):
    """72.5 -> '1:12.5', 3725 -> '1:02:05' (as VLC's time display, with tenths when there are any)."""
    t = max(0.0, float(t))
    whole = int(t)
    frac = t - whole
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    base = ("%d:%02d:%02d" % (h, m, s)) if h else ("%d:%02d" % (m, s))
    if frac >= 0.0005:
        base += ("%.3f" % frac)[1:].rstrip("0")
    return base


# == the HTTP link
def _password():
    pw = os.environ.get("CUW_VLC_PASSWORD")
    if pw:
        return pw
    try:
        with open(VLCRC, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"^\s*http-password\s*=\s*(.*)$", line)
                if m and m.group(1).strip():
                    return m.group(1).strip()
    except OSError:
        pass
    return "password"


class Link(object):
    """One HTTP request to VLC (tests replace it with a fake)."""

    def __init__(self, host=HOST, port=PORT):
        self.host, self.port = host, port

    def get(self, path, params=None):
        """path: 'status.xml' or 'playlist.json'; params: a list of (key, value) pairs (keys may repeat)."""
        q = urllib.parse.urlencode(params or [], quote_via=urllib.parse.quote)
        url = "http://%s:%d/requests/%s%s" % (self.host, self.port, path, ("?" + q) if q else "")
        auth = base64.b64encode((":" + _password()).encode("utf-8")).decode("ascii")
        req = urllib.request.Request(url, headers={"Authorization": "Basic " + auth})
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise OpError("unavailable", "VLC refused the remote-control password")
            raise OpError("app_error", "VLC answered HTTP %d" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise OpError("unavailable", "VLC is not open, or its web remote control is off (%s)" % (
                getattr(e, "reason", e),))


LINK = Link()
_LOG = []


def _begin():
    del _LOG[:]


def request(path="status.xml", params=None):
    t0 = time.time()
    out = LINK.get(path, params)
    _LOG.append({"get": path, "params": [(k, (v if len(str(v)) < 160 else str(v)[:157] + "...")) for k, v in
                                         (params or [])], "ms": round((time.time() - t0) * 1000.0, 1)})
    return out


def parse_status(xml_text):
    """status.xml -> {state, time, length, position, rate, volume, loop, repeat, fullscreen, plid, filename}."""
    try:
        root = ET.fromstring(xml_text.strip().encode("utf-8"))
    except ET.ParseError as e:
        raise OpError("app_error", "VLC's status could not be read: %s" % e)

    def txt(tag, default=None):
        el = root.find(tag)
        return el.text if el is not None and el.text is not None else default

    def num(tag, cast=float, default=0):
        v = txt(tag)
        try:
            return cast(v)
        except (TypeError, ValueError):
            return default

    meta = {}
    for cat in root.findall("information/category"):
        if cat.get("name") == "meta":
            for info in cat.findall("info"):
                meta[info.get("name")] = info.text
    return {"state": txt("state", "stopped"), "time": num("time"), "length": num("length"),
            "position": num("position"), "rate": num("rate", float, 1.0), "volume": num("volume", int, 0),
            "loop": txt("loop") == "true", "repeat": txt("repeat") == "true",
            "fullscreen": txt("fullscreen") in ("true", "1"), "plid": num("currentplid", int, -1),
            "filename": meta.get("filename"), "title": meta.get("title"), "version": txt("version")}


def status(params=None):
    return parse_status(request("status.xml", params))


def playlist_items():
    """The playlist's leaf items: [{id, name, uri, duration, current}]."""
    try:
        data = json.loads(request("playlist.json"))
    except ValueError:
        return []
    out = []

    def walk(n):
        if n.get("type") == "leaf":
            out.append({"id": int(n.get("id", -1)), "name": n.get("name"), "uri": n.get("uri"),
                        "duration": n.get("duration"), "current": n.get("current") == "current"})
        for c in n.get("children") or []:
            walk(c)
    walk(data)
    return out


def uri_to_path(uri):
    if not uri or not uri.startswith("file://"):
        return None
    return urllib.parse.unquote(uri[len("file://"):])


def current_item(st=None):
    st = st or status()
    for it in playlist_items():
        if it["id"] == st["plid"]:
            return it
    return None


def has_audio(path):
    """Whether the file has a sound stream (ffprobe); False when ffprobe cannot tell."""
    try:
        p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                            "-of", "csv=p=0", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=15)
        return bool(p.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return False


def ffprobe_duration(path):
    try:
        p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                            "default=nw=1:nk=1", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=10)
        return float(p.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def media_length(st):
    """The current media's exact length: ffprobe of its file, else VLC's (whole seconds)."""
    it = current_item(st)
    path = uri_to_path(it["uri"]) if it else None
    d = ffprobe_duration(path) if path and os.path.isfile(path) else None
    return d if d else float(st.get("length") or 0)


def wait_for(pred, timeout=3.0, step=0.1):
    deadline = time.time() + timeout
    st = status()
    while not pred(st) and time.time() < deadline:
        time.sleep(step)
        st = status()
    return st


def _rid(*parts):
    import hashlib
    h = hashlib.sha1(("|".join(str(p) for p in parts) + "|%f" % time.time()).encode("utf-8")).hexdigest()
    return "vlc-" + h[:6]


def _done(summary, extra=None):
    out = {"summary": summary, "id": _rid(summary)}
    if extra:
        out.update(extra)
    out["_detail"] = {"http": list(_LOG)}
    return out


def _need_media(st):
    if st["plid"] is None or st["plid"] < 0 or st["state"] == "stopped" and not current_item(st):
        raise OpError("not_found", "nothing is open in VLC")


def _file_arg(v, name="path", must_exist=True):
    if not isinstance(v, str) or not v.strip():
        raise OpError("bad_argument", "%s is the file's full path" % name)
    p = os.path.expanduser(v.strip())
    if re.match(r"^[a-z]+://", p):
        return p
    if not os.path.isabs(p):
        raise OpError("bad_argument", "%s must be a full path, for example /home/user/Studio/clip.mp4" % name)
    if must_exist and not os.path.isfile(p):
        raise OpError("not_found", "there is no file %s" % p)
    return p


# == tool ops
@_op("vlc.open_media", "mutating", args=["path"], optional=["start", "paused"])
def open_media(a, ctx):
    """Open a media file (or a stream address) in VLC and play it (Media > Open File), or hold it paused."""
    _begin()
    path = _file_arg(a.get("path"))
    if not re.match(r"^[a-z]+://", path) and not path.lower().endswith(MEDIA_IN):
        raise OpError("bad_argument", "%s is not a media file VLC plays" % os.path.basename(path))
    paused = _bool(a["paused"], "paused") if a.get("paused") is not None else False
    params = [("command", "in_play"), ("input", path)]
    start = None
    if a.get("start") is not None:
        start = parse_time(a["start"], "start")
        params.append(("option", ":start-time=%s" % _n(start)))
    request("status.xml", params)
    st = wait_for(lambda s: s["state"] in ("playing", "paused") and (s.get("filename") or "") != "", 5.0)
    name = os.path.basename(path) if not re.match(r"^[a-z]+://", path) else path
    if st["state"] not in ("playing", "paused"):
        raise OpError("app_error", "VLC did not start playing %s" % name, effect="unknown")
    if paused:
        request("status.xml", [("command", "pl_forcepause")])
        wait_for(lambda s: s["state"] == "paused", 3.0)
        request("status.xml", [("command", "seek"), ("val", seek_value(start or 0, media_length(status())))])
        time.sleep(0.3)
    frm = (" from %s" % fmt_tc(start)) if start else ""
    return _done("Opened %s in VLC%s; it is %s." % (name, frm, "paused" if paused else "playing"))


@_op("vlc.set_playback", "mutating", args=["state"])
def set_playback(a, ctx):
    """Play, pause or stop (the Play/Pause and Stop buttons)."""
    _begin()
    want = str(a.get("state", "")).strip().lower()
    cmd = {"play": "pl_forceresume", "resume": "pl_forceresume", "pause": "pl_forcepause", "stop": "pl_stop"}.get(want)
    if cmd is None:
        raise OpError("bad_argument", "state must be play, pause or stop")
    st = status()
    _need_media(st)
    if want in ("play", "resume") and st["state"] == "stopped":
        cmd = "pl_play"
    request("status.xml", [("command", cmd)])
    target = {"pl_forceresume": "playing", "pl_play": "playing", "pl_forcepause": "paused", "pl_stop": "stopped"}[cmd]
    st = wait_for(lambda s: s["state"] == target, 3.0)
    if st["state"] != target:
        raise OpError("app_error", "VLC did not %s" % want, effect="unknown")
    if target == "paused":
        return _done("Paused VLC.")
    return _done({"playing": "VLC is playing.", "stopped": "Stopped VLC."}[target])


def seek_value(t, length):
    """The value of VLC's HTTP seek for t seconds. VLC 3.0.16 reads whole seconds only: "12.5" lands at 5 s and
 "7.25" at 25 s, while a percentage keeps its decimals ("62.5%" of a 20 s clip lands at 12.5 s); measured on the
 VM, paused. So a whole second is sent as it is, anything finer as a percentage of the exact length."""
    t = max(0.0, float(t))
    if abs(t - round(t)) < 1e-6 or not length:
        return str(int(round(t)))
    return ("%.6f" % (100.0 * min(t, float(length)) / float(length))).rstrip("0").rstrip(".") + "%"


def _now(st):
    """The current time in seconds: position times the exact length (sub-second), when it agrees with VLC's whole-second
 time; else that time. Right after a seek while paused VLC 3.0.16 reports the new time but the old position
 (measured on the VM: time 3, position 0.75 of a 20 s clip)."""
    t = float(st.get("time") or 0)
    length = st.get("length") or 0
    if st.get("position") and length:
        exact = float(st["position"]) * media_length(st)
        if abs(exact - t) <= 1.0:
            return exact
    return t


@_op("vlc.seek", "mutating", args=["time"])
def seek(a, ctx):
    """Jump to a time in the open media (the seek bar, or Playback > Jump to Specific Time)."""
    _begin()
    t = parse_time(a.get("time"), "time")
    st = status()
    _need_media(st)
    length = media_length(st)
    if length and t > length:
        raise OpError("bad_argument", "%s is past the end of the media" % fmt_tc(t))
    request("status.xml", [("command", "seek"), ("val", seek_value(t, length))])
    time.sleep(0.3)
    return _done("Moved VLC to %s." % fmt_tc(t))


@_op("vlc.set_rate", "mutating", args=["rate"])
def set_rate(a, ctx):
    """Playback speed (Playback > Speed): 1 is normal, 0.5 half speed, 2 double."""
    _begin()
    r = a.get("rate")
    if isinstance(r, str):
        r = r.strip().lower().rstrip("x")
    try:
        r = float(r)
    except (TypeError, ValueError):
        raise OpError("bad_argument", "rate is a number such as 0.5, 1 or 2")
    if not 0.25 <= r <= 4.0:
        raise OpError("bad_argument", "rate must be from 0.25 to 4")
    st = status()
    _need_media(st)
    request("status.xml", [("command", "rate"), ("val", _n(r))])
    st = wait_for(lambda s: abs(float(s["rate"]) - r) < 0.01, 2.0)
    if abs(float(st["rate"]) - r) >= 0.01:
        raise OpError("app_error", "VLC did not take the speed %sx" % _n(r), effect="unknown")
    return _done("Set VLC's speed to %sx." % _n(r))


def snapshot_dirs():
    """Where VLC writes snapshots: vlcrc snapshot-path, else ~/Pictures, else ~ (VLC 3's default)."""
    dirs = []
    try:
        with open(VLCRC, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"^\s*snapshot-path\s*=\s*(.+)$", line)
                if m:
                    dirs.append(os.path.expanduser(m.group(1).strip()))
    except OSError:
        pass
    home = os.path.expanduser("~")
    dirs += [os.path.join(home, "Pictures"), home, os.path.join(home, "Desktop"), "/tmp"]
    out = []
    for d in dirs:
        if d not in out and os.path.isdir(d):
            out.append(d)
    return out


def _snaps(dirs):
    found = {}
    for d in dirs:
        try:
            for fn in os.listdir(d):
                if fn.startswith("vlcsnap-"):
                    p = os.path.join(d, fn)
                    try:
                        found[p] = os.path.getmtime(p)
                    except OSError:
                        pass
        except OSError:
            pass
    return found


def _wait_snap(dirs, before, timeout):
    """The new vlcsnap-* file once it is written in full, or None."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        now = _snaps(dirs)
        fresh = [p for p in now if p not in before or now[p] > before.get(p, 0) + 1e-6]
        if fresh:
            new = max(fresh, key=lambda p: now[p])
            s1 = os.path.getsize(new)
            time.sleep(0.15)
            if os.path.getsize(new) == s1 and s1 > 0:
                return new
        time.sleep(0.1)
    return None


@_op("vlc.snapshot_frame", "mutating", args=["path"])
def snapshot_frame(a, ctx):
    """Video > Take Snapshot of the frame on screen, saved to the file named (.png or .jpg)."""
    _begin()
    dest = _file_arg(a.get("path"), must_exist=False)
    if re.match(r"^[a-z]+://", dest):
        raise OpError("bad_argument", "path is a file path")
    if not dest.lower().endswith(SNAP_OUT):
        raise OpError("bad_argument", "the snapshot file must end in .png or .jpg")
    folder = os.path.dirname(dest)
    if not os.path.isdir(folder):
        raise OpError("not_found", "there is no folder %s" % folder)
    st = status()
    _need_media(st)
    dirs = snapshot_dirs()
    new, how = None, "vlc"
    for attempt in range(2):
        before = _snaps(dirs)
        request("status.xml", [("command", "snapshot")])
        new = _wait_snap(dirs, before, 3.0)
        if new:
            break
        if st["state"] == "paused":  # redraw the paused frame, then ask again
            request("status.xml", [("command", "seek"), ("val", seek_value(_now(st), media_length(st)))])
            time.sleep(0.4)
    if new is None:  # VLC drew no picture to snap (seen right after a start): decode that frame from the file
        src = uri_to_path((current_item(st) or {}).get("uri"))
        if not src or not os.path.isfile(src):
            raise OpError("app_error", "VLC did not take a snapshot (is a video playing or paused on screen?)",
                          effect="none")
        new = "/tmp/cuw_vlcsnap_%d.png" % os.getpid()
        p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % _now(st), "-i", src, "-frames:v", "1",
                            new], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        if p.returncode != 0 or not os.path.isfile(new):
            raise OpError("app_error", "VLC did not take a snapshot", effect="none")
        how = "ffmpeg"
    if dest.lower().endswith((".jpg", ".jpeg")) and not new.lower().endswith((".jpg", ".jpeg")):
        try:
            from PIL import Image
            Image.open(new).convert("RGB").save(dest, quality=95)
            os.remove(new)
        except ImportError:
            p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", new, dest], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=20)
            if p.returncode != 0:
                raise OpError("app_error", "could not save the snapshot as %s" % dest)
            os.remove(new)
    else:
        shutil.move(new, dest)
    st = status()
    out = _done("Saved a snapshot of the frame on screen to %s." % dest)
    out["_detail"]["snap_from"] = new
    out["_detail"]["snap_by"] = how
    out["_detail"]["time"] = round(_now(st), 3)
    return out


@_op("vlc.convert", "mutating", args=["path", "output"], optional=["transform", "start", "stop"], long_running=True)
def convert(a, ctx):
    """Media > Convert / Save: transcode a file to another format (from the output's extension), optionally turned or
 flipped, and optionally only a part of it (the dialog's Show more options, Start Time and Stop Time; for the watch-and-cut scenarios). A job: the result arrives when the file is complete. VLC's start and stop times
 cut the picture but not the sound (measured on 3.0.16), so a part is refused for a file with sound, never written
 broken."""
    _begin()
    src = _file_arg(a.get("path"))
    out = _file_arg(a.get("output"), "output", must_exist=False)
    if re.match(r"^[a-z]+://", out):
        raise OpError("bad_argument", "output is a file path")
    ext = os.path.splitext(out)[1].lower()
    if ext not in PROFILES:
        raise OpError("bad_argument", "the output must end in one of %s" % ", ".join(sorted(PROFILES)))
    if not os.path.isdir(os.path.dirname(out)):
        raise OpError("not_found", "there is no folder %s" % os.path.dirname(out))
    if os.path.abspath(out) == os.path.abspath(src):
        raise OpError("bad_argument", "the output must be a different file from the source")
    tr = str(a.get("transform") or "none").strip().lower().replace(" ", "_").replace("-", "_")
    if tr not in TRANSFORMS:
        raise OpError("bad_argument", "transform must be one of %s" % ", ".join(TRANSFORMS))
    if TRANSFORMS[tr] and ext in AUDIO_ONLY:
        raise OpError("bad_argument", "an audio-only output has no picture to turn")
    t0 = parse_time(a["start"], "start") if a.get("start") not in (None, "") else None
    t1 = parse_time(a["stop"], "stop") if a.get("stop") not in (None, "") else None
    if t0 is not None or t1 is not None:
        if ext in AUDIO_ONLY:
            raise OpError("bad_argument", "start and stop cut a video's picture; for sound use a whole file")
        if has_audio(src):
            raise OpError("bad_argument", "VLC cuts only the picture of a file with sound, not its sound, so it cannot "
                          "convert just a part of %s; convert the whole file instead" % os.path.basename(src))
        n = ffprobe_duration(src)
        if t0 is not None and n and t0 >= n:
            raise OpError("bad_argument", "start %s is past the end of the file (%s)" % (fmt_tc(t0), fmt_tc(n)))
        if t0 is not None and t1 is not None and t1 <= t0:
            raise OpError("bad_argument", "stop must come after start")
    chain = PROFILES[ext]
    if TRANSFORMS[tr]:
        chain += ",vfilter=transform{type=%s}" % TRANSFORMS[tr]
    sout = "#transcode{%s}:std{access=file,mux=%s,dst='%s'}" % (chain, MUX[ext], out.replace("'", "\\'"))
    # no :sout-keep: the file closes when the item ends; start and stop times set to none, so a --start-time VLC
    # was launched with (OSWorld launches it so) does not cut the conversion
    opts = [":sout=" + sout, ":no-sout-all", ":no-sout-spu", ":start-time=%g" % (t0 or 0), ":stop-time=%g" % (t1 or 0)]
    if ext in AUDIO_ONLY:
        opts.append(":no-sout-video")
    st = status()
    if st.get("loop"):
        request("status.xml", [("command", "pl_loop")])
    if st.get("repeat"):
        request("status.xml", [("command", "pl_repeat")])
    if os.path.exists(out):
        os.remove(out)  # VLC's Convert asks before replacing; the agent named the file, so it is replaced
    before = {it["id"] for it in playlist_items()}
    request("status.xml", [("command", "in_play"), ("input", src)] + [("option", o) for o in opts])
    new_ids = []
    deadline = time.time() + 5.0
    while time.time() < deadline and not new_ids:
        new_ids = [it["id"] for it in playlist_items() if it["id"] not in before]
        if not new_ids:
            time.sleep(0.1)
    plid = new_ids[-1] if new_ids else None
    what = "%s to %s" % (os.path.basename(src), os.path.basename(out))
    if t0 is not None or t1 is not None:
        what += ", from %s to %s" % (fmt_tc(t0 or 0), fmt_tc(t1) if t1 is not None else "the end")
    if tr != "none":
        what += ", %s" % tr.replace("_", " ")
    here = os.path.abspath(__file__)
    if here.endswith((".pyc", ".pyo")):
        here = here[:-1]
    argv = [sys.executable or "python3", here, "--wait-convert", out, str(plid if plid is not None else -1),
            str(int(CONVERT_TIMEOUT_S))]
    if ctx is not None and hasattr(ctx, "start_job"):
        jid = ctx.start_job("vlc-convert", argv, outputs=[out])
        rec = core.job_receipt(jid, "Converting %s in VLC." % what) if core is not None else {
            "summary": "Converting %s in VLC." % what, "id": jid, "state": "running",
            "_detail": {"poll": {"op": "core.job", "args": {"id": jid}}}}
        rec["_detail"].update({"job": jid, "argv": argv, "path": out, "plid": plid, "sout": sout,
                               "http": list(_LOG)})
        return rec
    rc = wait_convert(out, plid, CONVERT_TIMEOUT_S)
    if rc != 0:
        raise OpError("app_error", "VLC did not finish converting %s" % what, effect="unknown")
    return _done("Converted %s in VLC." % what)


def wait_convert(out, plid, timeout_s):
    """The waiter: until VLC has finished the convert item (it is no longer playing it) and the file is stable;
 then remove the item from the playlist. 0 when the file is complete."""
    deadline = time.time() + float(timeout_s)
    started = False
    last_size, stable = -1, 0
    progress_t, last_mark = time.time(), None
    while time.time() < deadline:
        try:
            st = status()
        except OpError:
            return 3
        playing_it = st["plid"] == plid and st["state"] in ("playing", "paused")
        if playing_it:
            started = True
        size = os.path.getsize(out) if os.path.exists(out) else -1
        mark = (size, st.get("time"), st.get("position"))
        if mark != last_mark:
            progress_t, last_mark = time.time(), mark
        elif playing_it and time.time() - progress_t > STALL_S:
            return 5  # VLC is stuck on the item (its log says why): neither the file nor the position moves
        if not playing_it and (started or size > 0):
            stable = stable + 1 if size == last_size and size > 0 else 0
            if stable >= 3:
                break
        last_size = size
        time.sleep(0.3)
    else:
        return 2
    if plid is not None and int(plid) >= 0:
        try:
            request("status.xml", [("command", "pl_delete"), ("id", str(int(plid)))])
        except OpError:
            pass
    if not (os.path.exists(out) and os.path.getsize(out) > 0):
        return 1
    d = ffprobe_duration(out)
    return 0 if d is None or d > 0 else 4  # no ffprobe: trust the size; else the file must decode


@_op("vlc.set_fullscreen", "view", args=["on"])
def set_fullscreen(a, ctx):
    """Video > Fullscreen on or off for the open media."""
    _begin()
    on = _bool(a.get("on"), "on")
    st = status()
    _need_media(st)
    if bool(st.get("fullscreen")) != on:
        request("status.xml", [("command", "fullscreen")])
        st = wait_for(lambda s: bool(s.get("fullscreen")) == on, 3.0)
        if bool(st.get("fullscreen")) != on:
            raise OpError("app_error", "VLC did not switch fullscreen %s" % ("on" if on else "off"), effect="unknown")
    return _done("VLC's fullscreen is %s." % ("on" if on else "off"))


def _bool(v, name):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in ("on", "yes", "true", "1", "enabled", "enable", "checked"):
        return True
    if isinstance(v, str) and v.strip().lower() in ("off", "no", "false", "0", "disabled", "disable", "unchecked"):
        return False
    raise OpError("bad_argument", "%s is on or off" % name)


_PREF_LABEL = re.compile(r"^# (.+) \((boolean|integer|string|float)\)\s*$")
_PREF_LINE = re.compile(r"^#?([a-z0-9][a-z0-9-]*)=(.*)$")


def vlcrc_settings(text):
    """vlcrc -> [{key, label, type, line, value, set}]: each option's label (the comment above it, as VLC's
 Preferences show it), its type, its line number and whether the line is set (uncommented)."""
    out, label, kind = [], None, None
    for n, line in enumerate(text.splitlines()):
        m = _PREF_LABEL.match(line)
        if m:
            label, kind = m.group(1), m.group(2)
            continue
        m = _PREF_LINE.match(line)
        if m and label:
            out.append({"key": m.group(1), "label": label, "type": kind, "line": n, "value": m.group(2),
                        "set": not line.startswith("#")})
            label = None
            continue
        if line.strip():
            label = None
    return out


def _norm_label(s):
    return re.sub(r"[^a-z0-9/]+", " ", str(s).lower()).strip()


def find_setting(settings, name):
    """The option a person names: its label in VLC's Preferences (case and punctuation aside), or its key.
 'Global Play/Pause' (or 'Play/Pause (global)') picks the global hotkey of a hotkey label."""
    if not isinstance(name, str) or not name.strip():
        raise OpError("bad_argument", "setting is the option's name as VLC's Preferences show it")
    q = name.strip()
    by_key = [o for o in settings if o["key"] == q.lower()]
    if by_key:
        return by_key[0]
    want = _norm_label(q)
    glob = False
    for pre in ("global hotkey ", "global ", "hotkey "):
        if want.startswith(pre):
            glob = glob or pre.startswith("global")
            want = want[len(pre):]
    if want.endswith(" global"):
        glob, want = True, want[:-len(" global")]
    hits = [o for o in settings if _norm_label(o["label"]) == want]
    if len(hits) > 1:
        keyed = [o for o in hits if o["key"].startswith("global-key-") == glob]
        hits = keyed or hits
    if not hits:
        raise OpError("not_found", "VLC has no setting named %r" % name)
    if len(hits) > 1:
        raise OpError("ambiguous", "more than one VLC setting is named %r" % name)
    return hits[0]


def setting_value(opt, value):
    """The vlcrc text for a value of this option's type."""
    t = opt["type"]
    if t == "boolean":
        return "1" if _bool(value, "value") else "0"
    if t == "integer":
        try:
            return str(int(float(str(value).strip().rstrip("%"))))
        except ValueError:
            raise OpError("bad_argument", "%s takes a whole number" % opt["label"])
    if t == "float":
        try:
            return "%f" % float(str(value).strip())
        except ValueError:
            raise OpError("bad_argument", "%s takes a number" % opt["label"])
    v = "" if value is None else str(value)
    if "\n" in v or "\r" in v:
        raise OpError("bad_argument", "a value is one line")
    return os.path.expanduser(v) if v.startswith("~/") else v


@_op("vlc.set_preference", "mutating", args=["setting", "value"])
def set_preference(a, ctx):
    """Tools > Preferences: set one option and save (VLC's vlcrc). VLC reads its preferences when it starts."""
    _begin()
    try:
        with open(VLCRC, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        raise OpError("unavailable", "VLC's preferences file is missing")
    opt = find_setting(vlcrc_settings(text), a.get("setting"))
    val = setting_value(opt, a.get("value"))
    lines = text.split("\n")
    lines[opt["line"]] = "%s=%s" % (opt["key"], val)
    tmp = VLCRC + ".cuw-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    os.replace(tmp, VLCRC)
    shown = val if opt["type"] != "boolean" else ("on" if val == "1" else "off")
    out = _done("Set VLC's preference %s to %s and saved it." % (opt["label"], shown if shown != "" else "empty"))
    out["_detail"]["key"] = opt["key"]
    return out


# == locate and snapshot
def _wm_windows():
    """The window list from shared desktop helpers (audacity.py; core's wmctrl parser underneath)."""
    if __package__:
        from . import audacity as d
    else:
        import audacity as d
    return d._wm_windows()


def vlc_window():
    wins = [w for w in _wm_windows() if w["wm_class"].lower().startswith("vlc") and "VLC media player" in w["title"]]
    big = sorted(wins, key=lambda w: -(w["rect"][2] - w["rect"][0]) * (w["rect"][3] - w["rect"][1]))
    return big[0] if big else None


def _tree(wid):
    """xwininfo -tree of a window: [(id, abs_x, abs_y, w, h)] of its descendants."""
    try:
        p = subprocess.run(["xwininfo", "-tree", "-id", "0x%08x" % wid], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for m in re.finditer(r"(0x[0-9a-f]+) .*?(\d+)x(\d+)\+-?\d+\+-?\d+\s+\+(-?\d+)\+(-?\d+)", p.stdout):
        out.append((int(m.group(1), 16), int(m.group(4)), int(m.group(5)), int(m.group(2)), int(m.group(3))))
    return out


def _abs_geometry(wid):
    try:
        p = subprocess.run(["xwininfo", "-id", "0x%08x" % wid], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    vals = {}
    for k, pat in (("x", r"Absolute upper-left X:\s*(-?\d+)"), ("y", r"Absolute upper-left Y:\s*(-?\d+)"),
                   ("w", r"Width:\s*(\d+)"), ("h", r"Height:\s*(\d+)")):
        m = re.search(pat, p.stdout)
        if not m:
            return None
        vals[k] = int(m.group(1))
    return [vals["x"], vals["y"], vals["x"] + vals["w"], vals["y"] + vals["h"]]


def find_groove(rows, width):
    """The seek bar's groove in the bottom of VLC's window: rows is a list of pixel rows (lists of (r, g, b)),
 top to bottom. Returns (row index of its top edge, x0, x1) or None. The groove's top edge is the longest run
 of one colour, darker than the window's background, spanning at least 40% of the width."""
    from collections import Counter
    bg = Counter(p for r in rows for p in r[::4]).most_common(1)[0][0]
    best = None
    for yi, r in enumerate(rows):
        run_c, run_s, best_run = None, 0, (0, 0, 0)
        for x, p in enumerate(r + [None]):
            if p != run_c:
                if run_c is not None and run_c != bg and sum(run_c) < sum(bg) - 30:
                    if x - run_s > best_run[0]:
                        best_run = (x - run_s, run_s, x - 1)
                run_c, run_s = p, x
        if best_run[0] >= 0.4 * width and (best is None or best_run[0] > best[0] + 2):
            best = (best_run[0], yi, best_run[1], best_run[2])
    if best is None:
        return None
    return best[1], best[2], best[3]


@_op("vlc.properties", "read")
def properties(a, ctx):
    """Tools > Media Information: the open media's file and folder, title, length, state, stream formats, and the
 playlist's item count. Reads only (properties tool)."""
    _begin()
    st = status()
    it = current_item(st)
    if st["plid"] is None or st["plid"] < 0 or not it:
        return _done("Media information. Nothing is open in VLC.")
    uri = it.get("uri") or ""
    path = uri_to_path(uri)
    where = ("file %s, in the folder %s" % (path, os.path.dirname(path))) if path else "stream %s" % uri
    parts = [where]
    title = st.get("title") or st.get("filename") or it.get("name")
    if title and (not path or title != os.path.basename(path)):
        parts.append("title %s" % title)
    length = media_length(st)
    if length:
        parts.append("length %s" % fmt_tc(length))
    parts.append(st["state"])
    size = _video_size()
    if size:
        parts.append("video %dx%d" % size)
    n = len(playlist_items())
    parts.append("%d item%s in the playlist" % (n, "" if n == 1 else "s"))
    return _done("Media information. " + "; ".join(parts) + ".")


@_op("vlc.locate", "read", args=["anchor"], internal=True)
def locate(a, ctx):
    """A time on the seek bar ({time}) or the video picture ({video: true}, or {video_point: [x, y]} in video
 pixels) -> its screen rectangle [x0, y0, x1, y1]."""
    _begin()
    anchor = a["anchor"]
    if not isinstance(anchor, dict):
        raise OpError("bad_argument", "anchor is {time}, {video: true} or {video_point: [x, y]}")
    win = vlc_window()
    if win is None:
        raise OpError("unavailable", "the VLC window is not on screen")
    geo = _abs_geometry(win["id"]) or win["rect"]
    if "time" in anchor:
        t = parse_time(anchor["time"], "time")
        st = status()
        length = media_length(st)
        if not length:
            raise OpError("unavailable", "VLC has no media with a length open")
        try:
            from PIL import ImageGrab
        except ImportError:
            raise OpError("unavailable", "Pillow is not installed in the VM")
        band = min(160, geo[3] - geo[1])
        shot = ImageGrab.grab(bbox=(geo[0], geo[3] - band, geo[2], geo[3])).convert("RGB")
        w, h = shot.size
        px = shot.load()
        rows = [[px[x, y] for x in range(w)] for y in range(h)]
        g = find_groove(rows, w)
        if g is None:
            raise OpError("unavailable", "VLC's seek bar is not visible")
        yi, x0, x1 = g
        frac = min(1.0, max(0.0, t / length))
        sx = geo[0] + x0 + frac * (x1 - x0)
        sy = geo[3] - band + yi
        rect = [int(round(sx)) - 3, sy, int(round(sx)) + 3, sy + 10]
        return {"summary": "Located %s on VLC's seek bar." % fmt_tc(t), "rect": rect, "visible": True,
                "_detail": {"groove": [geo[0] + x0, sy, geo[0] + x1, sy + 10], "length": length}}
    # the video picture: the biggest native child window of VLC (its video output)
    kids = [k for k in _tree(win["id"]) if k[0] != win["id"] and k[3] * k[4] > 0]
    vids = sorted([k for k in kids if k[4] < (geo[3] - geo[1]) - 30], key=lambda k: -k[3] * k[4])
    if not vids:
        raise OpError("unavailable", "VLC's video area was not found")
    _, vx, vy, vw, vh = vids[0]
    if "video_point" in anchor:
        p = anchor["video_point"]
        st = status()
        res = _video_size()
        if not res:
            raise OpError("unavailable", "the video's size is not known")
        sw, sh = res
        z = min(vw / float(sw), vh / float(sh))
        ox, oy = vx + (vw - sw * z) / 2.0, vy + (vh - sh * z) / 2.0
        cx, cy = ox + float(p[0]) * z, oy + float(p[1]) * z
        rect = [int(cx) - 3, int(cy) - 3, int(cx) + 3, int(cy) + 3]
    else:
        rect = [vx, vy, vx + vw, vy + vh]
    return {"summary": "Located VLC's video picture.", "rect": rect, "visible": True}


def _video_size():
    try:
        root = ET.fromstring(request("status.xml").strip().encode("utf-8"))
    except (ET.ParseError, OpError):
        return None
    for cat in root.findall("information/category"):
        for info in cat.findall("info"):
            if info.get("name") in ("Video resolution", "Resolution"):
                m = re.match(r"(\d+)x(\d+)", info.text or "")
                if m:
                    return int(m.group(1)), int(m.group(2))
    return None


@_op("vlc.snapshot", "read", internal=True)
def snapshot(a, ctx):
    """VLC's state for the checker and the state probe: what is open, where, how fast (never the agent)."""
    _begin()
    out = {"app": APP, "version": VERSION}
    try:
        st = status()
    except OpError as e:
        out.update(running=False, error=e.message, summary="VLC is not reachable.")
        return out
    out["running"] = True
    out["status"] = st
    try:
        out["playlist"] = playlist_items()
        it = current_item(st)
        out["current"] = uri_to_path(it["uri"]) if it else None
        out["exact_time"] = round(_now(st), 3) if out["current"] else None
    except OpError as e:
        out["playlist"] = {"error": e.message}
    win = vlc_window()
    out["window"] = win["title"] if win else None
    out["summary"] = "VLC is %s." % st["state"]
    return out


def _n(v):
    return ("%.3f" % float(v)).rstrip("0").rstrip(".") or "0"


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--wait-convert":
        plid = int(sys.argv[3]) if len(sys.argv) > 3 else -1
        timeout = float(sys.argv[4]) if len(sys.argv) > 4 else CONVERT_TIMEOUT_S
        sys.exit(wait_convert(sys.argv[2], plid, timeout))
    print("usage: vlc.py --wait-convert <output> <playlist id> [timeout s]  (the ops run through core.py)")
    sys.exit(2)
