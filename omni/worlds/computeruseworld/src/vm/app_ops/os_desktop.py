# ComputerUseWorld os backend (VM side): visible terminal, file operations, trash, archives, permissions, gsettings, locate, snapshot
"""os_desktop: the VM-side backend of the `os` app (GNOME desktop: Terminal, Files, Settings).

Plain version. The agent's os tools land here. A command is typed into the terminal window the user
sees, the way a person would type it, and the reply says only whether it finished and whether it
succeeded (one bit, `command_state` succeeded or failed; the exact exit status goes to the records only,
under `_detail`, ); the output stays on the screen for the agent to read. File operations
(copy, move, trash, restore, archive, permissions) act on the disk the way the Files app does, so Files
shows them at once. System settings are written with gsettings, which is what the Settings app writes.

How it plugs in. `src/vm/app_ops/core.py` is the dispatcher: `register_with_core` adds every op in
`SPECS` (`os.<verb>`) to its table. Each op is `fn(args: dict) -> dict` and returns a receipt (always a
one-line `summary`, plus short fields; never file contents, command output, counts of what a pattern
matched, or anything else the screen should tell). Detail for the records goes under `_detail`. A failure
raises `AppOpError(code, message)`, whose message follows the same rule. An op whose work
is still going on when it returns sets `"state": "running"` and a `command_id` the dispatcher can poll with
`os.command_status`. Under core every op runs inside core's op budget (`ctx.budget_s`, OSWorld kills a
request after 30 s): `sh` never waits past it, and a line too long to type in the time left is not
started.

How long a command is waited for. Every op holds core's VM-wide lock, so a terminal op waits only
RUN_WAIT_S (3 s) for the command to finish before it returns `running`; the bridge then polls
`os.command_status`, which by default answers at once (wait_s 0) and so holds the lock for
milliseconds, not seconds. A command that will not end by itself soon ends the call at once instead: one
waiting for keys in the terminal (a password or y/n prompt, input, less, an editor) or running in a window
it opened (a game, a GUI app) gets a final receipt, `state: completed` with `command_state:
waiting_for_input` or `window` (see `program_state`), so the lane is free for the agent's next call. Any
other command still running GIVE_UP_S (60 s) after it was typed (a server, `tail -f`) gets `state:
completed` with `command_state: running`. Either way the tool's result says it is still running, as its
description promises, the poll ends, and the command keeps running in the terminal.
A line that runs a GUI-input program (xdotool and the like) is refused before it is typed (contract D0).
For tests without core, `run(request)` is a small stand-alone runner with the same reply shape:
`{"status": "ok"|"running"|"error", "receipt": {...}, "error": null|{"code", "message"}}`.

Ops for agent tools (tool name `os_<verb>`, op `os.<verb>`):
 run_command copy move trash create_folder archive set_permissions set_setting
Ops for the harness, setup and checker (never agent tools):
 locate snapshot probe setup open_terminal command_status

The terminal. Commands are delivered in this order of preference:
 1. tmux: a terminal opened by `os.open_terminal` runs `tmux -L cuw` (status line off, so it looks
 like a plain shell); `tmux send-keys` types into it whether or not its window is in front.
 2. X11 keys: xdotool brings the terminal window to the front, types the line and presses Enter (used
 when the terminal was not opened through tmux, as on the VM). The terminal stays in front, as it would
 for a person, so the output is on screen for the agent to read; `restore_focus` (setup and tests
 only) gives the front back to the window that had it.
A bash hook (installed by `os.setup` into ~/.bashrc) writes one status line per prompt to
~/.cache/cuw/term/<tty>.status: "<prompt count> <exit status> <shell pid> <epoch>". The op reads the
count before typing and waits for it to grow; the new line holds the command's exit status.

Python >= 3.8, standard library only. pyatspi (python3-pyatspi, present in the OSWorld VM) is used
by `locate` when importable; tmux, xdotool, wmctrl, gsettings and gio are used when present.
"""
import fnmatch
import glob
import json
import os
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import zipfile
from urllib.parse import quote, unquote

VERSION = "os_desktop-0.4"
APP = "os"

HOME = os.environ.get("CUW_HOME") or os.environ.get("HOME") or pwd.getpwuid(os.getuid()).pw_dir
CUW_DIR = os.path.join(HOME, ".config", "cuw")
TERM_STATUS_DIR = os.path.join(HOME, ".cache", "cuw", "term")
HOOK_PATH = os.path.join(CUW_DIR, "bash_hook.sh")
TMUX_CONF = os.path.join(CUW_DIR, "tmux.conf")
TMUX_SOCKET = "cuw"
TMUX_SESSION = "main"
TRASH_DIR = os.path.join(HOME, ".local", "share", "Trash")
DEFAULT_WAIT_S = float(os.environ.get("CUW_OS_WAIT_S", "3"))   # a terminal op's own wait (holds the VM lock)
RUN_WAIT_S = DEFAULT_WAIT_S
POLL_WAIT_S = 0.0            # command_status answers at once unless asked to wait
GIVE_UP_S = float(os.environ.get("CUW_OS_GIVE_UP_S", "60"))  # then the poll ends: "still running"
MAX_WAIT_S = 25.0            # OSWorld's /run_python kills a request after 30 s
MAX_COMMAND_CHARS = 2000
MAX_GLOB_MATCHES = 5000
MAX_SNAPSHOT_ENTRIES = 3000
SNAPSHOT_HASH_MAX_BYTES = 2 * 1024 * 1024
TERMINAL_PARENTS = ("gnome-terminal-", "gnome-terminal-server", "xterm", "x-terminal-emul", "kgx",
                    "tilix", "konsole", "xfce4-terminal", "mate-terminal")
# settings the snapshot reads by default (the OSWorld os tasks plus common desktop ones)
WATCHED_GSETTINGS = [
    ("org.gnome.desktop.interface", "text-scaling-factor"),
    ("org.gnome.desktop.interface", "color-scheme"),
    ("org.gnome.desktop.interface", "gtk-theme"),
    ("org.gnome.desktop.interface", "clock-format"),
    ("org.gnome.desktop.a11y.applications", "screen-magnifier-enabled"),
    ("org.gnome.desktop.a11y.magnifier", "mag-factor"),
    ("org.gnome.desktop.screensaver", "lock-enabled"),
    ("org.gnome.desktop.screensaver", "lock-delay"),
    ("org.gnome.desktop.session", "idle-delay"),
    ("org.gnome.settings-daemon.plugins.power", "idle-dim"),
    ("org.gnome.desktop.notifications", "show-banners"),
    ("org.gnome.shell", "favorite-apps"),
    ("org.gnome.desktop.background", "picture-uri"),
    ("org.gnome.desktop.background", "picture-uri-dark"),
    ("org.gnome.desktop.background", "picture-options"),
    ("org.gnome.nautilus.preferences", "default-folder-viewer"),
    ("org.gnome.nautilus.preferences", "show-hidden-files"),
    ("org.gtk.Settings.FileChooser", "show-hidden"),
]
PROTECTED = {"/", "/home", "/tmp", "/usr", "/etc", "/var", "/bin", "/sbin", "/lib", "/lib64", "/opt",
             "/boot", "/root", "/proc", "/sys", "/dev", "/run", "/srv", "/mnt", "/media", "/snap"}


def configure(home):
    """Point the module at another home folder (tests use a temporary one)."""
    global HOME, CUW_DIR, TERM_STATUS_DIR, HOOK_PATH, TMUX_CONF, TRASH_DIR, D0_LOG
    HOME = os.path.normpath(home)
    CUW_DIR = os.path.join(HOME, ".config", "cuw")
    TERM_STATUS_DIR = os.path.join(HOME, ".cache", "cuw", "term")
    HOOK_PATH = os.path.join(CUW_DIR, "bash_hook.sh")
    TMUX_CONF = os.path.join(CUW_DIR, "tmux.conf")
    TRASH_DIR = os.path.join(HOME, ".local", "share", "Trash")
    D0_LOG = os.path.join(HOME, ".cache", "cuw", "d0.log")


# our finer reasons -> core.ERROR_CODES; the message says which it was
CORE_CODES = {"exists": "app_error", "permission_denied": "app_error", "failed": "app_error",
              "not_visible": "not_found"}


class AppOpError(Exception):
    """A failed op. `reason` is ours (bad_argument, not_found, exists, busy, unavailable, permission_denied,
 failed, timeout, not_visible); `code` is the dispatcher's code for it (core.ERROR_CODES); `effect` says
 what the failure left behind (none, or unknown when it stopped midway)."""

    def __init__(self, code, message, effect=None, **extra):
        Exception.__init__(self, message)
        self.reason = code
        self.code = CORE_CODES.get(code, code)
        self.message = message
        self.effect = effect or ("unknown" if code == "permission_denied" else "none")
        self.extra = extra


# --------------------------------------------------------------------------- environment
def desktop_env(extra=None):
    """Environment for desktop tools: DISPLAY, the user's runtime dir and session bus."""
    env = dict(os.environ)
    env["HOME"] = HOME
    env.setdefault("DISPLAY", os.environ.get("CUW_DISPLAY", ":0"))
    rt = "/run/user/%d" % os.getuid()
    if not env.get("XDG_RUNTIME_DIR") and os.path.isdir(rt):
        env["XDG_RUNTIME_DIR"] = rt
    if not env.get("DBUS_SESSION_BUS_ADDRESS") and os.path.exists(os.path.join(rt, "bus")):
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=%s/bus" % rt
    if extra:
        env.update(extra)
    return env


def which(name):
    return shutil.which(name, path=os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"))


# The time by which the op being served must be done: core's op budget (Context.budget_s), set by the wrapper
# register_with_core puts around every op, or None outside core (tests, the stand-alone runner).
_DEADLINE = [None]
BUDGET_MARGIN_S = 2.0        # kept free at the end of the budget for the reply


def budget_left(default=None):
    """Seconds the current op may still use of core's budget, or `default` (MAX_WAIT_S) outside core."""
    d = _DEADLINE[0]
    if d is None:
        return MAX_WAIT_S if default is None else default
    return max(0.0, d - time.time())


def capped_wait(wait_s):
    """A wait that ends BUDGET_MARGIN_S before the op's budget does (unchanged outside core)."""
    if _DEADLINE[0] is None:
        return max(0.0, float(wait_s))
    return max(0.0, min(float(wait_s), budget_left() - BUDGET_MARGIN_S))


TYPE_DELAY_MS = 6            # xdotool type --delay
TYPE_OVERHEAD_MS = 3         # per character on top of the delay (key down and up); a 2000-character line fits


def typing_fits(text, extra_s=1.5):
    """Raises busy (nothing typed) when typing `text` with xdotool would not end inside the op's budget, as when
 the op waited long for the lock: a half-typed line is worse than none."""
    if _DEADLINE[0] is None:
        return
    need = extra_s + len(text or "") * (TYPE_DELAY_MS + TYPE_OVERHEAD_MS) / 1000.0
    if budget_left() - BUDGET_MARGIN_S < need:
        raise AppOpError("busy", "the desktop was busy too long before this call could start; nothing was "
                                 "typed, so try again")


def sh(argv, timeout=10.0, check=False, input_text=None, env=None):
    """Run a program; returns (returncode, stdout, stderr). Never raises on a non-zero exit
 unless check=True. The timeout never runs past the op's budget (the program is killed at it)."""
    if _DEADLINE[0] is not None:
        timeout = max(0.5, min(float(timeout), budget_left() - 1.0))
    try:
        p = subprocess.run(argv, input=input_text, capture_output=True, text=True,
                           timeout=timeout, env=env or desktop_env())
    except FileNotFoundError:
        if check:
            raise AppOpError("unavailable", "%s is not installed" % argv[0])
        return 127, "", "%s: not found" % argv[0]
    except subprocess.TimeoutExpired:
        if check:
            raise AppOpError("timeout", "%s did not finish in %.0f s" % (argv[0], timeout))
        return 124, "", "timeout"
    if check and p.returncode != 0:  # the program's own words go to the records only
        raise AppOpError("failed", "%s failed" % os.path.basename(argv[0]),
                         detail={"exit": p.returncode, "output": (p.stderr or p.stdout).strip()[:300]})
    return p.returncode, p.stdout, p.stderr


# --------------------------------------------------------------------------- arguments
def _str_arg(a, name, required=True, allow_empty=False):
    v = a.get(name)
    if v is None:
        if required:
            raise AppOpError("bad_argument", "missing argument %r" % name)
        return None
    if not isinstance(v, str):
        raise AppOpError("bad_argument", "%r must be a string" % name)
    if not allow_empty and not v.strip():
        raise AppOpError("bad_argument", "%r is empty" % name)
    return v


def _bool_arg(a, name, default=False):
    v = a.get(name, default)
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.lower() in ("true", "false"):
        return v.lower() == "true"
    if v is None:
        return default
    raise AppOpError("bad_argument", "%r must be true or false" % name)


def _list_arg(a, name):
    v = a.get(name)
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not v or not all(isinstance(x, str) and x.strip() for x in v):
        raise AppOpError("bad_argument", "%r must be a non-empty list of paths" % name)
    return v


def resolve_path(p, base=None):
    """'~/x' and 'x' (relative to base, else the home folder) and '/abs/x' -> a normalised absolute path. The os
 tools give no base, as their text promises; vscode's file tools pass the folder open in VS Code."""
    if not isinstance(p, str) or not p.strip():
        raise AppOpError("bad_argument", "empty path")
    p = p.strip()
    if p.startswith("file://"):
        p = unquote(p[len("file://"):])
    if p == "~" or p.startswith("~/"):
        p = HOME + p[1:]
    if not os.path.isabs(p):
        p = os.path.join(base or HOME, p)
    return os.path.normpath(p)


def has_glob(p):
    return any(ch in p for ch in "*?[")


def expand_sources(patterns):
    """Paths or glob patterns ('**' matches folders at any depth) -> sorted existing paths."""
    out = []
    for pat in patterns:
        path = resolve_path(pat)
        if has_glob(path):
            hits = sorted(glob.glob(path, recursive=True))
            if not hits:
                raise AppOpError("not_found", "nothing matches %s" % pat)
            out.extend(hits)
        else:
            if not os.path.lexists(path):
                raise AppOpError("not_found", "%s does not exist" % pat)
            out.append(path)
        if len(out) > MAX_GLOB_MATCHES:
            raise AppOpError("bad_argument", "more than %d matches" % MAX_GLOB_MATCHES)
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def guard_destructive(path):
    if path in PROTECTED or path == HOME or path == os.path.dirname(HOME) or path.count("/") < 2:
        raise AppOpError("permission_denied", "refusing to change %s itself" % path)


def _plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _items(n, patterns, word="item"):
    """How a receipt names what it acted on: a count only when the agent named every item itself (no pattern),
 so the count tells it nothing new; with a pattern, no count, since how many files match is for the screen to
 show. The count is in the records (_detail) either way."""
    if any(has_glob(p) for p in patterns):
        return "the matching %ss" % word
    return _plural(n, word)


def _short(path):
    return "~" + path[len(HOME):] if path == HOME or path.startswith(HOME + "/") else path


# --------------------------------------------------------------------------- copy and move
def _plan_targets(sources, destination, dest_is_folder_hint):
    dest = resolve_path(destination)
    into_folder = len(sources) > 1 or os.path.isdir(dest) or dest_is_folder_hint
    if into_folder:
        if os.path.exists(dest) and not os.path.isdir(dest):
            raise AppOpError("exists", "%s is a file, not a folder" % destination)
        pairs = [(s, os.path.join(dest, os.path.basename(s.rstrip("/")))) for s in sources]
    else:
        pairs = [(sources[0], dest)]
    names = {}
    for s, t in pairs:
        if t in names:
            raise AppOpError("exists", "two sources have the same name %s" % os.path.basename(t))
        names[t] = s
        if os.path.abspath(t) == os.path.abspath(s):
            raise AppOpError("bad_argument", "%s is already there" % _short(s))
        if os.path.isdir(s) and (t + "/").startswith(s.rstrip("/") + "/"):
            raise AppOpError("bad_argument", "cannot put the folder %s inside itself" % _short(s))
    return dest, into_folder, pairs


def op_copy(a):
    a["sources"] = _list_arg(a, "sources")
    sources = expand_sources(a["sources"])
    destination = _str_arg(a, "destination")
    overwrite = _bool_arg(a, "overwrite", False)
    dest, into_folder, pairs = _plan_targets(sources, destination, destination.rstrip().endswith("/"))
    for s, t in pairs:
        if os.path.lexists(t) and not overwrite:
            raise AppOpError("exists", "%s already exists" % _short(t))
    if into_folder:
        os.makedirs(dest, exist_ok=True)
    for s, t in pairs:
        os.makedirs(os.path.dirname(t), exist_ok=True)
        try:
            if os.path.isdir(s) and not os.path.islink(s):
                shutil.copytree(s, t, symlinks=True, dirs_exist_ok=overwrite)
            else:
                if os.path.isdir(t) and not os.path.islink(t):
                    raise AppOpError("exists", "%s is a folder" % _short(t))
                shutil.copy2(s, t, follow_symlinks=False)
        except PermissionError as e:
            raise AppOpError("permission_denied", str(e))
    where = _short(dest)
    return {"summary": "Copied %s %s %s." % (_items(len(pairs), a["sources"]), "into" if into_folder else "to",
                                             where),
            "destination": where, "_detail": {"count": len(pairs)}}


def op_move(a):
    a["sources"] = _list_arg(a, "sources")
    sources = expand_sources(a["sources"])
    destination = _str_arg(a, "destination")
    overwrite = _bool_arg(a, "overwrite", False)
    for s in sources:
        guard_destructive(s)
    dest, into_folder, pairs = _plan_targets(sources, destination, destination.rstrip().endswith("/"))
    for s, t in pairs:
        if os.path.lexists(t) and not overwrite:
            raise AppOpError("exists", "%s already exists" % _short(t))
    if into_folder:
        os.makedirs(dest, exist_ok=True)
    renamed = (not into_folder and len(pairs) == 1
               and os.path.dirname(pairs[0][0]) == os.path.dirname(pairs[0][1]))
    for s, t in pairs:
        os.makedirs(os.path.dirname(t), exist_ok=True)
        try:
            if os.path.lexists(t) and overwrite:
                if os.path.isdir(t) and not os.path.islink(t):
                    shutil.rmtree(t)
                else:
                    os.unlink(t)
            shutil.move(s, t)
        except PermissionError as e:
            raise AppOpError("permission_denied", str(e))
    if renamed:
        summary = "Renamed %s to %s." % (os.path.basename(pairs[0][0]), os.path.basename(pairs[0][1]))
    else:
        summary = "Moved %s %s %s." % (_items(len(pairs), a["sources"]), "into" if into_folder else "to",
                                       _short(dest))
    return {"summary": summary, "destination": _short(dest), "_detail": {"count": len(pairs)}}


def op_create_folder(a):
    path = resolve_path(_str_arg(a, "path"))
    if os.path.isdir(path):
        return {"summary": "The folder %s already existed." % _short(path), "created": False}
    if os.path.lexists(path):
        raise AppOpError("exists", "%s is a file" % _short(path))
    try:
        os.makedirs(path)
    except PermissionError as e:
        raise AppOpError("permission_denied", str(e))
    return {"summary": "Created the folder %s." % _short(path), "created": True}


# --------------------------------------------------------------------------- trash (freedesktop spec)
def _trash_dirs():
    files, info = os.path.join(TRASH_DIR, "files"), os.path.join(TRASH_DIR, "info")
    os.makedirs(files, exist_ok=True)
    os.makedirs(info, exist_ok=True)
    return files, info


def _same_device(a, b):
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def trash_path(path):
    """Move one path to the home trash with a .trashinfo record; returns the trash name."""
    files, info = _trash_dirs()
    base = os.path.basename(path.rstrip("/")) or "item"
    stem, ext = os.path.splitext(base)
    if base.startswith(".") and not ext:
        stem, ext = base, ""
    n = 1
    while True:
        name = base if n == 1 else "%s.%d%s" % (stem, n, ext)
        info_path = os.path.join(info, name + ".trashinfo")
        try:
            fd = os.open(info_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            break
        except FileExistsError:
            n += 1
            if n > 10000:
                raise AppOpError("failed", "trash name collision for %s" % base)
    with os.fdopen(fd, "w") as f:
        f.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n"
                % (quote(path, safe="/"), time.strftime("%Y-%m-%dT%H:%M:%S")))
    target = os.path.join(files, name)
    try:
        if _same_device(os.path.dirname(path), files):
            os.rename(path, target)
        else:
            shutil.move(path, target)
    except Exception:
        os.unlink(info_path)
        raise
    return name


def trash_entries():
    """Every item in the home trash: [{name, original_path, deleted}] newest first."""
    files, info = _trash_dirs()
    out = []
    for fn in os.listdir(info):
        if not fn.endswith(".trashinfo"):
            continue
        name = fn[:-len(".trashinfo")]
        orig, deleted = None, ""
        try:
            with open(os.path.join(info, fn), encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("Path="):
                        orig = unquote(line[5:].strip())
                    elif line.startswith("DeletionDate="):
                        deleted = line[13:].strip()
        except OSError:
            continue
        if orig is None or not os.path.lexists(os.path.join(files, name)):
            continue
        if not os.path.isabs(orig):
            orig = os.path.join(os.path.dirname(TRASH_DIR), orig)
        out.append({"name": name, "original_path": orig, "deleted": deleted})
    out.sort(key=lambda e: (e["deleted"], e["name"]), reverse=True)
    return out


def _match_trash(entries, want):
    w = want.strip()
    if w.startswith("~") or w.startswith("/"):
        p = resolve_path(w)
        hits = [e for e in entries if e["original_path"] == p]
    else:
        hits = [e for e in entries if e["name"] == w or os.path.basename(e["original_path"]) == w]
        if not hits and has_glob(w):
            hits = [e for e in entries if fnmatch.fnmatch(os.path.basename(e["original_path"]), w)]
            return hits
    return hits[:1]  # the most recently deleted one


def op_trash(a):
    action = _str_arg(a, "action")
    files, info = _trash_dirs()
    if action == "empty_trash":
        n = 0
        for fn in os.listdir(files):
            p = os.path.join(files, fn)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.unlink(p)
            n += 1
        for fn in os.listdir(info):
            os.unlink(os.path.join(info, fn))
        ds = os.path.join(TRASH_DIR, "directorysizes")
        if os.path.exists(ds):
            os.unlink(ds)
        return {"summary": "Emptied the trash.", "_detail": {"count": n}}
    paths = _list_arg(a, "paths")
    if action == "move_to_trash":
        srcs = expand_sources(paths)
        for s in srcs:
            guard_destructive(s)
        for s in srcs:
            try:
                trash_path(s)
            except PermissionError as e:
                raise AppOpError("permission_denied", str(e))
        return {"summary": "Moved %s to the trash." % _items(len(srcs), paths), "_detail": {"count": len(srcs)}}
    if action == "restore":
        entries = trash_entries()
        picked = []
        for w in paths:
            hits = _match_trash(entries, w)
            if not hits:
                raise AppOpError("not_found", "%s is not in the trash" % w)
            picked.extend(h for h in hits if h not in picked)
        for e in picked:
            if os.path.lexists(e["original_path"]):
                raise AppOpError("exists", "%s already exists" % _short(e["original_path"]))
        for e in picked:
            os.makedirs(os.path.dirname(e["original_path"]), exist_ok=True)
            shutil.move(os.path.join(files, e["name"]), e["original_path"])
            os.unlink(os.path.join(info, e["name"] + ".trashinfo"))
        # where they went back to is for the Files window to show, not the receipt
        where = sorted({_short(os.path.dirname(e["original_path"])) for e in picked})
        return {"summary": "Restored %s from the trash." % _items(len(picked), paths),
                "_detail": {"count": len(picked), "to": where}}
    if action == "delete_permanently":
        srcs = expand_sources(paths)
        for s in srcs:
            guard_destructive(s)
        for s in srcs:
            try:
                if os.path.isdir(s) and not os.path.islink(s):
                    shutil.rmtree(s)
                else:
                    os.unlink(s)
            except PermissionError as e:
                raise AppOpError("permission_denied", str(e))
        return {"summary": "Deleted %s permanently." % _items(len(srcs), paths), "_detail": {"count": len(srcs)}}
    raise AppOpError("bad_argument", "action must be move_to_trash, restore, delete_permanently or empty_trash")


# --------------------------------------------------------------------------- archives
ARCHIVE_KINDS = [(".tar.gz", "w:gz"), (".tgz", "w:gz"), (".tar.bz2", "w:bz2"), (".tar.xz", "w:xz"),
                 (".tar", "w"), (".zip", "zip")]


def archive_kind(path):
    low = path.lower()
    for ext, mode in ARCHIVE_KINDS:
        if low.endswith(ext):
            return mode
    return None


def _safe_member(dest, name):
    target = os.path.normpath(os.path.join(dest, name))
    if not (target + "/").startswith(dest.rstrip("/") + "/") and target != dest:
        raise AppOpError("bad_argument", "the archive holds an unsafe path %s" % name)
    return target


def op_archive(a):
    action = _str_arg(a, "action")
    archive = resolve_path(_str_arg(a, "archive"))
    kind = archive_kind(archive)
    if kind is None:
        raise AppOpError("bad_argument", "archive must end in .zip, .tar, .tar.gz, .tgz, .tar.bz2 or .tar.xz")
    if action == "compress":
        patterns = _list_arg(a, "paths")
        srcs = expand_sources(patterns)
        if os.path.lexists(archive) and not _bool_arg(a, "overwrite", False):
            raise AppOpError("exists", "%s already exists" % _short(archive))
        for s in srcs:
            if os.path.abspath(s) == archive:
                raise AppOpError("bad_argument", "the archive cannot contain itself")
        os.makedirs(os.path.dirname(archive), exist_ok=True)
        import tempfile
        fd, tmp = tempfile.mkstemp(prefix="cuw_archive_", suffix=".part")
        os.close(fd)
        try:
            if kind == "zip":
                with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                    for s in srcs:
                        base = os.path.dirname(s.rstrip("/"))
                        if os.path.isdir(s) and not os.path.islink(s):
                            z.write(s, os.path.relpath(s, base))
                            for root, dirs, fns in os.walk(s):
                                dirs.sort()
                                for d in dirs:
                                    p = os.path.join(root, d)
                                    z.write(p, os.path.relpath(p, base))
                                for fn in sorted(fns):
                                    p = os.path.join(root, fn)
                                    if os.path.abspath(p) != archive:
                                        z.write(p, os.path.relpath(p, base))
                        else:
                            z.write(s, os.path.basename(s))
            else:
                with tarfile.open(tmp, kind) as t:
                    for s in srcs:
                        skip = os.path.relpath(archive, os.path.dirname(s.rstrip("/")))
                        t.add(s, arcname=os.path.basename(s.rstrip("/")),
                              filter=lambda ti, skip=skip: None if ti.name == skip else ti)
            shutil.move(tmp, archive)
            um = os.umask(0)
            os.umask(um)
            os.chmod(archive, 0o666 & ~um)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return {"summary": "Compressed %s into %s." % (_items(len(srcs), patterns), _short(archive)),
                "_detail": {"count": len(srcs)}}
    if action == "extract":
        if not os.path.isfile(archive):
            raise AppOpError("not_found", "%s does not exist" % _short(archive))
        dest = resolve_path(a["destination"]) if a.get("destination") else os.path.dirname(archive)
        os.makedirs(dest, exist_ok=True)
        overwrite = _bool_arg(a, "overwrite", False)
        n = 0
        if kind == "zip":
            with zipfile.ZipFile(archive) as z:
                infos = z.infolist()
                for i in infos:
                    t = _safe_member(dest, i.filename)
                    if not overwrite and os.path.exists(t) and not i.is_dir():
                        raise AppOpError("exists", "%s already exists" % _short(t))
                for i in infos:
                    z.extract(i, dest)
                    n += 1
        else:
            with tarfile.open(archive, kind.replace("w", "r")) as t:
                members = t.getmembers()
                for m in members:
                    tp = _safe_member(dest, m.name)
                    if m.issym() or m.islnk():
                        _safe_member(dest, os.path.join(os.path.dirname(m.name), m.linkname))
                    if not overwrite and os.path.exists(tp) and not m.isdir():
                        raise AppOpError("exists", "%s already exists" % _short(tp))
                for m in members:
                    t.extract(m, dest)
                    n += 1
        return {"summary": "Extracted %s into %s." % (_short(archive), _short(dest)), "_detail": {"count": n}}
    raise AppOpError("bad_argument", "action must be compress or extract")


# --------------------------------------------------------------------------- permissions
_SYM_RE = re.compile(r"^([ugoa]*)([-+=])([rwxXst]*)$")
_WHO_BITS = {"u": (stat.S_IRUSR, stat.S_IWUSR, stat.S_IXUSR), "g": (stat.S_IRGRP, stat.S_IWGRP, stat.S_IXGRP),
             "o": (stat.S_IROTH, stat.S_IWOTH, stat.S_IXOTH)}


def parse_mode(mode):
    """'644', '0755', 'u+x', 'go-w', 'a=rX,u+w' -> fn(old_mode, is_dir) -> new_mode (permission bits)."""
    if not isinstance(mode, str) or not mode.strip():
        raise AppOpError("bad_argument", "empty mode")
    m = mode.strip()
    if re.match(r"^[0-7]{3,4}$", m):
        val = int(m, 8)
        return lambda old, is_dir: val
    clauses = []
    for part in m.split(","):
        mm = _SYM_RE.match(part.strip())
        if not mm:
            raise AppOpError("bad_argument", "mode %r is neither octal (644) nor symbolic (u+x)" % mode)
        clauses.append(mm.groups())

    def apply(old, is_dir):
        cur = old & 0o7777
        for who, op, perms in clauses:
            whos = who.replace("a", "ugo") or "ugo"
            bits = 0
            for w in set(whos):
                r, wr, x = _WHO_BITS[w]
                if "r" in perms:
                    bits |= r
                if "w" in perms:
                    bits |= wr
                if "x" in perms or ("X" in perms and (is_dir or cur & 0o111)):
                    bits |= x
                if "s" in perms and w in "ug":
                    bits |= stat.S_ISUID if w == "u" else stat.S_ISGID
            if "t" in perms:
                bits |= stat.S_ISVTX
            if op == "+":
                cur |= bits
            elif op == "-":
                cur &= ~bits
            else:
                mask = 0
                for w in set(whos):
                    for b in _WHO_BITS[w]:
                        mask |= b
                cur = (cur & ~mask) | bits
        return cur
    return apply


def op_set_permissions(a):
    patterns = _list_arg(a, "paths")
    paths = expand_sources(patterns)
    fn = parse_mode(_str_arg(a, "mode"))
    recursive = _bool_arg(a, "recursive", False)
    apply_to = a.get("apply_to") or "all"
    if apply_to not in ("all", "files", "folders"):
        raise AppOpError("bad_argument", "apply_to must be all, files or folders")
    for p in paths:
        guard_destructive(p)
    targets = []
    for p in paths:
        targets.append(p)
        if recursive and os.path.isdir(p) and not os.path.islink(p):
            for root, dirs, fns in os.walk(p):
                targets.extend(os.path.join(root, d) for d in sorted(dirs))
                targets.extend(os.path.join(root, f) for f in sorted(fns))
    n = 0
    for t in targets:
        try:
            st = os.lstat(t)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode):
            continue
        is_dir = stat.S_ISDIR(st.st_mode)
        if (apply_to == "files" and is_dir) or (apply_to == "folders" and not is_dir):
            continue
        new = fn(st.st_mode, is_dir)
        if new != st.st_mode & 0o7777:
            try:
                os.chmod(t, new)
            except PermissionError as e:
                raise AppOpError("permission_denied", str(e))
        n += 1
    named = _short(paths[0]) if len(paths) == 1 and not any(has_glob(p) for p in patterns) \
        else _items(len(paths), patterns)
    # how many items a folder holds is for the screen to show, so a recursive change names no count
    if not recursive:
        on = _items(n, patterns, {"all": "item", "files": "file", "folders": "folder"}[apply_to])
    elif apply_to == "all":
        on = "%s and everything in %s" % (named, "it" if len(paths) == 1 else "them")
    else:
        on = "the %s in %s" % (apply_to, named)
    return {"summary": "Set the permissions %s on %s." % (a["mode"].strip(), on), "_detail": {"count": n}}


# --------------------------------------------------------------------------- gsettings
def _gsettings(args, timeout=8.0):
    if not which("gsettings"):
        raise AppOpError("unavailable", "gsettings is not installed")
    return sh(["gsettings"] + args, timeout=timeout)


def gsettings_get(schema, key):
    rc, out, err = _gsettings(["get", schema, key])
    if rc != 0:
        return None
    return out.strip()


def _gsettings_type(schema, key):
    rc, out, err = _gsettings(["range", schema, key])
    if rc != 0:
        raise AppOpError("not_found", "no setting %s %s" % (schema, key), detail=(err or out).strip()[:200])
    first = out.strip().splitlines()[0] if out.strip() else ""
    return first  # "type s", "type b", "enum", "flags", "range i 0 100"


def _norm_gvariant(text):
    t = text.strip()
    for prefix in ("uint32 ", "int32 ", "uint64 ", "int64 ", "double ", "@as ", "@a{ss} "):
        if t.startswith(prefix):
            t = t[len(prefix):]
    return t.replace('"', "'")


def gvariant_same(got, wanted, kind=""):
    """Does the value gsettings reads back match what was set? gsettings stores an unquoted word as a string
 ('prefer-dark' reads back quoted) and normalises numbers (1 reads back as 1.0)."""
    g, w = _norm_gvariant(got), _norm_gvariant(wanted)
    if g == w:
        return True
    if kind in ("type s", "enum") or (len(g) >= 2 and g[0] == g[-1] == "'"):
        if g.strip("'") == w.strip("'"):
            return True
    try:
        return float(g) == float(w)
    except ValueError:
        return False


# The Settings app's labels for common settings (GNOME 42 on Ubuntu 22.04), so the agent can name a setting the way
# the screen shows it; schema and key stay as the expert form. kind: switch (on or off; "on"
# is the first value), choice (the option as shown), duration (seconds; "Never" is 0; "5 minutes"), number, uri
# (a file path, stored as a file:// URI). Each row names the panel it is on, for the notes and the snapshot.
SETTINGS_LABELS = {
    "large text": {"panel": "Accessibility", "schema": "org.gnome.desktop.interface", "keys": ["text-scaling-factor"],
                   "kind": "switch", "on": "1.25", "off": "1.0"},
    "cursor size": {"panel": "Accessibility", "schema": "org.gnome.desktop.interface", "keys": ["cursor-size"],
                    "kind": "number"},
    "high contrast": {"panel": "Accessibility", "schema": "org.gnome.desktop.a11y.interface", "keys": ["high-contrast"],
                      "kind": "switch"},
    "zoom": {"panel": "Accessibility", "schema": "org.gnome.desktop.a11y.applications",
             "keys": ["screen-magnifier-enabled"], "kind": "switch"},
    "magnification": {"panel": "Accessibility", "schema": "org.gnome.desktop.a11y.magnifier", "keys": ["mag-factor"],
                      "kind": "number"},
    "screen reader": {"panel": "Accessibility", "schema": "org.gnome.desktop.a11y.applications",
                      "keys": ["screen-reader-enabled"], "kind": "switch"},
    "screen keyboard": {"panel": "Accessibility", "schema": "org.gnome.desktop.a11y.applications",
                        "keys": ["screen-keyboard-enabled"], "kind": "switch"},
    "visual alerts": {"panel": "Accessibility", "schema": "org.gnome.desktop.wm.preferences", "keys": ["visual-bell"],
                      "kind": "switch"},
    "style": {"panel": "Appearance", "schema": "org.gnome.desktop.interface", "keys": ["color-scheme"],
              "kind": "choice", "choices": {"light": "'default'", "default": "'default'", "dark": "'prefer-dark'"}},
    "background": {"panel": "Background", "schema": "org.gnome.desktop.background",
                   "keys": ["picture-uri", "picture-uri-dark"], "kind": "uri"},
    "dim screen": {"panel": "Power", "schema": "org.gnome.settings-daemon.plugins.power", "keys": ["idle-dim"],
                   "kind": "switch"},
    "screen blank": {"panel": "Power", "schema": "org.gnome.desktop.session", "keys": ["idle-delay"],
                     "kind": "duration"},
    "show battery percentage": {"panel": "Power", "schema": "org.gnome.desktop.interface",
                                "keys": ["show-battery-percentage"], "kind": "switch"},
    "automatic screen lock": {"panel": "Privacy, Screen", "schema": "org.gnome.desktop.screensaver",
                              "keys": ["lock-enabled"], "kind": "switch"},
    "automatic screen lock delay": {"panel": "Privacy, Screen", "schema": "org.gnome.desktop.screensaver",
                                    "keys": ["lock-delay"], "kind": "duration", "choices": {"screen turns off": "0"}},
    "lock screen notifications": {"panel": "Notifications", "schema": "org.gnome.desktop.notifications",
                                  "keys": ["show-in-lock-screen"], "kind": "switch"},
    "do not disturb": {"panel": "Notifications", "schema": "org.gnome.desktop.notifications", "keys": ["show-banners"],
                       "kind": "switch", "on": "false", "off": "true"},
    "hot corner": {"panel": "Multitasking", "schema": "org.gnome.desktop.interface", "keys": ["enable-hot-corners"],
                   "kind": "switch"},
    "over-amplification": {"panel": "Sound", "schema": "org.gnome.desktop.sound",
                           "keys": ["allow-volume-above-100-percent"], "kind": "switch"},
    "time format": {"panel": "Date & Time", "schema": "org.gnome.desktop.interface", "keys": ["clock-format"],
                    "kind": "choice", "choices": {"24-hour": "'24h'", "24h": "'24h'", "am / pm": "'12h'",
                                                  "am/pm": "'12h'", "12-hour": "'12h'", "12h": "'12h'"}},
    "automatic time zone": {"panel": "Date & Time", "schema": "org.gnome.desktop.datetime",
                            "keys": ["automatic-timezone"], "kind": "switch"},
}
_SWITCH_ON = ("on", "true", "yes", "1", "enabled", "enable")
_SWITCH_OFF = ("off", "false", "no", "0", "disabled", "disable")
_DURATION = re.compile(r"^(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hour|hours)?$")


def _label_key(label):
    return re.sub(r"\s+", " ", label.replace("_", " ").strip().lower())


def label_value(row, value):
    """The gsettings value for a Settings-app label's value, or raises bad_argument."""
    v = value.strip() if isinstance(value, str) else value
    if isinstance(v, bool):
        v = "on" if v else "off"
    v = str(v).strip()
    low = v.lower()
    kind = row["kind"]
    if low in (row.get("choices") or {}):
        return row["choices"][low]
    if kind == "switch":
        if low in _SWITCH_ON:
            return row.get("on", "true")
        if low in _SWITCH_OFF:
            return row.get("off", "false")
        raise AppOpError("bad_argument", "this setting is a switch: say on or off")
    if kind == "choice":
        raise AppOpError("bad_argument", "say one of: %s" % ", ".join(sorted(row["choices"])))
    if kind == "number":
        try:
            float(v)
        except ValueError:
            raise AppOpError("bad_argument", "this setting takes a number")
        return v
    if kind == "duration":
        if low == "never":
            secs = 0
        else:
            m = _DURATION.match(low)
            if not m:
                raise AppOpError("bad_argument", "say a time such as 5 minutes, 30 seconds or Never")
            n, unit = float(m.group(1)), (m.group(2) or "s")
            secs = int(round(n * (3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)))
        return "%d" % secs
    if kind == "uri":
        path = resolve_path(v)
        if not os.path.isfile(path):
            raise AppOpError("not_found", "no file %s" % _short(path))
        return "'file://%s'" % quote(path)
    raise AppOpError("internal", "unknown setting kind %r" % kind)


def _set_one(schema, key, value, kind):
    tries = [value]
    if kind in ("type s", "enum") and not (value.strip().startswith("'") or value.strip().startswith('"')):
        tries.append("'%s'" % value.replace("'", "\\'"))
    last_err = ""
    for v in tries:
        rc, out, err = _gsettings(["set", schema, key, v])
        if rc == 0:
            got = gsettings_get(schema, key)
            if got is not None and kind not in ("flags",) and not gvariant_same(got, v, kind):
                raise AppOpError("failed", "the setting did not keep the value")
            return
        last_err = (err or out).strip()
    # what the value must be, from the setting's type; gsettings' own text goes to the records
    raise AppOpError("bad_argument", "the setting does not take that value; it takes %s" % _value_kind_words(kind),
                     detail=last_err[:300])


def _value_kind_words(kind):
    k = (kind or "").split()
    if k[:2] == ["type", "b"]:
        return "true or false"
    if k[:1] == ["range"] or (k[:1] == ["type"] and len(k) > 1 and k[1] in ("i", "u", "d", "x", "t", "n", "q", "y")):
        return "a number"
    if k[:1] == ["enum"]:
        return "one of its named choices"
    if k[:2] == ["type", "s"]:
        return "text"
    if k[:2] == ["type", "as"]:
        return "a list such as ['a', 'b']"
    return "a value of its own type"


def op_set_setting(a):
    """A desktop setting by its Settings-app label (setting) or by gsettings schema and key."""
    label = _str_arg(a, "setting", required=False)
    reset = _bool_arg(a, "reset", False)
    if label is not None:
        row = SETTINGS_LABELS.get(_label_key(label))
        if row is None:
            raise AppOpError("not_found", "no setting labelled %r here; name it by schema and key instead" % label)
        if a.get("schema") or a.get("key"):
            raise AppOpError("bad_argument", "give either setting, or schema and key, not both")
        schema, keys, name = row["schema"], row["keys"], label.strip()
    else:
        schema = _str_arg(a, "schema").strip()
        keys = [_str_arg(a, "key").strip()]
        name = "%s %s" % (schema, keys[0])
    kinds = [_gsettings_type(schema, k) for k in keys]
    if reset:
        for k in keys:
            rc, out, err = _gsettings(["reset", schema, k])
            if rc != 0:
                raise AppOpError("failed", "could not reset %s" % name, detail=(err or out).strip()[:300])
        return {"summary": "Reset %s to its default." % name}
    value = a.get("value")
    if label is not None:
        if value is None:
            raise AppOpError("bad_argument", "missing argument 'value'")
        value = label_value(row, value)
    else:
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, (int, float)):
            value = repr(value)
        value = _str_arg({"value": value}, "value", allow_empty=True)
    for k, kind in zip(keys, kinds):
        _set_one(schema, k, value, kind)
    if label is not None:
        return {"summary": "Set %s." % name, "_detail": {"schema": schema, "keys": keys}}
    return {"summary": "Set %s." % name}


# --------------------------------------------------------------------------- the terminal
HOOK_SH = r'''# ComputerUseWorld terminal hook: one status line per prompt for the os and vscode backends
if [ -n "$BASH_VERSION" ] && [ -z "$__CUW_HOOK" ]; then
  __CUW_HOOK=1
  __cuw_n=0
  __cuw_tty=$(tty 2>/dev/null)
  case "$__cuw_tty" in /dev/*) __cuw_tty=${__cuw_tty#/dev/}; __cuw_tty=${__cuw_tty//\//_} ;; *) __cuw_tty= ;; esac
  __cuw_prompt() {
    local ec=$?
    __cuw_n=$((__cuw_n+1))
    if [ -n "$__cuw_tty" ]; then
      [ -d "$HOME/.cache/cuw/term" ] || mkdir -p "$HOME/.cache/cuw/term" 2>/dev/null
      printf '%s %s %s %(%s)T\n' "$__cuw_n" "$ec" "$$" -1 > "$HOME/.cache/cuw/term/$__cuw_tty.status" 2>/dev/null
    fi
    return $ec
  }
  case ";${PROMPT_COMMAND};" in
    *";__cuw_prompt;"*) ;;
    *) PROMPT_COMMAND="__cuw_prompt${PROMPT_COMMAND:+;$PROMPT_COMMAND}" ;;
  esac
  # contract D0: GUI-input programs and Python modules are stopped and logged in the terminals people use
  if [ -d "$HOME/.config/cuw/guard/bin" ]; then
    case ":$PATH:" in *":$HOME/.config/cuw/guard/bin:"*) ;; *) PATH="$HOME/.config/cuw/guard/bin:$PATH" ;; esac
    case ":${PYTHONPATH}:" in *":$HOME/.config/cuw/guard/py:"*) ;;
      *) export PYTHONPATH="$HOME/.config/cuw/guard/py${PYTHONPATH:+:$PYTHONPATH}" ;; esac
  fi
fi
'''
# D0 at run time: the line guard reads only what is typed, so a name built at run time
# (x$(echo do)tool) or an import built from parts (__import__('X' + 'lib')) passes it. The hook above puts these
# in front in every interactive shell of the desktop (GNOME Terminal and VS Code's terminal, not the backends,
# which run outside those shells): a stand-in for each GUI-input program, and a Python import guard. Each stops the
# program and adds a line to D0_LOG, which os.snapshot reports (d0_events) for summary.
D0_LOG = os.path.join(HOME, ".cache", "cuw", "d0.log")
GUARD_PROGRAMS = ("xdotool", "ydotool", "xte", "wmctrl", "xvkbd", "xmacroplay", "xmacrorec2", "dotool", "xinput",
                  "autokey", "autokey-run", "autokey-gtk", "xsendkeys")
GUARD_MODULES = ("pyautogui", "pynput", "Xlib", "evdev", "uinput", "pyscreeze", "xdo")
GUARD_SH = """#!/bin/sh
# ComputerUseWorld D0 stand-in: GUI input from the terminal is not allowed (os_desktop.GUARD_SH)
name=$(basename "$0")
mkdir -p "$HOME/.cache/cuw" 2>/dev/null
printf '%s program %s\\n' "$(date +%s)" "$name" >> "$HOME/.cache/cuw/d0.log" 2>/dev/null
echo "not allowed: GUI input: $name sends mouse or keyboard input or moves windows. Use the app tools instead." >&2
exit 126
"""
GUARD_PY = """# ComputerUseWorld D0 import guard for terminal Python (os_desktop.GUARD_PY)
import os as _os
import sys as _sys
import time as _time
_BLOCKED = %r


class _CuwGuiInputGuard(object):
    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top in _BLOCKED:
            try:
                d = _os.path.join(_os.path.expanduser("~"), ".cache", "cuw")
                _os.makedirs(d, exist_ok=True)
                with open(_os.path.join(d, "d0.log"), "a") as f:
                    f.write("%%d module %%s\\n" %% (int(_time.time()), top))
            except OSError:
                pass
            raise ImportError("not allowed: GUI input: %%s sends mouse or keyboard input. Use the app tools "
                              "instead." %% top)
        return None


_sys.meta_path.insert(0, _CuwGuiInputGuard())


def _next_sitecustomize():  # the system's own sitecustomize (Ubuntu's apport hook) still runs
    import importlib.util
    here = _os.path.dirname(_os.path.abspath(__file__))
    for d in _sys.path:
        if d and _os.path.abspath(d) != here:
            f = _os.path.join(d, "sitecustomize.py")
            if _os.path.isfile(f):
                spec = importlib.util.spec_from_file_location("_cuw_next_sitecustomize", f)
                mod = importlib.util.module_from_spec(spec)
                try:
                    spec.loader.exec_module(mod)
                except Exception:  # noqa: BLE001
                    pass
                return


_next_sitecustomize()
""" % (GUARD_MODULES,)


def install_guard():
    """The D0 stand-ins and the import guard under ~/.config/cuw/guard (the hook puts them in front)."""
    bin_dir = os.path.join(CUW_DIR, "guard", "bin")
    py_dir = os.path.join(CUW_DIR, "guard", "py")
    os.makedirs(bin_dir, exist_ok=True)
    os.makedirs(py_dir, exist_ok=True)
    for name in GUARD_PROGRAMS:
        p = os.path.join(bin_dir, name)
        with open(p, "w") as f:
            f.write(GUARD_SH)
        os.chmod(p, 0o755)
    with open(os.path.join(py_dir, "sitecustomize.py"), "w") as f:
        f.write(GUARD_PY)
    return {"programs": len(GUARD_PROGRAMS), "modules": list(GUARD_MODULES)}


def d0_events():
    """The D0 log's lines: [{t, kind: program|module, name}] (the stand-ins and the import guard write them)."""
    out = []
    try:
        with open(D0_LOG, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3 and parts[0].isdigit():
                    out.append({"t": int(parts[0]), "kind": parts[1], "name": parts[2]})
    except OSError:
        pass
    return out
BASHRC_LINE = '[ -f "$HOME/.config/cuw/bash_hook.sh" ] && . "$HOME/.config/cuw/bash_hook.sh"  # cuw terminal hook'
TMUX_CONF_TEXT = """# ComputerUseWorld tmux settings: looks like a plain shell in the terminal window
set -g status off
set -g history-limit 10000
set -g escape-time 0
set -g default-terminal "tmux-256color"
set -g mouse off
set -g prefix None
unbind C-b
set -g remain-on-exit off
"""


def install_hook():
    os.makedirs(CUW_DIR, exist_ok=True)
    install_guard()
    with open(HOOK_PATH, "w") as f:
        f.write(HOOK_SH)
    with open(TMUX_CONF, "w") as f:
        f.write(TMUX_CONF_TEXT)
    bashrc = os.path.join(HOME, ".bashrc")
    text = ""
    if os.path.exists(bashrc):
        with open(bashrc, encoding="utf-8", errors="replace") as f:
            text = f.read()
    added = False
    if BASHRC_LINE not in text:
        with open(bashrc, "a") as f:
            f.write(("\n" if text and not text.endswith("\n") else "") + BASHRC_LINE + "\n")
        added = True
    return added


def tty_key(tty):
    """'/dev/pts/3' -> 'pts_3' (the status file name the hook writes)."""
    t = tty[len("/dev/"):] if tty.startswith("/dev/") else tty
    return t.replace("/", "_")


def read_status(tty):
    """The hook's last line for a tty: {count, exit, pid, epoch} or None."""
    p = os.path.join(TERM_STATUS_DIR, tty_key(tty) + ".status")
    try:
        with open(p) as f:
            parts = f.read().split()
        return {"count": int(parts[0]), "exit": int(parts[1]), "pid": int(parts[2]),
                "epoch": int(parts[3]) if len(parts) > 3 else 0}
    except (OSError, ValueError, IndexError):
        return None


def _proc_stat(pid):
    try:
        with open("/proc/%d/stat" % pid) as f:
            s = f.read()
    except OSError:
        return None
    rp = s.rfind(")")
    comm = s[s.find("(") + 1:rp]
    rest = s[rp + 2:].split()
    # rest[0]=state rest[1]=ppid rest[2]=pgrp rest[3]=session rest[4]=tty_nr rest[5]=tpgid ... rest[19]=starttime
    return {"pid": pid, "comm": comm, "state": rest[0], "ppid": int(rest[1]), "pgrp": int(rest[2]),
            "tty_nr": int(rest[4]), "tpgid": int(rest[5]), "start": int(rest[19])}


def _proc_tty(pid):
    try:
        t = os.readlink("/proc/%d/fd/0" % pid)
        return t if t.startswith("/dev/pts/") or t.startswith("/dev/tty") else None
    except OSError:
        return None


def list_shells():
    """Interactive bash shells of this user with the program that hosts them:
 [{pid, tty, host: tmux|terminal|vscode|other, host_comm, start}] newest first."""
    me = os.getuid()
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        pid = int(d)
        try:
            if os.stat("/proc/%d" % pid).st_uid != me:
                continue
        except OSError:
            continue
        st = _proc_stat(pid)
        if not st or st["comm"] not in ("bash", "zsh", "sh", "dash", "fish"):
            continue
        tty = _proc_tty(pid)
        if not tty:
            continue
        parent = _proc_stat(st["ppid"]) or {"comm": ""}
        pc = parent["comm"]
        if pc.startswith("tmux"):
            host = "tmux"
        elif pc.startswith(TERMINAL_PARENTS):
            host = "terminal"
        elif pc in ("code", "electron", "node") or "pty" in pc.lower():
            host = "vscode"
        else:
            host = "other"
        out.append({"pid": pid, "tty": tty, "host": host, "host_comm": pc, "start": st["start"]})
    out.sort(key=lambda s: s["start"], reverse=True)
    return out


def shell_busy(pid):
    """True when a program runs in the foreground of this shell's terminal."""
    st = _proc_stat(pid)
    if not st:
        return False
    return st["tpgid"] > 0 and st["tpgid"] != st["pgrp"]


def _tmux(args, timeout=5.0):
    if not which("tmux"):
        return 127, "", "tmux not installed"
    return sh(["tmux", "-L", TMUX_SOCKET] + args, timeout=timeout)


def tmux_panes():
    rc, out, err = _tmux(["list-panes", "-a", "-F",
                          "#{pane_id}\t#{pane_tty}\t#{pane_pid}\t#{window_active}\t#{session_attached}\t#{pane_active}"])
    if rc != 0:
        return []
    panes = []
    for line in out.splitlines():
        f = line.split("\t")
        if len(f) >= 6:
            panes.append({"pane": f[0], "tty": f[1], "pid": int(f[2]), "window_active": f[3] == "1",
                          "attached": f[4] not in ("0", ""), "active": f[5] == "1"})
    return panes


def x11_windows():
    """[{id, desktop, pid, x, y, w, h, wm_class, title}] from wmctrl -lpGx."""
    if not which("wmctrl"):
        return []
    rc, out, err = sh(["wmctrl", "-lpGx"], timeout=5)
    wins = []
    for line in out.splitlines():
        f = line.split(None, 8)
        if len(f) < 8:
            continue
        try:
            wins.append({"id": f[0], "desktop": int(f[1]), "pid": int(f[2]), "x": int(f[3]), "y": int(f[4]),
                         "w": int(f[5]), "h": int(f[6]), "wm_class": f[7],
                         "title": f[8].split(None, 1)[1] if len(f) > 8 and " " in f[8] else ""})
        except ValueError:
            continue
    return wins


_CARD4 = re.compile(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)")


def window_rect(win_id, viewable_only=False):
    """The window as it looks on screen, [x, y, width, height]. wmctrl -G is wrong under GNOME Shell (it
 doubles the frame offset: measured on cuw, GNOME Terminal at 234,33 reported as 468,66), so this
 reads xwininfo's absolute position, then takes off GTK's invisible shadow (_GTK_FRAME_EXTENTS, a
 client-side decorated window such as GNOME Terminal) or adds the window manager's title bar and border
 (_NET_FRAME_EXTENTS, such as VS Code's native title bar). Extents are left, right, top, bottom."""
    env = desktop_env()
    wid = str(win_id)
    rc, out, err = sh(["xwininfo", "-id", wid], timeout=5, env=env)
    if rc != 0:
        return None
    vals = {}
    for key, name in (("x", "Absolute upper-left X"), ("y", "Absolute upper-left Y"), ("w", "Width"),
                      ("h", "Height")):
        m = re.search(r"^\s*%s:\s*(-?\d+)" % re.escape(name), out, re.M)
        if not m:
            return None
        vals[key] = int(m.group(1))
    if viewable_only and "IsViewable" not in out:  # minimized, or on another workspace
        return None
    x, y, w, hh = vals["x"], vals["y"], vals["w"], vals["h"]
    rc, out, err = sh(["xprop", "-id", wid, "_GTK_FRAME_EXTENTS", "_NET_FRAME_EXTENTS"], timeout=5, env=env)
    gtk = net = None
    for line in out.splitlines():
        m = _CARD4.search(line)
        if m and line.startswith("_GTK_FRAME_EXTENTS"):
            gtk = [int(v) for v in m.groups()]
        elif m and line.startswith("_NET_FRAME_EXTENTS"):
            net = [int(v) for v in m.groups()]
    if gtk:
        l, r, t, b = gtk
        return [x + l, y + t, w - l - r, hh - t - b]
    if net:
        l, r, t, b = net
        return [x - l, y - t, w + l + r, hh + t + b]
    return [x, y, w, hh]


def stacking_order():
    """Window ids, bottom to top, as the window manager stacks them (_NET_CLIENT_LIST_STACKING)."""
    rc, out, err = sh(["xprop", "-root", "_NET_CLIENT_LIST_STACKING"], timeout=5, env=desktop_env())
    return [int(i, 16) for i in re.findall(r"0x[0-9a-fA-F]+", out or "")]


def top_window_at(x, y):
    """The x11_windows entry of the topmost viewable window under the screen point, or None."""
    wins = {}
    for w in x11_windows():
        try:
            wins[int(w["id"], 16)] = w
        except ValueError:
            continue
    for wid in reversed(stacking_order()):
        w = wins.get(wid)
        if w is None:
            continue
        r = window_rect(w["id"], viewable_only=True)
        if r and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]:
            return w
    return None


def cover_check(reply, owner_pids=(), owner_wid=None, owner_class=None):
    """A located target that another window covers is not visible: the user could not point at it. The owner is
 the window (or the app's process, or the app's WM_CLASS) the target belongs to; the check is at the aim point.
 Best effort: when the window list cannot be read, the reply is returned unchanged."""
    if not reply.get("visible") or not reply.get("aim"):
        return reply
    try:
        top = top_window_at(*reply["aim"])
    except Exception:  # noqa: BLE001 - no X tools: leave the reply as it is
        return reply
    if top is None:
        return reply
    mine = ((owner_wid is not None and int(str(top["id"]), 16) == int(str(owner_wid), 16))
            or (top["pid"] in set(owner_pids or ()))
            or (owner_class and owner_class.lower() in top["wm_class"].lower()))
    if mine:
        return reply
    out = dict(reply)
    out.update({"visible": False, "reason": "covered", "covered_by": top["title"],
                "summary": "not_visible: %s is covered by the window %r." % (reply.get("label", "the target"),
                                                                          top["title"])})
    return out


def atspi_pid(node):
    """The process id of the app an accessible belongs to, or None."""
    try:
        return int(node.getApplication().get_process_id())
    except Exception:  # noqa: BLE001
        return None


def terminal_windows():
    return [w for w in x11_windows() if re.search(r"gnome-terminal|xterm|Terminal", w["wm_class"], re.I)]


def find_desktop_terminal():
    """The terminal the os tools type into: {kind: tmux|x11, tty, pid, pane?, window?} or None."""
    for p in tmux_panes():
        if p["attached"] and p["active"] and p["window_active"]:
            return {"kind": "tmux", "tty": p["tty"], "pid": p["pid"], "pane": p["pane"]}
    shells = [s for s in list_shells() if s["host"] == "terminal"]
    if shells:
        return {"kind": "x11", "tty": shells[0]["tty"], "pid": shells[0]["pid"], "window": front_terminal_window(),
                "shells": shells}
    return None


def front_terminal_window():
    """The terminal window highest in the stacking order (the one in front of the others, as the user sees them),
 or the newest one when the order cannot be read; None when there is none."""
    wins = terminal_windows()
    if not wins:
        return None
    by_id = {}
    for w in wins:
        try:
            by_id[int(w["id"], 16)] = w
        except ValueError:
            continue
    try:
        order = stacking_order()
    except Exception:  # noqa: BLE001
        order = []
    for wid in reversed(order):
        if wid in by_id:
            return by_id[wid]["id"]
    return wins[-1]["id"]


def terminal_baseline(shells):
    """{tty: (shell pid, its hook status, busy)} of every terminal shell, read before a line is typed."""
    return {s["tty"]: (s["pid"], read_status(s["tty"]), shell_busy(s["pid"])) for s in shells}


def which_terminal_got_it(before, guess_tty, settle_s=1.2):
    """GNOME Terminal's windows all belong to one server process, so a window cannot be tied to its shell in
 advance. With several terminals open, the shell that received the typed line is the one whose prompt count
 grew (the command ended) or that turned busy (it is running). Returns that tty, or guess_tty when neither is
 seen within settle_s (a line typed into a program already running, or no status hook)."""
    deadline = time.time() + settle_s
    while True:
        for tty, (pid, st0, busy0) in before.items():
            st = read_status(tty)
            if st and (st0 is None or st["count"] > st0["count"]):
                return tty
            if not busy0 and shell_busy(pid):
                return tty
        if time.time() >= deadline:
            return guess_tty
        time.sleep(0.05)


def op_open_terminal(a):
    """Open a terminal window (GNOME Terminal running tmux, else GNOME Terminal, else xterm)."""
    folder = resolve_path(a.get("folder") or HOME)
    if not os.path.isdir(folder):
        raise AppOpError("not_found", "%s is not a folder" % _short(folder))
    if not os.path.exists(HOOK_PATH):
        install_hook()
    before = {p["pane"] for p in tmux_panes()}
    env = desktop_env()
    use_tmux = which("tmux") is not None and a.get("tmux", True)
    inner = (["tmux", "-L", TMUX_SOCKET, "-f", TMUX_CONF, "new-session", "-A", "-s", TMUX_SESSION, "-c", folder]
             if use_tmux else [])
    if which("gnome-terminal"):
        argv = ["gnome-terminal", "--working-directory=%s" % folder]
        if inner:
            argv += ["--"] + inner
    elif which("xterm"):
        argv = ["xterm", "-fa", "Monospace", "-fs", "12"] + (["-e"] + inner if inner else [])
    else:
        raise AppOpError("unavailable", "no terminal program is installed")
    subprocess.Popen(argv, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.time() + float(a.get("wait_s", 8))
    term = None
    while time.time() < deadline:
        time.sleep(0.2)
        term = find_desktop_terminal()
        if term and (term["kind"] != "tmux" or term.get("pane") not in before or not before):
            st = read_status(term["tty"])
            if st is not None or time.time() > deadline - 4:
                break
    if not term:
        raise AppOpError("timeout", "the terminal window did not appear")
    return {"summary": "Opened a terminal in %s." % _short(folder), "_detail": {"kind": term["kind"], "tty": term["tty"]}}


# Fixes for apps that miss the focus event when xdotool or wmctrl activates their window, keyed by a part of the
# WM_CLASS (vscode.py registers "code.Code"): fn(win_id) -> dict. See vscode.ensure_focused.
FOCUS_FIXERS = {}


def fix_focus(win_id):
    """After a window was activated: run its app's focus fixer, if it has one. Never raises."""
    try:
        wid = int(str(win_id), 0)
        win = next((w for w in x11_windows() if int(w["id"], 16) == wid), None)
        if not win:
            return None
        for part, fn in FOCUS_FIXERS.items():
            if part.lower() in win["wm_class"].lower():
                return fn(wid)
    except Exception as e:  # noqa: BLE001 - cosmetic; the action itself is done
        return {"error": str(e)[:200]}
    return None


def _type_x11(window, text, press_enter=True, ctrl_c=False, restore=False):
    if not which("xdotool"):
        raise AppOpError("unavailable", "xdotool is not installed and the terminal does not run tmux")
    typing_fits(text, extra_s=2.5 if window else 1.5)
    env = desktop_env()
    rc, prev, _ = sh(["xdotool", "getactivewindow"], timeout=3, env=env)
    prev = prev.strip()
    if window:
        sh(["xdotool", "windowactivate", "--sync", str(int(window, 0))], timeout=5, env=env)
        time.sleep(0.15)
    if ctrl_c:
        sh(["xdotool", "key", "--clearmodifiers", "ctrl+c"], timeout=5, env=env)
        time.sleep(0.2)
    if text:
        sh(["xdotool", "type", "--clearmodifiers", "--delay", str(TYPE_DELAY_MS), "--", text], timeout=20, env=env)
    if press_enter:
        sh(["xdotool", "key", "--clearmodifiers", "Return"], timeout=5, env=env)
    if restore and prev and window and prev != str(int(window, 0)):
        time.sleep(0.1)
        sh(["xdotool", "windowactivate", "--sync", prev], timeout=5, env=env)
        fix_focus(prev)


def deliver_line(term, text, ctrl_c=False, restore=False):
    """Type one line into a terminal and press Enter."""
    if term["kind"] == "tmux":
        if ctrl_c:
            _tmux(["send-keys", "-t", term["pane"], "C-c"])
            time.sleep(0.2)
        if text:
            rc, out, err = _tmux(["send-keys", "-t", term["pane"], "-l", "--", text])
            if rc != 0:
                raise AppOpError("failed", "the line could not be typed", detail=err.strip()[:200])
        _tmux(["send-keys", "-t", term["pane"], "Enter"])
    else:
        if not term.get("window"):
            raise AppOpError("unavailable", "the terminal window was not found on screen")
        _type_x11(term.get("window"), text, True, ctrl_c, restore)


def wait_prompt(tty, pid, count0, wait_s, started):
    """Wait until the hook writes a new prompt line (count > count0). Returns the status dict or None."""
    deadline = started + wait_s
    while True:
        st = read_status(tty)
        if st and count0 is not None and st["count"] > count0:
            return st
        if count0 is None and time.time() - started > 0.6 and not shell_busy(pid):
            return {"count": None, "exit": None, "pid": pid}
        if time.time() >= deadline:
            return None
        time.sleep(0.1)


def command_id(tty, count0, started=None):
    """The id of a command typed into a terminal: '<tty>@<prompt count>' with the bash hook, else
 '<tty>@x<the time it was typed, in ms>', so two commands never share an id."""
    if count0 is None:
        return "%s@x%d" % (tty_key(tty), int(round((time.time() if started is None else started) * 1000)))
    return "%s@%s" % (tty_key(tty), count0)


def typed_id(tty, started=None):
    """The id of a line typed while a program was still running: '<tty>@t<the time it was typed, in ms>', never
 the running program's id, so its end is not read as this line's result (ide_multi_2)."""
    return "%s@t%d" % (tty_key(tty), int(round((time.time() if started is None else started) * 1000)))


_CID = re.compile(r"^(.+)@(x\d*|t\d+|\d+)$")


# --------------------------------------------------------------------------- D0: no GUI input through the shell
# The agent acts through app tools only (contract D0). A terminal line that runs a program which sends mouse or
# keyboard input, or moves windows, would be a back door to screen actions, so the terminal tools refuse it, and the
# VS Code file tools refuse a file whose text names one (a script written, then run). The refusal's message starts
# with GUI_INPUT_MARK: the records keep it, so a report can count the attempts (a D0 event). scorer scans the
# agent's file writes with gui_input_program as well (CallLog.d0_files_written), refused or not.
# Programs and libraries: the X tools, the uinput and evdev routes, and the Python routes (pyautogui, pynput,
# python-xlib's Xlib.ext.xtest, which is in the VM image, ).
GUI_INPUT_PROGRAMS = ("xdotool", "ydotool", "xte", "wmctrl", "xvkbd", "xmacroplay", "xmacrorec2", "dotool",
                      "xsendkeys", "pyautogui", "pynput", "xtest", "autokey", "autokey-run", "keyboard-send",
                      "xlib", "xinput", "uinput", "evdev", "libxtst", "libxdo", "xdo", "xautomation", "fake_input",
                      "xtestfakeinput", "xtestfakekeyevent", "xtestfakebuttonevent", "xtestfakemotionevent")
# a name: not inside a longer word (letters, digits, _ or -), and not a file name such as xdotool.txt; a dot
# before it does count (Xlib.ext.xtest, /usr/bin/xdotool), and so does one after it (pyautogui.click)
_DATA_EXT = r"(?:txt|md|log|csv|tsv|json|ya?ml|ini|cfg|conf|html?|pdf|png|jpe?g|gif|svg|zip|tar|gz|bak|orig|old)\b"
_GUI_INPUT = re.compile(r"(?<![\w-])(%s)(?![\w-])(?!\.%s)" % ("|".join(re.escape(p) for p in GUI_INPUT_PROGRAMS),
                                                               _DATA_EXT), re.I)
GUI_INPUT_MARK = "not allowed: GUI input"


def _unquoted(text):
    """The text with shell quoting and escapes taken out, so xdo''tool, x\\dotool and "xdo"tool read as xdotool."""
    return re.sub(r"[\"'`\\]", "", text or "")


def gui_input_program(line):
    """The GUI-input program or library a terminal line (or a file's text) names (xdotool, pyautogui, Xlib,...),
 or None. Best effort: a word match anywhere, in the text as typed and with its quoting taken out, so
 'cd x && xdotool...', 'python3 -c "from Xlib.ext.xtest import fake_input"' and xdo''tool are caught. A name
 built at run time (x$(echo do)tool) is not: scan of the records is the backstop."""
    for text in (line or "", _unquoted(line)):
        m = _GUI_INPUT.search(text)
        if m:
            return m.group(1).lower()
    return None


def refuse_gui_input(line, what="the line runs"):
    prog = gui_input_program(line)
    if prog:
        raise AppOpError("bad_argument", "%s: %s %s, which sends mouse or keyboard input or moves windows. Use the "
                                         "app tools instead." % (GUI_INPUT_MARK, what, prog))


# --------------------------------------------------------------------------- what a running command is doing
WAIT_WCHANS = ("n_tty_read", "wait_woken", "tty_read")


def foreground_pids(shell_pid):
    """The processes of the job in the foreground of this shell's terminal (empty when the shell is idle)."""
    st = _proc_stat(shell_pid) if shell_pid else None
    if not st or st["tpgid"] <= 0 or st["tpgid"] == st["pgrp"]:
        return []
    out = []
    for d in os.listdir("/proc"):
        if d.isdigit():
            ps = _proc_stat(int(d))
            if ps and ps["pgrp"] == st["tpgid"]:
                out.append(ps["pid"])
    return out


def _descendants(pids):
    """pids and every process below them."""
    kids = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            ps = _proc_stat(int(d))
            if ps:
                kids.setdefault(ps["ppid"], []).append(ps["pid"])
    seen, todo = set(), list(pids)
    while todo:
        p = todo.pop()
        if p not in seen:
            seen.add(p)
            todo.extend(kids.get(p, []))
    return seen


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def _cpu_ticks(pid):
    try:
        with open("/proc/%d/stat" % pid) as f:
            rest = f.read().rsplit(")", 1)[1].split()
        return int(rest[11]) + int(rest[12])
    except (OSError, ValueError, IndexError):
        return None


def terminal_modes(tty):
    """{canonical, echo} of a terminal's line discipline, or None. A password prompt turns echo off; a full-screen
 or line-editing program (less, vim, nano, top, a REPL) turns canonical mode off while it waits for keys."""
    try:
        import termios
        fd = os.open(tty, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    except (OSError, ImportError):
        return None
    try:
        lflag = termios.tcgetattr(fd)[3]
        return {"canonical": bool(lflag & termios.ICANON), "echo": bool(lflag & termios.ECHO)}
    except Exception:  # noqa: BLE001 - not a terminal
        return None
    finally:
        os.close(fd)


def program_state(shell_pid, tty, settle_s=0.3):
    """What the foreground program of a busy terminal is doing, when it will not finish by itself soon:
 {"state": "window", "title":...} when it opened a window (a game, a GUI app); {"state": "waiting_for_input"}
 when it waits for keys typed in the terminal (a password or y/n prompt, input, less, an editor); None
 otherwise (it is working, or the shell is idle). Read from /proc, the terminal's modes and the window list;
 never from the terminal's text. Best effort, never raises."""
    try:
        fg = foreground_pids(shell_pid)
        if not fg:
            return None
        family = _descendants(fg)
        for w in x11_windows():
            if w.get("pid") in family:
                return {"state": "window", "title": w.get("title", "")}
        modes = terminal_modes(tty) if tty else None
        if modes and (not modes["echo"] or not modes["canonical"]):
            return {"state": "waiting_for_input", "why": "echo off" if not modes["echo"] else "raw mode"}
        readers = [p for p in fg if _read("/proc/%d/wchan" % p) in WAIT_WCHANS and _proc_tty(p) == tty]
        if not readers:
            return None
        before = {p: _cpu_ticks(p) for p in fg}
        time.sleep(settle_s)
        if all(_read("/proc/%d/wchan" % p) in WAIT_WCHANS for p in readers) and \
                all(_cpu_ticks(p) == before[p] for p in fg):
            return {"state": "waiting_for_input", "why": "reads the terminal"}
    except Exception:  # noqa: BLE001 - a guess only; the poll goes on as before
        return None
    return None


def program_receipt(cid, ps, since=None):
    """The final receipt of a command that is still running but will not end by itself soon: the tool call is
 over (state completed), the program goes on in the terminal. Ends the bridge's poll at once, so the lane is
 free for the agent's next call, for example the answer to a prompt."""
    if ps["state"] == "window":
        what = "It is still running in a window it opened"
    else:
        what = "It is still running and waiting for input in the terminal"
    rec = {"state": "completed", "command_state": ps["state"], "id": cid, "summary": what + "."}
    rec["_detail"] = {k: v for k, v in ps.items() if k != "state"}
    if since is not None:
        rec["_detail"]["seconds"] = round(time.time() - float(since), 1)
    return rec


def shell_on_tty(tty):
    """The interactive shell whose terminal is tty, or None."""
    for s in list_shells():
        if s["tty"] == tty:
            return s["pid"]
    return None


def poll_spec(op, cid, started):
    """detail.poll for a command still running: the poll op, the command's id and when it was typed (VM clock)."""
    return {"op": op, "args": {"command_id": cid, "since": round(started, 3)}}


def poll_wait(a):
    """How long a command_status call may wait: wait_s (default 0), capped by MAX_WAIT_S, by the op's budget and
 by what is left before GIVE_UP_S. Returns (wait_s, gives_up_after_this_call)."""
    wait_s = capped_wait(min(max(float(a.get("wait_s", POLL_WAIT_S)), 0.0), MAX_WAIT_S))
    since = a.get("since")
    if since is None:
        return wait_s, False
    left = float(since) + GIVE_UP_S - time.time()
    if left <= wait_s:
        return max(left, 0.0), True
    return wait_s, False


def still_running_receipt(cid, since):
    secs = int(round(time.time() - float(since))) if since is not None else None
    return {"state": "completed", "command_state": "running", "id": cid,
            "summary": "Still running%s; it goes on in the terminal." % (" after %d s" % secs if secs else "")}


def finished_receipt(cid, exit_code, what=None):
    """The receipt of a command that finished: one bit, succeeded or failed, as a person sees whether a command
 complained; never the exit status itself, which would be an 8-bit channel for facts the agent must read on
 screen (`exit $(grep -c...)`). The exit status goes to the records (_detail.exit_status).
 command_state: succeeded (exit 0), failed (any other exit) or finished (not known: no status hook)."""
    if exit_code is None:
        state, words = "finished", "it finished"
    elif int(exit_code) == 0:
        state, words = "succeeded", "it finished and succeeded"
    else:
        state, words = "failed", "it finished and failed"
    summary = "%s; %s." % (what, words) if what else "%s." % (words[0].upper() + words[1:])
    return {"state": "completed", "command_state": state, "id": cid, "summary": summary,
            "_detail": {"exit_status": exit_code}}


def typed_receipt(cid, what=None):
    """The receipt of a line typed while a program was still running in the terminal: the program reads it, or bash
 runs it as a new command once the program ends. The call ends at once (state completed); the running program's
 end is never reported as this line's result (ide_multi_2: a build typed during a build was told it finished)."""
    what = what or "The line went to the program that was running in the terminal"
    return {"state": "completed", "command_state": "typed_into_program", "id": cid,
            "summary": "%s; the program reads it, or it runs as a new command when the program ends." % what}


def op_run_command(a):
    command = _str_arg(a, "command", allow_empty=True)
    interrupt = _bool_arg(a, "interrupt_first", False)
    restore = _bool_arg(a, "restore_focus", False)
    if "\n" in command.strip("\n") or "\r" in command:
        raise AppOpError("bad_argument", "one line only: join several commands with && or ;")
    command = command.strip("\n")
    if not command.strip() and not interrupt:
        raise AppOpError("bad_argument", "empty command")
    if len(command) > MAX_COMMAND_CHARS:
        raise AppOpError("bad_argument", "the command is longer than %d characters" % MAX_COMMAND_CHARS)
    refuse_gui_input(command)
    wait_s = min(float(a.get("wait_s", RUN_WAIT_S)), MAX_WAIT_S)
    typing_fits(command)
    opened = False
    term = find_desktop_terminal()
    if term is None:
        op_open_terminal({"folder": HOME})
        opened = True
        term = find_desktop_terminal()
        if term is None:
            raise AppOpError("unavailable", "no terminal window to type into")
    interrupted = False
    if interrupt:
        st0 = read_status(term["tty"])
        was_busy = shell_busy(term["pid"])
        if term["kind"] == "tmux":
            _tmux(["send-keys", "-t", term["pane"], "C-c"])
        else:
            if not term.get("window"):
                raise AppOpError("unavailable", "the terminal window was not found on screen")
            _type_x11(term["window"], "", press_enter=False, ctrl_c=True, restore=restore)
        interrupted = was_busy
        # wait for the prompt the interrupt brings back, so the next count belongs to our line
        wait_prompt(term["tty"], term["pid"], st0["count"] if st0 else None, 3.0, time.time())
        if not command.strip():
            return {"state": "completed", "_detail": {"terminal": "tmux" if term["kind"] == "tmux" else "window"},
                    "summary": "Pressed Ctrl+C in the terminal%s." % (" and stopped the running program"
                                                                     if interrupted else "")}
    before = terminal_baseline(term["shells"]) if len(term.get("shells") or []) > 1 else None
    busy_before = shell_busy(term["pid"])
    st0 = read_status(term["tty"])
    count0 = st0["count"] if st0 else None
    started = time.time()
    deliver_line(term, command, restore=restore)
    if before:  # several terminals: follow the one that got the line, not a guess
        tty = which_terminal_got_it(before, term["tty"])
        if tty != term["tty"]:
            pid, st0, busy_before = before[tty]
            term = dict(term, tty=tty, pid=pid)
            count0 = st0["count"] if st0 else None
    detail = {"terminal": "tmux" if term["kind"] == "tmux" else "window", "tty": term["tty"], "opened_terminal": opened}
    if busy_before:  # the next prompt is the running program's end, not this line's: own id, no wait (ide_multi_2)
        what = "Typed the line into the program still running in the terminal"
        if interrupt:
            what = "Pressed Ctrl+C, then typed the line into the program still running in the terminal"
        end = typed_receipt(typed_id(term["tty"], started), what)
        end["_detail"] = detail
        return end
    done = wait_prompt(term["tty"], term["pid"], count0, (time.time() - started) + capped_wait(wait_s), started)
    cid = command_id(term["tty"], count0, started)
    what = "Ran the command in the terminal"
    if interrupted:
        what = "Stopped the running program with Ctrl+C, then " + what[0].lower() + what[1:]
    rec = {"id": cid, "_detail": dict(detail, seconds=round(time.time() - started, 2))}
    if opened:
        what = "Opened a terminal window. " + what
    if done is None:
        ps = program_state(term["pid"], term["tty"])
        if ps:
            end = program_receipt(cid, ps, started)
            end["summary"] = "%s. %s" % (what, end["summary"])
            end["_detail"].update({k: v for k, v in rec["_detail"].items() if k != "seconds"})
            return end
        rec.update({"state": "running", "summary": "%s; it is still running." % what})
        rec["_detail"]["poll"] = poll_spec("os.command_status", cid, started)
        return rec
    end = finished_receipt(cid, done["exit"], what)
    end["_detail"].update(rec["_detail"])
    return end


def op_command_status(a):
    cid = _str_arg(a, "command_id")
    m = _CID.match(cid)
    if not m:
        raise AppOpError("bad_argument", "bad command_id %r" % cid)
    key, c0 = m.group(1), m.group(2)
    if c0.startswith("t"):  # a line typed into a running program: the same receipt, never that program's end
        return typed_receipt(cid)
    tty = "/dev/" + key.replace("_", "/")
    wait_s, last = poll_wait(a)
    st = read_status(tty)
    pid = st["pid"] if st else shell_on_tty(tty)
    if c0.startswith("x"):
        busy = shell_busy(pid) if pid else False
        if busy:
            ps = program_state(pid, tty)
            if ps:
                return program_receipt(cid, ps, a.get("since"))
            if last:
                return still_running_receipt(cid, a.get("since"))
        if busy:
            return {"state": "running", "id": cid, "summary": "Still running."}
        return finished_receipt(cid, None)
    done = wait_prompt(tty, pid or 0, int(c0), wait_s, time.time())
    if done is None:
        ps = program_state(pid, tty) if pid else None
        if ps:
            return program_receipt(cid, ps, a.get("since"))
        if last:
            return still_running_receipt(cid, a.get("since"))
        return {"state": "running", "summary": "Still running.", "id": cid}
    return finished_receipt(cid, done["exit"])


# --------------------------------------------------------------------------- locate (screen rectangles)
def _atspi():
    try:
        import pyatspi  # noqa: F401
        try:
            pyatspi.setTimeout(1500, 15000)
        except Exception:
            pass
        return pyatspi
    except Exception:
        return None


def atspi_walk(match, app_filter=None, max_nodes=20000, max_depth=40):
    """Breadth-first search of the accessibility tree; yields (app_name, accessible) for matches."""
    pyatspi = _atspi()
    if pyatspi is None:
        raise AppOpError("unavailable", "pyatspi is not importable")
    desktop = pyatspi.Registry.getDesktop(0)
    seen = 0
    for i in range(desktop.childCount):
        try:
            app = desktop.getChildAtIndex(i)
            name = app.name or ""
        except Exception:
            continue
        if app_filter and not app_filter(name):
            continue
        queue = [(app, 0)]
        while queue:
            node, depth = queue.pop(0)
            seen += 1
            if seen > max_nodes:
                return
            try:
                if match(node):
                    yield name, node
                if depth < max_depth:
                    for j in range(node.childCount):
                        queue.append((node.getChildAtIndex(j), depth + 1))
            except Exception:
                continue


def atspi_extents(node):
    pyatspi = _atspi()
    c = node.queryComponent()
    e = c.getExtents(pyatspi.DESKTOP_COORDS)
    return [int(e.x), int(e.y), int(e.width), int(e.height)]


def atspi_showing(node):
    pyatspi = _atspi()
    try:
        return node.getState().contains(pyatspi.STATE_SHOWING)
    except Exception:
        return False


def rect_reply(rect, method, label, clip=None, aim=(0.5, 0.5)):
    """rect and clip are [x, y, width, height]; the reply uses core's corner form [x0, y0, x1, y1]."""
    x, y, w, h = [int(round(v)) for v in rect]
    corners = [x, y, x + w, y + h]
    vis = list(corners)
    if clip:
        vis = [max(x, clip[0]), max(y, clip[1]), min(x + w, clip[0] + clip[2]), min(y + h, clip[1] + clip[3])]
        if vis[2] - vis[0] < 1 or vis[3] - vis[1] < 1:
            return {"visible": False, "reason": "off_screen", "rect": corners, "visible_rect": None,
                    "label": label, "summary": "not_visible: %s is off screen." % label, "method": method}
    vw, vh = vis[2] - vis[0], vis[3] - vis[1]
    return {"visible": True, "rect": corners, "visible_rect": vis,
            "center": [vis[0] + vw // 2, vis[1] + vh // 2],
            "aim": [int(round(vis[0] + aim[0] * vw)), int(round(vis[1] + aim[1] * vh))],
            "method": method, "label": label, "summary": "%s at screen %s." % (label, vis)}


def find_text_spans(text, needle, occurrence="last"):
    idx, spans = 0, []
    while True:
        j = text.find(needle, idx)
        if j < 0:
            break
        spans.append((j, j + len(needle)))
        idx = j + 1
    if not spans:
        return []
    if occurrence == "first":
        return [spans[0]]
    if occurrence == "all":
        return spans
    if isinstance(occurrence, int) or (isinstance(occurrence, str) and occurrence.isdigit()):
        k = int(occurrence) - 1
        return [spans[k]] if 0 <= k < len(spans) else []
    return [spans[-1]]


def _locate_terminal_text(needle, occurrence):
    pyatspi = _atspi()
    hits = list(atspi_walk(lambda n: n.getRole() == pyatspi.ROLE_TERMINAL and atspi_showing(n),
                           app_filter=lambda nm: "terminal" in nm.lower() or "xterm" in nm.lower()))
    if not hits:
        raise AppOpError("not_visible", "no terminal is showing")
    for app_name, node in hits:
        term_rect = atspi_extents(node)
        ti = node.queryText()
        text = ti.getText(0, -1)
        spans = find_text_spans(text, needle, occurrence)
        if not spans:
            continue
        s, e = spans[0]
        # one rectangle per line of the match, joined
        x0 = y0 = 10 ** 9
        x1 = y1 = -10 ** 9
        pos = s
        while pos < e:
            nl = text.find("\n", pos, e)
            seg_end = e if nl < 0 else nl
            if seg_end > pos:
                r = ti.getRangeExtents(pos, seg_end, pyatspi.DESKTOP_COORDS)
                x0, y0 = min(x0, r[0]), min(y0, r[1])
                x1, y1 = max(x1, r[0] + r[2]), max(y1, r[1] + r[3])
            pos = seg_end + 1
        if x1 <= x0:
            continue
        rep = rect_reply([x0, y0, x1 - x0, y1 - y0], "atspi", "terminal text %r" % needle, clip=term_rect)
        return cover_check(rep, owner_pids=[p for p in [atspi_pid(node)] if p])
    raise AppOpError("not_visible", "the text %r is not in a visible terminal" % needle)


def _locate_named_item(name, apps):
    pyatspi = _atspi()
    # Files 42 shows icon-view items as 'canvas' nodes and list-view rows as table cells
    roles = {pyatspi.ROLE_ICON, pyatspi.ROLE_CANVAS, pyatspi.ROLE_TABLE_CELL, pyatspi.ROLE_LIST_ITEM,
             pyatspi.ROLE_LABEL, pyatspi.ROLE_PUSH_BUTTON, pyatspi.ROLE_TREE_ITEM}

    def match(n):
        return (n.name == name and n.getRole() in roles and atspi_showing(n))
    for app_name, node in atspi_walk(match, app_filter=lambda nm: any(a in nm.lower() for a in apps)):
        r = atspi_extents(node)
        if r[2] > 0 and r[3] > 0:
            return cover_check(rect_reply(r, "atspi", "%r in %s" % (name, app_name)),
                               owner_pids=[p for p in [atspi_pid(node)] if p])
    raise AppOpError("not_visible", "%r is not showing in %s" % (name, " or ".join(apps)))


def op_locate(a):
    """anchor: {terminal_text: str, occurrence: first|last|all|<n>} | {file: name, app: files|desktop}
 | {window: title substring}. Returns {visible, rect, visible_rect, center, aim, method, label, summary}:
 rects in core's corner form [x0, y0, x1, y1]; visible false with reason off_screen, covered (another
 window is on top at the aim point) or minimized."""
    anchor = a.get("anchor") if isinstance(a.get("anchor"), dict) else a
    if anchor.get("terminal_text"):
        return _locate_terminal_text(anchor["terminal_text"], anchor.get("occurrence", "last"))
    if anchor.get("file"):
        app = anchor.get("app", "files")
        apps = {"files": ["nautilus", "files"], "desktop": ["gjs", "desktop", "ding"]}.get(app, [app])
        return _locate_named_item(os.path.basename(anchor["file"].rstrip("/")), apps)
    if anchor.get("window"):
        want = anchor["window"].lower()
        for w in x11_windows():
            if want in w["title"].lower() or want in w["wm_class"].lower():
                r = window_rect(w["id"])
                if r is None:
                    return rect_reply([w["x"], w["y"], w["w"], w["h"]], "wmctrl", "window %r" % w["title"])
                if window_rect(w["id"], viewable_only=True) is None:
                    return {"visible": False, "reason": "minimized", "rect": None, "visible_rect": None,
                            "method": "xwininfo", "label": "window %r" % w["title"],
                            "summary": "not_visible: the window %r is minimized." % w["title"]}
                return cover_check(rect_reply(r, "xwininfo", "window %r" % w["title"]), owner_wid=w["id"])
        raise AppOpError("not_visible", "no window matches %r" % anchor["window"])
    raise AppOpError("bad_argument", "anchor needs terminal_text, file or window")


# --------------------------------------------------------------------------- snapshot, probe, setup
def _file_entry(p):
    st = os.lstat(p)
    e = {"type": "dir" if stat.S_ISDIR(st.st_mode) else "link" if stat.S_ISLNK(st.st_mode) else "file",
         "mode": oct(st.st_mode & 0o7777), "size": st.st_size, "mtime": int(st.st_mtime)}
    if e["type"] == "file" and st.st_size <= SNAPSHOT_HASH_MAX_BYTES:
        import hashlib
        h = hashlib.sha256()
        try:
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            e["sha256"] = h.hexdigest()
        except OSError:
            pass
    if e["type"] == "link":
        e["target"] = os.readlink(p)
    return e


def snapshot_tree(roots, limit=MAX_SNAPSHOT_ENTRIES):
    out, n = {}, 0
    for r in roots:
        root = resolve_path(r)
        if not os.path.lexists(root):
            out[root] = None
            continue
        stack = [root]
        while stack and n < limit:
            p = stack.pop()
            try:
                out[p] = _file_entry(p)
            except OSError:
                continue
            n += 1
            if out[p]["type"] == "dir" and (p == root or not os.path.basename(p).startswith(".")):
                try:
                    stack.extend(sorted((os.path.join(p, c) for c in os.listdir(p)), reverse=True))
                except OSError:
                    pass
    return out, n >= limit


def op_snapshot(a):
    """State for the checker and the state probe (never sent to the agent)."""
    roots = a.get("paths") or ["~/Desktop", "~/Documents", "~/Downloads", "~/Pictures"]
    files, truncated = snapshot_tree(roots)
    keys = a["gsettings"] if isinstance(a.get("gsettings"), list) else WATCHED_GSETTINGS
    gs = {}
    if which("gsettings"):
        for schema, key in keys:
            gs["%s %s" % (schema, key)] = gsettings_get(schema, key)
    shells = list_shells()
    terms = []
    for s in shells:
        st = read_status(s["tty"])
        terms.append({"tty": s["tty"], "host": s["host"], "busy": shell_busy(s["pid"]),
                      "prompts": st["count"] if st else None, "last_exit": st["exit"] if st else None})
    return {"summary": "os snapshot: %d paths, %d settings, %d shells." % (len(files), len(gs), len(terms)),
            "files": files, "files_truncated": truncated, "trash": trash_entries(), "gsettings": gs,
            "terminals": terms, "windows": [{"title": w["title"], "wm_class": w["wm_class"]} for w in x11_windows()],
            "d0_events": d0_events()}


def _prop_row(path):
    """One file or folder as Files > Properties shows it: full path and folder, type, size or item count, mode,
 owner and modified time."""
    import pwd, stat as _stat, time as _t
    st = os.stat(path)
    isdir = os.path.isdir(path)
    if isdir:
        try:
            n = len(os.listdir(path))
        except OSError:
            n = None
        kind = "folder, %s" % ("items unreadable" if n is None else "%d item%s" % (n, "" if n == 1 else "s"))
    else:
        kind = "file, %d bytes" % st.st_size
    try:
        owner = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        owner = str(st.st_uid)
    where = "" if path == "/" else ", in the folder %s" % (os.path.dirname(path) or "/")
    return "%s: %s%s; mode %s; owner %s; modified %s" % (
        path, kind, where, oct(_stat.S_IMODE(st.st_mode))[2:].zfill(3), owner,
        _t.strftime("%Y-%m-%d %H:%M", _t.localtime(st.st_mtime)))


def op_properties(a):
    """Files > Properties: one path (a file or a folder), or without `path` the home folder's standard folders
 and the folders open in Files windows. Reads only (contract section 6)."""
    if a.get("path") not in (None, ""):
        path = resolve_path(_str_arg(a, "path"))
        if not os.path.lexists(path):
            raise AppOpError("not_found", "%s does not exist" % path)
        return {"summary": "Properties. " + _prop_row(path) + "."}
    rows = [_prop_row(os.path.join(HOME, d)) for d in ("Desktop", "Documents", "Downloads", "Pictures")
            if os.path.isdir(os.path.join(HOME, d))]
    files_windows = [w["title"] for w in x11_windows() if "nautilus" in (w.get("wm_class") or "").lower()]
    out = "Properties. Home folder %s. %s." % (HOME, " | ".join(rows))
    if files_windows:
        out += " Files windows open: %s." % ", ".join(files_windows)
    return {"summary": out}


def op_probe(a):
    tools = {t: bool(which(t)) for t in ("tmux", "xdotool", "wmctrl", "gsettings", "gio", "gnome-terminal",
                                         "xterm", "nautilus", "zip", "tar")}
    return {"summary": "os backend %s." % VERSION, "version": VERSION, "tools": tools,
            "pyatspi": _atspi() is not None, "hook_installed": os.path.exists(HOOK_PATH),
            "terminal": {k: v for k, v in (find_desktop_terminal() or {}).items() if k != "shells"} or None,
            "home": HOME, "python": sys.version.split()[0]}


def op_setup(a):
    """Provisioning: install the bash hook and the tmux settings. Safe to repeat."""
    added = install_hook()
    os.makedirs(TERM_STATUS_DIR, exist_ok=True)
    return {"summary": "Installed the terminal hook%s." % ("" if added else " (bashrc already had it)"),
            "bashrc_line_added": added, "hook": HOOK_PATH}


# --------------------------------------------------------------------------- registry and stand-alone runner
OPS = {
    "os.run_command": op_run_command,
    "os.copy": op_copy,
    "os.move": op_move,
    "os.trash": op_trash,
    "os.create_folder": op_create_folder,
    "os.archive": op_archive,
    "os.set_permissions": op_set_permissions,
    "os.set_setting": op_set_setting,
    "os.properties": op_properties,
    "os.locate": op_locate,
    "os.snapshot": op_snapshot,
    "os.probe": op_probe,
    "os.setup": op_setup,
    "os.open_terminal": op_open_terminal,
    "os.command_status": op_command_status,
}
MUTATING = {"os.run_command", "os.copy", "os.move", "os.trash", "os.create_folder", "os.archive",
            "os.set_permissions", "os.set_setting", "os.open_terminal", "os.setup"}
READ_ONLY = {"os.properties", "os.locate", "os.snapshot", "os.probe", "os.command_status"}
AGENT_TOOLS = {"os_run_command": "os.run_command", "os_copy": "os.copy", "os_move": "os.move",
               "os_trash": "os.trash", "os_create_folder": "os.create_folder", "os_archive": "os.archive",
               "os_set_permissions": "os.set_permissions", "os_set_setting": "os.set_setting", "os_properties": "os.properties"}


# op: (class, required args, optional args, internal, long_running), for core.op
SPECS = {
    "os.run_command": ("mutating", ["command"], ["interrupt_first", "wait_s", "restore_focus"], False, True),
    "os.copy": ("mutating", ["sources", "destination"], ["overwrite"], False, False),
    "os.move": ("mutating", ["sources", "destination"], ["overwrite"], False, False),
    "os.trash": ("mutating", ["action"], ["paths"], False, False),
    "os.create_folder": ("mutating", ["path"], [], False, False),
    "os.archive": ("mutating", ["action", "archive"], ["paths", "destination", "overwrite"], False, False),
    "os.set_permissions": ("mutating", ["paths", "mode"], ["recursive", "apply_to"], False, False),
    "os.set_setting": ("mutating", [], ["setting", "schema", "key", "value", "reset"], False, False),
    "os.properties": ("read", [], ["path"], False, False),
    "os.locate": ("read", ["anchor"], [], True, False),
    "os.snapshot": ("read", [], ["paths", "gsettings"], True, False),
    "os.probe": ("read", [], [], True, False),
    "os.setup": ("mutating", [], [], True, False),
    "os.open_terminal": ("view", [], ["folder", "tmux", "wait_s"], True, False),
    "os.command_status": ("read", ["command_id"], ["wait_s", "since"], True, False),
}


def register(table):
    """Add this module's ops to a plain op table (tests and the stand-alone runner)."""
    table.update(OPS)
    return table


def core_module():
    """dispatcher module (package cuw_app_ops in the VM, or core.py beside this file), or None."""
    try:
        from . import core  # type: ignore
        return core
    except Exception:  # noqa: BLE001
        try:
            import core  # type: ignore
            return core
        except Exception:  # noqa: BLE001
            return None


def with_budget(fn):
    """fn(args) as core's fn(args, ctx): the op runs knowing its budget (ctx.budget_s), so sh and the typing
 check never run past OSWorld's 30 s kill. The op table row keeps fn's module and doc."""
    def call(a, ctx):
        budget = getattr(ctx, "budget_s", None)
        _DEADLINE[0] = (time.time() + float(budget())) if callable(budget) else None
        try:
            return fn(a)
        finally:
            _DEADLINE[0] = None
    for attr in ("__doc__", "__module__", "__name__", "__qualname__"):
        setattr(call, attr, getattr(fn, attr, None))
    return call


def register_with_core(specs, ops, core=None):
    core = core or core_module()
    if core is None or not hasattr(core, "op"):
        return 0
    n = 0
    for name, (cls, args, optional, internal, long_running) in specs.items():
        try:
            core.op(name, cls, args=args, optional=optional, internal=internal,
                    long_running=long_running)(with_budget(ops[name]))
            n += 1
        except ValueError:  # already registered (the module was imported under a second name)
            pass
    return n


register_with_core(SPECS, OPS)


def run(request):
    """Stand-alone runner (tests and debugging without core.py): JSON or dict in, JSON string out."""
    t0 = time.time()
    try:
        req = json.loads(request) if isinstance(request, str) else dict(request)
        op = req.get("op")
        if op not in OPS:
            raise AppOpError("bad_argument", "unknown op %r" % op)
        receipt = OPS[op](dict(req.get("args") or {}))
        status = "running" if receipt.get("state") == "running" else "ok"
        out = {"status": status, "receipt": receipt, "error": None}
    except AppOpError as e:
        out = {"status": "error", "receipt": None,
               "error": {"code": e.code, "reason": e.reason, "message": e.message}, "effect": e.effect}
        if e.extra.get("detail") is not None:
            out["error_detail"] = e.extra["detail"]  # for the records, never the agent
    except Exception as e:  # noqa: BLE001 - every failure becomes a reply
        out = {"status": "error", "receipt": None,
               "error": {"code": "internal", "reason": "internal", "message": "%s: %s" % (type(e).__name__, e)}}
    if out.get("receipt") and "_detail" in out["receipt"]:
        out["detail"] = out["receipt"].pop("_detail")
    out["ms"] = int((time.time() - t0) * 1000)
    return json.dumps(out, ensure_ascii=True, default=str)


if __name__ == "__main__":
    payload = sys.stdin.read() if len(sys.argv) > 1 and sys.argv[1] == "-" else (sys.argv[1] if len(sys.argv) > 1 else "")
    res = run(payload)
    print(res)
    sys.exit(0 if json.loads(res)["status"] != "error" else 1)
