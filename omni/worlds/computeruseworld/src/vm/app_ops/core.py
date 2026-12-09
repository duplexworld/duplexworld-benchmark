#!/usr/bin/env python3
# ComputerUseWorld VM-side dispatcher: one JSON request in through /run_python, one JSON reply out
"""core: the one door through which every app tool reaches a running app in the VM.

In plain words: the harness hands the VM a small note ("op calc.write_range, these arguments"), this file finds the
app module that knows that op, runs it while holding a VM-wide lock so two actions never overlap, and hands back a
receipt ("done, wrote 12 cells"). It is SheetsWorld's calc_ops.py request protocol, generalized to twelve apps.

Layout in the VM (uploaded as a package, Ubuntu 22.04 /usr/bin/python3, stdlib only):

 /home/user/.cuw/cuw_app_ops/__init__.py
 /home/user/.cuw/cuw_app_ops/core.py this file
 /home/user/.cuw/cuw_app_ops/<module>.py one per app family member (office_calc.py, chrome.py,...)

From the host through OSWorld's /run_python (``run_python_code`` below builds this string)::

 import sys; sys.path.insert(0, '/home/user/.cuw'); from cuw_app_ops import core; print(core.run('<json>'))

/run_python answers HTTP 200 with return_code 0 even when the op failed: success is only ``"ok": true`` in the JSON
line it prints (``parse_reply`` finds it). From a shell: ``python3 core.py '<json>'`` or ``echo '<json>' | python3
core.py -`` (exit 0 when ok).

Request {"op": "<app>.<verb>", "args": {...}, "lock_wait_s": 20.0, "id": "<optional request id, echoed>",
 "auth": "<optional: the harness's per-call token, never echoed>"}
Reply {"ok": true|false, "status": "completed"|"failed"|"busy", "op", "id", "receipt": {...}|null,
 "error": null|{"code", "message"}, "effect": "applied"|"none"|"unknown", "detail": {...} (optional),
 "healed": {...} (optional), "warnings": [...] (optional), "ms", "lock_wait_ms", "version"}

- ``receipt`` is the only part an agent may see: what was done, a status, a short id. Never page text, cell values,
 file contents or anything the agent should read from the screen (CONTRACT.md section 6). An agent-facing op's
 receipt above RECEIPT_MAX_CHARS is cut to its summary and a warning says so.
- ``detail`` is for the harness only (state after the op, changed ranges, timings); an op puts it under ``_detail``.
- ``auth`` is the harness's per-call secret (desktop.app_ops.auth): an op reads it with ``current_auth`` while it
 runs and hands it to the services that refuse callers without it (the VS Code bridge's acting endpoints). It is
 never written to a file, a reply or a log in the VM.
- ``effect`` says what a failure left behind: ``none`` (nothing changed), ``unknown`` (the op died midway; the lane
 waits for the lock and pings before the next input) or ``applied``.

Op classes: ``mutating`` changes the app's state (file, document, project, mail, site); ``view`` changes only what is
shown (the front window, the slide or sheet on screen, a scroll); ``read`` changes nothing (locate, snapshot, job
status, ping). App modules join the op table with the ``op`` decorator::

 from. import core

 @core.op("calc.write_range", "mutating", args=["sheet", "top_left", "tsv"])
 def write_range(a, ctx):... # a: the arguments; ctx: the op, the request id, the time budget
 return {"summary": "Wrote 3 cells in Sheet1 from A12.", "_detail": {"changed": "A12:C12"}}

 @core.op("calc.locate", "read", args=["anchor"], internal=True)
 def locate(a, ctx): # every app: a named anchor to a screen rectangle (pointing, deixis)
 return {"rect": [x0, y0, x1, y1], "visible": True}

 @core.op("calc.snapshot", "read", internal=True)
 def snapshot(a, ctx): # every app: a compact state summary for the checker, never the agent
 return {...}

Raise ``core.OpError(code, message, effect=...)`` for a failure the agent should hear about (codes in ERROR_CODES).
Import optional dependencies (uno, websockets) inside the op, never at module top, so the op table exports anywhere.
An op whose work outlives /run_python's 30 s kill declares ``long_running=True`` and returns at once with
``core.running_receipt(summary, id, poll_op, poll_args)``: the receipt says it is running, and ``detail.poll`` names
the read op the bridge calls until it answers ``state`` completed or failed. ``ctx.start_job`` runs a detached
process and ``core.job`` is its poll op (``core.job_receipt(jid, summary)`` builds that receipt). An op function may
also take the arguments only (``fn(a)``), and an app's own exception class works when it has a ``code`` from
ERROR_CODES and a ``message``.

Safety, as calc_ops: every op runs under a VM-wide fcntl lock plus an in-process RLock; a mutating or view op holds
it exclusively, a read op shares it with other reads (a pointer's locate never waits behind another locate, only
behind an action); a mutating op writes an in-flight marker first and removes it after; when a killed op leaves the
marker, the next request takes the lock exclusively, runs the app's ``healer`` (if it has one) and reports it under
``healed``; a healer that raises keeps the marker, the harness's own reads still answer and the agent's actions
answer ``unavailable`` until a healer runs clean.

Time: an op has OP_BUDGET_S (25 s) from the moment its request arrived, lock wait included. While it runs, every
``subprocess.run`` and ``subprocess.call`` gets at most what is left as its timeout, and no command starts with less
than MIN_STEP_S left (``timeout``), so nothing an op starts outlives OSWorld's 30 s kill. ``core.cancel_job`` stops a
job's whole process group (SIGTERM, then SIGKILL) and says ``cancelled`` only when none of it is left.
"""

import fcntl
import hashlib
import importlib
import inspect
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import uuid

VERSION = "cuw-app_ops-1.5"
PROTOCOL = "cuw-app-ops/1"
CLASSES = ("mutating", "read", "view")
REQUIRED_PER_APP = ("locate", "snapshot")  # every app module implements <app>.locate and <app>.snapshot
REQUEST_KEYS = ("op", "args", "lock_wait_s", "id", "auth")
STATUSES = ("completed", "failed", "busy")
EFFECTS = ("applied", "none", "unknown")
# code: the sentence the agent hears when a tool fails with it (the harness quotes it from the op table, then adds
# "The tool said: <message>."). Plain words: these are prompt text, reviewed by the maintainers with the tool descriptions.
ERROR_CODES = {
    "bad_request": "the action did not reach the app in a form it understands",
    "unknown_op": "this action is not available on this desktop",
    "bad_argument": "a detail of the action is missing, not one the tool takes, or has a value it does not accept",
    "busy": "the desktop was still busy with an earlier action, so this one did not start",
    "not_found": "the named target (a window, sheet, file, element or track) does not exist or is not open",
    "ambiguous": "more than one target matches the name given",
    "too_large": "the action asks for more than the tool accepts at once",
    "unavailable": "the app, or the way the tool reaches it, is not running",
    "app_error": "the app refused or failed the action",
    "timeout": "the action ran out of time",
    "internal": "something went wrong inside the tool",
}
LOCK_PATH = os.environ.get("CUW_OPS_LOCK", "/tmp/cuw_app_ops.lock")
JOB_DIR = os.environ.get("CUW_JOB_DIR", "/tmp/cuw_jobs")
DEFAULT_LOCK_WAIT_S = float(os.environ.get("CUW_OPS_LOCK_WAIT_S", "20"))
MAX_LOCK_WAIT_S = 120.0
RUN_PYTHON_KILL_S = 30.0          # OSWorld's /run_python kills the process after this
OP_BUDGET_S = 25.0                # what an op may use of it; longer work is a job
MIN_STEP_S = 3.0                  # a command is not started with less than this left of the budget
CANCEL_TERM_WAIT_S = 3.0          # cancel_job: SIGTERM, wait this long for the group to be gone, then SIGKILL
CANCEL_KILL_WAIT_S = 1.0
RECEIPT_MAX_CHARS = 800           # an agent-facing receipt longer than this is cut to its summary
SUMMARY_MAX_CHARS = 240
# An <app>.properties op is read-only and its answer is the summary (contract section 6: paths, folders, sizes,
# counts, names); its tool text promises lists (every slide's title, every sheet's name) that 240 characters cut
# off (writer_impress_t20 the slide list stopped at slide 3, the agent guessed slide 5 as the last).
PROPERTIES_SUMMARY_MAX_CHARS = 1500
VM_ROOT = "/home/user/.cuw"
VM_PACKAGE = "cuw_app_ops"

# Windows that are part of the desktop, not of an app: GNOME's desktop-icons extension draws the icons in a window
# of its own (WM_CLASS gjs.Gjs, a title starting "@!", docs/VM.md section 5). No tool may name or focus them.
IGNORED_WINDOWS = ({"wm_class_prefix": "gjs.", "title_prefix": "@!"},)
_OP_NAME = re.compile(r"^[a-z][a-z0-9]*\.[a-z][a-z0-9_]*$")
_ARG_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
_JOB_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
_AUTH = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_CURRENT_AUTH = threading.local()   # the token of the request being served (``current_auth``)


def current_auth():
    """The harness's per-call token of the request this thread is serving, or None (a request without one: setup,
 tests, a world without desktop.app_ops.auth)."""
    return getattr(_CURRENT_AUTH, "token", None)


class OpError(Exception):
    """A failure the reply reports as ``error: {code, message}``; ``effect`` says what it left behind."""

    def __init__(self, code, message, effect="none", **extra):
        Exception.__init__(self, message)
        if code not in ERROR_CODES:
            code, message = "internal", "unknown error code %r: %s" % (code, message)
        if effect not in EFFECTS:
            effect = "unknown"
        self.code = code
        self.message = message
        self.effect = effect
        self.extra = extra


class OpSpec(object):
    """One registered op: its name, class, argument names and function."""

    __slots__ = ("name", "app", "verb", "cls", "args", "optional", "fn", "internal", "long_running", "module",
                 "doc")

    def __init__(self, name, cls, args, optional, fn, internal, long_running):
        self.name = name
        self.app, self.verb = name.split(".", 1)
        self.cls = cls
        self.args = tuple(args)
        self.optional = tuple(optional)
        self.fn = fn
        self.internal = bool(internal)
        self.long_running = bool(long_running)
        self.module = getattr(fn, "__module__", "") or ""
        doc = (getattr(fn, "__doc__", "") or "").strip()
        self.doc = doc.splitlines()[0].strip() if doc else ""

    def row(self):
        return {"name": self.name, "app": self.app, "verb": self.verb, "class": self.cls, "args": list(self.args),
                "optional": list(self.optional), "internal": self.internal, "long_running": self.long_running,
                "module": self.module.rsplit(".", 1)[-1], "doc": self.doc}


def _two_args(fn):
    """``fn(args, ctx)``; an op written as ``fn(args)`` is wrapped to take the context too."""
    try:
        params = [p for p in inspect.signature(fn).parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty]
        varargs = any(p.kind == p.VAR_POSITIONAL for p in inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return fn
    if len(params) == 1 and not varargs:
        def call(a, ctx):
            return fn(a)
        call.__wrapped__ = fn
        return call
    return fn


def running_receipt(summary, rid, poll_op, poll_args):
    """The receipt of a long-running op that has started: the agent sees the summary, the id and that it is
 running; the bridge reads ``detail.poll`` and calls that read op until its ``state`` is completed or failed."""
    return {"summary": summary, "id": rid, "state": "running",
            "_detail": {"poll": {"op": poll_op, "args": dict(poll_args)}}}


def job_receipt(jid, summary):
    """``running_receipt`` for a job started with ``ctx.start_job``: polled with ``core.job``."""
    return running_receipt(summary, jid, "core.job", {"id": jid})


class Context(object):
    """What an op gets besides its arguments."""

    def __init__(self, dispatcher, spec, request_id, t0):
        self.dispatcher = dispatcher
        self.op = spec.name
        self.app = spec.app
        self.request_id = request_id
        self.t0 = t0

    def budget_s(self):
        """Seconds the op may still use before /run_python's kill (start a job for anything longer)."""
        return max(0.0, OP_BUDGET_S - (time.time() - self.t0))

    def sh(self, argv, timeout=10.0, input_text=None):
        """Run a command; returns (return code, stdout, stderr) as text. Never raises for a non-zero exit."""
        return self.dispatcher.sh(argv, timeout=timeout, input_text=input_text)

    def start_job(self, kind, argv, cwd=None, env=None, outputs=None):
        return self.dispatcher.start_job(kind, argv, cwd=cwd, env=env, outputs=outputs)

    def spawn(self, argv):
        """Start a desktop program detached (it outlives this request), as a double-click does."""
        return self.dispatcher.spawn(argv)


def _spawn(argv):
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    try:
        p = subprocess.Popen(list(argv), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, env=env, close_fds=True, start_new_session=True)
    except OSError as e:
        raise OpError("unavailable", "could not start %s: %s" % (argv[0], e))
    return p.pid


def _sh(argv, timeout=10.0, input_text=None):
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    try:
        p = subprocess.run(list(argv), input=input_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, env=env, universal_newlines=True)
    except FileNotFoundError:
        raise OpError("unavailable", "%s is not installed in the VM" % argv[0])
    except subprocess.TimeoutExpired:
        raise OpError("timeout", "%s did not answer within %.0f s" % (argv[0], timeout), effect="unknown")
    return p.returncode, p.stdout, p.stderr


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _program(argv):
    if isinstance(argv, (list, tuple)) and argv:
        return os.path.basename(str(argv[0]))
    return str(argv).split()[0] if str(argv).strip() else "a command"


class _BudgetGuard(object):
    """While an op runs, every ``subprocess.run`` and ``subprocess.call`` (and so ``check_output`` and
 ``check_call``) in this process gets at most what is left of the op's budget as its timeout, and a command is not
 started with less than MIN_STEP_S left. So no op outlives OSWorld's 30 s kill, which would
 stop this Python and leave its child (an ``xdotool type``, an ffmpeg) running on its own while the reply says the
 op died. A command that runs out of the budget is stopped by ``subprocess`` itself (it kills the child). In the VM
 each request is its own process; in tests the originals are put back when the op ends."""

    NAMES = ("run", "call")

    def __init__(self, ctx, effect):
        self.ctx = ctx
        self.effect = effect
        self.saved = {}

    def _wrap(self, orig):
        guard = self

        def capped(*args, **kw):
            left = guard.ctx.budget_s()
            if left < MIN_STEP_S:
                raise OpError("timeout", "the action ran out of time before it could run %s" % _program(
                    args[0] if args else kw.get("args")), effect=guard.effect)
            t = kw.get("timeout")
            if t is None or t > left:
                kw["timeout"] = left
            return orig(*args, **kw)

        capped.__wrapped__ = orig
        return capped

    def __enter__(self):
        for name in self.NAMES:
            orig = getattr(subprocess, name)
            self.saved[name] = orig
            setattr(subprocess, name, self._wrap(orig))
        return self

    def __exit__(self, *exc):
        for name, orig in self.saved.items():
            setattr(subprocess, name, orig)
        return False


class Dispatcher(object):
    """An op registry plus the request loop. Module-level ``op``, ``run`` and friends use ``DEFAULT``; tests build
 their own with ``Dispatcher(autoload=False)``."""

    def __init__(self, autoload=True, lock_path=None, job_dir=None):
        self.ops = {}
        self.healers = {}
        self.path_providers = {}
        self.load_errors = {}
        self.loaded = not autoload
        self.lock_path = lock_path
        self.job_dir = job_dir
        self.sh = _sh
        self.spawn = _spawn
        self._tlock = threading.RLock()
        _register_builtins(self)

    # == registration
    def op(self, name, cls, args=(), optional=(), internal=False, long_running=False):
        """Decorator: register ``fn(args, ctx) -> dict`` as op ``name`` (``<app>.<verb>``)."""
        if not isinstance(name, str) or not _OP_NAME.match(name):
            raise ValueError("op name %r must be <app>.<verb>, lowercase" % (name,))
        if cls not in CLASSES:
            raise ValueError("op %s: class %r must be one of %s" % (name, cls, CLASSES))
        if isinstance(args, str) or isinstance(optional, str):
            raise ValueError("op %s: args and optional are lists of names" % name)
        names = list(args) + list(optional)
        bad = [n for n in names if not isinstance(n, str) or not _ARG_NAME.match(n)]
        if bad:
            raise ValueError("op %s: bad argument names %r" % (name, bad))
        if len(set(names)) != len(names):
            raise ValueError("op %s: an argument is named twice" % name)

        def register(fn):
            call = _two_args(fn)
            spec = OpSpec(name, cls, args, optional, fn, internal, long_running)
            spec.fn = call
            old = self.ops.get(name)
            old_fn = getattr(old.fn, "__wrapped__", old.fn) if old is not None else None
            if old is not None and (old.module, getattr(old_fn, "__qualname__", "")) != (
                    spec.module, getattr(fn, "__qualname__", "")):
                raise ValueError("op %s is registered twice (%s and %s)" % (name, old.module, spec.module))
            self.ops[name] = spec
            return fn

        return register

    def healer(self, app):
        """Decorator: ``fn(marker) -> dict`` repairs what a killed op of ``app`` left behind (open undo contexts,
 locked controllers). Called with the in-flight marker before the next op runs."""

        def register(fn):
            self.healers[app] = fn
            return fn

        return register

    def open_paths_provider(self, app):
        """Decorator: ``fn(ctx) -> [absolute paths]``, the files ``app`` has open now (for example LibreOffice's
 documents through UNO). ``open_file`` uses them to tell an open file from another folder's file of the same
 name, which a window title cannot."""

        def register(fn):
            self.path_providers[app] = fn
            return fn

        return register

    def open_paths(self, ctx):
        """Every file the apps with a provider say they have open, as normalized paths; None when no provider
 answered (none registered, or each one failed)."""
        out, answered = set(), False
        for app in sorted(self.path_providers):
            try:
                paths = self.path_providers[app](ctx)
            except Exception:  # a provider that cannot answer is no answer
                continue
            answered = True
            out.update(os.path.normpath(str(p)) for p in paths or () if str(p).startswith("/"))
        return out if answered else None

    def package_dir(self):
        return os.path.dirname(os.path.abspath(__file__))

    def app_module_names(self):
        """The sibling modules that register app ops: every ``*.py`` but ``__init__``, ``core`` and ``_*``."""
        out = []
        for fn in sorted(os.listdir(self.package_dir())):
            if fn.endswith(".py") and fn not in ("__init__.py", "core.py") and not fn.startswith(("_", "test")):
                out.append(fn[:-3])
        return out

    def load_apps(self, force=False):
        """Import every app module once; a module that fails to import is reported, never fatal."""
        if self.loaded and not force:
            return self.load_errors
        self.loaded = True
        pkg = __package__ or ""
        if pkg and "core" not in sys.modules:  # a module that wrote `import core` still joins this registry
            sys.modules["core"] = sys.modules[__name__]
        for name in self.app_module_names():
            try:
                importlib.import_module("." + name, pkg) if pkg else importlib.import_module(name)
                self.load_errors.pop(name, None)
            except Exception as e:  # an app module's bug must not take the other apps down
                self.load_errors[name] = "%s: %s" % (type(e).__name__, e)
        return self.load_errors

    # == the op table
    def table(self):
        return [self.ops[k].row() for k in sorted(self.ops)]

    def table_sha256(self):
        """A hash of the interface (names, classes, arguments, flags), not of docstrings or modules."""
        rows = [{k: r[k] for k in ("name", "class", "args", "optional", "internal", "long_running")}
                for r in self.table()]
        return hashlib.sha256(_canonical(rows).encode("ascii")).hexdigest()

    def apps(self):
        return sorted({s.app for s in self.ops.values()} - {"core", "desktop"})

    def missing_required(self):
        """App: the required verbs (locate, snapshot) it does not register."""
        out = {}
        for app in self.apps():
            miss = [v for v in REQUIRED_PER_APP if "%s.%s" % (app, v) not in self.ops]
            if miss:
                out[app] = miss
        return out

    # == lock and marker
    def _lock_path(self):
        return self.lock_path or LOCK_PATH

    def _marker_path(self):
        return self._lock_path() + ".inflight"

    def _acquire(self, wait_s, shared=False):
        """The VM lock: exclusive, or shared with other reads (``shared``)."""
        fd = os.open(self._lock_path(), os.O_CREAT | os.O_RDWR, 0o666)
        t0 = time.time()
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        while True:
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                return fd, (time.time() - t0) * 1000.0
            except (IOError, OSError):
                if time.time() - t0 >= wait_s:
                    os.close(fd)
                    raise OpError("busy", "the desktop was busy with another action for more than %.1f s" % wait_s)
                time.sleep(0.02)

    @staticmethod
    def _release(fd):
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def _marker_write(self, spec, request_id):
        with open(self._marker_path(), "w") as f:
            json.dump({"op": spec.name, "pid": os.getpid(), "t": time.time(), "id": request_id}, f)

    def marker(self):
        try:
            with open(self._marker_path()) as f:
                return json.load(f)
        except (IOError, OSError, ValueError):
            return None

    def _marker_clear(self):
        try:
            os.remove(self._marker_path())
        except OSError:
            pass

    def _heal(self, marker):
        """Run the killed op's app healer. The marker is cleared only when the healer ran clean (or the app has
 none); a healer that raised leaves it, says ``failed: true``, and the next request tries again."""
        app = str(marker.get("op", "")).split(".", 1)[0]
        rep = {"killed_op": marker, "healer": None}
        fn = self.healers.get(app)
        if fn is not None:
            try:
                rep["healer"] = fn(marker) or {}
            except Exception as e:
                rep["healer"] = {"error": "%s: %s" % (type(e).__name__, e)}
                rep["failed"] = True
                return rep
        self._marker_clear()
        return rep

    # == the request loop
    def run(self, req):
        """A JSON string (or a dict) in, one ASCII JSON line out. Never raises."""
        return json.dumps(self.handle(req), default=str, ensure_ascii=True)

    def handle(self, req):
        t0 = time.time()
        reply = {"ok": False, "status": "failed", "op": None, "id": None, "receipt": None, "error": None,
                 "effect": "none"}
        warnings = []
        spec, lock_fd = None, None
        with self._tlock:
            try:
                req = self._parse(req)
                reply["op"], reply["id"] = req["op"], req.get("id")
                _CURRENT_AUTH.token = req.get("auth")
                self.load_apps()
                spec = self._spec(req["op"])
                reply["op"] = spec.name
                args = self._check_args(spec, req.get("args"))
                wait_s = self._wait_s(req.get("lock_wait_s"))
                t_lock = time.time()
                lock_fd, lock_ms = self._acquire(wait_s, shared=spec.cls == "read")
                marker = self.marker()
                if marker is not None and spec.cls == "read":  # healing needs the lock to itself
                    self._release(lock_fd)
                    lock_fd = None
                    lock_fd, _ = self._acquire(max(0.0, wait_s - (time.time() - t_lock)))
                    marker = self.marker()
                reply["lock_wait_ms"] = round((time.time() - t_lock) * 1000.0, 1)
                if marker is not None:  # the previous op process died mid-op
                    reply["healed"] = self._heal(marker)
                    if reply["healed"].get("failed") and not spec.internal:
                        # the harness's own reads (ping, snapshot, locate, job) still answer, so a call can end and
                        # be collected; an agent's action does not run on a half-repaired app
                        raise OpError("unavailable", "the app could not be repaired after an interrupted action: %s"
                                      % reply["healed"]["healer"].get("error"), effect="none")
                if spec.cls == "mutating":
                    self._marker_write(spec, reply["id"])
                ctx = Context(self, spec, reply["id"], t0)
                try:
                    with _BudgetGuard(ctx, "none" if spec.cls == "read" else "unknown"):
                        result = spec.fn(args, ctx)
                except OpError:
                    raise
                except subprocess.TimeoutExpired as e:
                    raise OpError("timeout", "%s did not finish within %.0f s" % (_program(e.cmd), e.timeout or 0),
                                  effect="none" if spec.cls == "read" else "unknown")
                except Exception as e:
                    code = getattr(e, "code", None)
                    if isinstance(code, str) and code in ERROR_CODES:  # an app module's own error class
                        raise OpError(code, str(getattr(e, "message", None) or e),
                                      effect=getattr(e, "effect", "none"))
                    if isinstance(code, str):  # a code the dispatcher does not know: said, not hidden
                        warnings.append("%s raised code %r, not one of the dispatcher's codes" % (spec.name, code))
                        raise OpError("internal", "%s (code %s): %s" % (type(e).__name__, code,
                                                                       getattr(e, "message", None) or e),
                                      effect=getattr(e, "effect", "none" if spec.cls == "read" else "unknown"))
                    raise OpError("internal", "%s: %s" % (type(e).__name__, e),
                                  effect="none" if spec.cls == "read" else "unknown")
                finally:
                    if spec.cls == "mutating":
                        self._marker_clear()
                receipt, detail = self._shape(spec, result, warnings)
                reply.update(ok=True, status="completed", receipt=receipt,
                             effect="none" if spec.cls == "read" else "applied")
                if detail is not None:
                    reply["detail"] = detail
            except OpError as e:
                reply["status"] = "busy" if e.code == "busy" else "failed"
                reply["error"] = {"code": e.code, "message": e.message}
                reply["effect"] = e.effect
                if e.extra:
                    reply["error"].update(e.extra)
            except Exception as e:  # a dispatcher bug: still one JSON line
                reply["error"] = {"code": "internal", "message": "%s: %s" % (type(e).__name__, e)}
                reply["effect"] = "unknown" if spec is not None and spec.cls != "read" else "none"
            finally:
                _CURRENT_AUTH.token = None
                if lock_fd is not None:
                    self._release(lock_fd)
        if warnings:
            reply["warnings"] = warnings
        reply["version"] = VERSION
        reply["ms"] = round((time.time() - t0) * 1000.0, 1)
        return reply

    @staticmethod
    def _parse(req):
        if isinstance(req, (bytes, bytearray)):
            req = req.decode("utf-8")
        if isinstance(req, str):
            try:
                req = json.loads(req)
            except ValueError as e:
                raise OpError("bad_request", "the request is not JSON: %s" % e)
        if not isinstance(req, dict):
            raise OpError("bad_request", "the request must be a JSON object")
        extra = sorted(set(req) - set(REQUEST_KEYS))
        if extra:
            raise OpError("bad_request", "unknown request keys %s; a request has %s" % (extra, list(REQUEST_KEYS)))
        if not isinstance(req.get("op"), str) or not req["op"]:
            raise OpError("bad_request", "the request names no op")
        if req.get("auth") is not None and (not isinstance(req["auth"], str) or not _AUTH.match(req["auth"])):
            raise OpError("bad_request", "auth must be a token of 16 to 128 letters, digits, - or _")
        return req

    def _spec(self, name):
        if name == "ping":
            name = "core.ping"
        spec = self.ops.get(name)
        if spec is None:
            app = name.split(".", 1)[0]
            known = sorted(k for k in self.ops if k.startswith(app + "."))
            hint = ("; %s ops: %s" % (app, ", ".join(known))) if known else "; apps: %s" % ", ".join(self.apps())
            err = self.load_errors.get(app) or next((v for k, v in self.load_errors.items() if app in k), None)
            raise OpError("unknown_op", "unknown op %r%s%s" % (name, hint, (" (module failed to load: %s)" % err)
                                                                   if err else ""))
        return spec

    @staticmethod
    def _check_args(spec, args):
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise OpError("bad_argument", "%s: args must be an object" % spec.name)
        missing = [k for k in spec.args if k not in args]
        if missing:
            raise OpError("bad_argument", "%s: missing argument(s): %s" % (spec.name, ", ".join(missing)))
        unknown = sorted(set(args) - set(spec.args) - set(spec.optional))
        if unknown:
            raise OpError("bad_argument", "%s: unknown argument(s): %s; it takes %s" % (
                spec.name, ", ".join(unknown), ", ".join(list(spec.args) + list(spec.optional)) or "none"))
        return dict(args)

    @staticmethod
    def _wait_s(v):
        if v is None:
            return DEFAULT_LOCK_WAIT_S
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= MAX_LOCK_WAIT_S:
            raise OpError("bad_request", "lock_wait_s must be a number from 0 to %.0f" % MAX_LOCK_WAIT_S)
        return float(v)

    @staticmethod
    def _shape(spec, result, warnings):
        if result is None:
            result = {}
        if not isinstance(result, dict):
            result = {"summary": str(result)}
        result = dict(result)
        detail = result.pop("_detail", None)
        summary = result.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            result["summary"] = "%s done." % spec.name
        if not spec.internal:
            cap = PROPERTIES_SUMMARY_MAX_CHARS if spec.name.endswith(".properties") else SUMMARY_MAX_CHARS
            if len(result["summary"]) > cap:
                result["summary"] = result["summary"][:cap - 3] + "..."
                warnings.append("summary_trimmed")
            size = len(json.dumps(result, default=str, ensure_ascii=True))
            if size > RECEIPT_MAX_CHARS + (cap - SUMMARY_MAX_CHARS):
                keep = {"summary": result["summary"]}
                if "id" in result:
                    keep["id"] = result["id"]
                warnings.append("receipt_trimmed: %d characters, more than %d; a receipt says what was done, "
                                "the rest goes under _detail" % (size, RECEIPT_MAX_CHARS))
                result = keep
        return result, detail

    # == jobs (work longer than /run_python allows)
    def _job_dir(self):
        return self.job_dir or JOB_DIR

    def start_job(self, kind, argv, cwd=None, env=None, outputs=None):
        """Start ``argv`` detached (its own session, outliving this process); returns the job id. Its exit code
 lands in ``<job_dir>/<id>.rc`` and its output in ``<id>.log``."""
        if not argv or not all(isinstance(a, str) for a in argv):
            raise OpError("internal", "a job's argv is a non-empty list of strings")
        d = self._job_dir()
        if not os.path.isdir(d):
            os.makedirs(d)
        slug = re.sub(r"[^a-z0-9]+", "-", str(kind).lower()).strip("-")[:40] or "job"
        jid = "%s-%s" % (slug, uuid.uuid4().hex[:10])
        base = os.path.join(d, jid)
        script = '"$@"; rc=$?; echo $rc > "$0.rc.tmp"; mv "$0.rc.tmp" "$0.rc"'
        with open(base + ".log", "wb") as log:
            try:
                p = subprocess.Popen(["/bin/sh", "-c", script, base] + list(argv), stdout=log,
                                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=cwd, env=env,
                                     close_fds=True, start_new_session=True)
            except OSError as e:
                raise OpError("unavailable", "could not start %s: %s" % (argv[0], e))
        meta = {"id": jid, "kind": kind, "argv": list(argv), "pid": p.pid, "started": time.time(),
                "outputs": list(outputs or [])}
        with open(base + ".json", "w") as f:
            json.dump(meta, f)
        return jid

    def job(self, jid):
        """A job's state: running, completed (exit 0), failed (other exit), cancelled or lost (died unrecorded)."""
        if not isinstance(jid, str) or not _JOB_ID.match(jid):
            raise OpError("bad_argument", "bad job id %r" % (jid,))
        base = os.path.join(self._job_dir(), jid)
        try:
            with open(base + ".json") as f:
                meta = json.load(f)
        except (IOError, OSError, ValueError):
            raise OpError("not_found", "no job %s" % jid)
        out = {"id": jid, "kind": meta.get("kind"), "elapsed_s": round(time.time() - meta["started"], 2),
               "outputs": meta.get("outputs", [])}
        rc = None
        try:
            with open(base + ".rc") as f:
                rc = int(f.read().strip())
        except (IOError, OSError, ValueError):
            pass
        if os.path.exists(base + ".cancelled"):
            out["state"] = "cancelled"
        elif os.path.exists(base + ".cancelling"):   # stop asked; cancelled only once no process of it is left
            if _group_alive(meta.get("pid")):
                out["state"] = "stopping"
            else:
                _touch(base + ".cancelled")
                out["state"] = "cancelled"
        elif rc is not None:
            out["state"] = "completed" if rc == 0 else "failed"
            out["rc"] = rc
        elif _alive(meta.get("pid")):
            out["state"] = "running"
        else:
            out["state"] = "lost"
        if out["state"] in ("failed", "lost"):
            out["log_tail"] = _tail(base + ".log", 400)  # for the harness's logs, never for the agent
        return out

    def jobs(self):
        d = self._job_dir()
        if not os.path.isdir(d):
            return []
        ids = sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json"))
        return [self.job(j) for j in ids if _JOB_ID.match(j)]

    def cancel_job(self, jid, term_wait_s=None, kill_wait_s=None):
        """Stop a running job and every process of its group: SIGTERM, up to CANCEL_TERM_WAIT_S for the group to be
 gone, then SIGKILL and up to CANCEL_KILL_WAIT_S more. The job reads ``cancelled`` only when no process of
 the group is left, else ``stopping``. The job was started in its own session, so its group id is its pid."""
        st = self.job(jid)
        if st["state"] not in ("running", "stopping"):
            return st
        base = os.path.join(self._job_dir(), jid)
        with open(base + ".json") as f:
            pid = json.load(f).get("pid")
        _touch(base + ".cancelling")
        term_wait_s = CANCEL_TERM_WAIT_S if term_wait_s is None else term_wait_s
        kill_wait_s = CANCEL_KILL_WAIT_S if kill_wait_s is None else kill_wait_s
        for sig, wait_s in ((signal.SIGTERM, term_wait_s), (signal.SIGKILL, kill_wait_s)):
            try:
                os.killpg(pid, sig)
            except (OSError, TypeError):
                pass
            deadline = time.time() + wait_s
            while _group_alive(pid) and time.time() < deadline:
                time.sleep(0.05)
            if not _group_alive(pid):
                break
        return self.job(jid)


def _touch(path):
    open(path, "a").close()


def _group_alive(pgid):
    """Whether any live (not zombie) process is in process group ``pgid`` (read from /proc; ``killpg(pgid, 0)``
 where /proc is not there)."""
    if not isinstance(pgid, int) or pgid <= 0:
        return False
    if not os.path.isdir("/proc/self"):
        try:
            os.killpg(pgid, 0)
            return True
        except OSError:
            return False
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % name) as f:
                rest = f.read().rsplit(") ", 1)[1].split()
        except (IOError, OSError, IndexError):
            continue
        # after the command: state, ppid, pgrp
        if len(rest) > 2 and rest[2] == str(pgid) and rest[0] != "Z":
            return True
    return False


def _alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # a zombie (exited, not yet reaped) is not running
        with open("/proc/%d/stat" % pid) as f:
            return f.read().split(") ", 1)[1][:1] != "Z"
    except (IOError, OSError, IndexError):
        return True


def _tail(path, n):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - n))
            return f.read().decode("utf-8", "replace")
    except (IOError, OSError):
        return ""


# == built-in ops: core.* and desktop.*
def _parse_wmctrl(text):
    """``wmctrl -l -x -p -G`` lines: id, desktop, pid, x, y, w, h, wm_class, host, title."""
    out = []
    for line in text.splitlines():
        parts = line.split(None, 9)
        if len(parts) < 9:
            continue
        try:
            wid = int(parts[0], 16)
            desk, pid = int(parts[1]), int(parts[2])
            x, y, w, h = (int(v) for v in parts[3:7])
        except ValueError:
            continue
        out.append({"id": wid, "desktop": desk, "pid": pid, "rect": [x, y, x + w, y + h], "wm_class": parts[7],
                    "title": parts[9] if len(parts) > 9 else ""})
    return out


def _ignored(w):
    cls, title = str(w.get("wm_class", "")).lower(), str(w.get("title", ""))
    return any(cls.startswith(i["wm_class_prefix"]) and title.startswith(i["title_prefix"]) for i in IGNORED_WINDOWS)


def _windows(ctx):
    rc, out, err = ctx.sh(["wmctrl", "-l", "-x", "-p", "-G"], timeout=5.0)
    if rc != 0:
        raise OpError("unavailable", "wmctrl could not list the windows: %s" % (err.strip() or rc))
    # desktop -1: the desktop itself and docks; and the desktop-icons window
    wins = [w for w in _parse_wmctrl(out) if w["desktop"] >= 0 and not _ignored(w)]
    active = _active_window(ctx)
    for w in wins:
        w["active"] = w["id"] == active
    return wins


def _active_window(ctx):
    try:
        rc, out, _ = ctx.sh(["xprop", "-root", "_NET_ACTIVE_WINDOW"], timeout=3.0)
    except OpError:
        return None
    m = re.search(r"#\s*(0x[0-9a-fA-F]+)", out or "")
    return int(m.group(1), 16) if rc == 0 and m else None


def _class_match(wm_class, wanted):
    """WM_CLASS is ``res_name.res_class`` (either may hold dots): a wanted value matches either half or the whole."""
    full = str(wm_class).lower()
    for c in wanted:
        c = str(c).lower()
        if c and (c == full or full.startswith(c + ".") or full.endswith("." + c)):
            return True
    return False


def match_windows(wins, query, aliases=None):
    """The windows ``query`` names: an exact title, else an app name from ``aliases`` (name: {title_match,
 wm_class, main_role?, startup_titles?}), else a part of a title (case-insensitive)."""
    return match_windows_by(wins, query, aliases)[0]


def match_windows_by(wins, query, aliases=None):
    """``match_windows`` plus how it matched: (windows, the alias spec when the query is an app's name, else None)."""
    q = " ".join(str(query).split()).lower()
    if not q:
        raise OpError("bad_argument", "name the window")
    exact = [w for w in wins if " ".join(w["title"].split()).lower() == q]
    if exact:
        return exact, None
    for name, spec in (aliases or {}).items():
        if str(name).lower() != q:
            continue
        spec = spec or {}
        splash = [t.lower() for t in spec.get("startup_titles") or [] if t]
        pool = [w for w in wins if not any(t in w["title"].lower() for t in splash)]
        titles = [t.lower() for t in spec.get("title_match") or [] if t]
        by_title = [w for w in pool if any(t in w["title"].lower() for t in titles)]
        if by_title:  # a title match first: an app's dialogs share its WM_CLASS
            return by_title, spec
        classes = spec.get("wm_class") or []
        return [w for w in pool if classes and _class_match(w["wm_class"], classes)], spec
    return [w for w in wins if q in w["title"].lower()], None


_ROLE = re.compile(r'^WM_WINDOW_ROLE\(STRING\) = "(.*)"', re.M)
_TRANSIENT = re.compile(r"^WM_TRANSIENT_FOR\(WINDOW\): window id # (0x[0-9a-fA-F]+)", re.M)


def _window_props(ctx, wid):
    """A window's WM_WINDOW_ROLE (or None) and whether it is a transient (a dialog of another window)."""
    try:
        rc, out, _ = ctx.sh(["xprop", "-id", "0x%08x" % wid, "WM_WINDOW_ROLE", "WM_TRANSIENT_FOR"], timeout=3.0)
    except OpError:
        return None, False
    if rc != 0:
        return None, False
    role = _ROLE.search(out or "")
    return (role.group(1) if role else None), bool(_TRANSIENT.search(out or ""))


def _stacking(ctx):
    """Window ids, bottom to top (_NET_CLIENT_LIST_STACKING); empty when the window manager does not say."""
    try:
        rc, out, _ = ctx.sh(["xprop", "-root", "_NET_CLIENT_LIST_STACKING"], timeout=3.0)
    except OpError:
        return []
    if rc != 0 or "#" not in (out or ""):
        return []
    return [int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]+", out.split("#", 1)[1])]


def app_main_window(ctx, found, spec):
    """Among several windows of the app the agent named, the one clicking the app's dock icon brings forward: not a
 dialog (transient), the app's main window when ``spec`` has ``main_role``, then the one in front most recently.
 Returns the narrowed list (one window unless nothing tells them apart)."""
    if len(found) < 2:
        return found
    props = dict((w["id"], _window_props(ctx, w["id"])) for w in found)
    cands = [w for w in found if not props[w["id"]][1]] or found
    roles = [r for r in (spec or {}).get("main_role") or [] if r]
    if roles:
        cands = [w for w in cands if props[w["id"]][0] in roles] or cands
    if len(cands) > 1:
        order = _stacking(ctx)
        ranked = [w for w in cands if w["id"] in order]
        if ranked:
            cands = [max(ranked, key=lambda w: order.index(w["id"]))]
    return cands


def _true_rect(ctx, w):
    """A window's rectangle [x0, y0, x1, y1] as it looks on screen. wmctrl's geometry doubles the frame offset under
 GNOME Shell (the owner measured it), so this reads xwininfo's absolute position and takes off GTK's invisible shadow
 (_GTK_FRAME_EXTENTS) or adds the window manager's frame (_NET_FRAME_EXTENTS). wmctrl's rectangle when unreadable."""
    wid = "0x%08x" % w["id"]
    try:
        rc, out, _ = ctx.sh(["xwininfo", "-id", wid], timeout=3.0)
        if rc != 0:
            return w["rect"]
        vals = []
        for name in ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height"):
            m = re.search(r"^\s*%s:\s*(-?\d+)" % re.escape(name), out or "", re.M)
            if not m:
                return w["rect"]
            vals.append(int(m.group(1)))
        x, y, ww, hh = vals
        rc, out, _ = ctx.sh(["xprop", "-id", wid, "_GTK_FRAME_EXTENTS", "_NET_FRAME_EXTENTS"], timeout=3.0)
    except OpError:
        return w["rect"]
    ext = {}
    for line in (out or "").splitlines():
        m = re.match(r"^(_GTK_FRAME_EXTENTS|_NET_FRAME_EXTENTS)\(CARDINAL\) = (\d+), (\d+), (\d+), (\d+)", line)
        if m:
            ext[m.group(1)] = [int(v) for v in m.groups()[1:]]
    if "_GTK_FRAME_EXTENTS" in ext:
        l, r, t, b = ext["_GTK_FRAME_EXTENTS"]
        x, y, ww, hh = x + l, y + t, ww - l - r, hh - t - b
    elif "_NET_FRAME_EXTENTS" in ext:
        l, r, t, b = ext["_NET_FRAME_EXTENTS"]
        x, y, ww, hh = x - l, y - t, ww + l + r, hh + t + b
    return [x, y, x + ww, y + hh]


def _bring_to_front(ctx, w, wait_s=1.5):
    rc, _, err = ctx.sh(["wmctrl", "-i", "-a", "0x%08x" % w["id"]], timeout=5.0)
    if rc != 0:
        raise OpError("app_error", "the window manager refused: %s" % (err.strip() or rc))
    deadline = time.time() + wait_s
    while _active_window(ctx) != w["id"]:
        if time.time() > deadline:
            raise OpError("app_error", "the window did not come to the front", effect="unknown")
        time.sleep(0.1)


ACTIVATE_GRACE_S = 3.0   # open_file: an already open window that came to the front this long after the launch
_TITLE_TAIL = re.compile(r"^(?:$|\s+[-:|(\u2013\u2014]|\s*\()")


def title_names_file(title, base):
    """Whether a window title shows the file ``base`` as its document: the whole title, or the title starting with
 the name and then the app's separator ("orders.xlsx - LibreOffice Calc", "notes.txt (~/Documents) - gedit"),
 a leading * (unsaved) allowed. Never a part of another name: "data.xlsx" does not show "a.xlsx"."""
    t = " ".join(str(title).split()).lower().lstrip("*").strip()
    b = str(base).lower()
    return bool(b) and t.startswith(b) and bool(_TITLE_TAIL.match(t[len(b):]))


PROGRAM_EXTENSIONS = ("desktop", "sh", "bash", "py", "pl", "run", "bin", "appimage", "exe", "jar", "deb")


def _register_builtins(d):
    @d.op("core.ping", "read", internal=True)
    def ping(a, ctx):
        """The dispatcher's version, the op table's hash, the apps and any module that failed to load."""
        return {"summary": "%s, %d ops, apps %s." % (VERSION, len(d.ops), ", ".join(d.apps()) or "none"),
                "version": VERSION, "protocol": PROTOCOL, "python": sys.version.split()[0],
                "table_sha256": d.table_sha256(), "ops": len(d.ops), "apps": d.apps(),
                "load_errors": dict(d.load_errors), "missing_required": d.missing_required(),
                "lock_path": d._lock_path(), "pid": os.getpid()}

    @d.op("core.ops", "read", internal=True)
    def ops(a, ctx):
        """The op table, to check against the one exported on the host."""
        return {"summary": "%d ops." % len(d.ops), "table_sha256": d.table_sha256(), "ops": d.table()}

    @d.op("core.job", "read", args=["id"], internal=True)
    def job(a, ctx):
        """The state of a job a long-running op started."""
        st = d.job(a["id"])
        st["summary"] = "Job %s is %s." % (st["id"], st["state"])
        return st

    @d.op("core.jobs", "read", internal=True)
    def jobs(a, ctx):
        """Every job in the job folder."""
        js = d.jobs()
        return {"summary": "%d jobs." % len(js), "jobs": js}

    @d.op("core.cancel_job", "mutating", args=["id"], internal=True)
    def cancel_job(a, ctx):
        """Stop a running job (its process group gets SIGTERM)."""
        st = d.cancel_job(a["id"])
        st["summary"] = "Job %s is %s." % (st["id"], st["state"])
        return st

    @d.op("desktop.focus_window", "view", args=["window"], optional=["aliases"])
    def focus_window(a, ctx):
        """Bring the window the agent names to the front (the focus_window tool)."""
        if not isinstance(a["window"], str):
            raise OpError("bad_argument", "window is a name")
        aliases = a.get("aliases") or {}
        if not isinstance(aliases, dict):
            raise OpError("bad_argument", "aliases is an object")
        found, spec = match_windows_by(_windows(ctx), a["window"], aliases)
        if spec is not None:  # the app's name: its main window, as a dock click picks it
            found = app_main_window(ctx, found, spec)
        if not found:
            raise OpError("not_found", "no open window matches %r" % a["window"])
        if len(found) > 1:
            raise OpError("ambiguous", "%d open windows match %r" % (len(found), a["window"]))
        w = found[0]
        _bring_to_front(ctx, w)
        # the receipt names no title: a title is screen content (a page's title, a file name); the harness gets it
        return {"summary": "The window is in front.", "_detail": {"window": w["title"], "id": w["id"]}}

    @d.op("desktop.windows", "read", internal=True)
    def windows(a, ctx):
        """The open windows (title, WM_CLASS, rectangle, which is in front), for setup and the state probe."""
        ws = _windows(ctx)
        return {"summary": "%d windows." % len(ws), "windows": ws}

    @d.op("desktop.locate", "read", args=["anchor"], internal=True)
    def locate(a, ctx):
        """A window's screen rectangle: anchor {window: <name>}, matched as focus_window matches."""
        anchor = a["anchor"]
        if not isinstance(anchor, dict) or not isinstance(anchor.get("window"), str):
            raise OpError("bad_argument", "desktop.locate takes anchor {window: <name>}")
        found, spec = match_windows_by(_windows(ctx), anchor["window"], anchor.get("aliases"))
        if spec is not None:
            found = app_main_window(ctx, found, spec)
        if len(found) != 1:
            raise OpError("not_found" if not found else "ambiguous", "%d windows match %r" % (
                len(found), anchor["window"]))
        return {"summary": "Located %s." % found[0]["title"], "rect": _true_rect(ctx, found[0]), "visible": True,
                "window": found[0]["title"], "wmctrl_rect": found[0]["rect"]}

    @d.op("desktop.open_file", "view", args=["path"], optional=["launch", "wait_s"])
    def open_file(a, ctx):
        """Open a file in its app, as a double-click does (the open_file tool); its window comes to the front."""
        path = a["path"]
        if not isinstance(path, str) or not path.startswith("/"):
            raise OpError("bad_argument", "path is the file's full path, starting with /")
        path = os.path.normpath(path)
        base = os.path.basename(path)
        if not os.path.exists(path):
            raise OpError("not_found", "there is no file at %s" % path)
        if os.path.isdir(path):
            raise OpError("bad_argument", "%s is a folder; open_file opens files" % path)
        ext = base.rsplit(".", 1)[1].lower() if "." in base.strip(".") else ""
        launch = a.get("launch")
        if launch is not None:   # the bridge's map from the scenario's apps: extension -> launch command
            if not isinstance(launch, dict):
                raise OpError("bad_argument", "launch is an object of extension: command")
            tpl = launch.get(ext)
            if not isinstance(tpl, str) or "{path}" not in tpl:
                raise OpError("bad_argument", "no app on this desktop opens %s files" % (
                    ".%s" % ext if ext else "extensionless"))
            argv = ["/bin/sh", "-c", tpl.replace("{path}", shlex.quote(path))]
        else:                    # no map (a test, or a call without the bridge): the desktop's own choice
            if ext in PROGRAM_EXTENSIONS or os.access(path, os.X_OK):
                raise OpError("bad_argument", "open_file opens documents and media, not programs")
            argv = ["xdg-open", path]
        wait_s = a.get("wait_s", 15.0)
        if isinstance(wait_s, bool) or not isinstance(wait_s, (int, float)) or not 0 <= wait_s <= 20:
            raise OpError("bad_argument", "wait_s is a number of seconds from 0 to 20")
        before = _windows(ctx)
        already = [w for w in before if title_names_file(w["title"], base)]
        if already:
            open_now = d.open_paths(ctx)
            if open_now is not None and path in open_now:   # an app says this very file is open
                w = app_main_window(ctx, already, {}) if len(already) > 1 else already
                _bring_to_front(ctx, w[0])
                return {"summary": "The file was already open; its window is in front.",
                        "_detail": {"window": w[0]["title"], "already_open": True}}
            # a window shows the name, but it may be another folder's file of the same name:
            # open it anyway; an app that has this very file open brings that window forward itself
        old_ids = set(w["id"] for w in before)
        pid = ctx.spawn(argv)
        t_spawn = time.time()
        deadline = t_spawn + min(float(wait_s), max(0.0, ctx.budget_s() - 3.0))
        while True:
            wins = _windows(ctx)
            new = [w for w in wins if w["id"] not in old_ids and title_names_file(w["title"], base)]
            if new:
                try:
                    _bring_to_front(ctx, new[0])
                except OpError:   # the app usually raises it itself; a refusal here is not a failed open
                    pass
                return {"summary": "Opened the file.", "_detail": {"window": new[0]["title"], "pid": pid}}
            front = [w for w in wins if w.get("active") and w["id"] in old_ids and title_names_file(w["title"], base)]
            if front and time.time() - t_spawn >= ACTIVATE_GRACE_S:   # the app brought its open window forward
                return {"summary": "The file's window is in front.",
                        "_detail": {"window": front[0]["title"], "pid": pid, "already_open": "by its title"}}
            if time.time() >= deadline:
                return {"summary": "Asked the desktop to open the file; its window has not appeared yet.",
                        "_detail": {"window": None, "pid": pid}}
            time.sleep(0.3)

    @d.op("desktop.snapshot", "read", internal=True)
    def snapshot(a, ctx):
        """The desktop's state for the checker: the windows and the one in front."""
        ws = _windows(ctx)
        front = next((w["title"] for w in ws if w.get("active")), None)
        return {"summary": "%d windows, %s in front." % (len(ws), front), "windows": ws, "front": front}


# public names for app modules: the window in front, and bringing a window there
active_window = _active_window
bring_to_front = _bring_to_front


# == the module-level dispatcher
DEFAULT = Dispatcher()
op = DEFAULT.op
healer = DEFAULT.healer
open_paths_provider = DEFAULT.open_paths_provider


def run(req):
    """The VM entry point: a JSON request in, one ASCII JSON line out."""
    return DEFAULT.run(req)


def load_apps(force=False):
    return DEFAULT.load_apps(force=force)


def op_table():
    DEFAULT.load_apps()
    return DEFAULT.table()


# == host helpers (no VM needed)
def run_python_code(request, vm_root=VM_ROOT, package=VM_PACKAGE):
    """The code string the host posts to OSWorld's /run_python for one request."""
    if isinstance(request, dict):
        request = json.dumps(request, ensure_ascii=True)
    return "import sys; sys.path.insert(0, %r); from %s import core; print(core.run(%r))" % (
        vm_root, package, request)


def parse_reply(output):
    """The reply in /run_python's output: the last line that parses as a JSON object with a status."""
    for line in reversed(str(output or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict) and "status" in obj:
                return obj
    return {"ok": False, "status": "failed", "receipt": None, "effect": "unknown",
            "error": {"code": "internal", "message": "no reply line in the output: %r" % str(output)[-300:]}}


def main(argv):
    if len(argv) < 2:
        print(json.dumps({"ok": False, "status": "failed", "error": {
            "code": "bad_request", "message": "usage: core.py '<json>' | -"}}))
        return 2
    payload = sys.stdin.read() if argv[1] == "-" else argv[1]
    if __package__:
        out = run(payload)
    else:  # run as a script: import the package this file sits in, so the app modules' relative imports work
        here = os.path.dirname(os.path.abspath(__file__))
        sys.path.insert(0, os.path.dirname(here))
        pkg_core = importlib.import_module("%s.core" % os.path.basename(here))
        out = pkg_core.run(payload)
    print(out)
    return 0 if json.loads(out).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
