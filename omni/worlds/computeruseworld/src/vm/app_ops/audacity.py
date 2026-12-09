#!/usr/bin/env python3
# ComputerUseWorld audacity backend (VM side): mod-script-pipe through a resident broker; edit, volume, fade, noise, labels, export, locate, snapshot
"""audacity: the VM-side backend of the `audacity` app (Audacity 3.7.8 in the VM image cuw; 2.4.2 works too), live,
through mod-script-pipe.

Plain version. The agent's Audacity tools land here. Each one tells the running Audacity on screen what to do,
through Audacity's own scripting pipe (the same channel the Audacity MCP servers use): select a stretch of a named
track, then run the menu command or effect a person would pick. The waveform on screen changes at once and every
tool call is one step on Audacity's undo list. The reply is a receipt ("faded in track vo_raw from 0 s to 2 s"),
never what the agent should read from the screen.

Why a broker. Audacity's pipe server serves one client session at a time: it opens the two pipes, and when the
client closes its end the server thread may end ("Read failed on fifo, quitting"; always on 2.4.2). OSWorld's
/run_python starts a new process per request, so a small resident broker (this file run as `python3 audacity.py
--broker`) holds one session and serves requests over a unix socket, one at a time. The first op starts it (its own
session, so /run_python's kill does not reach it). Nothing else may open the pipes.

Start-up. A command sent while Audacity still starts up gets no answer (3.7.8) or crashes it (2.4.2), measured 
(docs/VM.md section 5). So the broker is started only once an Audacity main window is up and no window title says
"starting up", plus a grace of READY_GRACE_S when the process is younger than YOUNG_PROCESS_S.

Never a dialog on the shared screen. Audacity answers a command with an unknown parameter or value by opening a
modal message box and blocking the pipe until someone closes it. So the broker reads Audacity's own command
catalog once per session (GetInfo Commands and Menus) and every command is checked against it before it is sent
(``check_command``); a command that would fail is refused as a bug instead. If a message box still appears (a
timeout), ``dismiss_dialogs`` closes it and the op reports app_error. Once per session the broker also turns off
Audacity 3's "Music Import" question (SESSION_PREFS): importing a file it hears as a music loop otherwise opens
"Audacity detected this file to be 120 bpm. Would you like to enable music view...?" (seen on the VM).

One undo step per tool call. By script, Audacity applies effects without an undo step (they are folded into the
next one, so a later Undo would also take back the import). Run through a macro, the same steps push exactly one
step ("Applied Macro"). So effects run through the macro "Assistant Step", rewritten before each run; its menu item
appears when its file exists and the menus are rebuilt (SetPreference with Reload, done once per session).

Noise reduction is two steps, Get Noise Profile and then the reduction. By script, the first run of the effect in
an Audacity session takes the profile and every later run reduces. So the first `reduce_noise` of a session
profiles by script; a later one opens the Noise Reduction window with its shortcut (NR_SHORTCUT, seeded in
audacity.cfg [NewKeys] by the VM image) and presses its Get Noise Profile button, then reduces by script. Whether
this Audacity process has a profile is kept in a small state file keyed by its pid. The amount ("Noise reduction
(dB)", 6 by default) is not a scripting parameter: Audacity reads it once per session from its settings. A
reduce_noise with another `reduction_db` therefore reduces through the window itself: the shortcut opens it, the
field is set and OK pressed through the accessibility interface (AT-SPI, pyatspi in the OSWorld VM), as a person
would; the window remembers the value for later runs, and the state file records it. The window needs the front
only for its shortcut: Audacity's main window is raised and checked to be in front right before the key (the op is
refused, nothing changed, when it does not come forward), the buttons and the field are pressed and set through
AT-SPI (no key), and at the end the window that was in front before gets the front back. The VM-wide op lock keeps
every other op out meanwhile; the Noise Reduction window is on the shared screen for about a second.

Desktop helpers. The window list, the window in front, key presses and "give the front back" are written once here
and used by gimp.py and vlc.py as well (core's wmctrl parser and _NET_ACTIVE_WINDOW reading underneath).

Tool ops (tool `audacity_<verb>` is op `audacity.<verb>`):
 import_audio edit_range adjust_volume fade reduce_noise truncate_silence add_label export_audio play
Other ops (internal, never agent tools): undo (one tool call back; the contract has no undo tool, so it serves setup
and tests only), select (setup, calibration), locate, snapshot (harness and checker).

Targets are as on screen: a track by the name in its track header, times in seconds (12.5) or as a timecode
(0:12.5, 00:00:12.500), "end" for the end of the track.

Python >= 3.8, standard library only; python-xlib (pyautogui's dependency in the OSWorld VM) or xdotool for the
second and later noise profiles of a session and for closing a stray message box; pyatspi for another reduction
amount.
"""
import errno
import fcntl
import hashlib
import json
import os
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import time

if __package__:
    from . import core
else:  # run as a script (the broker) or imported flat next to core.py
    try:
        import core  # noqa: F401
    except ImportError:  # the broker needs nothing from core
        core = None

APP = "audacity"
VERSION = "audacity_ops-1.2"
UID = os.getuid()
PIPE_TO = os.environ.get("CUW_AUDACITY_PIPE_TO", "/tmp/audacity_script_pipe.to.%d" % UID)
PIPE_FROM = os.environ.get("CUW_AUDACITY_PIPE_FROM", "/tmp/audacity_script_pipe.from.%d" % UID)
BROKER_SOCK = os.environ.get("CUW_AUDACITY_BROKER_SOCK", "/tmp/cuw_audacity_broker.%d.sock" % UID)
BROKER_LOCK = BROKER_SOCK + ".lock"
BROKER_LOG = BROKER_SOCK + ".log"
SESSION_STATE = os.environ.get("CUW_AUDACITY_SESSION", "/tmp/cuw_audacity_session.%d.json" % UID)
CFG_DIRS = ("~/.audacity-data", "~/.config/audacity")   # Audacity 2.x, 3.x
NR_SHORTCUT = "ctrl+alt+shift+n"  # seeded by the VM image's audacity.cfg [NewKeys] (docs/VM.md section 5)
NR_DIALOG_TITLE = "Noise Reduction"
NR_PROFILE_KEY = "alt+g"           # the window's "&Get Noise Profile" button
NR_PROFILE_BUTTON = "Get Noise Profile"
NR_GAIN_LABEL = "Noise reduction (dB):"
NR_DEFAULT_DB = 6.0                # Audacity's default "Noise reduction (dB)" (NoiseReductionBase.cpp, Gain)
NR_DB_RANGE = (0.0, 48.0)          # the window's slider range
STARTUP_MARK = "starting up"       # "Audacity is starting up..." (3.x)
YOUNG_PROCESS_S = 12.0
READY_GRACE_S = 1.5
READY_TIMEOUT_S = 15.0
# Set once per broker session (SetPreference, no restart needed): never ask "Would you like to enable music view and
# set the project tempo?" after an import (Audacity 3.4 and later; ignored by older versions).
SESSION_PREFS = (("/FileFormats/MusicFileImportSettingChoice", "No"),
                 ("/FileFormats/MusicFileImportOnExistingProjectSettingChoice", "DoNothing"))
CMD_TIMEOUT_S = 20.0
AUDIO_IN = (".wav", ".mp3", ".flac", ".ogg", ".oga", ".m4a", ".aac", ".aif", ".aiff", ".opus", ".wma", ".mp4",
            ".mov", ".mkv", ".webm")
AUDIO_OUT = (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".opus", ".aif", ".aiff")
EDIT_ACTIONS = ("delete", "silence", "keep_only", "insert_silence")
VOLUME_METHODS = ("amplify", "normalize_peak", "normalize_loudness")
FADE_DIRECTIONS = ("in", "out")
MIN_PROFILE_S = 0.1
TIME_EPS = 1e-6
PLAY_START_S = 0.3        # playback has begun this long after the Play command
_FRONT = {}  # the window in front before an op raised Audacity's own (give_front_back)

# == registry fallback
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


# == small helpers
def _rid(*parts):
    h = hashlib.sha1(("|".join(str(p) for p in parts) + "|%f" % time.time()).encode("utf-8")).hexdigest()
    return "aud-" + h[:6]


def fmt_s(t):
    """3.0 -> '3 s', 2.5 -> '2.5 s', 1.23456 -> '1.235 s'."""
    s = ("%.3f" % float(t)).rstrip("0").rstrip(".")
    return (s or "0") + " s"


_HMS = re.compile(r"^(?:(\d+)\s*h)?\s*(?:(\d+)\s*m(?:in)?)?\s*(\d+(?:\.\d+)?)\s*s?$")


def parse_time(v, name="time", end_value=None):
    """Seconds from 12.5, '12.5', '12.5 s', '0:12.5', '00:00:12.500', '1:02:03.5', '00 h 00 m 12.500 s', or 'end'."""
    if isinstance(v, bool):
        raise OpError("bad_argument", "%s must be a time, for example 12.5 or 0:12.5" % name)
    if isinstance(v, (int, float)):
        t = float(v)
    elif isinstance(v, str):
        s = " ".join(v.strip().lower().replace(",", ".").split())
        if s in ("end", "the end"):
            if end_value is None:
                raise OpError("bad_argument", "%s: 'end' is not allowed here" % name)
            return float(end_value)
        if s in ("start", "the start", "beginning"):
            return 0.0
        t = None
        if ":" in s:
            parts = s.split(":")
            if 2 <= len(parts) <= 3 and all(re.match(r"^\d+(\.\d+)?$", p.strip()) for p in parts) and \
                    all("." not in p for p in parts[:-1]):
                t = 0.0
                for p in parts:
                    t = t * 60.0 + float(p)
        else:
            m = _HMS.match(s.replace("sec", "s").replace(" ", ""))
            if m:
                t = float(m.group(3)) + 60.0 * int(m.group(2) or 0) + 3600.0 * int(m.group(1) or 0)
        if t is None:
            raise OpError("bad_argument", "%s %r is not a time; use seconds (12.5) or a timecode (0:12.5)" % (name, v))
    else:
        raise OpError("bad_argument", "%s must be a time, for example 12.5 or 0:12.5" % name)
    if t != t or t < 0 or t > 24 * 3600:
        raise OpError("bad_argument", "%s %r is out of range" % (name, v))
    return t


def norm_name(s):
    return " ".join(str(s).split()).lower()


def quote_value(v):
    """An Audacity scripting parameter value: double-quoted; a double quote inside cannot be passed."""
    s = str(v)
    if '"' in s or "\n" in s or "\r" in s:
        raise OpError("bad_argument", "a value may not contain a double quote or a line break: %r" % s)
    return '"%s"' % s


def num(v):
    return ("%.6f" % float(v)).rstrip("0").rstrip(".") or "0"


# == reply parsing
def split_reply(text):
    """Audacity's reply lines -> (body text, ok). The last line is 'BatchCommand finished: OK' or '...: Failed!'."""
    lines = [l for l in str(text).splitlines()]
    ok = None
    body = []
    for l in lines:
        if l.startswith("BatchCommand finished:"):
            ok = l.split(":", 1)[1].strip().upper().startswith("OK")
        else:
            body.append(l)
    return "\n".join(body).strip(), bool(ok)


def parse_json_body(body):
    """GetInfo's JSON reply (Audacity may print a line before the JSON)."""
    s = body.strip()
    i = min([p for p in (s.find("["), s.find("{")) if p >= 0] or [-1])
    if i < 0:
        raise OpError("app_error", "Audacity's reply has no JSON: %r" % s[:120])
    try:
        return json.loads(s[i:])
    except ValueError as e:
        raise OpError("app_error", "Audacity's reply is not JSON (%s): %r" % (e, s[:120]))


# == the broker
def _is_fifo(path):
    try:
        return stat.S_ISFIFO(os.stat(path).st_mode)
    except OSError:
        return False


def _blog(msg):
    try:
        with open(BROKER_LOG, "a") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except OSError:
        pass


_REPLY_END = re.compile(rb"BatchCommand finished:[^\n]*\n\n")


class _Pipe(object):
    """The broker's one session with Audacity's pipe server."""

    def __init__(self):
        self.wfd = None
        self.rfd = None
        self.buf = b""
        self.pending = False  # a command was sent and its reply has not been read in full
        self.ino = None

    def open(self, timeout=8.0):
        if not (_is_fifo(PIPE_TO) and _is_fifo(PIPE_FROM)):
            raise RuntimeError("no script pipe: Audacity is not running or mod-script-pipe is off")
        try:  # a reader must be waiting (Audacity's server thread); never block on a dead server
            self.wfd = os.open(PIPE_TO, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as e:
            if e.errno == errno.ENXIO:
                raise RuntimeError("Audacity's script pipe has no listener (the pipe session was used and "
                                   "closed, or Audacity is starting); restart Audacity")
            raise
        fl = fcntl.fcntl(self.wfd, fcntl.F_GETFL)
        fcntl.fcntl(self.wfd, fcntl.F_SETFL, fl & ~os.O_NONBLOCK)
        self.ino = os.fstat(self.wfd).st_ino

        def _alarm(signum, frame):
            raise RuntimeError("Audacity did not open its reply pipe")
        old = signal.signal(signal.SIGALRM, _alarm)
        signal.alarm(int(max(1, timeout)))
        try:
            self.rfd = os.open(PIPE_FROM, os.O_RDONLY)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)

    def stale(self):
        try:
            return os.stat(PIPE_TO).st_ino != self.ino
        except OSError:
            return True

    def _read_reply(self, timeout):
        """Read up to and including the empty line after 'BatchCommand finished: ...'; None on timeout."""
        deadline = time.time() + timeout
        while True:
            m = _REPLY_END.search(self.buf)
            if m:
                out, self.buf = self.buf[:m.end()], self.buf[m.end():]
                return out.decode("utf-8", "replace")
            left = deadline - time.time()
            if left <= 0:
                return None
            r, _, _ = select.select([self.rfd], [], [], min(left, 0.5))
            if r:
                chunk = os.read(self.rfd, 65536)
                if not chunk:
                    raise EOFError("Audacity closed the script pipe")
                self.buf += chunk

    def command(self, cmd, timeout):
        if self.pending:  # the last command outlived its client: wait a little for its reply, then drop it
            late = self._read_reply(min(timeout, 2.0))
            if late is None:
                return {"ok": False, "error": "busy", "message": "Audacity is still busy with an earlier action "
                        "(an effect is running or a dialog is open)"}
            self.pending = False
        line = (cmd.strip() + "\n").encode("utf-8")
        os.write(self.wfd, line)
        self.pending = True
        out = self._read_reply(timeout)
        if out is None:
            return {"ok": False, "error": "timeout", "message": "Audacity did not finish %r within %.0f s" % (
                cmd.split(":", 1)[0], timeout)}
        self.pending = False
        body, ok = split_reply(out)
        return {"ok": True, "reply": out, "body": body, "finished_ok": ok}


def broker_main():
    """Hold Audacity's one pipe session and serve JSON-line requests on a unix socket, one at a time."""
    lock_fd = os.open(BROKER_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # another broker holds the session
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)  # a closed pipe is an EPIPE error, not a kill
    pipe = _Pipe()
    try:
        pipe.open()
    except Exception as e:
        _blog("open failed: %s" % e)
        try:
            with open(BROKER_SOCK + ".err", "w") as f:
                f.write(str(e))
        except OSError:
            pass
        return 2
    try:
        os.unlink(BROKER_SOCK)
    except OSError:
        pass
    try:
        os.unlink(BROKER_SOCK + ".err")
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(BROKER_SOCK)
    os.chmod(BROKER_SOCK, 0o600)
    srv.listen(8)
    state = {"nr_profiled": False, "started": time.time(), "commands": 0, "pid": os.getpid(),
             "version": VERSION, "undo_stack": [], "macro_ok": None, "catalog": None}
    _blog("broker up pid %d" % os.getpid())
    while True:
        srv.settimeout(5.0)
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            if pipe.stale():
                _blog("pipe replaced (Audacity restarted): exiting")
                break
            continue
        try:
            conn.settimeout(30.0)
            data = b""
            while not data.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
            req = json.loads(data.decode("utf-8") or "{}")
            if "meta" in req:
                meta = req["meta"]
                if meta == "set" and isinstance(req.get("key"), str):
                    state[req["key"]] = req.get("value")
                elif meta == "push_undo" and isinstance(req.get("n"), int) and req["n"] > 0:
                    state["undo_stack"].append(req["n"])
                    del state["undo_stack"][:-200]
                elif meta == "pop_undo":
                    rep = {"ok": True, "n": state["undo_stack"].pop() if state["undo_stack"] else None}
                    conn.sendall((json.dumps(rep) + "\n").encode("utf-8"))
                    continue
                elif meta == "get" and isinstance(req.get("key"), str):
                    conn.sendall((json.dumps({"ok": True, "value": state.get(req["key"])}) + "\n").encode("utf-8"))
                    continue
                rep = {"ok": True, "state": {k: v for k, v in state.items() if k != "catalog"}}
            elif pipe.stale():
                rep = {"ok": False, "error": "stale", "message": "Audacity restarted; the broker restarts"}
            else:
                rep = pipe.command(str(req.get("cmd", "")), float(req.get("timeout", CMD_TIMEOUT_S)))
                state["commands"] += 1
            conn.sendall((json.dumps(rep) + "\n").encode("utf-8"))
        except EOFError as e:
            _blog("pipe closed: %s" % e)
            try:
                conn.sendall((json.dumps({"ok": False, "error": "closed", "message": str(e)}) + "\n").encode())
            except OSError:
                pass
            break
        except Exception as e:  # one bad request must not end the session
            _blog("request failed: %s: %s" % (type(e).__name__, e))
            try:
                conn.sendall((json.dumps({"ok": False, "error": "broker", "message": str(e)}) + "\n").encode())
            except OSError:
                pass
            if isinstance(e, (BrokenPipeError, OSError)) and getattr(e, "errno", None) == errno.EPIPE:
                break
        finally:
            try:
                conn.close()
            except OSError:
                pass
    try:
        os.unlink(BROKER_SOCK)
    except OSError:
        pass
    return 0


# == the client side
def process_age_s(pid):
    """Seconds since the process started (/proc), or None."""
    try:
        with open("/proc/%d/stat" % int(pid)) as f:
            start_ticks = int(f.read().rsplit(") ", 1)[1].split()[19])
        with open("/proc/uptime") as f:
            up = float(f.read().split()[0])
        return up - start_ticks / float(os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, IndexError, TypeError):
        return None


def ready_state(wins):
    """'ready' when an Audacity main window is up and none says it is starting up; else 'starting' or 'none'."""
    if any(STARTUP_MARK in str(w.get("title", "")).lower() for w in wins):
        return "starting"
    return "ready" if _main_window(wins) is not None else "none"


def wait_ready(timeout=READY_TIMEOUT_S, clock=time.time, sleep=time.sleep):
    """Block until Audacity has finished starting. A process older than
 YOUNG_PROCESS_S with a main window is ready at once; a younger one also gets READY_GRACE_S."""
    deadline = clock() + timeout
    state = "none"
    while clock() < deadline:
        state = ready_state(_audacity_windows())
        if state == "ready":
            age = process_age_s(_audacity_pid() or -1)
            if age is not None and age < YOUNG_PROCESS_S:
                sleep(READY_GRACE_S)
            return True
        sleep(0.2)
    raise OpError("unavailable", "Audacity is still starting up" if state == "starting" else
                  "the Audacity window is not on screen")


class Transport(object):
    """Sends one Audacity command through the broker (tests replace it with a fake)."""

    def __init__(self, sock_path=BROKER_SOCK):
        self.sock_path = sock_path

    def _ask(self, req, timeout):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(self.sock_path)
            s.sendall((json.dumps(req) + "\n").encode("utf-8"))
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
        finally:
            s.close()
        if not data:
            raise ConnectionError("the Audacity broker closed the connection")
        return json.loads(data.decode("utf-8"))

    def _start_broker(self):
        if not (_is_fifo(PIPE_TO) and _is_fifo(PIPE_FROM)):
            raise OpError("unavailable", "Audacity is not open, or its scripting (mod-script-pipe) is off")
        wait_ready()
        here = os.path.abspath(__file__)
        if here.endswith((".pyc", ".pyo")):
            here = here[:-1]
        try:
            os.unlink(BROKER_SOCK + ".err")
        except OSError:
            pass
        with open(os.devnull, "rb") as dn_in, open(BROKER_LOG, "ab") as log:
            subprocess.Popen([sys.executable or "python3", here, "--broker"], stdin=dn_in, stdout=log,
                             stderr=log, close_fds=True, start_new_session=True,
                             cwd=os.path.dirname(here))
        deadline = time.time() + 10.0
        while time.time() < deadline:
            if os.path.exists(BROKER_SOCK):
                return
            if os.path.exists(BROKER_SOCK + ".err"):
                with open(BROKER_SOCK + ".err") as f:
                    raise OpError("unavailable", "Audacity's scripting is not reachable: %s" % f.read().strip())
            time.sleep(0.05)
        raise OpError("unavailable", "the Audacity scripting broker did not start")

    def request(self, req, timeout):
        for attempt in (0, 1):
            try:
                rep = self._ask(req, timeout + 5.0)
            except (FileNotFoundError, ConnectionRefusedError, ConnectionError):
                if attempt:
                    raise OpError("unavailable", "the Audacity scripting broker is not running")
                self._start_broker()
                continue
            except socket.timeout:
                raise OpError("timeout", "Audacity did not answer within %.0f s" % timeout, effect="unknown")
            if not rep.get("ok") and rep.get("error") == "stale" and not attempt:
                time.sleep(0.5)
                self._start_broker()
                continue
            return rep
        raise OpError("unavailable", "the Audacity scripting broker is not running")

    def command(self, cmd, timeout=CMD_TIMEOUT_S):
        rep = self.request({"cmd": cmd, "timeout": timeout}, timeout)
        if not rep.get("ok"):
            code = {"timeout": "timeout", "busy": "app_error", "closed": "unavailable", "stale": "unavailable"}.get(
                rep.get("error"), "app_error")
            raise OpError(code, rep.get("message") or "Audacity scripting failed",
                          effect="unknown" if code in ("timeout", "app_error") else "none")
        return rep

    def state(self):
        return self.request({"meta": "state"}, 5.0).get("state", {})

    def get(self, key):
        return self.request({"meta": "get", "key": key}, 5.0).get("value")

    def set_state(self, key, value):
        return self.request({"meta": "set", "key": key, "value": value}, 5.0)

    def push_undo(self, n):
        return self.request({"meta": "push_undo", "n": int(n)}, 5.0)

    def pop_undo(self):
        return self.request({"meta": "pop_undo"}, 5.0).get("n")


TRANSPORT = Transport()
_LOG = []  # the commands sent during this op, for _detail
_UNDO = [0]  # undo-list entries this op pushed (one per menu command, one per macro run)
_CAT = {}    # this process's copy of the command catalog


# == config and version
def cfg_dir():
    """Audacity's settings folder: ~/.audacity-data (2.x) or ~/.config/audacity (3.x), whichever has audacity.cfg
 (the newer one when both do)."""
    found = []
    for d in CFG_DIRS:
        p = os.path.join(os.path.expanduser(d), "audacity.cfg")
        if os.path.isfile(p):
            found.append((os.path.getmtime(p), os.path.expanduser(d)))
    if found:
        return max(found)[1]
    return os.path.expanduser(CFG_DIRS[0])


def audacity_version():
    """(major, minor, micro) from audacity.cfg [Version], or None."""
    try:
        with open(os.path.join(cfg_dir(), "audacity.cfg")) as f:
            txt = f.read()
    except OSError:
        return None
    m = re.search(r"\[Version\]\s*Major=(\d+)\s*Minor=(\d+)\s*Micro=(\d+)", txt)
    return tuple(int(x) for x in m.groups()) if m else None


def project_ext():
    """The project file Audacity writes: .aup (2.x) or .aup3 (3.x)."""
    v = audacity_version()
    return ".aup3" if v and v[0] >= 3 else ".aup"


MACRO_NAME = "Assistant Step"
MACRO_ID = "Macro_" + MACRO_NAME.replace(" ", "")


def macro_dir():
    env = os.environ.get("CUW_AUDACITY_MACROS")
    if env:
        return os.path.expanduser(env)
    d = cfg_dir()
    if d.rstrip("/").endswith(".audacity-data"):
        return os.path.join(d, "Macros")
    return os.path.expanduser("~/.local/share/audacity/Macros")


# == the command catalog
_CMD_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_\-]*)\s*:(.*)$", re.S)
_PARAM_RE = re.compile(r'\s*([A-Za-z][A-Za-z0-9_\-]*)=(?:"([^"]*)"|(\S*))')


def parse_command(command):
    """'Select: Start=1 End="2" Mode=Set' -> ('Select', {'Start': '1', 'End': '2', 'Mode': 'Set'})."""
    m = _CMD_RE.match(str(command))
    if not m:
        raise OpError("internal", "not an Audacity command: %r" % str(command)[:80])
    name, rest = m.group(1), m.group(2)
    params, pos, rest = {}, 0, rest.rstrip()
    while pos < len(rest):
        pm = _PARAM_RE.match(rest, pos)
        if not pm or pm.end() == pos:
            if rest[pos:].strip():
                raise OpError("internal", "cannot read the parameters of %s: %r" % (name, rest[pos:][:60]))
            break
        params[pm.group(1)] = pm.group(2) if pm.group(2) is not None else pm.group(3)
        pos = pm.end()
    return name, params


def compact_catalog(commands, menus, version=None):
    """GetInfo Commands and Menus -> {commands: {id: {param: [enum values] or type}}, menus: [ids],
 getinfo_types: [...], version}."""
    cmds = {}
    for c in commands or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        spec = {}
        for p in c.get("params") or []:
            if isinstance(p, dict) and p.get("key"):
                spec[p["key"]] = list(p["enum"]) if isinstance(p.get("enum"), list) else str(p.get("type") or "")
        cmds[c["id"]] = spec
    ids = sorted({m["id"] for m in menus or [] if isinstance(m, dict) and m.get("id")})
    types = cmds.get("GetInfo", {}).get("Type")
    return {"commands": cmds, "menus": ids, "getinfo_types": types if isinstance(types, list) else [],
            "version": list(version) if version else None}


_BOOL = ("0", "1", "true", "false")


def check_parts(name, params, cat):
    """Raise OpError (internal: a bug of this module, nothing was sent) when Audacity would refuse the command with
 a message box: an unknown command, an unknown parameter, a value outside its list or of the wrong type."""
    if not cat:
        return
    spec = cat.get("commands", {}).get(name)
    if spec is None:
        if name in cat.get("menus", ()):
            if params:
                raise OpError("internal", "Audacity's menu command %s takes no parameters" % name)
            return
        raise OpError("internal", "this Audacity has no command %s" % name)
    for k, v in params.items():
        if k not in spec:
            raise OpError("internal", "Audacity's %s has no parameter %s" % (name, k))
        t, sv = spec[k], str(v)
        if isinstance(t, list):
            if sv not in t:
                raise OpError("internal", "Audacity's %s.%s takes %s, not %r" % (name, k, ", ".join(t), sv))
        elif t in ("double", "float", "int", "number"):
            try:
                float(sv)
            except ValueError:
                raise OpError("internal", "Audacity's %s.%s takes a number, not %r" % (name, k, sv))
        elif t == "bool" and sv.lower() not in _BOOL:
            raise OpError("internal", "Audacity's %s.%s takes 0 or 1, not %r" % (name, k, sv))


def menu_only(name, cat):
    """A menu command that is not also a scripting command (it pushes its own undo step)."""
    return bool(cat) and name in cat.get("menus", ()) and name not in cat.get("commands", {})


# Scripting commands that push an undo step of their own even inside a macro, from the Audacity version given on.
# Measured on 3.7.8 (each count isolated between a marker step and n + 1 Undo): SetLabel pushes one; SetClip, Select
# and the effects do not. On 2.4.2 SetLabel pushed none.
OWN_UNDO_FROM = {"SetLabel": (3, 0, 0)}


def pushes_own_step(name, cat):
    """True when this step pushes its own undo step inside a macro: a menu-only command, or a scripting command of
 OWN_UNDO_FROM in a version that has it."""
    if menu_only(name, cat):
        return True
    since = OWN_UNDO_FROM.get(name)
    ver = (cat or {}).get("version")
    return bool(since and ver and tuple(ver) >= since)


def check_command(command, cat=None):
    name, params = parse_command(command)
    check_parts(name, params, cat if cat is not None else _CAT.get("cat"))
    return name, params


def catalog(refresh_menus=False):
    """The command catalog of the running Audacity: from this process, else the broker, else read once."""
    cat = _CAT.get("cat")
    if cat is None:
        try:
            cat = TRANSPORT.get("catalog")
        except OpError:
            cat = None
    if cat is None:
        cat = compact_catalog(_info_unchecked("Commands"), _info_unchecked("Menus"), audacity_version())
        refresh_menus = False
        TRANSPORT.set_state("catalog", cat)
        session_prefs(cat)
    if refresh_menus:
        cat["menus"] = compact_catalog([], _info_unchecked("Menus"))["menus"]
        TRANSPORT.set_state("catalog", cat)
    _CAT["cat"] = cat
    return cat


def session_prefs(cat):
    """Once per broker session (with the catalog): the SESSION_PREFS, so no question pops up on the shared screen.
 Returns the preferences set; a failure is recorded, never fatal."""
    done = []
    if "SetPreference" not in cat.get("commands", {}):
        return done
    for name, value in SESSION_PREFS:
        try:
            rep = TRANSPORT.command("SetPreference: Name=%s Value=%s" % (quote_value(name), quote_value(value)),
                                   CMD_TIMEOUT_S)
            if rep.get("finished_ok"):
                done.append(name)
        except OpError:
            pass
    try:
        TRANSPORT.set_state("prefs", done)
    except OpError:
        pass
    return done


def _info_unchecked(kind):
    """GetInfo of a type every Audacity since 2.3 has (Commands, Menus, Tracks...), sent without the catalog."""
    rep = TRANSPORT.command("GetInfo: Type=%s Format=JSON" % kind, CMD_TIMEOUT_S)
    if not rep.get("finished_ok"):
        raise OpError("unavailable", "Audacity did not list its %s" % kind.lower())
    return parse_json_body(rep.get("body", ""))


# == sending commands
def cmd(command, timeout=CMD_TIMEOUT_S, allow_fail=False, checked=True):
    """Run one Audacity scripting command; returns the reply body. A 'Failed!' raises unless allow_fail."""
    if checked:
        check_command(command, catalog())
    t0 = time.time()
    try:
        rep = TRANSPORT.command(command, timeout)
    except OpError as e:
        if e.code == "timeout":
            closed = dismiss_dialogs()
            if closed:
                raise OpError("app_error", "Audacity showed a message (%s) instead of doing %s" % (
                    ", ".join(closed), command.split(":", 1)[0]), effect="unknown")
        raise
    _LOG.append({"cmd": command[:200], "ms": round((time.time() - t0) * 1000.0, 1),
                 "ok": rep.get("finished_ok")})
    body = rep.get("body", "")
    if not rep.get("finished_ok") and not allow_fail:
        msg = body.strip().splitlines()[-1] if body.strip() else "the command failed"
        raise OpError("app_error", "Audacity refused %s: %s" % (command.split(":", 1)[0], msg[:200]),
                      effect="unknown")
    return body


def render(name, params=None, macro=False):
    """('Amplify', {'Ratio': 2}) -> 'Amplify: Ratio=2' (pipe) or 'Amplify:Ratio="2"' (macro file line)."""
    parts = []
    for k, v in (params or {}).items():
        if isinstance(v, bool):
            v = 1 if v else 0
        if isinstance(v, (int, float)):
            v = num(v)
        if macro:
            parts.append('%s=%s' % (k, quote_value(v)))
        else:
            sv = str(v)
            parts.append('%s=%s' % (k, quote_value(sv) if (" " in sv or sv == "") else sv))
    return ("%s:%s" if macro else "%s: %s") % (name, " ".join(parts)) if parts else "%s:" % name


def macro_ok():
    """True when the Assistant Step macro has a menu item in this Audacity. Once per broker session: when it is
 missing, write the macro file and rebuild the menus (SetPreference with Reload), then look again."""
    try:
        known = TRANSPORT.get("macro_ok")
    except OpError:
        known = None
    if known is not None:
        return bool(known)
    cat = catalog()
    ok = MACRO_ID in cat.get("menus", ())
    if not ok:
        try:
            d = macro_dir()
            if not os.path.isdir(d):
                os.makedirs(d)
            path = os.path.join(d, MACRO_NAME + ".txt")
            if not os.path.isfile(path):
                with open(path, "w") as f:
                    f.write("FitInWindow:\n")
            cmd('SetPreference: Name="/GUI/ShowSplashScreen" Value="0" Reload=1')
            ok = MACRO_ID in catalog(refresh_menus=True).get("menus", ())
        except (OpError, OSError):
            ok = False
    TRANSPORT.set_state("macro_ok", ok)
    return ok


def effect(steps, timeout=CMD_TIMEOUT_S):
    """Run scripting commands through the Assistant Step macro, so the tool call is undone as a whole (one undo
 step, plus one per menu command in it, all counted in _UNDO). steps: [(name, params)], each checked against
 the catalog first. Falls back to plain commands."""
    cat = catalog()
    for name, params in steps:
        check_parts(name, {k: (num(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else
                               (1 if v is True else 0 if v is False else v)) for k, v in (params or {}).items()},
                    cat)
    if macro_ok():
        path = os.path.join(macro_dir(), MACRO_NAME + ".txt")
        with open(path, "w") as f:
            for name, params in steps:
                f.write(render(name, params, macro=True) + "\n")
        cmd(MACRO_ID + ":", timeout=timeout, checked=False)
        # one step for the macro, plus one for each step that pushes its own (Split, AddLabel, New Label Track as
        # menu commands; SetLabel from 3.0): measured on 2.4.2 and 3.7.8, see OWN_UNDO_FROM
        _UNDO[0] += 1 + sum(1 for name, _ in steps if pushes_own_step(name, cat))
        return "macro"
    for name, params in steps:
        cmd(render(name, params), timeout=timeout)
    return "direct"


def menu(name, timeout=CMD_TIMEOUT_S):
    """A menu command (Delete, Trim, Split, Undo...): it pushes its own undo step."""
    cmd(name + ":", timeout=timeout)
    _UNDO[0] += 1


def get_info(kind):
    return parse_json_body(cmd("GetInfo: Type=%s Format=JSON" % kind))


def tracks():
    t = get_info("Tracks")
    return t if isinstance(t, list) else []


def project_end(ts=None):
    ts = tracks() if ts is None else ts
    ends = [float(t.get("end", 0) or 0) for t in ts if t.get("kind") == "wave"]
    return max(ends) if ends else 0.0


def find_track(ts, name, wave_only=True):
    """(index, info) of the track named `name` (as in its track header); index counts every track."""
    if not isinstance(name, str) or not name.strip():
        raise OpError("bad_argument", "name the track as its header shows it")
    want = norm_name(name)
    hits = [(i, t) for i, t in enumerate(ts) if norm_name(t.get("name", "")) == want]
    if wave_only:
        hits = [(i, t) for i, t in hits if t.get("kind") == "wave"] or hits
    if not hits:
        raise OpError("not_found", "no track named %r in Audacity" % name)
    if len(hits) > 1:
        raise OpError("ambiguous", "more than one track is named %r" % name)
    return hits[0]


def wave_indices(ts):
    return [i for i, t in enumerate(ts) if t.get("kind") == "wave"]


def resolve_scope(ts, track):
    """(list of track indices, label for receipts, end time of the scope)."""
    if track is None or (isinstance(track, str) and norm_name(track) in ("", "all", "all tracks", "every track")):
        idx = wave_indices(ts)
        if not idx:
            raise OpError("not_found", "Audacity has no audio track")
        return idx, "all tracks", max(float(ts[i].get("end", 0) or 0) for i in idx)
    i, t = find_track(ts, track)
    return [i], "track %s" % t.get("name"), float(t.get("end", 0) or 0)


def select_steps(indices, t0, t1):
    """The Select commands that select t0..t1 on the given tracks (and nothing else)."""
    out, first = [], True
    for i in indices:
        out.append(("Select", {"Start": t0, "End": t1, "RelativeTo": "ProjectStart", "Track": i, "TrackCount": 1,
                               "Mode": "Set" if first else "Add"}))
        first = False
    return out


def select_range(indices, t0, t1):
    for name, params in select_steps(indices, t0, t1):
        cmd(render(name, params))


def fit():
    cmd("FitInWindow:", allow_fail=True)


def range_args(a, end_of_scope, need=True, start_key="start", end_key="end"):
    s, e = a.get(start_key), a.get(end_key)
    if s is None and e is None and not need:
        return 0.0, end_of_scope
    if s is None or e is None:
        raise OpError("bad_argument", "give both %s and %s" % (start_key, end_key))
    t0 = parse_time(s, start_key, end_value=end_of_scope)
    t1 = parse_time(e, end_key, end_value=end_of_scope)
    if t1 <= t0 + TIME_EPS:
        raise OpError("bad_argument", "%s must be after %s" % (end_key, start_key))
    if t0 >= end_of_scope - TIME_EPS:
        raise OpError("bad_argument", "%s %s is past the end of the audio" % (start_key, fmt_s(t0)))
    return t0, min(t1, end_of_scope) if end_of_scope > 0 else t1


def _done(summary, extra=None):
    out = {"summary": summary, "id": _rid(summary)}
    if extra:
        out.update(extra)
    out["_detail"] = {"commands": list(_LOG), "undo_steps": _UNDO[0]}
    fb = _give_front_back()
    if fb:
        out["_detail"]["front"] = fb
    if _UNDO[0] > 0:
        try:
            TRANSPORT.push_undo(_UNDO[0])
        except OpError:
            pass
    return out


def _begin():
    del _LOG[:]
    _UNDO[0] = 0
    _FRONT.clear()
    try:
        _FRONT["start"] = active_window()  # given back at the end of the op if Audacity took the front
    except Exception:
        pass
    _CAT.pop("cat", None)  # read again from the broker: Audacity may have restarted since the last op


# == desktop helpers: keys, windows and the window in front (shared by audacity.py, gimp.py and vlc.py)
# One implementation for three modules: the window list is core's own wmctrl parser, the window in front is
# core's own reading of _NET_ACTIVE_WINDOW. A key is pressed only while the window it is meant for is in front
# (checked right before the press), and an op that had to raise a window gives the front back to the window that
# had it, so the user's focus is where they left it. The VM-wide op lock (core) keeps any other op out meanwhile.
FRONT_WAIT_S = 1.5


class _CoreSh(object):
    """What core's window helpers expect of an op context: a shell runner."""

    @staticmethod
    def sh(argv, timeout=10.0, input_text=None):
        return core._sh(argv, timeout=timeout, input_text=input_text)


def _xkeys(combo):
    """Press a key combination ("ctrl+alt+shift+n") on the X display: python-xlib XTEST, else xdotool. Callers
 use press_in, which checks the window in front first."""
    try:
        from Xlib import X, XK, display
        from Xlib.ext import xtest
        d = display.Display()
        alias = {"ctrl": "Control_L", "control": "Control_L", "alt": "Alt_L", "shift": "Shift_L",
                 "enter": "Return", "esc": "Escape", "super": "Super_L", "space": "space"}
        codes = []
        for k in combo.split("+"):
            ks = XK.string_to_keysym(alias.get(k.lower(), k))
            if not ks:
                raise ValueError("unknown key %r" % k)
            codes.append(d.keysym_to_keycode(ks))
        for c in codes:
            xtest.fake_input(d, X.KeyPress, c)
            d.sync()
        for c in reversed(codes):
            xtest.fake_input(d, X.KeyRelease, c)
            d.sync()
        d.close()
        return "xlib"
    except ImportError:
        pass
    p = subprocess.run(["xdotool", "key", "--clearmodifiers", combo], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=5)
    if p.returncode != 0:
        raise OpError("unavailable", "cannot press keys in the VM (no python-xlib, no xdotool)")
    return "xdotool"


def _wm_windows():
    """Every top-level window as core parses ``wmctrl -l -x -p -G``: {id, desktop, pid, rect, wm_class, title}.
 A window that closes while wmctrl reads it makes wmctrl fail (BadWindow): retry."""
    if core is None:
        return []
    p = None
    for _ in range(6):
        try:
            p = subprocess.run(["wmctrl", "-l", "-x", "-p", "-G"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            p = None
        if p is not None and p.returncode == 0:
            break
        time.sleep(0.15)
    if p is None or p.returncode != 0:
        return []
    return core._parse_wmctrl(p.stdout)


def active_window():
    """The id of the window in front (_NET_ACTIVE_WINDOW), or None."""
    if core is None:
        return None
    return core._active_window(_CoreSh)


def _activate(wid):
    subprocess.run(["wmctrl", "-i", "-a", "0x%08x" % wid], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                   timeout=5)


def close_window(wid):
    """Ask the window manager to close a window (its title bar's close button: Cancel for a dialog); no key."""
    subprocess.run(["wmctrl", "-i", "-c", "0x%08x" % wid], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                   timeout=5)


def bring_to_front(wid, what, timeout=FRONT_WAIT_S, clock=time.time, sleep=time.sleep):
    """Raise window wid and wait until the window manager reports it in front. Returns the id of the window that
 was in front before. Refuses (effect none) when it does not come to the front, so no key ever goes elsewhere."""
    prev = active_window()
    if prev == wid:
        return prev
    _activate(wid)
    deadline = clock() + timeout
    while active_window() != wid:
        if clock() > deadline:
            raise OpError("app_error", "%s did not come to the front, so nothing was pressed" % what, effect="none")
        sleep(0.05)
    return prev


def press_in(wid, combo, what):
    """Press combo only while window wid is in front, checked right before the press (raised again if needed)."""
    if active_window() != wid:
        bring_to_front(wid, what)
    return _xkeys(combo)


def give_front_back(prev, raised, timeout=FRONT_WAIT_S, clock=time.time, sleep=time.sleep):
    """After an op raised its own window: bring back the window that was in front before, when it still exists.
 Returns True when it is in front again."""
    if not prev or prev == raised or active_window() == prev:
        return False
    if not any(w["id"] == prev for w in _wm_windows()):
        return False
    # a closing dialog hands the focus back to its parent a moment later, which can undo a single activation:
    # activate until the window manager reports the earlier window in front for a little while
    deadline = clock() + timeout
    held = 0
    while clock() < deadline:
        if active_window() == prev:
            held += 1
            if held >= 3:
                return True
        else:
            held = 0
            _activate(prev)
        sleep(0.1)
    return active_window() == prev


def _audacity_windows():
    return [w for w in _wm_windows() if "audacity" in w["wm_class"].lower()]


def _main_window(wins=None):
    wins = [w for w in (wins if wins is not None else _audacity_windows())
            if w["title"] and w["title"] != NR_DIALOG_TITLE]
    big = sorted(wins, key=lambda w: -(w["rect"][2] - w["rect"][0]) * (w["rect"][3] - w["rect"][1]))
    return big[0] if big else None


def _gone(wid, wait_s=1.0):
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if not any(x["id"] == wid for x in _audacity_windows()):
            return True
        time.sleep(0.1)
    return False


def dismiss_dialogs(keep=()):
    """Close Audacity's message boxes (every Audacity window but the main one). Called only after a command timed
 out, so the box is ours (a refused value), never the user's work. First the window manager's close request
 (no key), then Escape and Return, each pressed only while the box is in front; the front is given back."""
    wins = _audacity_windows()
    main = _main_window(wins)
    closed = []
    prev = active_window()
    for w in wins:
        if (main and w["id"] == main["id"]) or not w["title"] or w["title"] in keep or \
                w["title"].startswith("Audacity is starting"):
            continue
        close_window(w["id"])
        if _gone(w["id"]):
            closed.append(w["title"])
            continue
        for key in ("Escape", "Return"):
            try:
                press_in(w["id"], key, "Audacity's message %r" % w["title"])
            except OpError:
                break
            if _gone(w["id"], 0.5):
                closed.append(w["title"])
                break
    if closed and prev and not any(w["id"] == prev and w["title"] in closed for w in wins):
        give_front_back(prev, None)
    return closed


# == the noise profile of this Audacity
def _audacity_pid():
    """The pid of this user's running Audacity (the oldest one), or None."""
    pids = []
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            if os.stat("/proc/" + p).st_uid != UID:
                continue
            with open("/proc/%s/comm" % p) as f:
                if f.read().strip() == "audacity":
                    pids.append(int(p))
        except OSError:
            continue
    return min(pids) if pids else None


def _session_state():
    """This Audacity process's noise state: {pid, nr_profiled, nr_db}; {} when the file is for another process."""
    try:
        with open(SESSION_STATE) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return {}
    pid = _audacity_pid()
    return st if (pid and isinstance(st, dict) and st.get("pid") == pid) else {}


def _save_session_state(**changes):
    st = _session_state()
    st.update(changes)
    st.update(pid=_audacity_pid(), t=time.time())
    try:
        with open(SESSION_STATE, "w") as f:
            json.dump(st, f)
    except OSError:
        pass


def open_by_audacity(path):
    """True when the running Audacity holds the file open (its current project: Audacity 3 keeps the .aup3 open)."""
    pid = _audacity_pid()
    if not pid:
        return False
    want = os.path.realpath(path)
    try:
        fds = os.listdir("/proc/%d/fd" % pid)
    except OSError:
        return False
    for fd in fds:
        try:
            if os.path.realpath(os.readlink("/proc/%d/fd/%s" % (pid, fd))) == want:
                return True
        except OSError:
            continue
    return False


def nr_profiled():
    """True when this Audacity process already took a noise profile (so a scripted run now reduces)."""
    return bool(_session_state().get("nr_profiled"))


def set_nr_profiled():
    _save_session_state(nr_profiled=True)


def nr_db_now():
    """The "Noise reduction (dB)" a scripted run of this Audacity uses: what this module last set through the window,
 else the saved setting (/Effects/NoiseReduction/Gain), else Audacity's default."""
    v = _session_state().get("nr_db")
    if isinstance(v, (int, float)):
        return float(v)
    try:
        body = cmd('GetPreference: Name="/Effects/NoiseReduction/Gain"', allow_fail=True)
        return float(body.strip().splitlines()[-1]) if body.strip() else NR_DEFAULT_DB
    except (OpError, ValueError, IndexError):
        return NR_DEFAULT_DB


def _open_nr_window(timeout, purpose):
    """Open Noise Reduction with its shortcut, pressed only while Audacity's main window is in front (raised and
 checked first; refused with nothing pressed when it does not come to the front). Returns (window, how). The
 window that was in front when the op began gets the front back at its end (_give_front_back)."""
    wins = _audacity_windows()
    main = _main_window(wins)
    if main is None:
        raise OpError("unavailable", "the Audacity window is not on screen")
    other = [w["title"] for w in wins if w["id"] != main["id"] and w["title"] and w["title"] != NR_DIALOG_TITLE]
    if other:
        raise OpError("app_error", "Audacity shows another window (%s), so Noise Reduction cannot open for %s" % (
            ", ".join(other), purpose), effect="none")
    bring_to_front(main["id"], "Audacity's window")
    time.sleep(0.2)
    how = press_in(main["id"], NR_SHORTCUT, "Audacity's window")
    deadline = time.time() + timeout
    while time.time() < deadline:
        dlg = next((w for w in _audacity_windows() if w["title"] == NR_DIALOG_TITLE), None)
        if dlg:
            time.sleep(0.4)
            return dlg, how
        time.sleep(0.1)
    raise OpError("app_error", "the Noise Reduction window did not open for %s (its shortcut is not set in this "
                  "Audacity)" % purpose, effect="none")


def _wait_nr_closed(deadline, what):
    while time.time() < deadline:
        if not any(w["title"] == NR_DIALOG_TITLE for w in _audacity_windows()):
            return
        time.sleep(0.1)
    raise OpError("app_error", "the Noise Reduction window did not close after %s" % what, effect="unknown")


def _cancel_nr(dlg):
    """Close the Noise Reduction window as its close button does (Cancel), without a key."""
    if dlg is not None:
        close_window(dlg["id"])


def _give_front_back():
    """At the end of an op (and of a failed reduce_noise): when the window in front at the op's start was not
 Audacity's and Audacity has the front now (its Noise Reduction window, or Audacity raising itself after a macro
 effect, seen on 3.7.8), that window gets the front back. None when nothing was to be done, else the evidence."""
    if "start" not in _FRONT:
        return None
    start = _FRONT.pop("start")
    if not start:
        return None
    try:
        # a dialog that just closed leaves no window in front for a moment, then its parent gets it: let it settle
        deadline = time.time() + FRONT_WAIT_S
        now = active_window()
        mine = set(w["id"] for w in _audacity_windows())
        while (not now or now not in mine) and now != start and time.time() < deadline:
            time.sleep(0.1)
            now = active_window()
            mine = set(w["id"] for w in _audacity_windows())
        if now == start:
            return None
        if start in mine or now not in mine:
            return None   # Audacity had the front already, or something else has it now: leave it
        back = give_front_back(start, now)
    except Exception as e:  # never fail the op for this: the change is made
        return {"given_back": "error: %s" % e}
    return {"before": "0x%08x" % start, "audacity_had": "0x%08x" % now, "given_back": back}


def _press_button(win, label):
    """Press a push button of an AT-SPI window by its label (mnemonic marks ignored); False when not found."""
    want = label.replace("&", "")
    btn, _ = _atspi_find(win, lambda n: _role(n) == "push button" and (n.name or "").replace("&", "") == want)
    if btn is None:
        return False
    btn.queryAction().doAction(0)
    return True


def _gui_noise_profile(timeout=12.0):
    """Open Noise Reduction with its shortcut and press Get Noise Profile (through the accessibility interface, else
 its Alt+G key pressed only while the window is in front); the selection is the profile."""
    deadline = time.time() + timeout
    dlg, how = _open_nr_window(timeout, "a new noise profile")
    try:
        pressed = _press_button(_atspi_nr_window(), NR_PROFILE_BUTTON)
    except OpError:
        pressed = False
    except Exception:
        pressed = False
    if not pressed:
        try:
            press_in(dlg["id"], NR_PROFILE_KEY, "the Noise Reduction window")
        except OpError:
            _cancel_nr(dlg)
            raise
        how += "+key"
    else:
        how += "+atspi"
    _wait_nr_closed(deadline, "Get Noise Profile")
    return how


# AT-SPI: the Noise Reduction window's "Noise reduction (dB)" field and its OK button
def _atspi_children(node):
    out = []
    try:
        n = node.childCount
    except Exception:
        return out
    for i in range(min(n, 200)):
        try:
            c = node[i]
        except Exception:
            continue
        if c is not None:
            out.append(c)
    return out


def _atspi_find(node, pred, depth=12):
    """Depth-first: the first node (and its parent) for which pred(node) holds."""
    stack = [(node, None, 0)]
    while stack:
        n, parent, d = stack.pop(0)
        try:
            if pred(n):
                return n, parent
        except Exception:
            pass
        if d < depth:
            stack[0:0] = [(c, n, d + 1) for c in _atspi_children(n)]
    return None, None


def _role(n):
    try:
        return n.getRoleName()
    except Exception:
        return ""


def nr_field_after(labels_and_fields, label=NR_GAIN_LABEL):
    """In a panel's children [(role, name)], the index of the first text field after the label, or None."""
    seen = False
    for i, (role, name) in enumerate(labels_and_fields):
        if role == "label" and str(name).strip() == label:
            seen = True
        elif seen and role == "text":
            return i
    return None


def _atspi_nr_window(timeout=5.0):
    try:
        import pyatspi
    except ImportError:
        raise OpError("unavailable", "pyatspi is not installed in the VM, so the reduction amount cannot be set")
    deadline = time.time() + timeout
    while time.time() < deadline:
        desk = pyatspi.Registry.getDesktop(0)
        for app in _atspi_children(desk):
            try:
                if "audacity" not in (app.name or "").lower():
                    continue
            except Exception:
                continue
            for w in _atspi_children(app):
                try:
                    if w.name == NR_DIALOG_TITLE:
                        return w
                except Exception:
                    continue
        time.sleep(0.2)
    raise OpError("unavailable", "the Noise Reduction window is not reachable through the accessibility interface")


def _gui_reduce(db, timeout=None):
    """Reduce noise on the selection through the Noise Reduction window: set "Noise reduction (dB)" and press OK,
 both through the accessibility interface (no key after the shortcut); a failure closes the window as Cancel."""
    timeout = timeout or CMD_TIMEOUT_S
    deadline = time.time() + timeout
    dlg, _ = _open_nr_window(min(timeout, 12.0), "the reduction")
    try:
        win = _atspi_nr_window()
    except OpError:
        _cancel_nr(dlg)
        raise
    panel, _ = _atspi_find(win, lambda n: any(_role(c) == "label" and (c.name or "").strip() == NR_GAIN_LABEL
                                               for c in _atspi_children(n)))
    if panel is None:
        _cancel_nr(dlg)
        raise OpError("unavailable", "the Noise Reduction window has no %r field" % NR_GAIN_LABEL)
    kids = _atspi_children(panel)
    k = nr_field_after([(_role(c), getattr(c, "name", "")) for c in kids])
    if k is None:
        _cancel_nr(dlg)
        raise OpError("unavailable", "the Noise Reduction window has no %r field" % NR_GAIN_LABEL)
    field = kids[k]
    text = num(db)
    try:
        field.queryEditableText().setTextContents(text)
        got = field.queryText().getText(0, -1)
    except Exception as e:
        _cancel_nr(dlg)
        raise OpError("app_error", "could not set the reduction amount: %s" % e, effect="none")
    if got.strip() != text:
        _cancel_nr(dlg)
        raise OpError("app_error", "the reduction field shows %r, not %s" % (got, text), effect="none")
    ok, _ = _atspi_find(win, lambda n: _role(n) == "push button" and (n.name or "") == "OK")
    if ok is None:
        _cancel_nr(dlg)
        raise OpError("unavailable", "the Noise Reduction window has no OK button")
    try:
        ok.queryAction().doAction(0)
    except Exception as e:
        _cancel_nr(dlg)
        raise OpError("app_error", "could not press OK: %s" % e, effect="none")
    _wait_nr_closed(deadline, "OK")
    cmd("GetInfo: Type=Tracks Format=JSON", timeout=max(1.0, deadline - time.time()))  # waits for the effect
    _UNDO[0] += 1  # "Applied effect: Noise Reduction"
    _save_session_state(nr_db=float(db))
    return "atspi"


if core is not None:
    @core.healer(APP)
    def _heal(marker):
        """An op was killed midway: close a message box it may have left."""
        return {"closed": dismiss_dialogs()}


# == tool ops
def _abs_path(path, example):
    if not isinstance(path, str) or not path.strip():
        raise OpError("bad_argument", "path is the file's full path")
    path = os.path.expanduser(path.strip())
    if not os.path.isabs(path):
        raise OpError("bad_argument", "path must be a full path, for example %s" % example)
    return path


@_op("audacity.import_audio", "mutating", args=["path"])
def import_audio(a, ctx):
    """Import an audio (or video) file into the open Audacity project as a new track."""
    _begin()
    path = _abs_path(a["path"], "/home/user/Studio/vo_raw.wav")
    if not os.path.isfile(path):
        raise OpError("not_found", "there is no file %s" % path)
    if not path.lower().endswith(AUDIO_IN):
        raise OpError("bad_argument", "%s is not an audio file Audacity imports" % os.path.basename(path))
    before = len(tracks())
    cmd("Import2: Filename=%s" % quote_value(path), timeout=min(CMD_TIMEOUT_S, _budget(ctx)))
    _UNDO[0] += 1  # "Imported" on the undo list
    after = tracks()
    if len(after) <= before:
        raise OpError("app_error", "Audacity did not import %s" % os.path.basename(path))
    fit()
    names = [t.get("name") for t in after[before:]]
    return _done("Imported %s into Audacity as track %s." % (os.path.basename(path), ", ".join(names)))


@_op("audacity.edit_range", "mutating", args=["action", "start", "end"], optional=["track"])
def edit_range(a, ctx):
    """Delete, silence, keep only, or insert silence over a time range of one track or of every track."""
    _begin()
    action = str(a.get("action", "")).strip().lower().replace(" ", "_")
    if action not in EDIT_ACTIONS:
        raise OpError("bad_argument", "action must be one of %s" % ", ".join(EDIT_ACTIONS))
    ts = tracks()
    idx, label, end_scope = resolve_scope(ts, a.get("track"))
    if action == "insert_silence":
        t0 = parse_time(a["start"], "start", end_value=end_scope)
        t1 = parse_time(a["end"], "end")
        if t1 <= t0 + TIME_EPS:
            raise OpError("bad_argument", "end must be after start: the silence lasts from start to end")
        if t0 > end_scope + TIME_EPS:
            raise OpError("bad_argument", "start %s is past the end of the audio" % fmt_s(t0))
        dur = t1 - t0
        effect(insert_silence_steps(get_info("Clips"), idx, t0, dur))
        fit()
        return _done("Inserted %s of silence at %s on %s." % (fmt_s(dur), fmt_s(t0), label))
    t0, t1 = range_args(a, end_scope)
    select_range(idx, t0, t1)
    if action == "delete":
        menu("Delete")
        fit()
        return _done("Deleted %s to %s on %s." % (fmt_s(t0)[:-2], fmt_s(t1), label))
    if action == "silence":
        effect([("Silence", {})])  # Generate > Silence over the selection: the same samples as Silence Audio
        return _done("Silenced %s to %s on %s." % (fmt_s(t0)[:-2], fmt_s(t1), label))
    # keep_only is Edit > Remove Special > Trim Audio: the kept audio stays where it is on the timeline
    menu("Trim")
    fit()
    return _done("Kept only %s to %s on %s." % (fmt_s(t0)[:-2], fmt_s(t1), label))


def insert_silence_steps(clips, idx, t0, dur):
    """Split each track's clip at t0, move every clip from t0 on later by dur (from the last clip back, so no clip
 lands on another) and fill the gap with generated silence; at or after a track's end, generate the silence
 there. One macro, so one undo step."""
    steps = []
    for i in idx:
        mine = sorted([(float(c["start"]), float(c["end"])) for c in clips if int(c.get("track", -1)) == i])
        if not mine or t0 >= max(c[1] for c in mine) - TIME_EPS:  # at or after the end: generate it there
            steps += select_steps([i], t0, t0 + dur) + [("Silence", {})]
            continue
        cut = [c for c in mine if c[0] + TIME_EPS < t0 < c[1] - TIME_EPS]
        if cut:
            cs, ce = cut[0]
            mine = [c for c in mine if c != cut[0]] + [(cs, t0), (t0, ce)]
            steps += select_steps([i], t0, t0) + [("Split", {})]
        later = sorted([c for c in mine if c[0] >= t0 - 1e-4], key=lambda c: -c[0])
        if later:
            steps += select_steps([i], 0.0, 0.0)
            for cs, ce in later:
                steps.append(("SetClip", {"At": (cs + ce) / 2.0, "Start": cs + dur}))
        steps += select_steps([i], t0, t0 + dur) + [("Silence", {})]  # the gap becomes real silence (exports keep it)
    if not steps:
        raise OpError("bad_argument", "there is no audio at or after %s to move" % fmt_s(t0))
    return steps


@_op("audacity.adjust_volume", "mutating", args=["method", "value_db"], optional=["track", "start", "end"])
def adjust_volume(a, ctx):
    """Amplify by a gain, normalize the peak, or normalize the loudness of one track or of every track."""
    _begin()
    method = str(a.get("method", "")).strip().lower().replace(" ", "_")
    if method not in VOLUME_METHODS:
        raise OpError("bad_argument", "method must be one of %s" % ", ".join(VOLUME_METHODS))
    v = a.get("value_db")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        try:
            v = float(str(v).lower().replace("db", "").replace("lufs", "").strip())
        except ValueError:
            raise OpError("bad_argument", "value_db must be a number of dB, for example -1 or 6")
    v = float(v)
    if method == "amplify" and not -50.0 <= v <= 50.0:
        raise OpError("bad_argument", "an amplification of %s dB is out of range (-50 to 50)" % num(v))
    if method == "normalize_peak" and not -60.0 <= v <= 0.0:
        raise OpError("bad_argument", "a peak level must be from -60 to 0 dB")
    if method == "normalize_loudness" and not -70.0 <= v <= -5.0:
        raise OpError("bad_argument", "a loudness target must be from -70 to -5 LUFS")
    ts = tracks()
    idx, label, end_scope = resolve_scope(ts, a.get("track"))
    t0, t1 = range_args(a, end_scope, need=False)
    select_range(idx, t0, t1)
    rng = "" if (t0 <= TIME_EPS and t1 >= end_scope - TIME_EPS) else " from %s to %s" % (fmt_s(t0)[:-2], fmt_s(t1))
    if method == "amplify":
        effect([("Amplify", {"Ratio": 10.0 ** (v / 20.0), "AllowClipping": False})])
        return _done("Amplified %s by %s dB%s." % (label, num(v), rng))
    if method == "normalize_peak":
        spec = catalog().get("commands", {}).get("Normalize", {})
        gain = "ApplyGain" if "ApplyGain" in spec else "ApplyVolume"  # 2.x, 3.x
        effect([("Normalize", {"PeakLevel": v, gain: True, "RemoveDcOffset": True, "StereoIndependent": False})])
        return _done("Normalized the peak of %s to %s dB%s." % (label, num(v), rng))
    effect([("LoudnessNormalization", {"StereoIndependent": False, "LUFSLevel": v, "DualMono": True,
                                       "NormalizeTo": 0})])
    return _done("Normalized the loudness of %s to %s LUFS%s." % (label, num(v), rng))


@_op("audacity.fade", "mutating", args=["direction", "start", "end"], optional=["track"])
def fade(a, ctx):
    """A linear fade in or fade out over a time range of one track or of every track."""
    _begin()
    d = str(a.get("direction", "")).strip().lower().replace("fade_", "").replace("fade ", "")
    if d not in FADE_DIRECTIONS:
        raise OpError("bad_argument", "direction must be in or out")
    ts = tracks()
    idx, label, end_scope = resolve_scope(ts, a.get("track"))
    t0, t1 = range_args(a, end_scope)
    select_range(idx, t0, t1)
    effect([("FadeIn" if d == "in" else "FadeOut", {})])
    return _done("Faded %s %s from %s to %s." % (d, label, fmt_s(t0)[:-2], fmt_s(t1)))


def reduction_arg(v):
    """reduction_db as a number of dB from 0 to 48 (the window's range), or None."""
    if v is None:
        return None
    if isinstance(v, bool):
        raise OpError("bad_argument", "reduction_db is a number of dB, for example 12")
    try:
        db = float(str(v).lower().replace("db", "").strip()) if isinstance(v, str) else float(v)
    except ValueError:
        raise OpError("bad_argument", "reduction_db is a number of dB, for example 12")
    if not NR_DB_RANGE[0] <= db <= NR_DB_RANGE[1]:
        raise OpError("bad_argument", "reduction_db must be from %s to %s dB" % (num(NR_DB_RANGE[0]),
                                                                              num(NR_DB_RANGE[1])))
    return db


@_op("audacity.reduce_noise", "mutating", args=["track", "noise_start", "noise_end"],
     optional=["start", "end", "reduction_db"])
def reduce_noise(a, ctx):
    """Noise Reduction: take the noise profile from a stretch of noise only, then reduce noise on the track."""
    _begin()
    db = reduction_arg(a.get("reduction_db"))
    ts = tracks()
    i, t = find_track(ts, a.get("track"))
    tend = float(t.get("end", 0) or 0)
    p0, p1 = range_args(a, tend, start_key="noise_start", end_key="noise_end")
    if p1 - p0 < MIN_PROFILE_S:
        raise OpError("bad_argument", "the noise sample must be at least %s long" % fmt_s(MIN_PROFILE_S))
    t0, t1 = range_args(a, tend, need=False)
    now_db = nr_db_now()
    try:
        select_range([i], p0, p1)
        if not nr_profiled():
            cmd("NoiseReduction:")  # the first run in an Audacity session takes the profile
            how = "script"
        else:
            how = _gui_noise_profile()
        set_nr_profiled()
        select_range([i], t0, t1)
        if db is None or abs(db - now_db) < 1e-6:
            effect([("NoiseReduction", {})], timeout=min(CMD_TIMEOUT_S, _budget(ctx)))
            used, by = now_db, "script"
        else:
            by = _gui_reduce(db, timeout=_budget(ctx))
            used = db
    except OpError:
        _give_front_back()
        raise
    rng = "" if (t0 <= TIME_EPS and t1 >= tend - TIME_EPS) else " from %s to %s" % (fmt_s(t0)[:-2], fmt_s(t1))
    out = _done("Reduced noise on track %s%s by %s dB, with the noise profile from %s to %s." % (
        t.get("name"), rng, num(used), fmt_s(p0)[:-2], fmt_s(p1)))
    out["_detail"]["profile_by"] = how
    out["_detail"]["reduce_by"] = by
    return out


@_op("audacity.truncate_silence", "mutating", optional=["track", "threshold_db", "min_silence_s", "keep_s"])
def truncate_silence(a, ctx):
    """Truncate Silence: shorten every pause longer than min_silence_s to keep_s."""
    _begin()

    def f(key, default, lo, hi):
        v = a.get(key, default)
        if v is None:
            v = default
        if isinstance(v, bool):
            raise OpError("bad_argument", "%s must be a number" % key)
        try:
            v = float(str(v).lower().replace("db", "").replace("s", "").strip()) if isinstance(v, str) else float(v)
        except ValueError:
            raise OpError("bad_argument", "%s must be a number" % key)
        if not lo <= v <= hi:
            raise OpError("bad_argument", "%s must be from %s to %s" % (key, num(lo), num(hi)))
        return v

    thr = f("threshold_db", -20.0, -80.0, -10.0)
    mn = f("min_silence_s", 0.5, 0.001, 600.0)
    keep = f("keep_s", 0.5, 0.0, 600.0)
    if keep > mn:
        raise OpError("bad_argument", "keep_s must not be longer than min_silence_s")
    ts = tracks()
    idx, label, end_scope = resolve_scope(ts, a.get("track"))
    select_range(idx, 0.0, end_scope)
    effect([("TruncateSilence", {"Threshold": thr, "Action": "Truncate Detected Silence", "Minimum": mn,
                                 "Truncate": keep, "Independent": False})], timeout=min(CMD_TIMEOUT_S, _budget(ctx)))
    fit()
    return _done("Truncated silence on %s: pauses under %s dB longer than %s cut to %s." % (
        label, num(thr), fmt_s(mn), fmt_s(keep)))


def label_rows(info):
    """GetInfo Labels -> [(track index, [(t0, t1, text), ...]), ...] in track order."""
    out = []
    for row in info or []:
        if isinstance(row, list) and len(row) == 2 and isinstance(row[1], list):
            out.append((int(row[0]), [(float(x[0]), float(x[1]), str(x[2])) for x in row[1]
                                      if isinstance(x, list) and len(x) >= 3]))
    return out


def label_steps(ts, labels, t0, t1, text):
    """The macro that adds one label t0..t1 with its text, on the first label track (made when there is none),
 and the label's number among all labels, which SetLabel needs (labels are kept in time order per track)."""
    lts = [i for i, t in enumerate(ts) if t.get("kind") == "label"]
    rows = dict(labels)
    if not lts:
        steps = [("NewLabelTrack", {})] + [("Select", {"Start": t0, "End": t1, "RelativeTo": "ProjectStart",
                                                       "Track": len(ts), "TrackCount": 1, "Mode": "Set"})]
        n = sum(len(v) for v in rows.values())
    else:
        lt = lts[0]
        steps = select_steps([lt], t0, t1)
        n = sum(len(rows.get(k, [])) for k in lts if k < lt) + sum(
            1 for x in rows.get(lt, []) if x[0] <= t0 + TIME_EPS)
    steps += [("AddLabel", {}), ("SetLabel", {"Label": n, "Text": text})]
    return steps, n


@_op("audacity.add_label", "mutating", args=["text", "start"], optional=["end"])
def add_label(a, ctx):
    """Add a label (Edit > Labels > Add Label at Selection) at a time or over a time range, with its text."""
    _begin()
    text = a.get("text")
    if not isinstance(text, str) or not text.strip():
        raise OpError("bad_argument", "text is the label's words")
    text = " ".join(text.split())
    if len(text) > 200:
        raise OpError("too_large", "a label is at most 200 characters")
    quote_value(text)
    ts = tracks()
    pend = project_end(ts)
    t0 = parse_time(a["start"], "start", end_value=pend)
    t1 = parse_time(a["end"], "end", end_value=pend) if a.get("end") is not None else t0
    if t1 < t0 - TIME_EPS:
        raise OpError("bad_argument", "end must not be before start")
    steps, n = label_steps(ts, label_rows(get_info("Labels")), t0, t1, text)
    effect(steps)
    cmd("SelectNone:")  # leaves the label's text box, so later typing does not go into it
    after = [x for _, rows in label_rows(get_info("Labels")) for x in rows]
    if not any(x[2] == text and abs(x[0] - t0) < 1e-3 for x in after):
        raise OpError("app_error", "Audacity did not add the label", effect="unknown")
    fit()
    where = fmt_s(t0) if t1 - t0 < TIME_EPS else "%s to %s" % (fmt_s(t0)[:-2], fmt_s(t1))
    return _done("Added the label %r at %s." % (text if len(text) <= 40 else text[:37] + "...", where))


@_op("audacity.export_audio", "mutating", args=["path"], optional=["channels", "sample_rate"])
def export_audio(a, ctx):
    """Export the project's audio to a file (the format follows the extension), or save the project (.aup)."""
    _begin()
    path = _abs_path(a["path"], "/home/user/Studio/vo_clean.wav")
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        raise OpError("not_found", "there is no folder %s" % folder)
    if not os.access(folder, os.W_OK):
        raise OpError("app_error", "the folder %s is not writable" % folder)
    low = path.lower()
    ts = tracks()
    if not wave_indices(ts):
        raise OpError("not_found", "Audacity has no audio track to export")
    pext = project_ext()
    if low.endswith((".aup", ".aup3")):
        if not low.endswith(pext):
            raise OpError("bad_argument", "this Audacity saves its projects as %s files" % pext)
        replaced = []
        if os.path.exists(path) and not open_by_audacity(path):
            # another project's file (Save As would ask "replace it?"; the agent named the file, so it is replaced):
            # Audacity 3 refuses to save over it ("Error Saving Project"), so it goes first, with SQLite's sidecars
            for f in (path, path + "-wal", path + "-shm", path + "-journal"):
                if os.path.exists(f):
                    os.remove(f)
                    replaced.append(os.path.basename(f))
        cmd("SaveProject2: Filename=%s AddToHistory=0" % quote_value(path), timeout=min(CMD_TIMEOUT_S, _budget(ctx)))
        if not os.path.isfile(path):
            raise OpError("app_error", "Audacity did not save %s" % path, effect="unknown")
        out = _done("Saved the Audacity project as %s." % path)
        out["_detail"]["replaced"] = replaced
        return out
    if not low.endswith(AUDIO_OUT):
        raise OpError("bad_argument", "the file must end in one of %s, or %s for the project" % (
            ", ".join(AUDIO_OUT), pext))
    ch = a.get("channels")
    if ch is None:
        ch = 2 if any(int(ts[i].get("channels", 1) or 1) > 1 for i in wave_indices(ts)) else 1
    if isinstance(ch, str):
        ch = {"mono": 1, "stereo": 2}.get(ch.strip().lower(), ch)
    try:
        ch = int(ch)
    except (TypeError, ValueError):
        raise OpError("bad_argument", "channels must be 1 (mono) or 2 (stereo)")
    if ch not in (1, 2):
        raise OpError("bad_argument", "channels must be 1 (mono) or 2 (stereo)")
    rate_txt = ""
    sr = a.get("sample_rate")
    if sr is not None:
        try:
            sr = int(float(sr))
        except (TypeError, ValueError):
            raise OpError("bad_argument", "sample_rate is a number of Hz, for example 44100")
        if sr not in (8000, 11025, 16000, 22050, 32000, 44100, 48000, 88200, 96000):
            raise OpError("bad_argument", "sample_rate %d is not a project rate Audacity offers" % sr)
        cmd("SetProject: Rate=%d" % sr)
        rate_txt = " at %d Hz" % sr
    mtime = os.path.getmtime(path) if os.path.exists(path) else None
    # Export2 writes the selected audio: select everything first (an empty selection gives an empty file)
    cmd("SelectAll:")
    cmd("Export2: Filename=%s NumChannels=%d" % (quote_value(path), ch), timeout=min(CMD_TIMEOUT_S, _budget(ctx)))
    if not os.path.isfile(path) or (mtime is not None and os.path.getmtime(path) == mtime):
        raise OpError("app_error", "Audacity did not write %s" % path, effect="unknown")
    return _done("Exported the project's audio to %s (%s%s)." % (path, "mono" if ch == 1 else "stereo", rate_txt))


def _playing():
    """True when Audacity has an open playback stream on the sound server (running or paused); False when it has none
 or the sound server cannot be asked."""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % UID)
    try:
        out = subprocess.run(["pactl", "list", "sink-inputs", "short"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env=env, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(out.strip())


@_op("audacity.play", "view", optional=["start", "end", "stop"])  # an agent tool (editing tasks must involve listening)
def play(a, ctx):
    """Play the project (or start..end) through the VM's sound output, returning once playback has started; stop=true
 stops it. Playback changes no track, label or undo step; it only moves the selection to the stretch played."""
    _begin()
    stop = a.get("stop")
    if isinstance(stop, str):
        stop = stop.strip().lower() in ("1", "true", "yes")
    if stop:
        if _playing():
            cmd("DefaultPlayStop:")   # Audacity's Play/Stop toggle: running playback stops
            time.sleep(0.2)
            return _done("Stopped the playback.")
        return _done("Nothing was playing.")
    ts = tracks()
    idx = wave_indices(ts)
    if not idx:
        raise OpError("not_found", "Audacity has no audio track to play")
    total = project_end(ts)
    t0, t1 = 0.0, total
    if a.get("start") is not None or a.get("end") is not None:
        t0 = parse_time(a["start"], "start", end_value=total) if a.get("start") is not None else 0.0
        t1 = parse_time(a["end"], "end", end_value=total) if a.get("end") is not None else total
        if t1 <= t0 + TIME_EPS:
            raise OpError("bad_argument", "end must be after start")
        if t0 >= total - TIME_EPS:
            raise OpError("bad_argument", "start %s is past the end of the audio" % fmt_s(t0))
        t1 = min(t1, total)
    if _playing():   # the Play/Stop toggle would stop a playback that is running instead of starting a new one
        cmd("DefaultPlayStop:")
        time.sleep(0.3)
    select_range(idx, t0, t1)
    cmd("DefaultPlayStop:")   # no "Play" or "PlayStop" id in Audacity 3.7.8's scripting; this is the Play/Stop key
    time.sleep(PLAY_START_S)
    whole = t0 <= TIME_EPS and t1 >= total - TIME_EPS
    what = "the whole project (%s)" % fmt_s(total) if whole else "%s to %s" % (fmt_s(t0)[:-2], fmt_s(t1))
    return _done("Started playing %s; the sound plays on the user's computer and comes through the shared screen's "
                 "audio, for %s." % (what, fmt_s(t1 - t0)))


@_op("audacity.select", "view", optional=["track", "start", "end"], internal=True)
def select_op(a, ctx):
    """Show a selection (a time range on a track, or every track); for setup, calibration and the harness."""
    _begin()
    ts = tracks()
    idx, label, end_scope = resolve_scope(ts, a.get("track"))
    if a.get("start") is None and a.get("end") is None:
        cmd("SelectNone:")
        return _done("Cleared the selection.")
    t0, t1 = range_args(a, end_scope)
    select_range(idx, t0, t1)
    return _done("Selected %s to %s on %s." % (fmt_s(t0)[:-2], fmt_s(t1), label))


@_op("audacity.undo", "mutating", internal=True)
def undo(a, ctx):
    """Undo the last Audacity tool call (the undo-list steps it made; Edit > Undo once if none is recorded)."""
    _begin()
    n = None
    try:
        n = TRANSPORT.pop_undo()
    except OpError:
        n = None
    n = n if isinstance(n, int) and n > 0 else 1
    for _ in range(n):
        cmd("Undo:")
    fit()
    out = _done("Undid the last change in Audacity.")
    out["_detail"]["undo_steps_undone"] = n
    return out


# == locate and snapshot
# Screen geometry. GetInfo Boxes gives the window's frame box (screen) and child boxes relative to a point
# (LOC_DX, LOC_DY) from the frame's top-left. After Fit to Width, time t sits at x = left + t * zoom, where left is
# just right of the track's vertical ruler and zoom = (usable width - 10) / project length (ViewActions DoZoomFit).
# Calibrated against the selection edge Audacity draws: on the VM with Audacity 2.4.2 (cuw) and again with 3.7.8
# (cuw, GNOME, 1920x1080, maximized): x within 2 px at 0.5 to 9 s on a mono and a stereo track.
LOC_DX = 8
LOC_DY = 1
LOCATE_LEFT_PAD = -1
LOCATE_RIGHT_PAD = 8


def _boxes():
    b = get_info("Boxes")
    return b if isinstance(b, list) else []


def track_geometry(boxes):
    """(frame box, track panel box, [VRuler boxes in track order])."""
    win = next((x for x in boxes if x.get("name") == "Audacity Window" or x.get("label") == "Audacity Window"), None)
    panel = next((x for x in boxes if x.get("label") == "Track Panel"), None)
    rulers = [x["box"] for x in boxes if x.get("label") == "VRuler"]
    if win is None or panel is None:
        raise OpError("unavailable", "Audacity did not report its window layout")
    return win["box"], panel["box"], rulers


def time_to_x(t, t_end, panel, ruler_right, origin_x, h=0.0):
    left = origin_x + ruler_right + 1 + LOCATE_LEFT_PAD
    right = origin_x + panel[2] - LOCATE_RIGHT_PAD
    zoom = max(1.0, (right - left) - 10.0) / max(t_end - h, 1e-3)
    return left + (t - h) * zoom


def rulers_for(ts, rulers, i):
    """The VRuler box of track i, spanning all its channels: [x0, y0, x1, y1]. Audacity 2.4.2 draws one ruler per
 channel (a stereo track has two) and one per label track; 3.x none for a label track."""
    per = [int(t.get("channels") or 1) if t.get("kind") == "wave" else 1 for t in ts]
    waves_only = [n if t.get("kind") == "wave" else 0 for n, t in zip(per, ts)]
    for counts in (per, waves_only):
        if sum(counts) == len(rulers) and counts[i] > 0:
            k = sum(counts[:i])
            mine = rulers[k:k + counts[i]]
            return [min(r[0] for r in mine), min(r[1] for r in mine), max(r[2] for r in mine),
                    max(r[3] for r in mine)]
    raise OpError("unavailable", "the track is not in view")


@_op("audacity.locate", "read", args=["anchor"], internal=True)
def locate(a, ctx):
    """A time or a time span on a named track -> its screen rectangle [x0, y0, x1, y1]. Anchors: {track, time},
 {track, start, end}, or {waveform_span: {track, start, end}}; times in the project's current timeline."""
    _begin()
    anchor = a["anchor"]
    if isinstance(anchor, dict) and isinstance(anchor.get("waveform_span"), dict):
        anchor = anchor["waveform_span"]
    if not isinstance(anchor, dict):
        raise OpError("bad_argument", "anchor is {track, time} or {track, start, end}")
    ts = tracks()
    if anchor.get("track") is None and len(wave_indices(ts)) == 1:
        i = wave_indices(ts)[0]
    else:
        i, _ = find_track(ts, anchor.get("track"), wave_only=False)
    pend = project_end(ts)
    if "time" in anchor:
        t0 = t1 = parse_time(anchor["time"], "time", end_value=pend)
    else:
        t0 = parse_time(anchor.get("start", 0), "start", end_value=pend)
        t1 = parse_time(anchor.get("end", "end"), "end", end_value=pend)
    fit()  # the view the formula assumes (Fit to Width keeps the whole project in view)
    win, panel, rulers = track_geometry(_boxes())
    r = rulers_for(ts, rulers, i)
    ox, oy = int(win[0]) + LOC_DX, int(win[1]) + LOC_DY
    x0 = time_to_x(t0, pend, panel, r[2], ox)
    x1 = time_to_x(t1, pend, panel, r[2], ox)
    y0, y1 = oy + r[1], oy + r[3]
    if x1 - x0 < 6:
        x0, x1 = x0 - 3, x1 + 3
    rect = [int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))]
    what = fmt_s(t0) if t0 == t1 else "%s to %s" % (fmt_s(t0), fmt_s(t1))
    return {"summary": "Located %s on track %s." % (what, ts[i].get("name")),
            "rect": rect, "visible": True, "track": ts[i].get("name"), "t0": t0, "t1": t1,
            "_detail": {"window": win, "panel": panel, "ruler": r, "origin": [ox, oy], "end": pend}}


def _project_file():
    """The saved .aup3/.aup project Audacity holds open (read from its open files), or None for an unsaved one."""
    pid = _audacity_pid()
    try:
        fds = os.listdir("/proc/%d/fd" % pid) if pid else []
    except OSError:
        return None
    for fd in fds:
        try:
            tgt = os.path.realpath(os.readlink("/proc/%d/fd/%s" % (pid, fd)))
        except OSError:
            continue
        if tgt.endswith((".aup3", ".aup")) and not tgt.startswith("/tmp/") and "/AutoSave" not in tgt:
            return tgt
    return None


def _opened_from():
    """The file Audacity was started on (its command line), when it exists; the track name shows only the stem."""
    pid = _audacity_pid()
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            args = f.read().decode("utf-8", "replace").split("\0")[1:]
    except (OSError, TypeError):
        return None
    for x in args:
        if x and not x.startswith("-") and os.path.isabs(x) and os.path.isfile(x):
            return x
    return None


@_op("audacity.properties", "read", optional=["track"])
def properties(a, ctx):
    """The project and track information: the saved project file and folder, each track's name, kind, channels, length and
 mute/solo, the project length and how many labels there are. Reads only (properties tool)."""
    _begin()
    ts = tracks()
    if a.get("track") is not None:
        ts = [find_track(ts, a["track"], wave_only=False)[1]]
    pf = _project_file()
    parts = [("project file %s, in the folder %s" % (pf, os.path.dirname(pf))) if pf
             else "the project is not saved to a file yet"]
    src = _opened_from()
    if src:
        parts.append("started on the file %s" % src)
    parts[0] = parts[0][0].upper() + parts[0][1:]
    if not ts:
        return _done("Audacity properties. " + parts[0] + "; no tracks.")
    rows = []
    for t in ts:
        bits = [t.get("kind", "track")]
        if t.get("kind") == "wave":
            ch = t.get("channels")
            bits += [{1: "mono", 2: "stereo"}.get(ch, "%s channels" % ch) if ch else "unknown channels",
                     ("%s long" % fmt_s(t.get("end", 0) or 0)) if not t.get("start") else
                     "from %s to %s" % (fmt_s(t.get("start", 0) or 0), fmt_s(t.get("end", 0) or 0))]
        flags = [k for k in ("mute", "solo") if t.get(k)]
        if flags:
            bits.append(" and ".join(flags))
        rows.append("%s (%s)" % (t.get("name", "unnamed"), ", ".join(bits)))
    parts.append("%d track%s: %s" % (len(rows), "" if len(rows) == 1 else "s", "; ".join(rows)))
    if a.get("track") is None:
        parts.append("project length %s" % fmt_s(project_end(ts)))
    return _done("Audacity properties. " + "; ".join(parts) + ".")


@_op("audacity.snapshot", "read", internal=True)
def snapshot(a, ctx):
    """Audacity's state for the checker and the state probe: tracks, clips, labels (never the agent)."""
    _begin()
    v = audacity_version()
    out = {"app": APP, "version": VERSION, "audacity": ".".join(str(x) for x in v) if v else None}
    try:
        ts = tracks()
    except OpError as e:
        out.update(running=False, error=e.message, summary="Audacity is not reachable.")
        return out
    out["running"] = True
    out["tracks"] = [{k: t.get(k) for k in ("name", "kind", "start", "end", "channels", "mute", "solo", "gain",
                                            "volume", "pan", "selected", "focused") if k in t} for t in ts]
    kinds = [("Clips", "clips"), ("Labels", "labels")]
    if "Selection" in catalog().get("getinfo_types", ()):
        kinds.append(("Selection", "selection"))
    for kind, key in kinds:
        try:
            out[key] = get_info(kind)
        except OpError as e:
            out[key] = {"error": e.message}
    try:
        out["broker"] = TRANSPORT.state()
    except OpError:
        out["broker"] = None
    out["nr_profiled"] = nr_profiled()
    out["nr_db"] = _session_state().get("nr_db")
    main = _main_window()
    out["window"] = main["title"] if main else None
    out["summary"] = "Audacity: %d tracks." % len(ts)
    return out


def _budget(ctx):
    try:
        return max(1.0, ctx.budget_s() - 1.0) if ctx is not None else CMD_TIMEOUT_S
    except Exception:
        return CMD_TIMEOUT_S


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--broker":
        sys.exit(broker_main())
    print("usage: audacity.py --broker  (the ops run through core.py)")
    sys.exit(2)
