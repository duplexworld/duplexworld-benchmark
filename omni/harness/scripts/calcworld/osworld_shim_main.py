# OSWorld-venv subprocess shim, DesktopEnv reset and unmodified compare_table grading (C-36)
"""The OSWorld side of the CalcWorld shim (harness C-36; RV7 A-6, A-24).

Run with OSWorld's own interpreter and the OSWorld checkout on ``PYTHONPATH``, once per tau2 process:

 PYTHONPATH=<osworld root> <osworld venv>/bin/python -s -u scripts/calcworld/osworld_shim_main.py

The tau2 process never imports ``desktop_env``; it speaks to this script through JSON lines. Each request
is one JSON object on stdin, each reply one JSON object on stdout, echoing the request's ``id``:

| cmd | input | does | output |
|---|---|---|---|
| ``start`` | ``provider_name, os_type, action_space, require_a11y_tree, headless, path_to_vm?`` | builds ``DesktopEnv`` once for the process | ``ok, pid`` |
| ``reset`` | ``sidecar_path`` (absolute, every local path in it absolute) | marker write, ``DesktopEnv.reset(task_config=sidecar)``, marker check | ``ok, host, port, base_url, t_reset_s, setup_ok, marker_absent, log_tail`` |
| ``evaluate`` | ``result_path, expected_path, rules, seed, sha_pre, sha_post, diagnostics_path, pre_path?, input_path?`` | ``compare_table`` officially and once per rule, then ``diagnostics.diagnose`` (save keys by content when ``pre_path`` is given) | ``ok, official, rules[], diagnostics, versions`` |
| ``stop`` | none | closes the env, then the process exits | ``ok`` |

Rules this script keeps:

- ``compare_table`` is imported unmodified, the way ``fixtures/validate_gold.py`` does it: namespace
 stubs for ``desktop_env``, ``desktop_env.evaluators``, ``.metrics`` and ``.getters`` (R2 Section 4.1),
 so grading never imports DesktopEnv, playwright or the providers. Once ``start`` has imported the real
 package, the same unmodified ``table.py`` is taken from it.
- ``DesktopEnv.step``, ``DesktopEnv.evaluate``, ``PythonController`` and ``gemini_action_parser`` are
 never called (R1 Section 8).
- stdout carries replies only: the real fd 1 is kept for replies and fd 1 is pointed at stderr, so
 anything OSWorld prints goes to stderr.
- Reset marker (RV7 A-24): before the reset a file is written into the VM and the env is marked used,
 so DesktopEnv reverts it; after the reset that file must be gone.
"""

from __future__ import annotations

import collections
import hashlib
import importlib.util
import json
import logging
import os
import signal
import subprocess
import sys
import time
import traceback
import types
import uuid
from typing import Any, Callable, Optional

PROTOCOL = "calcworld-osworld-shim-1"
# equal to tau2.domains.calc.vm.compiler.RESET_MARKER_PATH (a test pins it; this script cannot import tau2)
RESET_MARKER_PATH = "/home/user/.calcworld_reset_marker"
# the C-8 /execute prefix for the marker commands: the server-side process exits before our timeout
MARKER_PREFIX = ["timeout", "-k", "0.5", "4.0"]
MARKER_HTTP_TIMEOUT_S = 10.0
LOG_TAIL_LINES = 80
START_KEYS = (
    "provider_name",
    "os_type",
    "action_space",
    "require_a11y_tree",
    "headless",
    "path_to_vm",
)
_STUBS = [
    ("desktop_env", "desktop_env"),
    ("desktop_env.evaluators", "desktop_env/evaluators"),
    ("desktop_env.evaluators.metrics", "desktop_env/evaluators/metrics"),
    ("desktop_env.evaluators.getters", "desktop_env/evaluators/getters"),
]
TABLE_REL = os.path.join("desktop_env", "evaluators", "metrics", "table.py")


class _TailHandler(logging.Handler):
    """Keeps the last log lines so a reset reply can carry its log tail."""

    def __init__(self, maxlen: int = 400) -> None:
        super().__init__(level=logging.INFO)
        self.lines: collections.deque[str] = collections.deque(maxlen=maxlen)
        self.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.lines.append(self.format(record))
        except (
            Exception
        ):  # a log line that cannot be formatted must not break a command
            pass

    def mark(self) -> int:
        return len(self.lines)


class ShimState:
    """Process state: the one DesktopEnv, the compare_table import and the log tail."""

    def __init__(self, tail: Optional[_TailHandler] = None) -> None:
        self.env: Any = None
        self.start_params: Optional[dict[str, Any]] = None
        self.compare_table: Optional[Callable[..., Any]] = None
        self.import_mode: Optional[str] = None
        self.osworld_root: Optional[str] = None
        self.tail = tail or _TailHandler()
        self._diag_modules: dict[str, types.ModuleType] = {}


# ---------------------------------------------------------------------------- OSWorld code location
def _has_table(root: str) -> bool:
    return os.path.isfile(os.path.join(root, TABLE_REL))


def resolve_osworld_root(req: dict[str, Any]) -> str:
    """The OSWorld checkout: request field, then $CALC_OSWORLD_ROOT, $OSWORLD_ROOT, then sys.path."""
    for cand in (
        req.get("osworld_root"),
        os.environ.get("CALC_OSWORLD_ROOT"),
        os.environ.get("OSWORLD_ROOT"),
    ):
        if cand and _has_table(os.path.abspath(cand)):
            return os.path.abspath(cand)
    for entry in sys.path:
        if entry and _has_table(os.path.abspath(entry)):
            return os.path.abspath(entry)
    raise FileNotFoundError(
        "OSWorld checkout not found (osworld_root, $CALC_OSWORLD_ROOT, $OSWORLD_ROOT or PYTHONPATH must "
        "hold %s)" % TABLE_REL
    )


def _purge_desktop_env_stubs() -> None:
    """Drop the namespace stubs before the real package is imported for DesktopEnv (its
 _set_evaluator_info needs the real metrics package)."""
    top = sys.modules.get("desktop_env")
    if top is not None and getattr(top, "_calcworld_stub", False):
        for name in [
            n for n in sys.modules if n == "desktop_env" or n.startswith("desktop_env.")
        ]:
            del sys.modules[name]


def import_compare_table(state: ShimState, req: dict[str, Any]) -> Callable[..., Any]:
    """OSWorld's ``compare_table``, unmodified (fixtures/validate_gold.py import, R2 Section 4.1)."""
    if state.compare_table is not None:
        return state.compare_table
    root = resolve_osworld_root(req)
    top = sys.modules.get("desktop_env")
    if top is not None and not getattr(top, "_calcworld_stub", False):
        from desktop_env.evaluators.metrics.table import (
            compare_table,
        )  # real package (after start)

        state.import_mode = "package"
    else:
        if root not in sys.path:
            sys.path.insert(0, root)
        for name, sub in _STUBS:
            mod = types.ModuleType(name)
            mod.__path__ = [os.path.join(root, sub)]
            mod._calcworld_stub = True  # type: ignore[attr-defined]
            sys.modules[name] = mod
        from desktop_env.evaluators.metrics.table import compare_table  # noqa: E402  (unmodified OSWorld code)

        state.import_mode = "namespace_stubs"
    state.compare_table = compare_table
    state.osworld_root = root
    return compare_table


# ---------------------------------------------------------------------------- versions
def _sha256_file(path: str) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def osworld_commit(root: str) -> Optional[str]:
    """HEAD of the OSWorld checkout (git, else the .git files), None if it is not a checkout."""
    try:
        p = subprocess.run(
            ["git", "-C", root, "rev-parse", "HEAD"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    head = os.path.join(root, ".git", "HEAD")
    try:
        with open(head) as f:
            ref = f.read().strip()
        if ref.startswith("ref: "):
            with open(os.path.join(root, ".git", ref[5:])) as f:
                return f.read().strip()
        return ref or None
    except OSError:
        return None


def versions(state: ShimState, diagnostics_path: Optional[str]) -> dict[str, Any]:
    import openpyxl
    import pandas

    root = state.osworld_root or ""
    table_path = os.path.join(root, TABLE_REL) if root else None
    loaded = sys.modules.get("desktop_env.evaluators.metrics.table")
    return {
        "shim_protocol": PROTOCOL,
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "pandas": pandas.__version__,
        "openpyxl": openpyxl.__version__,
        "osworld_root": root or None,
        "osworld_commit": osworld_commit(root) if root else None,
        "table_py_sha256": _sha256_file(table_path) if table_path else None,
        "table_py_loaded_from": getattr(loaded, "__file__", None),
        "compare_table_import": state.import_mode,
        "diagnostics_path": diagnostics_path,
        "diagnostics_sha256": _sha256_file(diagnostics_path)
        if diagnostics_path
        else None,
    }


# ---------------------------------------------------------------------------- VM HTTP (marker only)
def _vm_execute(base_url: str, argv: list[str]) -> dict[str, Any]:
    import requests

    r = requests.post(
        base_url.rstrip("/") + "/execute",
        json={"command": MARKER_PREFIX + argv, "shell": False},
        timeout=MARKER_HTTP_TIMEOUT_S,
    )
    body = (
        r.json()
        if r.headers.get("content-type", "").startswith("application/json")
        else {}
    )
    return {
        "http": r.status_code,
        "returncode": body.get("returncode"),
        "error": body.get("error"),
    }


def _env_base_url(env: Any) -> tuple[str, int, str]:
    host = str(env.vm_ip)
    port = int(env.server_port)
    return host, port, "http://%s:%d" % (host, port)


# ---------------------------------------------------------------------------- commands
def cmd_start(state: ShimState, req: dict[str, Any]) -> dict[str, Any]:
    params = {k: req.get(k) for k in START_KEYS}
    missing = [k for k in START_KEYS if k != "path_to_vm" and params[k] is None]
    if missing:
        return {"ok": False, "error": "start needs %s" % ", ".join(missing)}
    if state.env is not None:
        if params != state.start_params:
            return {
                "ok": False,
                "error": "DesktopEnv already started with other parameters",
                "started_with": state.start_params,
            }
        host, port, base_url = _env_base_url(state.env)
        return {
            "ok": True,
            "pid": os.getpid(),
            "already_started": True,
            "host": host,
            "port": port,
            "base_url": base_url,
        }
    _purge_desktop_env_stubs()
    state.compare_table = (
        None  # re-import from the real package from now on (same unmodified file)
    )
    from desktop_env.desktop_env import DesktopEnv

    kwargs: dict[str, Any] = {
        "provider_name": params["provider_name"],
        "os_type": params["os_type"],
        "action_space": params["action_space"],
        "require_a11y_tree": bool(params["require_a11y_tree"]),
        "headless": bool(params["headless"]),
    }
    if params["path_to_vm"]:
        kwargs["path_to_vm"] = params["path_to_vm"]
    password = os.environ.get("CLIENT_PASSWORD")
    if password:
        kwargs["client_password"] = (
            password  # VM sudo (python3-uno install step); value never logged
        )
    mark = state.tail.mark()
    state.env = DesktopEnv(**kwargs)
    state.start_params = params
    host, port, base_url = _env_base_url(state.env)
    return {
        "ok": True,
        "pid": os.getpid(),
        "host": host,
        "port": port,
        "base_url": base_url,
        "log_tail": list(state.tail.lines)[mark:][-LOG_TAIL_LINES:],
    }


def sidecar_path_problems(sidecar: dict[str, Any]) -> list[str]:
    """Every local path DesktopEnv would resolve against the CWD must be absolute and exist (RV2 #5)."""
    problems = []
    for step in sidecar.get("config", []) or []:
        if step.get("type") == "upload_file":
            for f in step.get("parameters", {}).get("files", []):
                p = f.get("local_path")
                if not isinstance(p, str) or not os.path.isabs(p):
                    problems.append("upload local_path not absolute: %r" % (p,))
                elif not os.path.exists(p):
                    problems.append("upload local_path missing: %s" % p)
    exp = (sidecar.get("evaluator") or {}).get("expected") or {}
    if exp.get("type") == "local_file":
        p = exp.get("path")
        if not isinstance(p, str) or not os.path.isabs(p):
            problems.append("evaluator.expected.path not absolute: %r" % (p,))
        elif not os.path.exists(p):
            problems.append("evaluator.expected.path missing: %s" % p)
    return problems


def cmd_reset(state: ShimState, req: dict[str, Any]) -> dict[str, Any]:
    if state.env is None:
        return {
            "ok": False,
            "error": "reset before start: no DesktopEnv in this process",
        }
    path = req.get("sidecar_path")
    if not isinstance(path, str) or not os.path.isabs(path) or not os.path.isfile(path):
        return {
            "ok": False,
            "error": "sidecar_path must be an existing absolute path, got %r" % (path,),
        }
    with open(path) as f:
        sidecar = json.load(f)
    problems = sidecar_path_problems(sidecar)
    if problems:
        return {
            "ok": False,
            "error": "sidecar not loadable as written: " + "; ".join(problems),
        }
    marker_check = bool(req.get("reset_marker_check", True))
    mark = state.tail.mark()
    t0 = time.monotonic()
    marker_written, marker_error = False, None
    if marker_check:
        _, _, old_url = _env_base_url(state.env)
        try:
            token = uuid.uuid4().hex
            rep = _vm_execute(
                old_url,
                [
                    "/bin/sh",
                    "-c",
                    "printf '%%s' '%s' > %s" % (token, RESET_MARKER_PATH),
                ],
            )
            marker_written = rep["http"] == 200 and rep["returncode"] == 0
            if not marker_written:
                marker_error = (
                    "marker write failed: %s" % json.dumps(rep, default=str)[:300]
                )
        except Exception as e:  # the VM server did not answer: the check cannot be made
            marker_error = "marker write failed: %s: %s" % (type(e).__name__, e)
        # the marker touched the VM, so the env is used and DesktopEnv must revert it
        state.env.is_environment_used = True
    state.env.reset(task_config=sidecar)
    t_reset_s = time.monotonic() - t0
    host, port, base_url = _env_base_url(state.env)
    # DesktopEnv marks the env used exactly when a non-empty setup succeeded (desktop_env.py reset)
    setup_ok = bool(state.env.is_environment_used) if sidecar.get("config") else True
    marker_absent: Optional[bool] = None
    marker_checked = False
    if marker_check and marker_written:
        try:
            rep = _vm_execute(base_url, ["test", "-e", RESET_MARKER_PATH])
            if rep["http"] == 200 and rep["returncode"] in (0, 1):
                marker_absent = rep["returncode"] == 1
                marker_checked = True
            else:
                marker_error = (
                    "marker check failed: %s" % json.dumps(rep, default=str)[:300]
                )
        except Exception as e:
            marker_error = "marker check failed: %s: %s" % (type(e).__name__, e)
    if marker_check and marker_absent is None:
        marker_absent = (
            False  # fail closed: an uncheckable marker is not evidence of a clean disk
        )
    return {
        "ok": True,
        "host": host,
        "port": port,
        "base_url": base_url,
        "t_reset_s": round(t_reset_s, 3),
        "setup_ok": setup_ok,
        "marker_absent": marker_absent,
        "marker_checked": marker_checked,
        "marker_written": marker_written,
        "marker_error": marker_error,
        "log_tail": list(state.tail.lines)[mark:][-LOG_TAIL_LINES:],
    }


def _load_diagnostics(state: ShimState, path: str) -> types.ModuleType:
    key = "%s:%s" % (path, os.path.getmtime(path))
    mod = state._diag_modules.get(key)
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            "calcworld_diagnostics_%d" % len(state._diag_modules), path
        )
        if spec is None or spec.loader is None:
            raise ImportError("cannot load diagnostics from %s" % path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        state._diag_modules[key] = mod
    return mod


def _seed_record(req: dict[str, Any], diagnostics_path: str) -> dict[str, Any]:
    rec = req.get("seed_record")
    if isinstance(rec, dict):
        return rec
    seeds_path = req.get("seeds_path") or os.path.join(
        os.path.dirname(diagnostics_path), "seeds.json"
    )
    with open(seeds_path) as f:
        table = json.load(f)["seeds"]
    seed = req.get("seed")
    if seed not in table:
        raise KeyError("seed %r not in %s" % (seed, seeds_path))
    return table[seed]


# Equal to tau2.domains.calc.xlsx_content.content_key (this script cannot import tau2; a test pins the
# two equal). sha256 over sheet titles, cached values (data_only) and formulas: LibreOffice's postconfig
# Ctrl+S changes only ZIP member timestamps, so a byte compare reads "changed" with no edit (CF4).
CONTENT_KEY_VERSION = "xlsx-content-1"


def content_key(path: str) -> str:
    import openpyxl

    wbv = openpyxl.load_workbook(path, data_only=True)
    wbf = openpyxl.load_workbook(path, data_only=False)
    blob: list[Any] = [CONTENT_KEY_VERSION]
    for wsv, wsf in zip(wbv.worksheets, wbf.worksheets):
        cells = []
        for row_v, row_f in zip(wsv.iter_rows(), wsf.iter_rows()):
            for cv, cf in zip(row_v, row_f):
                f = cf.value
                formula = f if isinstance(f, str) and f.startswith("=") else None
                if cv.value is None and formula is None:
                    continue
                cells.append([cv.coordinate, cv.value, formula])
        blob.append([wsv.title, cells])
    text = json.dumps(blob, default=str, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _input_path(req: dict[str, Any], seed: dict[str, Any], diagnostics_path: str) -> str:
    if req.get("input_path"):
        return str(req["input_path"])
    return os.path.join(os.path.dirname(diagnostics_path), str(seed["input"]))


def _diagnose_saved(mod: Any, req: dict[str, Any], result: str, seed: dict[str, Any],
                    diagnostics_path: str) -> dict[str, Any]:
    """diagnose() with save keys by content when the request names ``pre_path`` (CF4).

 ``diagnose`` compares opaque strings, so content keys are passed where it expects sha256 values:
 the pre-postconfig file, the result and the seed input. The byte comparison is kept under
 ``saved_by_agent.bytes`` as a secondary field.
 """
    pre_path = req.get("pre_path")
    if not pre_path or not os.path.exists(pre_path):
        return mod.diagnose(result, seed, req.get("sha_pre"), req.get("sha_post"))
    keys = {
        "pre": content_key(pre_path),
        "post": content_key(result),
        "input": content_key(_input_path(req, seed, diagnostics_path)),
    }
    out = mod.diagnose(result, dict(seed, input_sha256=keys["input"]), keys["pre"], keys["post"])
    sv = out.get("saved_by_agent")
    if isinstance(sv, dict):
        sv["basis"] = "content"
        sv["content_keys"] = keys
        if req.get("sha_pre") is not None:
            sv["bytes"] = mod.saved_by_agent(req.get("sha_pre"), seed.get("input_sha256"), req.get("sha_post"))
    return out


def _exc_name(e: BaseException) -> str:
    return "%s: %s" % (type(e).__name__, str(e)[:300])


def cmd_evaluate(state: ShimState, req: dict[str, Any]) -> dict[str, Any]:
    result, expected = req.get("result_path"), req.get("expected_path")
    rules = req.get("rules")
    if not isinstance(rules, list) or not rules:
        return {
            "ok": False,
            "official": None,
            "exception": "bad request: rules must be a non-empty list",
        }
    rule_ids = req.get("rule_ids") or ["R%d" % i for i in range(len(rules))]
    diagnostics_path = req.get("diagnostics_path")
    compare_table = import_compare_table(state, req)

    official: Optional[float] = None
    official_exc: Optional[str] = None
    try:
        official = float(compare_table(result, expected, rules=rules))
    except Exception as e:  # graded as missing, with the exception named (C-36)
        official_exc = _exc_name(e)

    per_rule = []
    for i, rule in enumerate(rules):
        entry: dict[str, Any] = {
            "index": i,
            "id": rule_ids[i] if i < len(rule_ids) else "R%d" % i,
            "type": rule.get("type") if isinstance(rule, dict) else None,
        }
        try:
            entry["score"] = float(compare_table(result, expected, rules=[rule]))
            entry["exception"] = None
        except Exception as e:  # scored 0 per the brief, name recorded
            entry["score"] = 0.0
            entry["exception"] = _exc_name(e)
        per_rule.append(entry)

    diagnostics: Optional[dict[str, Any]] = None
    diagnostics_exc: Optional[str] = None
    if not diagnostics_path:
        diagnostics_exc = "no diagnostics_path in the request"
    else:
        try:
            mod = _load_diagnostics(state, diagnostics_path)
            seed = _seed_record(req, diagnostics_path)
            diagnostics = _diagnose_saved(mod, req, result, seed, diagnostics_path)
        except Exception as e:  # diagnose itself never raises; loading it can
            diagnostics_exc = _exc_name(e)
    return {
        "ok": official is not None,
        "official": official,
        "exception": official_exc,
        "rules": per_rule,
        "diagnostics": diagnostics,
        "diagnostics_exception": diagnostics_exc,
        "versions": versions(state, diagnostics_path),
    }


def cmd_stop(state: ShimState, req: dict[str, Any]) -> dict[str, Any]:
    closed = False
    if state.env is not None:
        try:
            state.env.close()
            closed = True
        finally:
            state.env = None
            state.start_params = None
    return {"ok": True, "closed_env": closed}


COMMANDS: dict[str, Callable[[ShimState, dict[str, Any]], dict[str, Any]]] = {
    "start": cmd_start,
    "reset": cmd_reset,
    "evaluate": cmd_evaluate,
    "stop": cmd_stop,
}


def handle(state: ShimState, req: Any) -> dict[str, Any]:
    """One request to one reply; never raises (a failure is an ``ok: false`` reply naming it)."""
    if not isinstance(req, dict):
        return {"ok": False, "error": "request must be a JSON object"}
    cmd = req.get("cmd")
    fn = COMMANDS.get(cmd)
    if fn is None:
        return {
            "ok": False,
            "error": "unknown cmd %r; cmds: %s" % (cmd, sorted(COMMANDS)),
        }
    try:
        reply = fn(state, req)
    except Exception as e:
        reply = {
            "ok": False,
            "error": _exc_name(e),
            "traceback": traceback.format_exc()[-3000:],
        }
    return reply


def serve(stdin: Any, reply_stream: Any, state: ShimState) -> None:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError as e:
            req, reply = None, {"ok": False, "error": "bad JSON request: %s" % e}
        else:
            reply = handle(state, req)
        rid = req.get("id") if isinstance(req, dict) else None
        cmd = req.get("cmd") if isinstance(req, dict) else None
        reply["id"] = rid
        reply["cmd"] = cmd
        reply_stream.write(json.dumps(reply, ensure_ascii=True, default=str) + "\n")
        reply_stream.flush()
        if cmd == "stop":
            break


def main() -> int:
    # keep fd 1 for replies only; everything printed by OSWorld goes to stderr
    reply_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    reply_stream = os.fdopen(reply_fd, "w", encoding="utf-8", buffering=1)
    tail = _TailHandler()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    err = logging.StreamHandler(sys.stderr)
    err.setFormatter(tail.formatter)
    root.addHandler(err)
    root.addHandler(tail)
    state = ShimState(tail)

    def _term(signum: int, frame: Any) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, _term)
    try:
        serve(sys.stdin, reply_stream, state)
    finally:
        if state.env is not None:  # never leave a container running behind a dead shim
            try:
                state.env.close()
            except Exception:
                logging.getLogger("calcworld.shim").exception(
                    "closing DesktopEnv at exit failed"
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
