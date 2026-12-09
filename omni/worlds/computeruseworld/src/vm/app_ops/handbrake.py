#!/usr/bin/env python3
# ComputerUseWorld handbrake backend (VM side): the HandBrake window shows the source and preset, HandBrakeCLI encodes
"""handbrake: the VM-side backend of the `handbrake` app (HandBrake 1.5.1 from Ubuntu 22.04: ghb and HandBrakeCLI).

Plain version. HandBrake has no live API: its window (ghb, GTK) cannot be driven from outside, and no MCP
server for it exists. Its own command-line encoder, HandBrakeCLI, is the same engine with the same presets.
So the tools do two things: the HandBrake window is (re)opened on the source and the preset the agent
chose (`ghb -d <source> -p <preset>`, both supported by ghb 1.5.1), so the screen shows the source's
title, duration, tracks and preview and the chosen preset; and the encode itself runs HandBrakeCLI with
that preset plus the agent's options, as a background job. Encodes wait for each other, one at a time,
like HandBrake's queue. The output file is the evidence the checker reads.

Analogy: the shop window shows the order form filled in; the work happens in the back room with the same
machine.

Decision (loop 1): the GUI is shown, for the source and the preset; the encode is not run by the GUI.
For an encode or a queued encode the window also shows where it goes, which part and how: "Save As" holds the
output's name, "To" its folder, "Range" the seconds encoded, the Dimensions tab a custom crop and the scaled size
(and the Summary tab's "Size" line with them), the Video tab the constant frame rate and the constant quality or the
average bitrate (set through the accessibility
bus, best effort, and through ghb's own preferences for the folder and the.mp4 extension). Not mirrored: an SRT
subtitle file and its burn-in (ghb imports one only through a GTK file chooser, which could not be driven reliably
from outside; loop 2 probe), and the window shows no progress bar while HandBrakeCLI works. The window is reopened
only when the source, the preset, the folder or the settings shown change; an encode that repeats the last one's
settings under another name only renames "Save As", so the window does not flash.

Ops for agent tools (tool `handbrake_<verb>`, op `handbrake.<verb>`):
 open_source encode (a job) add_to_queue start_queue (a job) stop_encode
The five follow the HandBrake window's own buttons: Open Source, Start (encode now), Add To Queue, Start Queue,
Stop. A queued encode waits until the queue is started, so "set it up but do not start it" is one call.
Ops for the harness and the checker (never agent tools):
 locate snapshot presets

Python >= 3.8, standard library only. Needs HandBrakeCLI, ghb, flock and wmctrl in the VM.
"""
import inspect
import json
import os
import re
import shlex
import signal
import subprocess
import time
from fractions import Fraction

try:
    from . import core
except ImportError:  # pragma: no cover
    core = None

VERSION = "handbrake_ops-0.3"
APP = "handbrake"
HOME = os.environ.get("CUW_HOME") or os.path.expanduser("~")
HB_CLI = os.environ.get("CUW_HANDBRAKE_CLI", "HandBrakeCLI")
GHB = os.environ.get("CUW_HANDBRAKE_GUI", "ghb")
STATE_PATH = os.environ.get("CUW_HANDBRAKE_STATE") or os.path.join(HOME, ".cuw", "handbrake_state.json")
QUEUE_LOCK = os.environ.get("CUW_HANDBRAKE_LOCK", "/tmp/cuw_handbrake_queue.lock")
GUI_WAIT_S = 10.0
GHB_PREFS = os.environ.get("CUW_GHB_PREFS") or os.path.join(HOME, ".config", "ghb", "preferences.json")
PREVIEW_COUNT = 30     # ghb's "number of previews": the Preview window's slider has this many stops (default 10)
MIRROR_WAIT_S = 10.0    # the whole mirror: the window scans the source before its Range and Save As settle
# close (5 s at most) + GUI_WAIT_S + MIRROR_WAIT_S stay below the 30 s OSWorld's /run_python gives one request
MEDIA_DIRS = ("Videos",)    # a bare name is read where the tool text says: the home folder or Videos, nothing else
VIDEO_EXT = (".mp4", ".m4v", ".mkv", ".webm")

# HandBrake 1.5.1's built-in presets (HandBrakeCLI --preset-list, read in the the owner test container), by the names
# its Presets menu shows. The live list is read from HandBrakeCLI when it runs; this one is the offline fallback.
PRESETS_151 = (
    "Very Fast 1080p30", "Very Fast 720p30", "Very Fast 576p25", "Very Fast 480p30",
    "Fast 1080p30", "Fast 720p30", "Fast 576p25", "Fast 480p30",
    "HQ 1080p30 Surround", "HQ 720p30 Surround", "HQ 576p25 Surround", "HQ 480p30 Surround",
    "Super HQ 1080p30 Surround", "Super HQ 720p30 Surround", "Super HQ 576p25 Surround", "Super HQ 480p30 Surround",
    "Discord Nitro Large 3-6 Minutes 1080p30", "Discord Nitro Medium 5-10 Minutes 720p30",
    "Discord Nitro Small 10-20 Minutes 480p30", "Discord Small 2 Minutes 360p30", "Discord Tiny 5 Minutes 240p30",
    "Gmail Large 3 Minutes 720p30", "Gmail Medium 5 Minutes 480p30", "Gmail Small 10 Minutes 288p30",
    "Vimeo YouTube HQ 2160p60 4K", "Vimeo YouTube HQ 1440p60 2.5K", "Vimeo YouTube HQ 1080p60",
    "Vimeo YouTube HQ 720p60", "Vimeo YouTube 720p30",
    "Amazon Fire 2160p60 4K HEVC Surround", "Amazon Fire 1080p30 Surround", "Amazon Fire 720p30",
    "Android 1080p30", "Android 720p30", "Android 576p25", "Android 480p30",
    "Apple 2160p60 4K HEVC Surround", "Apple 1080p60 Surround", "Apple 1080p30 Surround", "Apple 720p30 Surround",
    "Apple 540p30 Surround", "Chromecast 2160p60 4K HEVC Surround", "Chromecast 1080p60 Surround",
    "Chromecast 1080p30 Surround", "Playstation 2160p60 4K Surround", "Playstation 1080p30 Surround",
    "Playstation 720p30", "Playstation 540p30", "Roku 2160p60 4K HEVC Surround", "Roku 1080p30 Surround",
    "Roku 720p30 Surround", "Roku 576p25", "Roku 480p30", "Xbox 1080p30 Surround",
    "H.265 MKV 2160p60", "H.265 MKV 1080p30", "H.265 MKV 720p30", "H.265 MKV 576p25", "H.265 MKV 480p30",
    "H.264 MKV 2160p60", "H.264 MKV 1080p30", "H.264 MKV 720p30", "H.264 MKV 576p25", "H.264 MKV 480p30",
    "VP9 MKV 2160p60", "VP9 MKV 1080p30", "VP9 MKV 720p30", "VP9 MKV 576p25", "VP9 MKV 480p30",
    "VP8 MKV 1080p30", "VP8 MKV 720p30", "VP8 MKV 576p25", "VP8 MKV 480p30",
    "Production Max", "Production Standard", "Production Proxy 1080p", "Production Proxy 540p",
)
# The frame rates HandBrake's Video tab lists (Framerate), as numbers; the window shows "25 (PAL Film/Video)" etc.
FRAME_RATES = ("5", "10", "12", "15", "20", "23.976", "24", "25", "29.97", "30", "48", "50", "59.94", "60", "72", "75",
               "90", "100", "120")

# presets that need hardware this VM does not have
HARDWARE_ONLY = re.compile(r"NVENC|QSV|VCN|\bMF\b")


def _err(code, message, effect="none"):
    if core is not None:
        return core.OpError(code, message, effect=effect)
    e = Exception(message)
    e.code, e.message, e.effect = code, message, effect
    return e


def _sh(argv, timeout=10.0):
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    try:
        p = subprocess.run(list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, env=env,
                           universal_newlines=True)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", "%s is not installed" % argv[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


# ============================================================================================== state
def load_state():
    try:
        with open(STATE_PATH) as f:
            st = json.load(f)
            return st if isinstance(st, dict) else {}
    except (IOError, OSError, ValueError):
        return {}


def save_state(st):
    d = os.path.dirname(STATE_PATH)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE_PATH)


# ============================================================================================== arguments
def parse_seconds(value, what):
    """Seconds from a number, '12.5', '01:05', '00:01:05.250' or '00:01:05:12' (frames read at 30 fps)."""
    if isinstance(value, bool):
        raise _err("bad_argument", "%s must be a time such as 00:01:05 or 65" % what)
    if isinstance(value, (int, float)):
        if value < 0:
            raise _err("bad_argument", "%s must not be negative" % what)
        return Fraction(str(value))
    s = str(value).strip()
    parts = s.split(":")
    try:
        if len(parts) == 4:
            h, m, sec, fr = (int(p) for p in parts)
            return Fraction(h * 3600 + m * 60 + sec) + Fraction(fr, 30)
        if len(parts) > 4 or not s:
            raise ValueError
        total = Fraction(0)
        for i, p in enumerate(reversed(parts)):
            total += Fraction(p) * (60 ** i)
        if total < 0:
            raise ValueError
        return total
    except (ValueError, ZeroDivisionError):
        raise _err("bad_argument", "%s %r is not a time such as 00:01:05 or 65" % (what, value))


def fmt_hms(secs):
    secs = float(secs)
    h = int(secs // 3600)
    m = int((secs - h * 3600) // 60)
    s = secs - h * 3600 - m * 60
    return "%02d:%02d:%06.3f" % (h, m, s)


def resolve_file(name, must_exist=True):
    if not isinstance(name, str) or not name.strip():
        raise _err("bad_argument", "name the file")
    name = os.path.expanduser(name.strip())
    if os.path.isabs(name):
        if must_exist and not os.path.isfile(name):
            raise _err("not_found", "there is no file %s" % name)
        return name
    found = []
    for d in [HOME] + [os.path.join(HOME, x) for x in MEDIA_DIRS]:
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.path.realpath(p) not in found:
            found.append(os.path.realpath(p))
    if not must_exist:
        return os.path.join(HOME, "Videos", name)
    if not found:
        raise _err("not_found", "no file named %s in the home folder or Videos; give the full path" % name)
    if len(found) > 1:
        raise _err("ambiguous", "more than one file is named %s; give the full path" % name)
    return found[0]


_PRESET_CACHE = {}


def preset_names(sh=None):
    """The preset names HandBrakeCLI knows (cached per process), or the 1.5.1 list when it cannot be run."""
    if "names" in _PRESET_CACHE:
        return _PRESET_CACHE["names"]
    rc, out, err = (sh or _sh)([HB_CLI, "--preset-list"], timeout=20.0)
    names = []
    for line in (out + "\n" + err).splitlines():
        m = re.match(r"^ {4}(\S.*?)\s*$", line)
        if m and not line.startswith("     ") and not m.group(1).endswith("/"):
            names.append(m.group(1))
    _PRESET_CACHE["names"] = tuple(names) if rc == 0 and names else PRESETS_151
    return _PRESET_CACHE["names"]


def canonical_preset(name, names):
    if not isinstance(name, str) or not name.strip():
        raise _err("bad_argument", "name a preset, for example Fast 1080p30")
    want = " ".join(name.replace(">", " > ").split()).lower()
    want = want.split(" > ")[-1]  # "Official > General > Fast 720p30" names the leaf
    for n in names:
        if n.lower() == want:
            if HARDWARE_ONLY.search(n):
                raise _err("app_error", "the preset %s needs a graphics card this computer does not have" % n)
            return n
    close = [n for n in names if want in n.lower()]
    hint = (": did you mean %s?" % ", ".join(close[:3])) if close else ""
    raise _err("not_found", "HandBrake has no preset named %s%s" % (name, hint))


def parse_crop(value):
    """[top, bottom, left, right] in pixels from "140 140 0 0", "140,140,0,0" or a list; None when not given."""
    if value in (None, ""):
        return None
    parts = list(value) if isinstance(value, (list, tuple)) else [x for x in re.split(r"[\s,;:]+", str(value).strip())
                                                                  if x]
    try:
        nums = [int(x) for x in parts]
    except (TypeError, ValueError):
        nums = []
    if len(nums) != 4 or any(n < 0 or n > 4000 for n in nums):
        raise _err("bad_argument",
                   "crop is four numbers of pixels: top, bottom, left and right, for example 140 140 0 0")
    return [n - n % 2 for n in nums]


def parse_rate(value):
    """A frame rate as the Video tab lists it ("25", "29.97"), or None."""
    if value in (None, ""):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        f = None
    hit = [r for r in FRAME_RATES if f is not None and abs(float(r) - f) < 0.005]
    if not hit:
        raise _err("bad_argument", "frame_rate is one of %s" % ", ".join(FRAME_RATES))
    return hit[0]


def encode_argv(source, dest, preset, start=None, end=None, width=None, height=None, quality_rf=None,
                video_bitrate_kbps=None, subtitle_file=None, burn_subtitles=False, crop=None, frame_rate=None):
    """HandBrakeCLI's command line for one encode (the preset first, then the options that change it)."""
    argv = [HB_CLI, "-i", source, "-o", dest, "--preset", preset]
    c = parse_crop(crop)
    if c is not None:
        argv += ["--crop", "%d:%d:%d:%d" % tuple(c)]
    r = parse_rate(frame_rate)
    if r is not None:
        argv += ["--rate", r, "--cfr"]
    a = parse_seconds(start, "start") if start not in (None, "") else None
    b = parse_seconds(end, "end") if end not in (None, "") else None
    if a is not None and b is not None and b <= a:
        raise _err("bad_argument", "the end must come after the start")
    if a is not None and a > 0:
        argv += ["--start-at", "seconds:%s" % _num(a)]
    if b is not None:
        argv += ["--stop-at", "seconds:%s" % _num(b - (a or 0))]
    for v, flag, what in ((width, "--width", "width"), (height, "--height", "height")):
        if v not in (None, ""):
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise _err("bad_argument", "%s is a number of pixels" % what)
            if not 16 <= n <= 7680:
                raise _err("bad_argument", "%s must be from 16 to 7680 pixels" % what)
            argv += [flag, str(n - n % 2)]
    if quality_rf not in (None, "") and video_bitrate_kbps not in (None, ""):
        raise _err("bad_argument", "give a quality or a bitrate, not both")
    if quality_rf not in (None, ""):
        try:
            q = float(quality_rf)
        except (TypeError, ValueError):
            raise _err("bad_argument", "quality_rf is a number, for example 22")
        if not 0 <= q <= 51:
            raise _err("bad_argument", "quality_rf must be from 0 to 51")
        argv += ["--quality", ("%g" % q)]
    if video_bitrate_kbps not in (None, ""):
        try:
            kb = int(video_bitrate_kbps)
        except (TypeError, ValueError):
            raise _err("bad_argument", "video_bitrate_kbps is a whole number, for example 1500")
        if not 50 <= kb <= 200000:
            raise _err("bad_argument", "video_bitrate_kbps must be from 50 to 200000")
        argv += ["--vb", str(kb)]
    if subtitle_file:
        argv += ["--srt-file", subtitle_file, "--srt-lang", "eng"]
        if burn_subtitles:
            argv += ["--srt-burn"]
        else:
            argv += ["--srt-default"]
    elif burn_subtitles:
        raise _err("bad_argument", "burn_subtitles needs a subtitle_file")
    return argv


def _num(fr):
    f = float(fr)
    return ("%.3f" % f).rstrip("0").rstrip(".")


def _secs(value):
    """Seconds as a float for the window's Range, or None (the arguments were already checked)."""
    if value in (None, ""):
        return None
    try:
        return float(parse_seconds(value, "time"))
    except Exception:
        return None


# ============================================================================================== the window
class HandBrakeGui(object):
    def __init__(self, sh=None):
        self.sh = sh or _sh

    def windows(self):
        rc, out, _ = self.sh(["wmctrl", "-l", "-x", "-p", "-G"])
        wins = []
        if rc != 0:
            return wins
        for line in out.splitlines():
            parts = line.split(None, 9)
            if len(parts) < 9:
                continue
            wins.append({"id": parts[0], "pid": int(parts[2]) if parts[2].isdigit() else 0,
                         "rect": [int(v) for v in parts[3:7]], "wm_class": parts[7],
                         "title": parts[9] if len(parts) > 9 else ""})
        return wins

    def main_windows(self):
        return [w for w in self.windows() if w["title"] == "HandBrake" and "ghb" in w["wm_class"].lower()]

    def close(self):
        """Close HandBrake windows this backend opened (by pid), then any ghb left; wait for the process to end, so
 it has written its preferences before ours are set."""
        pids = []
        for w in self.main_windows():
            if w["pid"] > 0:
                pids.append(w["pid"])
                try:
                    os.kill(w["pid"], signal.SIGTERM)
                except OSError:
                    pass
        deadline = time.time() + 5.0
        while self.main_windows() and time.time() < deadline:
            time.sleep(0.1)
        for pid in pids:
            while time.time() < deadline:
                try:
                    os.kill(pid, 0)
                except OSError:
                    break
                time.sleep(0.1)

    def show(self, source, preset=None, dest=None, key=None):
        """(Re)open HandBrake on the source with the preset, and wait for its window. With `dest`, ghb's own
 preferences put that folder in "To" (destination_dir); MP4 names keep the.mp4 HandBrakeCLI writes.
 With `key` (what the window was last made to show), an open window that already shows it is kept: returns
 False then, True when the window was (re)opened."""
        if key is not None and self.main_windows() and load_state().get("gui") == key:
            return False
        self.close()
        set_ghb_prefs(os.path.dirname(dest) if dest else None)
        argv = [GHB, "-d", source]
        if preset:
            argv += ["-p", preset]
        env = dict(os.environ)
        env.setdefault("DISPLAY", ":0")
        try:
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             env=env, close_fds=True, start_new_session=True)
        except OSError as e:
            raise _err("unavailable", "HandBrake could not be started: %s" % e)
        deadline = time.time() + GUI_WAIT_S
        while time.time() < deadline:
            wins = self.main_windows()
            if wins:
                if os.environ.get("CUW_HANDBRAKE_MAXIMIZE", "1") == "1":
                    self.sh(["wmctrl", "-i", "-r", wins[0]["id"], "-b", "add,maximized_vert,maximized_horz"])
                st = load_state()
                st["gui"] = key
                save_state(st)
                return True
            time.sleep(0.2)
        raise _err("timeout", "the HandBrake window did not open", effect="unknown")

    def mirror(self, dest, start=None, end=None, atspi=None, settings=None, name_only=False):
        """Show the encode's output name in "Save As", its seconds in "Range", and its size and quality in their
 tabs (best effort, never fails an op). name_only: the window already shows the rest."""
        try:
            return mirror_window(dest, start, end, atspi=atspi, settings=settings, name_only=name_only)
        except Exception as e:  # the accessibility bus is a convenience here, the encode does not depend on it
            return {"mirrored": False, "why": "%s: %s" % (type(e).__name__, e)}

    def preview_rect(self, atspi=None):
        try:
            return preview_rect(atspi=atspi)
        except Exception:
            return None


def set_ghb_prefs(dest_dir=None, path=None):
    """ghb's preferences before it starts: "To" shows dest_dir (destination_dir) and an MP4 is named.mp4 (UseM4v
 off, as HandBrakeCLI writes what it is told). Other preferences are kept."""
    path = path or GHB_PREFS
    try:
        with open(path) as f:
            doc = json.load(f)
    except (IOError, OSError, ValueError):
        doc = {}
    prefs = doc.setdefault("Preferences", {})
    changed = False
    if prefs.get("UseM4v") is not False:
        prefs["UseM4v"] = False
        changed = True
    if prefs.get("preview_count") != PREVIEW_COUNT:      # the Preview window's position slider: 30 stops, not 10
        prefs["preview_count"] = PREVIEW_COUNT
        changed = True
    if dest_dir and prefs.get("destination_dir") != dest_dir:
        prefs["destination_dir"] = dest_dir
        changed = True
    if changed:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(doc, f, indent=4)
            os.replace(tmp, path)
        except (IOError, OSError):
            return False
    return True


def _ghb_app(atspi):
    for a in atspi.Registry.getDesktop(0):
        if a is not None and (a.name or "").lower() in ("ghb", "handbrake"):
            return a
    return None


def _all(node, pred, depth, out):
    if depth < 0 or node is None:
        return out
    try:
        if pred(node):
            out.append(node)
        for i in range(node.childCount):
            _all(node.getChildAtIndex(i), pred, depth - 1, out)
    except Exception:
        pass
    return out


def _shown(node, atspi):
    try:
        e = node.queryComponent().getExtents(atspi.DESKTOP_COORDS)
        return e.width > 1 and e.height > 1 and e.x > -10000
    except Exception:
        return False


def _menu_pick(combo, item):
    """Select a combo box's menu item by its name (AtkSelection on GtkComboBox)."""
    menu = combo.getChildAtIndex(0) if combo.childCount else None
    if menu is None:
        return False
    names = [(menu.getChildAtIndex(i).name or "").strip() for i in range(menu.childCount)]
    if item not in names:
        return False
    return bool(combo.querySelection().selectChild(names.index(item)))


def _range_spins(rng, atspi):
    par = rng.parent
    spins = [par.getChildAtIndex(i) for i in range(par.childCount)
             if par.getChildAtIndex(i).getRoleName() == "spin button"]
    return [x for x in spins if _shown(x, atspi)]


def _set_range(rng, atspi, start, end, deadline):
    """Range to "Seconds:" and its two spin buttons to start and end; checked, and done again when ghb resets it
 (it re-applies the title's settings for a moment after a scan). [start, end] as the window shows them, or None."""
    for _ in range(3):
        if time.time() >= deadline:
            break
        if "Seconds:" not in (rng.name or ""):
            _menu_pick(rng, "Seconds:")
        spins, until = [], min(deadline, time.time() + 2.0)
        while time.time() < until:
            spins = _range_spins(rng, atspi)
            if "Seconds:" in (rng.name or "") and len(spins) >= 2 and spins[1].queryValue().maximumValue > 1.5:
                break
            time.sleep(0.1)
        else:
            continue
        a_, b_ = spins[0].queryValue(), spins[1].queryValue()
        if end is not None:
            b_.currentValue = min(float(end), b_.maximumValue)
        a_.currentValue = float(start or 0)
        if end is not None:     # an end below the old start was clamped: set it again
            b_.currentValue = min(float(end), b_.maximumValue)
        time.sleep(0.3)
        got = [a_.currentValue, b_.currentValue]
        if "Seconds:" in (rng.name or "") and abs(got[0] - float(start or 0)) < 0.05 and (
                end is None or abs(got[1] - min(float(end), b_.maximumValue)) < 0.05):
            return got
    return None


def _click(node):
    act = node.queryAction()
    names = [act.getName(i).lower() for i in range(act.nActions)]
    idx = next((i for i, n in enumerate(names) if n in ("click", "press", "activate", "toggle")), 0)
    act.doAction(idx)


def _tab(app, atspi, name):
    tabs = _all(app, lambda n: n.getRoleName() == "radio button" and n.name == name, 30, [])
    if not tabs:
        return False
    _click(tabs[0])
    time.sleep(0.4)
    return True


def _ext(node, atspi):
    e = node.queryComponent().getExtents(atspi.DESKTOP_COORDS)
    return e.x, e.y, e.width, e.height


def _row_spins(panel, label, atspi):
    """The spin buttons on the same row as a label, left to right."""
    labs = _all(panel, lambda n: n.getRoleName() == "label" and n.name == label, 10, [])
    if not labs:
        return []
    y = _ext(labs[0], atspi)[1]
    spins = [n for n in _all(panel, lambda n: n.getRoleName() == "spin button", 10, []) if _ext(n, atspi)[1] == y]
    return sorted(spins, key=lambda n: _ext(n, atspi)[0])


def _set_dimensions(app, atspi, width, height):
    """Dimensions tab: Optimal Size off, then the Scaled Size the encode asks for (HandBrakeCLI's --width and
 --height keep what is not given, as ghb does). [width, height] as shown, or None."""
    if not _tab(app, atspi, "Dimensions"):
        return None
    pans = _all(app, lambda n: n.getRoleName() == "panel" and n.name == "Resolution & Scaling", 30, [])
    if not pans:
        return None
    pan = pans[0]
    opt = _all(pan, lambda n: n.getRoleName() == "check box" and n.name == "Optimal Size", 10, [])
    if opt and opt[0].getState().contains(atspi.STATE_CHECKED):
        _click(opt[0])
        time.sleep(0.3)
    spins = _row_spins(pan, "Scaled Size:", atspi)
    if len(spins) < 2:
        return None
    if width not in (None, ""):
        spins[0].queryValue().currentValue = float(int(width) - int(width) % 2)
    if height not in (None, ""):
        spins[1].queryValue().currentValue = float(int(height) - int(height) % 2)
    time.sleep(0.3)
    return [int(spins[0].queryValue().currentValue), int(spins[1].queryValue().currentValue)]


def _set_quality(app, atspi, quality_rf, bitrate):
    """Video tab: Constant Quality with its slider, or Bitrate (kbps) with its box. What is shown, or None."""
    if not _tab(app, atspi, "Video"):
        return None
    radios = {n.name.strip(): n for n in _all(app, lambda n: n.getRoleName() == "radio button" and (
        n.name or "").strip() in ("Constant Quality:", "Bitrate (kbps):"), 30, [])}
    if quality_rf not in (None, "") and "Constant Quality:" in radios:
        r = radios["Constant Quality:"]
        _click(r)
        par = r.parent
        sl = [par.getChildAtIndex(i) for i in range(par.childCount) if par.getChildAtIndex(i).getRoleName() == "slider"]
        if not sl:
            return None
        sl[0].queryValue().currentValue = float(quality_rf)
        time.sleep(0.2)
        return {"quality_rf": sl[0].queryValue().currentValue}
    if bitrate not in (None, "") and "Bitrate (kbps):" in radios:
        r = radios["Bitrate (kbps):"]
        _click(r)
        par = r.parent
        sp = [par.getChildAtIndex(i) for i in range(par.childCount)
              if par.getChildAtIndex(i).getRoleName() == "spin button"]
        if not sp:
            return None
        sp[0].queryValue().currentValue = float(bitrate)
        time.sleep(0.2)
        return {"video_bitrate_kbps": sp[0].queryValue().currentValue}
    return None


def _set_crop(app, atspi, crop):
    """Dimensions tab: Cropping set to Custom, then Top, Bottom, Left and Right (four unlabelled spin buttons laid
 out as a cross: top above, bottom below, left and right between). [top, bottom, left, right] as shown, or None."""
    if not _tab(app, atspi, "Dimensions"):
        return None
    pans = _all(app, lambda n: n.getRoleName() == "panel" and n.name == "Orientation & Cropping", 30, [])
    if not pans:
        return None
    pan = pans[0]
    lab = _all(pan, lambda n: n.getRoleName() == "label" and n.name == "Cropping:", 10, [])
    if not lab:
        return None
    y = _ext(lab[0], atspi)[1]
    combo = [n for n in _all(pan, lambda n: n.getRoleName() == "combo box", 10, []) if _ext(n, atspi)[1] == y]
    if not combo or not _menu_pick(combo[0], "Custom"):
        return None
    time.sleep(0.3)
    spins = _all(pan, lambda n: n.getRoleName() == "spin button", 10, [])
    if len(spins) != 4:
        return None
    ext = [(_ext(n, atspi), n) for n in spins]
    by_y = sorted(ext, key=lambda e: e[0][1])
    top, bottom = by_y[0][1], by_y[-1][1]
    mid = sorted(by_y[1:3], key=lambda e: e[0][0])
    left, right = mid[0][1], mid[1][1]
    for node, v in zip((top, bottom, left, right), crop):
        node.queryValue().currentValue = float(v)
    time.sleep(0.3)
    return [int(n.queryValue().currentValue) for n in (top, bottom, left, right)]


def _set_rate(app, atspi, rate):
    """Video tab: the Framerate list on the rate, and Constant Framerate. The rate as shown, or None."""
    if not _tab(app, atspi, "Video"):
        return None
    lab = _all(app, lambda n: n.getRoleName() == "label" and n.name == "Framerate:", 30, [])
    if not lab:
        return None
    par = lab[0].parent
    kids = [par.getChildAtIndex(i) for i in range(par.childCount)]
    combo = [k for k in kids if k.getRoleName() == "combo box"]
    if not combo:
        return None
    menu = combo[0].getChildAtIndex(0) if combo[0].childCount else None
    names = [(menu.getChildAtIndex(i).name or "") for i in range(menu.childCount)] if menu is not None else []
    hit = [k for k, n in enumerate(names) if n.split(" ")[0] == rate]
    if not hit or not combo[0].querySelection().selectChild(hit[0]):
        return None
    cfr = [k for k in kids if k.getRoleName() == "radio button" and k.name == "Constant Framerate"]
    if cfr:
        _click(cfr[0])
    time.sleep(0.3)
    return (combo[0].name or "").strip().split(" ")[0] or rate


def mirror_window(dest, start=None, end=None, atspi=None, settle_s=0.8, settings=None, name_only=False):
    if atspi is None:
        import pyatspi as atspi
    deadline = time.time() + MIRROR_WAIT_S
    settled_by = deadline - 3.0     # leaves the Range its few seconds
    save = rng = None
    while time.time() < settled_by:
        app = _ghb_app(atspi)
        if app is not None:
            labels = _all(app, lambda n: n.getRoleName() == "label" and n.name == "Save As:", 30, [])
            scanning = _all(app, lambda n: n.getRoleName() == "label" and n.name == "Scanning ...", 30, [])
            rngs = _all(app, lambda n: n.getRoleName() == "combo box" and
                        re.search(r"Chapters:|Seconds:|Frames:", n.name or ""), 30, [])
            if labels and rngs and not any(_shown(x, atspi) for x in scanning):
                par = labels[0].parent
                save = next((par.getChildAtIndex(i) for i in range(par.childCount)
                             if par.getChildAtIndex(i).getRoleName() == "text"), None)
                rng = rngs[0]
                if save is not None:
                    break
        time.sleep(0.25)
    if save is None:
        return {"mirrored": False, "why": "the HandBrake window did not settle"}
    out = {"mirrored": True}
    settings = settings or {}
    if not name_only:
        time.sleep(settle_s)        # ghb applies the scanned title's settings just after the scan ends
        if start is not None or end is not None:
            out["range"] = _set_range(rng, atspi, start, end, deadline)
            if out["range"] is None:
                out["mirrored"] = False
        app = _ghb_app(atspi)
        if app is not None and settings.get("crop") is not None:
            out["crop"] = _set_crop(app, atspi, settings["crop"])     # before the size: a crop changes it
            if out["crop"] is None:
                out["mirrored"] = False
        if app is not None and (settings.get("width") not in (None, "") or settings.get("height") not in (None, "")):
            out["size"] = _set_dimensions(app, atspi, settings.get("width"), settings.get("height"))
            if out["size"] is None:
                out["mirrored"] = False
        if app is not None and (settings.get("quality_rf") not in (None, "") or
                                settings.get("video_bitrate_kbps") not in (None, "")):
            q = _set_quality(app, atspi, settings.get("quality_rf"), settings.get("video_bitrate_kbps"))
            if q is None:
                out["mirrored"] = False
            else:
                out.update(q)
        if app is not None and settings.get("frame_rate") is not None:
            out["frame_rate"] = _set_rate(app, atspi, settings["frame_rate"])
            if out["frame_rate"] is None:
                out["mirrored"] = False
        if app is not None and any(k in out for k in ("size", "quality_rf", "video_bitrate_kbps", "crop",
                                                      "frame_rate")):
            _tab(app, atspi, "Summary")     # the Summary tab holds the preview and its "Size" line
    else:
        out["kept"] = True
    name = os.path.basename(dest)
    for _ in range(3):          # ghb renames the output on some changes; set it after them, and check
        save.queryEditableText().setTextContents(name)
        time.sleep(0.15)
        out["save_as"] = save.queryText().getText(0, -1)
        if out["save_as"] == name:
            break
    if out["save_as"] != name:
        out["mirrored"] = False
    return out


def preview_rect(atspi=None):
    """The preview picture's rectangle on screen [x0, y0, x1, y1] (the Summary tab's image), or None."""
    if atspi is None:
        import pyatspi as atspi
    app = _ghb_app(atspi)
    if app is None:
        return None
    best, area = None, 0
    for n in _all(app, lambda n: n.getRoleName() in ("icon", "image"), 30, []):
        if not _shown(n, atspi):
            continue
        e = n.queryComponent().getExtents(atspi.DESKTOP_COORDS)
        x, y, w, h = e.x, e.y, e.width, e.height
        try:
            # GTK reports the widget's origin as the image's; the picture is centred in the widget
            iw, ih = n.queryImage().getImageSize()
            if 0 < iw <= w and 0 < ih <= h:
                x, y, w, h = x + (w - iw) // 2, y + (h - ih) // 2, iw, ih
        except Exception:
            pass
        if w * h > area and w > 100 and h > 60:
            best, area = [x, y, x + w, y + h], w * h
    return best


GUI = HandBrakeGui()


# ============================================================================================== op bodies
def do_open_source(a, gui=None):
    gui = gui or GUI
    src = resolve_file(a.get("file"))
    if os.path.splitext(src)[1].lower() not in VIDEO_EXT + (".mov", ".avi", ".mpg", ".ts", ".mts", ".m2ts"):
        raise _err("bad_argument", "HandBrake opens video files; %s is not one" % os.path.basename(src))
    gui.show(src, load_state().get("preset"))
    st = load_state()           # show records what the window shows
    st["gui"] = None            # opened on the source and preset only: the next encode mirrors everything
    st["source"] = src
    save_state(st)
    return {"summary": "Opened %s as the source in HandBrake." % os.path.basename(src),
            "source": os.path.basename(src), "_detail": {"path": src}}


def _job_from_args(a, names=None):
    """(source, destination, preset, HandBrakeCLI argv) for one encode, checked as the window checks them."""
    st = load_state()
    src = resolve_file(a["source"]) if a.get("source") else st.get("source")
    if not src:
        raise _err("not_found", "HandBrake has no source open")
    if not os.path.isfile(src):
        raise _err("not_found", "the source %s is gone" % src)
    dest = resolve_file(a.get("destination"), must_exist=False)
    if not os.path.splitext(dest)[1]:
        dest += ".mp4"
    if os.path.splitext(dest)[1].lower() not in VIDEO_EXT:
        raise _err("bad_argument", "the output file ends in .mp4, .m4v, .mkv or .webm")
    if not os.path.isdir(os.path.dirname(dest)):
        raise _err("not_found", "the folder %s does not exist" % os.path.dirname(dest))
    if os.path.realpath(dest) == os.path.realpath(src):
        raise _err("bad_argument", "the output file must not be the source")
    preset = canonical_preset(a.get("preset"), names or preset_names())
    sub = resolve_file(a["subtitle_file"]) if a.get("subtitle_file") else None
    argv = encode_argv(src, dest, preset, a.get("start"), a.get("end"), a.get("width"), a.get("height"),
                       a.get("quality_rf"), a.get("video_bitrate_kbps"), sub, bool(a.get("burn_subtitles")),
                       a.get("crop"), a.get("frame_rate"))
    return src, dest, preset, argv


def _receipt(jid, summary, **extra):
    if core is not None:
        r = core.job_receipt(jid, summary)
    else:
        r = {"summary": summary, "id": jid, "state": "running", "_detail": {}}
    detail = extra.pop("_detail", {})
    r["_detail"].update(detail)
    r.update(extra)
    return r


WINDOW_KEYS = ("start", "end", "width", "height", "quality_rf", "video_bitrate_kbps", "crop", "frame_rate")


def _show_and_mirror(gui, src, preset, dest, a):
    """Open (or keep) the window on the source and preset, then mirror the encode's settings into it."""
    shown = {k: a.get(k) for k in WINDOW_KEYS if a.get(k) not in (None, "")}
    if "crop" in shown:                 # compared as the window shows them: 25 and "25" are one frame rate
        shown["crop"] = parse_crop(shown["crop"])
    if "frame_rate" in shown:
        shown["frame_rate"] = parse_rate(shown["frame_rate"])
    key = {"source": src, "preset": preset, "dir": os.path.dirname(dest), "settings": shown}
    if "key" in inspect.signature(gui.show).parameters:
        opened = gui.show(src, preset, dest=dest, key=key)
    else:                   # a window without reuse (older fakes)
        opened = gui.show(src, preset, dest=dest)
    if "settings" not in inspect.signature(gui.mirror).parameters:
        return gui.mirror(dest, _secs(a.get("start")), _secs(a.get("end")))
    settings = {k: a.get(k) for k in ("width", "height", "quality_rf", "video_bitrate_kbps")}
    if a.get("crop") not in (None, ""):
        settings["crop"] = parse_crop(a.get("crop"))
    if a.get("frame_rate") not in (None, ""):
        settings["frame_rate"] = parse_rate(a.get("frame_rate"))
    return gui.mirror(dest, _secs(a.get("start")), _secs(a.get("end")), settings=settings,
                      name_only=opened is False)


def do_encode(a, ctx=None, gui=None, names=None):
    gui = gui or GUI
    src, dest, preset, argv = _job_from_args(a, names)
    if ctx is None:
        return {"summary": "Encode prepared.", "_detail": {"argv": argv}}
    if os.path.exists(dest):
        os.remove(dest)  # HandBrake replaces an existing output
    shown = _show_and_mirror(gui, src, preset, dest, a)
    st = load_state()
    st.update(source=src, preset=preset)
    save_state(st)
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    # flock: one encode at a time, like HandBrake's queue
    jid = ctx.start_job("handbrake-encode", ["flock", QUEUE_LOCK] + argv, cwd=os.path.dirname(dest), env=env,
                        outputs=[dest])
    st = load_state()
    st.setdefault("jobs", []).append({"id": jid, "dests": [dest]})
    save_state(st)
    return _receipt(jid, "Encoding %s to %s with %s." % (os.path.basename(src), os.path.basename(dest), preset),
                    file=os.path.basename(dest), _detail={"job": jid, "argv": argv, "path": dest, "window": shown})


def do_add_to_queue(a, gui=None, names=None):
    gui = gui or GUI
    src, dest, preset, argv = _job_from_args(a, names)
    st = load_state()
    queue = st.get("queue") or []
    if any(os.path.realpath(q["dest"]) == os.path.realpath(dest) for q in queue):
        raise _err("bad_argument", "the queue already has an encode to %s" % os.path.basename(dest))
    shown = _show_and_mirror(gui, src, preset, dest, a)
    st = load_state()
    queue.append({"source": src, "dest": dest, "preset": preset, "argv": argv})
    st.update(source=src, preset=preset, queue=queue)
    save_state(st)
    return {"summary": "Added the encode of %s to %s with %s to the queue; %d waiting, not started." % (
        os.path.basename(src), os.path.basename(dest), preset, len(queue)), "file": os.path.basename(dest),
        "waiting": len(queue), "_detail": {"argv": argv, "path": dest, "window": shown}}


def queue_script(items, lock=None):
    """One shell script that encodes the queued items in order, each under the queue lock, going on after a
 failure as HandBrake's queue does, and exiting non-zero when any failed."""
    lock = lock or QUEUE_LOCK
    lines = ["rc=0"]
    for it in items:
        lines.append("rm -f %s" % shlex.quote(it["dest"]))
        lines.append("flock %s %s || rc=1" % (shlex.quote(lock), " ".join(shlex.quote(x) for x in it["argv"])))
    lines.append("exit $rc")
    return "\n".join(lines)


def do_start_queue(a, ctx=None):
    st = load_state()
    queue = st.get("queue") or []
    if not queue:
        raise _err("not_found", "the queue is empty")
    script = queue_script(queue)
    if ctx is None:
        return {"summary": "Queue prepared.", "_detail": {"script": script}}
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    dests = [q["dest"] for q in queue]
    jid = ctx.start_job("handbrake-queue", ["/bin/sh", "-c", script], cwd=os.path.dirname(dests[0]), env=env,
                        outputs=dests)
    st = load_state()
    st.setdefault("jobs", []).append({"id": jid, "dests": dests})
    st["queue"] = []
    save_state(st)
    return _receipt(jid, "Started the queue: %d encode%s, one at a time." % (len(dests), "" if len(dests) == 1
                                                                               else "s"),
                    _detail={"job": jid, "paths": dests})


def _complete_media(path):
    """True when the file is a finished media file (an encode cut short has no index and fails to open)."""
    ffprobe = "/opt/shotcut/Shotcut.app/ffprobe" if os.path.exists("/opt/shotcut/Shotcut.app/ffprobe") else "ffprobe"
    rc, out, _ = _sh([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                     timeout=15.0)
    return rc == 0 and bool(out.strip())


def do_stop_encode(a, ctx=None, complete=None):
    complete = complete or _complete_media
    st = load_state()
    jobs = st.get("jobs") or []
    stopped = []
    for j in jobs:
        if ctx is None:
            break
        try:
            js = ctx.dispatcher.job(j["id"])
        except Exception:
            continue
        if js.get("state") == "running":
            ctx.dispatcher.cancel_job(j["id"])
            stopped.append(j)
    if not stopped:
        raise _err("not_found", "no encode is running")
    deleted = []
    for j in stopped:
        for _ in range(50):
            try:
                if ctx.dispatcher.job(j["id"]).get("state") == "running":
                    time.sleep(0.1)
                    continue
            except Exception:
                pass
            break
        for d in j.get("dests") or [j.get("dest")]:
            try:
                if d and os.path.exists(d) and not complete(d):
                    os.remove(d)
                    deleted.append(os.path.basename(d))
            except OSError:
                pass
    st = load_state()
    ids = set(j["id"] for j in stopped)
    st["jobs"] = [j for j in st.get("jobs") or [] if j["id"] not in ids]
    save_state(st)
    if deleted:
        return {"summary": "Stopped encoding; the unfinished file was deleted." if len(deleted) == 1 else
                "Stopped encoding; %d unfinished files were deleted." % len(deleted), "_detail": {"deleted": deleted}}
    return {"summary": "Stopped encoding.", "_detail": {"deleted": []}}


def _probe_source(path):
    """(duration s, 'WxH', video codec) of a source file by ffprobe; None where unknown."""
    rc, out, _ = _sh(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                      "stream=width,height,codec_name:format=duration", "-of", "json", path], timeout=10)
    try:
        d = json.loads(out)
        stream = (d.get("streams") or [{}])[0]
        dur = float((d.get("format") or {}).get("duration"))
        return dur, "%dx%d" % (stream["width"], stream["height"]), stream.get("codec_name")
    except (ValueError, KeyError, TypeError, IndexError):
        return None, None, None


def do_properties(a, gui=None):
    """Source and destination: the source's full path and folder, duration and size, the chosen preset, and the
 destinations of queued and started encodes. Reads only (properties tool)."""
    st = load_state()
    src = st.get("source")
    parts = []
    if src and os.path.isfile(src):
        dur, size, codec = _probe_source(src)
        bits = ["Source %s, in the folder %s" % (src, os.path.dirname(src))]
        if dur:
            bits.append("duration %s" % fmt_hms(dur))
        if size:
            bits.append("%s %s" % (size, codec or "video"))
        parts.append(", ".join(bits[:1]) + "".join("; " + b for b in bits[1:]))
    else:
        parts.append("No source is open")
    parts.append("preset %s" % st["preset"] if st.get("preset") else "no preset chosen yet")
    queue = st.get("queue") or []
    if queue:
        parts.append("queued: " + ", ".join(q["dest"] for q in queue if q.get("dest")))
    dests = []
    for j in st.get("jobs") or []:
        for d in j.get("dests") or []:
            if d not in dests:
                dests.append(d)
    if dests:
        parts.append("encodes sent to: " + ", ".join(dests))
    return {"summary": "HandBrake properties. " + "; ".join(parts) + "."}


def _preview_frame(atspi):
    """The accessible frame of the "HandBrake Preview" window, or None."""
    for a in atspi.Registry.getDesktop(0):
        if a is not None and (a.name or "").lower() in ("ghb", "handbrake"):
            for i in range(a.childCount):
                f = a.getChildAtIndex(i)
                if f is not None and (f.name or "") == "HandBrake Preview":
                    return f
    return None


def do_preview(a, gui=None, atspi=None):
    """The Preview window (the Preview button) on a position of the source: its position slider, which has
 PREVIEW_COUNT stops, set to the stop nearest `position` (0 to 100, percent of the source's length)."""
    gui = gui or GUI
    st = load_state()
    src = resolve_file(a.get("file")) if a.get("file") not in (None, "") else st.get("source")
    if not src:
        raise _err("bad_argument", "no source is open: give the video file")
    pos = a.get("position")
    if isinstance(pos, str):
        pos = pos.strip().rstrip("%")
    try:
        pos = float(pos)
    except (TypeError, ValueError):
        raise _err("bad_argument", "position is a number from 0 to 100, the percent of the source")
    if not 0 <= pos <= 100:
        raise _err("bad_argument", "position is a number from 0 to 100, the percent of the source")
    key = {"preview": src}
    gui.show(src, st.get("preset"), key=key)
    st = load_state()
    st["source"], st["gui"] = src, key
    save_state(st)
    if atspi is None:
        import pyatspi as atspi
    deadline = time.time() + 8.0
    frame = _preview_frame(atspi)
    if frame is None:
        app = _ghb_app(atspi)
        btn = _all(app, lambda n: n.name == "Preview" and n.getRoleName() in ("push button", "toggle button"), 30, []) \
            if app is not None else []
        if not btn:
            raise _err("unavailable", "HandBrake's Preview button was not found")
        _click(btn[0])
        while frame is None and time.time() < deadline:
            time.sleep(0.2)
            frame = _preview_frame(atspi)
    if frame is None:
        raise _err("timeout", "the Preview window did not open", effect="unknown")
    pos_slider = None
    while time.time() < deadline + 6.0:         # the slider has its 30 stops only after the scan has ended
        sliders = _all(frame, lambda n: n.getRoleName() == "slider", 12, [])
        pos_slider = next((s_ for s_ in sliders if int(s_.queryValue().maximumValue) == PREVIEW_COUNT), None)
        if pos_slider is not None:
            break
        time.sleep(0.3)
    if pos_slider is None:
        raise _err("unavailable", "the Preview window has no position slider of %d stops" % PREVIEW_COUNT)
    val = pos_slider.queryValue()
    lo, hi = float(val.minimumValue), float(val.maximumValue)
    stop = int(round(lo + pos / 100.0 * (hi - lo)))
    val.currentValue = float(stop)
    time.sleep(1.2)         # the picture is decoded after the slider moves
    for w in gui.windows():
        if w["title"] == "HandBrake Preview":
            gui.sh(["wmctrl", "-i", "-a", w["id"]])
    dur = _probe_source(src)[0]
    # measured on ghb 1.5.1 (frame codes read off the Preview picture, 8 stops): stop k shows about k/(count+1) of the
    # source less 0.9 s
    approx = "" if not dur else ", about %.0f s of %.0f s" % (max(0.0, stop / (hi + 1.0) * dur - 0.9), dur)
    return {"summary": "The Preview window shows position %d of %d%s." % (stop, int(hi), approx),
            "_detail": {"position": stop, "stops": int(hi), "source": src}}


PLAY_START_S = 3.0     # a live encode of the stretch, then it plays: about 2.5 s on ghb 1.5.1 (measured, slot 25)
PLAY_MAX_S = 30


def _playing():
    """True when ghb has an open playback stream on the sound server (the Preview's Play is running)."""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
    try:
        out = subprocess.run(["pactl", "list", "sink-inputs"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env=env, timeout=5).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return any(re.search(r'application\.(process\.binary|name) = "[^"]*(ghb|handbrake)', b, re.I)
               for b in out.split("Sink Input #")[1:])


def _wait_stopped(timeout_s=3.0):
    """The sound stream of a stopped playback lingers for a moment: wait until ghb has none."""
    end = time.time() + timeout_s
    while time.time() < end:
        if not _playing():
            return True
        time.sleep(0.2)
    return False


def _play_button(frame):
    btns = _all(frame, lambda n: n.getRoleName() == "push button" and (n.name or "") == ""
                and "play" in (n.description or "").lower(), 12, [])
    return btns[0] if btns else None


def do_play(a, gui=None, atspi=None):
    """The Preview window's Play button: HandBrake encodes a short stretch of the source from the current preview
 position (the Duration box, `seconds`) and plays it in the window, with its sound, once. stop=true stops it."""
    gui = gui or GUI
    if atspi is None:
        import pyatspi as atspi
    stop = a.get("stop")
    if isinstance(stop, str):
        stop = stop.strip().lower() in ("1", "true", "yes")
    frame = _preview_frame(atspi)
    if stop:
        btn = _play_button(frame) if frame is not None else None
        if btn is not None and _playing():
            _click(btn)
            _wait_stopped()
            return {"summary": "Stopped the playback."}
        return {"summary": "Nothing was playing."}
    secs = a.get("seconds")
    if secs not in (None, ""):
        try:
            secs = float(secs)
        except (TypeError, ValueError):
            raise _err("bad_argument", "seconds is a number of seconds, for example 10")
        if not 1 <= secs <= PLAY_MAX_S:
            raise _err("bad_argument", "seconds is from 1 to %d" % PLAY_MAX_S)
    else:
        secs = 10.0                      # the Duration box keeps what an earlier call set: the default is put back
    if a.get("position") not in (None, "") or frame is None:
        rep = do_preview({"file": a.get("file"), "position": a.get("position") if a.get("position") not in (None, "") else 0},
                         gui=gui, atspi=atspi)
        frame = _preview_frame(atspi)
        where = rep["summary"]
    else:
        where = "the current preview position"
    if frame is None:
        raise _err("timeout", "the Preview window did not open", effect="unknown")
    if secs is not None:
        spin = _all(frame, lambda n: n.getRoleName() == "spin button", 12, [])
        if spin:
            val = spin[0].queryValue()
            val.currentValue = max(float(val.minimumValue), min(float(val.maximumValue), secs))
    if _playing():                      # the button toggles: end the running playback before a new one
        btn = _play_button(frame)
        if btn is not None:
            _click(btn)
            _wait_stopped()
    btn = _play_button(frame)
    if btn is None:
        raise _err("unavailable", "the Preview window has no Play button")
    _click(btn)
    time.sleep(PLAY_START_S)
    for w in gui.windows():
        if w["title"] == "HandBrake Preview":
            gui.sh(["wmctrl", "-i", "-a", w["id"]])
    return {"summary": "Started playing the Preview from %s; HandBrake encodes the stretch first (a few seconds), then "
                       "plays it once in the Preview window, and its sound plays on the user's computer and comes "
                       "through the shared screen's audio." % where}


def do_snapshot(a, gui=None):
    gui = gui or GUI
    st = load_state()
    return {"summary": "HandBrake state.", "source": st.get("source"), "preset": st.get("preset"),
            "jobs": st.get("jobs", []), "queue": [{k: q[k] for k in ("source", "dest", "preset")}
                                                  for q in st.get("queue") or []],
            "window_open": bool(gui.main_windows())}


def do_locate(a, gui=None):
    """anchor {window: true} or {preview: [fx, fy]}: the HandBrake window, or a point in its preview."""
    gui = gui or GUI
    anchor = a.get("anchor")
    if not isinstance(anchor, dict):
        raise _err("bad_argument", "anchor is an object such as {window: true}")
    wins = gui.main_windows()
    if not wins:
        raise _err("unavailable", "the HandBrake window is not open")
    x, y, w, h = wins[0]["rect"]
    if "preview" in anchor:
        fx, fy = anchor["preview"]
        live = gui.preview_rect() if hasattr(gui, "preview_rect") else None
        if live:
            px0, py0, px1, py1 = live
        else:
            # Summary tab preview (measured on ghb 1.5.1 at its default size, 995x740 window): x 373 to 963, y 306
            # to 637
            px0, py0, px1, py1 = x + 373, y + 306 - 38, x + 963, y + 637 - 38
        px, py = px0 + float(fx) * (px1 - px0), py0 + float(fy) * (py1 - py0)
        return {"summary": "Located a point in the HandBrake preview.",
                "rect": [int(px) - 4, int(py) - 4, int(px) + 4, int(py) + 4], "visible": True,
                "_detail": {"source": "atspi" if live else "layout", "preview": [int(v) for v in (px0, py0, px1, py1)]}}
    return {"summary": "Located the HandBrake window.", "rect": [x, y, x + w, y + h], "visible": True}


# ============================================================================================== registration
if core is not None:
    @core.op("handbrake.open_source", "mutating", args=["file"])
    def _open_source(a, ctx):
        """Open a video as HandBrake's source (the window shows it)."""
        return do_open_source(a)

    @core.op("handbrake.encode", "mutating", args=["destination", "preset"],
             optional=["source", "start", "end", "width", "height", "quality_rf", "video_bitrate_kbps",
                       "subtitle_file", "burn_subtitles", "crop", "frame_rate"], long_running=True)
    def _encode(a, ctx):
        """Encode the source with a preset and options (a job; encodes run one at a time)."""
        return do_encode(a, ctx=ctx)

    @core.op("handbrake.add_to_queue", "mutating", args=["destination", "preset"],
             optional=["source", "start", "end", "width", "height", "quality_rf", "video_bitrate_kbps",
                       "subtitle_file", "burn_subtitles", "crop", "frame_rate"])
    def _add_to_queue(a, ctx):
        """Add an encode to the queue without starting it."""
        return do_add_to_queue(a)

    @core.op("handbrake.start_queue", "mutating", long_running=True)
    def _start_queue(a, ctx):
        """Encode everything waiting in the queue, one at a time (a job)."""
        return do_start_queue(a, ctx=ctx)

    @core.op("handbrake.stop_encode", "mutating")
    def _stop(a, ctx):
        """Stop the running encodes and delete their unfinished files."""
        return do_stop_encode(a, ctx=ctx)

    @core.op("handbrake.properties", "read")
    def _properties(a, ctx):
        """The source, the preset and where the encodes go (read only)."""
        return do_properties(a)

    @core.op("handbrake.preview", "view", args=["position"], optional=["file"])
    def _preview(a, ctx):
        """Show a position of the source in HandBrake's Preview window."""
        return do_preview(a)

    @core.op("handbrake.play", "view", optional=["position", "seconds", "file", "stop"])
    def _play(a, ctx):
        """Play a stretch of the source in HandBrake's Preview window (its Play button), with sound."""
        return do_play(a)

    @core.op("handbrake.snapshot", "read", internal=True)
    def _snapshot(a, ctx):
        """The source, the preset and the encodes started, for the checker."""
        return do_snapshot(a)

    @core.op("handbrake.locate", "read", args=["anchor"], internal=True)
    def _locate(a, ctx):
        """The HandBrake window, or a point in its preview."""
        return do_locate(a)

    @core.op("handbrake.presets", "read", internal=True)
    def _presets(a, ctx):
        """The preset names HandBrakeCLI knows."""
        names = preset_names()
        return {"summary": "%d presets." % len(names), "presets": list(names)}
