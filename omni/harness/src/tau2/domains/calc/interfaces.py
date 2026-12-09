# typing.Protocol contracts between the calc packages (harness, adapter, user, metrics)
"""The team's contract: one ``typing.Protocol`` per cross-package interface of the CalcWorld pilot.

Concrete classes live where the spec puts them (``orchestrator/action_executor.py``,
``domains/calc/vm/client.py``, ``domains/calc/screen.py``, ``voice/audio_native/gemini/...``) and satisfy
these protocols structurally; nothing here needs to be subclassed. Every protocol is
``runtime_checkable`` so ``CalcRuntime.check_required()`` can fail closed on a missing method (C-1).

Rules this module keeps:

- Signatures are copied from the spec text (each docstring cites its item). Where the spec gives no
 signature, the one chosen here says "Chosen here" and is recorded in the types package report.
- Data shapes that cross packages (``ScreenFrame``, ``ExecResult``, ``ActionRecord``,...) are protocols
 too. Frozen dataclasses are matched by read-only properties, mutable ones by plain attributes.
- No runtime import of calc implementation modules: only stdlib, ``typing`` and
 ``tau2.orchestrator.calc_types``. Everything else is imported under ``TYPE_CHECKING``, so the user
 package may import this module without crossing its firewall (USER_SIM 6.4).

Times are ``t_mono`` seconds on the ``EpisodeClock`` (C-3, invariant I-11) unless a name ends in
``_ms`` or says otherwise.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Optional, Protocol, runtime_checkable

from tau2.orchestrator.calc_types import ActionState, ActionStateName, Actor

if TYPE_CHECKING:
    import numpy as np

    from tau2.data_model.message import UserMessage
    from tau2.data_model.voice import ElevenLabsTTSConfig
    from tau2.domains.calc.config import CalcConfig

__all__ = [
    # aliases
    "InboxSource",
    "CancelSource",
    "OrphanReason",
    "ReaderQueue",
    "ArtifactMode",
    "ProbeReason",
    "NotifyCloseReason",
    "DeliveryPath",
    "AudioChannel",
    # time (C-3, C-4)
    "EpisodeClock",
    "PaceRecord",
    "Pacer",
    # inbox and record (C-5, C-6)
    "InboxItem",
    "EventSink",
    "HarnessInbox",
    "RunLogger",
    "ArtifactWriter",
    # lane (C-7, C-9, C-10, C-11)
    "ActionRecord",
    "HoldRule",
    "HoldBinding",
    "CancelReport",
    "ActionView",
    "QuiesceReport",
    "InputLane",
    "ActionResultSink",
    # vm (C-8, C-15, C-36)
    "ExecResult",
    "VMClient",
    "ResetReport",
    "VMLease",
    "ViewSnapshot",
    "VMReader",
    "GeometryService",
    "GradeReport",
    "OSWorldShim",
    # screen (C-12) and probe (C-16)
    "ScreenFrame",
    "CaptureStats",
    "FrameRing",
    "KeyframeLog",
    "ScreenCapturer",
    "StateProbe",
    # adapter side (ADAPTER 6, 7, 8.3)
    "AgentFrameSender",
    "PerceptionExecutor",
    "PerceptionResultSink",
    "HostToolOutcome",
    "HostToolRouter",
    # apparatus (C-18) and gates (C-27)
    "RegionBox",
    "RegionResolver",
    "Apparatus",
    "BudgetGate",
    # user side (USER_SIM 3.5, 10.3)
    "RenderedUtterance",
    "PrerenderReport",
    "StockBank",
    "TTSResult",
    "TTSBackend",
    # metrics (METRICS 1.5, 1.6)
    "ASRWord",
    "ASRResult",
    "ASRBackend",
    "ForcedAligner",
]

# ---------------------------------------------------------------------------------------------
# Shared literal aliases
# ---------------------------------------------------------------------------------------------

# C-5
InboxSource = Literal[
    "lane", "reader", "capture", "perception", "probe", "adapter", "apparatus"
]
# C-7, equal to the ADAPTER 8.1 set
CancelSource = Literal["server", "agent_tool", "frozen", "session_lost"]
# C-7 ActionRecord.orphan_reason
OrphanReason = Literal["frozen", "quiesce", "session_lost"]
ReaderQueue = Literal["perception", "geometry", "probe"]  # C-15
ArtifactMode = Literal["file", "jsonl", "pcm_append"]  # C-6
ProbeReason = Literal["initial", "periodic", "final"]  # C-16
NotifyCloseReason = Literal["persist", "quiesce"]  # C-18
DeliveryPath = Literal["V", "F"]  # ADAPTER 7.5
AudioChannel = Literal["user_16k", "agent_played_24k", "desktop_16k"]  # C-28; desktop_16k: desktop sound on only


# =============================================================================================
# Time (harness C-3, C-4)
# =============================================================================================


@runtime_checkable
class EpisodeClock(Protocol):
    """Episode clock (harness C-3): ``now()`` is ``time.monotonic() - episode_t0``.

 ADAPTER Section 8: the adapter loop's ``loop.time() - episode_t0`` is the same clock.
 ``owns_clock`` is False for a ``ManualClock`` (tests, ``run.clock = manual``); ``assert_pausable``
 allows a manual clock only if agent, VM and user all have ``owns_clock = False``.
 """

    owns_clock: bool
    episode_t0: float

    def now(self) -> float: ...


@runtime_checkable
class PaceRecord(Protocol):
    """Pacing values of one tick for its row (harness C-3, C-4, brief R-15). Chosen here: C-4 says
 ``begin`` "records lag, debt, window" without naming the accessor; this is its shape."""

    @property
    def k(self) -> int: ...
    @property
    def t_mono_start(self) -> float: ...
    @property
    def sim_time_s(self) -> float: ...
    @property
    def deadline_mono(self) -> float: ...
    @property
    def loop_lag_ms(self) -> float: ...
    @property
    def audio_debt_ms(self) -> float: ...
    @property
    def pace_window_ms(self) -> float: ...
    @property
    def reanchored(self) -> bool: ...
    @property
    def forgiven_ms(self) -> float: ...


@runtime_checkable
class Pacer(Protocol):
    """Anchored tick deadlines with bounded catch-up (harness C-4, brief R-15).

 ``Pacer(clock, tick_s, cfg: PacingCfg)``. ``begin(k, t0)`` returns ``deadline_k = max(anchor +
 k*tick_s, t0 + tick_s*(1 - max_catchup_frac))``; above ``reanchor_ms`` of debt it re-anchors once
 (event ``pacing_reanchor``). ``last`` (chosen here) is the record of the latest ``begin``.
 """

    def start(self) -> None: ...
    def begin(self, k: int, t0: float) -> float: ...
    @property
    def last(self) -> Optional[PaceRecord]: ...


# =============================================================================================
# Inbox and record (harness C-5, C-6)
# =============================================================================================


@runtime_checkable
class InboxItem(Protocol):
    """One posted item (harness C-5 ``InboxItem``, frozen): drained in ``(t_mono, seq)`` order."""

    @property
    def t_mono(self) -> float: ...
    @property
    def t_posted(self) -> float: ...
    @property
    def seq(self) -> int: ...
    @property
    def source(self) -> InboxSource: ...
    @property
    def kind(self) -> str: ...
    @property
    def payload(self) -> Any: ...


@runtime_checkable
class EventSink(Protocol):
    """ADAPTER ``EventSink`` (ADAPTER Sections 2, 10; harness C-5): post from any thread.

 Worker threads and the adapter loop post here; only the loop thread emits to ``events.jsonl``
 (R9 C2). ``t_mono`` is the event's own stamp (arrival, send return or claim), never the post time.
 """

    def post(self, t_mono: float, kind: str, payload: Any, *, source: str) -> None: ...


@runtime_checkable
class HarnessInbox(EventSink, Protocol):
    """The harness inbox (harness C-5): ``post`` from any thread, ``drain`` on the loop only.

 ``drain(cutoff)`` returns every item with ``t_mono < cutoff`` posted before the call, in
 ``(t_mono, seq)`` order; later items are held for the next drain (evidence cutoff, Section 2.3).
 """

    def drain(self, cutoff: float) -> list[InboxItem]: ...


@runtime_checkable
class RunLogger(Protocol):
    """Line-flushed run record writer, loop thread only (harness C-6; egoqa record guarantees).

 ``emit`` and ``write_row`` assert the loop thread and never raise (write errors are counted, capped
 at ``logging.max_write_errors``); ``emit`` returns the event ``seq``. ``finalize`` writes
 ``MANIFEST.sha256`` and then ``run_meta.json`` last (invariant I-13).
 """

    def emit(self, kind: str, tick: int, t_mono: float, /, **payload: Any) -> int: ...
    def write_row(self, row: dict[str, Any]) -> None: ...
    def write_action(self, rec: ActionRecord) -> None: ...
    def finalize(self, meta: dict[str, Any]) -> None: ...


@runtime_checkable
class ArtifactWriter(Protocol):
    """FIFO writer thread for JPEGs, snapshots and raw PCM (harness C-6; daemon thread T8).

 ``put`` never blocks the caller; ``close(timeout_s)`` flushes and returns its stats dict.
 """

    def start(self) -> None: ...
    def put(
        self, relpath: str, data: bytes | dict[str, Any], mode: ArtifactMode
    ) -> None: ...
    def close(self, timeout_s: float) -> dict[str, Any]: ...


# =============================================================================================
# InputLane (harness C-7, C-9, C-10, C-11; ADAPTER Section 8)
# =============================================================================================


@runtime_checkable
class ActionRecord(Protocol):
    """One VM effect on the lane (harness C-7 ``ActionRecord``, a mutable dataclass).

 The concrete class is in ``orchestrator/action_executor.py``; build records with it. ``state`` is an
 ``ActionState``; "held" is QUEUED with ``held_by_request`` set and ``t < held_until``.
 """

    action_id: str
    actor: Actor
    call_id: Optional[str]
    name: str
    args: dict[str, Any]
    # "gemini" | "beat:B1" | "llm" | "apparatus:B3" | "apparatus:postconfig"
    source: str
    t_issued: float
    session_gen: int
    t_submitted: Optional[float]
    lane_seq: Optional[int]
    held_until: Optional[float]
    held_by_request: Optional[str]
    hold_capped: bool
    state: ActionState
    t_started: Optional[float]
    t_completed: Optional[float]
    t_cancel_requested: Optional[float]
    cancel_source: Optional[CancelSource]
    orphan_reason: Optional[str]
    t_result_sent: Optional[float]
    result: Optional[dict[str, Any]]
    error: Optional[str]
    error_code: Optional[str]
    state_after: Optional[dict[str, Any]]
    cells_changed: Optional[list[str]]
    healed: Optional[dict[str, Any]]
    effect_unknown: bool
    http_status: Optional[int]
    vm_rc: Optional[int]
    vm_stderr_tail: Optional[str]
    exec_ms: Optional[float]
    lane_wait_ms: Optional[float]
    delivery_lag_ms: Optional[float]
    duplicate_of: Optional[str]


@runtime_checkable
class HoldRule(Protocol):
    """Armed hold compiled from USER_SIM ``HoldStartSpec`` (harness C-7 ``HoldRule``, frozen)."""

    @property
    def request_id(self) -> str: ...
    @property
    def beat_id(self) -> str: ...
    @property
    def action_names(self) -> frozenset[str]: ...
    @property
    def t_armed(self) -> float: ...
    @property
    def min_after_issue_s(self) -> float: ...
    @property
    def after_line_end_s(self) -> float: ...
    @property
    def max_hold_s(self) -> float: ...
    @property
    def max_holds(self) -> int: ...
    @property
    def rearm_if_unused(self) -> bool: ...


@runtime_checkable
class HoldBinding(Protocol):
    """A hold bound to one agent action (harness C-7 ``HoldBinding``, mutable)."""

    request_id: str
    action_id: str
    bound_at: Literal["submit", "arm"]
    t_bound: float
    provisional_until: float  # t_issued + max_hold_s
    cue_last_tick: Optional[int]
    played_end: Optional[float]
    state: Literal["provisional", "pending_update", "final", "capped", "released"]


@runtime_checkable
class CancelReport(Protocol):
    """``cancel_pending`` report, three lists (harness C-7, C-10; ADAPTER 8.3 rule 5).

 ``cancelled``: cancelled now, never ran; ``cancelled_by_server``: server cancels in the last
 ``lane.server_cancel_report_window_s`` (15 s); ``already_applied``: started before the request.
 """

    cancelled: list[ActionRecord]
    cancelled_by_server: list[ActionRecord]
    already_applied: list[ActionRecord]


@runtime_checkable
class ActionView(Protocol):
    """Loop-owned view of one lane record as of the last drain (harness C-7 ``views()``, C-17).

 Chosen here: C-7 names ``ActionView`` without fields. These are the fields ``TriggerViewBuilder``
 needs for ``AgentActionView`` and ``UserActionView`` (USER_SIM 4.1) and the row's ``lane`` summary;
 no args, no results.
 """

    @property
    def action_id(self) -> str: ...
    @property
    def actor(self) -> Actor: ...
    @property
    def name(self) -> str: ...
    @property
    def source(self) -> str: ...
    @property
    def state(self) -> ActionStateName: ...
    @property
    def t_issued(self) -> float: ...
    @property
    def t_state(self) -> float: ...
    @property
    def t_completed(self) -> Optional[float]: ...
    @property
    def held_until(self) -> Optional[float]: ...
    @property
    def held_by_request(self) -> Optional[str]: ...


@runtime_checkable
class QuiesceReport(Protocol):
    """Result of ``InputLane.quiesce`` (harness C-7, C-20). Chosen here: C-20 describes what quiesce
 does (QUEUED AGENT and USER records ORPHANED, wait for the STARTED one) but not the report fields."""

    # action ids sent to ORPHANED (orphan_reason quiesce)
    @property
    def orphaned(self) -> Sequence[str]: ...
    # the STARTED record waited for, if any
    @property
    def waited_action_id(self) -> Optional[str]: ...
    @property
    def timed_out(self) -> bool: ...  # the STARTED record had not finished by timeout_s
    @property
    def wait_ms(self) -> float: ...


@runtime_checkable
class InputLane(Protocol):
    """The one actor-tagged VM input lane (harness C-7, C-10, C-11; ADAPTER Section 8).

 Every public method is thread-safe and non-blocking except ``quiesce`` and ``close`` (post-loop).
 One VM op in flight end to end; USER before APPARATUS before AGENT; no input retries; an AGENT head
 with ``now < held_until`` is not eligible. ``on_terminal`` callbacks run on the worker after the
 lane lock is released, each in its own try/except, for every actor and for ORPHANED (C-7).

 ``start`` and ``close`` are chosen here: C-19 and Section 2.1 start and join "the lane input worker"
 without naming the methods. ``vm_suspect`` (chosen here) feeds the row's ``lane`` summary.
 """

    def start(self) -> None: ...
    def submit(self, rec: ActionRecord) -> ActionRecord: ...
    def cancel(
        self, call_ids: list[str], source: Literal["server"], t_mono: float
    ) -> list[ActionRecord]: ...
    def cancel_pending(
        self, actor: Actor, source: Literal["agent_tool"], t_mono: float
    ) -> CancelReport: ...
    def on_terminal(
        self, callback: Callable[[ActionRecord], None], *, name: str
    ) -> None: ...
    def arm_hold(self, rule: HoldRule) -> Optional[HoldBinding]: ...
    def disarm_hold(self, request_id: str) -> None: ...
    def update_hold(
        self,
        request_id: str,
        action_id: str,
        *,
        played_end: Optional[float],
        release_now: bool,
        t_mono: float,
    ) -> float: ...
    def freeze(self, actors: set[Actor], reason: str) -> None: ...
    def views(self) -> list[ActionView]: ...
    def quiesce(self, timeout_s: float) -> QuiesceReport: ...
    def close(self, timeout_s: float) -> None: ...
    @property
    def vm_suspect(self) -> bool: ...


@runtime_checkable
class ActionResultSink(Protocol):
    """Adapter side of the lane's terminal callback (harness C-7, C-9; ADAPTER 8.2, G10, G29).

 ``CalcGeminiAdapter.deliver_action_result(rec)`` is registered with ``lane.on_terminal`` at build
 step B7. It never blocks: a ``call_soon_threadsafe`` hop to the adapter loop, which re-reads lane and
 registry state there and takes the sending claim; after ``disconnect()`` set ``_closed`` it records
 the call ORPHANED(``session_lost``) synchronously and never touches the loop.
 """

    def deliver_action_result(self, rec: ActionRecord) -> None: ...


# =============================================================================================
# VM (harness C-8, C-15, C-36)
# =============================================================================================


@runtime_checkable
class ExecResult(Protocol):
    """Parsed reply of one VM call (harness C-8 ``ExecResult``, frozen; README_VM 1.3).

 HTTP 200 alone is never success: ``ok`` needs ``vm_rc == 0`` and the calc_ops JSON ``ok`` flag.
 ``effect_unknown`` is True when the process died mid-op (``vm_rc != 0`` or no JSON line), on HTTP
 500 (the server's 30 s kill), on a transport error or client timeout, and after a failed rollback.
 """

    @property
    def ok(self) -> bool: ...
    @property
    def http_status(self) -> Optional[int]: ...
    # /run_python "return_code" (0 even on a failed op); /execute "returncode"
    @property
    def vm_rc(self) -> Optional[int]: ...
    @property
    def payload(self) -> Optional[dict[str, Any]]: ...  # the single calc_ops JSON line
    @property
    def error_code(self) -> Optional[str]: ...
    @property
    def error(self) -> Optional[str]: ...
    @property
    def transport_error(self) -> Optional[str]: ...
    @property
    def effect_unknown(self) -> bool: ...
    @property
    def stdout_tail(self) -> str: ...
    @property
    def stderr_tail(self) -> str: ...
    @property
    def t_req(self) -> float: ...
    @property
    def t_resp(self) -> float: ...


@runtime_checkable
class VMClient(Protocol):
    """HTTP client of the OSWorld VM server (harness C-8).

 ``screenshot`` is called only by the capturer thread (T4); mutating ``calc_op``/``execute`` only by
 the lane worker (T2); ``calc_op(mutating=False)`` refuses MUTATING and VIEW ops. ``bind`` takes the
 base URL from each reset (the docker provider may change the port, RV7 A-6).
 """

    owns_clock: bool

    def bind(self, base_url: str) -> None: ...
    def screen_size(self) -> tuple[int, int]: ...
    def screenshot(self) -> tuple[bytes, float, float]: ...  # PNG, t_req, t_resp
    def cursor_position(self) -> tuple[tuple[int, int], float]: ...
    def calc_op(
        self,
        op: str,
        args: dict[str, Any],
        *,
        mutating: bool,
        timeout_s: float,
        lock_wait_s: float,
    ) -> ExecResult: ...  # POST /run_python
    def execute(
        self, argv: list[str], *, mutating: bool, timeout_s: float
    ) -> ExecResult: ...  # POST /execute
    def setup_activate_window(
        self, name: str, strict: bool
    ) -> ExecResult: ...  # postconfig step
    def get_file(self, path: str, timeout_s: float) -> bytes: ...  # /file


@runtime_checkable
class ResetReport(Protocol):
    """Reply of a VM reset through the OSWorld shim (harness C-8 ``ResetReport``, C-36 ``reset``)."""

    @property
    def base_url(self) -> str: ...
    @property
    def host(self) -> str: ...
    @property
    def port(self) -> int: ...
    @property
    def t_reset_s(self) -> float: ...
    @property
    def setup_ok(self) -> bool: ...
    @property
    def marker_absent(self) -> bool: ...  # RV7 A-24
    @property
    def shim_log(self) -> str: ...


@runtime_checkable
class VMLease(Protocol):
    """One VM per episode (harness C-8 ``VMLease``).

 ``VMLease.acquire(cfg)`` starts nothing in the tau2 process (no ``desktop_env`` import);
 ``reset(sidecar_path_abs)`` runs ``DesktopEnv.reset(task_config=sidecar)`` through the OSWorld shim
 (C-36) and returns the new base URL; ``release()`` is idempotent.
 """

    @classmethod
    def acquire(cls, cfg: CalcConfig) -> VMLease: ...
    def reset(self, sidecar_path_abs: str) -> ResetReport: ...
    def release(self) -> None: ...


@runtime_checkable
class ViewSnapshot(Protocol):
    """GeometryService view snapshot (harness C-15 ``ViewSnapshot``, frozen; ADAPTER 7.2)."""

    @property
    def view_epoch(self) -> int: ...
    @property
    def t_resp(self) -> float: ...
    @property
    def sheet_shown(self) -> str: ...
    @property
    def visible_range(self) -> str: ...
    @property
    def zoom_pct(self) -> int: ...
    @property
    def col_edges(self) -> Mapping[str, tuple[int, int]]: ...
    @property
    def row_edges(self) -> Mapping[int, tuple[int, int]]: ...
    @property
    def frozen_or_split(self) -> Any: ...
    @property
    def dialog(self) -> Optional[str]: ...
    @property
    def edit_mode(self) -> bool: ...


@runtime_checkable
class VMReader(Protocol):
    """Read-only VM ops on two daemon workers (harness C-15; RV1 #20).

 ``perception`` goes to T3a; ``geometry`` (before) ``probe`` to T3b, so a ``read_cells`` never waits
 behind a geometry refresh. Ops by their calc_ops 2.0 names only (``read_cells``, ``get_view``,
 ``cell_to_screen``, ``ui_rect``, ``state_snapshot``, ``ping``). ``start``/``close`` chosen here
 (Section 2.1 P3 starts "VMReader workers"; C-19 joins them with a 2 s bound).
 """

    def start(self) -> None: ...
    def submit(
        self, op: str, args: dict[str, Any], *, queue: ReaderQueue, tag: str
    ) -> Future[ExecResult]: ...
    def view_snapshot(self) -> ViewSnapshot: ...
    def close(self, timeout_s: float) -> None: ...


@runtime_checkable
class GeometryService(Protocol):
    """Cached view geometry (harness C-15; ADAPTER 7.2).

 ``request_refresh`` is non-blocking (lane callbacks); ``refresh(reason, wait_s)`` only pre-loop and on
 T3; ``rect`` returns ``(x, y, w, h)`` of an A1 cell in screen px, or None when not visible.
 """

    def current(self) -> Optional[ViewSnapshot]: ...
    def request_refresh(self, reason: str) -> None: ...
    def refresh(self, reason: str, wait_s: float = 0.0) -> Optional[ViewSnapshot]: ...
    def rect(
        self, snap: ViewSnapshot, a1: str
    ) -> Optional[tuple[int, int, int, int]]: ...


@runtime_checkable
class GradeReport(Protocol):
    """Reply of the shim's ``evaluate`` (harness C-36, C-21): official score, per-rule vector, diagnostics.

 ``official`` is None with ``exception`` named when grading failed (C-36); the versions dict holds
 ``python, pandas, openpyxl, osworld_commit, table_py_sha256``.
 """

    @property
    def ok(self) -> bool: ...
    @property
    def official(self) -> Optional[float]: ...
    # entries {index, id, type, score, exception}
    @property
    def rules(self) -> Sequence[Mapping[str, Any]]: ...
    @property
    def diagnostics(self) -> Mapping[str, Any]: ...
    @property
    def versions(self) -> Mapping[str, Any]: ...
    @property
    def exception(self) -> Optional[str]: ...


@runtime_checkable
class OSWorldShim(Protocol):
    """Client of the long-lived OSWorld-venv subprocess (harness C-36; RV7 A-6, A-14).

 One JSON request line per command on stdin, one JSON reply line on stdout. ``evaluate`` runs the
 unmodified ``compare_table`` officially and per rule, then the world's diagnostics ``diagnose``.
 ``diagnostics_path`` is chosen here as a keyword (the shim command carries it, C-21's call does not).
 """

    def start(self) -> Mapping[str, Any]: ...  # {ok, pid}
    def reset(self, sidecar_path: str) -> ResetReport: ...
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
    ) -> GradeReport: ...
    def stop(self) -> None: ...


# =============================================================================================
# Screen (harness C-12) and state probe (C-16)
# =============================================================================================


@runtime_checkable
class ScreenFrame(Protocol):
    """One capture (harness C-12 ``ScreenFrame``, frozen). ``seq`` is the capture id (R-6).

 ``agent_jpeg`` is pre-encoded at the settings' ``FramePolicy`` (None without video); ``user_jpeg`` and
 ``user_thumb`` are already masked (1024 px q70; 256x144 gray), so unmasked pixels never reach the
 user (USER_SIM 6.2); ``thumb`` is the 480x270 gray E2 input.
 """

    @property
    def seq(self) -> int: ...
    @property
    def t_req(self) -> float: ...
    @property
    def t_resp(self) -> float: ...
    @property
    def w(self) -> int: ...
    @property
    def h(self) -> int: ...
    @property
    def native_jpeg(self) -> bytes: ...
    @property
    def rgb_sha256(self) -> str: ...
    @property
    def thumb(self) -> np.ndarray: ...
    @property
    def agent_jpeg(self) -> Optional[bytes]: ...
    @property
    def user_jpeg(self) -> bytes: ...
    @property
    def user_thumb(self) -> np.ndarray: ...
    @property
    def cursor_xy(self) -> Optional[tuple[int, int]]: ...
    @property
    def t_cursor(self) -> Optional[float]: ...
    @property
    def view_epoch(self) -> Optional[int]: ...


@runtime_checkable
class CaptureStats(Protocol):
    """Capturer statistics for the InfraGate and validity (harness C-12, C-27; RV2 #14). Chosen here:
 C-12 says "p50/p95 of t_resp - t_req, gaps" without field names."""

    @property
    def n_captures(self) -> int: ...
    @property
    def latency_p50_ms(self) -> Optional[float]: ...
    @property
    def latency_p95_ms(self) -> Optional[float]: ...
    @property
    def max_gap_s(self) -> float: ...
    @property
    def total_gap_s(self) -> float: ...


@runtime_checkable
class FrameRing(Protocol):
    """Thread-safe ring of native captures, capacity ``ring_s * capture_fps`` (harness C-12).

 Frames with ``seq <= floor`` are never served (``set_floor``, C-27, invariant I-7).
 ``newest_before(t)`` is the newest capture with ``t_resp < t``.
 """

    def put(self, f: ScreenFrame) -> None: ...
    def set_floor(self, seq: int) -> None: ...
    def newest_before(self, t: float) -> Optional[ScreenFrame]: ...
    def at_or_before(self, t: float) -> Optional[ScreenFrame]: ...
    def get(self, seq: int) -> Optional[ScreenFrame]: ...


@runtime_checkable
class KeyframeLog(Protocol):
    """Whole-episode keyframes: every sent frame and every first post-action frame (harness C-12)."""

    def add(self, f: ScreenFrame, reason: str) -> None: ...
    def at_or_before(self, t: float) -> Optional[ScreenFrame]: ...


@runtime_checkable
class ScreenCapturer(Protocol):
    """The only ``/screenshot`` caller, single flight at ``capture_fps`` (harness C-12; R1 3.2).

 ``capture_now(timeout_s, after_t=t)`` reuses an in-flight capture whose ``t_req >= after_t`` instead
 of queueing another (RV1 #20, ADAPTER 7.1) and returns None after ``timeout_s`` (0.4 s).
 """

    def start(self) -> None: ...
    def capture_now(
        self, timeout_s: float = 0.4, *, after_t: Optional[float] = None
    ) -> Optional[ScreenFrame]: ...
    def stats(self) -> CaptureStats: ...
    def stop(self) -> CaptureStats: ...


@runtime_checkable
class StateProbe(Protocol):
    """Periodic ``state_snapshot`` for claim timing only (harness C-16, RV2 #3).

 ``request`` is non-blocking and coalesced (``initial`` and ``final`` are awaited by their callers);
 ``tick(t0)`` runs on the loop, schedules the periodic snapshot and does no I/O.
 """

    def request(self, reason: ProbeReason) -> None: ...
    def tick(self, t0: float) -> None: ...


# =============================================================================================
# Adapter side (ADAPTER Sections 6, 7, 8.3; harness C-9, C-10, C-13)
# =============================================================================================


@runtime_checkable
class AgentFrameSender(Protocol):
    """The one owner of agent frame decisions (ADAPTER Section 6, G17, G30; brief R-6, R-7; harness C-13).

 The orchestrator calls ``decide(t_slot)`` once per slot boundary at S5 and passes the result as
 ``run_tick(video_frames=[f])``; ``notify_completed`` is registered on ``lane.on_terminal`` for every
 actor; the ``HarnessRequestExecutor`` opens dense windows on ``dwell``; perception claims slots.
 """

    def notify_completed(self, t_mono: float, actor: str, action_id: str) -> None: ...
    def set_dense_window(self, t_from: float, t_to: float, reason: str) -> None: ...
    def claim_next_free_slot(self, t_ready: float, call_id: str) -> float: ...
    def request_live_refresh(self, t_after: float, call_id: str) -> None: ...
    def decide(self, t_slot: float) -> Optional[ScreenFrame]: ...
    def reanchor(self, t_mono: float) -> None: ...


@runtime_checkable
class PerceptionResultSink(Protocol):
    """Adapter port the PerceptionExecutor delivers through (ADAPTER 7.5, 8.2, 8.4). Chosen here.

 Path V: the adapter sends ``image_jpeg`` as a video message at ``image_slot_t`` (claimed by the
 executor through ``AgentFrameSender.claim_next_free_slot``), then the text ``toolResponse``, then
 calls ``AgentFrameSender.request_live_refresh`` (E4). Path F: one ``toolResponse`` with the image in
 ``parts`` (``image_slot_t`` None). Text tools (``read_cells``, ``get_view``) have no image. The adapter
 takes the sending claim, so a server-cancelled id is never answered (R-17).
 """

    def deliver_perception_result(
        self,
        call_id: str,
        name: str,
        response: Mapping[str, Any],
        *,
        image_jpeg: Optional[bytes],
        image_slot_t: Optional[float],
        path: DeliveryPath,
        timings: Mapping[str, float],
    ) -> None: ...


@runtime_checkable
class PerceptionExecutor(Protocol):
    """Perception host tools ``look, zoom, recall, read_cells, get_view`` (ADAPTER Section 7, G18, G30).

 Runs on its own worker (T5), never the tick thread or the lane; BLOCKING by default (7.6 fallback).
 ``submit`` (named in harness Section 2.4) returns at once; the result goes to the adapter's
 ``PerceptionResultSink``. ``cancel`` drops the result of an in-flight call (server cancellation,
 ADAPTER 8.3 rule 4). ``close(timeout_s)`` at quiesce (C-20) finishes or drops in-flight calls and
 returns ``{"dropped": [call_id,...],...}`` (event ``perception_dropped``). ``start`` at P8.
 The ``submit``, ``cancel`` and ``close`` parameter lists are chosen here.
 """

    def start(self) -> None: ...
    def submit(
        self, call_id: str, name: str, args: Mapping[str, Any], t_call: float
    ) -> None: ...
    def cancel(self, call_id: str, t_mono: float) -> bool: ...
    def close(self, timeout_s: float) -> Mapping[str, Any]: ...


@runtime_checkable
class HostToolOutcome(Protocol):
    """What ``HostToolRouter.handle`` returns (ADAPTER 8.3 rule 5). Chosen here.

 ``output`` is the BLOCKING ``toolResponse`` output, for ``cancel_pending``
 ``{"status": "ok", "cancelled": [...], "cancelled_by_server": [...], "already_applied": [...]}`` with
 entries ``{call_id, action, sheet, range}``. ``report`` is the lane's ``CancelReport``; every action in
 its ``cancelled`` and ``already_applied`` lists then gets exactly one SILENT closure from the adapter.
 """

    @property
    def output(self) -> Mapping[str, Any]: ...
    @property
    def report(self) -> Optional[CancelReport]: ...


@runtime_checkable
class HostToolRouter(Protocol):
    """Harness-answered host tools, today ``cancel_pending`` (ADAPTER 8.3 rule 5, G20; harness C-10).

 ``HostToolRouter(lane)``; ``handle`` runs on the adapter loop at ``toolCall`` arrival, calls
 ``lane.cancel_pending(Actor.AGENT, "agent_tool", t_mono)`` and never blocks. ``names`` is the call's
 ``host_tools`` (``{"cancel_pending"}``). ``handle``'s parameter list is chosen here.
 """

    @property
    def names(self) -> frozenset[str]: ...
    def handle(
        self, call_id: str, name: str, args: Mapping[str, Any], t_mono: float
    ) -> HostToolOutcome: ...


# =============================================================================================
# Apparatus (harness C-18) and gates (harness C-27)
# =============================================================================================


@runtime_checkable
class RegionBox(Protocol):
    """A resolved pointable region (harness C-18 ``RegionBox``; brief.yaml ``pointable_regions``). Chosen
 here: C-18 names the type without fields. Boxes are ``(x0, y0, x1, y1)``; ``*_norm`` in 0 to 1000
 screen units (the user's pointer units, USER_SIM 7.5); ``aim_px`` is the op's ``aim`` (R-14)."""

    @property
    def name(self) -> str: ...
    @property
    def sheet(self) -> Optional[str]: ...
    @property
    def box_px(self) -> tuple[int, int, int, int]: ...
    @property
    def box_norm(self) -> tuple[int, int, int, int]: ...
    @property
    def aim_px(self) -> Optional[tuple[int, int]]: ...
    @property
    def op_reply(self) -> Mapping[str, Any]: ...


@runtime_checkable
class RegionResolver(Protocol):
    """Resolves brief.yaml regions with ``cell_to_screen`` and ``ui_rect`` (harness C-18; R-14).

 ``regions`` maps a region name to its brief.yaml entry (``resolve: {op, args}``, ``sheet``,
 ``aim_from``). ``request_reresolve`` is the non-blocking lane callback after a scroll or a sheet
 change (C-7 terminal callbacks).
 """

    def resolve_all(self, regions: Mapping[str, Any]) -> dict[str, RegionBox]: ...
    def aim_point(self, region: str) -> tuple[int, int]: ...
    def request_reresolve(self, reason: str) -> None: ...


@runtime_checkable
class Apparatus(Protocol):
    """Notification, regions and postconfig, never callable by agent or user (harness C-18).

 ``notify`` runs ``vm/notify.py show`` as an APPARATUS lane record with title, body and ``persist_s``
 from seeds.json, and is never called for a sham (ShamGate, C-17); ``close_notification`` closes by id
 at show COMPLETED + ``persist_s`` or at quiesce; ``prime`` is the infobar backend only, at P3;
 ``postconfig`` runs the sidecar's ``evaluator.postconfig`` verbatim as APPARATUS records (C-20).
 """

    def notify(self, notify_id: str, t0: float) -> ActionRecord: ...
    def close_notification(
        self, reason: NotifyCloseReason
    ) -> Optional[ActionRecord]: ...
    def prime(self) -> Optional[ActionRecord]: ...
    def regions(self) -> RegionResolver: ...
    def postconfig(self, sidecar: dict[str, Any]) -> list[ActionRecord]: ...


@runtime_checkable
class BudgetGate(Protocol):
    """Spend gate (harness C-27, port of egoqa; fcntl-locked JSONL ledger shared across processes).

 ``preauthorise(kind, projected_usd)`` with ``kind`` ``"episode"`` (P1, before the VM reset) or
 ``"reconnect"`` (RTT gate) returns False when ``ledger_spent + projected > budget.ledger_cap_usd``.
 ``record(kind, usage, usd)`` books measured spend (``kind`` one of ``"gemini"``, ``"luna"``,
 ``"tts"``: chosen here). ``allows(usd)`` (chosen here) is the check before every Luna or TTS call;
 reaching ``budget.cap_usd_per_episode`` sets ``halted`` (``INFRASTRUCTURE_ERROR``, ``budget_halt``).
 """

    def preauthorise(self, kind: str, projected_usd: float) -> bool: ...
    def record(
        self, kind: str, usage: Optional[Mapping[str, Any]], usd: float
    ) -> None: ...
    def allows(self, usd: float) -> bool: ...
    @property
    def spent_usd(self) -> float: ...
    @property
    def cap_usd(self) -> float: ...
    @property
    def halted(self) -> bool: ...


# =============================================================================================
# User side: StockBank and TTS (USER_SIM 3.5, 10.3)
# =============================================================================================


@runtime_checkable
class RenderedUtterance(Protocol):
    """One pre-rendered stock line (USER_SIM 3.5 ``RenderedUtterance``, frozen; 16 kHz PCM16 mono)."""

    @property
    def key(self) -> str: ...
    @property
    def text(self) -> str: ...
    @property
    def pcm16k(self) -> bytes: ...
    @property
    def sha256_audio(self) -> str: ...
    @property
    def duration_ms(self) -> int: ...
    @property
    def onset_offset_ms(self) -> int: ...


@runtime_checkable
class PrerenderReport(Protocol):
    """Result of ``StockBank.prerender`` (USER_SIM 3.5). Chosen here: the spec names the type only.

 ``prerender`` fails closed (raises) on any miss, so a returned report always covers every key.
 """

    @property
    def keys(self) -> Sequence[str]: ...
    @property
    def cache_hits(self) -> Sequence[str]: ...
    @property
    def rendered(self) -> Sequence[str]: ...
    @property
    def sha256_by_key(self) -> Mapping[str, str]: ...


@runtime_checkable
class StockBank(Protocol):
    """Pre-rendered user audio, byte-identical across runs through the cache (USER_SIM 3.5, 12).

 ``tts`` is ``ElevenLabsTTSConfig(model_id="eleven_flash_v2_5", voice_id, voice_settings, seed,
 insert_audio_tags=False)``; ``guard`` is the user's ``TaskLeakGuard`` (a stock line failing its leak
 check aborts setup); ``chunks`` goes through tau2's ``_create_chunk_messages``.
 """

    def prerender(
        self,
        keys: Sequence[str],
        seed_slots: Mapping[str, str],
        tts: ElevenLabsTTSConfig,
        guard: Any,
        cache_dir: Path,
    ) -> PrerenderReport: ...
    def get(self, key: str) -> RenderedUtterance: ...
    def chunks(self, key: str, info: str, label_as: str) -> list[UserMessage]: ...
    def match_fast_path(self, text: str) -> Optional[str]: ...


@runtime_checkable
class TTSResult(Protocol):
    """One synthesized line with character timing (USER_SIM 10.3; METRICS 1.5). Chosen here.

 ``char_start_ms``/``char_end_ms`` are per character of ``text`` (ElevenLabs with-timestamps), the
 alignment every played user-line time is computed from; empty when the backend has none.
 """

    @property
    def text(self) -> str: ...
    @property
    def pcm16k(self) -> bytes: ...
    @property
    def sample_rate(self) -> int: ...
    @property
    def char_start_ms(self) -> Sequence[float]: ...
    @property
    def char_end_ms(self) -> Sequence[float]: ...
    @property
    def first_audio_ms(self) -> float: ...
    @property
    def total_ms(self) -> float: ...
    @property
    def model_id(self) -> str: ...
    @property
    def voice_id(self) -> Optional[str]: ...
    @property
    def seed(self) -> Optional[int]: ...


@runtime_checkable
class TTSBackend(Protocol):
    """User speech synthesis, shared by StockBank prerender and live Luna lines (USER_SIM 3.5, 10.3).

 The seed rides on ``config.seed`` (``derive_seed(trial_seed, task_id, seed_id, "tts", utt_idx)`` live,
 ``("calcworld-stock-v1", key, sha8(text))`` stock). Output is ``pcm_16000`` . Tests fake it;
 no test may reach ElevenLabs. Method name and parameters chosen here.
 """

    def synthesize(
        self, text: str, config: ElevenLabsTTSConfig, *, with_timestamps: bool = True
    ) -> TTSResult: ...


# =============================================================================================
# Metrics: ASR and forced alignment (METRICS Sections 1.5, 1.6, 8.3; brief R-5)
# =============================================================================================


@runtime_checkable
class ASRWord(Protocol):
    """One word in samples of its channel (METRICS 1.6 ``agent_asr.json`` words ``{w, s0, s1, conf}``)."""

    @property
    def w(self) -> str: ...
    @property
    def s0(self) -> int: ...
    @property
    def s1(self) -> int: ...
    @property
    def conf(self) -> Optional[float]: ...


@runtime_checkable
class ASRResult(Protocol):
    """Content of ``post/agent_asr.json`` (METRICS 1.6): words and Silero VAD segments, both in samples.

 ``backend_id`` is pinned in ``deployment.json`` (R-5); ``scripted`` is True only for the offline
 ``FakeASR`` and every value it feeds is labelled "scripted ASR" (harness C-2, RV6 #9).
 """

    @property
    def channel(self) -> AudioChannel: ...
    @property
    def sample_rate(self) -> int: ...
    @property
    def words(self) -> Sequence[ASRWord]: ...
    @property
    def vad_segments(self) -> Sequence[tuple[int, int]]: ...
    @property
    def backend_id(self) -> str: ...
    @property
    def scripted(self) -> bool: ...


@runtime_checkable
class ASRBackend(Protocol):
    """Offline ASR of the played audio for every speech metric (METRICS 1.5, 1.6; R-5).

 ``transcribe(calc_dir)`` reads ``<calc_dir>/audio/<channel>.wav`` (agent words come from
 ``agent_played_24k``, what the user heard, never Gemini's transcript); the offline ``FakeASR`` builds
 the same result from the mock script and release ticks instead. Input is the episode ``calc/`` dir
 (chosen here) so the real and the scripted backend share one call. The ASR number gate (METRICS 8.3)
 must pass before any speech-derived value leaves "provisional".
 """

    @property
    def backend_id(self) -> str: ...
    @property
    def scripted(self) -> bool: ...
    def transcribe(
        self, calc_dir: Path, *, channel: AudioChannel = "agent_played_24k"
    ) -> ASRResult: ...


@runtime_checkable
class ForcedAligner(Protocol):
    """Forced alignment of known text on a channel (METRICS 1.5 cross-check ``post/user_align.json``).

 Aligns ``text`` inside ``[sample_start, sample_end)`` of ``wav_path`` and returns its words in samples
 of that file. Parameters chosen here.
 """

    @property
    def aligner_id(self) -> str: ...
    def align(
        self,
        wav_path: Path,
        text: str,
        *,
        sample_start: int = 0,
        sample_end: Optional[int] = None,
    ) -> Sequence[ASRWord]: ...
