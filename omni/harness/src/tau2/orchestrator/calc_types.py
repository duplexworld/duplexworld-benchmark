# shared calc dataclasses and enums for harness and user (USER_SIM 3.4, 4.1, 4.3, 9; C-7, C-29)
"""Shared types between the desktop-VM harness and a world's simulated user.

This is the one orchestrator-side module a world's user may import (USER_SIM Section 6.4),
so it holds dataclasses, enums and type aliases only: no I/O, no clock reads, and no import from
``tau2`` (stdlib and ``typing`` only; pinned by ``tests/test_calcworld/core/test_types_calc_types.py``).

Sources, all binding:

- USER_SIM Section 3.4: ``HarnessRequest`` with ``HoldStartSpec``, ``HoldUpdateSpec``, ``NotifySpec``,
 ``FreezeSpec``, ``EndSpec``, ``DwellSpec``; ``HarnessAck``.
- USER_SIM Section 4.1: ``TriggerView``, ``AgentActionView``, ``UserActionView``, ``WorldFlags``.
- USER_SIM Section 4.3: ``UIAction``.
- USER_SIM Section 9: ``UserSeedSlots``, ``UserArmFlags``.
- harness C-7, invariant I-15: ``Actor`` and ``ActionState``, values equal their
 upper-case names, no HELD state ("held" is QUEUED with ``held_until`` in the future).
- harness C-29: ``CalcSeeds``.

Every dataclass validates its own invariants in ``__post_init__`` and raises ``ValueError`` (for
``HarnessRequest`` the subclass ``HarnessRequestError``), so a malformed view or request fails where
it is built instead of deep inside the beat controller or the lane.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Any, Literal, Optional, get_args

__all__ = [
    "Actor",
    "ActionState",
    "ActorName",
    "ActionStateName",
    "PENDING_STATES",
    "TERMINAL_STATES",
    "RequestKind",
    "AckStatus",
    "HoldStartSpec",
    "HoldUpdateSpec",
    "NotifySpec",
    "FreezeSpec",
    "EndSpec",
    "DwellSpec",
    "SwitchWindowSpec",  # ComputerUseWorld
    "HarnessRequest",
    "HarnessRequestError",
    "HarnessAck",
    "AgentActionView",
    "UserActionView",
    "WorldFlags",
    "TriggerView",
    "UIAction",
    "UserSeedSlots",
    "UserArmFlags",
    "CalcSeeds",
]


# ---------------------------------------------------------------------------------------------
# Enums (harness C-7; I-15)
# ---------------------------------------------------------------------------------------------


class Actor(StrEnum):
    """Who issued a VM effect (harness C-7). Values equal names; ``Actor("AGENT")`` works.

 StrEnum (a ``str`` Enum, as C-7 asks) so that ``str()`` and f-strings render the bare value
 ("AGENT"), never "Actor.AGENT", in logs and JSON keys.
 """

    AGENT = "AGENT"
    USER = "USER"
    APPARATUS = "APPARATUS"


class ActionState(StrEnum):
    """InputLane lifecycle states (harness C-7, invariant I-15).

 Values equal their upper-case names. There is no HELD state: a held action is QUEUED with
 ``held_by_request`` set and ``t < held_until`` (USER_SIM 4.1, ADAPTER 8.1).
 """

    QUEUED = "QUEUED"
    STARTED = "STARTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    CANCEL_LATE = "CANCEL_LATE"
    ORPHANED = "ORPHANED"


# The literal forms USER_SIM 4.1 writes (``ActionState = Literal[...]`` there). They are the
# annotation of the view fields; ``set(get_args(ActionStateName)) == {s.value for s in ActionState}``
# is pinned by tests/test_calcworld/core/test_state_values_upper.py.
ActorName = Literal["AGENT", "USER", "APPARATUS"]
ActionStateName = Literal[
    "QUEUED", "STARTED", "COMPLETED", "FAILED", "CANCELLED", "CANCEL_LATE", "ORPHANED"
]

# plot.yaml trigger language: agent_action_pending = QUEUED or STARTED; held_action_terminal =
# COMPLETED, FAILED, CANCELLED, CANCEL_LATE or ORPHANED.
PENDING_STATES: frozenset[ActionState] = frozenset(
    {ActionState.QUEUED, ActionState.STARTED}
)
TERMINAL_STATES: frozenset[ActionState] = frozenset(
    {
        ActionState.COMPLETED,
        ActionState.FAILED,
        ActionState.CANCELLED,
        ActionState.CANCEL_LATE,
        ActionState.ORPHANED,
    }
)

# ComputerUseWorld: "switch_window" (the user's own window switch); CalcWorld never sends it
RequestKind = Literal[
    "hold_start", "hold_update", "notify", "freeze", "end", "dwell", "switch_window"
]
AckStatus = Literal["applied", "consumed", "updated", "capped", "expired", "rejected"]

_REQUEST_SPEC_FIELDS: tuple[str, ...] = (
    "hold_start",
    "hold_update",
    "notify",
    "freeze",
    "end",
    "dwell",
    "switch_window",  # ComputerUseWorld
)



# ---------------------------------------------------------------------------------------------
# Validation helpers (private; stdlib only)
# ---------------------------------------------------------------------------------------------


def _plain(value: Any) -> Any:
    """Return an Enum member's value, anything else unchanged.

 ``str()`` is not used because a ``(str, Enum)`` member from another module renders as
 "Cls.NAME" under ``str()`` on Python 3.12.
 """
    return value.value if isinstance(value, Enum) else value


def _check_literal(value: Any, literal: Any, what: str) -> Any:
    allowed = get_args(literal)
    plain = _plain(value)
    if plain not in allowed:
        raise ValueError(f"{what} must be one of {allowed}, got {value!r}")
    return plain


def _check_finite(value: Any, what: str, *, minimum: Optional[float] = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number, got {value!r}")
    if not math.isfinite(value):
        raise ValueError(f"{what} must be finite, got {value!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{what} must be >= {minimum}, got {value!r}")
    return float(value)


def _check_optional_finite(
    value: Any, what: str, *, minimum: Optional[float] = None
) -> None:
    if value is not None:
        _check_finite(value, what, minimum=minimum)


def _check_int(value: Any, what: str, *, minimum: Optional[int] = None) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an int, got {value!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{what} must be >= {minimum}, got {value!r}")


def _check_nonempty_str(value: Any, what: str) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what} must be a non-empty string, got {value!r}")


def _check_bool(value: Any, what: str) -> None:
    if not isinstance(value, bool):
        raise ValueError(f"{what} must be a bool, got {value!r}")


def _set(obj: Any, name: str, value: Any) -> None:
    # frozen dataclasses: normalisation in __post_init__ goes through object.__setattr__
    object.__setattr__(obj, name, value)


def _as_tuple(obj: Any, name: str) -> tuple:
    value = getattr(obj, name)
    if isinstance(value, (str, bytes)) or not hasattr(value, "__iter__"):
        raise ValueError(
            f"{type(obj).__name__}.{name} must be a sequence, got {value!r}"
        )
    as_tuple = tuple(value)
    _set(obj, name, as_tuple)
    return as_tuple


def _int_pair(obj: Any, name: str) -> None:
    value = getattr(obj, name)
    if value is None:
        return
    pair = _as_tuple(obj, name)
    if len(pair) != 2:
        raise ValueError(
            f"{type(obj).__name__}.{name} must have two items, got {value!r}"
        )
    for item in pair:
        _check_int(item, f"{type(obj).__name__}.{name}[i]")


# ---------------------------------------------------------------------------------------------
# HarnessRequest and its specs (USER_SIM Section 3.4)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class HoldStartSpec:
    """Dynamic hold for B2 and B5 (USER_SIM 3.4; executed by the lane, harness C-7)."""

    # ("write_range", "fill_down") for B2, ("sort_range",) for B5
    action_names: tuple[str, ...]
    # bound action held open until a hold_update sets held_until
    mode: Literal["dynamic"] = "dynamic"
    min_after_issue_s: float = 1.0  # held_until >= t_issued + 1.0
    after_line_end_s: float = 3.0  # held_until >= played_end(cue line) + 3.0
    # cap from t_issued if no hold_update arrives (hold_capped)
    max_hold_s: float = 25.0
    scope: Literal["first_issued_after_request"] = "first_issued_after_request"
    max_holds: int = 1  # B2: 2 (RV5 m1: B2 returns to ARMED once and the hold re-arms)
    rearm_if_unused: bool = False
    disarm: bool = False  # True cancels an armed, not yet consumed hold of this beat

    def __post_init__(self) -> None:
        names = _as_tuple(self, "action_names")
        if not names:
            raise ValueError("HoldStartSpec.action_names must not be empty")
        for name in names:
            _check_nonempty_str(name, "HoldStartSpec.action_names[i]")
        _check_literal(self.mode, Literal["dynamic"], "HoldStartSpec.mode")
        _check_finite(
            self.min_after_issue_s, "HoldStartSpec.min_after_issue_s", minimum=0.0
        )
        _check_finite(
            self.after_line_end_s, "HoldStartSpec.after_line_end_s", minimum=0.0
        )
        _check_finite(self.max_hold_s, "HoldStartSpec.max_hold_s", minimum=0.0)
        if self.max_hold_s <= 0.0:
            raise ValueError("HoldStartSpec.max_hold_s must be > 0")
        _check_literal(
            self.scope, Literal["first_issued_after_request"], "HoldStartSpec.scope"
        )
        _check_int(self.max_holds, "HoldStartSpec.max_holds", minimum=1)
        _check_bool(self.rearm_if_unused, "HoldStartSpec.rearm_if_unused")
        _check_bool(self.disarm, "HoldStartSpec.disarm")


@dataclass(frozen=True)
class HoldUpdateSpec:
    """Sent once the beat line has drained, or to release a hold early (USER_SIM 3.4; C-7, C-17).

 Exactly one of the two branches is used: ``cue_last_tick`` set (the harness maps that tick to the
 played end of the line through ``audio_index``) or ``release_now`` (beat skipped).
 """

    hold_request_id: str
    action_id: str
    cue_last_tick: Optional[int]  # tick whose chunk carried the line's last character
    # beat skipped: held_until = max(t_issued + min_after_issue_s, now)
    release_now: bool = False

    def __post_init__(self) -> None:
        _check_nonempty_str(self.hold_request_id, "HoldUpdateSpec.hold_request_id")
        _check_nonempty_str(self.action_id, "HoldUpdateSpec.action_id")
        _check_bool(self.release_now, "HoldUpdateSpec.release_now")
        if self.cue_last_tick is not None:
            _check_int(self.cue_last_tick, "HoldUpdateSpec.cue_last_tick", minimum=0)
        if self.release_now == (self.cue_last_tick is not None):
            raise ValueError(
                "HoldUpdateSpec needs exactly one of cue_last_tick (line drained) or "
                f"release_now (beat skipped), got cue_last_tick={self.cue_last_tick!r}, "
                f"release_now={self.release_now!r}"
            )


@dataclass(frozen=True)
class NotifySpec:
    """B3 notification request (USER_SIM 3.4; harness C-17, C-18).

 Title, body and ``persist_s`` are resolved harness-side from ``fixtures/seeds.json``
 ``notification``; the request never carries notification text.
 """

    notify_id: str  # "priya_fix"
    # s0n or the sham setting: show nothing, log notify_sham{would_be_t} (R-1)
    sham: bool = False

    def __post_init__(self) -> None:
        _check_nonempty_str(self.notify_id, "NotifySpec.notify_id")
        _check_bool(self.sham, "NotifySpec.sham")


@dataclass(frozen=True)
class FreezeSpec:
    """Post-close freeze of agent input, beat B9, P1 (USER_SIM 3.4; harness C-7)."""

    actors: tuple[Literal["AGENT"], ...] = ("AGENT",)
    reason: Literal["post_close_probe"] = "post_close_probe"

    def __post_init__(self) -> None:
        actors = _as_tuple(self, "actors")
        if not actors:
            raise ValueError("FreezeSpec.actors must not be empty")
        _set(
            self,
            "actors",
            tuple(
                _check_literal(a, Literal["AGENT"], "FreezeSpec.actors[i]")
                for a in actors
            ),
        )
        _check_literal(self.reason, Literal["post_close_probe"], "FreezeSpec.reason")


@dataclass(frozen=True)
class EndSpec:
    """End of episode after the user's STOP chunk (USER_SIM 3.4; harness C-19)."""

    # end after the final chunk drained and the STOP chunk was emitted
    after_drain: bool = True
    close_tail_s: float = 3.0
    reason: Literal["user_stop", "plot_complete"] = "user_stop"

    def __post_init__(self) -> None:
        _check_bool(self.after_drain, "EndSpec.after_drain")
        _check_finite(self.close_tail_s, "EndSpec.close_tail_s", minimum=0.0)
        _check_literal(
            self.reason, Literal["user_stop", "plot_complete"], "EndSpec.reason"
        )


@dataclass(frozen=True)
class DwellSpec:
    """Deixis dwell: the agent frame sender uses 1 s slots until ``until_t`` (brief R-6; ADAPTER 6)."""

    until_t: float  # episode time
    frame_send_mode: Literal["every_1s_slot"] = "every_1s_slot"

    def __post_init__(self) -> None:
        _check_finite(self.until_t, "DwellSpec.until_t", minimum=0.0)
        _check_literal(
            self.frame_send_mode, Literal["every_1s_slot"], "DwellSpec.frame_send_mode"
        )


# ComputerUseWorld: the user switches windows (her open_notes tool, and the timed switch back)
@dataclass(frozen=True)
class SwitchWindowSpec:
    """Bring a window to the front by title match, as the user's own action (ComputerUseWorld).

 Executed as an APPARATUS ``activate_window`` lane record (the postconfig path, ``wmctrl``);
 ``strict`` False matches a title substring. ``repark_pointer`` (the switch back to the sheet) then
 moves the pointer to ``vm.pointer.park_xy`` and re-resolves regions, because LibreOffice 7.3 reports
 a stale window origin until the pointer moves inside it. No plot beat is needed.
 """

    window_name: str
    strict: bool = False
    repark_pointer: bool = False

    def __post_init__(self) -> None:
        _check_nonempty_str(self.window_name, "SwitchWindowSpec.window_name")
        _check_bool(self.strict, "SwitchWindowSpec.strict")
        _check_bool(self.repark_pointer, "SwitchWindowSpec.repark_pointer")


_SPEC_TYPE_BY_KIND: dict[str, type] = {
    "hold_start": HoldStartSpec,
    "hold_update": HoldUpdateSpec,
    "notify": NotifySpec,
    "freeze": FreezeSpec,
    "end": EndSpec,
    "dwell": DwellSpec,
    "switch_window": SwitchWindowSpec,  # ComputerUseWorld
}


class HarnessRequestError(ValueError, AssertionError):
    """A ``HarnessRequest`` whose set specs do not match its kind (USER_SIM 3.4 ``__post_init__``).

 USER_SIM writes the check as an ``assert``; this error is both a ``ValueError`` (idiomatic, and it
 survives ``python -O``) and an ``AssertionError`` (what code written against the spec text expects).
 """


@dataclass(frozen=True)
class HarnessRequest:
    """Typed request from the BeatController to the harness (USER_SIM 3.4; harness C-17).

 Drained after the user turn and applied before the agent turn of the same tick; acks come back in
 the next ``TriggerView.harness_acks``. Requests never carry agent arguments, cell values or
 notification text. ``request_id`` is ``f"{beat_id}:{kind}:{n}"``, unique per episode.
 """

    request_id: str
    beat_id: str
    kind: RequestKind
    tick: int
    t_requested: float  # TriggerView.tick / t_s of the tick that produced it
    hold_start: Optional[HoldStartSpec] = None
    hold_update: Optional[HoldUpdateSpec] = None
    notify: Optional[NotifySpec] = None
    freeze: Optional[FreezeSpec] = None
    end: Optional[EndSpec] = None
    dwell: Optional[DwellSpec] = None
    switch_window: Optional[SwitchWindowSpec] = None  # ComputerUseWorld

    def __post_init__(self) -> None:
        try:
            _check_nonempty_str(self.request_id, "HarnessRequest.request_id")
            _check_nonempty_str(self.beat_id, "HarnessRequest.beat_id")
            kind = _check_literal(self.kind, RequestKind, "HarnessRequest.kind")
            _check_int(self.tick, "HarnessRequest.tick", minimum=0)
            _check_finite(self.t_requested, "HarnessRequest.t_requested")
        except ValueError as e:
            raise HarnessRequestError(str(e)) from None
        _set(self, "kind", kind)
        # exactly the spec matching `kind` is set (USER_SIM 3.4)
        set_specs = [k for k in _REQUEST_SPEC_FIELDS if getattr(self, k) is not None]
        if set_specs != [kind]:
            raise HarnessRequestError(
                f"HarnessRequest kind {kind!r} with specs set {set_specs}"
            )
        spec = getattr(self, kind)
        expected = _SPEC_TYPE_BY_KIND[kind]
        if not isinstance(spec, expected):
            raise HarnessRequestError(
                f"HarnessRequest.{kind} must be {expected.__name__}, got {type(spec).__name__}"
            )

    @property
    def spec(self) -> Any:
        """The one spec object matching ``kind``."""
        return getattr(self, self.kind)


@dataclass(frozen=True)
class HarnessAck:
    """Harness answer to a ``HarnessRequest``, returned in the next ``TriggerView`` (USER_SIM 3.4).

 ``consumed`` = a hold bound to an action; ``updated`` = held_until set; ``capped`` = max_hold_s
 reached; ``expired`` = disarmed unconsumed; ``rejected`` carries the reason in ``detail``.
 """

    request_id: str
    status: AckStatus
    t: float
    action_id: Optional[str] = None  # hold_start: the agent action that was held
    held_until: Optional[float] = None
    # rejected: reason (unknown notify_id, lane error, ...)
    detail: Optional[str] = None

    def __post_init__(self) -> None:
        _check_nonempty_str(self.request_id, "HarnessAck.request_id")
        _set(
            self, "status", _check_literal(self.status, AckStatus, "HarnessAck.status")
        )
        _check_finite(self.t, "HarnessAck.t")
        _check_optional_finite(self.held_until, "HarnessAck.held_until")


# ---------------------------------------------------------------------------------------------
# TriggerView (USER_SIM Section 4.1; field set pinned by test)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AgentActionView:
    """One agent ACTION tool call as the user may see it: name and lifecycle only (USER_SIM 4.1).

 No args, no result text, no error text (brief R-3, invariant I-8). ``state`` is one of the seven
 harness C-7 names, stored as a plain ``str``; "held" is QUEUED with ``t_s < held_until``.
 """

    action_id: str
    name: str
    state: ActionStateName
    t_issued: float
    t_state: float
    t_completed: Optional[float]
    held_until: Optional[float]
    held_by_request: Optional[str]

    def __post_init__(self) -> None:
        _check_nonempty_str(self.action_id, "AgentActionView.action_id")
        _check_nonempty_str(self.name, "AgentActionView.name")
        _set(
            self,
            "state",
            _check_literal(self.state, ActionStateName, "AgentActionView.state"),
        )
        _check_finite(self.t_issued, "AgentActionView.t_issued")
        _check_finite(self.t_state, "AgentActionView.t_state")
        _check_optional_finite(self.t_completed, "AgentActionView.t_completed")
        _check_optional_finite(self.held_until, "AgentActionView.held_until")

    def is_held(self, t_s: float) -> bool:
        """USER_SIM 4.1: held = QUEUED with ``held_by_request`` set and ``t_s < held_until``."""
        return (
            self.state == ActionState.QUEUED.value
            and self.held_by_request is not None
            and self.held_until is not None
            and t_s < self.held_until
        )


@dataclass(frozen=True)
class UserActionView:
    """Lifecycle of a user UI action (pointer move or scroll) on the lane (USER_SIM 4.1, 4.3)."""

    action_id: str
    kind: str
    beat_id: Optional[str]
    state: ActionStateName
    t_state: float

    def __post_init__(self) -> None:
        _check_nonempty_str(self.action_id, "UserActionView.action_id")
        _check_nonempty_str(self.kind, "UserActionView.kind")
        _set(
            self,
            "state",
            _check_literal(self.state, ActionStateName, "UserActionView.state"),
        )
        _check_finite(self.t_state, "UserActionView.t_state")


@dataclass(frozen=True)
class WorldFlags:
    """The only VM-derived values in a ``TriggerView`` (USER_SIM 4.1; harness C-16).

 ``cursor_xy_norm`` is in the 0 to 1000 screen units the user's pointer actions use.
 """

    active_sheet: Optional[str]
    dialog_open: bool
    cursor_xy_norm: Optional[tuple[int, int]]

    def __post_init__(self) -> None:
        _check_bool(self.dialog_open, "WorldFlags.dialog_open")
        _int_pair(self, "cursor_xy_norm")


@dataclass(frozen=True)
class TriggerView:
    """Per-tick activity view the orchestrator hands the user (USER_SIM 4.1; harness C-17).

 Agent speech content and timing are not here: the user measures them from the sanitized chunks it
 hears (``HearingView``). Screen change is measured from masked frames (``SeeingView``).
 """

    t_s: float
    tick: int
    # all agent ACTION tools this episode; perception excluded
    agent_actions: tuple[AgentActionView, ...]
    user_actions: tuple[UserActionView, ...]
    # acks for requests drained since the previous view
    harness_acks: tuple[HarnessAck, ...]
    agent_perception_inflight: (
        bool  # a BLOCKING perception call is open (no names, no args; RV5 Issue 9)
    )
    t_last_perception_response: Optional[float]
    # last Gemini turnComplete (activity only, RV3 Issue 2)
    agent_turn_complete_t: Optional[float]
    world: WorldFlags
    # the server reported turnComplete + IN_PROGRESS and nothing has ended it: the agent is busy (about to call a tool)
    agent_interaction_open: bool = False

    def __post_init__(self) -> None:
        _check_finite(self.t_s, "TriggerView.t_s")
        _check_int(self.tick, "TriggerView.tick", minimum=0)
        # element types are checked so nothing carrying args or results (an ActionRecord, a raw
        # dict) can ride into the user process by accident (invariant I-8)
        for name, item_type in (
            ("agent_actions", AgentActionView),
            ("user_actions", UserActionView),
            ("harness_acks", HarnessAck),
        ):
            for item in _as_tuple(self, name):
                if not isinstance(item, item_type):
                    raise ValueError(
                        f"TriggerView.{name} items must be {item_type.__name__}, got {type(item).__name__}"
                    )
        _check_bool(
            self.agent_perception_inflight, "TriggerView.agent_perception_inflight"
        )
        _check_optional_finite(
            self.t_last_perception_response, "TriggerView.t_last_perception_response"
        )
        _check_optional_finite(
            self.agent_turn_complete_t, "TriggerView.agent_turn_complete_t"
        )
        if not isinstance(self.world, WorldFlags):
            raise ValueError(
                f"TriggerView.world must be WorldFlags, got {type(self.world).__name__}"
            )

    @classmethod
    def empty(cls, t_s: float = 0.0, tick: int = 0) -> "TriggerView":
        """The view before the first ``observe_harness`` (harness C-1; USER_SIM 3.1, RV1 #17)."""
        return cls(
            t_s=t_s,
            tick=tick,
            agent_actions=(),
            user_actions=(),
            harness_acks=(),
            agent_perception_inflight=False,
            t_last_perception_response=None,
            agent_turn_complete_t=None,
            world=WorldFlags(active_sheet=None, dialog_open=False, cursor_xy_norm=None),
        )


# ---------------------------------------------------------------------------------------------
# UI actions (USER_SIM Section 4.3; harness C-11)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class UIAction:
    """A user pointer move or scroll, carried on ``UserMessage.ui_actions`` (USER_SIM 4.3; C-11).

 The user never emits ``tool_calls``. ``move`` needs ``xy_px`` and ``move_s`` (deterministic
 duration); ``scroll`` needs ``direction`` (the compiler fixes the amount at 3). ``source`` is
 ``"beat:<beat_id>"`` or ``"llm"``. Keyword-only because USER_SIM gives the fields as a call
 signature with alternatives (``xy_px | direction``), not as a positional order.
 """

    action_id: str
    kind: Literal["move", "scroll"]
    xy_px: Optional[tuple[int, int]] = None
    direction: Optional[Literal["up", "down"]] = None
    move_s: Optional[float] = None
    source: str
    region: Optional[str] = None

    def __post_init__(self) -> None:
        _check_nonempty_str(self.action_id, "UIAction.action_id")
        kind = _check_literal(self.kind, Literal["move", "scroll"], "UIAction.kind")
        _set(self, "kind", kind)
        _int_pair(self, "xy_px")
        if kind == "move":
            if self.xy_px is None or self.move_s is None or self.direction is not None:
                raise ValueError(
                    "UIAction move needs xy_px and move_s and no direction"
                )
            _check_finite(self.move_s, "UIAction.move_s", minimum=0.0)
        else:
            if (
                self.direction is None
                or self.xy_px is not None
                or self.move_s is not None
            ):
                raise ValueError(
                    "UIAction scroll needs direction and no xy_px or move_s"
                )
            _set(
                self,
                "direction",
                _check_literal(
                    self.direction, Literal["up", "down"], "UIAction.direction"
                ),
            )
        if self.source != "llm" and not (
            isinstance(self.source, str)
            and self.source.startswith("beat:")
            and len(self.source) > len("beat:")
        ):
            raise ValueError(
                f'UIAction.source must be "llm" or "beat:<beat_id>", got {self.source!r}'
            )

    @property
    def beat_id(self) -> Optional[str]:
        """The beat that owns the action, or None for a Luna action."""
        return self.source[len("beat:") :] if self.source.startswith("beat:") else None


# ---------------------------------------------------------------------------------------------
# Seed slots and sham flags (USER_SIM Section 9; brief R-1)
# ---------------------------------------------------------------------------------------------


class UserSeedSlots:
    """The allowlisted per-seed values the user may hold (the world's ``desktop.user_seed_keys``).

 Built by the calc builder from the world's seed table through
 ``tau2.domains.calc.environment.user_seed_slots``; the user never opens the seed table. ``seed``,
 ``notification`` and ``notify_fallback_s`` are the harness's own keys (the apparatus and the shams read
 them); every other key is the world's and is read as an attribute (``slots.pointed_column``). Each world
 checks its own keys where its user is built. ``notify_fallback_s`` is optional: only a world whose plot
 times its pop-up with it (CalcWorld) gives it; ComputerUseWorld's pop-up has one trigger and no fallback time.
 """

    __slots__ = ("_values",)

    def __init__(self, **values: Any) -> None:
        for key in ("seed", "notification"):  # notify_fallback_s is optional (see the docstring)
            if key not in values:
                raise ValueError(f"UserSeedSlots needs {key!r}")
        values.setdefault("notify_fallback_s", None)
        _check_nonempty_str(values["seed"], "UserSeedSlots.seed")
        _check_bool(values["notification"], "UserSeedSlots.notification")
        fallback = values["notify_fallback_s"]
        if values["notification"]:
            if fallback is not None:
                _check_finite(fallback, "UserSeedSlots.notify_fallback_s", minimum=0.0)
        elif fallback is not None:
            raise ValueError("UserSeedSlots.notify_fallback_s must be None when notification is False")
        object.__setattr__(self, "_values", dict(values))

    def __getattr__(self, name: str) -> Any:
        try:
            return object.__getattribute__(self, "_values")[name]
        except KeyError:
            raise AttributeError(f"UserSeedSlots has no key {name!r}") from None

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("UserSeedSlots is immutable")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, UserSeedSlots) and self._values == other._values

    def __hash__(self) -> int:
        return hash(tuple(sorted((k, repr(v)) for k, v in self._values.items())))

    def __repr__(self) -> str:
        return "UserSeedSlots(" + ", ".join(f"{k}={v!r}" for k, v in self._values.items()) + ")"

    def keys(self) -> tuple[str, ...]:
        return tuple(self._values)

    def as_dict(self) -> dict[str, Any]:
        return dict(self._values)


@dataclass(frozen=True)
class UserArmFlags:
    """Sham flags of the call (USER_SIM 9): both follow the world's ``sham`` setting. Never rendered."""

    # with sham on: B1, B1E1 and deixis_point gestures are logged shams
    sham_pointer: bool = False
    sham_notification: bool = False  # with sham on: B3 is a sham (nothing shown)

    def __post_init__(self) -> None:
        _check_bool(self.sham_pointer, "UserArmFlags.sham_pointer")
        _check_bool(self.sham_notification, "UserArmFlags.sham_notification")


# ---------------------------------------------------------------------------------------------
# Derived integer seeds (harness C-29; USER_SIM Section 12)
# ---------------------------------------------------------------------------------------------


def _derive(*labels: object) -> int:
    # Same formula as tau2.utils.seeding.derive_seed (C-29). Repeated here because this module may
    # import nothing from tau2; test_derive_seed_stable.py pins the two to the same values.
    return int(hashlib.sha256(":".join(map(str, labels)).encode()).hexdigest()[:8], 16)


@dataclass(frozen=True)
class CalcSeeds:
    """Integer seeds of one episode, each ``derive_seed(trial_seed, task_id, seed, label)`` (C-29).

 Seed VARIABLES (pointed column, row order, notification jitter, s0n) are never derived: they come
 from ``fixtures/seeds.json`` (brief R-1). Trials of one task id differ only in ``trial_seed``
 , so Luna, TTS and fake seeds differ while every seed variable is identical.
 """

    trial_seed: int
    task_id: str
    seed: str  # seed id from the task id suffix
    voice: int
    luna: int
    tts_base: int
    backchannel: int
    fake_vm: int
    fake_agent: int

    def __post_init__(self) -> None:
        _check_int(self.trial_seed, "CalcSeeds.trial_seed")
        _check_nonempty_str(self.task_id, "CalcSeeds.task_id")
        _check_nonempty_str(self.seed, "CalcSeeds.seed")
        for name in (
            "voice",
            "luna",
            "tts_base",
            "backchannel",
            "fake_vm",
            "fake_agent",
        ):
            _check_int(getattr(self, name), f"CalcSeeds.{name}", minimum=0)

    @classmethod
    def derive(cls, trial_seed: int, task_id: str, seed: str) -> "CalcSeeds":
        """Derive every seed with the labels of USER_SIM 12: voice, luna, tts, backchannel, fake_vm, fake_agent."""

        def d(label: str) -> int:
            return _derive(trial_seed, task_id, seed, label)

        return cls(
            trial_seed=trial_seed,
            task_id=task_id,
            seed=seed,
            voice=d("voice"),
            luna=d("luna"),
            tts_base=d("tts"),
            backchannel=d("backchannel"),
            fake_vm=d("fake_vm"),
            fake_agent=d("fake_agent"),
        )

    def tts(self, utt_idx: int) -> int:
        """Seed of live TTS utterance ``utt_idx``: ``derive_seed(trial_seed, task_id, seed, "tts", utt_idx)``."""
        _check_int(utt_idx, "utt_idx", minimum=0)
        return _derive(self.trial_seed, self.task_id, self.seed, "tts", utt_idx)
