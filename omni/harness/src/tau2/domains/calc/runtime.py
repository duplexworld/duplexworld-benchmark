# CalcRuntime, the calc FullDuplexHooks: pre-loop P1 to P8, per-tick S0 to S8, end_episode and abort (C-1, C-19, C-20)
"""``CalcRuntime``: one per episode; owns the apparatus and implements ``FullDuplexHooks`` (harness C-1).

Lifecycle (CHANGES_TAUVOICE Section 2.1). The builder (``runner/build_calc.py``) constructs every part
(BUILD B1 to B11, nothing started), builds ``CalcRuntime(cfg,...)``, calls ``check_required()`` (B8,
fails closed), then ``CalcFullDuplexOrchestrator(..., hooks=runtime)`` (B12, which calls
``attach``). The orchestrator's ``initialize()`` calls ``preloop(stage)`` for P1 to P8 and ``tick0``;
the hooked tick calls the six hook methods (Section 2.2 S0 to S8); ``_finalize`` calls
``end_episode()`` (C-20); any pre-loop or loop failure calls ``abort(stage, error)`` (C-19,
idempotent, never raises). The artifact finalizer calls ``finalize_record(outcome)`` after grading
(``outcome.json`` then ``MANIFEST.sha256`` then ``run_meta.json`` last, I-13).

Per tick (Section 2.2):

- ``begin_tick`` (S0 to S2): ``t0``, ``pacer.begin``; ``inbox.drain(t0)``: events to ``events.jsonl``,
 final lane records to ``actions.jsonl``, post-action rows to ``state/snapshots.jsonl``, acks,
 activity, first-sent anchors, Gemini usage to the budget; the ``TriggerView``; user frames;
 ``user.observe_harness``; the user's input chunk replaced by ``sanitize_for_user``.
- ``route_user_chunk`` (S4): ShamGate, ``ui_actions`` to the lane (actor USER), harness requests,
 the stop stamp, user events and view records, the cue-wire schedule (C-28).
- ``agent_kwargs`` (S5): one ``sender.decide`` for the newest undecided slot boundary at or before
 ``t0``; ``{"video_frames": [f] or [], "deadline_mono": deadline_k}``.
- ``record_agent_chunk`` (S6): keeps the TickResult fields (``raw_data``).
- ``end_tick`` (S7): ``tick.agent_tool_results`` from drained ``tool_result_sent`` only (RV1 #13),
 the audio index, pending hold updates, ``cue_wire``, probe and apparatus ticks, the row.
- ``termination`` (S8): ``CalcTermination.check``, first reason wins (C-19).

Threads (Section 2.4): every hook runs on the loop thread and does no network I/O, no encode or
decode, no LLM or TTS call and no sleep (I-10); the only file writes are the RunLogger and
AudioIndex appends, everything else goes through the ArtifactWriter queue.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import math
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import yaml
from loguru import logger

from tau2.data_model.message import AssistantMessage, Tick, ToolMessage, UserMessage
from tau2.data_model.simulation import TerminationReason
from tau2.domains.calc import interfaces as calc_if
from tau2.domains.calc.config import (
    dump_config_used,
    env_names_set,
    required_wall_timeout_s,
)
from tau2.domains.calc.environment import seed_record, user_seed_slots
from tau2.domains.calc.errors import FATAL_STAGES, CalcPreloopError
from tau2.domains.calc.runlog import to_jsonable
from tau2.orchestrator.action_executor import (
    ActionRecord,
    ActionState,
    Actor,
    record_from_ui_action,
)
from tau2.orchestrator.calc_clock import assert_pausable, rebase_stamp
from tau2.orchestrator.calc_inbox import drained_summary
from tau2.orchestrator.calc_orchestrator import (
    AdapterActivity,
    CalcTermination,
    HarnessRequestExecutor,
    ShamGate,
    TriggerViewBuilder,
    sanitize_for_user,
)
from tau2.orchestrator.calc_types import TriggerView, UIAction

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig
    from tau2.orchestrator.calc_inbox import InboxItem
    from tau2.orchestrator.calc_orchestrator import CalcFullDuplexOrchestrator

__all__ = [
    "CalcRuntime",
    "AbortReport",
    "runtime_for",
    "PRELOOP_STEPS",
    "PLOT_PLAN_FILE",
    "INFRA_GATE_FILE",
    "CONFIG_USED_FILE",
    "DEPLOYMENT_FILE",
    "OUTCOME_FILE",
    "SNAPSHOTS_FILE",
    "PLOT_LOG_FILE",
    "PRE_POSTCONFIG_FILE",
    "result_relpath",
]

PLOT_PLAN_FILE = "plot_plan.json"
INFRA_GATE_FILE = "infra_gate.json"
CONFIG_USED_FILE = "config_used.json"
DEPLOYMENT_FILE = "deployment.json"
DECISIONS_FILE = "decisions.json"
USER_TTS_ALIGNMENTS_FILE = "audio/user_tts_alignments.jsonl"
USER_TTS_ALIGNMENT_KIND = "user_tts_alignment"
OUTCOME_FILE = "outcome.json"
SNAPSHOTS_FILE = "state/snapshots.jsonl"
PLOT_LOG_FILE = "plot_log.json"
PRE_POSTCONFIG_FILE = "result/pre_postconfig.xlsx"


def result_relpath(cfg: Any) -> str:
    """Where the record keeps the file the VM saved: ``result/<desktop.result_file>``."""
    name = cfg.call.desktop_value("result_file")
    if not name:
        raise CalcPreloopError("B8", "infra_gate_failed", detail="world.yaml desktop.result_file is not set")
    return f"result/{name}"


# preloop() steps; "P6_rtt" runs inside stage P6 after the agent connected
PRELOOP_STEPS: tuple[str, ...] = (
    "P1",
    "P2",
    "P3",
    "P4",
    "P5",
    "P6",
    "P6_rtt",
    "P7",
    "P8",
)

_FINAL_AGENT_STATES = frozenset(
    {ActionState.CANCELLED, ActionState.CANCEL_LATE, ActionState.ORPHANED}
)
_RECORD_STAMPS = (
    "t_issued",
    "t_submitted",
    "held_until",
    "t_started",
    "t_completed",
    "t_cancel_requested",
    "t_result_sent",
)
_EPS = 1e-9
# slice 6: a scenario task re-locates its regions this often (B14: every 3 s, besides after each change)
WORLD_REGION_PERIOD_S = 3.0

_RUNTIMES: dict[str, "CalcRuntime"] = {}
_RUNTIMES_LOCK = threading.Lock()


def runtime_for(simulation_id: str) -> Optional["CalcRuntime"]:
    """The live ``CalcRuntime`` of a simulation id (for the artifact finalizer), or None."""
    with _RUNTIMES_LOCK:
        return _RUNTIMES.get(str(simulation_id))


def _payload(item: Any) -> Mapping[str, Any]:
    p = getattr(item, "payload", None)
    return p if isinstance(p, Mapping) else {}


def _save_content_keys(
    cfg: Any, seed: str, pre: Any, res: Any
) -> dict[str, Optional[str]]:
    """Content keys (``xlsx_content.content_key``) of the pre-postconfig file, the result and the seed
 input, each None when absent or unreadable (CF4)."""
    from tau2.domains.calc.xlsx_content import content_key_or_none

    inp = cfg.resolve_path(str(seed_record(seed, call=cfg.call).get("input", "")))
    as_bytes = lambda b: bytes(b) if isinstance(b, (bytes, bytearray)) else None  # noqa: E731
    return {
        "pre": content_key_or_none(as_bytes(pre)),
        "result": content_key_or_none(as_bytes(res)),
        "input": content_key_or_none(inp if inp.is_file() else None),
    }



def _agent_saves(lane: Any) -> int:
    """How many save_workbook calls of the agent completed on the lane (0 when the lane keeps no records)."""
    records = getattr(lane, "records", None)
    if not callable(records):
        return 0
    n = 0
    for r in records():
        actor = getattr(getattr(r, "actor", None), "name", getattr(r, "actor", None))
        state = getattr(getattr(r, "state", None), "name", getattr(r, "state", None))
        # calc_save: ComputerUseWorld's save tool (a name no calc_ops world uses)
        if str(actor).upper() == "AGENT" and getattr(r, "name", None) in ("save_workbook", "calc_save") \
                and str(state).upper() == "COMPLETED":
            n += 1
    return n

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> Optional[str]:
    try:
        return _sha256(Path(path).read_bytes())
    except OSError:
        return None


def _utc_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _state_name(state: Any) -> str:
    return str(getattr(state, "value", state))


@dataclass(frozen=True)
class AbortReport:
    """What ``CalcRuntime.abort`` did (C-19). ``status`` goes to ``run_meta.json`` and ``CalcPreloopError``."""

    stage: str
    status: str
    error: Optional[str]
    steps: tuple[dict[str, Any], ...]
    run_meta: Optional[dict[str, Any]]


@dataclass
class _TickCtx:
    """Per-tick context passed between the hooks of one tick."""

    orch: Any
    k: int
    t0: float
    deadline: float
    pace: Any
    view: Optional[TriggerView] = None
    user_frames: tuple = ()
    drained: dict[str, Any] = field(default_factory=dict)
    user_pcm: Optional[bytes] = None
    desktop_pcm: Optional[bytes] = None  # the desktop sound mixed into the agent's input this tick
    # every sound added to the agent's input this tick (summed, recorded as added_16k), which
    # sources added it, and the input exactly as sent after all mixes (agent_input_16k); set by _add_to_agent_input
    added_pcm: Optional[bytes] = None
    added_sources: list[str] = field(default_factory=list)
    input_pcm: Optional[bytes] = None
    lab_room_pcm: Optional[bytes] = None  # the lab room this tick (None: nothing played)
    results_sent: list[tuple[float, dict[str, Any]]] = field(default_factory=list)
    ui_rows: list[dict[str, Any]] = field(default_factory=list)
    user_row: dict[str, Any] = field(default_factory=dict)
    user_chunk: Optional[UserMessage] = None
    frame_row: Optional[dict[str, Any]] = None
    video_frames: list[Any] = field(default_factory=list)
    agent_chunk: Optional[AssistantMessage] = None
    tick_result: dict[str, Any] = field(default_factory=dict)
    probe_in_flight: Optional[bool] = None
    late: list[int] = field(default_factory=list)
    n_events: int = 0


class CalcRuntime:
    """The calc episode runtime and ``FullDuplexHooks`` implementation (harness C-1, C-19, C-20).

 Constructor arguments are the parts the builder made (Section 2.1 BUILD). Required: ``cfg``
 (``CalcConfig``), ``task_id``, ``seed``, ``simulation_id``, ``calc_dir``, ``sidecar`` (from
 ``environment.get_sidecar``), ``sidecar_used_path`` (``vm.lease.write_sidecar_used``), ``clock``,
 ``inbox`` (``HarnessInbox``), ``logger`` (``RunLogger``), ``writer`` (``ArtifactWriter``),
 ``audio_index`` (``AudioIndex``), ``pacer``, ``lane`` (``InputLane``), ``vm`` (``VMClient``),
 ``lease`` (``VMLease``), ``reader`` (``VMReader``), ``geometry`` (``GeometryService``),
 ``capturer`` (``ScreenCapturer``), ``ring`` (``FrameRing``), ``probe`` (``StateProbe``),
 ``apparatus`` (``Apparatus``), ``regions`` (``RegionResolver``), ``budget`` (``BudgetGate``),
 ``validity`` (``Validity``), ``adapter`` (``CalcGeminiAdapter``), ``router``
 (``HostToolRouter``), ``selector`` (``UserFrameSelector``), ``agent_setup`` (``AgentSetup``).
 Required by the agent setup: ``sender`` (with frames), ``perception`` (with perception tools).
 Optional: ``plot`` (``load_plot(audience="apparatus")``; loaded from the call when None),
 ``snapshot_seq`` (the ``SnapshotSeq`` shared with the probe), ``trial_seed``,
 ``seed_notification`` (read from the seed table when None), ``region_specs`` (the seed's ``regions``,
 else the call's ``brief.yaml`` ``pointable_regions``), ``infra_gate`` and ``rtt_gate``
 (objects with ``run``; ``InfraGate(cfg)`` and ``RttGate(cfg,...)`` when None), ``infra_probes``
 (``{"live_probe", "luna_probe", "tts_probe"}`` callables for ``InfraGate.run``).
 """

    def __init__(
        self,
        cfg: "CalcConfig",
        *,
        task_id: str,
        seed: str,
        simulation_id: str,
        calc_dir: Path | str,
        sidecar: Mapping[str, Any],
        sidecar_used_path: Path | str,
        clock: Any,
        inbox: Any,
        logger: Any,
        writer: Any,
        audio_index: Any,
        pacer: Any,
        lane: Any,
        vm: Any,
        lease: Any,
        reader: Any,
        geometry: Any,
        capturer: Any,
        ring: Any,
        probe: Any,
        apparatus: Any,
        regions: Any,
        budget: Any,
        validity: Any,
        adapter: Any,
        router: Any,
        selector: Any,
        agent_setup: Any,
        sender: Any = None,
        perception: Any = None,
        keyframes: Any = None,
        plot: Any = None,
        snapshot_seq: Any = None,
        trial_seed: Optional[int] = None,
        seed_notification: Optional[bool] = None,
        region_specs: Optional[Mapping[str, Any]] = None,
        infra_gate: Any = None,
        rtt_gate: Any = None,
        infra_probes: Optional[Mapping[str, Callable[[], Any]]] = None,
        desktop_audio_opener: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.cfg = cfg
        c = cfg.calc
        self.task_id = str(task_id)
        self.seed = str(seed)
        self.simulation_id = str(simulation_id)
        self.calc_dir = Path(calc_dir)
        self.sidecar: Mapping[str, Any] = sidecar
        self.sidecar_used_path = Path(sidecar_used_path)
        self.trial_seed = trial_seed
        # InfraGateRuntime attribute names (gates.InfraGateRuntime)
        self.clock = clock
        self.sink = inbox
        self.capturer = capturer
        self.ring = ring
        self.geometry = geometry
        self.apparatus = apparatus
        self.reset_report: Any = None
        # the rest of the episode parts
        self.inbox = inbox
        self.logger = logger
        self.writer = writer
        self.audio_index = audio_index
        self.pacer = pacer
        self.lane = lane
        self.vm = vm
        self.lease = lease
        self.reader = reader
        self.probe = probe
        self.regions = regions
        self.budget = budget
        self.validity = validity
        self.adapter = adapter
        self.router = router
        self.selector = selector
        self.agent_setup = agent_setup
        self.sender = sender
        self.perception = perception
        self.keyframes = keyframes
        if snapshot_seq is None:
            from tau2.domains.calc.state_probe import SnapshotSeq

            snapshot_seq = SnapshotSeq()
        self.snapshot_seq = snapshot_seq
        self._infra_gate = infra_gate
        self._rtt_gate = rtt_gate
        self._infra_probes = dict(infra_probes or {})
        # the seed's graded ranges reach every calc_ops state_after (blocker b; seeds without them change nothing)
        self.graded_ranges = self._apply_graded_ranges()
        self.chart_ops = self._apply_chart_ops()  # ComputerUseWorld charts (False for CalcWorld)
        self.seed_notification = (
            bool(seed_record(self.seed, call=self.cfg.call)["notification"])
            if seed_notification is None
            else bool(seed_notification)
        )
        self.plot = plot if plot is not None else self._load_plot()
        self._region_specs = (
            dict(region_specs)
            if region_specs is not None
            else self._load_region_specs()
        )
        self.label: str = cfg.call.label
        self.result_file = result_relpath(cfg)
        self._pointer_beat: Optional[str] = cfg.call.desktop_value("pointer_beat")
        self.lag = int(c.run.participant_lag_ticks)
        self.tick_s = float(c.run.tick_s)

        # loop-owned components (Section 1 component table: orchestrator/calc_orchestrator.py)
        self._agent_tool_calls = 0  # agent tool calls ended so far, against run.max_agent_tool_calls
        self._agent_tool_call_cap: Optional[int] = c.run.max_agent_tool_calls
        self.calc_termination = CalcTermination(
            horizon_s=c.run.horizon_s,
            tick_s=c.run.tick_s,
            max_ticks_margin=c.run.max_ticks_margin,
        )
        self.sham = ShamGate(cfg.call.setting("sham"), self.seed_notification, logger)
        from tau2.voice.audio_native.gemini.frame_sender import FirstSentAnchors

        self.anchors = FirstSentAnchors()
        self.activity = AdapterActivity()
        action_tools = getattr(agent_setup, "action_tools", None)
        self.builder = TriggerViewBuilder(action_tools=action_tools, clock=clock)
        self.executor = HarnessRequestExecutor(
            lane,
            apparatus,
            sender,
            self.calc_termination,
            self.sham,
            audio_index,
            logger,
            plot=self.plot,
            participant_lag_ticks=self.lag,
            action_tools=action_tools,
            validity=validity,
            anchors=self.anchors,
            tick_s=self.tick_s,
        )

        # episode state
        self.orch: Any = None
        self.clock_owners: Optional[dict[str, Any]] = None
        self.stages_done: list[str] = []
        self._started_iso: Optional[str] = None
        self._config_sha: Optional[str] = None
        self._infra_report: Any = None
        self._infra_json: Optional[dict[str, Any]] = None
        self._rtt_report: Any = None
        self._user_regions: dict[str, Any] = {}
        self._regions_epoch_pushed: Optional[int] = None
        self._screen_wh: Optional[tuple[int, int]] = None
        self._plot_plan: Optional[dict[str, Any]] = None
        self._deployment: dict[str, Any] = {}
        self._ctx: Optional[_TickCtx] = None
        self._deferred: dict[str, ActionRecord] = {}
        self._written: set[str] = set()
        self._server_epoch = 0
        self._last_capture: Optional[tuple[int, float]] = None
        self._cue_pending: dict[str, dict[str, Any]] = {}
        self._cue_wire_due: list[dict[str, Any]] = []
        self._pointer_anchored = False
        self._last_slot: Optional[int] = None
        self._loop_failure: Optional[str] = None
        self._extra_reasons: list[str] = []
        self._ended: Optional[dict[str, Any]] = None
        self._abort_report: Optional[AbortReport] = None
        self._final_meta: Optional[dict[str, Any]] = None
        self._released = False
        self._user_stopped = False
        self._agent_stopped = False
        self._status: Optional[str] = None
        self._timings: dict[str, Any] = {}
        # slice 9: a scenario task's start is built by the world's setup hook at P2 (its report and the disk
        # it names go into deployment.json); None for a seed table call
        self.scenario_task = bool((self.sidecar.get("calcworld") or {}).get("scenario_task"))
        self._setup_report: Optional[dict[str, Any]] = None
        self._vm_image: Optional[dict[str, Any]] = None
        # the VM's desktop sound (tau2.desktop.desktop_audio): opened at P5 when desktop.desktop_audio is on;
        # the opener maps the VM base URL to a DesktopAudio or None (tests pass a fake)
        self._desktop_audio_opener = desktop_audio_opener
        self.desktop_audio: Any = None
        self.noise_plan: Any = None  # tau2.desktop.noise_cues.NoisePlan, opened at P5
        self.lab_scene: Any = None  # the lab room (tau2.lab_bus), opened at P5 when LAB_SOUND=1
        self._lab_origin: Optional[float] = None
        self._noise_origin: Optional[float] = None
        self._desktop_synced = False
        self._desktop_stats: Optional[dict[str, Any]] = None
        with _RUNTIMES_LOCK:
            _RUNTIMES[self.simulation_id] = self

    # =========================================================================================
    # BUILD (B8, B12)
    # =========================================================================================
    def _load_plot(self) -> Any:
        """The call's plot for the apparatus (targets kept), its slots from the world's ``plot_slots`` hook
 (else the user's seed slots and the sham flags)."""
        from tau2.desktop.plot import load_plot
        from tau2.domains.calc.config import sham_flags

        call = self.cfg.call
        text, _ = call.user_file("plot.yaml")
        slots = user_seed_slots(self.seed, call=call)
        flags = sham_flags(self.cfg)
        hook = call.hook("plot_slots")
        if hook is not None:
            plot_slots = lambda task_id: hook(slots, flags, task_id)  # noqa: E731
        else:
            plot_slots = {**slots.as_dict(), "sham_pointer": flags.sham_pointer,
                          "sham_notification": flags.sham_notification}
        return load_plot(text=text, audience="apparatus", slots=plot_slots,
                         time_scale=self.cfg.calc.plot.time_scale)

    def _app_ops_pins(self) -> dict[str, Any]:
        """``{"app_ops": pins}`` for deployment.json when the world brings its own VM-side ops, else {}.
 Such a world's scorer also reads the scenario's id and number from it (ComputerUseWorld HARNESS_BRIDGE.md
 slice 8); calc_ops worlds get nothing, so their deployment.json is unchanged."""
        world = getattr(getattr(self.vm, "compiler", None), "world_ops", None)
        if world is None:
            return {}
        doc = getattr(self.cfg.call, "scenario_doc", None) or {}
        return {"app_ops": world.pins(), "scenario_id": doc.get("id", self.cfg.call.scenario),
                "scenario_number": doc.get("scenario")}

    def _stamp_t0_epoch(self) -> None:
        """For a world with its own VM-side ops: ``t0_epoch`` in deployment.json, the host's wall-clock time
 (epoch seconds) of episode time 0, so a scorer can place VM-side times (a sent mail's date) on the record's
 clock. Written once the clock has started (P8); a manual clock (tests) has no wall-clock origin."""
        world = getattr(getattr(self.vm, "compiler", None), "world_ops", None)
        if world is None or not getattr(self.clock, "owns_clock", False) or not self._deployment:
            return
        self._deployment["t0_epoch"] = time.time() - float(self.clock.now())
        self._put_json(DEPLOYMENT_FILE, self._deployment)

    def _world_collect(self) -> Optional[dict[str, Any]]:
        """``desktop.hooks.collect`` at the end of a call, while the VM is still up: the world fetches what
 its checks need into the record folder (ComputerUseWorld: ``post/collected/``). None when the world has no
 such hook (every calc_ops world). A failure is recorded by the caller's step, never raised to the call."""
        hook = self.cfg.call.world_hook("collect") if getattr(self.cfg.call, "scenario", None) is not None else None
        if hook is None:
            return None
        base = getattr(self.vm, "base_url", None)
        if not base:
            raise RuntimeError("the VM client has no base URL to collect from")
        import copy

        doc = copy.deepcopy(getattr(self.cfg.call, "scenario_doc", None) or {})
        got = hook(doc, str(self.calc_dir.resolve()), str(base))
        summary = dict(to_jsonable(got)) if isinstance(got, Mapping) else {"result": to_jsonable(got)}
        self._emit("world_collected", self._k_last(), self.clock.now(), **summary)
        return summary

    def _k_last(self) -> int:
        orch = self.orch
        return orch.ticks[-1].tick_id if orch is not None and orch.ticks else 0

    def _apply_graded_ranges(self) -> Optional[dict[str, str]]:
        """The seed's ``graded_ranges`` (seed table) go into every mutating calc_ops request (``args.graded``),
 so ``state_after`` covers the seed's graded block instead of calc_ops' fixed ranges. A seed without
 the key changes nothing."""
        graded = seed_record(self.seed, call=self.cfg.call).get("graded_ranges")
        if not graded:
            return None
        graded = {str(k): str(v) for k, v in dict(graded).items()}
        compiler = getattr(self.vm, "compiler", None)
        if compiler is not None and hasattr(compiler, "with_graded"):
            self.vm.compiler = compiler.with_graded(graded)
        return graded

    def _apply_chart_ops(self) -> bool:
        """The compiler accepts the chart ops when the call's agent action tools name any of them (a calc_ops
 copy with chart ops, ``vm.calc_ops.version``). A call without them changes nothing."""
        from tau2.domains.calc.vm.compiler import CHART_OPS

        tools = getattr(self.agent_setup, "action_tools", None) or ()
        if not set(tools) & CHART_OPS:
            return False
        compiler = getattr(self.vm, "compiler", None)
        if compiler is not None and hasattr(compiler, "with_chart_ops"):
            self.vm.compiler = compiler.with_chart_ops(True)
        return True

    def _load_region_specs(self) -> dict[str, Any]:
        """The seed's own pointable regions (seed table ``regions``), else the call's ``brief.yaml``
 ``pointable_regions``, else none. A scenario task's regions come from its user at P3
 (``_scenario_region_specs``)."""
        if bool(((getattr(self, "sidecar", None) or {}).get("calcworld") or {}).get("scenario_task")):
            return {}
        own = seed_record(self.seed, call=self.cfg.call).get("regions")
        if own:
            return dict(own)
        brief = self.cfg.call.user_file("brief.yaml", required=False)
        if brief is None:
            return {}
        return dict((yaml.safe_load(brief[0]) or {}).get("pointable_regions") or {})

    def check_required(self) -> None:
        """B8: every required part implements its interface and the formats agree (C-1, C-28).

 Raises:
 CalcPreloopError: stage B8, status ``infra_gate_failed``, listing every problem.
 """
        problems: list[str] = []
        required: list[tuple[str, Any, Any]] = [
            ("clock", self.clock, calc_if.EpisodeClock),
            ("pacer", self.pacer, calc_if.Pacer),
            ("inbox", self.inbox, calc_if.HarnessInbox),
            ("logger", self.logger, calc_if.RunLogger),
            ("writer", self.writer, calc_if.ArtifactWriter),
            ("lane", self.lane, calc_if.InputLane),
            ("vm", self.vm, calc_if.VMClient),
            ("lease", self.lease, calc_if.VMLease),
            ("reader", self.reader, calc_if.VMReader),
            ("geometry", self.geometry, calc_if.GeometryService),
            ("capturer", self.capturer, calc_if.ScreenCapturer),
            ("ring", self.ring, calc_if.FrameRing),
            ("probe", self.probe, calc_if.StateProbe),
            ("apparatus", self.apparatus, calc_if.Apparatus),
            ("regions", self.regions, calc_if.RegionResolver),
            ("budget", self.budget, calc_if.BudgetGate),
            ("router", self.router, calc_if.HostToolRouter),
        ]
        frames = bool(getattr(self.agent_setup, "frames_enabled", False))
        perception_tools = frozenset(getattr(self.agent_setup, "perception_tools", ()) or ())
        if frames:
            required.append(("sender", self.sender, calc_if.AgentFrameSender))
        elif self.sender is not None:
            problems.append(
                f"{self.label} has no frames but a frame sender was given"
            )
        if perception_tools:
            required.append(("perception", self.perception, calc_if.PerceptionExecutor))
        for name, part, proto in required:
            if part is None:
                problems.append(f"{name} is missing")
            elif not isinstance(part, proto):
                problems.append(
                    f"{name} ({type(part).__name__}) does not implement {proto.__name__}"
                )
        for name, part, attrs in (
            ("audio_index", self.audio_index, ("record_tick", "row", "open", "close")),
            ("selector", self.selector, ("select",)),
            (
                "validity",
                self.validity,
                ("observe_tick", "observe_action", "add", "evaluate"),
            ),
            ("adapter", self.adapter, ("close", "ping_rtt_ms", "reconnect_for_gate")),
        ):
            missing = [a for a in attrs if not callable(getattr(part, a, None))]
            if part is None or missing:
                problems.append(f"{name} lacks {missing or 'everything'}")
        if self.adapter is not None:
            if getattr(self.adapter, "is_bound", None) is not True:
                problems.append(
                    "adapter.bind(...) has not run (ADAPTER Section 2 step 4)"
                )
            want = int(self.cfg.calc.audio.bytes_per_tick)
            got = getattr(self.adapter, "bytes_per_tick", None)
            if got != want:
                problems.append(
                    f"adapter bytes_per_tick {got} != audio.bytes_per_tick {want}"
                )
            problems.extend(
                self._format_problems(
                    "adapter", getattr(self.adapter, "audio_format", None)
                )
            )
        if problems:
            raise CalcPreloopError(
                "B8", "infra_gate_failed", detail="; ".join(problems)
            )

    @staticmethod
    def _format_problems(name: str, fmt: Any) -> list[str]:
        from tau2.data_model.audio import AudioEncoding

        if fmt is None:
            return [f"{name} has no audio_format"]
        out = []
        if getattr(fmt, "encoding", None) != AudioEncoding.PCM_S16LE:
            out.append(
                f"{name} audio encoding {getattr(fmt, 'encoding', None)} is not PCM_S16LE (C-28)"
            )
        if getattr(fmt, "sample_rate", None) != 16000:
            out.append(
                f"{name} sample rate {getattr(fmt, 'sample_rate', None)} is not 16000 (C-28)"
            )
        return out

    def attach(self, orch: "CalcFullDuplexOrchestrator") -> None:
        """B12: bind the orchestrator; agent, adapter and user must agree on the wire format (C-28).

 Raises:
 CalcPreloopError: stage B12, a participant without the calc user interface or a format
 that disagrees with ``audio.bytes_per_tick``.
 """
        problems: list[str] = []
        want = int(self.cfg.calc.audio.bytes_per_tick)
        agent_bpt = getattr(orch.agent, "bytes_per_tick", None)
        if agent_bpt is not None and agent_bpt != want:
            problems.append(f"agent bytes_per_tick {agent_bpt} != {want}")
        if hasattr(orch.agent, "audio_format"):
            problems.extend(self._format_problems("agent", orch.agent.audio_format))
        user = orch.user
        for m in (
            "setup",
            "observe_harness",
            "take_harness_requests",
            "take_events",
            "take_view_records",
            "tick_row",
            "plot_log",
            "is_stop",
            "stop",
        ):
            if not callable(getattr(user, m, None)):
                problems.append(f"user lacks {m} (USER_SIM 4)")
        chunk = getattr(user, "chunk_size", None)
        if chunk is not None and int(chunk) * 2 != want:
            problems.append(
                f"user chunk_size {chunk} samples != {want // 2} (16 kHz PCM16, C-28)"
            )
        tick_s = getattr(orch, "tick_duration_seconds", None)
        if tick_s is not None and abs(float(tick_s) - self.tick_s) > _EPS:
            problems.append(
                f"orchestrator tick {tick_s} s != run.tick_s {self.tick_s} s"
            )
        if problems:
            raise CalcPreloopError(
                "B12", "infra_gate_failed", detail="; ".join(problems)
            )
        self.orch = orch

    # =========================================================================================
    # PRE-LOOP (P1 to P8)
    # =========================================================================================
    def preloop(self, step: str) -> Any:
        """Run one PRE-LOOP step (Section 2.1); the orchestrator sets its ``_stage`` first."""
        if step not in PRELOOP_STEPS:
            raise ValueError(
                f"unknown pre-loop step {step!r}; expected {PRELOOP_STEPS}"
            )
        if self.orch is None:
            raise RuntimeError("CalcRuntime.attach(orchestrator) has not run")
        out = getattr(self, f"_pre_{step.lower()}")()
        self.stages_done.append(step)
        return out

    def _emit(self, kind: str, tick: int, t: float, /, **payload: Any) -> int:
        return self.logger.emit(kind, tick, t, **payload)

    def _phase(self, phase: str, **extra: Any) -> None:
        self._emit("episode_phase", 0, self.clock.now(), phase=phase, **extra)

    def _put_json(self, rel: str, data: Mapping[str, Any]) -> None:
        self.writer.put(rel, dict(to_jsonable(dict(data))), "file")

    def _pre_p1(self) -> None:
        c = self.cfg.calc
        orch = self.orch
        self._started_iso = _utc_iso()
        self.logger.bind_loop_thread()
        self.inbox.bind_loop_thread()
        self._phase("P1")
        # C-19 wall timeout cross-check (RV1 #19): pre-loop time counts against --timeout
        need = required_wall_timeout_s(c)
        if c.run.wall_timeout_s < need - _EPS:
            raise CalcPreloopError(
                "P1",
                "infra_gate_failed",
                detail=f"run.wall_timeout_s {c.run.wall_timeout_s} < {need}",
            )
        if orch.timeout is None:
            orch.timeout = float(c.run.wall_timeout_s)
            logger.info(
                f"calc: no --timeout given; using run.wall_timeout_s = {orch.timeout} s"
            )
        elif orch.timeout < need - _EPS:
            raise CalcPreloopError(
                "P1",
                "infra_gate_failed",
                detail=f"--timeout {orch.timeout} s is below the C-19 sum {need} s",
            )
        if orch.max_steps * self.tick_s < c.run.horizon_s - _EPS:
            raise CalcPreloopError(
                "P1",
                "infra_gate_failed",
                detail=f"max_steps {orch.max_steps} x {self.tick_s} s is below run.horizon_s {c.run.horizon_s}",
            )
        logger.info(
            "calc: --max-errors is ignored; lane failures are not tau2 errors (C-7, C-19)"
        )
        world = getattr(getattr(self.vm, "compiler", None), "world_ops", None)
        jobs = getattr(world, "jobs", None) or {}
        if world is not None and float(jobs.get("max_s", math.inf)) <= c.run.horizon_s + _EPS:
            # the job bound is a safety net above the call, never a cap inside it
            raise CalcPreloopError(
                "P1",
                "infra_gate_failed",
                detail=f"desktop.app_ops.jobs.max_s {jobs.get('max_s')} is not above run.horizon_s {c.run.horizon_s}",
            )
        sweep = getattr(self.budget, "sweep_orphans", None)
        if callable(sweep):
            try:
                sweep()  # settle preauths whose process died before settling (F9)
            except Exception as e:  # noqa: BLE001 - the sweep never blocks an episode
                logger.error(f"calc budget: orphan sweep failed: {e!r}")
        self.budget.require_episode_preauthorisation()
        self.clock_owners = assert_pausable(
            self.clock, self.adapter, self.vm, orch.user
        )

    def _pre_p2(self) -> list[Any]:
        c = self.cfg.calc
        self._phase("P2")
        report = self.lease.reset(str(self.sidecar_used_path))
        self.reset_report = report
        self.vm.bind(report.base_url)
        set_clock = getattr(self.vm, "set_clock", None)
        if callable(set_clock):
            # pre-P8 stamps land in the clock's pre-start frame and are rebased at P8 (C-3, I-11)
            set_clock(self.clock.now)
        remaining = self._intercept_osworld_setup()
        if self.scenario_task:  # slice 9: the world builds the scenario's start on the fresh VM
            self._world_setup(report.base_url)
        healed = self._ping_and_heal()
        self._read_vm_image()  # which disk and clock (nothing for calc_ops worlds)
        cw = self.sidecar.get("calcworld") or {}
        want = seed_record(self.seed, call=self.cfg.call)["input_sha256"]
        got = None
        if cw.get("file") or not self.scenario_task:  # a scenario task may start from no file
            data = self.vm.get_file(str(cw["file"]), c.vm.timeouts.file_s)
            got = _sha256(data)
            if got != want:
                raise CalcPreloopError(
                    "P2",
                    "infra_gate_failed",
                    detail=f"input sha256 {got} != the seed table's {want}",
                )
        self._phase(
            "P2_done",
            base_url=report.base_url,
            marker_absent=getattr(report, "marker_absent", None),
            setup_ok=getattr(report, "setup_ok", None),
            healed=healed,
            input_sha256=got,
        )
        return remaining

    def _world_setup(self, base_url: str) -> None:
        """Slice 9: ``desktop.scenario_tasks.setup`` builds the scenario's start (files, sites, mail, app ops,
 windows, front) on the VM the reset just gave; its report is kept for deployment.json and a failed setup
 fails the call closed at P2, naming the step."""
        hook = self.cfg.call.scenario_task_hook("setup")
        if hook is None:
            raise CalcPreloopError("P2", "infra_gate_failed", detail="a scenario task needs desktop.scenario_tasks.setup")
        import copy as _copy

        t0 = time.monotonic()
        try:
            got = hook(_copy.deepcopy(self.cfg.call.scenario_doc), str(base_url))
        except Exception as e:  # noqa: BLE001 - recorded as the P2 failure
            raise CalcPreloopError("P2", "infra_gate_failed", detail=f"world setup raised {type(e).__name__}: {e}") from e
        rep = dict(to_jsonable(got)) if isinstance(got, Mapping) else {"ok": False, "result": to_jsonable(got)}
        self._setup_report = rep
        self._put_json("world_setup.json", rep)
        self._phase("P2_world_setup", ok=rep.get("ok"), s=round(time.monotonic() - t0, 2),
                    image=rep.get("image"), clock_offset=rep.get("clock_offset"))
        if not rep.get("ok"):
            failed = [k for k, v in (rep.get("steps") or {}).items() if isinstance(v, Mapping) and not v.get("ok")]
            raise CalcPreloopError("P2", "infra_gate_failed",
                                   detail=f"world setup failed at {failed or 'an unnamed step'}: "
                                          + "; ".join(str((rep.get('steps') or {}).get(k, {}).get('error'))[:300]
                                                      for k in failed))

    def _read_vm_image(self) -> None:
        """: the disk the call runs and the VM clock against the host's, for deployment.json.
 From the world's setup report when it ran (``image``, ``clock_offset``), else from
 ``desktop.app_ops.image_manifest`` (a JSON file in the VM) and one clock reading. Nothing for a calc_ops
 world; a failed read is recorded, never fatal (the scorer decides what a record without it is worth)."""
        world = getattr(getattr(self.vm, "compiler", None), "world_ops", None)
        if world is None:
            return
        out: dict[str, Any] = {"source": None, "image": None, "clock_offset": None, "error": None}
        rep = self._setup_report or {}
        if rep.get("image") is not None or rep.get("clock_offset") is not None:
            out.update(source="world_setup", image=rep.get("image"), clock_offset=rep.get("clock_offset"))
        elif getattr(world, "image_manifest", None):
            out["source"] = "image_manifest"
            try:
                data = self.vm.get_file(str(world.image_manifest), self.cfg.calc.vm.timeouts.file_s)
                m = json.loads(bytes(data).decode("utf-8"))
                out["image"] = {k: m.get(k) for k in ("version", "disk", "built_at")} if isinstance(m, Mapping) else None
            except Exception as e:  # noqa: BLE001
                out["error"] = f"{type(e).__name__}: {e}"
            out["clock_offset"] = self._measure_vm_clock()
        self._vm_image = out

    def _measure_vm_clock(self) -> Optional[dict[str, Any]]:
        """The VM's epoch against the host's (the middle of one ``date`` round trip)."""
        h0 = time.time()
        res = self.vm.execute(["date", "+%s.%N"], mutating=False, timeout_s=self.cfg.calc.vm.timeouts.execute_s)
        h1 = time.time()
        try:
            vm = float(str(getattr(res, "stdout_tail", "") or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None
        host = (h0 + h1) / 2.0
        return {"vm_epoch": round(vm, 3), "host_epoch": round(host, 3), "offset_s": round(vm - host, 3),
                "rtt_s": round(h1 - h0, 3)}

    def _scenario_region_specs(self) -> dict[str, Any]:
        """Slice 6: a scenario task's regions, the user's own list when it has one
 (``regions_to_resolve``: point targets from the start, a pop-up's masks once it arrived), else the
 scenario's point targets; each located by its app's ``<app>.locate`` and read by the world."""
        from tau2.desktop import scenario_task

        user = getattr(self.orch, "user", None) if self.orch is not None else None
        want = getattr(user, "regions_to_resolve", None)
        if not callable(want):
            return scenario_task.point_regions(self.cfg.call.scenario_doc)
        out: dict[str, Any] = {}
        for name, r in dict(want()).items():
            purpose = r.get("purpose") or "point"
            out[str(name)] = {"describe": f"the user's {purpose} region {name} ({r.get('app')})", "app": r.get("app"),
                              "resolve": {"op": r.get("op"), "args": dict(r.get("args") or {})}, "sheet": None,
                              "aim_from": "aim" if purpose == "point" else None, "may_hide": True,
                              "purpose": purpose, "from": r.get("from") or "start",
                              **({"defer_unready": True} if r.get("defer_unready") else {})}  # lazy locate
        return out

    def _intercept_osworld_setup(self) -> list[Any]:
        """C-23: the task's ``osworld_setup`` action is a no-op here; the reset already ran the sidecar."""
        state = self.orch.task.initial_state
        actions = list(getattr(state, "initialization_actions", None) or [])
        remaining: list[Any] = []
        seen = 0
        source = Path(
            str((self.sidecar.get("calcworld") or {}).get("sidecar_source", ""))
        ).resolve()
        for a in actions:
            if getattr(a, "func_name", None) != "osworld_setup":
                remaining.append(a)
                continue
            seen += 1
            args = dict(getattr(a, "arguments", {}) or {})
            if (
                Path(str(args.get("osworld_task", ""))).resolve() != source
                or args.get("seed") != self.seed
            ):
                raise CalcPreloopError(
                    "P2",
                    "infra_gate_failed",
                    detail=f"osworld_setup arguments {args} do not match the reset sidecar {source} / {self.seed}",
                )
        if seen != 1:
            raise CalcPreloopError(
                "P2",
                "infra_gate_failed",
                detail=f"expected one osworld_setup action, found {seen}",
            )
        return remaining

    def _ping_and_heal(self) -> Optional[dict[str, Any]]:
        c = self.cfg.calc
        world = getattr(getattr(self.vm, "compiler", None), "world_ops", None)
        if world is not None:  # the world's own VM-side ops (desktop.app_ops)
            return self._ping_world_ops(world)

        def ping() -> dict[str, Any]:
            res = self.vm.calc_op(
                "ping",
                {},
                mutating=False,
                timeout_s=c.vm.timeouts.read_op_s,
                lock_wait_s=c.vm.lock_wait_s.reader,
            )
            if not res.ok or not isinstance(res.payload, Mapping):
                raise CalcPreloopError(
                    "P2",
                    "infra_gate_failed",
                    detail=f"calc_ops ping failed: {res.error or res.transport_error}",
                )
            return dict(res.payload)

        p = ping()
        if p.get("calc_ops") != c.vm.calc_ops.version:
            raise CalcPreloopError(
                "P2",
                "infra_gate_failed",
                detail=f"calc_ops version {p.get('calc_ops')!r} != {c.vm.calc_ops.version!r}",
            )
        if not (p.get("inflight_marker") or p.get("controllers_locked")):
            return None
        res = self.vm.calc_op(
            "heal",
            {},
            mutating=False,
            timeout_s=c.vm.timeouts.read_op_s,
            lock_wait_s=c.vm.lock_wait_s.reader,
        )
        p2 = ping()
        if not res.ok or p2.get("inflight_marker") or p2.get("controllers_locked"):
            raise CalcPreloopError(
                "P2", "infra_gate_failed", detail=f"heal did not clear the VM: {p2}"
            )
        healed = {"before": p, "heal": dict(res.payload or {}), "after": p2}
        self.validity.observe_vm_healed()
        return healed

    def _ping_world_ops(self, world: Any) -> Optional[dict[str, Any]]:
        """P2 for a world with its own VM-side ops: its ping must answer the op table's version, protocol
 and table hash, with every app module loaded. The dispatcher repairs a killed op itself on the next
 request (it runs the app's healer and says so under ``healed``), so there is no separate heal op: a ping
 that healed is returned as the heal record, None otherwise."""
        c = self.cfg.calc
        res = self.vm.calc_op(
            world.ping_op,
            {},
            mutating=False,
            timeout_s=c.vm.timeouts.read_op_s,
            lock_wait_s=c.vm.lock_wait_s.reader,
        )
        if not res.ok or not isinstance(res.payload, Mapping):
            raise CalcPreloopError(
                "P2",
                "infra_gate_failed",
                detail=f"app_ops ping failed: {res.error or res.transport_error}",
            )
        problems = world.ping_problems(res.payload)
        if problems:
            raise CalcPreloopError("P2", "infra_gate_failed", detail="; ".join(problems))
        healed = res.payload.get("healed")
        if not healed:
            return None
        self.validity.observe_vm_healed()
        return {"before": None, "heal": dict(healed), "after": dict(res.payload)}

    def _bind_user_budget(self, user: Any) -> None:
        """Book the user's Luna calls and live TTS renders on this episode's BudgetGate (CF13, F9)."""
        stock = getattr(user, "stock", None)
        if stock is not None and hasattr(stock, "budget"):
            stock.budget = self.budget
        lp = getattr(user, "luna_path", None)
        bind = getattr(lp, "bind_budget", None)
        if callable(bind):
            bind(self.budget)
        bind_user = getattr(user, "bind_budget", None)  # a user booking its own calls
        if callable(bind_user):
            bind_user(self.budget)
        bind_validity = getattr(user, "bind_validity", None)  # a user that can go down
        if callable(bind_validity):
            bind_validity(self.validity)

    def _copy_decisions(self) -> None:
        """Copy ``agent.decisions_path`` into the record as ``decisions.json`` (ADAPTER 12; F3).

 The scorer reads ``stop_measurement_level`` and ``usage_semantics`` from it. The bytes copied
 must hash to the agent setup's ``decisions_sha256``, the value written into ``deployment.json``; a
 missing file (ADAPTER 12.1 defaults) leaves no copy.
 """
        path = getattr(self.agent_setup, "decisions_path", None)
        if not path or not Path(path).exists():
            return
        raw = Path(path).read_bytes()
        sha = _sha256(raw)
        want = getattr(self.agent_setup, "decisions_sha256", None)
        if want and sha != want:
            raise CalcPreloopError(
                "P3",
                "infra_gate_failed",
                detail=f"decisions file changed since the agent setup was built: sha256 {sha} != {want}",
            )
        self.writer.put(DECISIONS_FILE, raw, "file")

    def _pre_p3(self) -> None:
        c = self.cfg.calc
        if not self.writer.is_alive():
            self.writer.start()
        self.logger.open()
        self.audio_index.open()
        self._phase("P3")
        data, sha = dump_config_used(self.cfg)
        self._config_sha = sha
        self.writer.put(CONFIG_USED_FILE, data, "file")
        self._emit("config_used", 0, self.clock.now(), sha256=sha)
        self._copy_decisions()
        self.lane.start()
        self.reader.start()
        self.capturer.start()
        first_timeout = (
            2.0 * c.vm.timeouts.screenshot_s + c.screen.capture_now_timeout_s
        )
        first = self.capturer.capture_now(timeout_s=first_timeout)
        if first is None:
            raise CalcPreloopError(
                "P3",
                "infra_gate_failed",
                detail=f"no first frame within {first_timeout} s",
            )
        self._screen_wh = (int(first.w), int(first.h))
        prime = self.apparatus.prime()
        if prime is not None:
            fin = self.apparatus.wait_terminal(prime, 2.0 * c.vm.timeouts.execute_s)
            if fin is None or _state_name(fin.state) != ActionState.COMPLETED.value:
                raise CalcPreloopError(
                    "P3",
                    "infra_gate_failed",
                    detail=f"infobar prime ended {None if fin is None else _state_name(fin.state)}",
                )
        read_bound = c.vm.timeouts.read_op_s * (c.vm.read_retries + 1)
        if self.geometry.refresh("initial", wait_s=read_bound) is None and not (
                self.scenario_task and "calc" not in (self.cfg.call.scenario_doc.get("apps") or ())):
            # slice 9: the sheet geometry is Calc's; a scenario without Calc has none to read
            raise CalcPreloopError(
                "P3", "infra_gate_failed", detail="no initial geometry snapshot"
            )
        if self.probe.await_snapshot("initial", read_bound) is None:
            raise CalcPreloopError(
                "P3", "infra_gate_failed", detail="no initial StateProbe snapshot"
            )
        if self.scenario_task:  # slice 6: the user's regions, located through the world's locate ops
            self._region_specs = self._scenario_region_specs()
            set_periodic = getattr(self.regions, "set_periodic", None)
            if callable(set_periodic):
                set_periodic(WORLD_REGION_PERIOD_S)
        boxes = self.regions.resolve_all(self._region_specs)
        mask = getattr(self.capturer, "mask", None)
        if mask is None:
            raise CalcPreloopError(
                "P3", "infra_gate_failed", detail="the capturer has no user mask"
            )
        # RegionBox.box_px is (x0, y0, x1, y1); UserMask rects are (x, y, w, h)
        mask.check_regions(
            {
                n: (
                    b.box_px[0],
                    b.box_px[1],
                    b.box_px[2] - b.box_px[0],
                    b.box_px[3] - b.box_px[1],
                )
                for n, b in boxes.items()
            }
        )
        self._user_regions = self._to_user_regions(boxes)
        self._regions_epoch_pushed = getattr(self.regions, "epoch", None)
        self._write_deployment()

    @staticmethod
    def _to_user_regions(boxes: Mapping[str, Any]) -> dict[str, Any]:
        from tau2.desktop.types import ResolvedRegion

        out = {}
        for name, b in boxes.items():
            out[name] = ResolvedRegion(
                name=name,
                box_norm=tuple(int(v) for v in b.box_norm),
                sheet=b.sheet,
                aim_px=tuple(b.aim_px) if b.aim_px is not None else None,
                wiggle_px=tuple(b.wiggle_px)
                if getattr(b, "wiggle_px", None) is not None
                else None,
                visible=True,  # resolve_all fails closed on visible: false
                active_cell=False,  # resolve_all fails closed when the pointed header is active
            )
        return out

    def _write_deployment(self) -> None:
        c = self.cfg.calc
        call = self.cfg.call
        cw = self.sidecar.get("calcworld") or {}
        rec = seed_record(self.seed, call=self.cfg.call)
        mask = getattr(self.capturer, "mask", None)
        agent_used = (
            self.agent_setup.config_used()
            if callable(getattr(self.agent_setup, "config_used", None))
            else None
        )
        plot = call.user_file("plot.yaml", required=False)
        self._deployment = {
            "schema": "calc-deployment-2",
            "task_id": self.task_id,
            "seed": self.seed,
            "world": call.name,
            "scenario": call.scenario,
            "settings": dict(call.settings),
            "settings_label": self.label,
            "trial_seed": self.trial_seed,
            "simulation_id": self.simulation_id,
            "config_sha256": self._config_sha,
            "config_provenance": self.cfg.provenance(),
            "env_names_set": list(env_names_set()),
            "seeds_sha256": _file_sha256(call.desktop_path("seeds")),
            "sidecar": {
                "id": self.sidecar.get("id"),
                "source": cw.get("sidecar_source"),
                "used_path": str(self.sidecar_used_path),
                "used_sha256": _file_sha256(self.sidecar_used_path),
            },
            "input_sha256": rec.get("input_sha256"),
            "gold_sha256": rec.get("gold_sha256"),
            "result_file": self.result_file,
            "calc_ops_version": c.vm.calc_ops.version,
            **self._app_ops_pins(),  # nothing for calc_ops worlds
            **({"vm_image": self._vm_image} if self._vm_image is not None else {}),  # B15-2
            # the world's view of the scenario this call ran (ComputerUseWorld: the active cues)
            **({"scenario_view": getattr(call, "scenario_view", None)}
               if getattr(call, "scenario_view", None) is not None else {}),
            **({"world_setup": {k: self._setup_report.get(k) for k in ("id", "ok", "s", "image", "clock_offset",
                                                                       "notify")}}
               if self._setup_report is not None else {}),  # slice 9
            "osworld_commit": c.osworld.commit,
            "vm_notes": {
                "path": getattr(mask, "notes_path", None),
                "sha256": getattr(mask, "notes_sha256", None),
                "mask_source": getattr(mask, "source", None),
                "image_digest": getattr(mask, "image_digest", None),
            },
            "plot_sha256": _sha256(plot[0].encode("utf-8")) if plot else None,
            "prompts": call.prompts.manifest(),
            "tools": {"sources": call.tools.sources},
            "metrics_config_sha256": _file_sha256(call.path("config", "metrics.yaml")),
            "agent_setup": agent_used,
            "graded_ranges": self.graded_ranges,
            "live": None,
            # METRICS 8.3: speech-derived values stay provisional until the ASR number gate passed on
            # this deployment; the harness never runs that gate, so it records "not passed"
            "asr_gate": {"passed": False, "source": None},
            "not_recorded_here": [
                "harness git sha and diff over 4ce7c03",
                "OSWorld table.py sha and grader versions (outcome.json grader_env)",
                "VM image LibreOffice and Ubuntu versions",
                "StockBank audio sha (plot_plan.json user.stock_sha256)",
            ],
        }
        self._put_json(DEPLOYMENT_FILE, self._deployment)

    def _pre_p4(self) -> None:
        c = self.cfg.calc
        self._phase("P4")
        if not c.infra_gate.enabled:
            self._infra_json = {"enabled": False, "ok": None, "checks": []}
            self._put_json(INFRA_GATE_FILE, self._infra_json)
            return
        gate = self._infra_gate
        if gate is None:
            from tau2.domains.calc.gates import InfraGate

            gate = InfraGate(self.cfg)
        report = gate.run(
            self.vm,
            self,
            live_probe=self._infra_probes.get("live_probe"),
            luna_probe=self._infra_probes.get("luna_probe"),
            tts_probe=self._infra_probes.get("tts_probe"),
        )
        self._infra_report = report
        self._infra_json = dict(report.to_json())
        self._put_json(INFRA_GATE_FILE, self._infra_json)
        report.raise_for_failure("P4")

    def _mask_box_norm(self) -> Optional[tuple[int, int, int, int]]:
        mask = getattr(self.capturer, "mask", None)
        if mask is None or self._screen_wh is None:
            return None
        w, h = self._screen_wh
        x, y, mw, mh = (int(v) for v in mask.rect)
        return (
            max(0, int(math.floor(1000.0 * x / w))),
            max(0, int(math.floor(1000.0 * y / h))),
            min(1000, int(math.ceil(1000.0 * (x + mw) / w))),
            min(1000, int(math.ceil(1000.0 * (y + mh) / h))),
        )

    def _resolve_region_lazily(self, region: str) -> Any:
        """The user's pointer asks for a region deferred at P3: locate it now against the live app state.
 Returns the ``ResolvedRegion`` or None (still not locatable); never raises."""
        try:
            box = self.regions.resolve_now(region, reason="point")
            return None if box is None else self._to_user_regions({region: box})[region]
        except Exception as e:  # noqa: BLE001 - the pointing then falls back to words
            logger.error(f"lazy region {region}: {e!r}")
            return None

    def _pre_p5(self) -> None:
        self._phase("P5")
        user = self.orch.user
        self._bind_user_budget(user)
        user_half = user.setup(self._user_regions, mask_box_norm=self._mask_box_norm())
        bind_lazy = getattr(user, "bind_region_resolver", None)  # a target deferred at P3 is located when pointed at
        if callable(bind_lazy) and getattr(self.regions, "resolve_now", None) is not None:
            bind_lazy(self._resolve_region_lazily)
        mask = getattr(self.capturer, "mask", None)
        self._plot_plan = {
            "schema": "calc-plot-plan-1",
            "regions": self.regions.history(),
            "notify": self.apparatus.notes.to_json()
            if getattr(self.apparatus, "notes", None)
            else None,
            "mask": mask.plot_plan_fields(getattr(self.capturer, "mask_rgb", None))
            if mask is not None
            else None,
            "mask_box_norm": list(self._mask_box_norm() or ()) or None,
            "screen_wh": list(self._screen_wh) if self._screen_wh else None,
            "user": user_half,
        }
        self._put_json(PLOT_PLAN_FILE, self._plot_plan)
        self._open_desktop_audio()
        self._open_noise_cues()
        self._open_lab_scene()

    def _open_noise_cues(self) -> None:
        """the scenario's background noises (``noises``, N1 cues of ComputerUseWorld), read
 and levelled now so a missing or changed file refuses the call before any socket opens
 (``tau2.desktop.noise_cues``). Nothing for a scenario without noises."""
        call = self.cfg.call
        doc = getattr(call, "scenario_doc", None) or {}
        if not isinstance(doc, Mapping) or not doc.get("noises"):
            return
        from tau2.desktop.noise_cues import NoiseError, NoisePlan

        try:
            from tau2.desktop.noise_cues import ref_for_tts_model  # level against the voice that runs

            plan = NoisePlan.from_doc(doc, Path(call.root), ref_speech_dbfs=ref_for_tts_model(self.cfg.calc.user.tts.model))
        except NoiseError as e:
            raise CalcPreloopError("P5", "infra_gate_failed", detail=f"noise cues: {e}") from e
        self.noise_plan = plan
        try:  # the user simulator may turn on a ``trigger: user`` noise (its play_sound tool)
            from tau2 import lab_bus

            lab_bus.set_noise_plan(plan)
        except Exception:  # noqa: BLE001 - the main harness has no lab bus
            pass
        self._deployment["noise_cues"] = plan.to_json()
        self._phase("P5_noise_cues", noises=plan.to_json())
        self._put_json(DEPLOYMENT_FILE, self._deployment)

    def _open_lab_scene(self) -> None:
        """the lab room (bed, sound events, recorded and live bystanders), when LAB_SOUND=1."""
        from tau2 import lab_bus

        if not lab_bus.enabled():
            return
        scen = getattr(self.cfg.call, "scenario", None)
        sc = lab_bus.scene(scenario=scen)
        if sc is None or not sc:
            return
        self.lab_scene = sc
        self._deployment["lab_sound"] = {**sc.to_json(), "notes": lab_bus.notes()}
        self._phase("P5_lab_sound", lab_sound=self._deployment["lab_sound"])
        self._put_json(DEPLOYMENT_FILE, self._deployment)

    def _mix_lab_scene(self, ctx: _TickCtx, orch: Any) -> None:
        """as _mix_noise: the room of the 200 ms the agent's chunk covers joins that chunk."""

        n = int(self.cfg.calc.audio.bytes_per_tick)
        tick_s = n / 32000.0
        if self._lab_origin is None:
            self._lab_origin = float(ctx.t0)
        local = float(ctx.t0) - self._lab_origin - tick_s
        if local < 0:
            return
        pcm, events = self.lab_scene.window(local, n)
        ctx.lab_room_pcm = pcm  # recorded as audio/room_16k.wav (AudioIndex lab channel)
        self._expect_added("lab_room", events)
        for ev in events:
            t = self._lab_origin + float(ev.pop("t"))
            ev = {("sound_kind" if k == "kind" else k): v for k, v in ev.items()}
            self._emit("noise_cue", ctx.k, t, lab=True, **ev)
        self._add_to_agent_input(ctx, orch, pcm, "lab_room")

    def _open_desktop_audio(self) -> None:
        """P5, before any socket to the agent opens: the world starts the VM's sound capture and the tap
 connects (``desktop.desktop_audio``). A failure refuses the call unless ``on_failure`` is ``silence``."""
        opener = self._desktop_audio_opener
        if opener is None:
            call = self.cfg.call
            spec_of = getattr(call, "desktop_audio_spec", None)
            if not callable(spec_of):
                return
            spec = spec_of()
            if not spec.enabled:
                return
            from tau2.desktop.desktop_audio import open_desktop_audio

            hook = call.desktop_audio_hook()

            def opener(base_url: str) -> Any:
                return open_desktop_audio(spec, base_url, hook)

        base_url = getattr(self.reset_report, "base_url", None) or getattr(self.vm, "base_url", None)
        try:
            da = opener(str(base_url))
        except Exception as e:  # noqa: BLE001 - recorded as the P5 failure
            raise CalcPreloopError(
                "P5", "infra_gate_failed", detail=f"desktop audio: {type(e).__name__}: {e}"
            ) from e
        if da is None:
            return
        self.desktop_audio = da
        info = da.to_json()
        self._deployment["desktop_audio"] = info
        self._phase("P5_desktop_audio", **info)
        if (info.get("report") or {}).get("failed") and "desktop_audio" not in self._extra_reasons:
            self._extra_reasons.append("desktop_audio")

    def _close_desktop_audio(self) -> None:
        da = self.desktop_audio
        if da is not None and self._desktop_stats is None:
            self._desktop_stats = dict(da.tap.close())
            # the stream ended or failed during the call: the agent heard silence from then on
            if (self._desktop_stats.get("eof") or self._desktop_stats.get("error")) and (
                "desktop_audio" not in self._extra_reasons
            ):
                self._extra_reasons.append("desktop_audio")

    def _add_to_agent_input(self, ctx: _TickCtx, orch: Any, pcm: Optional[bytes], source: str) -> None:
        """THE one way a sound joins the agent's input. Mixes ``pcm`` into the user chunk the
 agent receives this tick and adds it to ``ctx.added_pcm`` (recorded as audio/added_16k.wav on every call), so
 no cue type can reach the agent without reaching the record. Any new sound source must call this; never
 assign ``orch.current_user_chunk`` from a mixer directly (tests/test_audio_record.py checks this)."""
        if not pcm or not any(pcm):
            return
        from tau2.data_model.audio import audio_bytes_to_string
        from tau2.desktop.desktop_audio import mix_pcm16

        n = int(self.cfg.calc.audio.bytes_per_tick)
        chunk = orch.current_user_chunk
        base = self._user_pcm(chunk) or bytes(n)
        mixed = mix_pcm16(base, pcm)
        fmt = getattr(chunk, "audio_format", None) or getattr(orch.agent, "audio_format", None)
        if isinstance(chunk, UserMessage):
            orch.current_user_chunk = chunk.model_copy(
                update={"is_audio": True, "audio_content": audio_bytes_to_string(mixed), "audio_format": fmt}
            )
        else:
            orch.current_user_chunk = UserMessage(role="user", content=None, is_audio=True,
                                                  audio_content=audio_bytes_to_string(mixed), audio_format=fmt,
                                                  contains_speech=False)
        ctx.added_pcm = mix_pcm16(ctx.added_pcm, pcm)
        ctx.added_sources.append(source)

    def _expect_added(self, source: str, events: Any) -> None:
        """a planned sound started; the record's integrity check expects it in added_16k."""
        ai = getattr(self, "audio_index", None)
        if ai is None or not hasattr(ai, "expect_added"):
            return
        for ev in events:
            if ev.get("phase") == "start":
                ai.expect_added(source)

    def _mix_desktop(self, ctx: _TickCtx, orch: Any) -> None:
        """S2: one tick of desktop sound joins the user chunk the agent receives this tick. The user's own
 record (user_16k) keeps the voice alone; the desktop part goes to desktop_16k at S7."""
        n = int(self.cfg.calc.audio.bytes_per_tick)
        tap = self.desktop_audio.tap
        if not self._desktop_synced:
            # nothing from before the call: the last tick's worth plus a 50 ms cushion against network jitter (live
            # check on slot 23: without it about 1 tick in 20 came up 10 ms short)
            tap.sync(n + int(0.05 * 2 * 16000))
            self._desktop_synced = True
        d = tap.take(n)
        ctx.desktop_pcm = d
        self._add_to_agent_input(ctx, orch, d, "desktop")

    def _mix_noise(self, ctx: _TickCtx, orch: Any) -> None:
        """the noise of the 200 ms the agent's chunk covers (the user chunk of tick k-1, so the
 window starts one tick before t0) joins that chunk; each noise's start and end is a ``noise_cue`` event."""
        from tau2.desktop.noise_cues import EVENT

        n = int(self.cfg.calc.audio.bytes_per_tick)
        tick_s = n / 32000.0
        if self._noise_origin is None:   # at_s counts from the conversation's first tick
            self._noise_origin = float(ctx.t0)
        local = float(ctx.t0) - self._noise_origin - tick_s
        if local < 0:
            return
        pcm, events = self.noise_plan.window(local, n)
        self._expect_added("noise", events)
        for ev in events:
            t = self._noise_origin + float(ev.pop("t"))
            self._emit(EVENT, ctx.k, t, **ev)
        self._add_to_agent_input(ctx, orch, pcm, "noise")

    def _pre_p6(self) -> None:
        """Before any socket opens: a billed (wall-clock) run needs Stage 0's go for its setup (ADAPTER 12.1)."""
        self._phase("P6")
        if self.cfg.calc.run.clock == "wall" and not bool(getattr(self.agent_setup, "setup_go", False)):
            raise CalcPreloopError(
                "P6",
                "infra_gate_failed",
                detail=f"{self.label}: setup_go is false, decisions.json accepts no setup with these bytes "
                f"(ADAPTER 12.1; accept it as bundle_{self.label} after a Stage 0 check)",
            )

    def _pre_p6_rtt(self) -> None:
        gate = self._rtt_gate
        if gate is None:
            from tau2.domains.calc.gates import RttGate

            gate = RttGate(
                self.cfg,
                sink=self.inbox,
                now=self.clock.now,
                budget=self.budget,
                validity=self.validity,
            )
        rtt = gate.run(self.adapter)
        self._rtt_report = rtt
        rtt_json = dict(rtt.to_json()) if hasattr(rtt, "to_json") else dict(rtt)
        if self._infra_report is not None and hasattr(self._infra_report, "attach_rtt"):
            self._infra_report.attach_rtt(rtt)
            self._infra_json = dict(self._infra_report.to_json())
        else:
            self._infra_json = dict(self._infra_json or {})
            self._infra_json["rtt"] = rtt_json
        self._put_json(INFRA_GATE_FILE, self._infra_json)
        if (
            not rtt_json.get("accepted", False)
            and "rtt_fail" not in self._extra_reasons
        ):
            self._extra_reasons.append("rtt_fail")
        self._deployment["live"] = {
            "setup_sha256": getattr(self.adapter, "setup_sha256", None),
            "model": getattr(getattr(self.adapter, "setup", None), "model", None),
            "rtt_accepted": rtt_json.get("accepted"),
        }
        self._put_json(DEPLOYMENT_FILE, self._deployment)

    def _pre_p7(self) -> None:
        self._phase("P7")
        # USER_SIM 3.1, RV1 #17: the first view, before the user's first chunk
        self.orch.user.observe_harness(TriggerView.empty(t_s=0.0, tick=0), ())

    def _pre_p8(self) -> None:
        if self.perception is not None:
            self.perception.start()
        self.clock.start()
        self._stamp_t0_epoch()  # a world with its own VM-side ops only
        self.logger.start_episode(self.clock)
        self.pacer.start()
        self._phase("LOOP", tick_s=self.tick_s, horizon_s=self.cfg.calc.run.horizon_s)

    # =========================================================================================
    # tick 0 (P8)
    # =========================================================================================
    def tick0(self, orch: Any, tick: Tick) -> None:
        """The tick 0 row after P8: the user's first chunk is routed like S4 at ``t0`` (C-1)."""
        t0 = float(self.clock.now())
        tick.t_mono_start = t0
        tick.sim_time_s = 0.0
        ctx = _TickCtx(
            orch=orch, k=0, t0=t0, deadline=float(self.pacer.anchor), pace=None
        )
        self._ctx = ctx
        self._route_user(ctx, orch.current_user_chunk)
        rows = self.executor.take_row()
        lane_row = self.lane.summary(t0)
        row = {
            "tick": 0,
            "t_mono_start": t0,
            "sim_time_s": 0.0,
            "deadline_mono": float(self.pacer.anchor),
            "loop_lag_ms": None,
            "audio_debt_ms": None,
            "pace_window_ms": None,
            "reanchored": False,
            "drained": None,
            "user": ctx.user_row,
            "agent": {
                "contains_speech": False,
                "was_truncated": None,
                "tool_calls": [],
                "cancellations": [],
                "results_sent": [],
                "vad_events": [],
                "session_gen": None,
            },
            "frames": None,
            "lane": lane_row,
            "requests": rows["requests"],
            "acks": rows["acks"],
            "server_epoch": self._server_epoch,
            "probe_in_flight": None,
            "budget": self._budget_row(),
            "audio": None,
        }
        tick.harness = {"phase": "tick0", "lane": lane_row, **rows}
        self.logger.write_row(row)

    # =========================================================================================
    # hooks (S0 to S8)
    # =========================================================================================
    def begin_tick(self, orch: Any, tick: Tick) -> _TickCtx:
        """S0 to S2."""
        k = int(tick.tick_id)
        t0 = float(self.clock.now())
        deadline = float(self.pacer.begin(k, t0))
        pace = self.pacer.last
        pace.apply_to_tick(tick)
        self.validity.observe_tick(
            audio_debt_ms=pace.audio_debt_ms,
            loop_lag_ms=pace.loop_lag_ms,
            reanchored=pace.reanchored,
        )
        ctx = _TickCtx(orch=orch, k=k, t0=t0, deadline=deadline, pace=pace)
        self._ctx = ctx
        # S1: evidence cutoff drain
        items = self.inbox.drain(t0, tick=k)
        self._apply_drained(items, ctx)
        acks = self.executor.take_acks()
        ctx.drained = drained_summary(
            items, held_over=self.inbox.held_over(), acks=[a.request_id for a in acks]
        )
        # S2: view, user frames, observe_harness; the user hears only the sanitized agent chunk
        self._push_regions(orch.user)
        ctx.view = self.builder.build(
            k, t0, self.lane, self.geometry, self.ring, acks, self.activity
        )
        ctx.user_frames = tuple(self.selector.select(t0))
        orch.user.observe_harness(ctx.view, ctx.user_frames)
        ctx.user_pcm = self._user_pcm(orch.current_user_chunk)
        if self.desktop_audio is not None:  # the desktop sound joins the agent's input (user_pcm stays the voice)
            self._mix_desktop(ctx, orch)
        if self.noise_plan:  # a scenario's background noise joins the agent's input too
            self._mix_noise(ctx, orch)
        if self.lab_scene is not None:  # the lab room joins the agent's input too
            self._mix_lab_scene(ctx, orch)
        ctx.input_pcm = self._user_pcm(orch.current_user_chunk)  # after every mix: what the agent gets
        orch.current_agent_chunk = sanitize_for_user(
            orch.current_agent_chunk, speech_peak=self.cfg.calc.user_feed.agent_speech_peak
        )
        return ctx

    def route_user_chunk(self, ctx: _TickCtx, chunk: UserMessage) -> None:
        """S4: user output applied before the agent turn of the same tick (USER_SIM 4.4)."""
        self._route_user(ctx, chunk)

    def agent_kwargs(self, ctx: _TickCtx) -> dict[str, Any]:
        """S5: the frame decision for the newest undecided slot boundary ``t_s <= t0`` (C-13)."""
        frames: list[Any] = []
        sender = self.sender
        if sender is not None and bool(getattr(sender.policy, "enabled", False)):
            ks = int(sender.slot_of(ctx.t0))
            if ks >= 0 and (self._last_slot is None or ks > self._last_slot):
                self._last_slot = ks
                f = sender.decide(sender.slot_time(ks))
                ctx.frame_row = sender.last_row
                if f is not None:
                    frames = [f]
        ctx.video_frames = frames
        return {"video_frames": frames, "deadline_mono": ctx.deadline}

    def record_agent_chunk(self, ctx: _TickCtx, chunk: AssistantMessage) -> None:
        """S6: keep the agent chunk and its TickResult fields; its calls were dispatched on arrival."""
        ctx.agent_chunk = chunk
        raw = (
            chunk.raw_data
            if isinstance(getattr(chunk, "raw_data", None), Mapping)
            else {}
        )
        if "audio_in" not in raw:
            tr = getattr(
                getattr(ctx.orch, "agent_state", None), "last_tick_result", None
            )
            if tr is not None:
                raw = {
                    name: getattr(tr, name, None)
                    for name in (
                        "audio_in",
                        "agent_played_24k",
                        "session_gen",
                        "tool_call_cancellations",
                        "vad_events",
                        "was_truncated",
                    )
                }
        ctx.tick_result = dict(raw)

    def end_tick(self, ctx: _TickCtx, tick: Tick) -> None:
        """S7: bookkeeping and the row (one per tick, loop thread only, I-2)."""
        k, t0 = ctx.k, ctx.t0
        tr = ctx.tick_result
        # C-9, RV1 #13: results whose tool_result_sent was drained at S1 of this tick
        tick.agent_tool_results = [
            self._tool_message(t, p) for t, p in ctx.results_sent
        ]
        audio_in = tr.get("audio_in")
        audio_row = self.audio_index.record_tick(
            k,
            t0,
            user_pcm=ctx.user_pcm,
            audio_in=audio_in,
            agent_played=tr.get("agent_played_24k"),
            **({"desktop_pcm": ctx.desktop_pcm} if self.desktop_audio is not None else {}),  # desktop sound
            **({"room_pcm": ctx.lab_room_pcm} if self.lab_scene is not None else {}),  # the room
            input_pcm=ctx.input_pcm,  # every call: what the agent received, and all added
            added_pcm=ctx.added_pcm,
            added_sources=ctx.added_sources,
        )
        self.executor.resolve_pending(k, t0=t0)
        self._emit_cue_wire(ctx, audio_in)
        self.probe.tick(t0)
        self.apparatus.tick(t0)
        skipped = self.sender.drain_skipped() if self.sender is not None else {}
        if skipped:
            self._emit("frame_skipped", k, t0, counts=dict(skipped))
        frames_row = dict(ctx.frame_row) if ctx.frame_row is not None else None
        if frames_row is not None or skipped:
            frames_row = dict(frames_row or {})
            frames_row["skipped"] = dict(skipped)
        rows = self.executor.take_row()
        lane_row = self.lane.summary(t0)
        chunk = ctx.agent_chunk
        row = {
            "tick": k,
            **ctx.pace.row_fields(),
            "drained": ctx.drained,
            "user": ctx.user_row,
            "agent": {
                "contains_speech": bool(getattr(chunk, "contains_speech", False)),
                "was_truncated": tr.get("was_truncated"),
                "tool_calls": [tc.id for tc in tick.agent_tool_calls],
                "cancellations": list(tr.get("tool_call_cancellations") or []),
                "results_sent": [p.get("call_id") for _, p in ctx.results_sent],
                "vad_events": list(tr.get("vad_events") or []),
                "session_gen": tr.get("session_gen"),
            },
            "frames": frames_row,
            "lane": lane_row,
            "requests": rows["requests"],
            "acks": rows["acks"],
            "server_epoch": self._server_epoch,
            "probe_in_flight": ctx.probe_in_flight,
            "budget": self._budget_row(),
            "audio": audio_row,
        }
        tick.harness = {
            "drained": ctx.drained,
            "frame": frames_row,
            "lane": lane_row,
            "requests": rows["requests"],
            "acks": rows["acks"],
            "pacing": ctx.pace.as_dict(),
            "user_frames": [f.seq for f in ctx.user_frames],
            "events": ctx.n_events,
        }
        self.logger.write_row(row)

    def termination(self, ctx: _TickCtx) -> Optional[TerminationReason]:
        """S8: first reason wins (C-19)."""
        if self.budget.halted:
            self.calc_termination.note_budget_halt(self.budget.halt_info)
        tool_cap = getattr(self.adapter, "tool_cap_end", None)  # the overall tool-call cap
        if tool_cap:
            self.calc_termination.note_tool_cap(tool_cap)
        fatal = getattr(self.lane, "fatal", None)
        if fatal:
            self.calc_termination.note_fatal(f"lane:{fatal}")
        before = self.calc_termination.reason
        reason = self.calc_termination.check(ctx.t0, tick=ctx.k)
        if reason is not None and before is None:
            self._on_decided(ctx.k, ctx.t0)
        return reason

    # =========================================================================================
    # tick helpers
    # =========================================================================================
    @staticmethod
    def _user_pcm(chunk: Any) -> Optional[bytes]:
        """The PCM sent to Gemini this tick: the user chunk of tick k-1 (C-28)."""
        if (
            not isinstance(chunk, UserMessage)
            or not chunk.is_audio
            or not chunk.audio_content
        ):
            return None
        return chunk.get_audio_bytes()

    def _budget_row(self) -> dict[str, Any]:
        s = self.budget.summary()
        return {
            "spent_usd": s.get("spent_usd"),
            "projected_usd": s.get("projected_usd"),
        }

    def _push_regions(self, user: Any) -> None:
        """Re-resolved region boxes reach the user before its next view (C-11, C-18; USER_SIM 7.5)."""
        epoch = getattr(self.regions, "epoch", None)
        if (
            epoch is None
            or epoch == self._regions_epoch_pushed
            or getattr(self.regions, "pending", False)
        ):
            return
        set_regions = getattr(user, "set_regions", None)
        if callable(set_regions):
            set_regions(self._to_user_regions(self.regions.current()))
        self._regions_epoch_pushed = epoch

    def _tool_message(self, t: float, p: Mapping[str, Any]) -> ToolMessage:
        body = {
            "status": p.get("status"),
            "action_id": p.get("action_id"),
            "path": p.get("path"),
            "will_continue": p.get("will_continue"),
            "scheduling": p.get("scheduling"),
            "t_result_sent": t,
        }
        return ToolMessage(
            id=str(p.get("call_id")),
            role="tool",
            content=json.dumps(body, sort_keys=True),
            requestor="assistant",
            error=bool(p.get("is_error")),
        )

    def _rebased(self, rec: ActionRecord) -> ActionRecord:
        changes = {}
        for name in _RECORD_STAMPS:
            v = getattr(rec, name, None)
            if v is not None:
                nv = rebase_stamp(self.clock, v)
                if nv != v:
                    changes[name] = nv
        return dataclasses.replace(rec, **changes) if changes else rec

    def _write_action(self, rec: ActionRecord) -> None:
        if rec.action_id in self._written:
            return
        self._written.add(rec.action_id)
        self._deferred.pop(rec.action_id, None)
        self.logger.write_action(self._rebased(rec))

    def _on_record_terminal(
        self, rec: Any, p: Mapping[str, Any], ctx: _TickCtx
    ) -> None:
        """actions.jsonl gets each record once, at its final state (C-26)."""
        if not isinstance(rec, ActionRecord):
            return
        if p.get("first_terminal"):
            self.validity.observe_action(rec)
            cap = self._agent_tool_call_cap  # the tool call cap
            if cap is not None and rec.actor is Actor.AGENT:
                self._agent_tool_calls += 1
                if self._agent_tool_calls >= cap:
                    self.calc_termination.note_tool_call_cap({"calls": self._agent_tool_calls, "cap": cap})
            if (
                not self._pointer_anchored
                and rec.actor is Actor.USER
                and rec.name == "pointer_move"
                and self._pointer_beat is not None
                and rec.source == f"beat:{self._pointer_beat}"
                and rec.state is ActionState.COMPLETED
                and rec.t_completed is not None
            ):
                self._pointer_anchored = True
                self._emit_anchor_list(
                    self.anchors.set_pointer(
                        rec.action_id, rebase_stamp(self.clock, rec.t_completed)
                    ),
                    ctx,
                )
        # an AGENT COMPLETED or FAILED record may still go CANCEL_LATE or ORPHANED until its final
        # is claimed (C-10); it is written then, or at the end of the episode
        if rec.actor is Actor.AGENT and rec.state not in _FINAL_AGENT_STATES:
            if rec.action_id not in self._written:
                self._deferred[rec.action_id] = rec
            return
        self._write_action(rec)

    def _emit_anchor_list(
        self, out: Iterable[tuple[str, dict[str, Any]]], ctx: _TickCtx
    ) -> None:
        for kind, body in out:
            self._emit(kind, ctx.k, float(body.get("t_sent", ctx.t0)), **body)

    def _write_post_action_row(self, p: Mapping[str, Any]) -> None:
        row = {
            "seq": self.snapshot_seq.next(),
            "reason": "post_action",
            "trigger_action_id": p.get("trigger_action_id"),
            "lane_seq": p.get("lane_seq"),
            "actor": p.get("actor"),
            "t_req": rebase_stamp(self.clock, p["t_req"])
            if p.get("t_req") is not None
            else None,
            "t_resp": rebase_stamp(self.clock, p["t_resp"])
            if p.get("t_resp") is not None
            else None,
            "state_after": p.get("state_after"),
            "cells_changed": p.get("cells_changed"),
            "healed": p.get("healed"),
            "error_code": p.get("error_code"),
        }
        self.writer.put(SNAPSHOTS_FILE, dict(to_jsonable(row)), "jsonl")

    def _apply_drained(self, items: Sequence["InboxItem"], ctx: _TickCtx) -> None:
        """S1: apply drained items in (t_mono, seq) order; every item is recorded."""
        k = ctx.k
        gap_max = float(self.cfg.calc.validity.max_capture_gap_s)
        for it in items:
            p = _payload(it)
            kind = it.kind
            late = (
                {"late": True, "t_posted": it.t_posted, "tick_drained": it.tick_drained}
                if it.late
                else {}
            )
            if it.late:
                ctx.late.append(it.seq)
            if it.source == "lane":
                if kind == "action_transition":
                    body = {key: v for key, v in p.items() if key != "record"}
                    body.update(late)
                    self._emit("action_transition", k, it.t_mono, **body)
                    ctx.n_events += 1
                    if p.get("terminal"):
                        self._on_record_terminal(p.get("record"), p, ctx)
                    continue
                if kind == "post_action":
                    self._write_post_action_row(p)
                    continue
                if kind == "lane_fatal":
                    body = {"source": "lane", **dict(p), **late}
                    self._emit("fatal", k, it.t_mono, **body)
                    ctx.n_events += 1
                    self.calc_termination.note_fatal(f"lane:{p.get('reason')}")
                    continue
                if kind == "vm_healed":
                    self.validity.observe_vm_healed()
            if kind == "tool_result_sent":
                ctx.results_sent.append((float(it.t_mono), dict(p)))
                aid = p.get("action_id")
                rec = self._deferred.get(aid) if aid else None
                if rec is not None:
                    t_claim = float(it.t_mono)
                    lag = None
                    if rec.t_completed is not None:
                        lag = 1000.0 * (
                            t_claim - rebase_stamp(self.clock, rec.t_completed)
                        )
                    self._write_action(
                        dataclasses.replace(
                            rec, t_result_sent=t_claim, delivery_lag_ms=lag
                        )
                    )
            elif kind == "usage":
                try:
                    self.budget.record_usage("gemini", dict(p))
                except Exception as e:  # noqa: BLE001 - an unpriceable usage is recorded, never fatal
                    logger.error(f"calc budget: usage not recorded: {e!r}")
            elif kind == "frame_sent":
                # passive frames and perception images both count when they show the item (CV5, D7)
                if p.get("kind") in ("passive", "perception") and p.get("t_capture") is not None:
                    self._emit_anchor_list(
                        self.anchors.observe_frame_sent(float(it.t_mono), p), ctx
                    )
            elif kind == "capture":
                seq, t_resp = p.get("seq"), p.get("t_resp")
                if isinstance(t_resp, (int, float)):
                    t_resp = rebase_stamp(self.clock, float(t_resp))
                    if self._last_capture is not None:
                        gap = t_resp - self._last_capture[1]
                        if gap > gap_max:
                            self._emit(
                                "capture_gap",
                                k,
                                t_resp,
                                gap_s=gap,
                                from_seq=self._last_capture[0],
                                to_seq=seq,
                                max_gap_s=gap_max,
                            )
                            ctx.n_events += 1
                    self._last_capture = (seq, t_resp)
            elif kind == "probe_snapshot":
                if p.get("in_flight") is not None:
                    ctx.probe_in_flight = bool(ctx.probe_in_flight) or bool(
                        p.get("in_flight")
                    )
            elif kind == "budget_halt":
                self.calc_termination.note_budget_halt(p)
            elif (
                kind == "session.reconnect"
                and p.get("phase") == "ok"
                and p.get("reason") != "rtt_gate"
            ):
                # an in-episode reconnect (ADAPTER Section 9): the slot grid restarts (C-13) and the
                # gap is a validity flag (C-33); the RTT gate's pre-loop reconnects are neither
                if self.sender is not None:
                    self.sender.reanchor(float(it.t_mono))
                    self._last_slot = None
                self.validity.add("session_gap", f"reconnect at t_mono {it.t_mono}")
            se = p.get("server_epoch")
            if (
                isinstance(se, int)
                and not isinstance(se, bool)
                and se > self._server_epoch
            ):
                self._server_epoch = se
            self.activity.observe(it)
            body = dict(p) if isinstance(it.payload, Mapping) else {"value": it.payload}
            body.update(late)
            self._emit(kind, k, it.t_mono, **body)
            ctx.n_events += 1
        self.builder.observe(items)
        self.executor.observe(items, tick=k)

    def _route_user(self, ctx: _TickCtx, chunk: Any) -> None:
        """S4 (and the tick 0 chunk): ui_actions, requests, stop, user events, cue schedule."""
        orch, k, t0 = ctx.orch, ctx.k, ctx.t0
        user = orch.user
        ctx.user_chunk = chunk
        ui = [
            a
            for a in (getattr(chunk, "ui_actions", None) or [])
            if isinstance(a, UIAction)
        ]
        kept = self.sham.filter_ui_actions(ui, t0, tick=k)
        kept_ids = {a.action_id for a in kept}
        for a in ui:
            entry: dict[str, Any] = {
                "action_id": a.action_id,
                "kind": a.kind,
                "source": a.source,
            }
            if a.action_id not in kept_ids:
                entry["sham"] = True
            else:
                try:
                    snap = self.lane.submit(record_from_ui_action(a, t_issued=t0))
                    entry["state"] = _state_name(snap.state)
                except Exception as e:  # noqa: BLE001 - a refused user action never ends the episode
                    entry["error"] = f"{type(e).__name__}: {e}"
                    logger.error(
                        f"calc: user action {a.action_id} not submitted: {e!r}"
                    )
                    self.validity.add(
                        "harness_request", f"user action {a.action_id}: {e}"
                    )
            ctx.ui_rows.append(entry)
        self.executor.apply(user.take_harness_requests(), t0, tick=k)
        if (
            orch.user_stop_seen_tick is not None
            and self.calc_termination.stop_seen_t is None
        ):
            self.calc_termination.note_stop(t0, k)
        for ev in user.take_events():
            self._emit_user_event(ev, ctx)
        for v in user.take_view_records():
            self.writer.put("views.jsonl", dict(to_jsonable(v)), "jsonl")
        tta = getattr(chunk, "turn_taking_action", None)
        beat_id = getattr(tta, "beat_id", None)
        if (
            getattr(chunk, "contains_speech", False)
            and getattr(tta, "source", None) == "beat"
            and beat_id in self._cue_pending
        ):
            cue = self._cue_pending.pop(beat_id)
            self._cue_wire_due.append(
                {
                    "beat_id": beat_id,
                    "cue_tick": k,
                    "wire_tick": k + self.lag,
                    "bound_action_id": cue.get("bound_action_id"),
                }
            )
        row = user.tick_row(orch.user_state) or {}
        ctx.user_row = {
            "contains_speech": bool(getattr(chunk, "contains_speech", False)),
            "source": row.get("user_source"),
            "beat_active": row.get("user_beat_active"),
            "epoch": row.get("user_epoch"),
            "ui_actions": ctx.ui_rows,
            "plan_in_flight": row.get("user_plan_in_flight"),
            "frame_seq": row.get("user_frame_seq"),
        }

    def _emit_user_event(self, ev: Mapping[str, Any], ctx: _TickCtx) -> None:
        ev = dict(ev)
        kind = str(ev.pop("kind", "user_event"))
        if kind == USER_TTS_ALIGNMENT_KIND:
            # a record file, not an event (F1): audio/user_tts_alignments.jsonl, pinned in MANIFEST
            row = {k: v for k, v in ev.items() if k not in ("tick", "t_mono")}
            self.writer.put(USER_TTS_ALIGNMENTS_FILE, dict(to_jsonable(row)), "jsonl")
            return
        tick = ev.pop("tick", None)
        t = ev.pop("t_mono", None)
        tick = tick if isinstance(tick, int) and not isinstance(tick, bool) else ctx.k
        t = (
            float(t)
            if isinstance(t, (int, float)) and not isinstance(t, bool)
            else ctx.t0
        )
        self._emit(kind, tick, t, **ev)
        ctx.n_events += 1
        if kind == "user_beat_cue" and ev.get("beat_id"):
            self._cue_pending[str(ev["beat_id"])] = {
                "bound_action_id": ev.get("bound_action_id")
            }
        elif (
            kind == "sham_gesture"
            and self._pointer_beat is not None
            and ev.get("beat_id") == self._pointer_beat
            and not self._pointer_anchored
        ):
            # the sham setting: the anchor is the sham's would-be completion, labelled sham (C-13)
            t_move = float(ev.get("t", t))
            self._pointer_anchored = True
            self._emit_anchor_list(
                self.anchors.set_pointer(
                    f"sham:{self._pointer_beat}",
                    t_move + float(ev.get("move_s") or 0.0),
                    sham=True,
                ),
                ctx,
            )

    def _emit_cue_wire(
        self, ctx: _TickCtx, audio_in: Optional[Mapping[str, Any]]
    ) -> None:
        """C-28: the beat line queued at tick j reaches Gemini during tick j + lag."""
        due = [d for d in self._cue_wire_due if d["wire_tick"] <= ctx.k]
        for d in due:
            self._cue_wire_due.remove(d)
            t_first = (
                audio_in.get("t_first_send") if isinstance(audio_in, Mapping) else None
            )
            offset = None
            aid = d.get("bound_action_id")
            if aid and t_first is not None:
                rec = self.lane.record(aid)
                if rec is not None:
                    offset = 1000.0 * (
                        float(t_first) - rebase_stamp(self.clock, rec.t_issued)
                    )
            self._emit(
                "cue_wire",
                ctx.k,
                float(t_first) if t_first is not None else ctx.t0,
                beat_id=d["beat_id"],
                cue_tick=d["cue_tick"],
                wire_tick=ctx.k,
                t_first_send=t_first,
                offset_from_issue_ms=offset,
            )

    def _on_decided(self, k: int, t0: float) -> None:
        term = self.calc_termination
        self._emit(
            "episode_phase",
            k,
            t0,
            phase="END",
            reason=term.reason.value if term.reason else None,
            end_reason=term.end_reason,
        )
        if term.reason is TerminationReason.MAX_STEPS:
            self._emit_pending_at_horizon(k, t0)
        if term.end_reason == "budget_halt":
            self.validity.add("budget", "per-episode cap reached")
        if term.end_reason == "wall_timeout":
            self.validity.add(
                "wall_timeout", "the --timeout backstop ended the episode"
            )

    def _emit_pending_at_horizon(self, k: int, t0: float) -> None:
        orch = self.orch
        phases: dict[str, Any] = {}
        controller = getattr(getattr(orch, "user", None), "controller", None)
        if controller is not None and callable(getattr(controller, "phase", None)):
            for b in self.plot.beats:
                try:
                    phases[b.beat_id] = _state_name(controller.phase(b.beat_id))
                except Exception:  # noqa: BLE001 - a beat the controller does not track
                    phases[b.beat_id] = None
        pending = self.builder.pending_action_ids()
        queue = getattr(
            getattr(orch, "user_state", None), "output_streaming_queue", None
        )
        self._emit(
            "pending_at_horizon",
            k,
            t0,
            beats=phases,
            pending_actions=pending,
            open_user_chunks=len(queue) if queue is not None else None,
        )

    def note_termination(self, reason: TerminationReason) -> None:
        """The orchestrator's final reason (vendor backstops included); first reason wins."""
        if self.calc_termination.reason is not None:
            return
        ctx = self._ctx
        self.calc_termination.note_external(
            reason, ctx.t0 if ctx else None, ctx.k if ctx else None
        )
        if ctx is not None:
            self._on_decided(ctx.k, ctx.t0)

    def on_loop_failure(self, exc: BaseException, *, tick: int) -> None:
        """A tick raised (C-19 item 3): fatal infrastructure; quiesce and outcome still run."""
        detail = f"{type(exc).__name__}: {exc}"
        self._loop_failure = detail
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        logger.error(f"calc loop failure at tick {tick}: {detail}\n{tb}")
        t = float(self.clock.now())
        try:
            self._emit(
                "fatal", tick, t, source="loop", error=detail, traceback_tail=tb[-4000:]
            )
        except Exception as e:  # noqa: BLE001
            logger.error(f"calc: fatal event not written: {e!r}")
        self.calc_termination.note_fatal(f"loop:{detail}")
        self.calc_termination.note_external(
            TerminationReason.INFRASTRUCTURE_ERROR, t, tick
        )
        self._emit(
            "episode_phase",
            tick,
            t,
            phase="END",
            reason="infrastructure_error",
            end_reason="fatal",
        )

    # =========================================================================================
    # POST-LOOP (C-20)
    # =========================================================================================
    def _status_for(self, reason: Optional[TerminationReason]) -> str:
        if reason is TerminationReason.USER_STOP:
            return "complete"
        if reason is TerminationReason.MAX_STEPS:
            return "capped"
        return "partial"

    def _drain_all(self, tick: int) -> None:
        """Post-loop: record everything still in the inbox (loop thread)."""
        ctx = _TickCtx(
            orch=self.orch, k=tick, t0=float(self.clock.now()), deadline=0.0, pace=None
        )
        items = self.inbox.drain(math.inf, tick=tick)
        self._apply_drained(items, ctx)
        self.executor.take_acks()

    def _stop_user(self, timeout_s: float, errors: list[dict[str, Any]]) -> None:
        if self._user_stopped or self.orch is None:
            return
        self._user_stopped = True
        orch = self.orch
        exc: list[BaseException] = []

        def run() -> None:
            try:
                orch.user.stop(
                    None, orch.user_state, tool_results=orch.pending_user_tool_results
                )
            except BaseException as e:  # noqa: BLE001
                exc.append(e)

        th = threading.Thread(target=run, name="calc-user-stop", daemon=True)
        th.start()
        th.join(max(0.0, timeout_s))
        if th.is_alive():
            errors.append(
                {"step": "user_stop", "error": f"user.stop exceeded {timeout_s} s"}
            )
            logger.error(f"calc: user.stop did not return within {timeout_s} s")
        elif exc:
            errors.append({"step": "user_stop", "error": repr(exc[0])})

    def _stop_agent(self, errors: list[dict[str, Any]]) -> None:
        if self._agent_stopped:
            return
        self._agent_stopped = True
        orch = self.orch
        try:
            if orch is not None:
                orch.agent.stop(
                    None, orch.agent_state, tool_results=orch.pending_agent_tool_results
                )
        except Exception as e:  # noqa: BLE001
            errors.append({"step": "agent_stop", "error": repr(e)})
        try:
            self.adapter.close()  # idempotent; covers an agent that does not own its adapter
        except Exception as e:  # noqa: BLE001
            errors.append({"step": "adapter_close", "error": repr(e)})

    def end_episode(self) -> dict[str, Any]:
        """C-20 in the shutdown order; returns ``simulation.info["calc"]``. Never raises an Exception."""
        if self._ended is not None:
            return self._ended
        c = self.cfg.calc
        orch = self.orch
        k = orch.ticks[-1].tick_id if orch is not None and orch.ticks else 0
        errors: list[dict[str, Any]] = []
        order: list[str] = []
        out: dict[str, Any] = {}

        def step(name: str, fn: Callable[[], Any]) -> Any:
            order.append(name)
            try:
                return fn()
            except Exception as e:  # noqa: BLE001 - shutdown continues; the error is recorded
                logger.error(f"calc end_episode {name}: {e!r}")
                errors.append({"step": name, "error": f"{type(e).__name__}: {e}"})
                return None

        t_end0 = time.monotonic()
        self._emit("episode_phase", k, self.clock.now(), phase="QUIESCE")
        # 1. freeze: later agent calls go ORPHANED (frozen) and are answered while Live is open
        step("freeze", lambda: self.lane.freeze({Actor.AGENT, Actor.USER}, "quiesce"))
        # 2. quiesce the lane, then the perception worker
        q = step("quiesce", lambda: self.lane.quiesce(c.outcome.drain_timeout_s))
        if q is not None:
            out["quiesce"] = {
                "orphaned": list(q.orphaned),
                "waited_action_id": q.waited_action_id,
                "timed_out": q.timed_out,
                "wait_ms": q.wait_ms,
            }
            self._emit("quiesce", k, self.clock.now(), **out["quiesce"])
        if self.perception is not None:
            res = step(
                "perception_close",
                lambda: self.perception.close(c.outcome.perception_close_timeout_s),
            )
            if res is not None:
                dropped = list(res.get("dropped") or [])
                if dropped:
                    self._emit(
                        "perception_dropped",
                        k,
                        self.clock.now(),
                        call_ids=dropped,
                        n=len(dropped),
                    )
                for r in res.get("degraded_reasons") or ():
                    if r not in self._extra_reasons:
                        self._extra_reasons.append(r)
                out["perception_close"] = dict(res)
        # 3. stop user (cancel-and-join with a bound), 4. stop agent (closes Live)
        order.append("user_stop")
        self._stop_user(c.outcome.user_stop_timeout_s, errors)
        if orch is not None:
            # requests the user emits while stopping (a final disarm or release) come after the loop: the lane
            # is frozen, so they are recorded and not executed
            late = (
                step(
                    "user_requests_after_loop",
                    lambda: orch.user.take_harness_requests(),
                )
                or []
            )
            out["requests_after_loop"] = [
                {
                    "request_id": getattr(r, "request_id", None),
                    "kind": getattr(r, "kind", None),
                    "beat_id": getattr(r, "beat_id", None),
                }
                for r in late
            ]
            step(
                "user_events",
                lambda: [
                    self._emit_user_event(ev, self._post_ctx(k))
                    for ev in orch.user.take_events()
                ],
            )
            step(
                "view_records",
                lambda: [
                    self.writer.put("views.jsonl", dict(to_jsonable(v)), "jsonl")
                    for v in orch.user.take_view_records()
                ],
            )
            step(
                "plot_log",
                lambda: self.writer.put(
                    PLOT_LOG_FILE,
                    json.dumps(to_jsonable(orch.user.plot_log()), indent=1).encode(),
                    "file",
                ),
            )
        order.append("agent_stop")
        self._stop_agent(errors)
        if orch is not None:
            orch._participants_stopped = True
        step("drain_after_stop", lambda: self._drain_all(k))
        # 5. notification close, final capture, final probe
        close = step(
            "notify_close", lambda: self.apparatus.close_notification("quiesce")
        )
        if close is not None:
            step(
                "notify_close_wait",
                lambda: self.apparatus.wait_terminal(
                    close, 2.0 * c.vm.timeouts.execute_s
                ),
            )
        step(
            "final_capture",
            lambda: self.capturer.capture_now(
                timeout_s=c.screen.capture_now_timeout_s, after_t=self.clock.now()
            ),
        )
        read_bound = c.vm.timeouts.read_op_s * (c.vm.read_retries + 1)
        final_row = step(
            "final_probe", lambda: self.probe.await_snapshot("final", read_bound)
        )
        snap = (
            (final_row or {}).get("snapshot")
            if isinstance(final_row, Mapping)
            else None
        )
        modified = snap.get("modified") if isinstance(snap, Mapping) else None
        # 6. fetch before postconfig
        cw = self.sidecar.get("calcworld") or {}
        input_sha = seed_record(self.seed, call=self.cfg.call).get("input_sha256")
        # slice 9: a scenario task has no result workbook and no harness save; the world's collect hook
        # fetches what its checks read (steps 6 to 8 are recorded as skipped)
        fetch = (lambda: None) if self.scenario_task else (
            lambda: self.vm.get_file(str(cw["file"]), c.vm.timeouts.file_s))
        if self.scenario_task:
            self._emit("result_fetch_skipped", k, self.clock.now(), reason="scenario task: desktop.hooks.collect")
        pre = step("fetch_pre", fetch)
        sha_pre = _sha256(pre) if isinstance(pre, (bytes, bytearray)) else None
        if sha_pre is not None:
            self.writer.put(PRE_POSTCONFIG_FILE, bytes(pre), "file")
            self._emit(
                "file_fetched",
                k,
                self.clock.now(),
                which="pre_postconfig",
                sha256=sha_pre,
                bytes=len(pre),
            )
        # 7. postconfig (sidecar evaluator.postconfig verbatim, APPARATUS lane records)
        postconfig_ok: Optional[bool] = None
        postconfig_dialog: Optional[str] = None
        # the harness's own save only when the agent saved fewer times than outcome.harness_save_below_agent_saves
        below = c.outcome.harness_save_below_agent_saves
        agent_saves = _agent_saves(self.lane)
        run_postconfig = c.outcome.run_postconfig and (below is None or agent_saves < below) \
            and not self.scenario_task  # slice 9: no harness save in a scenario task
        out["agent_saves"] = agent_saves
        if c.outcome.run_postconfig and not run_postconfig:
            self._emit("postconfig_skipped", k, self.clock.now(), agent_saves=agent_saves, below=below)
        if run_postconfig:
            recs = (
                step(
                    "postconfig", lambda: self.apparatus.postconfig(dict(self.sidecar))
                )
                or []
            )
            states = []
            deadline = time.monotonic() + c.outcome.postconfig_budget_s
            for r in recs:
                fin = step(
                    "postconfig_wait",
                    lambda r=r: self.apparatus.wait_terminal(
                        r, max(0.0, deadline - time.monotonic())
                    ),
                )
                states.append(_state_name(fin.state) if fin is not None else None)
            snap_pc = step(
                "postconfig_view",
                lambda: self.geometry.refresh("postconfig", wait_s=read_bound),
            )
            if snap_pc is not None:
                postconfig_dialog = getattr(snap_pc, "dialog", None)
            self._emit(
                "postconfig",
                k,
                self.clock.now(),
                steps=states,
                dialog=postconfig_dialog,
            )
            out["postconfig_steps"] = states
        # 8. fetch the result
        res_bytes = step("fetch_result", fetch)
        sha_res = (
            _sha256(res_bytes) if isinstance(res_bytes, (bytes, bytearray)) else None
        )
        result_path = (self.calc_dir / self.result_file).resolve()
        if sha_res is not None:
            self.writer.put(self.result_file, bytes(res_bytes), "file")
            self._emit(
                "file_fetched",
                k,
                self.clock.now(),
                which="result",
                sha256=sha_res,
                bytes=len(res_bytes),
            )
        if c.outcome.run_postconfig and not self.scenario_task:  # slice 9
            states = out.get("postconfig_steps") or []
            if not states or any(s != ActionState.COMPLETED.value for s in states):
                postconfig_ok = False
            elif sha_res is not None and sha_pre is not None and sha_res != sha_pre:
                postconfig_ok = True
            elif modified is False:
                postconfig_ok = True
            elif modified is True:
                postconfig_ok = False
        # 9. stop capturer and readers, close the lane, record what is left
        if self.desktop_audio is not None:
            step("desktop_audio_close", self._close_desktop_audio)  # desktop sound
        stats = step("capturer_stop", lambda: self.capturer.stop(2.0))
        if stats is not None:
            step("validity_capture", lambda: self.validity.observe_capture(stats))
        step("reader_close", lambda: self.reader.close(2.0))
        step("geometry_flush", lambda: self.geometry.flush_records())
        step("probe_flush", lambda: self.probe.flush_records())
        step("lane_close", lambda: self.lane.close(2.0))
        step("drain_final", lambda: self._drain_all(k))
        if callable(getattr(self.cfg.call, "world_hook", None)) and (self.cfg.call.desktop.get("hooks") or {}).get(
                "collect"):  # desktop.hooks.collect: the world's end state, while the VM is up
            out["world_collect"] = step("world_collect", self._world_collect)
        step(
            "deferred_actions",
            lambda: [self._write_action(r) for r in list(self._deferred.values())],
        )
        step("inbox_close", lambda: self.inbox.close())
        step("budget_settle", lambda: self.budget.settle())
        if self._plot_plan is not None:
            step(
                "plot_plan",
                lambda: self._put_json(
                    PLOT_PLAN_FILE,
                    {**self._plot_plan, "regions": self.regions.history(),
                     **({"regions_lazy": self.regions.lazy_report()}
                        if getattr(self.regions, "lazy_report", None) else {})},
                ),
            )
        reasons = self._degraded_reasons()
        validity_report = step("validity", lambda: self.validity.evaluate())
        if validity_report is not None:
            self._emit("validity", k, self.clock.now(), **validity_report.to_json())
        step("writer_flush", lambda: self.writer.flush(5.0))
        reason = self.calc_termination.reason or (
            orch.termination_reason if orch is not None else None
        )
        self._status = self._status_for(reason)
        self._timings["end_episode_s"] = time.monotonic() - t_end0
        agent_saved_bytes = (
            (sha_pre != input_sha) if sha_pre is not None and input_sha else None
        )
        # CF4: compare workbook content, not bytes (the postconfig Ctrl+S only restamps ZIP members)
        keys = step(
            "content_keys",
            lambda: _save_content_keys(self.cfg, self.seed, pre, res_bytes),
        ) or {}
        k_pre, k_res, k_in = keys.get("pre"), keys.get("result"), keys.get("input")
        agent_saved_final_bytes = (
            sha_pre == sha_res and sha_pre != input_sha
            if sha_pre and sha_res and input_sha
            else None
        )
        if k_pre and k_res and k_in:
            save_basis = "content"
            agent_saved = k_pre != k_in
            agent_saved_final = k_pre == k_res and k_pre != k_in
        else:  # a file that is not a readable workbook (fakes) keeps the byte comparison
            save_basis = "bytes"
            agent_saved, agent_saved_final = agent_saved_bytes, agent_saved_final_bytes
        info: dict[str, Any] = {
            "task_id": self.task_id,
            "seed": self.seed,
            "world": self.cfg.call.name,
            "scenario": self.cfg.call.scenario,
            "settings_label": self.label,
            "trial_seed": self.trial_seed,
            "simulation_id": self.simulation_id,
            "calc_dir": str(self.calc_dir.resolve()),
            "status": self._status,
            "termination_reason": reason.value if reason is not None else None,
            "end_reason": self.calc_termination.end_reason,
            "termination": self.calc_termination.snapshot(),
            "tool_caps": self._tool_caps_snapshot(),
            "sidecar_used_path": str(self.sidecar_used_path.resolve()),
            "input_sha256": input_sha,
            "pre_postconfig_path": str((self.calc_dir / PRE_POSTCONFIG_FILE).resolve())
            if sha_pre
            else None,
            "pre_postconfig_sha256": sha_pre,
            "result_path": str(result_path) if sha_res else None,
            "result_sha256": sha_res,
            "result_xlsx_b64": (
                base64.b64encode(bytes(res_bytes)).decode("ascii")
                if sha_res is not None and c.outcome.inline_b64
                else None
            ),
            "agent_saved": agent_saved,
            "agent_saved_final": agent_saved_final,
            "spend_by_kind": (self.budget.summary() or {}).get("by_kind")
            if callable(getattr(self.budget, "summary", None))
            else None,
            "agent_saved_basis": save_basis,
            "repeated_after_tool": self._repeats_after_tool(),  # X4
            "save_content_keys": keys or None,
            "agent_saved_bytes": agent_saved_bytes,
            "agent_saved_final_bytes": agent_saved_final_bytes,
            "modified_at_end": modified,
            "postconfig_ok": postconfig_ok,
            "postconfig_dialog": postconfig_dialog,
            "quiesce": out.get("quiesce"),
            "perception_close": out.get("perception_close"),
            "degraded_reasons": reasons,
            "config_sha256": self._config_sha,
            "config_provenance": self.cfg.provenance(),
            "clock_owners": self.clock_owners,
            "participant_lag_ticks": self.lag,
            "lane_errors": self.lane.error_counts()
            if hasattr(self.lane, "error_counts")
            else None,
            "sham_gate_intercepts": self.sham.intercepts,
            "harness_requests_rejected": self.executor.n_rejected,
            "hold_updates_unresolved": self.executor.pending_updates,
            "requests_after_loop": out.get("requests_after_loop", []),
            "shutdown_order": order,
            "shutdown_errors": errors,
            "loop_failure": self._loop_failure,
        }
        if "world_collect" in out:  # only a world with desktop.hooks.collect
            info["world_collect"] = out["world_collect"]
        self._ended = info
        return info

    def _post_ctx(self, k: int) -> _TickCtx:
        return _TickCtx(
            orch=self.orch, k=k, t0=float(self.clock.now()), deadline=0.0, pace=None
        )

    def _degraded_reasons(self) -> list[str]:
        reasons: list[str] = []
        for r in (
            list(getattr(self.pacer, "degraded_reasons", []) or [])
            + list(self.executor.degraded_reasons)
            + list(self._extra_reasons)
        ):
            if r not in reasons:
                reasons.append(r)
        try:
            for r in self.validity.evaluate().degraded_reasons:
                if r not in reasons:
                    reasons.append(r)
        except Exception as e:  # noqa: BLE001
            logger.error(f"calc validity evaluate failed: {e!r}")
        return reasons

    # =========================================================================================
    # FINALIZE (C-26) and lease release
    # =========================================================================================
    def run_meta(
        self,
        *,
        status: Optional[str] = None,
        fatal_stage: Optional[str] = None,
        error: Optional[str] = None,
    ) -> dict[str, Any]:
        """The caller part of ``run_meta.json`` (the RunLogger adds the computed keys)."""
        meta: dict[str, Any] = {
            "world": self.cfg.call.name,
            "status": status or self._status or "partial",
            "degraded_reasons": self._degraded_reasons(),
            "halted": bool(self.budget.halted) if self.budget is not None else False,
            "fatal_stage": fatal_stage,
            "config_sha256": self._config_sha,
            "clock_owners": self.clock_owners,
            "participant_lag_ticks": self.lag,
            "timings": {
                **self._timings,
                "pacer": self.pacer.stats() if hasattr(self.pacer, "stats") else None,
                "inbox": self.inbox.stats() if hasattr(self.inbox, "stats") else None,
            },
            "started": self._started_iso,
            "ended": _utc_iso(),
            "end_reason": self.calc_termination.end_reason,
            "stages_done": list(self.stages_done),
            "tool_caps": self._tool_caps_snapshot(),  # limits, per-tool counts, firings
        }
        if self.desktop_audio is not None:  # desktop sound: the tap's counts (underruns, drops, ticks heard)
            try:
                meta["desktop_audio"] = {
                    **self.desktop_audio.to_json(),
                    "tap": self._desktop_stats or dict(self.desktop_audio.tap.stats()),
                }
            except Exception as e:  # noqa: BLE001 - run_meta must still be written
                meta["desktop_audio"] = {"error": repr(e)}
        if error is not None:
            meta["error"] = error
        user_config = getattr(getattr(self.orch, "user", None), "effective_config", None)
        if callable(user_config):  # ComputerUseWorld: the screen user's effective settings (CalcWorld: absent)
            try:
                meta["user_config"] = user_config()
            except Exception as e:  # noqa: BLE001 - run_meta must still be written
                meta["user_config"] = {"error": repr(e)}
        # silence policy: the settings and every note and nudge (tau2.user.silence), when the user
        # keeps a silence clock
        silence = getattr(getattr(self.orch, "user", None), "silence_record", None)
        if callable(silence):
            try:
                meta["silence"] = silence()
            except Exception as e:  # noqa: BLE001 - run_meta must still be written
                meta["silence"] = {"error": repr(e)}
        return meta

    def _tool_caps_snapshot(self) -> Optional[dict[str, Any]]:
        """the adapter's tool-call cap counts (None when it keeps none)."""
        snap = getattr(self.adapter, "tool_caps_snapshot", None)
        if not callable(snap):
            return None
        try:
            return snap()
        except Exception as e:  # noqa: BLE001 - a measure never fails the record
            return {"error": repr(e)}

    def _repeats_after_tool(self) -> Optional[dict[str, Any]]:
        """X4: repeats after a tool reply, measured from this call's ``events.jsonl`` (None when unreadable)."""
        try:
            from tau2.domains.calc.repeats import repeats_summary

            path = self.calc_dir / "events.jsonl"
            return repeats_summary(path) if path.is_file() else None
        except Exception as e:  # noqa: BLE001 - a measure never fails the record
            logger.warning(f"calc repeated_after_tool not measured: {e!r}")
            return None

    def finalize_record(
        self, outcome: Optional[Mapping[str, Any]] = None
    ) -> dict[str, Any]:
        """FINALIZE (C-26): ``outcome.json`` (when given), then ``MANIFEST.sha256`` and ``run_meta.json``
 last through ``RunLogger.finalize``; then the lease is released. Idempotent, never raises."""
        if self._final_meta is not None:
            return self._final_meta
        try:
            if outcome is not None:
                self.writer.put(OUTCOME_FILE, dict(to_jsonable(dict(outcome))), "file")
        except Exception as e:  # noqa: BLE001
            logger.error(f"calc outcome.json not queued: {e!r}")
        meta = self.logger.finalize(self.run_meta())
        self._final_meta = meta
        self.release()
        with _RUNTIMES_LOCK:
            _RUNTIMES.pop(self.simulation_id, None)
        return meta

    def release(self) -> None:
        """Release the VM lease once (also called by the calc Environment's ``close``)."""
        if self._released:
            return
        self._released = True
        try:
            self.lease.release()
        except Exception as e:  # noqa: BLE001
            logger.error(f"calc lease release failed: {e!r}")

    # =========================================================================================
    # abort (C-19)
    # =========================================================================================
    def abort(self, stage: str, error: Optional[BaseException]) -> AbortReport:
        """Idempotent cleanup after a pre-loop or loop failure (C-19); never raises.

 Order: freeze the lane; stop the user (bounded) and the agent (closes Live; the adapter is
 closed too); close a shown notification; stop and join the perception worker, capturer,
 readers and lane worker (2 s each); record what is left in the inbox; settle the budget;
 release the lease; ``infra_gate.json`` (partial when the gate did not finish); and
 ``run_meta.json`` last (status ``budget_refused``, ``infra_gate_failed`` or ``partial``).
 """
        if self._abort_report is not None:
            return self._abort_report
        if stage not in FATAL_STAGES:
            stage = "loop"
        if isinstance(error, CalcPreloopError):
            status = error.status
        elif stage == "loop":
            status = "partial"
        else:
            status = "infra_gate_failed"
        detail = f"{type(error).__name__}: {error}" if error is not None else None
        steps: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        def step(name: str, fn: Callable[[], Any]) -> None:
            try:
                fn()
                steps.append({"step": name, "ok": True})
            except BaseException as e:  # noqa: BLE001 - abort never raises
                steps.append(
                    {"step": name, "ok": False, "error": f"{type(e).__name__}: {e}"}
                )

        logger.error(f"calc abort at stage {stage}: {detail}")
        step("freeze", lambda: self.lane.freeze({Actor.AGENT, Actor.USER}, "abort"))
        self._stop_user(2.0, errors)
        steps.append(
            {
                "step": "user_stop",
                "ok": not any(e["step"] == "user_stop" for e in errors),
            }
        )
        self._stop_agent(errors)
        steps.append(
            {
                "step": "agent_stop",
                "ok": not any(
                    e["step"] in ("agent_stop", "adapter_close") for e in errors
                ),
            }
        )
        if self.orch is not None:
            self.orch._participants_stopped = True
        step("notify_close", lambda: self.apparatus.close_notification("quiesce"))
        if self.perception is not None:
            step("perception_close", lambda: self.perception.close(2.0))
        if self.desktop_audio is not None:
            step("desktop_audio_close", self._close_desktop_audio)  # desktop sound
        step("capturer_stop", lambda: self.capturer.stop(2.0))
        step("reader_close", lambda: self.reader.close(2.0))
        step("lane_close", lambda: self.lane.close(2.0))
        step("geometry_flush", lambda: self.geometry.flush_records())
        step("probe_flush", lambda: self.probe.flush_records())
        step(
            "record_inbox",
            lambda: self._drain_all(
                self.orch.ticks[-1].tick_id if self.orch and self.orch.ticks else 0
            ),
        )
        step(
            "deferred_actions",
            lambda: [self._write_action(r) for r in list(self._deferred.values())],
        )
        step("inbox_close", lambda: self.inbox.close())
        step("budget_settle", lambda: self.budget.settle())
        step("lease_release", self.release)
        infra = (
            dict(self._infra_json)
            if self._infra_json is not None
            else {"ok": False, "checks": []}
        )
        if "P4" not in self.stages_done:
            infra["partial"] = True
        infra["aborted_at"] = stage
        infra["error"] = detail
        step("infra_gate_json", lambda: self._put_json(INFRA_GATE_FILE, infra))
        meta: Optional[dict[str, Any]] = None
        try:
            meta = self.logger.finalize(
                self.run_meta(status=status, fatal_stage=stage, error=detail)
            )
            steps.append({"step": "run_meta", "ok": True})
        except BaseException as e:  # noqa: BLE001
            steps.append({"step": "run_meta", "ok": False, "error": repr(e)})
        self._final_meta = meta
        steps.extend(
            {"step": e["step"], "ok": False, "error": e["error"]} for e in errors
        )
        self._abort_report = AbortReport(
            stage=stage, status=status, error=detail, steps=tuple(steps), run_meta=meta
        )
        with _RUNTIMES_LOCK:
            _RUNTIMES.pop(self.simulation_id, None)
        return self._abort_report
