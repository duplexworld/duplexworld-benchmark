# VMClient over plain HTTP to the OSWorld VM server, with the C-8 reply-parsing table
"""``OSWorldHTTPVMClient``: the only way the tau2 process talks to the VM (harness C-8).

Plain HTTP to the OSWorld Flask server, never ``DesktopEnv.step`` (it sleeps 2 s per action and retries
non-idempotent input) and never ``PythonController``. One thread-local ``requests.Session`` per calling
thread (lane worker T2, readers T3a/T3b, capturer T4), every request with an explicit timeout.

Reply parsing (C-8 table; README_VM 1.3; RV2 #4). HTTP 200 alone is never success.

| Reply | ``ok`` | ``effect_unknown`` |
|---|---|---|
| ``/run_python`` 200, ``return_code`` 0, one JSON line in ``output`` with ``"ok": true`` | True | False |
| 200, JSON ``"ok": false`` (op failure; ``error_code`` = stable prefix) | False | False, except ``restored: false`` (True) |
| 200, ``return_code`` != 0, or no parseable JSON line | False | True (the process died mid-op) |
| HTTP 500 (``output: None``; the server's 30 s kill) | False, ``transport_error`` | True |
| connection error, client timeout | False, ``transport_error`` | True |
| ``/execute`` (``returncode``; calc_ops and notify.py exit 0 iff ok) | ``returncode == 0`` and, for a JSON script, JSON ok | as above |

Lane calls (``mutating=True``) are never retried and must use a client timeout above the server's
``/run_python`` kill, so the reply (or the HTTP 500 of the kill) arrives only after the op process is
gone. Read calls are retried ``vm.read_retries`` times with backoff on transport errors, effect-unknown
replies and ``busy``; ``calc_op(mutating=False)`` refuses MUTATING and VIEW ops.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Optional

import requests

from tau2.domains.calc.errors import CalcError
from tau2.domains.calc.vm.compiler import (
    CALC_OPS,
    CHART_MUTATING_OPS,  # ComputerUseWorld charts
    MUTATING_OPS,
    VIEW_OPS,
    CalcActionCompiler,
)

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig

__all__ = [
    "ERROR_PREFIXES",
    "TAIL_CHARS",
    "ExecResult",
    "VMClientTimeouts",
    "VMTransportError",
    "VMFileError",
    "VMClientNotBound",
    "error_code_of",
    "parse_json_line",
    "parse_run_python_reply",
    "parse_execute_reply",
    "parse_setup_reply",
    "transport_failure",
    "world_reply",
    "OSWorldHTTPVMClient",
]

# calc_ops stable error prefixes (README_VM Section 2 "Error prefixes"); a UNO exception name otherwise
ERROR_PREFIXES: tuple[str, ...] = (
    "bad_argument",
    "too_large",
    "not_visible",
    "busy",
    "edit_in_progress",
    "formula syntax error",
    "not_found",
)
TAIL_CHARS = (
    2000  # stdout/stderr kept per call: enough for a traceback, bounded for the record
)
_JSON_SCRIPTS = (
    "calc_ops.py",
    "notify.py",
)  # VM scripts that print one JSON line and exit 0 iff ok
_KILLED_RCS = frozenset({124, 137})  # timeout(1): TERM gave 124, the -k KILL gives 137


class VMTransportError(CalcError):
    """A VM endpoint that returns data (screenshot, cursor, screen size, file) did not answer usably."""

    def __init__(
        self,
        message: str,
        *,
        http_status: Optional[int] = None,
        t_req: Optional[float] = None,
        t_resp: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.t_req = t_req
        self.t_resp = t_resp


class VMFileError(VMTransportError):
    """``/file`` did not return the file (404 when it does not exist on the VM)."""


class VMClientNotBound(CalcError, RuntimeError):
    """A VM call before ``bind(base_url)``: the base URL comes from each reset (C-36; RV7 A-6)."""


@dataclass(frozen=True)
class ExecResult:
    """Parsed reply of one VM call (harness C-8 ``ExecResult``).

 The first twelve fields are the spec's. ``op`` (calc_ops op or None), ``endpoint`` and ``attempts``
 (read retries included) are recorded beside them.
 """

    ok: bool
    http_status: Optional[int]
    vm_rc: Optional[
        int
    ]  # /run_python "return_code" (0 even on a failed op); /execute "returncode"
    payload: Optional[
        dict[str, Any]
    ]  # the single JSON line of a calc_ops or notify.py reply
    error_code: Optional[str]
    error: Optional[str]
    transport_error: Optional[str]
    effect_unknown: bool
    stdout_tail: str
    stderr_tail: str
    t_req: float
    t_resp: float
    op: Optional[str] = None
    endpoint: str = "run_python"
    attempts: int = 1

    @property
    def busy(self) -> bool:
        """calc_ops waited past ``lock_wait_s`` for the VM lock: nothing ran (effect known)."""
        return self.error_code == "busy"


def _tail(text: Any) -> str:
    if text is None:
        return ""
    text = text if isinstance(text, str) else str(text)
    return text[-TAIL_CHARS:]


def error_code_of(error: Optional[str]) -> Optional[str]:
    """The stable prefix of a calc_ops error (README_VM Section 2), or the UNO exception name.

 calc_ops reports unexpected exceptions as ``"<ExceptionName>: <message>"``. Messages without a
 stable token (``no sheet named 'X'``, ``cannot connect to soffice...``) give None; the full text
 stays in ``error``.
 """
    if not error:
        return None
    for prefix in ERROR_PREFIXES:
        if error.startswith(prefix):
            return prefix
    head, sep, _ = error.partition(":")
    head = head.strip()
    if sep and head and head.isidentifier() and head[0].isupper():
        if head.endswith(("Exception", "Error")):
            return head
    return None


def parse_json_line(text: Any) -> Optional[dict[str, Any]]:
    """The JSON object on the last non-empty line of ``text`` if it carries a boolean ``ok``, else None.

 calc_ops and notify.py print exactly one ASCII JSON line, last. Anything else (a traceback, a cut
 line) means there is no parseable reply.
 """
    if not isinstance(text, str):
        return None
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None
    try:
        obj = json.loads(lines[-1])
    except ValueError:
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("ok"), bool):
        return None
    return obj


def transport_failure(
    message: str,
    *,
    t_req: float,
    t_resp: float,
    op: Optional[str] = None,
    endpoint: str = "run_python",
    http_status: Optional[int] = None,
) -> ExecResult:
    """No reply at all (connection error, client timeout): effect unknown."""
    return ExecResult(
        ok=False,
        http_status=http_status,
        vm_rc=None,
        payload=None,
        error_code=None,
        error=message,
        transport_error=message,
        effect_unknown=True,
        stdout_tail="",
        stderr_tail="",
        t_req=t_req,
        t_resp=t_resp,
        op=op,
        endpoint=endpoint,
    )


def _http_error(
    http_status: int,
    body: Any,
    raw_text: str,
    *,
    t_req: float,
    t_resp: float,
    op: Optional[str],
    endpoint: str,
    rc_key: str,
) -> ExecResult:
    """A non-200 reply. 5xx (the server's /run_python kill, an /execute exception) leaves the effect
 unknown; 4xx means the server refused the request before running anything."""
    detail = ""
    vm_rc = None
    if isinstance(body, dict):
        detail = str(body.get("message") or body.get("error") or "")
        vm_rc = body.get(rc_key) if isinstance(body.get(rc_key), int) else None
    elif raw_text:
        detail = raw_text
    message = f"HTTP {http_status}" + (f": {detail[:300]}" if detail else "")
    return ExecResult(
        ok=False,
        http_status=http_status,
        vm_rc=vm_rc,
        payload=None,
        error_code=None,
        error=message,
        transport_error=message,
        effect_unknown=http_status >= 500,
        stdout_tail=_tail(body.get("output") if isinstance(body, dict) else ""),
        stderr_tail=_tail(body.get("error") if isinstance(body, dict) else raw_text),
        t_req=t_req,
        t_resp=t_resp,
        op=op,
        endpoint=endpoint,
    )


def _from_payload(
    payload: dict[str, Any],
    *,
    http_status: int,
    vm_rc: int,
    stdout: Any,
    stderr: Any,
    t_req: float,
    t_resp: float,
    op: Optional[str],
    endpoint: str,
) -> ExecResult:
    """A process that exited normally and printed its JSON line: the JSON ``ok`` decides."""
    if payload["ok"]:
        return ExecResult(
            ok=True,
            http_status=http_status,
            vm_rc=vm_rc,
            payload=payload,
            error_code=None,
            error=None,
            transport_error=None,
            effect_unknown=False,
            stdout_tail=_tail(stdout),
            stderr_tail=_tail(stderr),
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    error = payload.get("error")
    error = str(error) if error is not None else "op failed without an error text"
    return ExecResult(
        ok=False,
        http_status=http_status,
        vm_rc=vm_rc,
        payload=payload,
        error_code=error_code_of(error),
        error=error,
        transport_error=None,
        # a rollback that could not restore the grid leaves the cells in an unknown state
        effect_unknown=payload.get("restored") is False,
        stdout_tail=_tail(stdout),
        stderr_tail=_tail(stderr),
        t_req=t_req,
        t_resp=t_resp,
        op=op,
        endpoint=endpoint,
    )


def _died(
    message: str,
    *,
    http_status: int,
    vm_rc: Optional[int],
    payload: Optional[dict[str, Any]],
    stdout: Any,
    stderr: Any,
    t_req: float,
    t_resp: float,
    op: Optional[str],
    endpoint: str,
) -> ExecResult:
    return ExecResult(
        ok=False,
        http_status=http_status,
        vm_rc=vm_rc,
        payload=payload,
        error_code=None,
        error=message,
        transport_error=None,
        effect_unknown=True,
        stdout_tail=_tail(stdout),
        stderr_tail=_tail(stderr),
        t_req=t_req,
        t_resp=t_resp,
        op=op,
        endpoint=endpoint,
    )


def parse_run_python_reply(
    http_status: int,
    body: Any,
    *,
    t_req: float,
    t_resp: float,
    op: Optional[str] = None,
    raw_text: str = "",
) -> ExecResult:
    """Apply the C-8 table to one ``/run_python`` reply (``body`` is the decoded JSON, or None)."""
    endpoint = "run_python"
    if http_status != 200:
        return _http_error(
            http_status,
            body,
            raw_text,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
            rc_key="return_code",
        )
    if not isinstance(body, dict):
        return _died(
            "HTTP 200 without a JSON reply body",
            http_status=http_status,
            vm_rc=None,
            payload=None,
            stdout=raw_text,
            stderr="",
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    rc = body.get("return_code")
    stdout, stderr = body.get("output"), body.get("error")
    payload = parse_json_line(stdout)
    if not isinstance(rc, int) or isinstance(rc, bool):
        return _died(
            "reply has no integer return_code",
            http_status=http_status,
            vm_rc=None,
            payload=payload,
            stdout=stdout,
            stderr=stderr,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    if rc != 0:
        detail = _tail(stderr).strip().splitlines()[-1:] or [""]
        return _died(
            f"op process exited with return_code {rc}"
            + (f": {detail[0][:300]}" if detail[0] else ""),
            http_status=http_status,
            vm_rc=rc,
            payload=payload,
            stdout=stdout,
            stderr=stderr,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    if payload is None:
        return _died(
            "no parseable JSON line in output",
            http_status=http_status,
            vm_rc=rc,
            payload=None,
            stdout=stdout,
            stderr=stderr,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    return _from_payload(
        payload,
        http_status=http_status,
        vm_rc=rc,
        stdout=stdout,
        stderr=stderr,
        t_req=t_req,
        t_resp=t_resp,
        op=op,
        endpoint=endpoint,
    )


def world_reply(result: ExecResult) -> ExecResult:
    """An app_ops reply (``tau2.desktop.app_ops``) read the calc_ops way: a failed op's ``error`` is an
 object ``{code, message}`` and its ``effect`` says whether it may have left a change (``unknown``). The code is
 the error code (``busy`` stays retryable), the message the error text. A reply without a JSON line, an ok
 reply and a transport failure are returned as they are."""
    payload = result.payload
    if result.ok or not isinstance(payload, dict) or result.transport_error is not None:
        return result
    from tau2.desktop.app_ops import WorldOps

    code, message, unknown = WorldOps.reply_error(payload)
    if not isinstance(payload.get("error"), dict) and not unknown:
        return result  # no error object: a calc_ops-shaped reply, read as before
    return replace(
        result,
        error_code=code if code is not None else result.error_code,
        error=message or result.error,
        effect_unknown=bool(result.effect_unknown or unknown),
    )


def parse_execute_reply(
    http_status: int,
    body: Any,
    *,
    json_reply: bool,
    t_req: float,
    t_resp: float,
    op: Optional[str] = None,
    raw_text: str = "",
) -> ExecResult:
    """Apply the C-8 table to one ``/execute`` reply.

 ``json_reply``: the argv runs calc_ops.py or notify.py, which print one JSON line and exit 0 iff ok;
 then ok needs ``returncode == 0`` and the JSON ``ok``, and a JSON failure with exit 1 is an op
 failure with a known effect. Any other exit (a crash, the ``timeout`` kill) leaves the effect
 unknown. For a plain command ``ok`` is ``returncode == 0``.
 """
    endpoint = "execute"
    if http_status != 200:
        return _http_error(
            http_status,
            body,
            raw_text,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
            rc_key="returncode",
        )
    if not isinstance(body, dict):
        return _died(
            "HTTP 200 without a JSON reply body",
            http_status=http_status,
            vm_rc=None,
            payload=None,
            stdout=raw_text,
            stderr="",
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    rc = body.get("returncode")
    stdout, stderr = body.get("output"), body.get("error")
    if not isinstance(rc, int) or isinstance(rc, bool):
        return _died(
            "reply has no integer returncode",
            http_status=http_status,
            vm_rc=None,
            payload=None,
            stdout=stdout,
            stderr=stderr,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    if rc in _KILLED_RCS:
        return _died(
            f"killed by the server-side timeout (returncode {rc})",
            http_status=http_status,
            vm_rc=rc,
            payload=parse_json_line(stdout),
            stdout=stdout,
            stderr=stderr,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    if not json_reply:
        if rc == 0:
            return ExecResult(
                ok=True,
                http_status=http_status,
                vm_rc=rc,
                payload=None,
                error_code=None,
                error=None,
                transport_error=None,
                effect_unknown=False,
                stdout_tail=_tail(stdout),
                stderr_tail=_tail(stderr),
                t_req=t_req,
                t_resp=t_resp,
                op=op,
                endpoint=endpoint,
            )
        detail = _tail(stderr).strip().splitlines()[-1:] or [""]
        return _died(
            f"command exited with returncode {rc}"
            + (f": {detail[0][:300]}" if detail[0] else ""),
            http_status=http_status,
            vm_rc=rc,
            payload=None,
            stdout=stdout,
            stderr=stderr,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    payload = parse_json_line(stdout)
    if payload is None:
        return _died(
            f"no parseable JSON line in output (returncode {rc})",
            http_status=http_status,
            vm_rc=rc,
            payload=None,
            stdout=stdout,
            stderr=stderr,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    consistent = (rc == 0) == payload["ok"] and rc in (0, 1)
    if not consistent:
        return _died(
            f"returncode {rc} disagrees with JSON ok={payload['ok']}",
            http_status=http_status,
            vm_rc=rc,
            payload=payload,
            stdout=stdout,
            stderr=stderr,
            t_req=t_req,
            t_resp=t_resp,
            op=op,
            endpoint=endpoint,
        )
    return _from_payload(
        payload,
        http_status=http_status,
        vm_rc=rc,
        stdout=stdout,
        stderr=stderr,
        t_req=t_req,
        t_resp=t_resp,
        op=op,
        endpoint=endpoint,
    )


def parse_setup_reply(
    http_status: int, text: str, *, t_req: float, t_resp: float
) -> ExecResult:
    """``/setup/activate_window`` answers plain text. The server does not check wmctrl's exit code, so
 200 is the most this endpoint can report; a missing window shows up later as a failed Ctrl+S save."""
    endpoint = "setup_activate_window"
    if http_status == 200:
        return ExecResult(
            ok=True,
            http_status=http_status,
            vm_rc=None,
            payload=None,
            error_code=None,
            error=None,
            transport_error=None,
            effect_unknown=False,
            stdout_tail=_tail(text),
            stderr_tail="",
            t_req=t_req,
            t_resp=t_resp,
            op=None,
            endpoint=endpoint,
        )
    return _http_error(
        http_status,
        None,
        text,
        t_req=t_req,
        t_resp=t_resp,
        op=None,
        endpoint=endpoint,
        rc_key="returncode",
    )


def _world_long_budget(compiler: Any, argv: Sequence[str]) -> Optional[float]:
    """The server-side budget of a world pop-up's argv whose kill time is its own (``timeout -k 0.5 <s>``
 with ``s`` above the compiler's ``execute_server_kill_s``: an email waits for Thunderbird), else None. Only for
 a world with its own VM-side ops; a calc_ops world keeps the one prefix of C-8."""
    if getattr(compiler, "world_ops", None) is None or len(argv) < 5 or list(argv[:3]) != ["timeout", "-k", "0.5"]:
        return None
    try:
        kill = float(argv[3])
    except ValueError:
        return None
    if not math.isfinite(kill) or kill <= float(compiler.execute_server_kill_s):
        return None
    return kill + 0.5


def _argv_runs_json_script(argv: Sequence[str]) -> bool:
    return any(str(a).endswith(_JSON_SCRIPTS) for a in argv)


@dataclass(frozen=True)
class VMClientTimeouts:
    """Client timeouts in seconds (config ``vm.timeouts``)."""

    screenshot_s: float
    cursor_s: float
    calc_op_s: float
    run_python_server_kill_s: float
    read_op_s: float
    execute_s: float
    execute_server_kill_s: float
    file_s: float
    setup_s: float

    @classmethod
    def from_config(cls, cfg: CalcConfig) -> VMClientTimeouts:
        t = cfg.calc.vm.timeouts
        return cls(
            screenshot_s=float(t.screenshot_s),
            cursor_s=float(t.cursor_s),
            calc_op_s=float(t.calc_op_s),
            run_python_server_kill_s=float(t.run_python_server_kill_s),
            read_op_s=float(t.read_op_s),
            execute_s=float(t.execute_s),
            execute_server_kill_s=float(t.execute_server_kill_s),
            file_s=float(t.file_s),
            setup_s=float(t.setup_s),
        )


@dataclass
class OSWorldHTTPVMClient:
    """The real ``VMClient`` (C-8): thread-local ``requests.Session``, explicit timeouts, no retries on
 inputs. Satisfies ``tau2.domains.calc.interfaces.VMClient``.

 ``clock`` stamps ``t_req``/``t_resp``; the runtime passes ``EpisodeClock.now`` (``set_clock``) once
 the episode clock is anchored. It talks to real wall-time I/O, so ``owns_clock`` is True (C-3).
 """

    compiler: CalcActionCompiler
    timeouts: VMClientTimeouts
    lock_wait_lane_s: float
    lock_wait_reader_s: float
    read_retries: int
    read_retry_backoff_s: float
    clock: Callable[[], float] = time.monotonic
    session_factory: Callable[[], requests.Session] = requests.Session
    sleep: Callable[[float], None] = time.sleep
    owns_clock: bool = True
    _base_url: Optional[str] = field(default=None, init=False, repr=False)
    _local: threading.local = field(
        default_factory=threading.local, init=False, repr=False
    )
    _sessions: list[requests.Session] = field(
        default_factory=list, init=False, repr=False
    )
    _sessions_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )

    def __post_init__(self) -> None:
        if self.timeouts.calc_op_s <= self.timeouts.run_python_server_kill_s:
            raise ValueError(
                "vm.timeouts.calc_op_s must exceed run_python_server_kill_s : "
                f"{self.timeouts.calc_op_s} <= {self.timeouts.run_python_server_kill_s}"
            )
        if self.compiler.server_budget_s() >= self.timeouts.execute_s:
            raise ValueError(
                "the /execute server-side budget must be below the client timeout (C-8): "
                f"{self.compiler.server_budget_s()} >= {self.timeouts.execute_s}"
            )
        if self.read_retries < 0:
            raise ValueError("read_retries must be >= 0")

    @classmethod
    def from_config(
        cls,
        cfg: CalcConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        session_factory: Callable[[], requests.Session] = requests.Session,
        sleep: Callable[[float], None] = time.sleep,
    ) -> OSWorldHTTPVMClient:
        vm = cfg.calc.vm
        if vm.input_retries != 0:
            raise ValueError(
                "vm.input_retries must be 0: inputs are never retried (I-4)"
            )
        return cls(
            compiler=CalcActionCompiler.from_config(cfg),
            timeouts=VMClientTimeouts.from_config(cfg),
            lock_wait_lane_s=float(vm.lock_wait_s.lane),
            lock_wait_reader_s=float(vm.lock_wait_s.reader),
            read_retries=int(vm.read_retries),
            read_retry_backoff_s=float(vm.read_retry_backoff_s),
            clock=clock,
            session_factory=session_factory,
            sleep=sleep,
        )

    # ------------------------------------------------------------------ binding and sessions
    def bind(self, base_url: str) -> None:
        """Point the client at the VM of this episode (from the shim's reset; the port may change)."""
        if not isinstance(base_url, str) or not base_url.startswith(
            ("http://", "https://")
        ):
            raise ValueError(f"base_url must be an http(s) URL, got {base_url!r}")
        self._base_url = base_url.rstrip("/")

    @property
    def base_url(self) -> Optional[str]:
        return self._base_url

    def set_clock(self, clock: Callable[[], float]) -> None:
        self.clock = clock

    def _url(self, path: str) -> str:
        if self._base_url is None:
            raise VMClientNotBound(
                "VMClient.bind(base_url) was not called (C-36 reset gives it)"
            )
        return self._base_url + path

    def _session(self) -> requests.Session:
        s = getattr(self._local, "session", None)
        if s is None:
            s = self.session_factory()
            self._local.session = s
            with self._sessions_lock:
                self._sessions.append(s)
        return s

    def close(self) -> None:
        with self._sessions_lock:
            sessions, self._sessions = self._sessions, []
        for s in sessions:
            try:
                s.close()
            except (
                Exception
            ):  # closing is best effort; a dead socket has nothing to flush
                pass
        self._local = threading.local()

    # ------------------------------------------------------------------ raw HTTP
    def _post_json(
        self, path: str, payload: Mapping[str, Any], timeout_s: float
    ) -> tuple[Optional[int], Any, str, Optional[str], float, float]:
        """POST JSON; returns (status, decoded body or None, raw text, transport error, t_req, t_resp)."""
        url = self._url(path)
        t_req = self.clock()
        try:
            r = self._session().post(url, json=dict(payload), timeout=timeout_s)
        except requests.Timeout as exc:
            return (
                None,
                None,
                "",
                f"client timeout after {timeout_s} s ({type(exc).__name__})",
                t_req,
                self.clock(),
            )
        except requests.RequestException as exc:
            return (
                None,
                None,
                "",
                f"{type(exc).__name__}: {exc}"[:500],
                t_req,
                self.clock(),
            )
        t_resp = self.clock()
        text = r.text or ""
        try:
            body = r.json()
        except ValueError:
            body = None
        return r.status_code, body, text, None, t_req, t_resp

    # ------------------------------------------------------------------ data endpoints
    def screen_size(self) -> tuple[int, int]:
        url = self._url("/screen_size")
        t_req = self.clock()
        try:
            r = self._session().post(url, json={}, timeout=self.timeouts.read_op_s)
            body = r.json()
            if r.status_code != 200:
                raise VMTransportError(
                    f"/screen_size HTTP {r.status_code}",
                    http_status=r.status_code,
                    t_req=t_req,
                    t_resp=self.clock(),
                )
            return int(body["width"]), int(body["height"])
        except VMTransportError:
            raise
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise VMTransportError(
                f"/screen_size failed: {type(exc).__name__}: {exc}",
                t_req=t_req,
                t_resp=self.clock(),
            ) from exc

    def screenshot(self) -> tuple[bytes, float, float]:
        """PNG bytes with the cursor composited by the server (no hotspot correction), t_req, t_resp.

 Only the capturer thread (T4) calls this: the server writes every screenshot to one path.
 """
        url = self._url("/screenshot")
        t_req = self.clock()
        try:
            r = self._session().get(url, timeout=self.timeouts.screenshot_s)
        except requests.RequestException as exc:
            raise VMTransportError(
                f"/screenshot failed: {type(exc).__name__}: {exc}",
                t_req=t_req,
                t_resp=self.clock(),
            ) from exc
        t_resp = self.clock()
        if r.status_code != 200 or not r.content:
            raise VMTransportError(
                f"/screenshot HTTP {r.status_code}",
                http_status=r.status_code,
                t_req=t_req,
                t_resp=t_resp,
            )
        return r.content, t_req, t_resp

    def cursor_position(self) -> tuple[tuple[int, int], float]:
        url = self._url("/cursor_position")
        t_req = self.clock()
        try:
            r = self._session().get(url, timeout=self.timeouts.cursor_s)
            t_resp = self.clock()
            if r.status_code != 200:
                raise VMTransportError(
                    f"/cursor_position HTTP {r.status_code}",
                    http_status=r.status_code,
                    t_req=t_req,
                    t_resp=t_resp,
                )
            x, y = r.json()
            return (int(x), int(y)), t_resp
        except VMTransportError:
            raise
        except (requests.RequestException, ValueError, TypeError) as exc:
            raise VMTransportError(
                f"/cursor_position failed: {type(exc).__name__}: {exc}",
                t_req=t_req,
                t_resp=self.clock(),
            ) from exc

    def get_file(self, path: str, timeout_s: float) -> bytes:
        """Fetch a VM file (``POST /file`` with form field ``file_path``)."""
        url = self._url("/file")
        t_req = self.clock()
        try:
            r = self._session().post(url, data={"file_path": path}, timeout=timeout_s)
        except requests.RequestException as exc:
            raise VMFileError(
                f"/file {path}: {type(exc).__name__}: {exc}",
                t_req=t_req,
                t_resp=self.clock(),
            ) from exc
        t_resp = self.clock()
        if r.status_code != 200:
            detail = (r.text or "")[:200]
            raise VMFileError(
                f"/file {path}: HTTP {r.status_code} {detail}",
                http_status=r.status_code,
                t_req=t_req,
                t_resp=t_resp,
            )
        return r.content

    # ------------------------------------------------------------------ calc_ops and /execute
    def calc_op(
        self,
        op: str,
        args: dict[str, Any],
        *,
        mutating: bool,
        timeout_s: float,
        lock_wait_s: float,
    ) -> ExecResult:
        """POST ``/run_python`` with the compiled calc_ops code (C-8).

 ``mutating=True`` is a lane call: one attempt, and ``timeout_s`` must exceed the server's
 ``/run_python`` kill. ``mutating=False`` is a read call: MUTATING and VIEW ops are refused, and
 transport errors, effect-unknown replies and ``busy`` are retried ``read_retries`` times.

 Raises:
 ValueError: an op or argument calc_ops does not read, a refused read-side op, or a lane
 timeout at or below the server kill (programming errors, never VM failures).
 """
        world = getattr(self.compiler, "world_ops", None)  # a world's own VM-side ops (desktop.app_ops)
        if world is not None:
            cls = world.op_class(op)
            if cls is None:
                raise ValueError(f"unknown app_ops op {op!r}")
            if not mutating and cls != "read":
                raise ValueError(
                    f"calc_op(mutating=False) refuses {op!r} ({cls}): mutating and view ops go through the lane"
                )
        else:
            tables = getattr(self.compiler, "op_tables", None)  # ComputerUseWorld chart ops when enabled
            if op not in (tables()[0] if callable(tables) else CALC_OPS):
                raise ValueError(f"unknown calc_ops op {op!r}")
            if not mutating and (op in MUTATING_OPS or op in VIEW_OPS or op in CHART_MUTATING_OPS):
                raise ValueError(
                    f"calc_op(mutating=False) refuses {op!r}: MUTATING and VIEW ops go through the lane"
                )
        if timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        if mutating and timeout_s <= self.timeouts.run_python_server_kill_s:
            raise ValueError(
                f"lane call timeout {timeout_s} s must exceed the server's /run_python kill "
                f"({self.timeouts.run_python_server_kill_s} s), so the op process is gone when it returns"
            )
        code = self.compiler.calc_op_code(op, args, lock_wait_s)
        attempts = 1 if mutating else 1 + self.read_retries
        result: Optional[ExecResult] = None
        for attempt in range(1, attempts + 1):
            status, body, text, terr, t_req, t_resp = self._post_json(
                "/run_python", {"code": code}, timeout_s
            )
            if terr is not None:
                result = transport_failure(terr, t_req=t_req, t_resp=t_resp, op=op)
            else:
                result = parse_run_python_reply(
                    status, body, t_req=t_req, t_resp=t_resp, op=op, raw_text=text
                )
                if world is not None:  # the world's error object and effect
                    result = world_reply(result)
            result = replace(result, attempts=attempt)
            retryable = result.effect_unknown or result.busy
            if result.ok or not retryable or attempt == attempts:
                break
            self.sleep(self.read_retry_backoff_s * (2 ** (attempt - 1)))
        assert result is not None
        return result

    def execute(
        self,
        argv: list[str],
        *,
        mutating: bool,
        timeout_s: float,
        json_reply: Optional[bool] = None,
    ) -> ExecResult:
        """POST ``/execute`` with an argv the compiler prefixed (C-8). Never retried.

 ``json_reply`` None means: expect one JSON line exactly when the argv runs calc_ops.py or
 notify.py.

 Raises:
 ValueError: the argv lacks the ``timeout -k 0.5 <kill_s>`` prefix, or the server-side budget
 is not below ``timeout_s``.
 """
        argv = [str(a) for a in argv]
        own = _world_long_budget(self.compiler, argv)  # slice 7: a world pop-up that waits longer
        if own is not None:
            if own >= timeout_s:
                raise ValueError(f"/execute client timeout {timeout_s} s must exceed the argv's own server-side "
                                 f"budget {own} s")
        elif not self.compiler.has_prefix(argv):
            raise ValueError(
                "every /execute argv must carry the server-side timeout prefix "
                f"{self.compiler.execute_prefix()} (C-8); use CalcActionCompiler"
            )
        elif self.compiler.server_budget_s() >= timeout_s:
            raise ValueError(
                f"/execute client timeout {timeout_s} s must exceed the server-side budget "
                f"{self.compiler.server_budget_s()} s"
            )
        expect_json = _argv_runs_json_script(argv) if json_reply is None else json_reply
        status, body, text, terr, t_req, t_resp = self._post_json(
            "/execute", {"command": argv, "shell": False}, timeout_s
        )
        if terr is not None:
            return transport_failure(
                terr, t_req=t_req, t_resp=t_resp, endpoint="execute"
            )
        return parse_execute_reply(
            status,
            body,
            json_reply=expect_json,
            t_req=t_req,
            t_resp=t_resp,
            raw_text=text,
        )

    def setup_activate_window(self, name: str, strict: bool) -> ExecResult:
        """Postconfig ``activate_window`` (R-13: ``Orders.xlsx``, non-strict) through the server."""
        url = self._url("/setup/activate_window")
        t_req = self.clock()
        try:
            r = self._session().post(
                url,
                json={"window_name": name, "strict": bool(strict)},
                timeout=self.timeouts.setup_s,
            )
        except requests.RequestException as exc:
            return transport_failure(
                f"{type(exc).__name__}: {exc}"[:500],
                t_req=t_req,
                t_resp=self.clock(),
                endpoint="setup_activate_window",
            )
        return parse_setup_reply(
            r.status_code, r.text or "", t_req=t_req, t_resp=self.clock()
        )

    # ------------------------------------------------------------------ conveniences for callers
    def lane_calc_op(self, op: str, args: dict[str, Any]) -> ExecResult:
        """A lane input with the configured lane timeout and lock wait (``calc_op_s``, ``lock_wait_s.lane``)."""
        return self.calc_op(
            op,
            args,
            mutating=True,
            timeout_s=self.timeouts.calc_op_s,
            lock_wait_s=self.lock_wait_lane_s,
        )

    def read_calc_op(self, op: str, args: dict[str, Any]) -> ExecResult:
        """A read with the configured reader timeout and lock wait (``read_op_s``, ``lock_wait_s.reader``)."""
        return self.calc_op(
            op,
            args,
            mutating=False,
            timeout_s=self.timeouts.read_op_s,
            lock_wait_s=self.lock_wait_reader_s,
        )

    def lane_execute(self, argv: list[str]) -> ExecResult:
        """A lane ``/execute`` input with the configured client timeout (``execute_s``)."""
        return self.execute(argv, mutating=True, timeout_s=self.timeouts.execute_s)
