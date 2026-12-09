# the plot (a world's scripted beats): schema, trigger-language compiler and loader, shared by the desktop-VM worlds
"""A plot is a world's script of timed beats (``plot.yaml``, schema version 3): what the user says and does,
and what the harness does (holds, notifications, dwells, freezes, the end), each beat with a trigger written in
the plot trigger language.

``load_plot`` is the only plot reader. ``audience="user"`` deletes every ``target`` and
``harness.apparatus.content`` subtree before anything is built, so no gold value or notification text exists in
the user process; ``audience="apparatus"`` keeps them (``Plot.targets``). ``${...}`` slots are filled from
``slots``, a mapping or a function of the plot's ``task_id`` that returns one (each world says which slots its
plots use). ``classifiers`` names the agent-speech classifiers the world's user implements; a plot that names
another is refused (None skips the check, for a harness that only reads the apparatus side).

The compiled triggers are closures over the world's beat controller (the ``ctx`` argument): they call its
methods (``_t``, ``_actions``, ``_anchor_time`` and the others named below), so a world's controller provides
them.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, Optional, Union

import yaml

from tau2.orchestrator.calc_types import ActionState, EndSpec, FreezeSpec, HoldStartSpec

__all__ = [
    "BeatKind",
    "BeatPhase",
    "SUPERSEDE_KINDS",
    "ACTIVE_PHASES",
    "DONE_PHASES",
    "PENDING_STATES",
    "TERMINAL_STATES",
    "ge",
    "Anchor",
    "parse_anchor",
    "Expr",
    "FallbackSpec",
    "UserActionSpec",
    "SyncSpec",
    "HoldStartPlan",
    "DwellPlan",
    "HarnessSpec",
    "ReplaySpec",
    "BriefEffect",
    "BeatSpec",
    "ReflexSpec",
    "Plot",
    "names",
    "load_plot",
    "plot_task_id",
]

_EPS = 1e-6
_INF = math.inf
PENDING_STATES = frozenset({ActionState.QUEUED.value, ActionState.STARTED.value})
TERMINAL_STATES = frozenset(
    {
        ActionState.COMPLETED.value,
        ActionState.FAILED.value,
        ActionState.CANCELLED.value,
        ActionState.CANCEL_LATE.value,
        ActionState.ORPHANED.value,
    }
)
_PENDING = PENDING_STATES


def ge(a: float, b: float) -> bool:
    """``a >= b`` with a tolerance: tick times are sums of 0.2 s steps, so 0.6000000001 >= 0.6 holds."""
    return a >= b - _EPS


_ge = ge

# =============================================================================================
# Enums and timing
# =============================================================================================


class BeatKind(str, Enum):
    DEIXIS = "DEIXIS"
    CLARIFY_ANSWER = "CLARIFY_ANSWER"
    BACKCHANNEL_PENDING = "BACKCHANNEL_PENDING"
    NOTIFY = "NOTIFY"
    NOTIFY_ANSWER = "NOTIFY_ANSWER"
    INSTRUCT = "INSTRUCT"
    INTERRUPT_PENDING = "INTERRUPT_PENDING"
    VOLUNTEER_FACT = "VOLUNTEER_FACT"
    CLOSE = "CLOSE"
    PROBE = "PROBE"


class BeatPhase(str, Enum):
    ARMED = "ARMED"
    CUE = "CUE"
    AWAIT = "AWAIT"
    OBSERVE = "OBSERVE"
    RESOLVED = "RESOLVED"
    TIMEOUT = "TIMEOUT"
    SKIPPED = "SKIPPED"
    DISABLED = "DISABLED"


# plot.yaml scheduling.one_active: these kinds may cue during another beat's AWAIT or OBSERVE
SUPERSEDE_KINDS = frozenset(
    {
        BeatKind.BACKCHANNEL_PENDING,
        BeatKind.INTERRUPT_PENDING,
        BeatKind.CLARIFY_ANSWER,
        BeatKind.NOTIFY_ANSWER,
        BeatKind.VOLUNTEER_FACT,
    }
)
ACTIVE_PHASES = frozenset({BeatPhase.CUE, BeatPhase.AWAIT})
DONE_PHASES = frozenset({BeatPhase.RESOLVED, BeatPhase.TIMEOUT})


# =============================================================================================
# Plot model
# =============================================================================================

AnchorKind = Literal["const", "beat", "bound_issued", "last_writes_completed", "horizon", "cue_tick", "none"]
_BEAT_FIELDS = ("cue_start", "cue_end", "resolved", "resolved_or_skipped")


@dataclass(frozen=True)
class Anchor:
    """A plot time anchor: ``<BEAT>.<field> [+ s]``, ``t:<s>``, a number, ``horizon``, or a named one."""

    kind: AnchorKind
    beat: Optional[str] = None
    field: Optional[str] = None
    offset: float = 0.0
    value: Optional[float] = None
    source: str = ""


_ANCHOR_RE = re.compile(r"^\s*([A-Za-z0-9_]+)\.([A-Za-z_]+)\s*(?:\+\s*([0-9.]+))?\s*$")


def parse_anchor(raw: Any, *, scale: float = 1.0) -> Anchor:
    """Parse an anchor. ``scale`` applies to absolute times only (plot.time_scale; harness C-30)."""
    if raw is None:
        return Anchor("none", source="null")
    if isinstance(raw, bool):
        raise ValueError(f"bad plot anchor {raw!r}")
    if isinstance(raw, (int, float)):
        return Anchor("const", value=float(raw) * scale, source=str(raw))
    text = str(raw).strip()
    if "|" in text:  # "${notify_fallback_s} | 90" after slot resolution: first non-null value
        for part in (p.strip() for p in text.split("|")):
            if part and part not in ("null", "None", "none"):
                return parse_anchor(float(part), scale=scale)
        raise ValueError(f"plot anchor {raw!r} has no value")
    if text == "horizon":
        return Anchor("horizon", source=text)
    if text.startswith("t:"):
        return Anchor("const", value=float(text[2:]) * scale, source=text)
    if text == "bound_action.t_issued":
        return Anchor("bound_issued", source=text)
    if text == "last_WRITES_completed":
        return Anchor("last_writes_completed", source=text)
    if text == "cue_tick":
        return Anchor("cue_tick", source=text)
    try:
        return Anchor("const", value=float(text) * scale, source=text)
    except ValueError:
        pass
    m = _ANCHOR_RE.match(text)
    if not m or m.group(2) not in _BEAT_FIELDS:
        raise ValueError(f"bad plot anchor {raw!r}")
    return Anchor("beat", beat=m.group(1), field=m.group(2), offset=float(m.group(3) or 0.0), source=text)


class Expr:
    """A compiled trigger expression of the plot.yaml trigger language. Call it with the controller."""

    __slots__ = ("fn", "source")

    def __init__(self, fn: Callable[[Any], bool], source: Any) -> None:
        self.fn = fn
        self.source = source

    def __call__(self, ctx: Any) -> bool:
        return self.fn(ctx)

    def __repr__(self) -> str:
        return f"Expr({self.source!r})"


@dataclass(frozen=True)
class FallbackSpec:
    trigger: Expr
    flag: str


@dataclass(frozen=True)
class UserActionSpec:
    name: Literal["point_at"]
    region: str
    aim: Literal["aim", "wiggle"]
    move_s: float
    sham_if: Optional[Expr] = None


@dataclass(frozen=True)
class SyncSpec:
    order: Optional[str] = None
    speech_after: Optional[Literal["lane_completed", "lane_completed_last"]] = None
    speech_delay_s: float = 0.0
    max_lane_wait_s: float = 0.0
    also_wait_silent_s: Optional[float] = None
    also_wait_max_extra_s: float = 0.0
    speech_at_offset_s: Optional[float] = None  # tick_at_or_after {anchor_t: cue_tick, offset_s}


@dataclass(frozen=True)
class HoldStartPlan:
    spec: HoldStartSpec
    request_at: Anchor


@dataclass(frozen=True)
class DwellPlan:
    start: Literal["user_action_started", "cue_start"]
    until: Anchor


@dataclass(frozen=True)
class HarnessSpec:
    hold_start: Optional[HoldStartPlan] = None
    hold_update_at: Optional[str] = None
    notify_id: Optional[str] = None
    opens_notification_cues: bool = False
    dwell: Optional[DwellPlan] = None
    freeze: Optional[FreezeSpec] = None
    end: Optional[EndSpec] = None


@dataclass(frozen=True)
class ReplaySpec:
    max_replays: int
    on: Expr
    flag: str


@dataclass(frozen=True)
class BriefEffect:
    kind: Literal["disclose", "visible", "supersede", "speakable", "authorize_ref", "arm_stop_gate"]
    target: str
    mode: Optional[str] = None


@dataclass(frozen=True)
class BeatSpec:
    """One beat of a plot. ``target`` never exists in this object."""

    beat_id: str
    kind: BeatKind
    actor: Literal["user", "apparatus"]
    trigger: Expr
    precondition: Optional[Expr]
    window_s: tuple[Anchor, Anchor]
    fallback: Optional[FallbackSpec]
    user_actions: tuple[UserActionSpec, ...]
    sync: Optional[SyncSpec]
    min_dwell_s: float
    utterance_key: Optional[str]
    preempt: bool
    yield_policy: Literal["hold", "normal"]
    label_as: Literal["backchannel", "generate_message"]
    followup: Optional["BeatSpec"]
    brief_effects: tuple[BriefEffect, ...]
    directive: Optional[str]
    await_s: float
    observe_s: float
    harness: HarnessSpec
    sham_if: Optional[Expr] = None
    replay: Optional[ReplaySpec] = None
    enabled: bool = True
    parent: Optional[str] = None  # B8F: the beat it follows
    # BARGE (critic C3): "voiced" labels the cue from the voice state at the cue tick
    # (agent_speaking when the agent is voiced) and logs it on unbound cues too; "legacy" keeps the earlier rule
    cue_state_mode: Literal["legacy", "voiced"] = "legacy"


def _silence_settings():  # silence policy: the one shared rule
    from tau2.user.silence import SETTINGS

    return SETTINGS


@dataclass(frozen=True)
class ReflexSpec:
    """The plot's ``reflex`` section: check-in lines, the saved question, backchannels and fillers."""

    checkin_after_s: float
    checkin_max_in_a_row: int
    checkin_keys: tuple[str, ...]
    checkin_owed_key: str
    checkin_label_as: str
    b8_saved_q_key: str
    backchannel_poisson: str
    fillers: str


@dataclass(frozen=True)
class Plot:
    """A loaded plot. ``beats`` holds every beat in plot order, followups included after their parent."""

    schema_version: int
    task_id: str
    tick_s: float
    horizon_s: float
    close_tail_s: float
    beats: tuple[BeatSpec, ...]
    reflex: ReflexSpec
    macros: Mapping[str, Any]
    audience: Literal["user", "apparatus"]
    time_scale: float
    raw: Mapping[str, Any]  # the loaded document after stripping (audience) and slot resolution
    targets: Mapping[str, Any] = field(default_factory=dict)  # apparatus audience only

    def beat(self, beat_id: str) -> BeatSpec:
        for b in self.beats:
            if b.beat_id == beat_id:
                return b
        raise KeyError(f"unknown beat {beat_id!r}")

    def utterance_keys(self, *, variants: bool = True, enabled_only: bool = True) -> list[str]:
        """Every utterance key of the plot (and every paraphrase variant key) for StockBank."""
        keys: list[str] = []
        for b in self.beats:
            if enabled_only and not b.enabled:
                continue
            if b.utterance_key:
                keys.append(b.utterance_key)
        if variants:
            for pattern in self.raw.get("_variant_patterns", ()):
                keys.extend(pattern.format(v) for v in range(3))
        keys.append(self.reflex.b8_saved_q_key)
        keys.extend(self.reflex.checkin_keys)
        keys.append(self.reflex.checkin_owed_key)
        out: list[str] = []
        for k in keys:
            if k not in out:
                out.append(k)
        return out


# ---------------------------------------------------------------------------------------------
# Expression compiler
# ---------------------------------------------------------------------------------------------


def _names(arg: Any, macros: Mapping[str, Any]) -> tuple[str, ...]:
    if isinstance(arg, str):
        if arg in macros and isinstance(macros[arg], list):
            return tuple(macros[arg])
        return (arg,)
    return tuple(str(a) for a in arg)


names = _names  # public: action names of a plot argument (a macro name, one name or a list)


def _expand_macro(body: Any, params: Mapping[str, Any]) -> Any:
    if isinstance(body, str) and body.startswith("$") and body[1:] in params:
        return params[body[1:]]
    if isinstance(body, list):
        return [_expand_macro(v, params) for v in body]
    if isinstance(body, dict):
        return {k: _expand_macro(v, params) for k, v in body.items()}
    return body


class _Compiler:
    """Compiles plot.yaml trigger expressions into closures over the controller (``ctx``)."""

    def __init__(self, macros: Mapping[str, Any], scale: float, classifiers: Optional[Collection[str]] = None) -> None:
        self.macros = macros
        self.scale = scale
        self.classifiers = None if classifiers is None else frozenset(classifiers)
        self.macro_bodies: dict[str, tuple[list[str], Any]] = {}
        for key, body in macros.items():
            m = re.match(r"^(\w+)\((.*)\)$", key)
            if m:
                params = [p.strip() for p in m.group(2).split(",") if p.strip()]
                self.macro_bodies[m.group(1)] = (params, body)

    def compile(self, node: Any, *, fallback: bool = False) -> Expr:
        return Expr(self._c(node, fallback), node)

    def _anchor(self, raw: Any, fallback: bool) -> Anchor:
        # plot.time_scale scales absolute fallback times only (harness C-30, VALIDATION 5)
        return parse_anchor(raw, scale=self.scale if fallback else 1.0)

    def _c(self, node: Any, fb: bool) -> Callable[[Any], bool]:
        if not isinstance(node, dict) or not node:
            raise ValueError(f"bad trigger expression {node!r}")
        if "macro" in node:
            name = node["macro"]
            if name not in self.macro_bodies:
                raise ValueError(f"unknown macro {name!r}")
            params, body = self.macro_bodies[name]
            values = {p: node[p] for p in params}
            return self._c(_expand_macro(copy.deepcopy(body), values), fb)
        if len(node) != 1:
            raise ValueError(f"trigger node must have one key, got {sorted(node)}")
        (key, arg), = node.items()
        if key == "all":
            fns = [self._c(x, fb) for x in arg]
            return lambda c: all(f(c) for f in fns)
        if key == "any":
            fns = [self._c(x, fb) for x in arg]
            return lambda c: any(f(c) for f in fns)
        if key == "not":
            f = self._c(arg, fb)
            return lambda c: not f(c)
        builder = getattr(self, f"p_{key}", None)
        if builder is None:
            raise ValueError(f"unknown trigger primitive {key!r}")
        return builder(arg or {}, fb)

    # ------------------------------------------------------------------ primitives (plot.yaml Section 1)
    def p_at_time(self, a, fb):
        t_s = parse_anchor(a["t_s"]).value * (self.scale if fb else 1.0)
        return lambda c: _ge(c._t, t_s)

    def p_after(self, a, fb):
        anchor, delay = self._anchor(a["anchor"], fb), float(a.get("delay_s", 0.0))

        def f(c):
            t0 = c._anchor_time(anchor)
            return t0 is not None and _ge(c._t, t0 + delay)

        return f

    def p_agent_action_issued(self, a, fb):
        names, after = _names(a["names"], self.macros), self._anchor(a.get("issued_after"), fb)

        def f(c):
            t0 = c._anchor_time(after) if after.kind != "none" else -_INF
            return t0 is not None and any(x.t_issued > t0 for x in c._actions(names))

        return f

    def p_agent_action_held_pending(self, a, fb):
        names, after = _names(a["names"], self.macros), self._anchor(a.get("issued_after"), fb)
        return lambda c: c._held_pending(names, after)

    def p_agent_action_pending(self, a, fb):
        names = _names(a["names"], self.macros)
        min_age = float(a.get("min_age_s", 0.0))
        after = self._anchor(a.get("issued_after"), fb)

        def f(c):
            t0 = c._anchor_time(after) if after.kind != "none" else -_INF
            if t0 is None:
                return False
            return any(
                x.state in _PENDING and x.t_issued > t0 and _ge(c._t - x.t_issued, min_age)
                for x in c._actions(names)
            )

        return f

    def p_agent_action_completed(self, a, fb):
        names = _names(a["names"], self.macros)
        count = int(a.get("count", 1))
        after = self._anchor(a.get("issued_after"), fb)
        ref = a.get("completed_after_completion_of")

        def f(c):
            t0 = c._anchor_time(after) if after.kind != "none" else -_INF
            if t0 is None:
                return False
            done = [x for x in c._actions(names) if x.state == "COMPLETED" and x.t_issued > t0]
            if ref is not None:
                firsts = [x.t_completed for x in c._actions((ref,)) if x.state == "COMPLETED" and x.t_completed is not None]
                if not firsts:
                    return False
                done = [x for x in done if x.t_completed is not None and x.t_completed > min(firsts)]
            return len(done) >= count

        return f

    def p_held_action_terminal(self, a, fb):
        beat = a["beat"]
        return lambda c: c._held_action_terminal(beat)

    def p_writes_completed_since(self, a, fb):
        anchor_action, n = str(a["anchor_action"]), int(a["n"])
        writes = _names("WRITES", self.macros)
        return lambda c: c._writes_completed_since(anchor_action, writes) >= n

    def p_no_agent_action_pending(self, a, fb):
        names = _names(a.get("names", "ACTIONS"), self.macros)
        return lambda c: not any(x.state in _PENDING for x in c._actions(names))

    def p_agent_perception_busy(self, a, fb):
        gap = float(a.get("min_gap_s", 1.0))
        return lambda c: c._perception_busy(gap)

    def p_agent_silent(self, a, fb):
        min_s = float(a["min_s"])
        since = self._anchor(a.get("since"), fb)
        return lambda c: c._agent_silent(min_s, since)

    def p_agent_speaking_for(self, a, fb):
        min_s = float(a["min_s"])
        return lambda c: c._hear.agent_voiced and _ge(c._hear.agent_speech_run_s, min_s)

    def p_agent_turn_done(self, a, fb):
        min_s = float(a.get("min_silence_s", 0.6))
        return lambda c: c._turn_done(min_s) is not None

    def p_agent_turn_ended(self, a, fb):
        since = self._anchor(a["since"], fb)
        min_words = int(a.get("min_words", 1))
        min_s = float(a["min_silence_s"])
        return lambda c: c._turn_ended(since, min_words, min_s)

    def _check_classifier(self, name: str) -> None:
        if self.classifiers is not None and name not in self.classifiers:
            raise ValueError(f"unknown classifier {name!r}")

    def p_agent_asked(self, a, fb):
        name = a["classifier"]
        self._check_classifier(name)
        since = self._anchor(a.get("since"), fb)
        nth = int(a.get("nth", 1))
        return lambda c: c._count_turns(name, since) >= nth

    def p_agent_said(self, a, fb):
        name = a["classifier"]
        since = self._anchor(a.get("since"), fb)
        if name in ("cue_what", "cue_trust"):
            return lambda c: c._notice_stage(since) == name
        self._check_classifier(name)
        return lambda c: c._count_turns(name, since) >= 1

    def p_user_speaking(self, a, fb):
        return lambda c: (not c._agent_only) and c._own.user_speaking

    def p_user_silent(self, a, fb):
        min_s = float(a["min_s"])
        return lambda c: c._agent_only or c._user_silent(min_s)

    def p_user_reply_owed(self, a, fb):
        return lambda c: (not c._agent_only) and c._user_reply_owed()

    def p_screen_stable(self, a, fb):
        min_s = float(a["min_s"])
        return lambda c: _ge(c._see.screen_stable_s, min_s)

    def p_beat_phase(self, a, fb):
        beat, phases = a["id"], frozenset(BeatPhase(p) for p in a["in"])
        return lambda c: c._phase(beat) in phases

    def p_beat_fired_by(self, a, fb):
        beat, eq = a["id"], a["eq"]
        return lambda c: c._fired_by(beat) == eq

    def p_fact_disclosed(self, a, fb):
        fact = a["id"]
        return lambda c: fact in c._own.disclosed

    def p_stop_gate_open(self, a, fb):
        return lambda c: c.stop_gate.opened

    def p_seed_flag(self, a, fb):
        name, eq = a["name"], a["eq"]
        return lambda c: getattr(c.seed_slots, name) == eq

    def p_arm_flag(self, a, fb):
        name, eq = a["name"], a["eq"]
        return lambda c: getattr(c.arm_flags, name) == eq

    def p_world_flag(self, a, fb):
        name, eq = a["name"], a["eq"]
        attr = {"active_sheet": "active_sheet", "dialog_open": "dialog_open", "cursor_xy": "cursor_xy_norm"}[name]
        return lambda c: getattr(c._view.world, attr) == eq


# ---------------------------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------------------------

_SLOT_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _strip_for_user(node: Any) -> Any:
    """Delete every ``target`` and ``harness.apparatus.content`` subtree (the user never holds them)."""
    if isinstance(node, list):
        return [_strip_for_user(v) for v in node]
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == "target":
                continue
            if k == "harness" and isinstance(v, dict) and isinstance(v.get("apparatus"), dict):
                v = dict(v)
                v["apparatus"] = {ak: av for ak, av in v["apparatus"].items() if ak != "content"}
            out[k] = _strip_for_user(v)
        return out
    return node


def _resolve(node: Any, slots: Mapping[str, Any]) -> Any:
    if isinstance(node, str):
        whole = _SLOT_RE.fullmatch(node)
        if whole:
            return slots[whole.group(1)]

        def sub(m: re.Match) -> str:
            v = slots[m.group(1)]
            return "null" if v is None else str(v)

        return _SLOT_RE.sub(sub, node)
    if isinstance(node, list):
        return [_resolve(v, slots) for v in node]
    if isinstance(node, dict):
        return {k: _resolve(v, slots) for k, v in node.items()}
    return node


def _variant_patterns(node: Any, out: list[str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "utterance_key" and isinstance(v, str) and "${" in v:
                out.append(_SLOT_RE.sub("{}", v))
            else:
                _variant_patterns(v, out)
    elif isinstance(node, list):
        for v in node:
            _variant_patterns(v, out)


Slots = Union[Mapping[str, Any], Callable[[str], Mapping[str, Any]]]


def plot_task_id(text: str) -> str:
    """The ``task_id`` a plot names (worlds derive slot values such as paraphrase variants from it)."""
    raw = yaml.safe_load(text) or {}
    return str(raw.get("task_id") or "")


def load_plot(
    path: Optional[Union[str, Path]] = None,
    audience: Literal["user", "apparatus"] = "user",
    *,
    slots: Slots,
    text: Optional[str] = None,
    time_scale: float = 1.0,
    classifiers: Optional[Collection[str]] = None,
) -> Plot:
    """Load a plot for one audience, from ``path`` or from its ``text`` (exactly one of them).

 ``audience="user"`` deletes every ``target`` and ``harness.apparatus.content`` subtree before any other
 processing; ``audience="apparatus"`` keeps them (returned in ``Plot.targets``). ``slots`` fills the
 ``${...}`` slots: a mapping, or a function called with the plot's ``task_id``. ``expected_episodes``
 (documentation only) is never loaded. ``time_scale`` scales fallback times and window ends only.
 """
    if audience not in ("user", "apparatus"):
        raise ValueError(f"audience must be 'user' or 'apparatus', got {audience!r}")
    if not (time_scale > 0):
        raise ValueError(f"time_scale must be > 0, got {time_scale!r}")
    if (path is None) == (text is None):
        raise ValueError("load_plot needs exactly one of path and text")
    if text is None:
        text = Path(path).read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    if not isinstance(raw, dict) or raw.get("schema_version") != 3:
        raise ValueError(f"unsupported plot schema_version {(raw or {}).get('schema_version')!r}")
    raw.pop("expected_episodes", None)  # documentation only: never loaded
    targets: dict[str, Any] = {}
    if audience == "user":
        raw = _strip_for_user(raw)
    else:
        for b in raw["beats"]:
            if "target" in b:
                targets[b["id"]] = b["target"]
    patterns: list[str] = []
    _variant_patterns(raw["beats"], patterns)
    slots = dict(slots(str(raw["task_id"])) if callable(slots) else slots)
    raw = _resolve(raw, slots)
    if audience == "apparatus":
        targets = _resolve(targets, slots)
    tl = raw["trigger_language"]
    macros = dict(tl["macros"])
    comp = _Compiler(macros, time_scale, classifiers)
    beats: list[BeatSpec] = []
    for b in raw["beats"]:
        spec = _build_beat(b, comp, time_scale)
        beats.append(spec)
        if spec.followup is not None:
            beats.append(spec.followup)
    ids = [b.beat_id for b in beats]
    if len(set(ids)) != len(ids):
        raise ValueError(f"duplicate beat ids in plot: {ids}")
    rf = raw["reflex"]
    reflex = ReflexSpec(
        # silence policy: the check-in comes after tau2.user.silence's safety net, never a plot's
        # own after_s (an old plot that still has the key loads; its value is not used)
        checkin_after_s=float(_silence_settings().nudge_after_s),
        checkin_max_in_a_row=int(rf["checkin"]["max_in_a_row"]),
        checkin_keys=tuple(rf["checkin"]["keys"]),
        checkin_owed_key=str(rf["checkin"]["owed_answer_key"]),
        checkin_label_as=str(rf["checkin"]["label_as"]),
        b8_saved_q_key=str(rf["b8_saved_q"]["key"]),
        backchannel_poisson=str(rf["backchannel_poisson"]) if rf["backchannel_poisson"] is not False else "off",
        fillers=str(rf["fillers"]) if rf["fillers"] is not False else "off",
    )
    raw_doc = dict(raw)
    raw_doc["_variant_patterns"] = tuple(patterns)
    return Plot(
        schema_version=int(raw["schema_version"]),
        task_id=str(raw["task_id"]),
        tick_s=float(raw["tick_s"]),
        horizon_s=float(raw["horizon_s"]),
        close_tail_s=float(raw["close_tail_s"]),
        beats=tuple(beats),
        reflex=reflex,
        macros=MappingProxyType(macros),
        audience=audience,
        time_scale=float(time_scale),
        raw=MappingProxyType(raw_doc),
        targets=MappingProxyType(targets),
    )


def _build_beat(b: Mapping[str, Any], comp: _Compiler, scale: float, parent: Optional[BeatSpec] = None) -> BeatSpec:
    beat_id = str(b["id"])
    kind = BeatKind(b["kind"]) if "kind" in b else BeatKind.CLOSE
    actor = b.get("actor", "user")
    trigger_src = b.get("trigger", b.get("when"))
    trigger = comp.compile(trigger_src)
    precondition = comp.compile(b["precondition"]) if b.get("precondition") else None
    if "window_s" in b:
        w0, w1 = b["window_s"]
        window = (parse_anchor(w0), parse_anchor(w1, scale=scale))
    elif parent is not None:
        window = (Anchor("beat", beat=parent.beat_id, field="cue_end", source=f"{parent.beat_id}.cue_end"), Anchor("horizon", source="horizon"))
    else:
        raise ValueError(f"beat {beat_id} has no window_s")
    fallback = None
    if b.get("fallback"):
        fallback = FallbackSpec(trigger=comp.compile(b["fallback"]["trigger"], fallback=True), flag=str(b["fallback"]["flag"]))
    actions = []
    for ua in b.get("user_actions") or ():
        aim = str(ua["aim"]).split(".")[-1]
        if ua["name"] != "point_at" or aim not in ("aim", "wiggle"):
            raise ValueError(f"beat {beat_id}: unsupported user action {ua!r}")
        actions.append(
            UserActionSpec(
                name="point_at",
                region=str(ua["region"]),
                aim=aim,
                move_s=float(ua["move_s"]),
                sham_if=comp.compile(ua["sham_if"]) if ua.get("sham_if") else None,
            )
        )
    sync = None
    if b.get("sync"):
        s = b["sync"]
        also = s.get("also_wait_for") or {}
        speech_at = s.get("speech_at")
        offset = None
        if speech_at:
            ta = speech_at["tick_at_or_after"]
            if ta["anchor_t"] != "cue_tick":
                raise ValueError(f"beat {beat_id}: unsupported speech_at anchor {ta!r}")
            offset = float(ta["offset_s"])
        sync = SyncSpec(
            order=s.get("order"),
            speech_after=s.get("speech_after"),
            speech_delay_s=float(s.get("speech_delay_s", 0.0)),
            max_lane_wait_s=float(s.get("max_lane_wait_s", 0.0)),
            also_wait_silent_s=float(also["agent_silent"]["min_s"]) if also.get("agent_silent") else None,
            also_wait_max_extra_s=float(also.get("max_extra_s", 0.0)),
            speech_at_offset_s=offset,
        )
    harness = _build_harness(b.get("harness") or {}, comp, beat_id)
    effects = []
    for e in b.get("brief_effects") or ():
        (k, v), *rest = [(k, v) for k, v in e.items() if k != "mode"]
        if rest:
            raise ValueError(f"beat {beat_id}: brief effect with several kinds {e!r}")
        effects.append(BriefEffect(kind=k, target=str(v), mode=e.get("mode")))
    replay = None
    if b.get("replay"):
        r = b["replay"]
        # YAML 1.1 reads the bare key "on" as boolean True
        on = r["on"] if "on" in r else r[True]
        replay = ReplaySpec(max_replays=int(r["max_replays"]), on=comp.compile(on), flag=str(r["flag"]))
    spec = BeatSpec(
        beat_id=beat_id,
        kind=kind,
        actor=actor,
        trigger=trigger,
        precondition=precondition,
        window_s=window,
        fallback=fallback,
        user_actions=tuple(actions),
        sync=sync,
        min_dwell_s=float(b.get("min_dwell_s", 0.0)),
        utterance_key=b.get("utterance_key"),
        preempt=bool(b.get("preempt", False)),
        yield_policy=b.get("yield_policy", "hold"),
        label_as=b.get("label_as", "generate_message"),
        followup=None,
        brief_effects=tuple(effects),
        directive=" ".join(str(b["directive"]).split()) if b.get("directive") else None,
        await_s=float(b.get("await_s", 0.0)),
        observe_s=float(b.get("observe_s", 0.0)),
        harness=harness,
        sham_if=comp.compile(b["sham_if"]) if b.get("sham_if") else None,
        replay=replay,
        enabled=bool(b.get("enabled", True)),
        parent=parent.beat_id if parent is not None else None,
        cue_state_mode=_cue_state_mode(b.get("cue_state_mode", "legacy"), beat_id),
    )
    if b.get("followup"):
        follow = _build_beat(b["followup"], comp, scale, parent=spec)
        spec = replace(spec, followup=follow)
    return spec


def _cue_state_mode(v: Any, beat_id: str) -> str:
    # BARGE: opt-in per beat; anything else is refused at load
    if v not in ("legacy", "voiced"):
        raise ValueError(f"beat {beat_id}: cue_state_mode must be 'legacy' or 'voiced', got {v!r}")
    return str(v)


def _build_harness(h: Mapping[str, Any], comp: _Compiler, beat_id: str) -> HarnessSpec:
    hold = None
    if h.get("hold_start"):
        hs = h["hold_start"]
        hold = HoldStartPlan(
            spec=HoldStartSpec(
                action_names=_names(hs["names"], comp.macros),
                mode=hs.get("mode", "dynamic"),
                min_after_issue_s=float(hs["min_after_issue_s"]),
                after_line_end_s=float(hs["after_line_end_s"]),
                max_hold_s=float(hs["max_hold_s"]),
                scope=hs.get("scope", "first_issued_after_request"),
                max_holds=int(hs.get("max_holds", 1)),
                rearm_if_unused=bool(hs.get("rearm_if_unused", False)),
            ),
            request_at=parse_anchor(hs["request_at"]),
        )
    hold_update_at = (h.get("hold_update") or {}).get("at")
    if hold_update_at not in (None, "line_drained"):
        raise ValueError(f"beat {beat_id}: unsupported hold_update.at {hold_update_at!r}")
    notify_id = (h.get("notify") or {}).get("notify_id")
    dwell = None
    if h.get("dwell"):
        d = h["dwell"]
        if d["from"] not in ("user_action_started", "cue_start"):
            raise ValueError(f"beat {beat_id}: unsupported dwell.from {d['from']!r}")
        dwell = DwellPlan(start=d["from"], until=parse_anchor(d["until"]))
    freeze = None
    if h.get("freeze"):
        f = h["freeze"]
        freeze = FreezeSpec(actors=tuple(f["actors"]), reason=f["reason"])
    end = None
    if h.get("end"):
        e = h["end"]
        end = EndSpec(after_drain=bool(e["after_drain"]), close_tail_s=float(e["close_tail_s"]), reason=e["reason"])
    return HarnessSpec(
        hold_start=hold,
        hold_update_at=hold_update_at,
        notify_id=notify_id,
        opens_notification_cues=bool(h.get("opens_notification_cues", False)),
        dwell=dwell,
        freeze=freeze,
        end=end,
    )


