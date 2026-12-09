# InputLane, the one actor-tagged VM input lane with dynamic holds and cancellation (C-7, C-9 to C-11)
"""The CalcWorld InputLane (harness C-7, C-9 harness side, C-10, C-11; ADAPTER Section 8; RV1 #1, #4, #11, #12, #14).

Every VM effect of every actor (AGENT tool calls, USER pointer moves and scrolls, APPARATUS notification
and postconfig steps) goes through one ``InputLane``:

- One VM op in flight end to end. The input worker (thread T2) sends one op and blocks on its reply;
 after an input FAILED with ``effect_unknown`` the lane is ``vm_suspect`` and admits nothing until a
 locked ``ping`` (and ``heal`` when the ping reports a killed op) says the VM is clear (I-4).
- No input retries. A transport failure is FAILED with ``effect_unknown=True``.
- Scheduling: head of the USER queue, else APPARATUS, else AGENT; per-actor FIFO; an AGENT head that is
 held (``now < held_until``) blocks the agent queue so agent order is preserved; nothing preempts a
 STARTED op.
- Dynamic holds : ``arm_hold`` binds the first matching agent action issued after the request,
 at submit or at arm (RV1 #11); ``update_hold`` sets ``held_until = min(t_issued + max_hold,
 max(t_issued + min_after_issue_s, played_end + after_line_end_s))``; with no update the hold ends
 at ``t_issued + max_hold`` (``hold_capped``). A held record stays QUEUED: there is no HELD state.
- Cancellation (C-10, ADAPTER 8.3): ``cancel`` (server) and ``cancel_pending`` (agent tool) give
 CANCELLED for QUEUED records (held included) and CANCEL_LATE for records that had started. The lane
 never undoes anything (I-5): it compiles no compensating op.
- ``freeze`` sends later submits of the frozen actors straight to ORPHANED (``cancel_source="frozen"``).
- Mutating ops store ``state_after`` from their own reply on the record and post one ``post_action``
 row per op (I-16).
- Every transition is stamped ``t_mono`` on the episode clock and posted to the ``EventSink`` under the
 lane lock, so stamps are monotone in post order. ``on_terminal`` callbacks run after the lane lock is
 released, each inside its own try/except; the lane's own record post comes first (RV1 #4, #12).

Values of ``Actor`` and ``ActionState`` equal their upper-case names and are the very enums of
``tau2.orchestrator.calc_types`` (re-exported, I-15), so lane, views and user triggers share one
vocabulary.

Methods beyond the C-7 list are marked "Chosen here" in their docstrings; each one is needed by a
contract the spec states without naming the call (claim state for C-10, the adapter's
ORPHANED(``session_lost``) record of ADAPTER Section 2 and 8.3 rule 8, one-message dispatch of G21).
"""

from __future__ import annotations

import copy
import itertools
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING, Any, Literal, Optional, Protocol, runtime_checkable

from loguru import logger

from tau2.domains.calc.interfaces import CancelSource, OrphanReason
from tau2.orchestrator.calc_types import (
    PENDING_STATES,
    TERMINAL_STATES,
    ActionState,
    Actor,
    AgentActionView,
    HarnessRequest,
    HoldStartSpec,
    UIAction,
    UserActionView,
)

if TYPE_CHECKING:
    from tau2.domains.calc.interfaces import (
        EpisodeClock,
        EventSink,
        ExecResult,
        VMClient,
    )

__all__ = [
    "Actor",
    "ActionState",
    "CancelSource",
    "OrphanReason",
    "LEGAL",
    "BIRTH_STATES",
    "MUTATING",
    "VIEW",
    "CALC_OPS",
    "CHART_MUTATING",
    "CHART_READ",
    "STATE_AFTER_OPS",
    "AGENT_VM_OPS",
    "USER_OPS",
    "ARGV_OPS",
    "LOCAL_OPS",
    "ACTOR_OPS",
    "SHEET_CHANGING",
    "WORLD_VIEW_CHANGING",
    "ActionRecord",
    "HoldRule",
    "HoldBinding",
    "CancelReport",
    "ActionView",
    "QuiesceReport",
    "LaneSettings",
    "UIArgvCompiler",
    "InputLane",
    "is_legal_edge",
    "record_from_ui_action",
    "requests_view_refresh",
]

# ---------------------------------------------------------------------------------------------
# Vocabulary (harness C-7, C-8, C-11, C-18, C-20)
# ---------------------------------------------------------------------------------------------

_Q = ActionState.QUEUED
_S = ActionState.STARTED
_C = ActionState.COMPLETED
_F = ActionState.FAILED
_X = ActionState.CANCELLED
_L = ActionState.CANCEL_LATE
_O = ActionState.ORPHANED

# C-7 LEGAL, verbatim. COMPLETED and FAILED move on only for AGENT records (the final response of a
# call can still be overtaken by a cancel or a lost session); for USER and APPARATUS they are final.
LEGAL: Mapping[ActionState, frozenset[ActionState]] = {
    _Q: frozenset({_S, _X, _O}),
    _S: frozenset({_C, _F, _L}),
    _C: frozenset({_L, _O}),
    _F: frozenset({_L, _O}),
}

# The state a record is born in at ``submit`` (the edge from None). QUEUED normally; ORPHANED when the
# actor is frozen or the lane is closed (C-7 "straight to ORPHANED"); FAILED with error_code
# ``lane_full`` when the actor's queue is full (calc_pilot.yaml ``lane.max_queue``: "overflow is FAILED,
# never dropped silently"). Neither of the last two ever sat in the queue, so no QUEUED edge is invented.
BIRTH_STATES: frozenset[ActionState] = frozenset({_Q, _O, _F})

# C-7: agent action tools (brief R-8). MUTATING ops return ``state_after`` .
MUTATING: frozenset[str] = frozenset(
    {
        "write_range",
        "fill_down",
        "sort_range",
        "add_sheet",
        "rename_sheet",
        "save_workbook",
    }
)
VIEW: frozenset[str] = frozenset({"show_sheet"})
CALC_OPS: frozenset[str] = MUTATING | VIEW
# ComputerUseWorld chart ops: agent tools that run calc_ops through the
# lane. The mutating ones return state_after (with the chart state) and post post_action like MUTATING;
# list_charts is read-only. CalcWorld's action_tools never name them (and its compiler refuses them).
CHART_MUTATING: frozenset[str] = frozenset(
    {
        "insert_chart",
        "set_chart_title",
        "set_chart_type",
        "set_series_color",
        "set_data_point_color",
        "set_axis_titles",
        "delete_chart",
    }
)
CHART_READ: frozenset[str] = frozenset({"list_charts"})
STATE_AFTER_OPS: frozenset[str] = MUTATING | CHART_MUTATING
AGENT_VM_OPS: frozenset[str] = CALC_OPS | CHART_MUTATING | CHART_READ
# C-11: the user's UI actions, compiled to ``/execute`` argv (pointer move with move_s, scroll amount 3).
USER_OPS: frozenset[str] = frozenset({"pointer_move", "scroll"})
# C-18, C-20: apparatus records whose ``args["argv"]`` was compiled by their creator (CalcActionCompiler,
# with the server-side timeout prefix of C-8).
ARGV_OPS: frozenset[str] = frozenset(
    {"notify_show", "notify_close", "notify_prime", "execute",
     "mail_deliver", "app_toast"}  # a world's email and app pop-ups (HARNESS_BRIDGE.md slice 7)
)
# the longest wait an APPARATUS argv record may ask for (``args["timeout_s"]``, a world pop-up's delivery)
ARGV_MAX_TIMEOUT_S = 120.0
# C-8 postconfig steps that are not argv: ``activate_window`` through ``setup_activate_window`` and
# ``sleep`` as a lane-side wait.
LOCAL_OPS: frozenset[str] = frozenset({"activate_window", "sleep"})
# Which names each actor may submit. AGENT equals the call's AgentSetup.action_tools (C-9); anything else is a
# wiring bug and is refused at submit.
ACTOR_OPS: Mapping[Actor, frozenset[str]] = {
    Actor.AGENT: AGENT_VM_OPS,  # CALC_OPS plus the ComputerUseWorld chart ops
    Actor.USER: USER_OPS,
    Actor.APPARATUS: USER_OPS | ARGV_OPS | LOCAL_OPS,
}
# C-7 terminal callbacks: geometry refresh and region re-resolution follow these ops and user scrolls.
SHEET_CHANGING: frozenset[str] = frozenset({"add_sheet", "show_sheet", "rename_sheet"})
# A world with its own VM-side ops (desktop.app_ops, ComputerUseWorld HARNESS_BRIDGE.md slice 2): an AGENT
# record whose name the compiler's world ops know runs through vm.calc_op; a long-running op (receipt state running,
# detail.poll) is polled with its read op every poll_s until it ends, at most max_s. The values are the world's
# (desktop.app_ops.jobs); these constants are the defaults (tau2.desktop.app_ops.JOB_DEFAULTS).
# With jobs.watch (the default) the job is followed by a watcher thread and the lane is free meanwhile: the user's pointer, a pop-up and the agent's next tool do not wait for an export.
JOB_POLL_S = 1.0
JOB_POLL_MAX_S = 1800.0
JOB_POLL_LOCK_WAIT_S = 3.0
JOB_POLL_MAX_FAILURES = 5
JOB_END_STATES: frozenset[str] = frozenset({"completed", "failed", "cancelled", "lost"})
# ComputerUseWorld's Calc tools that change the sheet or the view, as the calc_ops op whose geometry refresh
# and region re-resolution they need (C-7 terminal callbacks). Names a calc_ops world never uses.
WORLD_VIEW_CHANGING: Mapping[str, str] = {"calc_manage_sheet": "rename_sheet", "calc_set_view": "show_sheet",
                                          "focus_window": "show_sheet"}

_SERVER: CancelSource = "server"
_AGENT_TOOL: CancelSource = "agent_tool"
_FROZEN: CancelSource = "frozen"
_SESSION_LOST: CancelSource = "session_lost"


def is_legal_edge(
    actor: Actor | str, frm: Optional[ActionState | str], to: ActionState | str
) -> bool:
    """True if ``frm -> to`` is a lane edge for ``actor`` (``frm=None`` is the birth edge)."""
    actor = Actor(actor)
    to = ActionState(to)
    if frm is None:
        return to in BIRTH_STATES
    frm = ActionState(frm)
    if frm in (_C, _F) and actor is not Actor.AGENT:
        return False
    return to in LEGAL.get(frm, frozenset())


def _finite(value: Any, what: str, *, minimum: Optional[float] = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number, got {value!r}")
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"{what} must be finite, got {value!r}")
    if minimum is not None and v < minimum:
        raise ValueError(f"{what} must be >= {minimum}, got {value!r}")
    return v


# ---------------------------------------------------------------------------------------------
# Records and hold types (harness C-7)
# ---------------------------------------------------------------------------------------------


@dataclass(kw_only=True)
class ActionRecord:
    """One VM effect on the lane (harness C-7 ``ActionRecord``; METRICS 1.3 ``actions.jsonl`` row).

 Keyword-only: the spec lists 30 fields and every caller names the few it sets (ADAPTER 8.3 rule 1
 builds ``ActionRecord(actor=AGENT, call_id=..., name=..., args=..., t_issued=t_mono)``). Fields
 after ``t_issued`` belong to the lane; ``submit`` refuses a record that already sets them.
 ``action_id`` may be left empty: the lane assigns one (``a_001``,...). ``source`` may be left
 empty for AGENT records (it becomes ``"gemini"``); USER and APPARATUS records must name it.
 """

    action_id: str = ""
    actor: Actor
    call_id: Optional[str] = None
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    # "gemini" | "beat:B1" | "llm" | "apparatus:B3" | "apparatus:postconfig"
    source: str = ""
    t_issued: float  # agent: toolCall arrival stamp (G21)
    session_gen: int = 0
    t_submitted: Optional[float] = None
    lane_seq: Optional[int] = None  # admission order, set at STARTED (RV6 #1)
    held_until: Optional[float] = None
    held_by_request: Optional[str] = None
    hold_capped: bool = False
    state: ActionState = ActionState.QUEUED
    t_started: Optional[float] = None
    t_completed: Optional[float] = None
    t_cancel_requested: Optional[float] = None
    cancel_source: Optional[CancelSource] = None
    orphan_reason: Optional[OrphanReason] = None
    t_result_sent: Optional[float] = None  # the adapter's claim stamp
    result: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    error_code: Optional[str] = None
    # calc_ops 2.0 graded-range snapshot from the same reply , also on failure
    state_after: Optional[dict[str, Any]] = None
    cells_changed: Optional[list[str]] = None
    healed: Optional[dict[str, Any]] = None  # this op repaired a killed op first 
    effect_unknown: bool = False
    http_status: Optional[int] = None
    vm_rc: Optional[int] = None
    vm_stderr_tail: Optional[str] = None
    exec_ms: Optional[float] = None
    lane_wait_ms: Optional[float] = None
    delivery_lag_ms: Optional[float] = None
    duplicate_of: Optional[str] = None

    def __post_init__(self) -> None:
        self.actor = Actor(self.actor)
        self.state = ActionState(self.state)
        if not isinstance(self.name, str) or not self.name:
            raise ValueError(f"ActionRecord.name must be a non-empty str, got {self.name!r}")
        if not isinstance(self.action_id, str):
            raise ValueError("ActionRecord.action_id must be a str")
        if not isinstance(self.source, str):
            raise ValueError("ActionRecord.source must be a str")
        if self.call_id is not None and not isinstance(self.call_id, str):
            raise ValueError("ActionRecord.call_id must be a str or None")
        if not isinstance(self.args, Mapping):
            raise ValueError("ActionRecord.args must be a mapping")
        self.args = dict(self.args)
        self.t_issued = _finite(self.t_issued, "ActionRecord.t_issued")

    def is_held(self, t_s: float) -> bool:
        """Held = QUEUED with ``held_by_request`` set and ``t_s < held_until`` (USER_SIM 4.1, I-15)."""
        return (
            self.state is ActionState.QUEUED
            and self.held_by_request is not None
            and self.held_until is not None
            and t_s < self.held_until
        )

    @property
    def op_failed(self) -> bool:
        """True if the op ran and its reply was a failure (also for CANCEL_LATE after a failed op).

 The adapter uses it to choose the ``already_applied`` or ``failed`` closure of a CANCEL_LATE
 agent_tool record (ADAPTER 8.4).
 """
        return self.t_started is not None and (
            self.error is not None or self.error_code is not None or self.effect_unknown
        )

    def to_json_dict(self) -> dict[str, Any]:
        """The ``actions.jsonl`` row (METRICS 1.3): every C-7 field in order, enums as plain strings."""
        out: dict[str, Any] = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if isinstance(v, (Actor, ActionState)):
                v = v.value
            out[f.name] = copy.deepcopy(v)
        return out


@dataclass(frozen=True)
class HoldRule:
    """An armed hold, compiled from USER_SIM ``HoldStartSpec`` (mode "dynamic") (harness C-7).

 ``t_armed`` is the request's ``t_requested`` (t0 of the tick that produced it). Bound actions must
 have ``t_issued > t_armed`` (scope ``first_issued_after_request``).
 """

    request_id: str
    beat_id: str
    action_names: frozenset[str]
    t_armed: float
    min_after_issue_s: float  # 1.0 (plot.yaml)
    after_line_end_s: float  # 3.0
    max_hold_s: float  # 25.0
    max_holds: int
    rearm_if_unused: bool

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not self.request_id:
            raise ValueError("HoldRule.request_id must be a non-empty str")
        if not isinstance(self.beat_id, str) or not self.beat_id:
            raise ValueError("HoldRule.beat_id must be a non-empty str")
        names = frozenset(self.action_names)
        if not names or not all(isinstance(n, str) and n for n in names):
            raise ValueError("HoldRule.action_names must be non-empty names")
        object.__setattr__(self, "action_names", names)
        object.__setattr__(self, "t_armed", _finite(self.t_armed, "HoldRule.t_armed"))
        for name in ("min_after_issue_s", "after_line_end_s"):
            object.__setattr__(
                self, name, _finite(getattr(self, name), f"HoldRule.{name}", minimum=0.0)
            )
        mh = _finite(self.max_hold_s, "HoldRule.max_hold_s", minimum=0.0)
        if mh <= 0.0:
            raise ValueError("HoldRule.max_hold_s must be > 0")
        object.__setattr__(self, "max_hold_s", mh)
        if isinstance(self.max_holds, bool) or not isinstance(self.max_holds, int):
            raise ValueError("HoldRule.max_holds must be an int")
        if self.max_holds < 1:
            raise ValueError("HoldRule.max_holds must be >= 1")
        if not isinstance(self.rearm_if_unused, bool):
            raise ValueError("HoldRule.rearm_if_unused must be a bool")

    @classmethod
    def from_spec(
        cls, request_id: str, beat_id: str, spec: HoldStartSpec, t_armed: float
    ) -> "HoldRule":
        """Compile a ``HoldStartSpec`` (C-17 table, ``hold_start`` row). A disarm spec is not a rule."""
        if spec.disarm:
            raise ValueError(
                "a disarm HoldStartSpec maps to InputLane.disarm_hold, not to a HoldRule"
            )
        return cls(
            request_id=request_id,
            beat_id=beat_id,
            action_names=frozenset(spec.action_names),
            t_armed=t_armed,
            min_after_issue_s=spec.min_after_issue_s,
            after_line_end_s=spec.after_line_end_s,
            max_hold_s=spec.max_hold_s,
            max_holds=spec.max_holds,
            rearm_if_unused=spec.rearm_if_unused,
        )

    @classmethod
    def from_request(cls, req: HarnessRequest) -> "HoldRule":
        """Compile a ``hold_start`` ``HarnessRequest``; ``t_armed = req.t_requested``."""
        if req.kind != "hold_start" or req.hold_start is None:
            raise ValueError(f"not a hold_start request: {req.kind!r}")
        return cls.from_spec(req.request_id, req.beat_id, req.hold_start, req.t_requested)


@dataclass
class HoldBinding:
    """A hold bound to one agent action (harness C-7 ``HoldBinding``)."""

    request_id: str
    action_id: str
    bound_at: Literal["submit", "arm"]
    t_bound: float
    provisional_until: float  # t_issued + max_hold_s (capped by holds.max_hold_cap_s)
    cue_last_tick: Optional[int] = None
    played_end: Optional[float] = None
    state: Literal["provisional", "pending_update", "final", "capped", "released"] = (
        "provisional"
    )


@dataclass
class CancelReport:
    """``cancel_pending`` report (harness C-7, C-10; ADAPTER 8.3 rule 5), record snapshots.

 ``cancelled``: QUEUED (held included) agent actions cancelled now; they never ran.
 ``cancelled_by_server``: actions the server cancelled in the last
 ``lane.server_cancel_report_window_s``; ``applied`` for an entry is ``rec.t_started is not None``.
 ``already_applied``: agent actions that had started before this request and whose final was not
 yet claimed; each is CANCEL_LATE (``agent_tool``) or becomes it when its op returns.
 """

    cancelled: list[ActionRecord]
    cancelled_by_server: list[ActionRecord]
    already_applied: list[ActionRecord]

    @property
    def is_empty(self) -> bool:
        return not (self.cancelled or self.cancelled_by_server or self.already_applied)


@dataclass(frozen=True)
class ActionView:
    """One lane record as the loop may see it: lifecycle only, no args, results or state (C-7, C-17).

 ``state`` is the plain upper-case value (``rec.state.value``); held is QUEUED with
 ``held_by_request`` set and ``t < held_until`` (RV1 #1).
 """

    action_id: str
    actor: Actor
    name: str
    source: str
    state: str
    t_issued: float
    t_state: float
    t_completed: Optional[float]
    held_until: Optional[float]
    held_by_request: Optional[str]
    call_id: Optional[str] = None
    lane_seq: Optional[int] = None
    cancel_source: Optional[str] = None

    def is_held(self, t_s: float) -> bool:
        return (
            self.state == ActionState.QUEUED.value
            and self.held_by_request is not None
            and self.held_until is not None
            and t_s < self.held_until
        )

    def to_agent_action_view(self) -> AgentActionView:
        """USER_SIM 4.1 ``AgentActionView`` (name and lifecycle only)."""
        if self.actor is not Actor.AGENT:
            raise ValueError(f"{self.action_id} is a {self.actor} record, not AGENT")
        return AgentActionView(
            self.action_id,
            self.name,
            self.state,
            self.t_issued,
            self.t_state,
            self.t_completed,
            self.held_until,
            self.held_by_request,
        )

    def to_user_action_view(self) -> UserActionView:
        """USER_SIM 4.1 ``UserActionView``: kind ``move`` or ``scroll``, beat from ``beat:<id>``."""
        if self.actor is not Actor.USER:
            raise ValueError(f"{self.action_id} is a {self.actor} record, not USER")
        kind = "move" if self.name == "pointer_move" else self.name
        beat_id = (
            self.source[len("beat:") :] if self.source.startswith("beat:") else None
        )
        return UserActionView(self.action_id, kind, beat_id, self.state, self.t_state)


@dataclass(frozen=True)
class QuiesceReport:
    """Result of ``InputLane.quiesce`` (shape chosen in ``interfaces.QuiesceReport``)."""

    orphaned: tuple[str, ...]  # action ids sent to ORPHANED (orphan_reason quiesce)
    waited_action_id: Optional[str]  # the STARTED record waited for, if any
    timed_out: bool  # that record (or its callbacks) had not finished by timeout_s
    wait_ms: float


@dataclass(frozen=True)
class LaneSettings:
    """Lane numbers, read from ``config/calc_pilot.yaml`` through ``from_config``.

 No field mirrors a YAML default, so the file stays the one source. ``recovery_attempts``,
 ``recovery_backoff_s`` and ``poll_s`` have no config key (chosen here): failed locked pings
 before the lane is declared fatal, the pause between them, and the longest the worker sleeps while
 a hold is pending (it re-reads the episode clock, which may be a manual clock in tests).
 """

    max_queue: int  # lane.max_queue, per actor
    callback_slow_ms: float  # lane.callback_slow_ms
    server_cancel_report_window_s: float  # lane.server_cancel_report_window_s
    max_hold_cap_s: float  # holds.max_hold_cap_s
    calc_op_timeout_s: float  # vm.timeouts.calc_op_s (above the server's 30 s kill)
    execute_timeout_s: float  # vm.timeouts.execute_s
    lock_wait_lane_s: float  # vm.lock_wait_s.lane
    lock_wait_after_failure_s: float  # vm.lock_wait_s.after_failure
    input_retries: int  # vm.input_retries, must be 0 (I-4)
    recovery_attempts: int = 3
    recovery_backoff_s: float = 1.0
    poll_s: float = 0.05

    def __post_init__(self) -> None:
        if self.input_retries != 0:
            raise ValueError(
                f"vm.input_retries must be 0: inputs are never retried (I-4), got {self.input_retries}"
            )
        if isinstance(self.max_queue, bool) or not isinstance(self.max_queue, int):
            raise ValueError("max_queue must be an int")
        if self.max_queue < 1:
            raise ValueError("max_queue must be >= 1")
        for name in (
            "callback_slow_ms",
            "server_cancel_report_window_s",
            "max_hold_cap_s",
            "calc_op_timeout_s",
            "execute_timeout_s",
            "lock_wait_lane_s",
            "lock_wait_after_failure_s",
            "recovery_backoff_s",
        ):
            _finite(getattr(self, name), f"LaneSettings.{name}", minimum=0.0)
        if self.max_hold_cap_s <= 0.0:
            raise ValueError("max_hold_cap_s must be > 0")
        if self.recovery_attempts < 1:
            raise ValueError("recovery_attempts must be >= 1")
        if not (0.0 < self.poll_s <= 1.0):
            raise ValueError("poll_s must be in (0, 1]")

    @classmethod
    def from_config(cls, cfg: Any, **chosen: Any) -> "LaneSettings":
        """Build from a loaded ``CalcConfig`` (or its ``calc`` section). ``chosen`` sets the three
 fields that have no config key."""
        calc = getattr(cfg, "calc", cfg)
        return cls(
            max_queue=calc.lane.max_queue,
            callback_slow_ms=calc.lane.callback_slow_ms,
            server_cancel_report_window_s=calc.lane.server_cancel_report_window_s,
            max_hold_cap_s=calc.holds.max_hold_cap_s,
            calc_op_timeout_s=calc.vm.timeouts.calc_op_s,
            execute_timeout_s=calc.vm.timeouts.execute_s,
            lock_wait_lane_s=calc.vm.lock_wait_s.lane,
            lock_wait_after_failure_s=calc.vm.lock_wait_s.after_failure,
            input_retries=calc.vm.input_retries,
            **chosen,
        )


@runtime_checkable
class UIArgvCompiler(Protocol):
    """The part of ``CalcActionCompiler`` (harness C-8) the lane uses for USER records (C-11).

 Each argv carries the server-side ``timeout`` prefix; the scroll amount is fixed at 3.
 """

    def pointer_move_argv(self, x: int, y: int, move_s: float) -> list[str]: ...
    def scroll_argv(self, direction: str) -> list[str]: ...


def record_from_ui_action(
    ui: UIAction, *, t_issued: float, session_gen: int = 0
) -> ActionRecord:
    """The USER lane record of one ``UIAction`` (C-11): ``pointer_move`` or ``scroll``.

 The record keeps the user's ``action_id`` so ``TriggerView.user_actions`` reports the lifecycle
 under the id the user knows. ``region`` rides along for the record only.
 """
    if not isinstance(ui, UIAction):
        raise ValueError(f"expected a UIAction, got {type(ui).__name__}")
    if ui.kind == "move":
        assert ui.xy_px is not None and ui.move_s is not None  # UIAction validated this
        args: dict[str, Any] = {
            "xy_px": [int(ui.xy_px[0]), int(ui.xy_px[1])],
            "move_s": float(ui.move_s),
        }
        name = "pointer_move"
    else:
        args = {"direction": ui.direction}
        name = "scroll"
    if ui.region is not None:
        args["region"] = ui.region
    return ActionRecord(
        action_id=ui.action_id,
        actor=Actor.USER,
        name=name,
        args=args,
        source=ui.source,
        t_issued=t_issued,
        session_gen=session_gen,
    )


def requests_view_refresh(rec: ActionRecord) -> bool:
    """True when a terminal record should request a geometry refresh and a region re-resolution
 (C-7 terminal callbacks, C-9, C-11, C-18): a sheet-changing op or a user scroll that ran."""
    if rec.t_started is None:
        return False
    return rec.name in SHEET_CHANGING or rec.name in WORLD_VIEW_CHANGING or (  # world tools
        rec.actor is Actor.USER and rec.name == "scroll"
    )


# ---------------------------------------------------------------------------------------------
# Internal state
# ---------------------------------------------------------------------------------------------

# Fields the lane owns; a submitted record must leave them at their defaults.
_LANE_OWNED: tuple[str, ...] = (
    "t_submitted",
    "lane_seq",
    "held_until",
    "held_by_request",
    "t_started",
    "t_completed",
    "t_cancel_requested",
    "cancel_source",
    "orphan_reason",
    "t_result_sent",
    "result",
    "error",
    "error_code",
    "state_after",
    "cells_changed",
    "healed",
    "http_status",
    "vm_rc",
    "vm_stderr_tail",
    "exec_ms",
    "lane_wait_ms",
    "delivery_lag_ms",
)


@dataclass(frozen=True)
class _ViewPoint:
    """One entry of a record's view history; ``views(as_of)`` picks the last one with ``t < as_of``."""

    t: float
    state: str
    t_state: float
    t_completed: Optional[float]
    held_until: Optional[float]
    held_by_request: Optional[str]
    lane_seq: Optional[int]
    cancel_source: Optional[str]


@dataclass
class _RuleState:
    rule: HoldRule
    max_hold: float  # min(rule.max_hold_s, holds.max_hold_cap_s)
    available: bool = True  # armed and free to bind
    n_bound: int = 0
    live: Optional[str] = None  # action_id of the live binding
    disarmed: bool = False


@dataclass
class _Outcome:
    ok: bool
    payload: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    error_code: Optional[str] = None
    effect_unknown: bool = False
    http_status: Optional[int] = None
    vm_rc: Optional[int] = None
    stderr_tail: Optional[str] = None
    t_req: Optional[float] = None
    t_resp: Optional[float] = None


# what _execute returns for a long-running world op handed to its watcher (the record finishes later)
_WATCHED = _Outcome(ok=True, error="watched")

_ORDER: tuple[Actor, ...] = (Actor.USER, Actor.APPARATUS, Actor.AGENT)


# ---------------------------------------------------------------------------------------------
# InputLane
# ---------------------------------------------------------------------------------------------


class InputLane:
    """The one actor-tagged, thread-safe VM input lane (harness C-7, C-9, C-10, C-11; ADAPTER 8).

 ``InputLane(vm, sink, clock, settings, *, compiler=None)``. Build it at B3 (worker not started),
 ``start()`` it at P3, ``quiesce`` and ``close`` it post-loop (C-20). Every public method is
 thread-safe and non-blocking except ``quiesce`` and ``close``. Methods return record snapshots
 (deep copies); the lane's own records are never handed out.

 All lane posts go to ``sink.post(t_mono, kind, payload, source="lane")`` under the lane lock, so
 ``t_mono`` never decreases in post order. Kinds and payloads:

 - ``action_issued`` {action_id, actor, name, source, call_id, t_issued, session_gen, duplicate_of}
 - ``action_transition`` {action_id, actor, from, to, t_mono, lane_seq, terminal, first_terminal,
 record}; ``from`` is None on the birth edge; ``record`` is a snapshot ``ActionRecord``. The item
 with ``first_terminal`` True is the record post that ``actions.jsonl`` needs (RV1 #4), and it is
 posted before any ``on_terminal`` callback runs.
 - ``post_action`` {reason: "post_action", trigger_action_id, lane_seq, actor, t_req, t_resp,
 state_after, cells_changed, healed, error_code}: one per executed MUTATING op whose reply carried
 ``state_after`` (C-16; the loop assigns the snapshot ``seq``).
 - ``hold_armed``, ``hold_bound``, ``hold_updated``, ``hold_capped``, ``hold_expired``,
 ``lane_contention``, ``post_close_action``, ``callback_error``, ``callback_slow``, ``vm_suspect``,
 ``vm_healed`` (C-7 event list), and ``lane_fatal`` {reason, after_action_id, error} when the
 worker can no longer admit ops (C-19 fatal infrastructure).
 """

    def __init__(
        self,
        vm: "VMClient",
        sink: "EventSink",
        clock: "EpisodeClock",
        settings: LaneSettings,
        *,
        compiler: Optional[UIArgvCompiler] = None,
    ) -> None:
        self._vm = vm
        self._sink = sink
        self._clock = clock
        self._s = settings
        self._compiler = compiler

        # One RLock for all lane state; posts are made under it so stamps stay monotone.
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._recs: dict[str, ActionRecord] = {}
        self._by_call: dict[str, list[str]] = {}
        self._queues: dict[Actor, list[str]] = {a: [] for a in Actor}
        self._started: Optional[str] = None
        self._history: dict[str, list[_ViewPoint]] = {}
        self._claimed: set[str] = set()
        self._fired: set[str] = set()
        self._rules: dict[str, _RuleState] = {}
        self._bindings: dict[tuple[str, str], HoldBinding] = {}
        self._binding_by_action: dict[str, HoldBinding] = {}
        self._server_log: deque[tuple[float, str]] = deque()
        self._frozen: dict[Actor, str] = {}
        self._callbacks: tuple[tuple[str, Callable[[ActionRecord], None]], ...] = ()
        self._cb_inflight = 0
        self._pause_depth = 0
        self._ids = itertools.count(1)
        self._lane_seq = 0
        self._last_post_t = -math.inf
        self._last_end_t = -math.inf
        self._last_actor: Optional[Actor] = None
        self._errors: dict[Actor, int] = {a: 0 for a in Actor}
        self._suspect_after: Optional[str] = None
        self._suspect_flag = False
        self._fatal: Optional[str] = None
        self._closed = False
        self._close_evt = threading.Event()
        self._worker: Optional[threading.Thread] = None
        # long-running world ops followed outside the lane (desktop.app_ops.jobs.watch): action id: thread
        self._watched: dict[str, threading.Thread] = {}

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """Start the input worker (T2, daemon). Idempotent; refused after ``close``."""
        with self._lock:
            if self._closed:
                raise RuntimeError("InputLane is closed")
            if self._worker is not None:
                return
            self._worker = threading.Thread(
                target=self._worker_main, name="calc-lane-input", daemon=True
            )
            self._worker.start()

    def close(self, timeout_s: float) -> None:
        """Stop admitting, join the worker with a bound, orphan what is still QUEUED (C-19, C-20).

 A record still STARTED when the bound runs out keeps its daemon worker; its outcome is
 applied (and its callbacks run) when the VM call returns.
 """
        with self._cv:
            if self._closed and self._worker is None:
                return
            self._closed = True
            self._close_evt.set()
            self._cv.notify_all()
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(max(0.0, timeout_s))
        with self._lock:  # watched jobs see the close, stop the job and finish their record
            watchers = [w for w in self._watched.values() if w is not threading.current_thread()]
        for w in watchers:
            w.join(max(0.0, timeout_s))
        fire: list[ActionRecord] = []
        with self._cv:
            for actor in _ORDER:
                for aid in list(self._queues[actor]):
                    self._orphan_queued(self._recs[aid], "quiesce", fire)
            self._worker = None
            if fire:
                self._cb_inflight += 1
        self._run_callbacks(fire)

    @property
    def vm_suspect(self) -> bool:
        """True from an effect-unknown input failure until the locked ping cleared the VM ."""
        with self._lock:
            return self._suspect_flag

    @property
    def fatal(self) -> Optional[str]:
        """Why the worker stopped admitting ops for good (``vm_unreachable``, ``worker_exception``),
 or None. Chosen here: C-19 treats it as fatal infrastructure (INFRASTRUCTURE_ERROR)."""
        with self._lock:
            return self._fatal

    # ------------------------------------------------------------------ registration

    def on_terminal(
        self, callback: Callable[[ActionRecord], None], *, name: str
    ) -> None:
        """Register a terminal callback (C-7): called once per record, at its first terminal state,
 for every actor and for ORPHANED, with a snapshot record, after the lane lock is released and
 inside its own try/except (``callback_error``); above ``lane.callback_slow_ms`` it logs
 ``callback_slow``. Callbacks run in registration order on the thread that made the
 transition (T2 for an op that returned; the caller's thread for a cancel, a frozen submit,
 quiesce or close). They must not block: ``deliver_action_result`` is a
 ``call_soon_threadsafe`` hop, refreshes are requests.

 The lane posts the record itself (``action_transition`` with ``first_terminal``) before any
 callback, so the builder does not register a separate inbox post.
 """
        if not callable(callback):
            raise ValueError("callback must be callable")
        if not isinstance(name, str) or not name:
            raise ValueError("callback name must be a non-empty str")
        with self._lock:
            self._callbacks = self._callbacks + ((name, callback),)

    # ------------------------------------------------------------------ submit

    def submit(self, rec: ActionRecord) -> ActionRecord:
        """Admit a record to its actor's queue and return a snapshot (C-7, ADAPTER 8.3 rule 1).

 The argument is copied, never mutated. The snapshot is QUEUED (bound to an armed hold when
 one matches, C-7 "bind at submit"), or ORPHANED (``cancel_source="frozen"``, event
 ``post_close_action``) when the actor is frozen or the lane closed, or FAILED with
 ``error_code="lane_full"`` when the actor already has ``lane.max_queue`` records QUEUED. A
 terminal snapshot has its callbacks run before this returns, so the adapter skips the interim
 ack for it. Raises ``ValueError`` for a name the actor may not submit or a record that sets
 lane-owned fields.
 """
        if not isinstance(rec, ActionRecord):
            raise ValueError(f"expected an ActionRecord, got {type(rec).__name__}")
        self._validate_submit(rec)
        own = copy.deepcopy(rec)
        if own.actor is Actor.AGENT and not own.source:
            own.source = "gemini"
        fire: list[ActionRecord] = []
        with self._cv:
            if own.action_id:
                if own.action_id in self._recs:
                    raise ValueError(f"duplicate action_id {own.action_id!r}")
            else:
                own.action_id = self._new_action_id()
            t = self._stamp()
            own.t_submitted = t
            if own.actor is Actor.AGENT and own.duplicate_of is None:
                own.duplicate_of = self._find_duplicate(own)
            self._recs[own.action_id] = own
            if own.call_id is not None:
                self._by_call.setdefault(own.call_id, []).append(own.action_id)
            self._post(
                t,
                "action_issued",
                {
                    "action_id": own.action_id,
                    "actor": own.actor.value,
                    "name": own.name,
                    "source": own.source,
                    "call_id": own.call_id,
                    "t_issued": own.t_issued,
                    "session_gen": own.session_gen,
                    "duplicate_of": own.duplicate_of,
                },
            )
            frozen_reason = self._frozen.get(own.actor)
            if self._closed or frozen_reason is not None:
                own.cancel_source = _FROZEN
                own.orphan_reason = (
                    "frozen"
                    if frozen_reason is not None and frozen_reason != "quiesce"
                    else "quiesce"
                )
                self._born(own, _O, t, fire)
                self._post(
                    t,
                    "post_close_action",
                    {
                        "action_id": own.action_id,
                        "actor": own.actor.value,
                        "name": own.name,
                        "call_id": own.call_id,
                        "orphan_reason": own.orphan_reason,
                    },
                )
            elif len(self._queues[own.actor]) >= self._s.max_queue:
                own.error_code = "lane_full"
                own.error = (
                    f"lane_full: {own.actor.value} already has {self._s.max_queue} queued actions"
                )
                self._errors[own.actor] += 1
                self._born(own, _F, t, fire)
            else:
                self._born(own, _Q, t, fire)
                self._queues[own.actor].append(own.action_id)
                if own.actor is Actor.AGENT:
                    self._bind_at_submit(own, t)
                self._cv.notify_all()
            snap = self._snapshot(own)
            if fire:
                self._cb_inflight += 1
        self._run_callbacks(fire)
        return snap

    # ------------------------------------------------------------------ cancellation (C-10)

    def cancel(
        self, call_ids: list[str], source: Literal["server"], t_mono: float
    ) -> list[ActionRecord]:
        """Server ``toolCallCancellation`` (ADAPTER 8.3 rule 4): QUEUED (held included) gives
 CANCELLED; STARTED gives CANCEL_LATE when its op returns; COMPLETED or FAILED that had
 started and whose final was not claimed gives CANCEL_LATE now; a claimed final, a record
 already cancelled or orphaned, or a never-started FAILED is left as it is (the adapter logs
 ``cancel_after_result``). Returns snapshots of every AGENT record with those call ids, after
 the cancel; unknown ids are absent (``cancel_unknown_id`` is the adapter's).
 """
        if source != _SERVER:
            raise ValueError(f"cancel source must be 'server', got {source!r}")
        t_req = _finite(t_mono, "t_mono")
        fire: list[ActionRecord] = []
        out: list[ActionRecord] = []
        with self._cv:
            t = self._stamp()
            for call_id in call_ids:
                for aid in self._by_call.get(call_id, ()):
                    rec = self._recs[aid]
                    if rec.actor is not Actor.AGENT:
                        continue
                    if self._apply_cancel(rec, _SERVER, t_req, t, fire):
                        self._server_log.append((t_req, aid))
                    out.append(self._snapshot(rec))
            if fire:
                self._cb_inflight += 1
            self._cv.notify_all()
        self._run_callbacks(fire)
        return out

    def cancel_pending(
        self, actor: Actor, source: Literal["agent_tool"], t_mono: float
    ) -> CancelReport:
        """The agent's own ``cancel_pending`` (ADAPTER 8.3 rule 5, C-10); returns at once.

 ``cancelled``: every QUEUED agent record (held included) -> CANCELLED (``agent_tool``).
 ``already_applied``: the STARTED agent record (CANCEL_LATE when it returns) and every
 COMPLETED or FAILED agent record that had started, is not cancelled and whose final was not
 claimed (-> CANCEL_LATE now), in admission order. ``cancelled_by_server``: server cancels
 with ``t >= t_mono - lane.server_cancel_report_window_s``. Records already cancelled by the
 server are never listed as cancelled or already applied, so they never get a response.
 """
        if Actor(actor) is not Actor.AGENT:
            raise ValueError("cancel_pending covers AGENT actions only")
        if source != _AGENT_TOOL:
            raise ValueError(f"cancel_pending source must be 'agent_tool', got {source!r}")
        t_req = _finite(t_mono, "t_mono")
        fire: list[ActionRecord] = []
        with self._cv:
            t = self._stamp()
            cancelled_ids: list[str] = []
            for aid in list(self._queues[Actor.AGENT]):
                if self._apply_cancel(self._recs[aid], _AGENT_TOOL, t_req, t, fire):
                    cancelled_ids.append(aid)
            applied_ids: list[str] = []
            for rec in self._recs.values():
                if rec.actor is not Actor.AGENT or rec.cancel_source is not None:
                    continue
                if rec.state is _S or (
                    rec.state in (_C, _F)
                    and rec.t_started is not None
                    and rec.action_id not in self._claimed
                ):
                    self._apply_cancel(rec, _AGENT_TOOL, t_req, t, fire)
                    applied_ids.append(rec.action_id)
            applied_ids.sort(key=lambda a: self._recs[a].lane_seq or 0)
            window = self._s.server_cancel_report_window_s
            seen: set[str] = set()
            server_ids: list[str] = []
            for t_cancel, aid in self._server_log:
                if t_cancel >= t_req - window and aid not in seen:
                    seen.add(aid)
                    server_ids.append(aid)
            report = CancelReport(
                cancelled=[self._snapshot(self._recs[a]) for a in cancelled_ids],
                cancelled_by_server=[self._snapshot(self._recs[a]) for a in server_ids],
                already_applied=[self._snapshot(self._recs[a]) for a in applied_ids],
            )
            if fire:
                self._cb_inflight += 1
            self._cv.notify_all()
        self._run_callbacks(fire)
        return report

    def orphan(
        self, call_ids: list[str], reason: Literal["session_lost"], t_mono: float
    ) -> list[ActionRecord]:
        """Record agent calls ORPHANED with ``session_lost`` (chosen here; ADAPTER Section 2, 8.3 rule
 8, CONSISTENCY AD-6: "the adapter itself records ORPHANED session_lost").

 QUEUED -> ORPHANED (never runs). COMPLETED or FAILED with no claimed final -> ORPHANED (the
 result can no longer be delivered). STARTED is left as it is: the adapter calls again from
 its terminal callback. Returns snapshots after the change.
 """
        if reason != _SESSION_LOST:
            raise ValueError(f"orphan reason must be 'session_lost', got {reason!r}")
        t_req = _finite(t_mono, "t_mono")
        fire: list[ActionRecord] = []
        out: list[ActionRecord] = []
        with self._cv:
            t = self._stamp()
            for call_id in call_ids:
                for aid in self._by_call.get(call_id, ()):
                    rec = self._recs[aid]
                    if rec.actor is not Actor.AGENT:
                        continue
                    if rec.state is _Q:
                        rec.cancel_source = _SESSION_LOST
                        rec.orphan_reason = "session_lost"
                        rec.t_cancel_requested = t_req
                        self._dequeue(rec)
                        self._transition(rec, _O, t, fire)
                    elif rec.state in (_C, _F) and aid not in self._claimed:
                        rec.cancel_source = _SESSION_LOST
                        rec.orphan_reason = "session_lost"
                        rec.t_cancel_requested = t_req
                        self._transition(rec, _O, t, fire)
                    out.append(self._snapshot(rec))
            if fire:
                self._cb_inflight += 1
            self._cv.notify_all()
        self._run_callbacks(fire)
        return out

    def note_final_claimed(self, call_id: str, t_mono: float) -> bool:
        """The adapter took the sending claim of this call's final (chosen here; ADAPTER 8.2, G10).

 Call it synchronously inside ``claim_response(call_id, "final")`` when it returns True. From
 then on ``cancel`` leaves the record as it is and ``cancel_pending`` does not list it (C-10
 "COMPLETED or FAILED with no final claimed"). Sets ``t_result_sent`` and
 ``delivery_lag_ms``. Returns False (and changes nothing) for an unknown id or a record that is
 not terminal yet; never raises, because it runs on the adapter loop.
 """
        try:
            t = float(t_mono)
        except (TypeError, ValueError):
            return False
        with self._lock:
            ids = self._by_call.get(call_id)
            if not ids:
                return False
            rec = self._recs[ids[-1]]
            if rec.state not in TERMINAL_STATES:
                return False
            self._claimed.add(rec.action_id)
            if rec.t_result_sent is None:
                rec.t_result_sent = t
                if rec.t_completed is not None:
                    rec.delivery_lag_ms = self._elapsed_ms(rec.t_completed, t)
            return True

    @contextmanager
    def admission_paused(self) -> Iterator[None]:
        """Hold back admission of new ops while one ``toolCall`` message is dispatched (chosen here).

 G21 dispatches ``functionCalls`` in array order on arrival; inside this block the worker
 starts nothing new (a STARTED op continues), so ``[write_range, cancel_pending]`` in one
 message cancels the write instead of racing the worker (C-10
 ``test_cancel_ordering_on_arrival``). The block must stay short and non-blocking.
 """
        with self._cv:
            self._pause_depth += 1
        try:
            yield
        finally:
            with self._cv:
                self._pause_depth -= 1
                self._cv.notify_all()

    # ------------------------------------------------------------------ holds 

    def arm_hold(self, rule: HoldRule) -> Optional[HoldBinding]:
        """Arm a dynamic hold (C-7, C-17). Also binds, at once, the oldest unstarted QUEUED AGENT
 record with a matching name and ``t_issued > t_armed`` (RV1 #11, a call that arrived on T1
 between t0 and S4). Returns a snapshot of that binding, or None. A ``request_id`` armed
 before raises ``ValueError``."""
        if not isinstance(rule, HoldRule):
            raise ValueError(f"expected a HoldRule, got {type(rule).__name__}")
        with self._cv:
            if rule.request_id in self._rules:
                raise ValueError(f"hold {rule.request_id!r} is already armed")
            rs = _RuleState(rule=rule, max_hold=min(rule.max_hold_s, self._s.max_hold_cap_s))
            self._rules[rule.request_id] = rs
            t = self._stamp()
            self._post_armed(rs, t, rearm=False)
            b = self._bind_at_arm(rs, t)
            self._cv.notify_all()
            return copy.copy(b) if b is not None else None

    def disarm_hold(self, request_id: str) -> None:
        """Disarm a hold (``HoldStartSpec.disarm``): no further binding and no re-arm. A live binding
 keeps holding its action until update or cap. Event ``hold_expired{unconsumed}`` (ack
 ``expired`` when unconsumed). Unknown ids raise ``KeyError``."""
        with self._cv:
            rs = self._rules[request_id]
            if rs.disarmed:
                return
            unconsumed = rs.available
            rs.disarmed = True
            rs.available = False
            t = self._stamp()
            self._post(
                t,
                "hold_expired",
                {
                    "request_id": request_id,
                    "beat_id": rs.rule.beat_id,
                    "reason": "disarmed",
                    "unconsumed": unconsumed,
                    "live_action_id": rs.live,
                },
            )

    def mark_update_pending(
        self, request_id: str, action_id: str, *, cue_last_tick: int, t_mono: float
    ) -> None:
        """A ``hold_update{cue_last_tick}`` was drained and waits for its audio row (C-17; chosen
 here): the binding becomes ``pending_update`` with ``cue_last_tick``. The provisional
 ``held_until`` still applies until ``update_hold``. Unknown bindings raise ``KeyError``."""
        if isinstance(cue_last_tick, bool) or not isinstance(cue_last_tick, int) or cue_last_tick < 0:
            raise ValueError("cue_last_tick must be an int >= 0")
        _finite(t_mono, "t_mono")
        with self._cv:
            b = self._bindings[(request_id, action_id)]
            b.cue_last_tick = cue_last_tick
            if b.state == "provisional":
                b.state = "pending_update"

    def update_hold(
        self,
        request_id: str,
        action_id: str,
        *,
        played_end: Optional[float],
        release_now: bool,
        t_mono: float,
        cue_last_tick: Optional[int] = None,
    ) -> float:
        """Resolve a dynamic hold and return the effective ``held_until`` (C-7).

 ``played_end`` (the ``t_end`` of the audio row of tick ``cue_last_tick +
 participant_lag_ticks``): ``held_until = min(t_issued + max_hold, max(t_issued +
 min_after_issue_s, played_end + after_line_end_s))``, binding ``final``, event
 ``hold_updated``. ``release_now`` (beat skipped): ``held_until = max(t_issued +
 min_after_issue_s, t_mono)``, binding ``released``. Exactly one of the two. A binding the
 cap ended first (``capped``), or whose action is no longer QUEUED, is left as it is and its
 current ``held_until`` returned. A past ``held_until`` makes the action eligible at once.
 Unknown bindings raise ``KeyError``.
 """
        if release_now not in (True, False):
            raise ValueError("release_now must be a bool")
        if release_now == (played_end is not None):
            raise ValueError("set exactly one of played_end or release_now=True")
        if played_end is not None:
            played_end = _finite(played_end, "played_end")
        t_req = _finite(t_mono, "t_mono")
        with self._cv:
            b = self._bindings[(request_id, action_id)]
            rs = self._rules[request_id]
            rec = self._recs[action_id]
            now = self._stamp()
            self._check_cap(b, rec, now)
            if cue_last_tick is not None:
                b.cue_last_tick = cue_last_tick
            if b.state == "capped" or rec.state is not _Q:
                assert rec.held_until is not None
                return rec.held_until
            cap_t = rec.t_issued + rs.max_hold
            clamped = False
            if release_now:
                held = max(rec.t_issued + rs.rule.min_after_issue_s, t_req)
                b.state = "released"
            else:
                assert played_end is not None
                want = max(
                    rec.t_issued + rs.rule.min_after_issue_s,
                    played_end + rs.rule.after_line_end_s,
                )
                clamped = want > cap_t
                held = min(cap_t, want)
                b.played_end = played_end
                b.state = "final"
            rec.held_until = held
            self._point(rec, now)
            self._post(
                now,
                "hold_updated",
                {
                    "request_id": request_id,
                    "action_id": action_id,
                    "cue_last_tick": b.cue_last_tick,
                    "played_end": b.played_end,
                    "held_until": held,
                    "release_now": release_now,
                    "clamped": clamped,
                    "t_request": t_req,
                },
            )
            self._cv.notify_all()
            return held

    # ------------------------------------------------------------------ freeze, quiesce

    def freeze(self, actors: Iterable[Actor | str], reason: str) -> None:
        """Later submits of these actors go straight to ORPHANED (``cancel_source="frozen"``,
 ``orphan_reason`` "quiesce" when ``reason == "quiesce"``, else "frozen"; event
 ``post_close_action``). QUEUED records are left to ``quiesce`` (USER_SIM 4.4, C-7, C-20)."""
        if not isinstance(reason, str) or not reason:
            raise ValueError("freeze reason must be a non-empty str")
        frozen = [Actor(a) for a in actors]
        with self._cv:
            for a in frozen:
                self._frozen[a] = reason

    def quiesce(self, timeout_s: float) -> QuiesceReport:
        """Post-loop quiesce (C-20; blocking allowed): freeze AGENT and USER with reason "quiesce",
 send their QUEUED records (held included) to ORPHANED (``cancel_source="frozen"``,
 ``orphan_reason="quiesce"``), then wait up to ``timeout_s`` for the STARTED record and its
 terminal callbacks, so its final goes out while Live is open. APPARATUS records keep running
 (notification close and postconfig follow)."""
        t_wall = time.monotonic()  # bounds the real wait (timeout_s is wall time)
        t_ep = self._clock.now()  # wait_ms is on the episode clock (I-11; V3.8 determinism)
        fire: list[ActionRecord] = []
        orphaned: list[str] = []
        with self._cv:
            for a in (Actor.AGENT, Actor.USER):
                self._frozen[a] = "quiesce"
            for a in (Actor.AGENT, Actor.USER):
                for aid in list(self._queues[a]):
                    self._orphan_queued(self._recs[aid], "quiesce", fire)
                    orphaned.append(aid)
            waited = self._started if self._started is not None else next(iter(self._watched), None)
            if fire:
                self._cb_inflight += 1
        self._run_callbacks(fire)
        deadline = t_wall + max(0.0, timeout_s)
        with self._cv:
            while self._started is not None or self._watched or self._cb_inflight > 0:  # watched jobs
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cv.wait(remaining)
            timed_out = self._started is not None or bool(self._watched) or self._cb_inflight > 0
        return QuiesceReport(
            orphaned=tuple(orphaned),
            waited_action_id=waited,
            timed_out=timed_out,
            wait_ms=self._elapsed_ms(t_ep, self._clock.now()),
        )

    # ------------------------------------------------------------------ read API

    def views(self, as_of: Optional[float] = None) -> list[ActionView]:
        """Lifecycle views of every record in submit order (C-7, C-17).

 ``as_of`` applies the evidence cutoff (Section 2.3): each record as of its last change with
 ``t_mono < as_of``, records born at or after it left out. The loop passes the tick's ``t0``.
 """
        with self._lock:
            out: list[ActionView] = []
            for aid, rec in self._recs.items():
                hist = self._history.get(aid)
                if not hist:
                    continue
                if as_of is None:
                    p = hist[-1]
                else:
                    p = None
                    for q in reversed(hist):
                        if q.t < as_of:
                            p = q
                            break
                    if p is None:
                        continue
                out.append(
                    ActionView(
                        action_id=aid,
                        actor=rec.actor,
                        name=rec.name,
                        source=rec.source,
                        state=p.state,
                        t_issued=rec.t_issued,
                        t_state=p.t_state,
                        t_completed=p.t_completed,
                        held_until=p.held_until,
                        held_by_request=p.held_by_request,
                        call_id=rec.call_id,
                        lane_seq=p.lane_seq,
                        cancel_source=p.cancel_source,
                    )
                )
            return out

    def record(self, action_id: str) -> Optional[ActionRecord]:
        """Snapshot of one record, or None. The adapter re-reads lane state here on its own loop."""
        with self._lock:
            rec = self._recs.get(action_id)
            return self._snapshot(rec) if rec is not None else None

    def record_for_call(self, call_id: str) -> Optional[ActionRecord]:
        """Snapshot of the latest AGENT record with this call id, or None."""
        with self._lock:
            ids = self._by_call.get(call_id)
            return self._snapshot(self._recs[ids[-1]]) if ids else None

    def records(self) -> list[ActionRecord]:
        """Snapshots of every record in submit order."""
        with self._lock:
            return [self._snapshot(r) for r in self._recs.values()]

    def binding(self, request_id: str, action_id: str) -> Optional[HoldBinding]:
        """Snapshot of one hold binding, or None (the request executor reads it to pick its ack)."""
        with self._lock:
            b = self._bindings.get((request_id, action_id))
            return copy.copy(b) if b is not None else None

    def bindings(self) -> list[HoldBinding]:
        with self._lock:
            return [copy.copy(b) for b in self._bindings.values()]

    def summary(self, t_s: Optional[float] = None) -> dict[str, Any]:
        """The row's ``lane`` field (C-7): {agent_pending, user_pending, apparatus_pending, started,
 held, vm_suspect}; pending = QUEUED or STARTED; ``held`` lists held action ids at ``t_s``."""
        with self._lock:
            t = self._clock.now() if t_s is None else t_s
            pending = {a: 0 for a in Actor}
            held: list[str] = []
            for rec in self._recs.values():
                if rec.state in PENDING_STATES:
                    pending[rec.actor] += 1
                if rec.is_held(t):
                    held.append(rec.action_id)
            out = {
                "agent_pending": pending[Actor.AGENT],
                "user_pending": pending[Actor.USER],
                "apparatus_pending": pending[Actor.APPARATUS],
                "started": self._started,
                "held": held,
                "vm_suspect": self._suspect_flag,
            }
            if self._watched:  # long-running world ops followed outside the lane (absent otherwise)
                out["watched"] = sorted(self._watched)
            return out

    def error_counts(self) -> dict[str, int]:
        """Lane failures by actor (C-7): never tau2 ``num_errors``."""
        with self._lock:
            return {
                "agent_action_errors": self._errors[Actor.AGENT],
                "user_action_errors": self._errors[Actor.USER],
                "apparatus_action_errors": self._errors[Actor.APPARATUS],
            }

    # ------------------------------------------------------------------ internals: submit

    def _world_ops(self) -> Any:
        """The world's own VM-side ops of the compiler (``desktop.app_ops``), or None (calc_ops)."""
        world = getattr(getattr(self._vm, "compiler", None), "world_ops", None)
        return world if world is not None else getattr(self._compiler, "world_ops", None)

    def _validate_submit(self, rec: ActionRecord) -> None:
        allowed = ACTOR_OPS[rec.actor]
        world = self._world_ops() if rec.actor is Actor.AGENT else None
        if world is not None:  # the agent's names are the world's VM tools and ops, nothing else
            if world.op_class(rec.name) is None:
                raise ValueError(
                    f"{rec.actor.value} may not submit {rec.name!r}: not a VM tool or op of the world's op table"
                )
            if not world.agent_may_submit(rec.name):  # internal ops (snapshot, locate, jobs) are the harness's
                raise ValueError(f"{rec.actor.value} may not submit {rec.name!r}: an internal op of the world's op table")
        elif rec.name not in allowed:
            raise ValueError(
                f"{rec.actor.value} may not submit {rec.name!r} (allowed: {sorted(allowed)})"
            )
        if rec.state is not _Q:
            raise ValueError(f"a submitted record must be QUEUED, got {rec.state.value}")
        for name in _LANE_OWNED:
            if getattr(rec, name) is not None:
                raise ValueError(f"ActionRecord.{name} is set by the lane, not the submitter")
        if rec.hold_capped or rec.effect_unknown:
            raise ValueError("hold_capped and effect_unknown are set by the lane")
        if rec.actor is not Actor.AGENT and not rec.source:
            raise ValueError(f"{rec.actor.value} records must name their source")
        if rec.actor is Actor.AGENT and not rec.call_id:
            raise ValueError("AGENT records need the call_id of their toolCall")
        if rec.actor is not Actor.AGENT and rec.call_id is not None:
            raise ValueError("only AGENT records carry a call_id")
        name = rec.name
        if name in USER_OPS and "argv" not in rec.args:
            if self._compiler is None:
                raise ValueError(f"{name} needs a compiler or a precompiled args['argv']")
            if name == "pointer_move":
                xy = rec.args.get("xy_px")
                if (
                    not isinstance(xy, (list, tuple))
                    or len(xy) != 2
                    or not all(isinstance(v, int) and not isinstance(v, bool) for v in xy)
                ):
                    raise ValueError("pointer_move needs args['xy_px'] = [x, y] ints")
                _finite(rec.args.get("move_s"), "pointer_move move_s", minimum=0.0)
            elif rec.args.get("direction") not in ("up", "down"):
                raise ValueError("scroll needs args['direction'] 'up' or 'down'")
        if name in ARGV_OPS or (name in USER_OPS and "argv" in rec.args):
            argv = rec.args.get("argv")
            if (
                not isinstance(argv, (list, tuple))
                or not argv
                or not all(isinstance(a, str) for a in argv)
            ):
                raise ValueError(f"{name} needs args['argv'] as a non-empty list of str")
            if "timeout_s" in rec.args:  # a world pop-up that takes longer than execute_s (an email)
                _finite(rec.args["timeout_s"], f"{name} timeout_s", minimum=0.0)
                if not 0 < float(rec.args["timeout_s"]) <= ARGV_MAX_TIMEOUT_S:
                    raise ValueError(f"{name} timeout_s must be above 0 and at most {ARGV_MAX_TIMEOUT_S:.0f} s")
        if name == "activate_window":
            if not isinstance(rec.args.get("window_name"), str) or not isinstance(
                rec.args.get("strict"), bool
            ):
                raise ValueError("activate_window needs args window_name (str) and strict (bool)")
        if name == "sleep":
            _finite(rec.args.get("seconds"), "sleep seconds", minimum=0.0)

    def _new_action_id(self) -> str:
        while True:
            aid = "a_%03d" % next(self._ids)
            if aid not in self._recs:
                return aid

    def _find_duplicate(self, rec: ActionRecord) -> Optional[str]:
        # ADAPTER 8.3 rule 9: no deduplication, only the log field. A duplicate is a re-issue of the
        # same call (name and args) while the earlier one is still pending.
        for other in reversed(list(self._recs.values())):
            if (
                other.actor is Actor.AGENT
                and other.state in PENDING_STATES
                and other.name == rec.name
                and other.args == rec.args
            ):
                return other.action_id
        return None

    # ------------------------------------------------------------------ internals: transitions

    def _stamp(self) -> float:
        # Under the lock: the episode clock, never below the last post, so post order is time order.
        t = float(self._clock.now())
        if t < self._last_post_t:
            t = self._last_post_t
        return t

    def _post(self, t: float, kind: str, payload: dict[str, Any]) -> None:
        with self._lock:
            if t < self._last_post_t:
                t = self._last_post_t
            self._last_post_t = t
            try:
                self._sink.post(t, kind, payload, source="lane")
            except Exception as exc:  # a broken sink must not take the lane down
                logger.error(f"InputLane: sink.post({kind}) failed: {exc!r}")

    def _snapshot(self, rec: ActionRecord) -> ActionRecord:
        return copy.deepcopy(rec)

    def _point(self, rec: ActionRecord, t: float) -> None:
        hist = self._history.setdefault(rec.action_id, [])
        t_state = hist[-1].t_state if hist and hist[-1].state == rec.state.value else t
        hist.append(
            _ViewPoint(
                t=t,
                state=rec.state.value,
                t_state=t_state,
                t_completed=rec.t_completed,
                held_until=rec.held_until,
                held_by_request=rec.held_by_request,
                lane_seq=rec.lane_seq,
                cancel_source=rec.cancel_source,
            )
        )

    def _born(
        self, rec: ActionRecord, state: ActionState, t: float, fire: list[ActionRecord]
    ) -> None:
        assert is_legal_edge(rec.actor, None, state)
        rec.state = state
        self._emit_transition(rec, None, state, t, fire)

    def _transition(
        self, rec: ActionRecord, to: ActionState, t: float, fire: list[ActionRecord]
    ) -> None:
        frm = rec.state
        if not is_legal_edge(rec.actor, frm, to):
            raise AssertionError(
                f"illegal lane edge {frm.value} -> {to.value} for {rec.actor.value} {rec.action_id}"
            )
        rec.state = to
        if frm is _Q:
            self._binding_ended(rec, t)
        self._emit_transition(rec, frm, to, t, fire)

    def _emit_transition(
        self,
        rec: ActionRecord,
        frm: Optional[ActionState],
        to: ActionState,
        t: float,
        fire: list[ActionRecord],
    ) -> None:
        self._point(rec, t)
        terminal = to in TERMINAL_STATES
        first = terminal and rec.action_id not in self._fired
        self._post(
            t,
            "action_transition",
            {
                "action_id": rec.action_id,
                "actor": rec.actor.value,
                "from": frm.value if frm is not None else None,
                "to": to.value,
                "t_mono": t,
                "lane_seq": rec.lane_seq,
                "terminal": terminal,
                "first_terminal": first,
                "record": self._snapshot(rec),
            },
        )
        if first:
            # Callbacks fire once per record: a later CANCEL_LATE or ORPHANED of a COMPLETED agent
            # record is read by the adapter on its pending delivery hop (ADAPTER 8.2 re-read rule).
            self._fired.add(rec.action_id)
            fire.append(self._snapshot(rec))
        self._cv.notify_all()

    def _dequeue(self, rec: ActionRecord) -> None:
        q = self._queues[rec.actor]
        if rec.action_id in q:
            q.remove(rec.action_id)

    def _orphan_queued(
        self, rec: ActionRecord, orphan_reason: OrphanReason, fire: list[ActionRecord]
    ) -> None:
        rec.cancel_source = _FROZEN
        rec.orphan_reason = orphan_reason
        self._dequeue(rec)
        self._transition(rec, _O, self._stamp(), fire)

    def _apply_cancel(
        self,
        rec: ActionRecord,
        source: CancelSource,
        t_req: float,
        t: float,
        fire: list[ActionRecord],
    ) -> bool:
        """Apply one cancel under the lock. True if it changed the record's lifecycle."""
        if rec.cancel_source is not None:
            return False
        if rec.state is _Q:
            rec.cancel_source = source
            rec.t_cancel_requested = t_req
            self._dequeue(rec)
            self._transition(rec, _X, t, fire)
            return True
        if rec.state is _S:
            # Nothing preempts a STARTED op; it becomes CANCEL_LATE when the reply arrives.
            rec.cancel_source = source
            rec.t_cancel_requested = t_req
            self._point(rec, t)
            return True
        if (
            rec.state in (_C, _F)
            and rec.t_started is not None
            and rec.action_id not in self._claimed
        ):
            rec.cancel_source = source
            rec.t_cancel_requested = t_req
            self._transition(rec, _L, t, fire)
            return True
        return False

    # ------------------------------------------------------------------ internals: holds

    def _post_armed(self, rs: _RuleState, t: float, *, rearm: bool) -> None:
        r = rs.rule
        self._post(
            t,
            "hold_armed",
            {
                "request_id": r.request_id,
                "beat_id": r.beat_id,
                "action_names": sorted(r.action_names),
                "t_armed": r.t_armed,
                "max_hold_s": rs.max_hold,
                "max_holds": r.max_holds,
                "rearm_if_unused": r.rearm_if_unused,
                "rearm": rearm,
                "n_bound": rs.n_bound,
            },
        )

    def _bind(
        self, rs: _RuleState, rec: ActionRecord, bound_at: Literal["submit", "arm"], t: float
    ) -> HoldBinding:
        until = rec.t_issued + rs.max_hold
        b = HoldBinding(
            request_id=rs.rule.request_id,
            action_id=rec.action_id,
            bound_at=bound_at,
            t_bound=t,
            provisional_until=until,
        )
        rs.available = False
        rs.n_bound += 1
        rs.live = rec.action_id
        self._bindings[(b.request_id, b.action_id)] = b
        self._binding_by_action[rec.action_id] = b
        rec.held_by_request = b.request_id
        rec.held_until = until
        self._point(rec, t)
        self._post(
            t,
            "hold_bound",
            {
                "request_id": b.request_id,
                "beat_id": rs.rule.beat_id,
                "action_id": rec.action_id,
                "call_id": rec.call_id,
                "name": rec.name,
                "bound_at": bound_at,
                "t_bound": t,
                "t_issued": rec.t_issued,
                "provisional_until": until,
            },
        )
        return b

    def _bind_at_submit(self, rec: ActionRecord, t: float) -> None:
        # C-7: the first armed rule whose names contain rec.name and t_armed < rec.t_issued.
        for rs in self._rules.values():
            if (
                rs.available
                and rec.name in rs.rule.action_names
                and rs.rule.t_armed < rec.t_issued
            ):
                self._bind(rs, rec, "submit", t)
                return

    def _bind_at_arm(self, rs: _RuleState, t: float) -> Optional[HoldBinding]:
        # RV1 #11: the oldest unstarted QUEUED agent record issued after t_armed with a matching name.
        if not rs.available:
            return None
        for aid in self._queues[Actor.AGENT]:
            rec = self._recs[aid]
            if (
                rec.held_by_request is None
                and rec.name in rs.rule.action_names
                and rec.t_issued > rs.rule.t_armed
            ):
                return self._bind(rs, rec, "arm", t)
        return None

    def _binding_ended(self, rec: ActionRecord, t: float) -> None:
        """The bound record left QUEUED (started, cancelled or orphaned). An unused binding (no
 update and no release, so the beat line never ran) re-arms its rule when the rule allows
 it (``rearm_if_unused``, ``max_holds``; RV5 m1)."""
        b = self._binding_by_action.get(rec.action_id)
        if b is None:
            return
        rs = self._rules[b.request_id]
        if rs.live != rec.action_id:
            return
        rs.live = None
        used = b.state in ("final", "released")
        # No re-arm once agent submits can no longer be held (frozen or closed lane).
        if (
            not used
            and rs.rule.rearm_if_unused
            and not rs.disarmed
            and rs.n_bound < rs.rule.max_holds
            and not self._closed
            and Actor.AGENT not in self._frozen
        ):
            rs.available = True
            self._post_armed(rs, t, rearm=True)
            self._bind_at_arm(rs, t)

    def _check_cap(self, b: HoldBinding, rec: ActionRecord, now: float) -> None:
        if (
            b.state in ("provisional", "pending_update")
            and rec.state is _Q
            and now >= b.provisional_until
        ):
            b.state = "capped"
            rec.hold_capped = True
            rec.held_until = b.provisional_until
            self._point(rec, now)
            self._post(
                now,
                "hold_capped",
                {
                    "request_id": b.request_id,
                    "action_id": rec.action_id,
                    "held_until": b.provisional_until,
                    "cue_last_tick": b.cue_last_tick,
                },
            )

    def _check_caps(self, now: float) -> None:
        for rs in self._rules.values():
            if rs.live is None:
                continue
            b = self._binding_by_action[rs.live]
            self._check_cap(b, self._recs[rs.live], now)

    # ------------------------------------------------------------------ internals: callbacks

    def _run_callbacks(self, snaps: list[ActionRecord]) -> None:
        """Run every terminal callback for these snapshots, outside the lane lock (RV1 #4, #12).

 The caller incremented ``_cb_inflight`` under the lock when ``snaps`` is non-empty.
 """
        if not snaps:
            return
        try:
            callbacks = self._callbacks
            slow_ms = self._s.callback_slow_ms
            for snap in snaps:
                for name, cb in callbacks:
                    t0 = time.perf_counter()
                    try:
                        cb(copy.deepcopy(snap))
                    except Exception as exc:
                        logger.warning(
                            f"InputLane: callback {name} raised on {snap.action_id}: {exc!r}"
                        )
                        self._post(
                            self._stamp_unlocked(),
                            "callback_error",
                            {"callback": name, "action_id": snap.action_id, "exc": repr(exc)},
                        )
                    ms = (time.perf_counter() - t0) * 1000.0
                    if ms > slow_ms:
                        self._post(
                            self._stamp_unlocked(),
                            "callback_slow",
                            {"callback": name, "action_id": snap.action_id, "ms": ms},
                        )
        finally:
            with self._cv:
                self._cb_inflight -= 1
                self._cv.notify_all()

    def _elapsed_ms(self, t_from: float, t_to: float) -> float:
        # A production EpisodeClock stamps pre-start events in a separate frame and offers
        # rebase(); map both ends into one frame so an op that spans P8 gets a true duration.
        rebase = getattr(self._clock, "rebase", None)
        if rebase is not None:
            t_from, t_to = rebase(t_from), rebase(t_to)
        return (t_to - t_from) * 1000.0

    def _stamp_unlocked(self) -> float:
        with self._lock:
            return self._stamp()

    # ------------------------------------------------------------------ internals: worker (T2)

    def _worker_main(self) -> None:
        try:
            self._worker_loop()
        except BaseException as exc:  # the lane worker must never die silently (C-19)
            logger.exception("InputLane worker died")
            fire: list[ActionRecord] = []
            with self._cv:
                self._fatal = self._fatal or "worker_exception"
                aid = self._started
                if aid is not None:
                    rec = self._recs[aid]
                    rec.error = f"lane worker died: {exc!r}"
                    rec.effect_unknown = True
                    rec.t_completed = self._stamp()
                    self._started = None
                    self._transition(rec, _L if rec.cancel_source else _F, rec.t_completed, fire)
                self._post(
                    self._stamp(),
                    "lane_fatal",
                    {"reason": "worker_exception", "after_action_id": aid, "error": repr(exc)},
                )
                if fire:
                    self._cb_inflight += 1
            self._run_callbacks(fire)

    def _worker_loop(self) -> None:
        while True:
            rec: Optional[ActionRecord] = None
            recover = False
            with self._cv:
                while True:
                    if self._closed:
                        return
                    if self._fatal is None:
                        now = self._stamp()
                        self._check_caps(now)
                        if self._suspect_flag:
                            recover = True
                            break
                        if self._pause_depth == 0:
                            rec, wait_s = self._pick(now)
                            if rec is not None:
                                self._admit(rec, now)
                                break
                        else:
                            wait_s = None
                    else:
                        wait_s = None
                    self._cv.wait(wait_s)
            if recover:
                self._recover()
                continue
            assert rec is not None
            outcome = self._execute(rec)
            if outcome is _WATCHED:  # a long-running world op: its watcher finishes the record
                continue
            self._finish(rec, outcome)
            self._world_snapshot_after(rec)  # desktop.app_ops.snapshot_after; nothing otherwise

    def _pick(self, now: float) -> tuple[Optional[ActionRecord], Optional[float]]:
        """USER head, else APPARATUS head, else AGENT head unless it is held (C-7 scheduling)."""
        wait_s: Optional[float] = None
        for actor in _ORDER:
            q = self._queues[actor]
            if not q:
                continue
            head = self._recs[q[0]]
            if (
                actor is Actor.AGENT
                and head.held_until is not None
                and now < head.held_until
            ):
                wait_s = min(self._s.poll_s, max(0.0, head.held_until - now))
                continue
            return head, None
        if wait_s is None and any(rs.live is not None for rs in self._rules.values()):
            wait_s = self._s.poll_s
        return None, wait_s

    def _admit(self, rec: ActionRecord, now: float) -> None:
        self._dequeue(rec)
        self._lane_seq += 1
        rec.lane_seq = self._lane_seq
        rec.t_started = now
        base = rec.t_issued if rec.held_until is None else max(rec.t_issued, rec.held_until)
        rec.lane_wait_ms = max(0.0, self._elapsed_ms(base, now))
        eligible_since = max(
            rec.t_submitted if rec.t_submitted is not None else rec.t_issued,
            rec.held_until if rec.held_until is not None else -math.inf,
        )
        if (
            self._last_actor is not None
            and self._last_actor is not rec.actor
            and eligible_since < self._last_end_t
        ):
            self._post(
                now,
                "lane_contention",
                {
                    "action_id": rec.action_id,
                    "waiting_actor": rec.actor.value,
                    "busy_actor": self._last_actor.value,
                    "wait_ms": max(0.0, self._elapsed_ms(eligible_since, now)),
                },
            )
        self._started = rec.action_id
        self._transition(rec, _S, now, [])

    def _execute(self, rec: ActionRecord) -> _Outcome:
        """Run one op on T2, outside the lock, blocking on its reply. Never retried (I-4)."""
        name = rec.name
        args = rec.args  # deep-copied at submit and never mutated afterwards
        world = self._world_ops() if rec.actor is Actor.AGENT else None  # desktop.app_ops
        try:
            if world is not None or name in AGENT_VM_OPS:  # CALC_OPS plus the ComputerUseWorld chart ops
                res = self._vm.calc_op(
                    name,
                    copy.deepcopy(args),
                    mutating=True,
                    timeout_s=self._s.calc_op_timeout_s,
                    lock_wait_s=self._s.lock_wait_lane_s,
                )
                out = self._from_exec(res)
                if out.ok and (out.payload is None or out.payload.get("ok") is not True):
                    # HTTP 200 alone is never success (C-8): fail closed on a reply without JSON ok.
                    out.ok = False
                    out.effect_unknown = True
                    out.error = out.error or "reply ok without the calc_ops JSON ok flag"
                if world is not None:  # a long-running world op answers running: poll it to its end
                    if bool(world.jobs.get("watch", True)) and self._job_running(world, out):
                        return self._watch_world_job(rec, world, out)
                    out = self._poll_world_job(world, out)
                return out
            if name in USER_OPS or name in ARGV_OPS:
                if "argv" in args:
                    argv = list(args["argv"])
                elif name == "pointer_move":
                    assert self._compiler is not None
                    x, y = args["xy_px"]
                    argv = self._compiler.pointer_move_argv(int(x), int(y), float(args["move_s"]))
                else:
                    assert self._compiler is not None
                    argv = self._compiler.scroll_argv(str(args["direction"]))
                res = self._vm.execute(
                    argv, mutating=True,
                    # a world pop-up's own wait (validated at submit); every other record: execute_s
                    timeout_s=float(args["timeout_s"]) if "timeout_s" in args else self._s.execute_timeout_s,
                )
                return self._from_exec(res)
            focus = self._world_switch_op(rec)
            if focus is not None:  # the user's window switch through the world's own window matching
                return self._from_exec(self._vm.calc_op(
                    focus, {"window": str(args["window_name"])}, mutating=True,
                    timeout_s=self._s.calc_op_timeout_s, lock_wait_s=self._s.lock_wait_lane_s))
            if name == "activate_window":
                res = self._vm.setup_activate_window(
                    str(args["window_name"]), bool(args["strict"])
                )
                return self._from_exec(res)
            if name == "sleep":
                if self._close_evt.wait(float(args["seconds"])):
                    # A wait cut short by close did not do what the postconfig step asked for.
                    return _Outcome(ok=False, error="sleep interrupted by lane close")
                return _Outcome(ok=True)
            raise AssertionError(f"no executor for {name!r}")  # refused at submit
        except Exception as exc:
            # A client that raises instead of returning an ExecResult: nothing is known about the
            # VM side, so this is a transport failure with effect unknown, never retried.
            return _Outcome(
                ok=False,
                error=f"vm client raised: {exc!r}",
                effect_unknown=True,
            )

    def _poll_world_job(self, world: Any, out: _Outcome) -> _Outcome:
        """A world op that answered ``receipt.state: running`` with ``detail.poll`` ({op, args}, a read op)
 is polled on the client's read path every ``JOB_POLL_S`` until its ``state`` ends (``JOB_END_STATES``), the
 lane closes or ``JOB_POLL_MAX_S`` pass. The record stays STARTED meanwhile (one op in flight: the lane waits
 for the job). The agent's receipt is the op's own with the final ``state``; the poll replies go under
 ``detail.job`` for the record. Any other outcome is returned unchanged."""
        payload = out.payload or {}
        receipt = payload.get("receipt")
        detail = payload.get("detail")
        poll = detail.get("poll") if isinstance(detail, dict) else None
        if not out.ok or not isinstance(receipt, dict) or receipt.get("state") != "running":
            return out
        if not isinstance(poll, dict) or world.op_class(str(poll.get("op"))) != "read":
            return _Outcome(ok=False, payload=payload, error=f"running op without a read poll op: {poll!r}",
                            error_code="internal", effect_unknown=True, t_req=out.t_req, t_resp=out.t_resp)
        op, pargs = str(poll["op"]), dict(poll.get("args") or {})
        jobs = getattr(world, "jobs", None) or {}  # desktop.app_ops.jobs 
        poll_s = float(jobs.get("poll_s", JOB_POLL_S))
        max_s = float(jobs.get("max_s", JOB_POLL_MAX_S))
        lock_wait_s = float(jobs.get("lock_wait_s", JOB_POLL_LOCK_WAIT_S))
        max_failures = int(jobs.get("max_failures", JOB_POLL_MAX_FAILURES))
        start = time.monotonic()
        failures = 0
        last: Optional[dict[str, Any]] = None

        def stopped(why: str) -> _Outcome:
            # the lane closed or the job ran too long: stop the job so nothing writes a result file after
            # the call, and keep what the poll and the stop said under detail.job 
            job = {"last": last, "stopped_by_harness": why, "cancel": self._cancel_world_job(world, poll)}
            return _Outcome(ok=False, payload={**payload, "detail": {**detail, "job": job}},
                            error=f"job poll stopped: {why}", error_code="timeout", effect_unknown=True,
                            t_req=out.t_req, t_resp=out.t_resp)

        while True:
            if self._close_evt.wait(poll_s):
                return stopped("the lane closed")
            try:
                res = self._vm.calc_op(op, copy.deepcopy(pargs), mutating=False,
                                       timeout_s=self._s.calc_op_timeout_s, lock_wait_s=lock_wait_s)
                got = self._from_exec(res)
            except Exception as exc:
                got = _Outcome(ok=False, error=f"vm client raised: {exc!r}")
            rep = got.payload.get("receipt") if got.ok and got.payload else None
            if isinstance(rep, dict) and rep.get("state"):
                failures = 0
                last = dict(rep)
                state = str(rep["state"])
                if state in JOB_END_STATES:
                    final = dict(payload)
                    keys_of = getattr(world, "passthrough_keys", None)  # the IDE exception's fields
                    keys = tuple(keys_of(payload.get("op"))) if callable(keys_of) else ()
                    final["receipt"] = world.final_job_receipt(receipt, last, state, keys)  # exit status, summary
                    final["detail"] = {**detail, "job": last}
                    if state == "completed":
                        return _Outcome(ok=True, payload=final, t_req=out.t_req, t_resp=got.t_resp)
                    final["ok"] = False
                    return _Outcome(ok=False, payload=final, error=f"the job ended {state}",
                                    error_code="app_error", effect_unknown=state == "lost",
                                    t_req=out.t_req, t_resp=got.t_resp)
            else:
                failures += 1
                if failures >= max_failures:
                    return _Outcome(ok=False, payload=payload, error=f"job poll failed: {got.error or got.error_code}",
                                    error_code="unavailable", effect_unknown=True, t_req=out.t_req)
            if time.monotonic() - start > max_s:
                return stopped(f"the job was still running after {max_s:.0f} s")

    @staticmethod
    def _job_running(world: Any, out: _Outcome) -> bool:
        """Whether a world op's reply starts a job the lane would poll (``receipt.state: running`` with a
 read ``detail.poll``); anything else, a malformed poll included, is handled by ``_poll_world_job`` in line."""
        payload = out.payload or {}
        receipt, detail = payload.get("receipt"), payload.get("detail")
        poll = detail.get("poll") if isinstance(detail, dict) else None
        return bool(out.ok and isinstance(receipt, dict) and receipt.get("state") == "running"
                    and isinstance(poll, dict) and world.op_class(str(poll.get("op"))) == "read")

    def _watch_world_job(self, rec: ActionRecord, world: Any, out: _Outcome) -> _Outcome:
        """Follow a started job outside the lane (desktop.app_ops.jobs.watch;): the record
 stays STARTED and the agent's reply still waits for the job's end, but the lane is free at once, so the
 user's pointer, a pop-up and the agent's next tool run meanwhile. A watcher thread polls the job exactly as
 the lane did (``_poll_world_job``: end receipt, the stop at close or after ``jobs.max_s``), then finishes
 the record and takes the app's snapshot when ``snapshot_after`` names it. Returns ``_WATCHED``."""
        def run() -> None:
            try:
                final = self._poll_world_job(world, out)
            except Exception as exc:  # the watcher must finish its record whatever happens
                final = _Outcome(ok=False, error=f"job watcher raised: {exc!r}", effect_unknown=True)
            try:
                self._finish(rec, final)
                self._world_snapshot_after(rec)
            finally:
                with self._cv:
                    self._watched.pop(rec.action_id, None)
                    self._cv.notify_all()

        t = threading.Thread(target=run, name=f"calc-lane-job-{rec.action_id}", daemon=True)
        with self._cv:
            self._watched[rec.action_id] = t
            if self._started == rec.action_id:
                self._started = None
            self._post(self._stamp(), "job_watched", {"action_id": rec.action_id, "name": rec.name,
                                                       "poll": copy.deepcopy((out.payload or {}).get("detail", {}).get("poll"))})
            self._cv.notify_all()
        t.start()
        return _WATCHED

    def _world_switch_op(self, rec: ActionRecord) -> Optional[str]:
        """``desktop.focus_window`` for the user's window switch (an APPARATUS ``activate_window`` whose
 source is ``apparatus:switch_window...``) when the world's op table has it as a view op: the same matching
 as the agent's ``focus_window`` (app labels and the scenario's window aliases), where a title substring
 fails for Terminal and VS Code. None otherwise (postconfig and calc_ops worlds keep OSWorld's activate)."""
        if rec.name != "activate_window" or not str(rec.source or "").startswith("apparatus:switch_window"):
            return None
        world = self._world_ops()
        op = "desktop.focus_window"
        return op if world is not None and world.op_class(op) == "view" else None

    def _cancel_world_job(self, world: Any, poll: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Stop the job a poll follows (``core.job`` gives ``core.cancel_job``); its reply for the record, or
 None when the job cannot be stopped by the harness (a command typed into a terminal stays the agent's)."""
        stop = world.job_cancel(poll)
        if stop is None:
            return None
        try:
            got = self._from_exec(self._vm.calc_op(stop[0], dict(stop[1]), mutating=True,
                                                   timeout_s=self._s.calc_op_timeout_s,
                                                   lock_wait_s=float((getattr(world, "jobs", None) or {}).get(
                                                       "lock_wait_s", JOB_POLL_LOCK_WAIT_S))))
        except Exception as exc:
            return {"op": stop[0], "ok": False, "error": f"vm client raised: {exc!r}"}
        rep = got.payload.get("receipt") if got.payload else None
        return {"op": stop[0], "ok": got.ok, "state": rep.get("state") if isinstance(rep, dict) else None,
                "error": got.error}

    def _world_snapshot_after(self, rec: ActionRecord) -> None:
        """After a completed mutating op of an app in ``desktop.app_ops.snapshot_after``, take that app's
 ``<app>.snapshot`` before the lane admits anything else and post it as the record's ``post_action`` row
 (``state_after`` keyed by the app), so the state series shows each change on its own. Runs on T2."""
        world = self._world_ops() if rec.actor is Actor.AGENT else None
        if world is None or not world.snapshot_after or rec.state is not ActionState.COMPLETED:
            return
        if world.op_class(rec.name) != "mutating":
            return
        app = world.resolve(rec.name).app
        op = world.snapshot_op(app) if app in world.snapshot_after else None
        if op is None:
            return
        try:
            got = self._from_exec(self._vm.calc_op(op, {}, mutating=False, timeout_s=self._s.calc_op_timeout_s,
                                                   lock_wait_s=float((getattr(world, "jobs", None) or {}).get(
                                                       "lock_wait_s", JOB_POLL_LOCK_WAIT_S))))
        except Exception as exc:
            got = _Outcome(ok=False, error=f"vm client raised: {exc!r}")
        rep = got.payload.get("receipt") if got.ok and got.payload else None
        self._post(
            self._stamp(),
            "post_action",
            {
                "reason": "post_action",
                "trigger_action_id": rec.action_id,
                "lane_seq": rec.lane_seq,
                "actor": rec.actor.value,
                "t_req": got.t_req if got.t_req is not None else rec.t_completed,
                "t_resp": got.t_resp if got.t_resp is not None else self._stamp(),
                "state_after": {app: copy.deepcopy(rep)} if isinstance(rep, dict) else None,
                "cells_changed": None,
                "healed": None,
                "error_code": None if isinstance(rep, dict) else (got.error_code or "snapshot_failed"),
                "snapshot_op": op,
            },
        )

    @staticmethod
    def _from_exec(res: "ExecResult") -> _Outcome:
        payload = res.payload
        if payload is not None and not isinstance(payload, dict):
            payload = None
        return _Outcome(
            ok=bool(res.ok),
            payload=dict(payload) if payload is not None else None,
            error=res.error or res.transport_error,
            error_code=res.error_code,
            effect_unknown=bool(res.effect_unknown),
            http_status=res.http_status,
            vm_rc=res.vm_rc,
            stderr_tail=res.stderr_tail or None,
            t_req=res.t_req,
            t_resp=res.t_resp,
        )

    def _finish(self, rec: ActionRecord, out: _Outcome) -> None:
        fire: list[ActionRecord] = []
        with self._cv:
            t = self._stamp()
            rec.t_completed = t
            rec.exec_ms = max(
                0.0, self._elapsed_ms(rec.t_started if rec.t_started is not None else t, t)
            )
            payload = out.payload
            world = self._world_ops() if rec.actor is Actor.AGENT else None  # desktop.app_ops
            world_mutating = world is not None and world.op_class(rec.name) == "mutating"
            # an app whose snapshot follows each change posts that row instead (_world_snapshot_after)
            world_detail_row = world_mutating and world.resolve(rec.name).app not in world.snapshot_after
            # a watched job finishes on its watcher while another record may be STARTED
            if payload is not None:
                rec.state_after = copy.deepcopy(payload.get("state_after"))
                if world_mutating and isinstance(payload.get("detail"), dict):
                    # a world op's state after is the reply's detail (the op's _detail), keyed by its app
                    rec.state_after = {world.resolve(rec.name).app: copy.deepcopy(payload["detail"])}
                cc = payload.get("cells_changed")
                rec.cells_changed = list(cc) if isinstance(cc, (list, tuple)) else None
                healed = payload.get("healed")
                rec.healed = copy.deepcopy(healed) if healed else None
                # state_after stays on its own field: it never travels to the agent (I-6).
                rec.result = {k: copy.deepcopy(v) for k, v in payload.items() if k != "state_after"}
            if not out.ok:
                rec.error = out.error or (
                    f"{out.error_code}" if out.error_code else "op failed"
                )
                rec.error_code = out.error_code
                rec.effect_unknown = out.effect_unknown
                self._errors[rec.actor] += 1
            rec.http_status = out.http_status
            rec.vm_rc = out.vm_rc
            rec.vm_stderr_tail = out.stderr_tail
            if rec.cancel_source is not None:
                to = _L
            else:
                to = _C if out.ok else _F
            if self._started == rec.action_id:  # a watched job is no longer the started record
                self._started = None
            self._last_end_t = t
            self._last_actor = rec.actor
            self._transition(rec, to, t, fire)
            if (rec.name in STATE_AFTER_OPS or world_detail_row) and rec.state_after is not None:  # charts, world ops
                self._post(
                    t,
                    "post_action",
                    {
                        "reason": "post_action",
                        "trigger_action_id": rec.action_id,
                        "lane_seq": rec.lane_seq,
                        "actor": rec.actor.value,
                        "t_req": out.t_req if out.t_req is not None else rec.t_started,
                        "t_resp": out.t_resp if out.t_resp is not None else t,
                        "state_after": copy.deepcopy(rec.state_after),
                        "cells_changed": copy.deepcopy(rec.cells_changed),
                        "healed": copy.deepcopy(rec.healed),
                        "error_code": rec.error_code,
                    },
                )
            if rec.healed:
                self._post(
                    t,
                    "vm_healed",
                    {
                        "source": "reply",
                        "action_id": rec.action_id,
                        "after_action_id": self._suspect_after,
                        "heal": copy.deepcopy(rec.healed),
                        "ping": None,
                    },
                )
            if not out.ok and out.effect_unknown:
                # the op process may still hold the VM; admit nothing until it is clear.
                self._suspect_flag = True
                self._suspect_after = rec.action_id
                logger.warning(
                    f"InputLane: {rec.action_id} {rec.name} failed with effect unknown: {rec.error}"
                )
                self._post(
                    t,
                    "vm_suspect",
                    {"after_action_id": rec.action_id, "attempt": 0, "error": rec.error},
                )
            if fire:
                self._cb_inflight += 1
            self._cv.notify_all()
        self._run_callbacks(fire)

    def _recover(self) -> None:
        """Locked ping, heal if the ping reports a killed op, then admit again (C-7)."""
        with self._lock:
            after = self._suspect_after
        attempt = 0
        while True:
            with self._lock:
                if self._closed:
                    return
            attempt += 1
            error: Optional[str] = None
            ping_payload: Optional[dict[str, Any]] = None
            heal_payload: Optional[dict[str, Any]] = None
            world = self._world_ops()  # a world's dispatcher pings as core.ping and heals in line
            ping = self._safe_admin(
                "ping" if world is None else world.ping_op, self._s.lock_wait_after_failure_s
            )
            if ping.ok and ping.payload is not None and ping.payload.get("ok") is True:
                ping_payload = ping.payload
                if ping_payload.get("inflight_marker") or ping_payload.get("controllers_locked"):
                    heal = self._safe_admin("heal", self._s.lock_wait_lane_s)
                    if heal.ok and heal.payload is not None and heal.payload.get("ok") is True:
                        heal_payload = heal.payload.get("heal", heal.payload)
                    else:
                        error = f"heal failed: {heal.error or heal.error_code}"
                if error is None:
                    with self._cv:
                        self._suspect_flag = False
                        self._post(
                            self._stamp(),
                            "vm_healed",
                            {
                                "source": "recovery",
                                "after_action_id": after,
                                "heal": copy.deepcopy(heal_payload),
                                "ping": copy.deepcopy(ping_payload),
                                "attempt": attempt,
                            },
                        )
                        self._cv.notify_all()
                    logger.info(f"InputLane: VM clear after {after} (heal={heal_payload is not None})")
                    return
            else:
                error = f"ping failed: {ping.error or ping.error_code or 'no JSON ok'}"
            with self._cv:
                self._post(
                    self._stamp(),
                    "vm_suspect",
                    {"after_action_id": after, "attempt": attempt, "error": error},
                )
                if attempt >= self._s.recovery_attempts:
                    self._fatal = "vm_unreachable"
                    logger.error(f"InputLane: VM not clear after {attempt} locked pings: {error}")
                    self._post(
                        self._stamp(),
                        "lane_fatal",
                        {"reason": "vm_unreachable", "after_action_id": after, "error": error},
                    )
                    self._cv.notify_all()
                    return
            if self._close_evt.wait(self._s.recovery_backoff_s):
                return

    def _safe_admin(self, op: str, lock_wait_s: float) -> _Outcome:
        try:
            res = self._vm.calc_op(
                op,
                {},
                mutating=False,
                timeout_s=self._s.calc_op_timeout_s,
                lock_wait_s=lock_wait_s,
            )
            return self._from_exec(res)
        except Exception as exc:
            return _Outcome(ok=False, error=f"vm client raised: {exc!r}", effect_unknown=True)
