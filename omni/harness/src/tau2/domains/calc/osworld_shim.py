# OSWorldShim client, a long-lived OSWorld-venv subprocess spoken to in JSON lines (C-36)
"""Client side of the OSWorld shim (harness C-36; RV7 A-6, A-14).

OSWorld runs in its own venv with its own pinned pandas and openpyxl; the tau2 process never imports
``desktop_env``. ``OSWorldShim`` starts ``scripts/calcworld/osworld_shim_main.py`` under the OSWorld
python once, lazily, and sends one JSON request line per command with an explicit timeout:

- ``start()`` builds ``DesktopEnv`` in the subprocess (``{ok, pid}``);
- ``reset(sidecar_path)`` returns a ``ResetReport`` (``base_url`` may change per reset, RV7 A-6);
- ``evaluate(...)`` returns a ``GradeReport``: official ``compare_table`` score, one score per rule
 (exceptions score 0 with the name kept), the world's diagnostics sub-goals and the grader versions;
- ``stop()`` closes the env and the subprocess.

Failure policy (C-36): a timeout, a non-JSON reply or a dead subprocess is ``OSWorldShimError`` from
``start``/``reset`` (the lease turns it into a fatal P2 ``infra_gate_failed``); in ``evaluate`` it gives
``official = None`` with the exception named, never an exception.

``InProcessOSWorldShim`` is the C-21 offline fallback (``run.clock = manual`` only): the same evaluate
code, loaded from the shim script into this process with the namespace-stub import, labelled
``grader_env = in_process``.
"""

from __future__ import annotations

import atexit
import collections
import importlib.util
import itertools
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Optional

from loguru import logger

from tau2.domains.calc.errors import CalcConfigError, CalcError

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig

__all__ = [
    "REPO_ROOT",
    "DEFAULT_SHIM_SCRIPT",
    "active_diagnostics_path",
    "STOP_TIMEOUT_S",
    "GRADER_ENV_OSWORLD",
    "GRADER_ENV_IN_PROCESS",
    "OSWorldShimError",
    "ShimTimeouts",
    "ResetReport",
    "GradeReport",
    "OSWorldShim",
    "InProcessOSWorldShim",
    "resolve_shim_script",
    "start_params_from_config",
    "shared_shim",
    "stop_shared_shims",
]

# src/tau2/domains/calc/osworld_shim.py -> repository root is four levels up
REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_SHIM_SCRIPT = REPO_ROOT / "scripts" / "calcworld" / "osworld_shim_main.py"
STOP_TIMEOUT_S = 120.0  # docker stop_emulator stops and removes the container


def active_diagnostics_path() -> Path:
    """The active call's world diagnostics module (``desktop.paths.diagnostics``)."""
    from tau2.desktop.call import active_call

    return active_call().desktop_path("diagnostics")

GRADER_ENV_OSWORLD = "osworld_venv"
GRADER_ENV_IN_PROCESS = "in_process"
_STDERR_TAIL_LINES = 200
_KILL_GRACE_S = 30.0  # after SIGTERM the script closes DesktopEnv; then SIGKILL


class OSWorldShimError(CalcError):
    """The shim did not answer usably: timeout, non-JSON reply, mismatched id, dead subprocess, or an
 ``ok: false`` reply to ``start``/``reset``. ``stderr_tail`` holds the subprocess's last lines."""

    def __init__(
        self,
        message: str,
        *,
        cmd: Optional[str] = None,
        stderr_tail: str = "",
        reply: Optional[Mapping[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.cmd = cmd
        self.stderr_tail = stderr_tail
        self.reply = dict(reply) if reply is not None else None


@dataclass(frozen=True)
class ShimTimeouts:
    """Seconds per command: ``start`` boots the VM, so it shares the reset budget."""

    start_s: float
    reset_s: float
    evaluate_s: float
    stop_s: float = STOP_TIMEOUT_S

    @classmethod
    def from_config(cls, cfg: CalcConfig) -> ShimTimeouts:
        o = cfg.calc.osworld
        return cls(
            start_s=float(o.reset_timeout_s),
            reset_s=float(o.reset_timeout_s),
            evaluate_s=float(o.evaluate_timeout_s),
        )


@dataclass(frozen=True)
class ResetReport:
    """Reply of a VM reset (harness C-8 ``ResetReport``, C-36 ``reset``).

 ``marker_absent`` is None only when the marker check was disabled (``osworld.reset_marker_check``
 false); an enabled check that could not be made reports False (fail closed).
 """

    base_url: str
    host: str
    port: int
    t_reset_s: float
    setup_ok: bool
    marker_absent: Optional[bool]
    shim_log: str
    marker_checked: bool = False
    marker_written: bool = False
    marker_error: Optional[str] = None
    reset_skipped: bool = False
    provider: str = "docker"
    sidecar_path: Optional[str] = None


@dataclass(frozen=True)
class GradeReport:
    """Reply of the shim's ``evaluate`` (harness C-36, C-21).

 ``ok`` is True when the official score exists; ``official`` is None with ``exception`` named when
 grading failed. ``rules`` entries are ``{index, id, type, score, exception}``.
 """

    ok: bool
    official: Optional[float]
    rules: tuple[Mapping[str, Any], ...]
    diagnostics: Mapping[str, Any]
    versions: Mapping[str, Any]
    exception: Optional[str]
    grader_env: str = GRADER_ENV_OSWORLD
    diagnostics_exception: Optional[str] = None

    @classmethod
    def failed(
        cls, exception: str, *, grader_env: str = GRADER_ENV_OSWORLD
    ) -> GradeReport:
        return cls(
            ok=False,
            official=None,
            rules=(),
            diagnostics={},
            versions={},
            exception=exception,
            grader_env=grader_env,
        )

    @classmethod
    def from_reply(cls, reply: Mapping[str, Any], *, grader_env: str) -> GradeReport:
        official = reply.get("official")
        exception = reply.get("exception")
        if not reply.get("ok") and exception is None:
            exception = (
                reply.get("error") or "evaluate failed without an exception text"
            )
        return cls(
            ok=bool(reply.get("ok")) and official is not None,
            official=float(official) if official is not None else None,
            rules=tuple(dict(r) for r in reply.get("rules") or ()),
            diagnostics=dict(reply.get("diagnostics") or {}),
            versions=dict(reply.get("versions") or {}),
            exception=exception,
            grader_env=grader_env,
            diagnostics_exception=reply.get("diagnostics_exception"),
        )


def resolve_shim_script(cfg: CalcConfig) -> Path:
    """``osworld.shim_script``: absolute as given; a relative value against the world's folder first, then
 against the harness folder (the shipped value names the harness script)."""
    raw = cfg.calc.osworld.shim_script
    p = Path(os.path.expanduser(raw))
    if p.is_absolute():
        candidates = [p]
    else:
        candidates = [cfg.resolve_path(raw), REPO_ROOT / raw]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    raise CalcConfigError(
        f"osworld.shim_script {raw!r} not found (tried {', '.join(str(c) for c in candidates)})"
    )


def start_params_from_config(cfg: CalcConfig) -> dict[str, Any]:
    """The C-36 ``start`` request fields from ``calc.osworld``."""
    o = cfg.calc.osworld
    params: dict[str, Any] = {
        "provider_name": o.provider_name,
        "os_type": o.os_type,
        "action_space": o.action_space,
        "require_a11y_tree": bool(o.require_a11y_tree),
        "headless": bool(o.headless),
    }
    if o.path_to_vm:
        params["path_to_vm"] = str(cfg.resolve_path(o.path_to_vm))
    return params


def _evaluate_request(
    result: Path | str,
    expected: Path | str,
    rules: Sequence[Mapping[str, Any]],
    seed: str,
    sha_pre: Optional[str],
    sha_post: Optional[str],
    *,
    diagnostics_path: Optional[Path | str],
    seed_record: Optional[Mapping[str, Any]],
    rule_ids: Optional[Sequence[str]],
    pre_path: Optional[Path | str] = None,
) -> dict[str, Any]:
    if seed_record is None:
        from tau2.domains.calc.environment import seed_record as _seed_record

        seed_record = _seed_record(seed)
    req: dict[str, Any] = {
        "result_path": str(Path(result).resolve()),
        "expected_path": str(Path(expected).resolve()),
        "rules": [dict(r) for r in rules],
        "seed": seed,
        "sha_pre": sha_pre,
        "sha_post": sha_post,
        "diagnostics_path": str(
            Path(diagnostics_path or active_diagnostics_path()).resolve()
        ),
        "seed_record": dict(seed_record),
    }
    if rule_ids is not None:
        req["rule_ids"] = list(rule_ids)
    if pre_path is not None:
        # the shim then compares saves by workbook content, not bytes (CF4)
        req["pre_path"] = str(Path(pre_path).resolve())
        if seed_record.get("input"):
            # the seed's input workbook, a path in the world folder that holds the diagnostics module
            from tau2.desktop.call import world_of_path

            inp = Path(seed_record["input"])
            world = None if inp.is_absolute() else world_of_path(req["diagnostics_path"])
            req["input_path"] = str(inp if world is None else world.root / inp)
    return req


@dataclass
class OSWorldShim:
    """``OSWorldShim(python, script, timeouts)`` (C-36): the subprocess client.

 Satisfies ``tau2.domains.calc.interfaces.OSWorldShim``. Thread-safe: one command at a time. The
 subprocess starts lazily on the first command and, after ``stop()`` or a fatal protocol error, again
 on the next one.
 """

    python: Path | str
    script: Path | str
    timeouts: ShimTimeouts
    osworld_root: Optional[Path | str] = None
    start_params: Mapping[str, Any] = field(default_factory=dict)
    reset_marker_check: bool = True
    workdir: Optional[Path | str] = None
    extra_env: Mapping[str, str] = field(default_factory=dict)
    _proc: Optional[subprocess.Popen] = field(default=None, init=False, repr=False)
    _replies: Optional[queue.Queue] = field(default=None, init=False, repr=False)
    _stderr: collections.deque = field(
        default_factory=lambda: collections.deque(maxlen=_STDERR_TAIL_LINES),
        init=False,
        repr=False,
    )
    _lock: threading.RLock = field(
        default_factory=threading.RLock, init=False, repr=False
    )
    _ids: Any = field(
        default_factory=lambda: itertools.count(1), init=False, repr=False
    )
    _own_workdir: Optional[str] = field(default=None, init=False, repr=False)
    _env_started: bool = field(default=False, init=False, repr=False)

    @classmethod
    def from_config(
        cls,
        cfg: CalcConfig,
        *,
        env: Optional[Mapping[str, str]] = None,
        workdir: Optional[Path | str] = None,
    ) -> OSWorldShim:
        """Resolve python, root and script from the config (C-36 null rules); starts nothing."""
        return cls(
            python=cfg.osworld_python(env),
            script=resolve_shim_script(cfg),
            timeouts=ShimTimeouts.from_config(cfg),
            osworld_root=cfg.osworld_root(env),
            start_params=start_params_from_config(cfg),
            reset_marker_check=bool(cfg.calc.osworld.reset_marker_check),
            workdir=workdir,
        )

    # ------------------------------------------------------------------ process
    @property
    def pid(self) -> Optional[int]:
        return self._proc.pid if self._proc is not None else None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stderr_tail(self, n: int = 40) -> str:
        return "\n".join(list(self._stderr)[-n:])

    def _spawn(self) -> None:
        # absolute, not resolved: a venv python is a symlink and must keep its own path
        python, script = Path(self.python).absolute(), Path(self.script).absolute()
        if not python.exists():
            raise OSWorldShimError(f"OSWorld python not found: {python}")
        if not script.is_file():
            raise OSWorldShimError(f"shim script not found: {script}")
        env = dict(os.environ)
        env.pop("PYTHONHOME", None)
        # the OSWorld checkout only: tau2's own paths must not leak into the OSWorld interpreter
        env["PYTHONPATH"] = (
            str(Path(self.osworld_root).absolute()) if self.osworld_root else ""
        )
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        if self.osworld_root:
            env["CALC_OSWORLD_ROOT"] = str(Path(self.osworld_root).absolute())
        env.update(self.extra_env)
        cwd = self.workdir
        if cwd is None:
            if self._own_workdir is None or not os.path.isdir(self._own_workdir):
                self._own_workdir = tempfile.mkdtemp(prefix="calcworld_osworld_shim_")
            cwd = (
                self._own_workdir
            )  # DesktopEnv's relative cache dir lands here, not in the repo
        self._stderr.clear()
        proc = subprocess.Popen(
            [str(python), "-s", "-u", str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            cwd=str(cwd),
            env=env,
        )
        replies: queue.Queue = queue.Queue()

        def read_stdout() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                replies.put(line)
            replies.put(None)  # EOF: the subprocess closed stdout (exited)

        def read_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                self._stderr.append(line.rstrip("\n"))

        threading.Thread(
            target=read_stdout, name="osworld-shim-stdout", daemon=True
        ).start()
        threading.Thread(
            target=read_stderr, name="osworld-shim-stderr", daemon=True
        ).start()
        self._proc, self._replies = proc, replies
        self._env_started = False
        logger.info(f"OSWorld shim started: pid {proc.pid}, python {python}")

    def _kill(self, reason: str) -> None:
        proc = self._proc
        self._proc, self._replies, self._env_started = None, None, False
        if proc is None:
            return
        logger.warning(f"OSWorld shim pid {proc.pid} killed: {reason}")
        try:
            proc.terminate()  # SIGTERM lets the script close DesktopEnv before exiting
            proc.wait(timeout=_KILL_GRACE_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
        except OSError:
            pass

    def _call(
        self, cmd: str, payload: Mapping[str, Any], timeout_s: float
    ) -> dict[str, Any]:
        with self._lock:
            if not self.running:
                self._spawn()
            proc, replies = self._proc, self._replies
            assert proc is not None and replies is not None and proc.stdin is not None
            rid = next(self._ids)
            request = dict(payload)
            request.update({"cmd": cmd, "id": rid})
            try:
                proc.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                tail = self.stderr_tail()
                self._kill(f"stdin closed during {cmd}")
                raise OSWorldShimError(
                    f"shim died before {cmd}: {exc}", cmd=cmd, stderr_tail=tail
                ) from exc
            deadline = time.monotonic() + timeout_s
            try:
                line = replies.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                tail = self.stderr_tail()
                self._kill(f"{cmd} timed out after {timeout_s} s")
                raise OSWorldShimError(
                    f"OSWorld shim {cmd} timed out after {timeout_s} s",
                    cmd=cmd,
                    stderr_tail=tail,
                ) from None
            if line is None:
                rc = proc.wait(timeout=10)
                tail = self.stderr_tail()
                self._kill(f"exited during {cmd}")
                raise OSWorldShimError(
                    f"OSWorld shim exited (rc {rc}) during {cmd}",
                    cmd=cmd,
                    stderr_tail=tail,
                )
            try:
                reply = json.loads(line)
            except ValueError:
                tail = self.stderr_tail()
                self._kill(f"non-JSON reply to {cmd}")
                raise OSWorldShimError(
                    f"OSWorld shim sent a non-JSON reply to {cmd}: {line[:200]!r}",
                    cmd=cmd,
                    stderr_tail=tail,
                ) from None
            if not isinstance(reply, dict) or reply.get("id") != rid:
                tail = self.stderr_tail()
                self._kill(f"reply id mismatch on {cmd}")
                raise OSWorldShimError(
                    f"OSWorld shim reply does not answer request {rid} ({cmd})",
                    cmd=cmd,
                    stderr_tail=tail,
                )
            return reply

    # ------------------------------------------------------------------ commands
    def start(self) -> Mapping[str, Any]:
        """Build ``DesktopEnv`` in the subprocess once (C-36 ``start``). Raises OSWorldShimError."""
        reply = self._call("start", dict(self.start_params), self.timeouts.start_s)
        if not reply.get("ok"):
            raise OSWorldShimError(
                f"OSWorld shim start failed: {reply.get('error')}",
                cmd="start",
                stderr_tail=self.stderr_tail(),
                reply=reply,
            )
        self._env_started = True
        return reply

    def reset(self, sidecar_path: str) -> ResetReport:
        """``DesktopEnv.reset(task_config=sidecar)`` plus the RV7 A-24 marker check.

 Starts the env first if this process has not. Raises OSWorldShimError on a protocol failure or
 an ``ok: false`` reply; ``setup_ok`` and ``marker_absent`` are reported, the lease gates them.
 """
        if not os.path.isabs(sidecar_path):
            raise OSWorldShimError(
                f"sidecar_path must be absolute, got {sidecar_path!r}", cmd="reset"
            )
        if not self._env_started or not self.running:
            self.start()
        reply = self._call(
            "reset",
            {
                "sidecar_path": sidecar_path,
                "reset_marker_check": bool(self.reset_marker_check),
            },
            self.timeouts.reset_s,
        )
        if not reply.get("ok"):
            raise OSWorldShimError(
                f"OSWorld shim reset failed: {reply.get('error')}",
                cmd="reset",
                stderr_tail=self.stderr_tail(),
                reply=reply,
            )
        try:
            return ResetReport(
                base_url=str(reply["base_url"]),
                host=str(reply["host"]),
                port=int(reply["port"]),
                t_reset_s=float(reply["t_reset_s"]),
                setup_ok=bool(reply["setup_ok"]),
                marker_absent=reply.get("marker_absent"),
                shim_log="\n".join(reply.get("log_tail") or []),
                marker_checked=bool(reply.get("marker_checked")),
                marker_written=bool(reply.get("marker_written")),
                marker_error=reply.get("marker_error"),
                provider=str(self.start_params.get("provider_name", "docker")),
                sidecar_path=sidecar_path,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise OSWorldShimError(
                f"OSWorld shim reset reply is missing fields: {exc}",
                cmd="reset",
                reply=reply,
            ) from exc

    def evaluate(
        self,
        result: Path,
        expected: Path,
        rules: Sequence[Mapping[str, Any]],
        seed: str,
        sha_pre: Optional[str],
        sha_post: Optional[str],
        *,
        diagnostics_path: Optional[Path] = None,
        seed_record: Optional[Mapping[str, Any]] = None,
        rule_ids: Optional[Sequence[str]] = None,
        pre_path: Optional[Path] = None,
    ) -> GradeReport:
        """Grade one result file (C-36 ``evaluate``). Never raises for a shim failure: the report then
 has ``official = None`` and the exception named."""
        try:
            req = _evaluate_request(
                result,
                expected,
                rules,
                seed,
                sha_pre,
                sha_post,
                diagnostics_path=diagnostics_path,
                seed_record=seed_record,
                rule_ids=rule_ids,
                pre_path=pre_path,
            )
        except Exception as exc:  # unknown seed, unreadable seed table
            return GradeReport.failed(f"{type(exc).__name__}: {exc}")
        try:
            reply = self._call("evaluate", req, self.timeouts.evaluate_s)
        except OSWorldShimError as exc:
            tail = exc.stderr_tail.strip().splitlines()[-3:]
            detail = (" | stderr: " + " / ".join(tail)) if tail else ""
            return GradeReport.failed(f"OSWorldShimError: {exc}{detail}")
        return GradeReport.from_reply(reply, grader_env=GRADER_ENV_OSWORLD)

    def stop(self) -> None:
        """Close the env and the subprocess. Idempotent."""
        with self._lock:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                try:
                    self._call("stop", {}, self.timeouts.stop_s)
                except OSWorldShimError as exc:
                    logger.warning(f"OSWorld shim stop: {exc}")
                proc = self._proc or proc
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._kill("did not exit after stop")
            self._proc, self._replies, self._env_started = None, None, False
            if self._own_workdir is not None:
                shutil.rmtree(self._own_workdir, ignore_errors=True)
                self._own_workdir = None


@dataclass
class InProcessOSWorldShim:
    """C-21 offline fallback: the shim's evaluate code run in this process (``run.clock = manual`` only).

 It imports OSWorld's ``table.py`` through the namespace stubs into the tau2 process, so it exists
 only for offline tests and every report says ``grader_env = in_process``. It has no VM.
 """

    osworld_root: Path | str
    script: Path | str = DEFAULT_SHIM_SCRIPT
    _module: Optional[ModuleType] = field(default=None, init=False, repr=False)
    _state: Any = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )

    def _load(self) -> tuple[ModuleType, Any]:
        if self._module is None:
            spec = importlib.util.spec_from_file_location(
                "calcworld_osworld_shim_main", str(self.script)
            )
            if spec is None or spec.loader is None:
                raise OSWorldShimError(f"cannot load the shim script {self.script}")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self._module, self._state = mod, mod.ShimState()
        return self._module, self._state

    def start(self) -> Mapping[str, Any]:
        raise OSWorldShimError(
            "the in-process grader has no VM (offline fallback only)", cmd="start"
        )

    def reset(self, sidecar_path: str) -> ResetReport:
        raise OSWorldShimError(
            "the in-process grader has no VM (offline fallback only)", cmd="reset"
        )

    def evaluate(
        self,
        result: Path,
        expected: Path,
        rules: Sequence[Mapping[str, Any]],
        seed: str,
        sha_pre: Optional[str],
        sha_post: Optional[str],
        *,
        diagnostics_path: Optional[Path] = None,
        seed_record: Optional[Mapping[str, Any]] = None,
        rule_ids: Optional[Sequence[str]] = None,
        pre_path: Optional[Path] = None,
    ) -> GradeReport:
        try:
            req = _evaluate_request(
                result,
                expected,
                rules,
                seed,
                sha_pre,
                sha_post,
                diagnostics_path=diagnostics_path,
                seed_record=seed_record,
                rule_ids=rule_ids,
                pre_path=pre_path,
            )
            req["osworld_root"] = str(self.osworld_root)
            with self._lock:
                mod, state = self._load()
                reply = mod.handle(state, dict(req, cmd="evaluate"))
        except Exception as exc:
            return GradeReport.failed(
                f"{type(exc).__name__}: {exc}", grader_env=GRADER_ENV_IN_PROCESS
            )
        return GradeReport.from_reply(reply, grader_env=GRADER_ENV_IN_PROCESS)

    def stop(self) -> None:
        return None


# ---------------------------------------------------------------------- one shim per tau2 process
_SHARED: dict[tuple[str, str, str], OSWorldShim] = {}
_SHARED_LOCK = threading.Lock()


def shared_shim(
    cfg: CalcConfig, *, env: Optional[Mapping[str, str]] = None
) -> OSWorldShim:
    """The process-wide shim for this config's python, script and OSWorld root (C-36: started once per
 tau2 process). The lease and the evaluator share it; the subprocess itself starts lazily."""
    shim = OSWorldShim.from_config(cfg, env=env)
    key = (str(shim.python), str(shim.script), str(shim.osworld_root))
    with _SHARED_LOCK:
        existing = _SHARED.get(key)
        if existing is None:
            _SHARED[key] = existing = shim
        return existing


def stop_shared_shims() -> None:
    with _SHARED_LOCK:
        shims = list(_SHARED.values())
        _SHARED.clear()
    for s in shims:
        try:
            s.stop()
        except Exception as exc:  # process exit: never mask the real exit status
            print(f"OSWorld shim stop at exit failed: {exc}", file=sys.stderr)


atexit.register(stop_shared_shims)
