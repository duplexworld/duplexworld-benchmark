#!/usr/bin/env python3
# ComputerUseWorld shotcut backend (VM side): edit the saved MLT project, make the running Shotcut reopen it, export with melt
"""shotcut: the VM-side backend of the `shotcut` app (Shotcut 26.9.27, the MLT video editor).

Plain version. Shotcut has no live API, so every agent tool here edits the project file that Shotcut has
open (an MLT XML file, the same file Shotcut's own Save writes) and then asks the running Shotcut to open
it again. The timeline on screen jumps to the new state in about a quarter of a second, with no dialog, so
the user and the agent see every change. Exports run Shotcut's own render engine (`melt`, shipped in the
Shotcut bundle) with Shotcut's own export presets, as a background job.

Analogy: a printed running order on a clipboard. We rewrite the sheet and hand it back to the editor, who
re-reads it at once; nobody touches the editor's hands.

How Shotcut is made to reopen the file. Shotcut 26.9 listens on a local socket named `shotcut-file-open`
(src/main.cpp: a QLocalServer; on Linux the socket file is $TMPDIR/shotcut-file-open, normally
/tmp/shotcut-file-open). Writing a path to it calls MainWindow::openMultiple, the same path a file drop or
a command line argument takes. For an.mlt file Shotcut closes the current project and opens the file.
It asks nothing when the open project has no unsaved changes, and our edits always leave it saved,
because the file is the state. Probed in a throwaway container (Ubuntu 22.04, Xvfb, llvmpipe): reopen in
0.22 s, title unchanged and unmodified, timeline redrawn. Shotcut is not single-instance: a second launch
opens a second window and takes the socket over, so this module launches Shotcut only when none runs.

Which project Shotcut shows is read from its title, '<path>[*] - <mode> - Shotcut', where Shotcut elides a long
path at the left to a quarter of the window's width ("\u2026e/user/Videos/cut.mlt"); the full path is then
completed from Shotcut's own log of opened files. Shotcut is launched maximized, with SDL's dummy audio driver when
no sound server answers (its player stays black otherwise). The agent cannot scroll the Timeline, so every edit
keeps all tracks and the whole timeline in view (fit_view: the rows and the zoom only ever shrink). After an edit
Shotcut's status bar shows "Opening <the project>" for a few seconds, as when a user opens a project.

Targets are named as the screen shows them: tracks by their header name (V1, V2, A1), clips by the name
written on the clip (the file name, Shotcut's caption) or by a timeline time inside the clip, times as
timecodes (00:00:04.000 as Shotcut shows them by default, or 00:00:04:00 with frames), media files by their full
path or by a path inside the project's folder (nothing searches other folders for a bare name). Errors name only
what was asked for, never the rest of the timeline.

Ops for agent tools (tool `shotcut_<verb>`, op `shotcut.<verb>`):
 open_project add_clip trim_clip split_clip remove_clip set_filter seek export (a job)
Ops for the harness, the setup, the user's pointer and the checker (never agent tools):
 locate snapshot status show_panel move_clip

The playhead: reopening a project puts Shotcut's playhead at the start, so each edit reads the playhead first and
sets it again afterwards (through the player's position box on the accessibility bus); `seek` moves it on request.
With the player's Source tab in front the position box belongs to the source clip, so `seek` opens the project again
first (which brings the Project tab forward with the timeline's range). Shotcut's own Undo list starts afresh at each
reopen: these tools are undone with these tools.

Dissolves: `trim_clip` with `dissolve_s` makes, changes or (0) takes out a transition from the clip before
into the clip, written exactly as Shotcut writes the one a user makes by dragging a clip onto its neighbour (a small
tractor with a luma and a mix transition, between the shortened first clip and the second clip; captured from
Shotcut's own Save). `remove_clip` takes a dissolve out (a time inside it names it), and a removed clip takes its
dissolves with it. Every edit keeps the transitions joined to the clips beside them, or is refused before saving.
Each reopen raises Shotcut's window (measured: Shotcut activates itself on an open request).

Receipts say what was done and where, never what the agent should read from the screen.

Python >= 3.8, standard library only (Ubuntu 22.04 /usr/bin/python3). pyatspi is used by `locate` when it
imports (python3-pyatspi is in the OSWorld image); wmctrl reads the window title.
"""
import copy
import hashlib
import json
import os
import re
import socket
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from fractions import Fraction

try:
    from . import core
except ImportError:  # pragma: no cover - imported as a plain module (tools that only use the MLT model)
    core = None

VERSION = "shotcut_ops-0.3"
APP = "shotcut"

SHOTCUT_DIR = os.environ.get("CUW_SHOTCUT_DIR", "/opt/shotcut/Shotcut.app")
HOME = os.environ.get("CUW_HOME") or os.path.expanduser("~")
SOCKET_NAME = "shotcut-file-open"
LOG_PATH = os.environ.get("CUW_SHOTCUT_LOG") or os.path.join(
    HOME, ".local", "share", "Meltytech", "Shotcut", "shotcut-log.txt")
LAYOUT_PATH = os.environ.get("CUW_SHOTCUT_LAYOUT") or os.path.join(HOME, ".cuw", "shotcut_layout.json")
TIME_FORMAT = os.environ.get("CUW_SHOTCUT_TIME_FORMAT", "clock")   # clock: 00:00:04.000; frames: 00:00:04:00
SHOTCUT_VERSION_TITLE = "Shotcut version 26.9.27"
RELOAD_TIMEOUT_S = 12.0
SETTLE_S = float(os.environ.get("CUW_SHOTCUT_SETTLE_S", "0.5"))   # the Timeline redraws after Shotcut logs the open
# A cold start under load; the log line counts as opened even before the title shows it. Below the 30 s that
# OSWorld's /run_python gives one request, so a slow start answers with a clean timeout, not a dropped request.
LAUNCH_TIMEOUT_S = float(os.environ.get("CUW_SHOTCUT_LAUNCH_TIMEOUT_S", "25"))
LAST_PROJECT_PATH = os.environ.get("CUW_SHOTCUT_LAST") or os.path.join(HOME, ".cuw", "shotcut_last_project")
ELLIPSES = ("\u2026", "...")     # Qt::ElideLeft puts U+2026 at the left of a long path
IMAGE_LENGTH_S = 4 * 3600          # Shotcut gives a still image a 4 hour source length
IMAGE_DEFAULT_S = 4.0              # and a 4 s clip (Settings imageDuration)
FADE_DEFAULT_S = 1.0               # Settings filter/videoInDuration and audioInDuration
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".svg")

# Video modes a new project can take: Shotcut's Settings > Video Mode names (MLT profile descriptions).
VIDEO_MODES = {
    "HD 720p 25 fps": (1280, 720, 25, 1, 16, 9),
    "HD 720p 29.97 fps": (1280, 720, 30000, 1001, 16, 9),
    "HD 720p 30 fps": (1280, 720, 30, 1, 16, 9),
    "HD 1080p 24 fps": (1920, 1080, 24, 1, 16, 9),
    "HD 1080p 25 fps": (1920, 1080, 25, 1, 16, 9),
    "HD 1080p 29.97 fps": (1920, 1080, 30000, 1001, 16, 9),
    "HD 1080p 30 fps": (1920, 1080, 30, 1, 16, 9),
    "Vertical HD 30 fps": (1080, 1920, 30, 1, 9, 16),
    "Square 1080p 30 fps": (1080, 1080, 30, 1, 1, 1),
}

# Export presets as Shotcut's Export panel lists them (Stock), mapped to MLT avformat presets.
# "Default" is built in code (EncodeDock::resetOptions); the others are files under
# share/mlt-7/presets/consumer/avformat/ that melt loads with properties=<file>.
EXPORT_PRESETS = {
    "Default": {"props": {"f": "mp4", "movflags": "+faststart", "crf": "23", "vcodec": "libx264",
                          "preset": "fast", "acodec": "aac", "ab": "384k", "ar": "48000", "bf": "3"},
                "ext": "mp4", "gop_s": 5},
    "YouTube": {"file": "YouTube", "ext": "mp4"},
    "H.264 High Profile": {"file": "x264-medium", "ext": "mp4"},
    "HEVC Main Profile": {"file": "x265-medium", "ext": "mp4"},
    "WebM": {"file": "webm", "ext": "webm"},
    "WebM VP9": {"file": "vp9", "ext": "webm"},
    "GIF Animation": {"file": "GIF", "ext": "gif"},
    "audio/AAC": {"file": "AAC", "ext": "m4a"},
    "audio/FLAC": {"file": "FLAC", "ext": "flac"},
    "audio/MP3": {"file": "MP3", "ext": "mp3"},
    "audio/Ogg Vorbis": {"file": "Vorbis", "ext": "ogg"},
    "audio/WAV": {"file": "WAV", "ext": "wav"},
}

# The filters set_filter knows, by the names Shotcut's Filters panel shows.
FILTERS = {
    "Fade In Video": {"service": "brightness", "id": "fadeInBrightness", "audio": False},
    "Fade Out Video": {"service": "brightness", "id": "fadeOutBrightness", "audio": False},
    "Fade In Audio": {"service": "volume", "id": "fadeInVolume", "audio": True},
    "Fade Out Audio": {"service": "volume", "id": "fadeOutVolume", "audio": True},
    "Gain / Volume": {"service": "volume", "id": "audioGain", "audio": True},
    "Mute": {"service": "volume", "id": "muteVolume", "audio": True},
    "Text: Simple": {"service": "dynamictext", "id": "dynamicText", "audio": False},
    # Brightness has no shotcut:filter name in Shotcut 26.9 (its metadata has no objectName): it is the brightness
    # service without one, which is how Shotcut itself tells it from the fades and Opacity.
    "Brightness": {"service": "brightness", "id": "", "audio": False},
    "Opacity": {"service": "brightness", "id": "brightnessOpacity", "audio": False},
    "Size, Position & Rotate": {"service": "affine", "id": "affineSizePosition", "audio": False},
}
FILTER_BY_ID = {v["id"]: k for k, v in FILTERS.items() if v["id"]}
# Text: Simple position presets (Shotcut's own presets in filters/dynamictext/ui.qml, plus the full frame).
TEXT_POSITIONS = {
    "lower third": ("0%/76%:100%x14%", "center", "bottom"),
    "center": ("0%/0%:100%x100%", "center", "middle"),
    "top left": ("0%/0%:50%x50%", "left", "top"),
    "top right": ("50%/0%:50%x50%", "right", "top"),
    "bottom left": ("0%/50%:50%x50%", "left", "bottom"),
    "bottom right": ("50%/50%:50%x50%", "right", "bottom"),
}

_TRACK_NAME = re.compile(r"^([VvAa])([1-9][0-9]?)$")

# A transition between two clips on one track, exactly as Shotcut 26.9 writes the one a user makes by dragging a clip
# onto the clip before it (captured from Shotcut's own Save in the the owner container, loop 3): a small tractor holding the
# end of the first clip and the start of the second, a luma transition with no wipe file (Shotcut's "Dissolve") and an
# audio mix (a cross-fade). The playlist holds the first clip (shortened), the tractor, then the second clip (its in
# point moved on), so the timeline gets shorter by the transition's length.
TRANSITION_CAPTION = "Dissolve"
TRANSITION_LUMA = (("factory", "loader"), ("mlt_service", "luma"), ("alpha_over", "1"), ("fix_background_alpha", "1"))
TRANSITION_MIX = (("duck_threshold", "0"), ("duck_attenuation", "-12"), ("duck_level", "0"),
                  ("duck_fade_in", "1500"), ("duck_fade_out", "250"), ("prefix", ""), ("start", "-2"),
                  ("accepts_blanks", "1"), ("mlt_service", "mix"))


class ShotcutError(Exception):
    """A failure with one of core's error codes (bad_argument, not_found, ambiguous, unavailable, app_error)."""

    def __init__(self, code, message, effect="none"):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.effect = effect


def _err(code, message, effect="none"):
    if core is not None:
        return core.OpError(code, message, effect=effect)
    return ShotcutError(code, message, effect)


# ============================================================================================== times
def parse_time(value, fps, what="time"):
    """A time as people and Shotcut write it, to a frame number at the project rate.

 Accepts 00:00:04.000 (Shotcut's clock form), 00:00:04:12 (hours, minutes, seconds, frames), 01:05.5,
 4.5 or 4 (seconds), and a number. Negative times are refused."""
    fps = Fraction(fps)
    if isinstance(value, bool):
        raise _err("bad_argument", "%s must be a timecode such as 00:00:04.000, not %r" % (what, value))
    if isinstance(value, (int, float)):
        secs = Fraction(str(value))
        if secs < 0:
            raise _err("bad_argument", "%s must not be negative" % what)
        return int(round(secs * fps))
    s = str(value).strip()
    if not s:
        raise _err("bad_argument", "%s is empty" % what)
    parts = s.split(":")
    try:
        if len(parts) == 4:           # HH:MM:SS:FF
            h, m, sec, fr = (int(p) for p in parts)
            if m > 59 or sec > 59 or fr >= int(round(fps)):
                raise ValueError
            return int(round((h * 3600 + m * 60 + sec) * fps)) + fr
        if len(parts) > 4:
            raise ValueError
        secs = Fraction(0)
        for i, p in enumerate(reversed(parts)):
            if i == 0:
                secs += Fraction(p)
            elif i == 1:
                if int(p) > 59 and len(parts) > 2:
                    raise ValueError
                secs += int(p) * 60
            else:
                secs += int(p) * 3600
        if secs < 0:
            raise ValueError
        # MLT: lrint(fps * seconds)
        return int(_round_half_even(secs * fps))
    except (ValueError, ZeroDivisionError):
        raise _err("bad_argument", "%s %r is not a timecode such as 00:00:04.000 or 00:00:04:00" % (what, value))


def _round_half_even(x):
    return round(x)  # Python rounds half to even, as lrint does by default


def fmt_clock(frames, fps):
    """MLT's clock form, the one Shotcut saves and shows by default: HH:MM:SS.mmm."""
    ms = int(round(Fraction(int(frames)) * 1000 / Fraction(fps)))
    h, rest = divmod(ms, 3600000)
    m, rest = divmod(rest, 60000)
    sec, msec = divmod(rest, 1000)
    return "%02d:%02d:%02d.%03d" % (h, m, sec, msec)


def fmt_timecode(frames, fps):
    """HH:MM:SS:FF at the rounded frame rate (non drop frame)."""
    n = int(round(Fraction(fps)))
    f = int(frames)
    h, rest = divmod(f, 3600 * n)
    m, rest = divmod(rest, 60 * n)
    s, fr = divmod(rest, n)
    return "%02d:%02d:%02d:%02d" % (h, m, s, fr)


def fmt_time(frames, fps):
    return fmt_timecode(frames, fps) if TIME_FORMAT == "frames" else fmt_clock(frames, fps)


def fmt_secs(frames, fps):
    secs = float(Fraction(int(frames)) / Fraction(fps))
    return ("%.2f" % secs).rstrip("0").rstrip(".") + " s"


# ============================================================================================== XML helpers
def props(el):
    return {p.get("name"): (p.text or "") for p in el.findall("property")}


def get_prop(el, name, default=None):
    for p in el.findall("property"):
        if p.get("name") == name:
            return p.text if p.text is not None else ""
    return default


def set_prop(el, name, value):
    """Set a <property name=...> child, keeping its place, or append it before any <filter> child."""
    value = "" if value is None else str(value)
    for p in el.findall("property"):
        if p.get("name") == name:
            p.text = value
            return p
    p = ET.Element("property", {"name": name})
    p.text = value
    # properties come before filters and entries
    idx = len(el)
    for i, child in enumerate(list(el)):
        if child.tag != "property":
            idx = i
            break
    el.insert(idx, p)
    return p


def del_prop(el, name):
    for p in el.findall("property"):
        if p.get("name") == name:
            el.remove(p)


def file_hash(path):
    """Shotcut's shotcut:hash (Util::getFileHash): MD5 of the whole file, or of its first and last 1 MB."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > 2000000:
                data = f.read(1000000)
                f.seek(size - 1000000)
                data += f.read()
            else:
                data = f.read()
        return hashlib.md5(data).hexdigest()
    except (IOError, OSError):
        return ""


def _indent(el, level=0):
    """Pretty print in place, two spaces per level, like Shotcut's files (ET.indent is Python 3.9+)."""
    pad = "\n" + "  " * level
    if len(el):
        if not el.text or not el.text.strip():
            el.text = pad + "  "
        for child in el:
            _indent(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = pad
    if level and (not el.tail or not el.tail.strip()):
        el.tail = pad


# ============================================================================================== media probe
def _ffprobe_bin():
    b = os.path.join(SHOTCUT_DIR, "ffprobe")
    return b if os.path.exists(b) else "ffprobe"


def probe_media(path):
    """What a media file is: {kind: video|audio|image, duration_s, has_video, has_audio, width, height}."""
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXT:
        return {"kind": "image", "duration_s": None, "has_video": True, "has_audio": False}
    try:
        p = subprocess.run([_ffprobe_bin(), "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, universal_newlines=True)
    except FileNotFoundError:
        raise _err("unavailable", "ffprobe is not installed in the VM")
    except subprocess.TimeoutExpired:
        raise _err("timeout", "reading %s took too long" % os.path.basename(path))
    if p.returncode != 0:
        raise _err("app_error", "%s is not a media file Shotcut can open" % os.path.basename(path))
    info = json.loads(p.stdout or "{}")
    streams = info.get("streams") or []
    vids = [s for s in streams if s.get("codec_type") == "video"
            and not (s.get("disposition") or {}).get("attached_pic")]
    auds = [s for s in streams if s.get("codec_type") == "audio"]
    try:
        dur = float((info.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        dur = None
    if not vids and not auds:
        raise _err("app_error", "%s has no picture and no sound" % os.path.basename(path))
    out = {"kind": "video" if vids else "audio", "duration_s": dur, "has_video": bool(vids), "has_audio": bool(auds),
           "audio_index": None, "video_index": None}
    if vids:
        out["width"], out["height"] = vids[0].get("width"), vids[0].get("height")
        out["video_index"] = streams.index(vids[0])
    if auds:
        out["audio_index"] = streams.index(auds[0])
    if dur is None:
        raise _err("app_error", "the length of %s cannot be read" % os.path.basename(path))
    return out


def parse_rect(value, width, height):
    """(x, y, w, h) from "960 40 280 158", "960,40,280,158" or [960, 40, 280, 158], in pixels of the frame; None if
 it is not four numbers, the size is not positive, or the rectangle lies wholly outside the frame."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        parts = [p for p in re.split(r"[\s,;]+", str(value).strip()) if p]
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = (float(p) for p in parts)
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0 or x >= width or y >= height or x + w <= 0 or y + h <= 0:
        return None
    return x, y, w, h


# ============================================================================================== the MLT model
class Track(object):
    def __init__(self, project, index, playlist, track_el):
        self.project = project
        self.index = index                # MLT track index in the tractor
        self.playlist = playlist          # the <playlist> element
        self.track_el = track_el          # the tractor's <track> element
        p = props(playlist)
        self.kind = "audio" if p.get("shotcut:audio") == "1" else "video"
        self.name = p.get("shotcut:name") or ("A?" if self.kind == "audio" else "V?")


class Project(object):
    """A Shotcut project file in memory: tracks, clips, filters, and the edits the tools make."""

    def __init__(self, root, path=None):
        if root.tag != "mlt":
            raise _err("app_error", "the file is not an MLT project")
        self.root = root
        self.path = path
        pr = root.find("profile")
        if pr is None:
            raise _err("app_error", "the project has no video mode (profile)")
        self.profile = pr
        self.fps = Fraction(int(pr.get("frame_rate_num", "25")), int(pr.get("frame_rate_den", "1")))
        self.width = int(pr.get("width", "1920"))
        self.height = int(pr.get("height", "1080"))
        self.tractor = self._main_tractor()

    # ================================================================ load and save
    @classmethod
    def load(cls, path):
        try:
            tree = ET.parse(path)
        except (IOError, OSError):
            raise _err("not_found", "the project %s cannot be read" % path)
        except ET.ParseError as e:
            raise _err("app_error", "the project %s is not valid XML: %s" % (path, e))
        return cls(tree.getroot(), path)

    @classmethod
    def parse(cls, text, path=None):
        return cls(ET.fromstring(text), path)

    @classmethod
    def new(cls, path, video_mode):
        if video_mode not in VIDEO_MODES:
            raise _err("bad_argument", "video mode %r is not one of %s" % (video_mode, ", ".join(VIDEO_MODES)))
        w, h, fn, fd, an, ad = VIDEO_MODES[video_mode]
        root = ET.Element("mlt", {"LC_NUMERIC": "C", "version": "7.41.0", "title": SHOTCUT_VERSION_TITLE,
                                  "producer": "main_bin"})
        ET.SubElement(root, "profile", {
            "description": video_mode, "width": str(w), "height": str(h), "progressive": "1",
            "sample_aspect_num": "1", "sample_aspect_den": "1", "display_aspect_num": str(an),
            "display_aspect_den": str(ad), "frame_rate_num": str(fn), "frame_rate_den": str(fd),
            "colorspace": "709"})
        mb = ET.SubElement(root, "playlist", {"id": "main_bin"})
        set_prop(mb, "shotcut:colorTransfer", "sdr")
        set_prop(mb, "xml_retain", "1")
        fps = Fraction(fn, fd)
        black = ET.SubElement(root, "producer", {"id": "black", "in": fmt_clock(0, fps), "out": fmt_clock(0, fps)})
        for k, v in (("length", fmt_clock(1, fps)), ("eof", "pause"), ("resource", "0"), ("aspect_ratio", "1"),
                     ("mlt_service", "color"), ("mlt_image_format", "rgba"), ("set.test_audio", "0")):
            set_prop(black, k, v)
        bg = ET.SubElement(root, "playlist", {"id": "background"})
        ET.SubElement(bg, "entry", {"producer": "black", "in": fmt_clock(0, fps), "out": fmt_clock(0, fps)})
        v1 = ET.SubElement(root, "playlist", {"id": "playlist0"})
        set_prop(v1, "shotcut:video", "1")
        set_prop(v1, "shotcut:name", "V1")
        tr = ET.SubElement(root, "tractor", {"id": "tractor0", "title": SHOTCUT_VERSION_TITLE,
                                             "in": fmt_clock(0, fps), "out": fmt_clock(0, fps)})
        for k, v in (("shotcut:colorTransfer", "sdr"), ("shotcut", "1"), ("shotcut:projectAudioChannels", "2"),
                     ("shotcut:projectFolder", "0"), ("shotcut:processingMode", "Native8Cpu")):
            set_prop(tr, k, v)
        ET.SubElement(tr, "track", {"producer": "background"})
        ET.SubElement(tr, "track", {"producer": "playlist0"})
        p = cls(root, path)
        p._add_transition("qtblend", 0, 1, disable=True)
        p._add_transition("mix", 0, 1)
        return p

    def to_string(self):
        root = copy.deepcopy(self.root)
        _indent(root)
        return '<?xml version="1.0" standalone="no"?>\n' + ET.tostring(root, encoding="unicode") + "\n"

    def save(self, path=None):
        """Write atomically (a temporary file in the same folder, then rename), so Shotcut never reads half."""
        path = path or self.path
        self.normalize()
        data = self.to_string()
        d = os.path.dirname(os.path.abspath(path)) or "."
        fd, tmp = tempfile.mkstemp(prefix=".cuw-", suffix=".mlt", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            # keep the file's mode (mkstemp makes 0600); a new file gets what Shotcut's own save would (umask)
            try:
                mode = os.stat(path).st_mode & 0o7777
            except OSError:
                um = os.umask(0)
                os.umask(um)
                mode = 0o666 & ~um
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        self.path = path
        return path

    # ================================================================ structure
    def _main_tractor(self):
        trs = [el for el in self.root.findall("tractor") if get_prop(el, "shotcut") == "1"]
        return trs[-1] if trs else None

    def by_id(self):
        return {el.get("id"): el for el in self.root if el.get("id")}

    def new_id(self, prefix):
        used = set(el.get("id") for el in self.root.iter() if el.get("id"))
        n = 0
        while "%s%d" % (prefix, n) in used:
            n += 1
        return "%s%d" % (prefix, n)

    def tracks(self):
        """The timeline tracks in MLT order (without the hidden background track)."""
        if self.tractor is None:
            return []
        ids = self.by_id()
        out = []
        for i, t in enumerate(self.tractor.findall("track")):
            pl = ids.get(t.get("producer"))
            if pl is None or pl.tag != "playlist" or pl.get("id") == "background":
                continue
            p = props(pl)
            if "shotcut:video" not in p and "shotcut:audio" not in p and "shotcut:name" not in p:
                continue
            out.append(Track(self, i, pl, t))
        return out

    def display_tracks(self):
        """Tracks top to bottom as the timeline shows them: video tracks highest first, then audio A1, A2..."""
        ts = self.tracks()
        vids = [t for t in ts if t.kind == "video"]
        auds = [t for t in ts if t.kind == "audio"]
        return list(reversed(vids)) + auds

    def find_track(self, name):
        if not isinstance(name, str) or not name.strip():
            raise _err("bad_argument", "name the track as its header shows it, for example V1 or A1")
        want = name.strip().lower()
        found = [t for t in self.tracks() if t.name.lower() == want]
        if len(found) > 1:
            raise _err("ambiguous", "more than one track is named %s" % name)
        if not found:
            raise _err("not_found", "there is no track %s on the timeline" % name)
        return found[0]

    def track_or_create(self, name):
        try:
            return self.find_track(name), False
        except Exception as e:
            if getattr(e, "code", None) != "not_found":
                raise
        m = _TRACK_NAME.match(name.strip())
        if not m:
            raise _err("not_found", "there is no track %s; new tracks are named V2, V3 or A1, A2" % name)
        kind = "video" if m.group(1).lower() == "v" else "audio"
        have = [t for t in self.tracks() if t.kind == kind]
        want_n = int(m.group(2))
        if want_n != len(have) + 1:
            raise _err("not_found", "there is no track %s; the next new %s track is %s%d" % (
                name, kind, "V" if kind == "video" else "A", len(have) + 1))
        return self.add_track(kind), True

    def add_track(self, kind):
        """Append a track as Shotcut's Add Video Track / Add Audio Track does."""
        if self.tractor is None:
            raise _err("app_error", "the project has no timeline yet")
        ts = self.tracks()
        same = [t for t in ts if t.kind == kind]
        name = ("V%d" if kind == "video" else "A%d") % (len(same) + 1)
        pl = ET.Element("playlist", {"id": self.new_id("playlist")})
        set_prop(pl, "shotcut:%s" % kind, "1")
        set_prop(pl, "shotcut:name", name)
        idx = list(self.root).index(self.tractor)
        self.root.insert(idx, pl)
        attrs = {"producer": pl.get("id")}
        if kind == "audio":
            attrs["hide"] = "video"
        n_tracks = len(self.tractor.findall("track"))
        # the new <track> goes after the last existing <track>
        last = self.tractor.findall("track")[-1]
        pos = list(self.tractor).index(last) + 1
        self.tractor.insert(pos, ET.Element("track", attrs))
        new_index = n_tracks
        self._add_transition("mix", 0, new_index)
        if kind == "video":
            prev = max([t.index for t in ts if t.kind == "video"] or [0])
            self._add_transition("qtblend", prev, new_index, disable=not any(t.kind == "video" for t in ts))
        return self.find_track(name)

    def _add_transition(self, service, a, b, disable=False):
        tr = ET.SubElement(self.tractor, "transition", {"id": self.new_id("transition")})
        set_prop(tr, "a_track", a)
        set_prop(tr, "b_track", b)
        if service == "qtblend":
            for k, v in (("compositing", "0"), ("distort", "0"), ("rotate_center", "0"), ("mlt_service", "qtblend"),
                         ("threads", "0"), ("disable", "1" if disable else "0")):
                set_prop(tr, k, v)
        else:
            for k, v in (("mlt_service", "mix"), ("always_active", "1"), ("sum", "1")):
                set_prop(tr, k, v)
        return tr

    # ================================================================ items on a track
    def items(self, track):
        """The track as segments: {type: blank|clip|transition, start, length, ...} in timeline frames."""
        ids = self.by_id()
        out, t = [], 0
        for child in track.playlist:
            if child.tag == "blank":
                n = self.frames(child.get("length"))
                out.append({"type": "blank", "start": t, "length": n})
                t += n
            elif child.tag == "entry":
                prod = ids.get(child.get("producer"))
                i = self.frames(child.get("in"), 0)
                o = self.frames(child.get("out"), None)
                if o is None and prod is not None:
                    o = self.frames(prod.get("out"), 0)
                n = (o - i + 1) if o is not None else 0
                kind = "clip"
                if prod is not None and prod.tag == "tractor" and get_prop(prod, "shotcut:transition"):
                    kind = "transition"
                out.append({"type": kind, "start": t, "length": n, "in": i, "out": o, "entry": child,
                            "producer": prod, "name": self.caption(prod)})
                t += n
        return out

    def caption(self, prod):
        if prod is None:
            return ""
        if prod.tag == "tractor" and get_prop(prod, "shotcut:transition"):
            # Shotcut writes no name on a transition; its Properties panel calls the plain luma one Dissolve
            luma = [t for t in prod.findall("transition") if get_prop(t, "mlt_service") == "luma"]
            return "Wipe" if any(get_prop(t, "resource") for t in luma) else TRANSITION_CAPTION
        p = props(prod)
        cap = p.get("shotcut:caption")
        if cap:
            return cap
        res = p.get("resource") or ""
        return os.path.basename(res.split("?")[0]) if res else (prod.get("id") or "")

    def frames(self, value, default=None):
        if value is None or value == "":
            return default
        s = str(value).strip()
        if ":" not in s:
            try:
                return int(round(float(s)))
            except ValueError:
                return default
        h, m, sec = s.split(":")
        return int(round((int(h) * 3600 + int(m) * 60 + Fraction(sec)) * self.fps))

    def clock(self, frames):
        return fmt_clock(frames, self.fps)

    def length(self):
        """Project length in frames: the longest track."""
        n = 0
        for tr in self.tracks():
            its = self.items(tr)
            if its:
                n = max(n, its[-1]["start"] + its[-1]["length"])
        return n

    def find_clip(self, track, clip):
        """A clip named as the screen shows it: the name on the clip, or a timeline time inside it."""
        its = [it for it in self.items(track) if it["type"] in ("clip", "transition")]
        if not isinstance(clip, str) or not clip.strip():
            raise _err("bad_argument", "name the clip by the name on it or by a time inside it")
        s = clip.strip()
        looks_time = bool(re.match(r"^[0-9:.]+$", s)) and any(ch.isdigit() for ch in s)
        if looks_time:
            f = parse_time(s, self.fps, "clip time")
            hits = [it for it in its if it["start"] <= f < it["start"] + it["length"]]
            if not hits:
                raise _err("not_found", "no clip on %s at %s" % (track.name, fmt_time(f, self.fps)))
            return hits[0]
        want = s.lower()
        hits = [it for it in its if it["name"].lower() == want]
        if not hits:
            hits = [it for it in its if os.path.splitext(it["name"])[0].lower() == want]
        if not hits:
            raise _err("not_found", "no clip named %s on %s" % (clip, track.name))
        if len(hits) > 1:
            raise _err("ambiguous", "more than one clip on %s is named %s; give a time inside the one you mean" % (
                track.name, clip))
        return hits[0]

    # ================================================================ transitions (dissolves)
    def _seg_index(self, segs, seg):
        return next(k for k, s in enumerate(segs) if s.get("entry") is seg["entry"])

    def dissolve_before(self, track, seg):
        """The transition right before a clip on its track, or None."""
        segs = self.items(track)
        k = self._seg_index(segs, seg)
        return segs[k - 1] if k > 0 and segs[k - 1]["type"] == "transition" else None

    def _new_transition(self, track, a, b, d):
        """A transition tractor as Shotcut writes it, defined just before the track's playlist."""
        tr = ET.Element("tractor", {"id": self.new_id("tractor"), "in": self.clock(0), "out": self.clock(d - 1)})
        self.root.insert(list(self.root).index(track.playlist), tr)   # in the document first, so new ids are unique
        set_prop(tr, "shotcut:transition", "lumaMix")
        ET.SubElement(tr, "track", {"producer": a["producer"].get("id"), "in": self.clock(a["out"] + 1),
                                    "out": self.clock(a["out"] + d)})
        ET.SubElement(tr, "track", {"producer": b["producer"].get("id"), "in": self.clock(b["in"] - d),
                                    "out": self.clock(b["in"] - 1)})
        for spec in (TRANSITION_LUMA, TRANSITION_MIX):
            t = ET.SubElement(tr, "transition", {"id": self.new_id("transition"), "out": self.clock(d - 1)})
            set_prop(t, "a_track", "0")
            set_prop(t, "b_track", "1")
            for k, v in spec:
                set_prop(t, k, v)
        return tr

    def remove_dissolve(self, track, t_seg):
        """Take a transition out: the clip before gets its end back and the clip after its start, so the timeline
 is as long as before the transition was made (what Shotcut's Remove does on a transition)."""
        segs = self.items(track)
        k = self._seg_index(segs, t_seg)
        d = t_seg["length"]
        new = [dict(s) for s in segs]
        if k > 0 and new[k - 1]["type"] == "clip":
            new[k - 1]["out"] += d
            new[k - 1]["length"] += d
        if k + 1 < len(new) and new[k + 1]["type"] == "clip":
            new[k + 1]["in"] -= d
            new[k + 1]["length"] += d
        del new[k]
        self.write_items(track, new)
        prod = t_seg["producer"]
        if prod is not None and prod in list(self.root):
            self.root.remove(prod)
        for s in (new[k - 1] if k > 0 else None, new[k] if k < len(new) else None):
            if s is not None and s["type"] == "clip":
                self.refresh_filters(s)
        return d

    def set_dissolve(self, track, seg, d):
        """A dissolve of d frames from the clip right before `seg` into `seg` (d = 0 takes it out). The clip slides
 left over the end of the one before, as dragging it onto its neighbour does in Shotcut, and the clips after
 it on the track follow. Returns (old frames, new frames)."""
        old = self.dissolve_before(track, seg)
        old_d = 0
        if old is not None:
            old_d = self.remove_dissolve(track, old)
            seg = next(s for s in self.items(track) if s.get("entry") is seg["entry"])
        if d == 0:
            if old is None:
                raise _err("not_found", "there is no dissolve before %s on %s" % (seg["name"], track.name))
            return old_d, 0
        segs = self.items(track)
        k = self._seg_index(segs, seg)
        a = segs[k - 1] if k > 0 else None
        if a is None or a["type"] != "clip":
            raise _err("app_error", "%s does not follow another clip directly on %s; a dissolve needs the clip before "
                                    "it to end where it starts" % (seg["name"], track.name))
        if d >= a["length"] or d >= seg["length"]:
            raise _err("bad_argument", "a %s dissolve is longer than %s or %s" % (
                fmt_secs(d, self.fps), a["name"], seg["name"]))
        a2, b2 = dict(a), dict(seg)
        a2["out"] -= d
        a2["length"] -= d
        b2["in"] += d
        b2["length"] -= d
        prod = self._new_transition(track, a2, b2, d)
        entry = ET.Element("entry", {"producer": prod.get("id")})
        t = {"type": "transition", "length": d, "in": 0, "out": d - 1, "entry": entry, "producer": prod,
             "name": self.caption(prod)}
        self.write_items(track, segs[:k - 1] + [a2, t, b2] + segs[k + 1:])
        self.refresh_filters(a2)
        self.refresh_filters(b2)
        return old_d, d

    def relink_transitions(self):
        """Keep every transition joined to the clips beside it after an edit: its two tracks play the end of the
 clip before and the start of the clip after (a split gives a half its own producer; a trim moves an in or
 out point). A transition left without a clip on each side, or whose clips' media do not reach, is refused
 before anything is saved."""
        for track in self.tracks():
            segs = self.items(track)
            for k, t in enumerate(segs):
                if t["type"] != "transition":
                    continue
                a = segs[k - 1] if k > 0 else None
                b = segs[k + 1] if k + 1 < len(segs) else None
                if a is None or b is None or a["type"] != "clip" or b["type"] != "clip":
                    raise _err("app_error", "a dissolve on %s would be left without a clip on each side; take the "
                                            "dissolve out first" % track.name)
                d = t["length"]
                tracks = t["producer"].findall("track")
                if len(tracks) != 2:
                    continue
                if a["out"] + d > self.media_length(a["producer"]) - 1 or b["in"] - d < 0:
                    raise _err("app_error", "the media of %s or %s does not reach far enough for the dissolve "
                                            "between them" % (a["name"], b["name"]))
                for el, s, i, o in ((tracks[0], a, a["out"] + 1, a["out"] + d), (tracks[1], b, b["in"] - d,
                                                                                b["in"] - 1)):
                    old = el.get("producer")
                    new = s["producer"].get("id")
                    if old != new:
                        ids = self.by_id()
                        was = ids.get(old)
                        if was is not None and get_prop(was, "resource") != get_prop(s["producer"], "resource"):
                            raise _err("app_error", "a clip cannot go between a dissolve and its clips; take the "
                                                    "dissolve out first")
                        el.set("producer", new)
                    el.set("in", self.clock(i))
                    el.set("out", self.clock(o))

    # ================================================================ writing a track back
    def write_items(self, track, segs):
        """Replace the track's entries and blanks with segs (merging blanks, dropping a trailing blank)."""
        merged = []
        for s in segs:
            if s["type"] == "blank":
                if s["length"] <= 0:
                    continue
                if merged and merged[-1]["type"] == "blank":
                    merged[-1] = {"type": "blank", "length": merged[-1]["length"] + s["length"]}
                    continue
                merged.append({"type": "blank", "length": s["length"]})
            else:
                merged.append(s)
        while merged and merged[-1]["type"] == "blank":
            merged.pop()
        pl = track.playlist
        keep = [c for c in list(pl) if c.tag not in ("entry", "blank")]
        for c in list(pl):
            pl.remove(c)
        props_ = [c for c in keep if c.tag == "property"]
        others = [c for c in keep if c.tag != "property"]
        for c in props_:
            pl.append(c)
        for s in merged:
            if s["type"] == "blank":
                pl.append(ET.Element("blank", {"length": self.clock(s["length"])}))
            else:
                e = s["entry"]
                e.set("in", self.clock(s["in"]))
                e.set("out", self.clock(s["out"]))
                pl.append(e)
        for c in others:
            pl.append(c)

    def normalize(self):
        """Keep the background track and the tractor as long as the timeline, as Shotcut does on load."""
        if self.tractor is None:
            return
        n = max(self.length(), 1)
        ids = self.by_id()
        self.tractor.set("in", self.clock(0))
        self.tractor.set("out", self.clock(n - 1))
        bg = ids.get("background")
        black = ids.get("black")
        if bg is not None:
            for e in bg.findall("entry"):
                e.set("in", self.clock(0))
                e.set("out", self.clock(n - 1))
        if black is not None:
            black.set("in", self.clock(0))
            black.set("out", self.clock(n - 1))
            set_prop(black, "length", self.clock(n))

    # ================================================================ clip producers
    def make_producer(self, path, media, track):
        """A timeline clip's own producer, as Shotcut writes one (a chain for audio and video, qimage for stills)."""
        cap = os.path.basename(path)
        if media["kind"] == "image":
            n = int(IMAGE_LENGTH_S * self.fps)
            el = ET.Element("producer", {"id": self.new_id("producer"), "in": self.clock(0), "out": self.clock(n - 1)})
            for k, v in (("length", self.clock(n)), ("eof", "pause"), ("resource", path), ("ttl", "1"),
                         ("aspect_ratio", "1"), ("seekable", "1"), ("format", "1"), ("mlt_service", "qimage"),
                         ("shotcut:skipConvert", "0"), ("shotcut:caption", cap), ("shotcut:hash", file_hash(path)),
                         ("ignore_points", "0"), ("xml", "was here")):
                set_prop(el, k, v)
            return el, n
        n = int(round(Fraction(str(media["duration_s"])) * self.fps))
        n = max(n, 1)
        el = ET.Element("chain", {"id": self.new_id("chain"), "out": self.clock(n - 1)})
        pairs = [("length", self.clock(n)), ("eof", "pause"), ("resource", path),
                 ("mlt_service", "avformat-novalidate"), ("seekable", "1")]
        ai = media.get("audio_index")
        vi = media.get("video_index")
        pairs.append(("audio_index", str(ai if ai is not None else -1)))
        pairs.append(("video_index", str(vi if vi is not None else -1)))
        pairs += [("shotcut:skipConvert", "0"), ("shotcut:hash", file_hash(path)), ("ignore_points", "0"),
                  ("shotcut:caption", cap), ("xml", "was here")]
        for k, v in pairs:
            set_prop(el, k, v)
        return el, n

    def insert_producer(self, el, track):
        """Producers are defined before the playlist that uses them."""
        idx = list(self.root).index(track.playlist)
        self.root.insert(idx, el)

    def clone_producer(self, prod, track):
        """A copy of a clip's producer with fresh ids (Shotcut gives each half of a split its own producer)."""
        el = copy.deepcopy(prod)
        prefix = "chain" if el.tag == "chain" else "producer"
        el.set("id", self.new_id(prefix))
        self.insert_producer(el, track)
        for f in el.iter("filter"):
            f.set("id", self.new_id("filter"))
        return el

    def media_length(self, prod):
        n = self.frames(get_prop(prod, "length"), None)
        if n is None:
            n = self.frames(prod.get("out"), 0) + 1
        return n

    def drop_producer_if_unused(self, prod):
        if prod is None:
            return
        pid = prod.get("id")
        for e in self.root.iter("entry"):
            if e.get("producer") == pid:
                return
        for t in self.root.iter("track"):
            if t.get("producer") == pid:
                return
        if prod in list(self.root):
            self.root.remove(prod)

    # ================================================================ filters on a clip
    def clip_filters(self, prod):
        return [f for f in prod.findall("filter") if get_prop(f, "shotcut:hidden") != "1"]

    def find_filter(self, prod, name):
        return [f for f in prod.findall("filter") if filter_name(f) == name]

    def refresh_filters(self, seg):
        """After a trim or split: every filter on the clip spans the clip's new in and out; fades are redrawn."""
        prod = seg["producer"]
        if prod is None:
            return
        i, o = seg["in"], seg["out"]
        for f in prod.findall("filter"):
            if get_prop(f, "shotcut:hidden") == "1":
                continue
            f.set("in", self.clock(i))
            f.set("out", self.clock(o))
            name = filter_name(f)
            if name and name.startswith("Fade"):
                key = "shotcut:animIn" if " In " in name else "shotcut:animOut"
                d = self.frames(get_prop(f, key), 0) or int(round(self.fps))
                self._fade_keys(f, name, d, o - i + 1)

    def _fade_keys(self, f, name, d, clip_len):
        d = max(2, min(int(d), clip_len))
        audio = FILTERS[name]["audio"]
        prop = "level"
        if not audio and get_prop(f, "alpha") not in (None, "1"):
            prop = "alpha"
        lo, hi = ("-60", "0") if audio else ("0", "1")
        if " In " in name:
            keys = "%s=%s;%s=%s" % (self.clock(0), lo, self.clock(d - 1), hi)
        else:
            keys = "%s=%s;%s=%s" % (self.clock(clip_len - d), hi, self.clock(clip_len - 1), lo)
        set_prop(f, prop, keys)

    def set_filter(self, seg, name, remove=False, seconds=None, level_db=None, text=None, position=None,
                   percent=None, rect=None):
        prod = seg["producer"]
        if prod is None or seg["type"] != "clip":
            raise _err("app_error", "filters go on a clip, not on a transition")
        existing = self.find_filter(prod, name)
        if remove:
            if not existing:
                raise _err("not_found", "the clip has no %s filter" % name)
            for f in existing:
                prod.remove(f)
            return "removed"
        spec = FILTERS[name]
        clip_len = seg["out"] - seg["in"] + 1
        if existing:
            f = existing[0]
            action = "changed"
        else:
            f = ET.Element("filter", {"id": self.new_id("filter")})
            # Shotcut lists clip filters in the order they were added, after the clip's properties
            prod.append(f)
            action = "added"
        f.set("in", self.clock(seg["in"]))
        f.set("out", self.clock(seg["out"]))
        if name.startswith("Fade"):
            secs = FADE_DEFAULT_S if seconds is None else seconds
            d = int(round(Fraction(str(secs)) * self.fps))
            if d < 1:
                raise _err("bad_argument", "a fade lasts at least one frame")
            if d > clip_len:
                raise _err("bad_argument", "a %s fade does not fit in a %s clip" % (
                    fmt_secs(d, self.fps), fmt_secs(clip_len, self.fps)))
            if not spec["audio"]:
                set_prop(f, "alpha", "1")
            set_prop(f, "mlt_service", spec["service"])
            set_prop(f, "shotcut:filter", spec["id"])
            key = "shotcut:animIn" if " In " in name else "shotcut:animOut"
            set_prop(f, key, self.clock(d))
            self._fade_keys(f, name, d, clip_len)
            return action
        if name == "Gain / Volume":
            if level_db is None:
                raise _err("bad_argument", "Gain / Volume needs level_db, the change in decibels (for example -12)")
            try:
                db = float(level_db)
            except (TypeError, ValueError):
                raise _err("bad_argument", "level_db must be a number of decibels")
            if not -70.0 <= db <= 24.0:
                raise _err("bad_argument", "level_db must be from -70 to 24 dB")
            set_prop(f, "window", "75")
            set_prop(f, "max_gain", "20dB")
            set_prop(f, "level", ("%g" % db))
            set_prop(f, "mlt_service", "volume")
            set_prop(f, "shotcut:filter", "audioGain")
            return action
        if name == "Mute":
            set_prop(f, "gain", "0")
            set_prop(f, "mlt_service", "volume")
            set_prop(f, "shotcut:filter", "muteVolume")
            return action
        if name == "Text: Simple":
            if text is None or not str(text).strip():
                if action == "added":
                    prod.remove(f)
                raise _err("bad_argument", "Text: Simple needs the text to show")
            pos = (position or "lower third").strip().lower()
            if pos not in TEXT_POSITIONS:
                if action == "added":
                    prod.remove(f)
                raise _err("bad_argument", "position must be one of %s" % ", ".join(TEXT_POSITIONS))
            rect, halign, valign = TEXT_POSITIONS[pos]
            lines = max(1, str(text).count("\n") + 1)
            for k, v in (("argument", str(text)), ("geometry", rect), ("family", "Sans"),
                         ("size", str(int(self.height / lines))), ("weight", "400"), ("style", "normal"),
                         ("fgcolour", "#ffffffff"), ("bgcolour", "#00000000"), ("olcolour", "#aa000000"),
                         ("pad", "0"), ("halign", halign), ("valign", valign), ("outline", "3"),
                         ("opacity", "1"), ("mlt_service", "dynamictext"), ("shotcut:filter", "dynamicText"),
                         ("shotcut:usePointSize", "0"), ("shotcut:animIn", self.clock(0)),
                         ("shotcut:animOut", self.clock(0))):
                set_prop(f, k, v)
            return action
        if name in ("Brightness", "Opacity"):
            top = 200.0 if name == "Brightness" else 100.0
            if percent is None:
                if action == "added":
                    prod.remove(f)
                raise _err("bad_argument", "%s needs percent, from 0 to %d (100 leaves the clip as it is)" % (
                    name, top) if name == "Brightness" else "Opacity needs percent, from 0 (invisible) to 100")
            try:
                pc = float(percent)
            except (TypeError, ValueError):
                pc = -1.0
            if not 0.0 <= pc <= top:
                if action == "added":
                    prod.remove(f)
                raise _err("bad_argument", "percent must be from 0 to %d for %s" % (top, name))
            v = "%g" % (pc / 100.0)
            if name == "Brightness":
                set_prop(f, "level", v)
                set_prop(f, "mlt_service", "brightness")
                set_prop(f, "rgb_only", "1")
                del_prop(f, "shotcut:filter")
            else:
                for k, val in (("start", "1"), ("level", "1"), ("alpha", v), ("opacity", v),
                               ("mlt_service", "brightness"), ("shotcut:filter", "brightnessOpacity")):
                    set_prop(f, k, val)
            return action
        if name == "Size, Position & Rotate":
            box = parse_rect(rect, self.width, self.height)
            if box is None:
                if action == "added":
                    prod.remove(f)
                raise _err("bad_argument", "Size, Position & Rotate needs rect: x, y, width and height in pixels of "
                                           "the %dx%d frame, for example 960 40 280 158" % (self.width, self.height))
            x, y, w, h = box
            for k, val in (("background", "color:#00000000"), ("mlt_service", "affine"),
                           ("shotcut:filter", "affineSizePosition"), ("transition.fill", "0"),
                           ("transition.distort", "0"), ("transition.rect", "%g %g %g %g 1" % (x, y, w, h)),
                           ("transition.valign", "middle"), ("transition.halign", "center"),
                           ("transition.fix_rotate_x", "0"), ("transition.threads", "0")):
                set_prop(f, k, val)
            return action
        raise _err("bad_argument", "unknown filter %s" % name)

    # ================================================================ summary for the checker
    def summary(self):
        tracks = []
        for tr in self.display_tracks():
            clips = []
            its = self.items(tr)
            for k, it in enumerate(its):
                if it["type"] == "blank":
                    continue
                prod = it["producer"]
                p = props(prod) if prod is not None else {}
                row = {"name": it["name"], "type": it["type"], "start": it["start"], "end": it["start"] + it["length"],
                       "in": it["in"], "out": it["out"], "file": p.get("resource", ""),
                       "start_tc": self.clock(it["start"]), "end_tc": self.clock(it["start"] + it["length"])}
                if prod is not None:
                    row["filters"] = [_filter_row(f) for f in self.clip_filters(prod)]
                if it["type"] == "transition":
                    # type transition: clip checks skip it; mlt_transition reads these fields
                    row["file"] = ""
                    row["transition"] = it["name"].lower()
                    row["frames"] = it["length"]
                    row["seconds"] = float(Fraction(it["length"]) / self.fps)
                    row["from"] = its[k - 1]["name"] if k > 0 and its[k - 1]["type"] == "clip" else None
                    row["to"] = its[k + 1]["name"] if k + 1 < len(its) and its[k + 1]["type"] == "clip" else None
                clips.append(row)
            tracks.append({"name": tr.name, "kind": tr.kind, "clips": clips,
                           "hidden": tr.track_el.get("hide", ""), "filters": [
                               _filter_row(f) for f in tr.playlist.findall("filter")
                               if get_prop(f, "shotcut:hidden") != "1"]})
        return {"path": self.path, "fps": [self.fps.numerator, self.fps.denominator], "width": self.width,
                "height": self.height, "video_mode": self.profile.get("description"), "length": self.length(),
                "length_tc": self.clock(self.length()), "tracks": tracks}


def filter_name(f):
    """The Filters panel name of a filter element, as Shotcut finds its metadata: by shotcut:filter, else by
 mlt_service (so a brightness filter with no shotcut:filter is Brightness)."""
    fid = get_prop(f, "shotcut:filter")
    if fid:
        return FILTER_BY_ID.get(fid, fid)
    svc = get_prop(f, "mlt_service") or ""
    return "Brightness" if svc == "brightness" else svc


def _filter_row(f):
    p = props(f)
    name = filter_name(f)
    row = {"name": name, "service": p.get("mlt_service", ""), "in": f.get("in"), "out": f.get("out")}
    for k in ("level", "gain", "argument", "geometry", "halign", "valign", "shotcut:animIn", "shotcut:animOut",
              "alpha", "opacity", "transition.rect"):
        if k in p:
            row[k] = p[k]
    return row


# ============================================================================================== timeline edits
def _split_seg(project, seg, at):
    """Split a clip segment at timeline frame `at` (strictly inside): two segments, the second on a copy."""
    k = at - seg["start"]
    if not 0 < k < seg["length"]:
        raise ValueError("split point outside the clip")
    if seg["type"] == "transition":
        raise _err("app_error", "the time falls inside a transition; pick a time inside a clip")
    a = dict(seg)
    b = dict(seg)
    a["out"] = seg["in"] + k - 1
    a["length"] = k
    b["in"] = seg["in"] + k
    b["start"] = at
    b["length"] = seg["length"] - k
    return a, b


def _materialize_split(project, track, a, b):
    """Give the second half of a split its own entry and producer (Shotcut copies the clip's producer)."""
    if b["producer"] is not None:
        b["producer"] = project.clone_producer(b["producer"], track)
        b["entry"] = ET.Element("entry", {"producer": b["producer"].get("id")})
    else:
        b["entry"] = copy.deepcopy(a["entry"])
    project.refresh_filters(a)
    project.refresh_filters(b)
    return a, b


def _cut_range(project, track, segs, a, b):
    """Split the track at timeline frames a and b (a <= b): (before a, between a and b, from b on), as lists of
 segments. A clip that spans a cut point is split there."""
    before, mid, after = [], [], []
    t = 0
    for s in segs:
        s = dict(s)
        s["start"] = t
        end = t + s["length"]
        t = end
        if end <= a:
            before.append(s)
            continue
        if s["start"] >= b:
            after.append(s)
            continue
        cur = s
        if cur["start"] < a:
            if cur["type"] == "blank":
                before.append({"type": "blank", "start": cur["start"], "length": a - cur["start"]})
                cur = {"type": "blank", "start": a, "length": end - a}
            else:
                x, y = _split_seg(project, cur, a)
                x, y = _materialize_split(project, track, x, y)
                before.append(x)
                cur = y
        if cur["start"] >= b:
            after.append(cur)
            continue
        if cur["start"] + cur["length"] > b:
            if cur["type"] == "blank":
                mid.append({"type": "blank", "start": cur["start"], "length": b - cur["start"]})
                after.append({"type": "blank", "start": b, "length": cur["start"] + cur["length"] - b})
            else:
                x, y = _split_seg(project, cur, b)
                x, y = _materialize_split(project, track, x, y)
                mid.append(x)
                after.append(y)
        else:
            mid.append(cur)
    return before, mid, after


def place(project, track, seg, start, mode):
    """Put a clip segment on a track at timeline frame `start`: overwrite (replace what is there) or insert
 (push what follows to the right)."""
    segs = project.items(track)
    end_of_track = segs[-1]["start"] + segs[-1]["length"] if segs else 0
    if start > end_of_track:
        segs = segs + [{"type": "blank", "start": end_of_track, "length": start - end_of_track}]
    if mode == "insert":
        before, _, after = _cut_range(project, track, segs, start, start)
        removed = []
    else:
        before, removed, after = _cut_range(project, track, segs, start, start + seg["length"])
    new = before + [seg] + after
    project.write_items(track, new)
    for s in removed:
        if s["type"] != "blank":
            project.drop_producer_if_unused(s["producer"])
    return removed


# ============================================================================================== Shotcut, the app
def _tmpdir():
    return os.environ.get("TMPDIR") or "/tmp"


def socket_path():
    return os.path.join(_tmpdir(), SOCKET_NAME)


def _sh(argv, timeout=8.0):
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    try:
        p = subprocess.run(list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, env=env,
                           universal_newlines=True)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", "%s not installed" % argv[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


class ShotcutApp(object):
    """The running Shotcut: its main window title, the project it shows, reopening and launching."""

    def __init__(self, sh=None):
        self.sh = sh or _sh

    def windows(self):
        rc, out, _ = self.sh(["wmctrl", "-l", "-x", "-p", "-G"])
        if rc != 0:
            return []
        wins = []
        for line in out.splitlines():
            parts = line.split(None, 9)
            if len(parts) < 9:
                continue
            title = parts[9] if len(parts) > 9 else ""
            wins.append({"id": parts[0], "pid": parts[2], "rect": [int(v) for v in parts[3:7]],
                         "wm_class": parts[7], "title": title})
        return wins

    def main_windows(self):
        return [w for w in self.windows() if w["title"].endswith(" - Shotcut")]

    def dialogs(self):
        """Shotcut's message boxes and dialogs: its windows that are not the main window."""
        return [w for w in self.windows() if "shotcut" in w["wm_class"].lower()
                and not w["title"].endswith(" - Shotcut")]

    def state(self):
        """{running, project (path or None), modified, title}.

 Shotcut's title is '<path>[*] - <mode> - Shotcut' (MainWindow::updateWindowTitle), and the path is elided at
 the left to a quarter of the window's width (Qt::ElideLeft, an ellipsis U+2026 first): a window that is not
 maximized, or a long path, shows '\u2026e/user/Videos/cut/cut.mlt - 1280x720 25.00fps 2ch - Shotcut'. An
 elided path is completed from the paths Shotcut itself logged as opened and the last path these ops sent.
 """
        mains = self.main_windows()
        if not mains:
            return {"running": False, "project": None, "modified": False, "title": None, "windows": 0}
        title = mains[0]["title"]
        parts = title.rsplit(" - ", 2)   # the path may itself hold " - "; the mode and the app name never do
        head = parts[0] if len(parts) == 3 else title.split(" - ")[0]
        modified = head.endswith("*")
        path = head[:-1] if modified else head
        elided = path.startswith(ELLIPSES)
        if elided:
            path = self.complete_elided(path)
        project = path if path and path.startswith("/") and path.endswith((".mlt", ".xml")) else None
        return {"running": True, "project": project, "modified": modified, "title": title, "windows": len(mains),
                "elided": elided}

    def opened_paths(self):
        """Paths Shotcut logged as opened in this session (its log is rewritten at each start), newest first."""
        text = self._log_since(0)
        found = re.findall(r'<MainWindow::open> "([^"]+)"', text)
        out = []
        for path in reversed(found):
            if path not in out:
                out.append(path)
        return out

    def remembered(self):
        try:
            with open(LAST_PROJECT_PATH) as f:
                return f.read().strip() or None
        except (IOError, OSError):
            return None

    def remember(self, path):
        try:
            os.makedirs(os.path.dirname(LAST_PROJECT_PATH), exist_ok=True)
            tmp = LAST_PROJECT_PATH + ".tmp"
            with open(tmp, "w") as f:
                f.write(path)
            os.replace(tmp, LAST_PROJECT_PATH)
        except (IOError, OSError):
            pass

    def complete_elided(self, shown):
        """The full path whose end is what the title shows after its ellipsis, or None when none fits."""
        tail = shown
        for e in ELLIPSES:
            if tail.startswith(e):
                tail = tail[len(e):]
                break
        if not tail:
            return None
        cands = self.opened_paths()
        mem = self.remembered()
        if mem and mem not in cands:
            cands.append(mem)
        for path in cands:
            if path.endswith(tail):
                return path
        return None

    def log_size(self):
        try:
            return os.path.getsize(LOG_PATH)
        except OSError:
            return 0

    def _log_since(self, offset):
        try:
            with open(LOG_PATH, "rb") as f:
                size = os.path.getsize(LOG_PATH)
                f.seek(offset if offset <= size else 0)
                return f.read().decode("utf-8", "replace")
        except (IOError, OSError):
            return ""

    def send_open(self, path):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(3.0)
        try:
            s.connect(socket_path())
            self.remember(path)
            s.sendall(path.encode("utf-8"))
        except (OSError, socket.error) as e:
            raise _err("unavailable", "Shotcut's file-open channel is not answering (%s)" % e)
        finally:
            s.close()

    def reopen(self, path, timeout=RELOAD_TIMEOUT_S):
        """Make the running Shotcut open `path` (the same file again after an edit) and wait until it has."""
        st = self.state()
        if not st["running"]:
            return self.launch(path)
        if st["windows"] > 1:
            raise _err("app_error", "more than one Shotcut window is open")
        if st["modified"]:
            raise _err("app_error", "Shotcut shows unsaved changes in %s, so it would ask before reopening" % (
                os.path.basename(st["project"] or "the project")))
        if self.dialogs():
            raise _err("app_error", "a Shotcut dialog is open")
        off = self.log_size()
        self.send_open(path)
        done = '<MainWindow::open> "%s"' % path
        failed = "Failed to open %s" % path
        deadline = time.time() + timeout
        while time.time() < deadline:
            text = self._log_since(off)
            if failed in text:
                raise _err("app_error", "Shotcut could not open %s" % os.path.basename(path), effect="unknown")
            if any(line.startswith("[Info") and done in line for line in text.splitlines()):
                break
            time.sleep(0.05)
        else:
            raise _err("timeout", "Shotcut did not finish opening %s" % os.path.basename(path), effect="unknown")
        time.sleep(SETTLE_S)
        st = self.state()
        if self.dialogs():
            raise _err("app_error", "Shotcut opened a dialog while opening %s" % os.path.basename(path),
                       effect="unknown")
        return st

    def launch(self, path, timeout=LAUNCH_TIMEOUT_S):
        """Start Shotcut on `path` (only when none runs: Shotcut is not single-instance) and wait until it shows it.

 Done when the title shows the project, or Shotcut's log says it opened it (a slow start under load can
 draw the window late). With no sound server Shotcut's player stays black, so SDL gets its dummy driver.
 """
        exe = os.path.join(SHOTCUT_DIR, "shotcut")
        if not os.path.exists(exe):
            raise _err("unavailable", "Shotcut is not installed at %s" % SHOTCUT_DIR)
        env = launch_env(os.environ)
        self.remember(path)
        subprocess.Popen([exe, "--noupgrade", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, cwd=os.path.dirname(path) or HOME, env=env, close_fds=True,
                         start_new_session=True)
        done = '<MainWindow::open> "%s"' % path
        deadline = time.time() + timeout
        logged = False
        while time.time() < deadline:
            st = self.state()
            if st["running"] and st["project"] == path:
                self.maximize()
                return self.state()
            if not logged and done in self._log_since(0):
                logged = True
            if logged and st["running"]:
                time.sleep(SETTLE_S)
                self.maximize()
                return self.state()
            time.sleep(0.2)
        raise _err("timeout", "Shotcut did not open %s in time" % os.path.basename(path), effect="unknown")

    def maximize(self):
        """Maximize the main window as a user would (CUW_SHOTCUT_MAXIMIZE=0 leaves it as it is)."""
        if os.environ.get("CUW_SHOTCUT_MAXIMIZE", "1") != "1":
            return False
        mains = self.main_windows()
        if not mains:
            return False
        rc, _, _ = self.sh(["wmctrl", "-i", "-r", mains[0]["id"], "-b", "add,maximized_vert,maximized_horz"])
        return rc == 0

    # The playhead. Shotcut's player has a position box in its "Current/Total Times" tool bar (a TimeSpinBox whose
    # value is the frame); setting its value through the accessibility bus seeks the player and moves the Timeline's
    # playhead, exactly as typing a time there does (probed on 26.9.27: 1.0 s, no dialog).
    def player_tab(self):
        """"source" when the player shows its Source tab, "already" for its Project tab, None when unknown."""
        return _player_project_tab()

    def player_position(self):
        """The playhead's frame, or None when the accessibility bus cannot read it or the player shows its Source
 tab (the position box then holds the source clip's position, not the timeline's)."""
        if _player_project_tab(switch=False) == "source":
            return None
        node = _player_spin()
        if node is None:
            return None
        try:
            return int(round(node.queryValue().currentValue))
        except Exception:
            return None

    def raise_window(self):
        """Bring the main window to the front, so the picture that plays is the one on the screen."""
        mains = self.main_windows()
        if not mains:
            return False
        rc, _, _ = self.sh(["wmctrl", "-i", "-a", mains[0]["id"]])
        return rc == 0

    def playhead(self):
        """The playhead's frame from the position box (one walk of the accessibility tree), or None. Only for a
 paused player: while Shotcut plays, every walk takes 8 to 12 s (measured on 26.9.27, slot 25)."""
        node = _player_spin()
        if node is None:
            return None
        try:
            return int(round(node.queryValue().currentValue))
        except Exception:
            return None

    def press_play(self):
        """Press the player's Play/Pause button; True when it was pressed. The button is found by the accessibility
 walk (about 1 s paused, 12 s while playing), and its centre is remembered with the window's rectangle: the
 next press, which is usually the pause, clicks that point with xdotool instead of walking."""
        mains = self.main_windows()
        rect = mains[0]["rect"] if mains else None
        st = _play_state_load()
        pt = st.get("button")
        if pt and rect and st.get("rect") == rect:
            self.raise_window()          # a click lands on whatever is at that point of the screen
            time.sleep(0.2)
            rc, _, _ = self.sh(["xdotool", "mousemove", str(pt[0]), str(pt[1]), "click", "1"])
            if rc == 0:
                return True
        node = _player_play_button()
        if node is None:
            return False
        try:
            import pyatspi
            e = node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
            st = _play_state_load()
            st["button"], st["rect"] = [int(e.x + e.width // 2), int(e.y + e.height // 2)], rect
            _play_state_save(st)
        except Exception:
            pass
        try:
            node.queryAction().doAction(0)
            return True
        except Exception:
            return False

    def seek(self, frame):
        """Move the playhead to `frame`; True when the position box then shows it (the player's Project tab must be
 in front: see do_seek)."""
        node = _player_spin()
        if node is None:
            return False
        try:
            node.queryValue().currentValue = float(int(frame))
            time.sleep(0.15)
            return int(round(node.queryValue().currentValue)) == int(frame)
        except Exception:
            return False


def _pulse_available(env):
    """Is a PulseAudio (or PipeWire's pulse) server reachable the way SDL would look for it?"""
    if env.get("PULSE_SERVER"):
        return True
    run = env.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return os.path.exists(os.path.join(run, "pulse", "native"))


def launch_env(base):
    """The environment Shotcut starts with: the display, accessibility on (locate reads the Timeline through
 AT-SPI), and SDL's dummy audio driver when no sound server answers (the player is black without one)."""
    env = dict(base)
    env.setdefault("DISPLAY", ":0")
    env.setdefault("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "1")
    if "SDL_AUDIODRIVER" not in env and not _pulse_available(env):
        env["SDL_AUDIODRIVER"] = "dummy"
    return env


APP_CONTROL = ShotcutApp()


# ============================================================================================== op helpers
def _current(app=None):
    """The project Shotcut has open, loaded from its file."""
    app = app or APP_CONTROL
    st = app.state()
    if not st["running"]:
        raise _err("unavailable", "Shotcut is not open")
    if not st["project"]:
        raise _err("not_found", "Shotcut has no saved project open; open or create a project first")
    if st["modified"]:
        raise _err("app_error", "Shotcut shows unsaved changes in %s" % os.path.basename(st["project"]))
    return Project.load(st["project"])


def fit_view(project, lay=None):
    """Keep every track and the whole timeline in view, as an editor would before showing someone the edit: the
 agent cannot scroll the Timeline. Only ever shrinks: the track rows (shotcut:trackHeight, a row is twice it,
 10 at least) when the tracks are taller than the Timeline panel, and the zoom (shotcut:scaleFactor, pixels per
 frame) when the timeline is wider than the panel, to what Shotcut's own "Zoom Timeline to Fit" gives.
 Returns what changed."""
    lay = lay or load_layout()
    t = project.tractor
    if t is None:
        return {}
    changed = {}
    n = len(project.display_tracks())
    fit_h = int(lay.get("fit_h", 160))
    th = int(float(get_prop(t, "shotcut:trackHeight") or 50))
    if n and n * 2 * th > fit_h:
        new = max(10, fit_h // (2 * n))
        if new < th:
            set_prop(t, "shotcut:trackHeight", str(new))
            changed["track_height"] = new
    length = project.length()
    fit_w = float(lay.get("fit_w", 1600))
    scale = float(get_prop(t, "shotcut:scaleFactor") or 0) or 1.01
    if length > 0 and length * scale > fit_w - 50:
        new = max(0.01, round((fit_w - 50) / float(length), 4))
        if new < scale:
            set_prop(t, "shotcut:scaleFactor", repr(new))
            changed["scale"] = new
    return changed


def _commit(project, app=None):
    """Save the edit and make Shotcut reopen the file. Reopening puts Shotcut's playhead back at the start, so the
 playhead is read before and set again after (clamped to the new length): the player keeps showing the moment
 that was in view. Best effort: a playhead that cannot be read or set never fails the edit."""
    app = app or APP_CONTROL
    project.relink_transitions()   # refuses a broken transition before anything is written
    fit_view(project)
    project.save()
    pos = _try(getattr(app, "player_position", None))
    app.reopen(project.path)
    if pos:
        last = max(project.length() - 1, 0)
        _try(getattr(app, "seek", None), min(pos, last))
    return pos


def _try(fn, *args):
    if fn is None:
        return None
    try:
        return fn(*args)
    except Exception:
        return None


def _resolve_media(name, project_dir):
    if not isinstance(name, str) or not name.strip():
        raise _err("bad_argument", "name the media file")
    name = os.path.expanduser(name.strip())
    if os.path.isabs(name):
        if not os.path.isfile(name):
            raise _err("not_found", "there is no file %s" % name)
        return name
    # A relative name is read from the project's own folder only, as Shotcut's file dialog opens there: the agent
    # finds the file on screen (the Files or Playlist panel, a file dialog) and names it, nothing searches for it.
    p = os.path.join(project_dir or HOME, name)
    if not os.path.isfile(p):
        raise _err("not_found", "there is no file %s in the project's folder; give the file's full path" % name)
    return os.path.realpath(p)


def _mode(value, default="insert"):
    m = (value or default).strip().lower()
    if m not in ("insert", "overwrite"):
        raise _err("bad_argument", "mode is insert or overwrite")
    return m


def _start_frame(project, track, value, what="start"):
    if isinstance(value, str) and value.strip().lower() == "end":
        its = project.items(track)
        return its[-1]["start"] + its[-1]["length"] if its else 0
    return parse_time(value, project.fps, what)


def _is_end(value):
    return isinstance(value, str) and value.strip().lower() == "end"


def _tc(project, f):
    return fmt_time(f, project.fps)


# ============================================================================================== op bodies
def do_open_project(a, app=None):
    app = app or APP_CONTROL
    path = a.get("path")
    if not isinstance(path, str) or not path.strip():
        raise _err("bad_argument", "give the project file, for example /home/user/Videos/promo.mlt")
    path = os.path.expanduser(path.strip())
    if not os.path.isabs(path):
        path = os.path.join(HOME, "Videos", path)
    if not path.endswith(".mlt"):
        path += ".mlt"
    created = False
    if not os.path.exists(path):
        mode = a.get("video_mode")
        if not mode:
            raise _err("bad_argument", "%s does not exist; to create it, give video_mode (%s)" % (
                path, ", ".join(VIDEO_MODES)))
        if not os.path.isdir(os.path.dirname(path)):
            raise _err("not_found", "the folder %s does not exist" % os.path.dirname(path))
        Project.new(path, mode).save(path)
        created = True
    else:
        Project.load(path)  # refuse a file that is not a project before Shotcut sees it
    st = app.state()
    if st["running"] and st["project"] == path and not created:
        app.reopen(path)
    else:
        if st["running"] and st["modified"]:
            raise _err("app_error", "Shotcut shows unsaved changes in %s" % os.path.basename(st["project"] or "it"))
        app.reopen(path)
    verb = "Created and opened" if created else "Opened"
    return {"summary": "%s %s in Shotcut." % (verb, os.path.basename(path)), "project": os.path.basename(path),
            "_detail": {"path": path, "created": created}}


def do_add_clip(a, app=None, probe=None):
    p = _current(app)
    probe = probe or probe_media
    path = _resolve_media(a.get("file"), os.path.dirname(p.path))
    media = probe(path)
    track, made = p.track_or_create(a.get("track") or "")
    start = _start_frame(p, track, a.get("start"), "start")
    prod, n = p.make_producer(path, media, track)
    i = parse_time(a["source_in"], p.fps, "source_in") if a.get("source_in") not in (None, "") else 0
    if a.get("source_out") not in (None, ""):
        o = parse_time(a["source_out"], p.fps, "source_out") - 1
    elif media["kind"] == "image":
        o = i + int(round(Fraction(str(IMAGE_DEFAULT_S)) * p.fps)) - 1
    else:
        o = n - 1
    if o < i:
        raise _err("bad_argument", "source_out must come after source_in")
    if o > n - 1:
        raise _err("bad_argument", "%s is only %s long" % (os.path.basename(path), _tc(p, n)))
    p.insert_producer(prod, track)
    entry = ET.Element("entry", {"producer": prod.get("id")})
    seg = {"type": "clip", "start": start, "length": o - i + 1, "in": i, "out": o, "entry": entry,
           "producer": prod, "name": p.caption(prod)}
    place(p, track, seg, start, _mode(a.get("mode")))
    _commit(p, app)
    name = os.path.basename(path)
    where = "after the last clip" if _is_end(a.get("start")) else "at %s" % a.get("start")
    return {"summary": "Added %s to %s %s%s." % (name, track.name, where, ", a new track" if made else ""),
            "file": a.get("file"), "track": track.name,
            "_detail": {"in": i, "out": o, "start": start, "path": path, "new_track": made}}


def do_trim_clip(a, app=None):
    p = _current(app)
    track = p.find_track(a.get("track"))
    seg = p.find_clip(track, a.get("clip"))
    if seg["type"] != "clip":
        raise _err("app_error", "a dissolve is changed through the clip after it (dissolve_s)")
    ripple = bool(a.get("ripple", False))
    s0, e0 = seg["start"], seg["start"] + seg["length"]
    new_s = parse_time(a["new_start"], p.fps, "new_start") if a.get("new_start") not in (None, "") else s0
    new_e = parse_time(a["new_end"], p.fps, "new_end") if a.get("new_end") not in (None, "") else e0
    dis = a.get("dissolve_s")
    if a.get("new_start") in (None, "") and a.get("new_end") in (None, ""):
        if dis in (None, ""):
            raise _err("bad_argument", "give new_start, new_end, dissolve_s, or more than one of them")
        return _dissolve(p, track, seg, dis, a, app)
    if new_e <= new_s:
        raise _err("bad_argument", "the clip would have no length")
    n = p.media_length(seg["producer"])
    new_in = seg["in"] + (new_s - s0)
    new_out = seg["out"] + (new_e - e0)
    if new_in < 0:
        raise _err("bad_argument", "the clip's media does not reach back to %s" % _tc(p, new_s))
    if new_out > n - 1:
        raise _err("bad_argument", "the clip's media does not reach to %s" % _tc(p, new_e))
    segs = p.items(track)
    idx = next(k for k, s in enumerate(segs) if s.get("entry") is seg["entry"])
    before, after = segs[:idx], segs[idx + 1:]
    new_seg = dict(seg)
    new_seg["in"], new_seg["out"] = new_in, new_out
    new_seg["length"] = new_out - new_in + 1
    if ripple:
        # the clip keeps its place; what follows moves by the change in length
        lead = []
        out_segs = before + lead + [new_seg] + after
        start_after = s0
    else:
        # the clip's edges move on the timeline and gaps open; an edge cannot pass a neighbouring clip
        for s in before + after:
            if s["type"] == "blank":
                continue
            if s["start"] < max(new_e, e0) and s["start"] + s["length"] > min(new_s, s0):
                raise _err("app_error", "%s is in the way; trim with ripple instead" % s["name"])
        if (new_s != s0 and before and before[-1]["type"] == "transition") or \
                (new_e != e0 and after and after[0]["type"] == "transition"):
            raise _err("app_error", "that edge of %s is in a dissolve; trim with ripple instead" % seg["name"])
        rest = before + [{"type": "blank", "start": s0, "length": seg["length"]}] + after
        p.write_items(track, rest)
        p.refresh_filters(new_seg)
        new_seg["start"] = new_s
        place(p, track, new_seg, new_s, "overwrite")
        if dis not in (None, ""):
            return _dissolve(p, track, new_seg, dis, a, app, trimmed=True)
        _commit(p, app)
        return {"summary": "Trimmed %s on %s." % (a.get("clip"), track.name), "clip": a.get("clip"),
                "track": track.name, "_detail": {"in": new_in, "out": new_out, "start": new_s, "ripple": False}}
    p.write_items(track, out_segs)
    p.refresh_filters(new_seg)
    if dis not in (None, ""):
        return _dissolve(p, track, new_seg, dis, a, app, trimmed=True)
    _commit(p, app)
    return {"summary": "Trimmed %s on %s with ripple." % (a.get("clip"), track.name), "clip": a.get("clip"),
            "track": track.name, "_detail": {"in": new_in, "out": new_out, "start": start_after, "ripple": True}}


def _dissolve(p, track, seg, seconds, a, app, trimmed=False):
    """trim_clip's dissolve_s: make, change or take out the dissolve from the clip before into this one."""
    try:
        secs = Fraction(str(float(seconds)))
    except (TypeError, ValueError):
        raise _err("bad_argument", "dissolve_s is a number of seconds, for example 1, or 0 to take it out")
    if secs < 0:
        raise _err("bad_argument", "dissolve_s cannot be negative")
    d = int(round(secs * p.fps))
    if secs > 0 and d < 1:
        raise _err("bad_argument", "a dissolve lasts at least one frame")
    old_d, new_d = p.set_dissolve(track, seg, d)
    _commit(p, app)
    what = ("Took out the dissolve before %s on %s" if new_d == 0 else
            ("Changed the dissolve before %s on %s to %s" if old_d else "Added a %s dissolve before %s on %s"))
    if new_d == 0:
        summary = what % (a.get("clip"), track.name)
    elif old_d:
        summary = what % (a.get("clip"), track.name, fmt_secs(new_d, p.fps))
    else:
        summary = what % (fmt_secs(new_d, p.fps), a.get("clip"), track.name)
    if trimmed:
        summary = "Trimmed %s and %s" % (a.get("clip"), summary[0].lower() + summary[1:])
    return {"summary": summary + ".", "clip": a.get("clip"), "track": track.name,
            "_detail": {"dissolve_frames": new_d, "was_frames": old_d}}


def do_split_clip(a, app=None):
    p = _current(app)
    track = p.find_track(a.get("track"))
    at = parse_time(a.get("at"), p.fps, "at")
    segs = p.items(track)
    hit = [s for s in segs if s["type"] != "blank" and s["start"] < at < s["start"] + s["length"]]
    if not hit:
        edge = [s for s in segs if s["type"] != "blank" and s["start"] == at]
        if edge:
            raise _err("bad_argument", "%s is already where %s starts; nothing to split" % (
                _tc(p, at), edge[0]["name"]))
        raise _err("not_found", "no clip on %s spans %s" % (track.name, _tc(p, at)))
    seg = hit[0]
    before, _, after = _cut_range(p, track, segs, at, at)
    p.write_items(track, before + after)
    _commit(p, app)
    return {"summary": "Split the clip on %s at %s." % (track.name, a.get("at")), "track": track.name,
            "at": a.get("at"), "_detail": {"clip": seg["name"], "frame": at}}


def do_move_clip(a, app=None):
    p = _current(app)
    track = p.find_track(a.get("track"))
    seg = p.find_clip(track, a.get("clip"))
    if seg["type"] != "clip":
        raise _err("app_error", "a transition moves with its clips")
    dest_name = a.get("to_track") or track.name
    dest, made = p.track_or_create(dest_name)
    mode = _mode(a.get("mode"))
    if a.get("to_start") in (None, ""):
        raise _err("bad_argument", "give to_start, the time where the clip should start")
    to = _start_frame(p, dest, a.get("to_start"), "to_start")
    segs = p.items(track)
    s0, ln = seg["start"], seg["length"]
    # lift the clip from its place: insert mode closes the gap (a ripple move), overwrite leaves it
    rest = []
    for s in segs:
        if s.get("entry") is seg["entry"]:
            if mode == "overwrite":
                rest.append({"type": "blank", "start": s0, "length": ln})
            continue
        rest.append(s)
    p.write_items(track, rest)
    if mode == "insert" and dest.playlist is track.playlist and to > s0:
        to = max(s0, to - ln)  # the time was read on the timeline before the clip was taken out
    moved = dict(seg)
    moved["start"] = to
    place(p, dest, moved, to, mode)
    _commit(p, app)
    where = "after the last clip" if _is_end(a.get("to_start")) else "at %s" % a.get("to_start")
    return {"summary": "Moved %s to %s %s%s." % (a.get("clip"), dest.name, where, ", a new track" if made else ""),
            "clip": a.get("clip"), "track": dest.name, "_detail": {"start": to, "mode": mode}}


def do_remove_clip(a, app=None):
    p = _current(app)
    track = p.find_track(a.get("track"))
    seg = p.find_clip(track, a.get("clip"))
    close = a.get("close_gap")
    close = True if close is None else bool(close)
    if seg["type"] == "transition":
        d = p.remove_dissolve(track, seg)
        _commit(p, app)
        return {"summary": "Removed the dissolve from %s, the clips beside it back to full length." % track.name,
                "clip": a.get("clip"), "track": track.name, "_detail": {"start": seg["start"], "frames": d}}
    # a clip goes with the dissolves at its edges, as in Shotcut: each neighbour gets its frames back first
    for t in [x for x in (p.dissolve_before(track, seg), _dissolve_after(p, track, seg)) if x is not None]:
        p.remove_dissolve(track, t)
    seg = next(s for s in p.items(track) if s.get("entry") is seg["entry"])
    segs = p.items(track)
    rest = []
    for s in segs:
        if s.get("entry") is seg["entry"]:
            if not close:
                rest.append({"type": "blank", "start": s["start"], "length": s["length"]})
            continue
        rest.append(s)
    p.write_items(track, rest)
    p.drop_producer_if_unused(seg["producer"])
    _commit(p, app)
    return {"summary": "Removed %s from %s, %s." % (a.get("clip"), track.name, "gap closed" if close else "gap left"),
            "clip": a.get("clip"), "track": track.name, "_detail": {"start": seg["start"], "name": seg["name"]}}


def _dissolve_after(p, track, seg):
    segs = p.items(track)
    k = p._seg_index(segs, seg)
    return segs[k + 1] if k + 1 < len(segs) and segs[k + 1]["type"] == "transition" else None


def do_set_filter(a, app=None):
    p = _current(app)
    track = p.find_track(a.get("track"))
    seg = p.find_clip(track, a.get("clip"))
    name = a.get("filter")
    canon = {k.lower(): k for k in FILTERS}
    if not isinstance(name, str) or name.strip().lower() not in canon:
        raise _err("bad_argument", "filter must be one of %s" % ", ".join(FILTERS))
    name = canon[name.strip().lower()]
    action = p.set_filter(seg, name, remove=bool(a.get("remove", False)), seconds=a.get("seconds"),
                          level_db=a.get("level_db"), text=a.get("text"), position=a.get("position"),
                          percent=a.get("percent"), rect=a.get("rect"))
    _commit(p, app)
    return {"summary": "%s %s %s %s on %s." % (action.capitalize(), name, "from" if action == "removed" else "on",
                                                a.get("clip"), track.name),
            "clip": a.get("clip"), "track": track.name, "filter": name}


def do_seek(a, app=None):
    """Move the playhead (the player shows that frame). A view action: the project is not changed."""
    app = app or APP_CONTROL
    p = _current(app)
    f = parse_time(a.get("time"), p.fps, "time")
    n = p.length()
    if n <= 0:
        raise _err("app_error", "the timeline is empty")
    if f > n - 1:
        raise _err("bad_argument", "the timeline ends at %s" % _tc(p, n))
    # With the Source tab in front (a clip opened on its own), the position box moves the source clip, not the
    # timeline: the project is opened again first, which brings the Project tab to the front with its own range.
    reopened = False
    if getattr(app, "player_tab", None) is not None and app.player_tab() == "source":
        app.reopen(p.path)
        reopened = True
    seek = getattr(app, "seek", None)
    if seek is None or not seek(f):
        raise _err("unavailable", "Shotcut's player did not take the new position")
    _play_clear()        # a seek through the position box pauses the player (measured, 26.9.27)
    return {"summary": "Moved the playhead to %s." % a.get("time"), "time": a.get("time"),
            "_detail": {"frame": f, "from_source_tab": reopened}}


PLAY_START_S = 0.5
PLAY_STATE = os.path.join(tempfile.gettempdir(), "cuw_shotcut_play.json")


def _play_state_load():
    try:
        with open(PLAY_STATE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _play_state_save(st):
    try:
        tmp = PLAY_STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.replace(tmp, PLAY_STATE)
    except OSError:
        pass


def _play_clear():
    """Playback is known to be off (paused, ended, seeked, or the project reopened): keep the button's place."""
    st = _play_state_load()
    st.pop("until", None)
    st.pop("mtime", None)
    _play_state_save(st)


def _is_playing(p):
    """Whether Shotcut is playing, as these tools know it: do_play wrote when the playback will end and the saved
 project's mtime; a seek, a pause, an edit of the project (it is saved and reopened) or the end passing ends it.
 The Play/Pause button shows no state and the walk that reads the playhead is 10 s while playing, so no probe."""
    st = _play_state_load()
    try:
        mtime = os.path.getmtime(p.path)
    except OSError:
        mtime = None
    return bool(st.get("until")) and time.time() < st["until"] and st.get("mtime") == mtime


def do_play(a, app=None):
    """Play the timeline from the playhead (or from `time`) with sound on, or pause it (pause=true). The player's own
 Play/Pause button is pressed; playback runs on by itself to the end of the timeline. A view action: the project
 is not changed, only the playhead moves."""
    app = app or APP_CONTROL
    p = _current(app)
    pause = a.get("pause")
    if isinstance(pause, str):
        pause = pause.strip().lower() in ("1", "true", "yes")
    btn_press = getattr(app, "press_play", None)
    if btn_press is None:
        raise _err("unavailable", "Shotcut's player cannot be reached")
    n = p.length()
    if n <= 0:
        raise _err("app_error", "the timeline is empty")
    playing = _is_playing(p)
    if pause:
        if playing:
            if not btn_press():
                raise _err("unavailable", "Shotcut's Play/Pause button was not found")
            _play_clear()
            time.sleep(0.3)
            return {"summary": "Paused the playback; the playhead stays where it stopped."}
        return {"summary": "Nothing was playing."}
    f = None
    if a.get("time") not in (None, ""):
        f = parse_time(a.get("time"), p.fps, "time")
        if f > n - 1:
            raise _err("bad_argument", "the timeline ends at %s" % _tc(p, n))
    if playing:                      # the button toggles: pause first, then start again from the wanted place
        if not btn_press():
            raise _err("unavailable", "Shotcut's Play/Pause button was not found")
        _play_clear()
        time.sleep(0.3)
    raise_win = getattr(app, "raise_window", None)
    if raise_win is not None:
        raise_win()                  # the picture that plays must be the one on the screen
    if getattr(app, "player_tab", None) is not None and app.player_tab() == "source":
        app.reopen(p.path)           # with the Source tab in front the player would play the source clip
    if f is None:
        head = getattr(app, "playhead", None)
        cur = head() if head is not None else None
        if cur is not None and cur >= n - 2:
            f = 0                    # at the end there is nothing to play: start over
        else:
            f = cur
    if f is not None and not app.seek(f):
        raise _err("unavailable", "Shotcut's player did not take the new position")
    if not btn_press():
        raise _err("unavailable", "Shotcut's Play/Pause button was not found")
    st = _play_state_load()
    left = (n - f) / float(p.fps) if f is not None else n / float(p.fps)
    try:
        mtime = os.path.getmtime(p.path)
    except OSError:
        mtime = None
    st["until"], st["mtime"] = time.time() + left, mtime
    _play_state_save(st)
    time.sleep(PLAY_START_S)
    where = "the playhead" if f is None else _tc(p, f)
    return {"summary": "Started playing from %s; the picture moves on the screen and the sound plays on the user's "
                       "computer and comes through the shared screen's audio, to the end of the timeline (%s)."
                       % (where, _tc(p, n)),
            "_detail": {"frame": f}}


def export_argv(project, out_path, preset, start=None, end=None, resolution=None):
    """melt's command line for an export: Shotcut's bundled melt, the saved project, Shotcut's preset."""
    if preset not in EXPORT_PRESETS:
        canon = {k.lower(): k for k in EXPORT_PRESETS}
        leaf = {k.split("/")[-1].lower(): k for k in EXPORT_PRESETS}
        key = (preset or "Default").strip().lower()
        preset = canon.get(key) or leaf.get(key)
        if not preset:
            raise _err("bad_argument", "preset must be one of %s" % ", ".join(EXPORT_PRESETS))
    spec = EXPORT_PRESETS[preset]
    melt = os.path.join(SHOTCUT_DIR, "melt")
    if not os.path.exists(melt):
        melt = "melt"
    argv = [melt, "-quiet", project.path]
    if start is not None or end is not None:
        a = parse_time(start, project.fps, "from") if start not in (None, "") else 0
        b = parse_time(end, project.fps, "to") - 1 if end not in (None, "") else project.length() - 1
        if b < a:
            raise _err("bad_argument", "the export range ends before it starts")
        argv += ["in=%d" % a, "out=%d" % b]
    argv += ["-consumer", "avformat:%s" % out_path]
    if "file" in spec:
        argv.append("properties=%s" % spec["file"])
    else:
        for k, v in spec["props"].items():
            argv.append("%s=%s" % (k, v))
        argv.append("g=%d" % int(round(project.fps * spec.get("gop_s", 5))))
    argv += ["real_time=-1", "threads=0"]
    if resolution:
        m = re.match(r"^\s*(\d{2,4})\s*[xX]\s*(\d{2,4})\s*$", str(resolution))
        if not m:
            raise _err("bad_argument", "resolution is width x height, for example 1280x720")
        argv += ["width=%s" % m.group(1), "height=%s" % m.group(2)]
    return argv, spec["ext"]


def do_export(a, ctx=None, app=None):
    p = _current(app)
    name = a.get("file")
    if not isinstance(name, str) or not name.strip():
        raise _err("bad_argument", "name the file to export to")
    out = os.path.expanduser(name.strip())
    if not os.path.isabs(out):
        out = os.path.join(os.path.dirname(p.path), out)
    if not os.path.isdir(os.path.dirname(out)):
        raise _err("not_found", "the folder %s does not exist" % os.path.dirname(out))
    if p.length() <= 0:
        raise _err("app_error", "the timeline is empty")
    argv, ext = export_argv(p, out, a.get("preset") or "Default", a.get("from"), a.get("to"), a.get("resolution"))
    if not os.path.splitext(out)[1]:
        out += "." + ext
        argv[argv.index([x for x in argv if x.startswith("avformat:")][0])] = "avformat:%s" % out
    if ctx is None:
        return {"summary": "Export of %s prepared." % os.path.basename(out), "_detail": {"argv": argv}}
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    jid = ctx.start_job("shotcut-export", argv, cwd=os.path.dirname(p.path), env=env, outputs=[out])
    summary = "Exporting the timeline to %s." % os.path.basename(out)
    if core is not None:
        r = core.job_receipt(jid, summary)      # running; the bridge polls core.job until it ends
    else:
        r = {"summary": summary, "id": jid, "state": "running", "_detail": {}}
    r["file"] = os.path.basename(out)
    r["_detail"].update({"job": jid, "argv": argv, "path": out})
    return r


# ============================================================================================== locate
DEFAULT_LAYOUT = {
    # Measured on Shotcut 26.9.27, window maximized at 1920x1080 with a 19 px title bar (openbox, Xvfb),
    # default Editing layout: the Timeline panel below the player. VM layout replaces these through
    # LAYOUT_PATH ({"tracks_x0": ..., "ruler_y0": ..., "rows_y0": ..., "player": [x0, y0, x1, y1]}).
    "tracks_x0": 166.5,       # screen x of timeline frame 0 when not scrolled
    "rows_y0": 877,           # screen y of the top of the first track row
    "ruler_y0": 857,          # screen y of the ruler's labels
    "header_x0": 0,
    "header_w": 165,
    "visible_w": 1720,        # width of the tracks area
    "player": [529, 115, 1531, 679],   # the player's video area (16:9 inside it)
    "panel": [0, 799, 1920, 1055],     # the Timeline panel; rows below its bottom edge are scrolled out of view
    # what fit_view keeps in view, safe for this layout and the VM's (GNOME dock and top bar; tracks area measured
    # 1669 x 168 px on cuw): the tracks' height and the timeline's width in pixels
    "fit_h": 160,
    "fit_w": 1600,
}


def load_layout():
    lay = dict(DEFAULT_LAYOUT)
    try:
        with open(LAYOUT_PATH) as f:
            lay.update(json.load(f))
    except (IOError, OSError, ValueError):
        pass
    return lay


def _atspi_timeline(retry_s=1.5):
    """Live geometry from the accessibility tree: the ruler labels (time, x) and the track header labels.

 The Timeline is a QQuickWidget: Qt reports its QML items in the coordinates of the offscreen window it renders
 into, which equal screen coordinates only when Qt's idea of the main window's position is (0, 0). The offset is
 the QQuickWidget's own (correct) screen position minus that offscreen window's reported position (measured in
 the the owner container: (0, 0) for a maximized window, (325, 203) for a window at 325, 203)."""
    try:
        import pyatspi  # noqa
    except Exception:
        return None
    deadline = time.time() + retry_s
    while True:
        try:
            out = _atspi_read(pyatspi)
        except Exception:
            out = None
        if out is not None or time.time() >= deadline:
            return out
        time.sleep(0.3)  # the accessibility bus may still be registering Shotcut


def _ext(node):
    import pyatspi
    e = node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    return (e.x, e.y, e.width, e.height)


def _atspi_read(pyatspi):
    desk = pyatspi.Registry.getDesktop(0)
    app = None
    for a in desk:
        if a is not None and (a.name or "").lower() == "shotcut":
            app = a
            break
    if app is None:
        return None
    player = _atspi_player(app)
    panel = _find_node(app, lambda n: n.getRoleName() == "panel" and n.name == "Timeline", 6)
    if panel is None:
        return {"ruler": [], "heads": [], "panel": None, "offset": [0, 0], "player": player} if player else None

    def is_quick(n):
        if n.getRoleName() != "filler":
            return False
        for i in range(min(n.childCount, 4)):
            c = n.getChildAtIndex(i)
            if c is not None and c.getRoleName() == "label" and c.name == "Output":
                return True
        return False

    quick = _find_node(panel, is_quick, 4)
    dx = dy = 0
    if quick is not None:
        qx, qy, qw, qh = _ext(quick)
        for i in range(app.childCount):
            f = app.getChildAtIndex(i)
            if f is not None and f.getRoleName() == "frame" and f.name == "Offscreen":
                fx, fy, fw, fh = _ext(f)
                if (fw, fh) == (qw, qh):
                    dx, dy = qx - fx, qy - fy
                    break
    labels = []
    _collect(quick if quick is not None else panel, labels, 6)
    ruler, heads = [], []
    for name, (x, y, w, h) in labels:
        ext = (x + dx, y + dy, w, h)
        if re.match(r"^\d\d:\d\d:\d\d$", name or ""):
            ruler.append((name, ext))
        elif _TRACK_NAME.match(name or "") or name == "Output":
            heads.append((name, ext))
    px, py, pw, ph = _ext(panel)
    return {"ruler": ruler, "heads": heads, "panel": [px, py, px + pw, py + ph], "offset": [dx, dy],
            "player": player}


def _atspi_player(app):
    """The player's video area [x0, y0, x1, y1] on screen, or None. In Shotcut 26.9 the player is a widget column:
 the video area (a filler holding the video widget and two scroll bars), the scrubber, then the tool bar
 "Current/Total Times". The video area is the largest filler beside that tool bar. Plain QWidgets report true
 screen extents, so this holds for a window anywhere on the screen, maximized or not."""
    bar = _find_node(app, lambda n: n.getRoleName() == "tool bar" and n.name == "Current/Total Times", 8)
    if bar is None:
        return None
    col = bar.parent
    best, area = None, 0
    for i in range(col.childCount):
        c = col.getChildAtIndex(i)
        if c is None or c.getRoleName() != "filler":
            continue
        x, y, w, h = _ext(c)
        if w * h > area:
            best, area = (x, y, x + w, y + h), w * h
    return list(best) if best and area > 0 else None


def _player_spin(retry_s=1.5):
    """The player's position box (a spin button in the "Current/Total Times" tool bar), or None."""
    try:
        import pyatspi
    except Exception:
        return None
    deadline = time.time() + retry_s
    while True:
        node = None
        try:
            desk = pyatspi.Registry.getDesktop(0)
            app = next((x for x in desk if x is not None and (x.name or "").lower() == "shotcut"), None)
            bar = _find_node(app, lambda n: n.getRoleName() == "tool bar" and n.name == "Current/Total Times", 8)
            if bar is not None:
                node = next((bar.getChildAtIndex(i) for i in range(bar.childCount)
                             if bar.getChildAtIndex(i).getRoleName() == "spin button"), None)
        except Exception:
            node = None
        if node is not None or time.time() >= deadline:
            return node
        time.sleep(0.3)


def _player_play_button(retry_s=1.5):
    """The player's Play/Pause push button (its accessible name does not change with the state; the icon does), or None."""
    try:
        import pyatspi
    except Exception:
        return None
    deadline = time.time() + retry_s
    while True:
        node = None
        try:
            desk = pyatspi.Registry.getDesktop(0)
            app = next((x for x in desk if x is not None and (x.name or "").lower() == "shotcut"), None)
            node = _find_node(app, lambda n: n.getRoleName() == "push button" and n.name == "Play/Pause"
                              and n.getState().contains(pyatspi.STATE_SHOWING), 14)
        except Exception:
            node = None
        if node is not None or time.time() >= deadline:
            return node
        time.sleep(0.3)


def _player_project_tab(retry_s=1.0, switch=False):
    """Which tab the player shows (the page tab list under the player holds Source and Project): "already" (Project),
 "source", or None when the tabs cannot be read. switch=True presses the Project tab, as a click does ("switched");
 probed on 26.9.27, that leaves the position box with the source clip's range, so do_seek reopens the project
 instead, and switch stays off."""
    try:
        import pyatspi
    except Exception:
        return None
    deadline = time.time() + retry_s
    while True:
        try:
            desk = pyatspi.Registry.getDesktop(0)
            app = next((x for x in desk if x is not None and (x.name or "").lower() == "shotcut"), None)

            def is_bar(n):
                if n.getRoleName() != "page tab list":
                    return False
                names = set(n.getChildAtIndex(i).name for i in range(n.childCount))
                return {"Source", "Project"} <= names

            bar = _find_node(app, is_bar, 8)
            if bar is not None:
                tab = next(bar.getChildAtIndex(i) for i in range(bar.childCount)
                           if bar.getChildAtIndex(i).name == "Project")
                if tab.getState().contains(pyatspi.STATE_SELECTED):
                    return "already"
                if not switch:
                    return "source"
                act = tab.queryAction()
                act.doAction(0)
                time.sleep(0.3)
                return "switched"
        except Exception:
            pass
        if time.time() >= deadline:
            return None
        time.sleep(0.3)


def _find_node(node, pred, depth):
    if depth < 0 or node is None:
        return None
    try:
        if pred(node):
            return node
        for i in range(node.childCount):
            r = _find_node(node.getChildAtIndex(i), pred, depth - 1)
            if r is not None:
                return r
    except Exception:
        return None
    return None


def _collect(node, out, depth):
    import pyatspi
    if depth < 0 or node is None:
        return
    try:
        if node.getRoleName() == "label":
            e = node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
            out.append((node.name, (e.x, e.y, e.width, e.height)))
        for i in range(node.childCount):
            _collect(node.getChildAtIndex(i), out, depth - 1)
    except Exception:
        return


def timeline_geometry(project, live=None):
    """x(frame) and row rectangles. Ruler labels give the origin and the scale when the tree is readable;
 otherwise the layout file and the project's zoom (shotcut:scaleFactor) do."""
    lay = load_layout()
    scale = float(get_prop(project.tractor, "shotcut:scaleFactor") or 1.01) if project.tractor is not None else 1.01
    track_h = int(get_prop(project.tractor, "shotcut:trackHeight") or 50) * 2 if project.tractor is not None else 100
    x0 = lay["tracks_x0"]
    rows_y0 = lay["rows_y0"]
    source = "layout"
    heads = {}
    if live and live.get("ruler"):
        pts = []
        for name, ext in live["ruler"]:
            f = parse_time(name, project.fps)
            pts.append((f, ext[0] - 1.5))
        pts.sort()
        if len(pts) >= 2 and pts[-1][0] != pts[0][0]:
            scale = (pts[-1][1] - pts[0][1]) / float(pts[-1][0] - pts[0][0])
        x0 = pts[0][1] - pts[0][0] * scale
        source = "atspi"
        for name, ext in live.get("heads") or []:
            heads[name] = ext
    rows = {}
    for k, tr in enumerate(project.display_tracks()):
        if tr.name in heads:
            top = heads[tr.name][1] - 1
        else:
            top = rows_y0 + k * track_h
        rows[tr.name] = (top, top + track_h)
    panel = (live or {}).get("panel") or lay["panel"]
    ruler_bottom = (max(e[1] + e[3] for _, e in live["ruler"]) + 2) if live and live.get("ruler") else lay["rows_y0"]
    view = [panel[0] + lay["header_w"], ruler_bottom, panel[2] - 16, panel[3]]
    ruler_y = (min(e[1] for _, e in live["ruler"]) - 2) if live and live.get("ruler") else lay["ruler_y0"]
    return {"x0": x0, "scale": scale, "rows": rows, "track_h": track_h, "source": source, "layout": lay,
            "view": view, "ruler_y": ruler_y}


def _visible(rect, view):
    """Mostly inside the Timeline's track area (not scrolled out of view)."""
    x0, y0, x1, y1 = rect
    vx0, vy0, vx1, vy1 = view
    w = max(0, min(x1, vx1) - max(x0, vx0))
    h = max(0, min(y1, vy1) - max(y0, vy0))
    return w * h >= 0.5 * max(1, (x1 - x0) * (y1 - y0))


def do_locate(a, app=None, live=None):
    """A named anchor to a screen rectangle. Anchors:
 {track, clip} or {timeline_clip: {track, clip}} a clip on the Timeline (clip by its name or a time inside it)
 {time} / {time, track} a time on the ruler, or on one track's row
 {track} a track's header
 {player: [fx, fy]} a point of the picture in the player, as fractions 0..1
 {player_frame_xy: [x, y]} the same in pixels of the project's frame (1280x720...)
 """
    anchor = a.get("anchor")
    if not isinstance(anchor, dict):
        raise _err("bad_argument", "anchor is an object such as {track: V1, clip: interview.mp4}")
    p = _current(app)
    anchor = dict(anchor)
    if isinstance(anchor.get("timeline_clip"), dict):
        anchor.update(anchor.pop("timeline_clip"))
    if "player_frame_xy" in anchor:
        try:
            px, py = (float(v) for v in anchor.pop("player_frame_xy"))
        except (TypeError, ValueError):
            raise _err("bad_argument", "player_frame_xy is [x, y] in pixels of the project's frame")
        anchor["player"] = [px / p.width, py / p.height]
    if live is None:
        live = _atspi_timeline()
    g = timeline_geometry(p, live)
    lay = g["layout"]

    def x_of(f):
        return g["x0"] + f * g["scale"]

    if "player" in anchor:
        fx, fy = anchor["player"]
        live_player = (live or {}).get("player")
        px0, py0, px1, py1 = live_player or lay["player"]
        # the frame is letterboxed inside the player area at the project's aspect ratio
        aw, ah = px1 - px0, py1 - py0
        ar = float(p.width) / p.height
        if aw / float(ah) > ar:
            w, h = ah * ar, ah
        else:
            w, h = aw, aw / ar
        fx0 = px0 + (aw - w) / 2.0
        fy0 = py0 + (ah - h) / 2.0
        x, y = fx0 + float(fx) * w, fy0 + float(fy) * h
        return {"summary": "Located a point in the player.", "rect": [int(x) - 4, int(y) - 4, int(x) + 4, int(y) + 4],
                "visible": True, "_detail": {"source": "atspi" if live_player else "layout",
                                             "frame_rect": [int(round(fx0)), int(round(fy0)), int(round(fx0 + w)),
                                                            int(round(fy0 + h))]}}
    track = p.find_track(anchor["track"]) if anchor.get("track") else None
    if track is not None and track.name not in g["rows"]:
        raise _err("not_found", "track %s is not shown" % track.name)
    if anchor.get("clip") is not None:
        if track is None:
            raise _err("bad_argument", "a clip anchor names its track")
        seg = p.find_clip(track, str(anchor["clip"]))
        top, bot = g["rows"][track.name]
        x0, x1 = x_of(seg["start"]), x_of(seg["start"] + seg["length"])
        rect = [int(round(x0)), int(top) + 2, int(round(x1)) - 1, int(bot) - 2]
        vis = _visible(rect, g["view"])
        return {"summary": "Located %s on %s." % (seg["name"], track.name), "rect": rect, "visible": vis,
                "_detail": {"source": g["source"], "start": seg["start"], "length": seg["length"]}}
    if anchor.get("time") is not None:
        f = parse_time(anchor["time"], p.fps, "time")
        x = x_of(f)
        if track is not None:
            top, bot = g["rows"][track.name]
        else:
            top = g["ruler_y"]
            bot = top + 18
        rect = [int(round(x)) - 2, int(top) + 2, int(round(x)) + 2, int(bot) - 2]
        vis = g["view"][0] - 2 <= x <= g["view"][2] and (track is None or _visible(rect, g["view"]))
        return {"summary": "Located %s." % _tc(p, f), "rect": rect, "visible": vis,
                "_detail": {"source": g["source"], "frame": f}}
    if track is not None:
        top, bot = g["rows"][track.name]
        rect = [int(lay["header_x0"]) + 4, int(top) + 2, int(lay["header_x0"] + lay["header_w"]) - 4, int(bot) - 2]
        vis = _visible([g["view"][0], rect[1], g["view"][0] + 10, rect[3]], g["view"])
        return {"summary": "Located the %s track header." % track.name, "rect": rect, "visible": vis,
                "_detail": {"source": g["source"]}}
    raise _err("bad_argument", "anchor names a time, a track, a clip or a point in the player")


# Shotcut's toolbar buttons that show and raise a panel (MainWindow::on<Name>DockTriggered: show then raise, never
# hide), with the panel's own accessible name where it differs.
PANELS = {"Notes": "Notes", "Markers": "Markers", "Playlist": "Playlist", "Filters": "Filters",
          "Properties": "Properties", "Timeline": "Timeline", "Keyframes": "Keyframes", "Export": "Export",
          "Jobs": "Jobs", "Subtitles": "Subtitles", "Files": "Files", "History": "History", "Recent": "Recent",
          "Peak Meter": "Audio Peak Meter"}


def do_show_panel(a, app=None, atspi=None):
    """Setup only (never an agent tool): show and raise a panel the way its toolbar button does, for a scenario's
 start screen (for example the Notes panel that holds the producer's notes). Idempotent."""
    name = str(a.get("panel") or "").strip()
    match = [k for k in PANELS if k.lower() == name.lower()]
    if not match:
        raise _err("bad_argument", "panel is one of %s" % ", ".join(PANELS))
    name = match[0]
    _current(app)
    if atspi is None:
        try:
            import pyatspi as atspi
        except Exception:
            raise _err("unavailable", "the accessibility bus is not reachable (pyatspi)")
    deadline = time.time() + 3.0
    while True:
        try:
            pressed, shown = _atspi_press_panel(atspi, name)
        except Exception:
            pressed, shown = False, False
        if pressed or time.time() >= deadline:
            break
        time.sleep(0.3)
    if not pressed:
        raise _err("not_found", "Shotcut's toolbar has no %s button on the accessibility bus" % name)
    time.sleep(SETTLE_S)
    return {"summary": "Showed the %s panel." % name, "_detail": {"panel": name, "shown": bool(shown)}}


def _atspi_press_panel(atspi, name):
    desk = atspi.Registry.getDesktop(0)
    app = None
    for x in desk:
        if x is not None and (x.name or "").lower() == "shotcut":
            app = x
            break
    if app is None:
        return False, False
    bar = _find_node(app, lambda n: n.getRoleName() == "tool bar" and n.name == "Toolbar", 4)
    if bar is None:
        return False, False
    btn = _find_node(bar, lambda n: n.getRoleName() == "push button" and n.name == name, 2)
    if btn is None:
        return False, False
    act = btn.queryAction()
    names = [act.getName(i).lower() for i in range(act.nActions)]
    idx = next((i for i, n in enumerate(names) if n in ("press", "click", "activate")), 0 if names else None)
    if idx is None:
        return False, False
    act.doAction(idx)
    time.sleep(0.3)
    panel = _find_node(app, lambda n: n.getRoleName() == "panel" and n.name == PANELS[name], 6)
    shown = False
    if panel is not None:
        try:
            e = panel.queryComponent().getExtents(atspi.DESKTOP_COORDS)
            shown = e.width > 0 and e.height > 0
        except Exception:
            shown = False
    return True, shown


def do_snapshot(a, app=None):
    app = app or APP_CONTROL
    st = app.state()
    path = a.get("path") or st.get("project")
    out = {"summary": "Shotcut state.", "running": st["running"], "title": st.get("title"),
           "modified": st.get("modified"), "project": path}
    if path and os.path.exists(path):
        out["timeline"] = Project.load(path).summary()
    return out


def do_properties(a, app=None):
    """Project settings and the open file: the project's full path and folder, video mode, size, frame rate,
 length, whether it has unsaved changes, each track's clip count and the media files the clips use. Reads only
 (properties tool)."""
    app = app or APP_CONTROL
    st = app.state()
    if not st["running"]:
        return {"summary": "Shotcut properties. Shotcut is not open."}
    path = st.get("project")
    if not path or not os.path.exists(path):
        return {"summary": "Shotcut properties. No saved project is open."}
    sm = Project.load(path).summary()
    fps = Fraction(sm["fps"][0], sm["fps"][1])
    fps_txt = ("%.3f" % float(fps)).rstrip("0").rstrip(".")
    mode = sm.get("video_mode") or "%dx%d at %s fps" % (sm["width"], sm["height"], fps_txt)
    parts = ["Project file %s, in the folder %s" % (path, os.path.dirname(path)), "video mode %s" % mode,
             "length %s" % sm["length_tc"], "unsaved changes" if st.get("modified") else "no unsaved changes"]
    files = []
    rows = []
    for tr in sm["tracks"]:
        cl = [c for c in tr["clips"] if c["type"] == "clip"]
        rows.append("%s %d" % (tr["name"], len(cl)))
        for c in cl:
            if c["file"] and c["file"] not in files:
                files.append(c["file"])
    if files:
        parts.append("media files: " + ", ".join(files))
    parts.append("clips per track: " + ", ".join(rows) if rows else "no tracks")
    return {"summary": "Shotcut properties. " + "; ".join(parts) + "."}


# ============================================================================================== registration
def _wrap(fn, long_running=False):
    def op(a, ctx):
        if long_running:
            return fn(a, ctx=ctx)
        return fn(a)
    op.__doc__ = fn.__doc__
    op.__name__ = fn.__name__
    return op


if core is not None:
    core.op("shotcut.open_project", "mutating", args=["path"], optional=["video_mode"])(_wrap(do_open_project))
    core.op("shotcut.add_clip", "mutating", args=["file", "track", "start"],
            optional=["source_in", "source_out", "mode"])(_wrap(do_add_clip))
    core.op("shotcut.trim_clip", "mutating", args=["track", "clip"],
            optional=["new_start", "new_end", "ripple", "dissolve_s"])(_wrap(do_trim_clip))
    core.op("shotcut.split_clip", "mutating", args=["track", "at"])(_wrap(do_split_clip))
    # move_clip is kept for setup and scenario builders; since loop 2 it is not an agent tool (shotcut_seek took its
    # place within the 8 tools; an agent moves a clip by removing it and adding it again)
    core.op("shotcut.move_clip", "mutating", args=["track", "clip", "to_start"],
            optional=["to_track", "mode"], internal=True)(_wrap(do_move_clip))
    core.op("shotcut.seek", "view", args=["time"])(_wrap(do_seek))
    core.op("shotcut.play", "view", optional=["time", "pause"])(_wrap(do_play))   # an agent tool
    core.op("shotcut.remove_clip", "mutating", args=["track", "clip"], optional=["close_gap"])(_wrap(do_remove_clip))
    core.op("shotcut.set_filter", "mutating", args=["track", "clip", "filter"],
            optional=["remove", "seconds", "level_db", "text", "position", "percent", "rect"])(
        _wrap(do_set_filter))
    core.op("shotcut.export", "mutating", args=["file"], optional=["preset", "from", "to", "resolution"],
            long_running=True)(_wrap(do_export, long_running=True))
    core.op("shotcut.locate", "read", args=["anchor"], internal=True)(_wrap(do_locate))
    core.op("shotcut.snapshot", "read", optional=["path"], internal=True)(_wrap(do_snapshot))
    core.op("shotcut.show_panel", "mutating", args=["panel"], internal=True)(_wrap(do_show_panel))
    core.op("shotcut.properties", "read")(_wrap(do_properties))

    @core.op("shotcut.status", "read", optional=["playhead"], internal=True)
    def _status(a, ctx):
        """Is Shotcut running, which project it shows, unsaved changes, dialogs, the socket."""
        st = APP_CONTROL.state()
        st["socket"] = os.path.exists(socket_path())
        st["dialogs"] = [w["title"] for w in APP_CONTROL.dialogs()]
        if a.get("playhead"):       # the playhead's frame (an accessibility walk, about 1 s): on request only
            st["playhead"] = APP_CONTROL.player_position() if st["running"] else None
        st["summary"] = "Shotcut %s." % ("open on %s" % st["project"] if st["running"] else "not running")
        st["version"] = VERSION
        return st

    @core.healer("shotcut")
    def _heal(marker):
        """A killed edit left the file either old or new (writes are atomic): reopen it so the screen matches."""
        st = APP_CONTROL.state()
        if st["running"] and st["project"] and not st["modified"]:
            try:
                APP_CONTROL.reopen(st["project"])
                return {"reopened": st["project"]}
            except Exception as e:
                return {"error": str(e)}
        return {"reopened": None}
