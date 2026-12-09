# CalcFullDuplexOrchestrator, TriggerViewBuilder, HarnessRequestExecutor with ShamGate, CalcTermination (C-1, C-17, C-19, C-20)
"""The calc loop on top of the hooked tau-Voice orchestrator (harness C-1, C-14, C-17, C-19, C-20).

``CalcFullDuplexOrchestrator`` subclasses ``FullDuplexOrchestrator`` and drives the unchanged tick
through ``FullDuplexHooks`` implemented by ``tau2.domains.calc.runtime.CalcRuntime`` (passed as
``hooks=runtime``). This module adds what the loop thread owns:

- ``run()`` (C-19, RV1 #5): ``initialize()`` (PRE-LOOP P1 to P8, ``self._stage`` names the step) runs
 inside ``try/except BaseException``; any failure calls the idempotent ``runtime.abort(stage, e)`` and
 raises ``CalcPreloopError`` (exit code 3 through BAT). In the loop, an exception from a tick ends the
 episode with ``INFRASTRUCTURE_ERROR`` and still quiesces and scores (``run()`` never raises for an
 adapter failure inside the loop, HARNESS Section 4).
- ``_initialize_full_duplex`` (C-1, RV1 #17): no unvoiced greeting, an empty first ``TriggerView``
 before the user's first chunk, then P8 (episode clock start) and the tick 0 row.
- ``_finalize`` (C-20): ``runtime.end_episode()`` in the shutdown order, then the vendor finalize with
 ``_participants_stopped`` set; the returned dict becomes ``simulation.info["calc"]``.
- ``TriggerViewBuilder`` (C-17; USER_SIM 4.1): the per-tick view from a loop-owned action table that
 is updated only from drained lane items (evidence cutoff, Section 2.3).
- ``ShamGate`` and ``HarnessRequestExecutor`` (C-17; USER_SIM 4.4).
- ``CalcTermination`` (C-19): first reason wins.

``UserFrameSelector`` and ``sanitize_for_user`` (C-14) live in ``orchestrator/calc_user_feed.py`` and
are re-exported here, where C-14 and USER_SIM Section 2 name them.
"""

from __future__ import annotations

import math
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Optional

from loguru import logger

from tau2.data_model.message import AssistantMessage, Tick
from tau2.data_model.simulation import SimulationRun, TerminationReason
from tau2.domains.calc.errors import CalcPreloopError
from tau2.domains.calc.geometry import world_flags
from tau2.orchestrator.action_executor import HoldRule
from tau2.orchestrator.calc_clock import rebase_stamp
from tau2.orchestrator.calc_types import (
    ActionState,
    Actor,
    AgentActionView,
    EndSpec,
    HarnessAck,
    HarnessRequest,
    TriggerView,
    UIAction,
    UserActionView,
)
from tau2.orchestrator.calc_user_feed import (
    SANITIZED_FIELDS,
    UserFrame,
    UserFrameSelector,
    sanitize_for_user,
)
from tau2.orchestrator.full_duplex_orchestrator import FullDuplexOrchestrator
from tau2.utils.utils import get_now
from tau2.voice.utils.transcript_utils import compute_proportional_user_transcripts

if TYPE_CHECKING:
    from tau2.domains.calc.runtime import CalcRuntime
    from tau2.orchestrator.calc_inbox import InboxItem

__all__ = [
    "CalcFullDuplexOrchestrator",
    "TriggerViewBuilder",
    "AdapterActivity",
    "ShamGate",
    "HarnessRequestExecutor",
    "CalcTermination",
    "UserFrame",
    "UserFrameSelector",
    "sanitize_for_user",
    "SANITIZED_FIELDS",
]

_EPS = 1e-9
_TERMINAL_NAMES = frozenset(
    s.value
    for s in (
        ActionState.COMPLETED,
        ActionState.FAILED,
        ActionState.CANCELLED,
        ActionState.CANCEL_LATE,
        ActionState.ORPHANED,
    )
)


def _payload(item: Any) -> Mapping[str, Any]:
    p = getattr(item, "payload", None)
    return p if isinstance(p, Mapping) else {}


# =============================================================================================
# Adapter activity (C-17): activity only, never names or arguments
# =============================================================================================


@dataclass
class AdapterActivity:
    """Loop-owned activity state from drained adapter events (C-17; USER_SIM 4.1).

 ``agent_perception_inflight``: a BLOCKING perception call has a drained ``tool_call`` and no
 drained response yet (``perception``, a final ``tool_result_sent``, a suppression, a server
 cancellation or an orphaned image closes it). ``t_last_perception_response`` is the newest
 response stamp. ``agent_turn_complete_t`` is the ``t_mono`` of the last drained ``turn_complete``
 (a Gemini ``turnComplete`` arrival stamp). Released-audio silence is measured by the user itself.
 """

    open_perception: dict[str, float] = field(default_factory=dict)
    t_last_perception_response: Optional[float] = None
    agent_turn_complete_t: Optional[float] = None
    # turnComplete with interactionStatus IN_PROGRESS (gemini-4-live): the server says the interaction is not finished,
    # the model is about to call a tool. Open until a turnComplete that is not IN_PROGRESS (IDLE, or the 3.8 plain one).
    interaction_open: bool = False

    @property
    def agent_perception_inflight(self) -> bool:
        return bool(self.open_perception)

    def _close(self, call_id: Any, t_response: Optional[float]) -> None:
        if call_id is None:
            return
        cid = str(call_id)
        was_open = self.open_perception.pop(cid, None) is not None
        if was_open and t_response is not None:
            if (
                self.t_last_perception_response is None
                or t_response > self.t_last_perception_response
            ):
                self.t_last_perception_response = float(t_response)

    def observe(self, item: "InboxItem") -> None:
        """Feed one drained inbox item (any source; non-adapter kinds are ignored)."""
        kind = item.kind
        p = _payload(item)
        if kind == "tool_call":
            if (
                p.get("class") == "perception"
                and p.get("behavior") == "BLOCKING"
                and p.get("call_id")
            ):
                self.open_perception[str(p["call_id"])] = float(item.t_mono)
        elif kind == "perception":
            t_resp = p.get("t_response_sent")
            self._close(
                p.get("call_id"),
                float(t_resp) if isinstance(t_resp, (int, float)) else None,
            )
        elif kind == "tool_result_sent":
            self._close(p.get("call_id"), float(item.t_mono))
        elif kind in ("tool_result_suppressed", "perception_image_orphaned"):
            self._close(p.get("call_id"), None)
        elif kind == "tool_call_cancellation":
            for cid in p.get("call_ids") or ():
                self._close(cid, None)
        elif kind == "turn_complete":
            if p.get("interaction_status") == "IN_PROGRESS":  # not the end of the agent's turn: it is busy
                self.interaction_open = True
            else:
                self.interaction_open = False
                self.agent_turn_complete_t = float(item.t_mono)
        elif kind == "disconnect":
            self.interaction_open = False


# =============================================================================================
# TriggerViewBuilder (C-17; USER_SIM 4.1)
# =============================================================================================


@dataclass
class _ViewRow:
    action_id: str
    actor: str
    name: str
    source: str
    state: str
    t_issued: float
    t_state: float
    t_completed: Optional[float]
    held_until: Optional[float]
    held_by_request: Optional[str]


class TriggerViewBuilder:
    """Builds the per-tick ``TriggerView`` (C-17; USER_SIM 4.1; Section 2.2 S2).

 The action part is a loop-owned table fed by ``observe(items)`` with the items drained at S1
 (Section 2.2 S1 "lane transitions -> loop-owned ActionView table"), so the view is a function of
 drained evidence only (Section 2.3): births and transitions from ``action_transition``, holds
 from ``hold_bound``, ``hold_updated`` and ``hold_capped``. ``state`` is the plain upper-case value
 (``rec.state.value``); "held" is QUEUED with ``held_by_request`` set and ``t_s < held_until``
 (RV1 #1, I-15). Agent actions are ACTION tools only (perception never enters the lane). World
 flags come from the GeometryService snapshot of the newest drained ``geometry_snapshot`` and the
 newest ring capture with ``t_resp < t0`` (C-16). Nothing in the view carries tool arguments,
 results, cell values or notification text (I-8): the calc_types dataclasses enforce the shape.

 Args:
 action_tools: names of the agent action tools (``AgentSetup.action_tools``); None keeps
 every AGENT lane record.
 clock: the episode clock, used to rebase raw record stamps (``calc_clock.rebase_stamp``).
 """

    def __init__(
        self, *, action_tools: Optional[Iterable[str]] = None, clock: Any = None
    ) -> None:
        self._action_tools = (
            frozenset(action_tools) if action_tools is not None else None
        )
        self._clock = clock
        self._rows: dict[str, _ViewRow] = {}
        self._epoch: Optional[int] = None

    def _t(self, t: Optional[float]) -> Optional[float]:
        if t is None:
            return None
        return float(rebase_stamp(self._clock, t)) if self._clock is not None else t

    def pending_action_ids(self) -> list[str]:
        """Action ids QUEUED or STARTED in the drained table (``pending_at_horizon``, C-19)."""
        return [
            r.action_id
            for r in self._rows.values()
            if r.state in (ActionState.QUEUED.value, ActionState.STARTED.value)
        ]

    @property
    def geometry_epoch(self) -> Optional[int]:
        """``view_epoch`` of the newest drained ``geometry_snapshot`` (None before the first)."""
        return self._epoch

    def observe(self, items: Iterable["InboxItem"]) -> None:
        """Apply drained items in drain order (S1)."""
        for it in items:
            p = _payload(it)
            kind = it.kind
            if it.source == "lane":
                if kind == "action_transition":
                    self._on_transition(it, p)
                elif kind == "hold_bound":
                    row = self._rows.get(str(p.get("action_id")))
                    if row is not None:
                        row.held_by_request = p.get("request_id")
                        row.held_until = self._t(p.get("provisional_until"))
                elif kind in ("hold_updated", "hold_capped"):
                    row = self._rows.get(str(p.get("action_id")))
                    if row is not None and p.get("held_until") is not None:
                        row.held_until = self._t(p.get("held_until"))
            elif kind == "geometry_snapshot":
                ep = p.get("view_epoch")
                if isinstance(ep, int) and not isinstance(ep, bool):
                    self._epoch = ep

    def _on_transition(self, it: "InboxItem", p: Mapping[str, Any]) -> None:
        rec = p.get("record")
        aid = str(p.get("action_id"))
        to = str(p.get("to"))
        row = self._rows.get(aid)
        if row is None:
            if rec is None:
                return
            actor = getattr(rec, "actor", p.get("actor"))
            row = _ViewRow(
                action_id=aid,
                actor=str(getattr(actor, "value", actor)),
                name=str(rec.name),
                source=str(rec.source),
                state=to,
                t_issued=float(self._t(rec.t_issued)),
                t_state=float(it.t_mono),
                t_completed=None,
                held_until=None,
                held_by_request=None,
            )
            self._rows[aid] = row
        elif row.state != to:
            row.state = to
            row.t_state = float(it.t_mono)
        if rec is not None:
            row.t_completed = self._t(getattr(rec, "t_completed", None))
            if getattr(rec, "held_by_request", None) is not None:
                row.held_by_request = rec.held_by_request
                row.held_until = self._t(rec.held_until)

    def build(
        self,
        tick: int,
        t0: float,
        lane: Any,
        geometry: Any,
        ring: Any,
        acks: Sequence[HarnessAck],
        adapter_activity: AdapterActivity,
    ) -> TriggerView:
        """The ``TriggerView`` of tick ``tick`` at ``t0`` (S2). ``lane`` is kept for the C-17
 signature; the action table is the drained one, never a live lane read."""
        agent: list[AgentActionView] = []
        user: list[UserActionView] = []
        for r in self._rows.values():
            if r.actor == Actor.AGENT.value:
                if self._action_tools is not None and r.name not in self._action_tools:
                    continue
                agent.append(
                    AgentActionView(
                        r.action_id,
                        r.name,
                        r.state,
                        r.t_issued,
                        r.t_state,
                        r.t_completed,
                        r.held_until,
                        r.held_by_request,
                    )
                )
            elif r.actor == Actor.USER.value:
                kind = "move" if r.name == "pointer_move" else r.name
                beat_id = (
                    r.source[len("beat:") :] if r.source.startswith("beat:") else None
                )
                user.append(
                    UserActionView(r.action_id, kind, beat_id, r.state, r.t_state)
                )
        snap = None
        if self._epoch is not None and geometry is not None:
            by_epoch = getattr(geometry, "by_epoch", None)
            if by_epoch is not None:
                snap = by_epoch(self._epoch)
            if snap is None:
                cur = geometry.current()
                if cur is not None and getattr(cur, "view_epoch", None) == self._epoch:
                    snap = cur
        frame = ring.newest_before(t0) if ring is not None else None
        return TriggerView(
            t_s=float(t0),
            tick=int(tick),
            agent_actions=tuple(agent),
            user_actions=tuple(user),
            harness_acks=tuple(acks),
            agent_perception_inflight=adapter_activity.agent_perception_inflight,
            t_last_perception_response=adapter_activity.t_last_perception_response,
            agent_turn_complete_t=adapter_activity.agent_turn_complete_t,
            agent_interaction_open=adapter_activity.interaction_open,
            world=world_flags(snap, frame),
        )


# =============================================================================================
# ShamGate (C-17, R-1)
# =============================================================================================


class ShamGate:
    """Decides shams from the ``sham`` setting and the seed, never from the request alone (C-17).

 | condition | notify | user move | user scroll |
 | seed without the notification | sham, reason ``seed`` | executed | executed |
 | setting ``sham`` on | sham, reason ``sham`` | dropped, ``sham_pointer`` | executed |
 | otherwise | executed | executed | executed |

 When both apply the notification reason is ``seed``: that seed has no notification in any call.

 Args:
 sham: the call's ``sham`` setting.
 seed_notification: the seed table's ``notification`` of the seed.
 logger: the episode ``RunLogger`` (``sham_pointer`` events).
 """

    def __init__(self, sham: bool, seed_notification: bool, logger: Any) -> None:
        if not isinstance(sham, bool):
            raise TypeError(f"ShamGate needs the sham setting (a bool), got {sham!r}")
        self.sham = sham
        self.seed_notification = bool(seed_notification)
        self._logger = logger
        self.sham_pointer = sham
        self.intercepts = 0  # sham_gate_intercepts: user moves dropped here (expected 0, USER_SIM 4.3)

    def notify_is_sham(
        self, req: HarnessRequest
    ) -> tuple[bool, Optional[Literal["sham", "seed"]]]:
        if not self.seed_notification:
            return True, "seed"
        if self.sham:
            return True, "sham"
        return False, None

    def filter_ui_actions(
        self, actions: Sequence[UIAction], t0: float, *, tick: int = -1
    ) -> list[UIAction]:
        """Drop user moves with the sham setting (logged ``sham_pointer``); everything else passes."""
        kept: list[UIAction] = []
        for a in actions:
            if self.sham_pointer and a.kind == "move":
                self.intercepts += 1
                self._logger.emit(
                    "sham_pointer",
                    tick,
                    t0,
                    action_id=a.action_id,
                    beat_id=a.beat_id,
                    region=a.region,
                    would_be_xy_px=list(a.xy_px) if a.xy_px is not None else None,
                    move_s=a.move_s,
                    t=t0,
                )
                continue
            kept.append(a)
        return kept


# =============================================================================================
# CalcTermination (C-19)
# =============================================================================================

EndReason = Literal[
    "user_stop", "horizon_wall", "horizon_ticks", "tool_call_cap", "tool_cap", "budget_halt", "fatal", "wall_timeout"
]


class CalcTermination:
    """Calc termination, first reason wins (C-19).

 Checked at S8 in this order: (1) user end: ``stop_seen_t`` set and, if an ``end`` request was
 applied with ``after_drain``, ``t0 >= stop_seen_t + close_tail_s`` (an ``end`` without
 ``after_drain`` ends at its apply time plus ``close_tail_s``): ``USER_STOP``; (2) horizon:
 ``t0 >= run.horizon_s`` (``horizon_wall``) or ``tick >= ceil(horizon_s / tick_s) +
 run.max_ticks_margin`` (``horizon_ticks``): ``MAX_STEPS``, quiesced and scored (I-12); (3) budget
 halt or fatal infrastructure: ``INFRASTRUCTURE_ERROR``. The wall ``timeout`` backstop is the vendor
 ``_check_timeout`` (``TIMEOUT``, recorded here as ``wall_timeout`` by ``note_external``).
 The agent never stops the episode (``stop_function_name=None``).
 """

    def __init__(
        self, *, horizon_s: float, tick_s: float, max_ticks_margin: int
    ) -> None:
        if not (tick_s > 0 and horizon_s > 0):
            raise ValueError("horizon_s and tick_s must be positive")
        self.horizon_s = float(horizon_s)
        self.tick_s = float(tick_s)
        self.max_ticks = int(math.ceil(self.horizon_s / self.tick_s - _EPS)) + int(
            max_ticks_margin
        )
        self.stop_seen_t: Optional[float] = None
        self.stop_seen_tick: Optional[int] = None
        self.end_pending: Optional[EndSpec] = None
        self.end_applied_t: Optional[float] = None
        self.reason: Optional[TerminationReason] = None
        self.end_reason: Optional[str] = None
        self.t_decided: Optional[float] = None
        self.tick_decided: Optional[int] = None
        self._budget_halt: Optional[dict[str, Any]] = None
        self._tool_call_cap: Optional[dict[str, Any]] = None  # run.max_agent_tool_calls reached
        self._tool_cap: Optional[dict[str, Any]] = None  # tau2.worlds.tool_caps overall cap
        self._fatal: Optional[str] = None

    # ---------------------------------------------------------------- inputs
    def note_stop(self, t0: float, tick: int) -> bool:
        """The user's drain-then-stop chunk was seen (S4). Returns True the first time."""
        if self.stop_seen_t is not None:
            return False
        self.stop_seen_t = float(t0)
        self.stop_seen_tick = int(tick)
        return True

    def set_end(self, spec: EndSpec, t0: float) -> bool:
        """An ``end`` request was applied (C-17). The first one is kept; returns False after that."""
        if self.end_pending is not None:
            return False
        self.end_pending = spec
        self.end_applied_t = float(t0)
        return True

    def note_tool_call_cap(self, info: Optional[Mapping[str, Any]] = None) -> None:
        """the agent reached ``run.max_agent_tool_calls``; the call ends as at the
 horizon (``MAX_STEPS``, ``tool_call_cap``), quiesced and scored, an agent failure rather than a harness one."""
        if self._tool_call_cap is None:
            self._tool_call_cap = dict(info or {})

    def note_tool_cap(self, info: Optional[Mapping[str, Any]] = None) -> None:
        """the agent reached the overall tool-call cap (``tau2.worlds.tool_caps``); the
 call ends as at the time cap (``MAX_STEPS``, end reason ``tool_cap``), quiesced and scored as it stands."""
        if self._tool_cap is None:
            self._tool_cap = dict(info or {})

    def note_budget_halt(self, info: Optional[Mapping[str, Any]] = None) -> None:
        if self._budget_halt is None:
            self._budget_halt = dict(info or {})

    def note_fatal(self, detail: str) -> None:
        if self._fatal is None:
            self._fatal = str(detail)

    @property
    def fatal(self) -> Optional[str]:
        return self._fatal

    def note_external(
        self, reason: TerminationReason, t0: Optional[float], tick: Optional[int]
    ) -> None:
        """A reason decided outside ``check`` (vendor backstops, a failed tick); first one wins."""
        if self.reason is not None:
            return
        self.reason = TerminationReason(reason)
        self.end_reason = {
            TerminationReason.TIMEOUT: "wall_timeout",
            TerminationReason.MAX_STEPS: "horizon_ticks",
            TerminationReason.INFRASTRUCTURE_ERROR: "fatal",
            TerminationReason.USER_STOP: "user_stop",
        }.get(self.reason, self.reason.value)
        self.t_decided = t0
        self.tick_decided = tick

    # ---------------------------------------------------------------- S8
    def _decide(
        self, reason: TerminationReason, end_reason: str, t0: float, tick: int
    ) -> TerminationReason:
        self.reason = reason
        self.end_reason = end_reason
        self.t_decided = float(t0)
        self.tick_decided = int(tick)
        return reason

    def check(self, t0: float, *, tick: int) -> Optional[TerminationReason]:
        if self.reason is not None:
            return self.reason
        end = self.end_pending
        if end is not None and not end.after_drain:
            if t0 >= (self.end_applied_t or 0.0) + end.close_tail_s - _EPS:
                return self._decide(TerminationReason.USER_STOP, "user_stop", t0, tick)
        elif self.stop_seen_t is not None:
            tail = end.close_tail_s if end is not None else 0.0
            if t0 >= self.stop_seen_t + tail - _EPS:
                return self._decide(TerminationReason.USER_STOP, "user_stop", t0, tick)
        if t0 >= self.horizon_s - _EPS:
            return self._decide(TerminationReason.MAX_STEPS, "horizon_wall", t0, tick)
        if tick >= self.max_ticks:
            return self._decide(TerminationReason.MAX_STEPS, "horizon_ticks", t0, tick)
        if self._tool_call_cap is not None:
            return self._decide(TerminationReason.MAX_STEPS, "tool_call_cap", t0, tick)
        if self._tool_cap is not None:
            return self._decide(TerminationReason.MAX_STEPS, "tool_cap", t0, tick)
        if self._budget_halt is not None:
            return self._decide(
                TerminationReason.INFRASTRUCTURE_ERROR, "budget_halt", t0, tick
            )
        if self._fatal is not None:
            return self._decide(
                TerminationReason.INFRASTRUCTURE_ERROR, "fatal", t0, tick
            )
        return None

    def snapshot(self) -> dict[str, Any]:
        return {
            "reason": self.reason.value if self.reason is not None else None,
            "end_reason": self.end_reason,
            "t_decided": self.t_decided,
            "tick_decided": self.tick_decided,
            "stop_seen_t": self.stop_seen_t,
            "stop_seen_tick": self.stop_seen_tick,
            "end_pending": asdict(self.end_pending) if self.end_pending else None,
            "end_applied_t": self.end_applied_t,
            "max_ticks": self.max_ticks,
            "budget_halt": self._budget_halt,
            "tool_cap": self._tool_cap,
            "fatal": self._fatal,
        }


# =============================================================================================
# HarnessRequestExecutor (C-17; USER_SIM 3.4, 4.4)
# =============================================================================================


@dataclass
class _PendingUpdate:
    request_id: str  # the hold_update request
    hold_request_id: str
    action_id: str
    cue_last_tick: int
    t_applied: float


class HarnessRequestExecutor:
    """Validates and executes ``HarnessRequest``s at S4 and returns ``HarnessAck``s (C-17).

 | kind | action | ack |
 | ``hold_start`` | ``lane.arm_hold(HoldRule.from_request(req))``; ``disarm`` disarms the armed hold of the beat | ``applied`` on arm; ``consumed{action_id, held_until}`` per drained ``hold_bound``; ``expired`` when a disarm finds the hold unconsumed |
 | ``hold_update`` | ``cue_last_tick``: ``lane.mark_update_pending``, then at S7 of the tick whose ``user_16k`` row ``cue_last_tick + participant_lag_ticks`` exists ``lane.update_hold(played_end=row.t_end)``; ``release_now``: ``lane.update_hold(release_now=True)`` at once | ``updated{held_until}``; ``capped`` when the cap ended the hold first; ``rejected`` for an unknown hold or binding |
 | ``notify`` | not sham: ``apparatus.notify(notify_id, t0)``; sham: ``notify_sham`` only | ``applied`` at show COMPLETED (``rejected`` on a failed show), or at once with ``detail: "sham"`` |
 | ``freeze`` | ``lane.freeze({AGENT}, reason)`` | ``applied`` |
 | ``end`` | ``termination.set_end(spec, t0)`` | ``applied`` |
 | ``dwell`` | ``sender.set_dense_window(t0, until_t, "dwell:<beat_id>")`` | ``applied`` |
 | ``switch_window`` (ComputerUseWorld, no plot beat) | ``apparatus.activate_window(name, strict, repark_pointer)`` | ``applied`` at COMPLETED, else ``rejected`` |

 Validation (C-17): a non-request object, a duplicate request id, ``t_requested`` after ``t0``,
 hold action names outside the call's action tools, or (with the apparatus plot) a beat without
 that harness spec or a different notify id or hold action set: ``rejected`` and
 ``degraded_reasons += ["harness_request"]``. Acks are queued for the next view (``take_acks``).
 """

    def __init__(
        self,
        lane: Any,
        apparatus: Any,
        sender: Any,
        termination: CalcTermination,
        sham: ShamGate,
        audio_index: Any,
        logger: Any,
        *,
        plot: Any = None,
        participant_lag_ticks: int = 1,
        action_tools: Optional[Iterable[str]] = None,
        validity: Any = None,
        anchors: Any = None,
        tick_s: Optional[float] = None,
    ) -> None:
        self._lane = lane
        self._apparatus = apparatus
        self._sender = sender
        self._termination = termination
        self._sham = sham
        self._audio = audio_index
        self._logger = logger
        self._plot = plot
        self._lag = int(participant_lag_ticks)
        self._action_tools = (
            frozenset(action_tools) if action_tools is not None else None
        )
        self._validity = validity
        self._anchors = anchors
        self._tick_s = tick_s
        self._acks: list[HarnessAck] = []
        self._tick_acks: list[dict[str, Any]] = []
        self._tick_requests: list[dict[str, Any]] = []
        self._seen: set[str] = set()
        self._holds: dict[str, HarnessRequest] = {}  # armed hold_start requests by id
        self._disarms: dict[str, str] = {}  # armed hold request id -> disarm request id
        self._pending: list[_PendingUpdate] = []
        self._notify_by_action: dict[str, tuple[str, str]] = {}
        self._switch_by_action: dict[str, str] = {}  # ComputerUseWorld: activate_window -> request id
        self._acked: set[tuple[str, str, Optional[str]]] = set()
        self._tick: int = 0
        self._t0: float = 0.0
        self.degraded_reasons: list[str] = []
        self.n_rejected = 0

    # ---------------------------------------------------------------- helpers
    def _emit(self, kind: str, t: float, /, **payload: Any) -> None:
        self._logger.emit(kind, self._tick, t, **payload)

    def _degrade(self, detail: str) -> None:
        if "harness_request" not in self.degraded_reasons:
            self.degraded_reasons.append("harness_request")
        if self._validity is not None:
            self._validity.add("harness_request", detail)

    def _ack(
        self,
        request_id: str,
        status: str,
        t: float,
        *,
        action_id: Optional[str] = None,
        held_until: Optional[float] = None,
        detail: Optional[str] = None,
        dedupe: bool = True,
    ) -> None:
        key = (request_id, status, action_id)
        if dedupe and key in self._acked:
            return
        self._acked.add(key)
        ack = HarnessAck(
            request_id=request_id,
            status=status,  # type: ignore[arg-type]
            t=float(t),
            action_id=action_id,
            held_until=held_until,
            detail=detail,
        )
        self._acks.append(ack)
        self._tick_acks.append(asdict(ack))

    def _reject(self, req: Any, t0: float, detail: str) -> None:
        self.n_rejected += 1
        rid = getattr(req, "request_id", None)
        logger.warning(f"calc harness request {rid!r} rejected: {detail}")
        self._degrade(f"{rid}: {detail}")
        if isinstance(rid, str) and rid:
            self._ack(rid, "rejected", t0, detail=detail, dedupe=False)
        self._tick_requests.append(
            {
                "request_id": rid,
                "kind": getattr(req, "kind", None),
                "beat_id": getattr(req, "beat_id", None),
                "result": "rejected",
                "detail": detail,
            }
        )

    def _validate(self, req: HarnessRequest, t0: float) -> Optional[str]:
        if req.request_id in self._seen:
            return "duplicate request_id"
        if req.t_requested > t0 + _EPS:
            return (
                f"t_requested {req.t_requested} is after the applying tick start {t0}"
            )
        if req.kind == "hold_start" and self._action_tools is not None:
            extra = set(req.hold_start.action_names) - self._action_tools
            if extra:
                return (
                    f"hold action names outside the call's action tools: {sorted(extra)}"
                )
        if req.kind == "switch_window":
            # ComputerUseWorld: the user's own window switch is not a plot beat
            if not callable(getattr(self._apparatus, "activate_window", None)):
                return "the apparatus cannot activate a window"
            return None
        if req.kind == "notify" and self._is_distractor(req.notify.notify_id):
            # ComputerUseWorld distractor: the user's unrelated reminder is not a plot beat
            return None
        if self._plot is None:
            return None
        try:
            beat = self._plot.beat(req.beat_id)
        except (KeyError, ValueError, LookupError):
            return f"unknown beat {req.beat_id!r}"
        h = beat.harness
        if req.kind in ("hold_start", "hold_update"):
            if h.hold_start is None:
                return f"beat {req.beat_id} has no hold in the plot"
            if req.kind == "hold_start" and set(req.hold_start.action_names) != set(
                h.hold_start.spec.action_names
            ):
                return "hold action names differ from the plot"
        elif req.kind == "notify":
            if h.notify_id is None or h.notify_id != req.notify.notify_id:
                return f"notify id {req.notify.notify_id!r} is not the plot's"
        elif req.kind == "dwell":
            if h.dwell is None:
                return f"beat {req.beat_id} has no dwell in the plot"
        elif req.kind == "freeze":
            if h.freeze is None:
                return f"beat {req.beat_id} has no freeze in the plot"
        elif req.kind == "end":
            if h.end is None:
                return f"beat {req.beat_id} has no end in the plot"
        return None

    # ---------------------------------------------------------------- S4
    def apply(
        self, requests: Sequence[Any], t0: float, *, tick: Optional[int] = None
    ) -> None:
        """Validate and execute requests in order (S4, before the agent turn of the same tick)."""
        self._t0 = float(t0)
        if tick is not None:
            self._tick = int(tick)
        for req in requests:
            if not isinstance(req, HarnessRequest):
                self._reject(req, t0, f"not a HarnessRequest: {type(req).__name__}")
                continue
            why = self._validate(req, t0)
            if why is not None:
                self._reject(req, t0, why)
                continue
            self._seen.add(req.request_id)
            try:
                result = getattr(self, f"_apply_{req.kind}")(req, t0)
            except Exception as e:  # noqa: BLE001 - a failed request is an ack, never a crash
                self._reject(req, t0, f"{type(e).__name__}: {e}")
                continue
            self._tick_requests.append(
                {
                    "request_id": req.request_id,
                    "kind": req.kind,
                    "beat_id": req.beat_id,
                    "result": result,
                }
            )

    def _apply_hold_start(self, req: HarnessRequest, t0: float) -> str:
        spec = req.hold_start
        if spec.disarm:
            armed = [
                rid
                for rid, r in self._holds.items()
                if r.beat_id == req.beat_id and rid not in self._disarms
            ]
            if not armed:
                raise ValueError(f"no armed hold of beat {req.beat_id} to disarm")
            for rid in armed:
                self._disarms[rid] = req.request_id
                self._lane.disarm_hold(rid)
            return "disarmed"
        self._lane.arm_hold(HoldRule.from_request(req))
        self._holds[req.request_id] = req
        self._ack(req.request_id, "applied", t0)
        return "armed"

    def _apply_hold_update(self, req: HarnessRequest, t0: float) -> str:
        spec = req.hold_update
        if spec.hold_request_id not in self._holds:
            raise ValueError(f"unknown hold request {spec.hold_request_id!r}")
        if self._holds[spec.hold_request_id].beat_id != req.beat_id:
            raise ValueError(
                f"hold {spec.hold_request_id!r} belongs to beat "
                f"{self._holds[spec.hold_request_id].beat_id}, not {req.beat_id}"
            )
        if self._lane.binding(spec.hold_request_id, spec.action_id) is None:
            raise ValueError(
                f"unknown binding {spec.hold_request_id!r} / {spec.action_id!r}"
            )
        if spec.release_now:
            held = self._lane.update_hold(
                spec.hold_request_id,
                spec.action_id,
                played_end=None,
                release_now=True,
                t_mono=t0,
            )
            self._ack_update(
                req.request_id, spec.hold_request_id, spec.action_id, held, t0
            )
            return "released"
        self._lane.mark_update_pending(
            spec.hold_request_id,
            spec.action_id,
            cue_last_tick=int(spec.cue_last_tick),
            t_mono=t0,
        )
        self._pending.append(
            _PendingUpdate(
                req.request_id,
                spec.hold_request_id,
                spec.action_id,
                int(spec.cue_last_tick),
                t0,
            )
        )
        return "pending"

    def _ack_update(
        self,
        request_id: str,
        hold_request_id: str,
        action_id: str,
        held: float,
        t: float,
        detail: Optional[str] = None,
    ) -> None:
        b = self._lane.binding(hold_request_id, action_id)
        rec = self._lane.record(action_id)
        if b is not None and b.state == "capped":
            self._ack(
                request_id,
                "capped",
                t,
                action_id=action_id,
                held_until=held,
                detail="the max_hold_s cap ended the hold before the update",
            )
            return
        if rec is not None and rec.state is not ActionState.QUEUED:
            detail = f"action already {rec.state.value} when the update arrived; nothing to hold"
        self._ack(
            request_id,
            "updated",
            t,
            action_id=action_id,
            held_until=held,
            detail=detail,
        )

    def _is_distractor(self, notify_id: Optional[str]) -> bool:
        """ComputerUseWorld distractor: the apparatus was built with this second notification id. A scenario
 task's world pop-up (desktop.scenario_tasks.popups, slice 7) is not a plot beat either: the apparatus
 shows it from its own delivery plan, so the plot's notify id and its B3 anchor do not apply."""
        did = getattr(self._apparatus, "distractor_id", None)
        if did is not None and notify_id == did:
            return True
        ids = getattr(self._apparatus, "world_popup_ids", None)
        return notify_id is not None and isinstance(ids, (list, tuple, set, frozenset)) and notify_id in ids

    def _apply_notify(self, req: HarnessRequest, t0: float) -> str:
        spec = req.notify
        sham, reason = self._sham.notify_is_sham(req)
        if spec.sham != sham:
            self._emit(
                "sham_mismatch",
                t0,
                request_id=req.request_id,
                notify_id=spec.notify_id,
                requested_sham=spec.sham,
                decided_sham=sham,
                reason=reason,
            )
            self._degrade(
                f"{req.request_id}: NotifySpec.sham={spec.sham} but the gate decided {sham}"
            )
        if sham:
            self._emit(
                "notify_sham",
                t0,
                notify_id=spec.notify_id,
                would_be_t=t0,
                reason=reason,
            )
            self._ack(req.request_id, "applied", t0, detail="sham")
            if self._anchors is not None and not self._is_distractor(spec.notify_id):  # B3 only
                self._emit_anchors(
                    self._anchors.set_notify(spec.notify_id, t0, sham=True), t0
                )
            return "sham"
        rec = self._apparatus.notify(spec.notify_id, t0)
        self._notify_by_action[rec.action_id] = (req.request_id, spec.notify_id)
        state = getattr(rec.state, "value", rec.state)
        if state in _TERMINAL_NAMES:
            self._notify_terminal(rec.action_id, state, rec.t_completed, t0)
        return "submitted"

    def _apply_switch_window(self, req: HarnessRequest, t0: float) -> str:
        """ComputerUseWorld: an APPARATUS ``activate_window`` record; acked at its terminal state."""
        spec = req.switch_window
        rec = self._apparatus.activate_window(
            spec.window_name,
            spec.strict,
            repark_pointer=spec.repark_pointer,
            source=f"apparatus:switch_window:{req.request_id}",
        )
        self._switch_by_action[rec.action_id] = req.request_id
        state = getattr(rec.state, "value", rec.state)
        if state in _TERMINAL_NAMES:
            self._switch_terminal(rec.action_id, state, t0)
        return "submitted"

    def _switch_terminal(self, action_id: str, state: str, t: float) -> None:
        request_id = self._switch_by_action.pop(action_id, None)
        if request_id is None:
            return
        if state == ActionState.COMPLETED.value:
            self._ack(request_id, "applied", t, action_id=action_id)
        else:
            self._ack(request_id, "rejected", t, action_id=action_id, detail=f"activate_window ended {state}")
            self._degrade(f"{request_id}: activate_window ended {state}")

    def _apply_freeze(self, req: HarnessRequest, t0: float) -> str:
        spec = req.freeze
        self._lane.freeze({Actor(a) for a in spec.actors}, spec.reason)
        self._ack(req.request_id, "applied", t0)
        return "frozen"

    def _apply_end(self, req: HarnessRequest, t0: float) -> str:
        first = self._termination.set_end(req.end, t0)
        self._ack(
            req.request_id,
            "applied",
            t0,
            detail=None
            if first
            else "an end request was already applied; the first one holds",
        )
        return "end_pending"

    def _apply_dwell(self, req: HarnessRequest, t0: float) -> str:
        spec = req.dwell
        if self._sender is None:
            self._ack(
                req.request_id, "applied", t0, detail="no frames in this call: no dense window"
            )
            return "frameless"
        self._sender.set_dense_window(t0, spec.until_t, f"dwell:{req.beat_id}")
        self._ack(req.request_id, "applied", t0)
        return "dense_window"

    # ---------------------------------------------------------------- S1 (drained lane items)
    def _emit_anchors(
        self, out: Iterable[tuple[str, dict[str, Any]]], t: float
    ) -> None:
        for kind, body in out:
            self._emit(kind, float(body.get("t_sent", t)), **body)

    def _notify_terminal(
        self, action_id: str, state: str, t_completed: Optional[float], t: float
    ) -> None:
        entry = self._notify_by_action.pop(action_id, None)
        if entry is None:
            return
        request_id, notify_id = entry
        if state == ActionState.COMPLETED.value:
            self._ack(request_id, "applied", t, action_id=action_id)
            if self._anchors is not None and not self._is_distractor(notify_id):  # B3 only
                tc = t_completed if t_completed is not None else t
                self._emit_anchors(self._anchors.set_notify(notify_id, tc), t)
        else:
            self._ack(
                request_id,
                "rejected",
                t,
                action_id=action_id,
                detail=f"notification show ended {state}",
            )
            self._degrade(f"{request_id}: notification show ended {state}")

    def observe(self, items: Iterable["InboxItem"], *, tick: int) -> None:
        """Acks from drained lane events (S1): ``consumed``, ``capped``, ``expired``, notify shows."""
        self._tick = int(tick)
        for it in items:
            if it.source != "lane":
                continue
            p = _payload(it)
            kind = it.kind
            t = float(it.t_mono)
            if kind == "hold_bound":
                rid = p.get("request_id")
                if rid in self._holds:
                    self._ack(
                        rid,
                        "consumed",
                        t,
                        action_id=p.get("action_id"),
                        held_until=p.get("provisional_until"),
                    )
            elif kind == "hold_capped":
                rid = p.get("request_id")
                aid = p.get("action_id")
                if rid in self._holds:
                    self._ack(
                        rid, "capped", t, action_id=aid, held_until=p.get("held_until")
                    )
                for pu in [
                    u
                    for u in self._pending
                    if u.hold_request_id == rid and u.action_id == aid
                ]:
                    self._pending.remove(pu)
                    self._ack(
                        pu.request_id,
                        "capped",
                        t,
                        action_id=aid,
                        held_until=p.get("held_until"),
                        detail="the max_hold_s cap ended the hold before the line's audio row",
                    )
            elif kind == "hold_expired":
                rid = p.get("request_id")
                disarm_id = self._disarms.get(rid)
                if disarm_id is not None:
                    if p.get("unconsumed"):
                        self._ack(disarm_id, "expired", t)
                    else:
                        self._ack(
                            disarm_id,
                            "applied",
                            t,
                            action_id=p.get("live_action_id"),
                            detail="hold already consumed; the bound action keeps its hold",
                        )
            elif kind == "action_transition" and p.get("first_terminal"):
                aid = p.get("action_id")
                if aid in self._notify_by_action:
                    rec = p.get("record")
                    self._notify_terminal(
                        aid, str(p.get("to")), getattr(rec, "t_completed", None), t
                    )
                elif aid in self._switch_by_action:  # ComputerUseWorld
                    self._switch_terminal(aid, str(p.get("to")), t)

    # ---------------------------------------------------------------- S7
    def resolve_pending(self, tick: int, *, t0: Optional[float] = None) -> None:
        """Resolve hold updates whose ``user_16k`` audio row now exists (S7, C-7, C-28)."""
        self._tick = int(tick)
        t_now = float(t0) if t0 is not None else self._t0
        for pu in list(self._pending):
            row = self._audio.row(pu.cue_last_tick + self._lag, "user_16k")
            if row is None:
                continue
            self._pending.remove(pu)
            played_end = row.get("t_end")
            detail = None
            if played_end is None:
                # the tick had no audio_in stamps (C-28 user_untimed): the window end errs long
                played_end = float(row["t_mono_start"]) + (self._tick_s or 0.0)
                detail = (
                    "played_end from the tick window: the tick had no audio_in stamps"
                )
            try:
                held = self._lane.update_hold(
                    pu.hold_request_id,
                    pu.action_id,
                    played_end=float(played_end),
                    release_now=False,
                    t_mono=t_now,
                    cue_last_tick=pu.cue_last_tick,
                )
            except Exception as e:  # noqa: BLE001
                self._ack(
                    pu.request_id,
                    "rejected",
                    t_now,
                    action_id=pu.action_id,
                    detail=f"{type(e).__name__}: {e}",
                    dedupe=False,
                )
                self._degrade(f"{pu.request_id}: {e}")
                continue
            self._ack_update(
                pu.request_id, pu.hold_request_id, pu.action_id, held, t_now, detail
            )

    @property
    def pending_updates(self) -> list[dict[str, Any]]:
        return [asdict(p) for p in self._pending]

    # ---------------------------------------------------------------- next view, row
    def take_acks(self) -> list[HarnessAck]:
        """Acks produced since the last call (S1 of the next tick feeds them to the view)."""
        out, self._acks = self._acks, []
        return out

    def take_row(self) -> dict[str, list[dict[str, Any]]]:
        """``requests`` and ``acks`` produced since the last call, for the tick row."""
        out = {"requests": self._tick_requests, "acks": self._tick_acks}
        self._tick_requests, self._tick_acks = [], []
        return out


# =============================================================================================
# CalcFullDuplexOrchestrator (C-1, C-19, C-20)
# =============================================================================================


class CalcFullDuplexOrchestrator(FullDuplexOrchestrator):
    """The calc orchestrator: the hooked tau-Voice tick plus the calc lifecycle (Section 2.1).

 Construct with the vendor arguments and ``hooks=runtime`` (a ``CalcRuntime``); the runtime is also
 ``self.runtime``. ``runtime.attach(self)`` runs at construction (B12): it checks the participants'
 audio formats and fails closed with ``CalcPreloopError("B12")``.
 """

    def __init__(self, *args: Any, hooks: "CalcRuntime", **kwargs: Any) -> None:
        if hooks is None:
            raise TypeError("CalcFullDuplexOrchestrator needs hooks=<CalcRuntime>")
        for name in ("abort", "end_episode", "attach", "preloop", "tick0"):
            if not callable(getattr(hooks, name, None)):
                raise TypeError(
                    f"CalcFullDuplexOrchestrator hooks must be a CalcRuntime (missing {name})"
                )
        super().__init__(*args, hooks=hooks, **kwargs)
        self.runtime: "CalcRuntime" = hooks
        self._stage: str = "P1"
        self.runtime.attach(self)

    # ---------------------------------------------------------------- run (C-19)
    def run(self) -> SimulationRun:
        """C-19: initialize() inside try/except BaseException; abort(stage) then CalcPreloopError."""
        self._run_start_time = get_now()
        self._run_start_perf = time.perf_counter()
        try:
            self.initialize()
        except BaseException as e:
            report = self.runtime.abort(self._stage, e)
            raise CalcPreloopError(
                stage=self._stage,
                status=report.status,
                detail=f"{type(e).__name__}: {e}",
            ) from e
        finalized = False
        try:
            while not self.done:
                self.step()
                self._check_termination()
            result = self._finalize()
            finalized = True
            # vendor FullDuplexOrchestrator.run post-processing, kept for parity
            compute_proportional_user_transcripts(self.ticks)
            return result
        finally:
            if not finalized:
                self._cleanup()

    def initialize(self) -> None:
        """PRE-LOOP P1 to P8 (Section 2.1); ``self._stage`` names the step that is running."""
        rt = self.runtime
        initial_state = self.task.initial_state
        if (
            initial_state is not None
            and initial_state.message_history is not None
            and len(initial_state.message_history) > 0
        ):
            raise ValueError(
                "Full duplex mode does not yet support message history initialization"
            )
        self._stage = "P1"
        rt.preloop("P1")
        self._stage = "P2"
        actions = rt.preloop("P2")
        # the osworld_setup init action was intercepted by the reset (C-23); the rest goes to tau2
        self._initialize_environment(
            initialization_data=(
                initial_state.initialization_data if initial_state is not None else None
            ),
            initialization_actions=actions or None,
            message_history=[],
        )
        if self.seed is not None:
            self.agent.set_seed(self.seed)
            self.user.set_seed(self.seed)
        self._stage = "P3"
        rt.preloop("P3")
        self._stage = "P4"
        rt.preloop("P4")
        self._stage = "P5"
        rt.preloop("P5")
        self._initialize_full_duplex()
        self.environment.sync_tools()

    def _initialize_full_duplex(self) -> None:
        """P6 (agent connect, RTT gate), P7 (user state, empty view), P8 (clock), tick 0 (C-1)."""
        rt = self.runtime
        self._stage = "P6"
        rt.preloop("P6")  # setup_go gate before any socket opens
        # no unvoiced greeting enters history or reaches the user at tick 1 (C-1, RV1 #17)
        first_agent_message = AssistantMessage(
            role="assistant",
            content=None,
            timestamp=get_now(),
            chunk_id=0,
            is_final_chunk=True,
            contains_speech=False,
        )
        self.agent_state = self.agent.get_init_state(
            message_history=[first_agent_message]
        )
        rt.preloop("P6_rtt")
        self._stage = "P7"
        self.user_state = self.user.get_init_state()
        rt.preloop("P7")  # observe_harness(TriggerView.empty(t_s=0.0, tick=0), ())
        self.current_agent_chunk = first_agent_message
        self._stage = "P8"
        rt.preloop("P8")
        dummy_agent_message = AssistantMessage(
            role="assistant",
            content=None,
            timestamp=get_now(),
            chunk_id=0,
            is_final_chunk=True,
            contains_speech=False,
        )
        init_start_time = time.perf_counter()
        self.current_user_chunk, self.user_state = self.user.get_next_chunk(
            self.user_state, participant_chunk=dummy_agent_message
        )
        if self.user.is_stop(self.current_user_chunk):
            self._record_stop_seen(is_agent=False)
        first_tick = Tick(
            tick_id=0,
            timestamp=get_now(),
            agent_chunk=deepcopy(self.current_agent_chunk),
            user_chunk=deepcopy(self.current_user_chunk),
            tick_duration_seconds=self.tick_duration_seconds,
        )
        first_tick.wall_clock_duration_seconds = time.perf_counter() - init_start_time
        self.ticks = [first_tick]
        rt.tick0(self, first_tick)

    # ---------------------------------------------------------------- loop
    def step(self) -> None:
        """One hooked tick; an exception inside it ends the episode as INFRASTRUCTURE_ERROR (C-19)."""
        try:
            super().step()
        except Exception as e:  # noqa: BLE001 - quiesce and score still run (C-19 item 3)
            if self.done:
                raise
            self.runtime.on_loop_failure(e, tick=len(self.ticks))
            self.done = True
            self.termination_reason = TerminationReason.INFRASTRUCTURE_ERROR

    def _check_termination(self) -> None:
        super()._check_termination()
        if self.done and self.termination_reason is not None:
            self.runtime.note_termination(self.termination_reason)

    # ---------------------------------------------------------------- end (C-20)
    def _finalize(self) -> SimulationRun:
        calc_info = self.runtime.end_episode()
        self._participants_stopped = True
        result = super()._finalize()
        info = dict(result.info or {})
        info["calc"] = calc_info
        result.info = info
        return result

    def _cleanup(self) -> None:
        """Loop exit by an exception: ``runtime.abort("loop", error)``, then the vendor cleanup for
 whatever the runtime could not stop. Called from ``run()``'s ``finally`` while the exception
 propagates, so ``sys.exc_info()`` names it for ``run_meta.json``."""
        try:
            self.runtime.abort("loop", sys.exc_info()[1])
        except Exception as e:  # noqa: BLE001 - abort never raises; belt and braces
            logger.error(f"calc runtime.abort('loop') raised: {e!r}")
        if not self._participants_stopped:
            super()._cleanup()
