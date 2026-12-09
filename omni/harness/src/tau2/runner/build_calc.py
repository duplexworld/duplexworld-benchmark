# the calc episode builder, BUILD B1 to B12 (CHANGES_TAUVOICE Section 2.1, C-25; ADAPTER Section 2)
"""Build one episode of a desktop-VM world: every part constructed, nothing started, nothing connected.

``build_calc_orchestrator`` is the orchestrator builder ``tau2.domains.calc.register`` registers for the
calc domain (C-22): ``runner/build.py`` ``build_voice_orchestrator`` delegates to it. It follows Section 2.1
BUILD in order:

- B1 the call (world, scenario, settings) and its config (strict, C-24), seed from the task id (C-23),
 verified sidecar, ``derive_seed`` seeds (C-29, never ``hash``), ``sidecar_used.json`` in the run directory;
- B2 ``VMLease`` (object only), ``EpisodeClock`` (``episode_t0`` unset), ``HarnessInbox``, ``RunLogger``,
 ``ArtifactWriter`` and ``AudioIndex`` (closed), the ``Pacer``;
- B3 ``VMClient`` (base_url unset until the reset) and the ``InputLane`` (worker not started);
- B4 ``FrameRing``, ``KeyframeLog``, ``VMReader``, ``GeometryService``, the user mask, ``ScreenCapturer``,
 ``StateProbe`` (shared ``SnapshotSeq``), ``RegionResolver`` and ``Apparatus``;
- B5 ``AgentSetup.from_config``: the agent side of the settings, its setup written as ``setup_sent.json``;
- B6 ``CalcGeminiAdapter(tick_duration_ms=200, audio_format=PCM16 16 kHz, agent_setup, send_audio_instant=False,
 transport="wire")``;
- B7 ``HostToolRouter``, ``AgentFrameSender`` (with frames), ``PerceptionExecutor`` (with perception
 tools), the lane's terminal callbacks around ``adapter.bind`` (C-7 order) and the gates;
- B8 ``CalcRuntime`` and ``check_required``;
- B9 ``DiscreteTimeAudioNativeAgent(adapter=adapter, owns_adapter=True, stop_function_name=None)``;
- B10 the world's user: its ``desktop.user.builder`` hook with a ``UserBuildContext`` (USER_SIM 9);
- B11 the plot: the user's plot (when it has one) and the runtime's ``audience=apparatus`` plot load at the
 same time scale;
- B12 ``CalcFullDuplexOrchestrator(..., hooks=runtime)`` (which calls ``runtime.attach``).

A failure at stage Bn raises ``CalcPreloopError(stage="Bn")`` (exit code 3 through the batch runner); the
record still gets ``run_meta.json`` (status ``infra_gate_failed`` or ``budget_refused``) and the lease is
released.

The all-fake stack (``run.clock = manual``, C-2, C-24, C-30) replaces the VM transport, the OSWorld shim,
the Live transport, TTS and the Luna model with an ``OfflineStack`` installed through ``offline_stack``
(or passed as ``offline=``); the rest of the stack is the real code. A manual clock without an offline
stack, or an offline stack on the wall clock, is refused at B1.

``build_infra_stack(cfg, *, seed)`` builds the B2 to B4 parts for ``python -m tau2.domains.calc.infra``.
"""

from __future__ import annotations

import contextlib
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Protocol, runtime_checkable

from loguru import logger

from tau2.data_model.audio import AudioEncoding, AudioFormat
from tau2.domains.calc.errors import CalcConfigError, CalcPreloopError

if TYPE_CHECKING:
    from tau2.data_model.simulation import RunConfig
    from tau2.data_model.tasks import Task
    from tau2.domains.calc.config import CalcConfig
    from tau2.domains.calc.infra import InfraStack
    from tau2.orchestrator.calc_orchestrator import CalcFullDuplexOrchestrator

__all__ = [
    "BUILD_STAGES_IN_ORDER",
    "CALC_PCM16",
    "OfflineStack",
    "BuiltEpisode",
    "offline_stack",
    "set_offline_stack",
    "get_offline_stack",
    "resolve_calc_config",
    "resolve_save_dir",
    "build_calc_orchestrator",
    "build_infra_stack",
]

BUILD_STAGES_IN_ORDER: tuple[str, ...] = tuple(f"B{i}" for i in range(1, 13))
CALC_PCM16 = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=16000)


# =============================================================================================
# The all-fake stack seam (C-2, C-24)
# =============================================================================================


@runtime_checkable
class OfflineStack(Protocol):
    """What the all-fake stack (``run.clock = manual``) supplies in place of the network and the VM.

 Implemented by ``tau2.desktop.testing.world.OfflineWorld``. Every method is called at
 most once per episode, in BUILD order.
 """

    def calc_config(self) -> Optional["CalcConfig"]:
        """The config of the offline run, or None to use the run's own (``calc_options``)."""
        ...

    def make_clock(self, cfg: "CalcConfig") -> Any:
        """B2: the episode clock (``owns_clock = False``)."""
        ...

    def make_shim(self, cfg: "CalcConfig") -> Any:
        """B2: the OSWorld shim the lease resets through (``vm.provider = fake``)."""
        ...

    def vm_session_factory(self, cfg: "CalcConfig") -> Callable[[], Any]:
        """B3: the ``requests.Session`` factory of the real ``OSWorldHTTPVMClient``."""
        ...

    def make_adapter(self, cfg: "CalcConfig", **adapter_kwargs: Any) -> Any:
        """B6: a ``CalcGeminiAdapter`` subclass over a fake Live transport (``adapter_kwargs`` are the
 ``CalcGeminiAdapter`` arguments, ``agent_setup`` included)."""
        ...

    def tts_backend(self, cfg: "CalcConfig") -> Any:
        """B10: the user's TTS backend."""
        ...


    def ledger_path(self, cfg: "CalcConfig") -> Path:
        """B7: the BudgetGate ledger."""
        ...

    def sleep(self) -> Callable[[float], None]:
        """B7: the pre-loop gates' sleep (simulated time)."""
        ...

    def attach(self, built: "BuiltEpisode") -> None:
        """After B12: the fake world binds itself to the built parts (its scheduler watches them)."""
        ...


_OFFLINE_LOCK = threading.Lock()
_OFFLINE: Optional[OfflineStack] = None


def set_offline_stack(stack: Optional[OfflineStack]) -> Optional[OfflineStack]:
    """Install (or clear, with None) the process-wide offline stack; returns the previous one."""
    global _OFFLINE
    if stack is not None and not isinstance(stack, OfflineStack):
        raise TypeError("set_offline_stack needs an OfflineStack (see build_calc.OfflineStack)")
    with _OFFLINE_LOCK:
        prev, _OFFLINE = _OFFLINE, stack
    return prev


def get_offline_stack() -> Optional[OfflineStack]:
    with _OFFLINE_LOCK:
        return _OFFLINE


@contextlib.contextmanager
def offline_stack(stack: OfflineStack) -> Iterator[OfflineStack]:
    """Install ``stack`` for the block (the registered builder then builds the all-fake stack)."""
    prev = set_offline_stack(stack)
    try:
        yield stack
    finally:
        set_offline_stack(prev)


# =============================================================================================
# Built parts
# =============================================================================================


@dataclass
class BuiltEpisode:
    """Every part of one built episode, by name (tests and the offline world read these)."""

    cfg: Any
    task: Any
    seed: str
    trial_seed: int
    simulation_id: str
    calc_dir: Path
    stages: list[str] = field(default_factory=list)
    parts: dict[str, Any] = field(default_factory=dict)
    orchestrator: Any = None

    def __getattr__(self, name: str) -> Any:
        parts = self.__dict__.get("parts") or {}
        if name in parts:
            return parts[name]
        raise AttributeError(name)


class _Build:
    """Stage bookkeeping: an exception inside ``stage("Bn")`` becomes ``CalcPreloopError("Bn")``."""

    def __init__(self, built: BuiltEpisode, record: Optional[list[str]]) -> None:
        self.built = built
        self.record = record

    @contextlib.contextmanager
    def stage(self, name: str, *, status: str = "infra_gate_failed") -> Iterator[None]:
        try:
            yield
        except CalcPreloopError:
            raise
        except BaseException as e:  # BUILD fails closed (C-19): every cause maps to the stage
            raise CalcPreloopError(name, status, detail=f"{type(e).__name__}: {e}") from e
        self.built.stages.append(name)
        if self.record is not None:
            self.record.append(name)


# =============================================================================================
# Config, save dir, seeds
# =============================================================================================


def resolve_calc_config(config: Any, *, calc_config: Any = None, offline: Optional[OfflineStack] = None) -> "CalcConfig":
    """The episode's ``CalcConfig``: the explicit one, else the offline stack's, else the run's ``calc_options``
 (the call the CLI named: ``world``, ``scenario``, ``settings``, with the ``calc_set`` and ``calc_cohort``
 overrides; the call becomes the active one), else the active call's."""
    from tau2.domains.calc.config import load_calc_config

    if calc_config is not None:
        return calc_config
    if offline is not None:
        cfg = offline.calc_config()
        if cfg is not None:
            return cfg
    opts = getattr(config, "calc_options", None) if config is not None else None
    if opts:
        from tau2.desktop.call import activate_call, open_call

        call = open_call(opts["world"], opts.get("scenario"), opts.get("settings") or ())
        activate_call(call)
        overrides = list(opts.get("calc_set") or [])
        if opts.get("calc_cohort") is not None:
            overrides.append(f"run.cohort={opts['calc_cohort']}")
        return load_calc_config(call, overrides)
    return load_calc_config(None)


def resolve_save_dir(config: Any, save_dir: Optional[Path | str] = None) -> Path:
    """Where the run directory lives: ``save_dir`` if given, else ``DATA_DIR/simulations/<save_to>``,
 the same rule as ``runner/batch.py`` ``run_domain`` (an absolute ``save_to`` is used as is).

 Raises:
 CalcConfigError: neither is given (C-26 needs a run directory; the CLI requires --save-to).
 """
    if save_dir is not None:
        return Path(save_dir)
    save_to = getattr(config, "save_to", None) if config is not None else None
    if not save_to:
        raise CalcConfigError(
            "calc needs a run directory: run with --world and a call name (--save-to NAME), C-25, C-26"
        )
    from tau2.utils.utils import DATA_DIR

    return Path(DATA_DIR) / "simulations" / save_to


def _trial_seed(config: Any, seed: Optional[int]) -> int:
    if seed is not None:
        return int(seed)
    cfg_seed = getattr(config, "seed", None) if config is not None else None
    if cfg_seed is not None:
        return int(cfg_seed)
    raise CalcConfigError("calc needs a trial seed (tau2 --seed); it derives every calc seed (C-29)")


# =============================================================================================
# The builder
# =============================================================================================


def build_calc_orchestrator(
    config: "RunConfig",
    task: "Task",
    *,
    seed: Optional[int] = None,
    simulation_id: Optional[str] = None,
    user_voice_settings: Any = None,
    user_persona_config: Any = None,
    hallucination_feedback: Optional[str] = None,
    audio_taps_dir: Optional[Path] = None,
    calc_config: Any = None,
    save_dir: Optional[Path | str] = None,
    offline: Optional[OfflineStack] = None,
    environment: Any = None,
    record: Optional[list[str]] = None,
    stop_after: Optional[str] = None,
) -> "CalcFullDuplexOrchestrator":
    """Build one calc episode (Section 2.1 BUILD B1 to B12). No socket opens and no thread starts.

 Args:
 config: the tau2 ``VoiceRunConfig`` (``seed``, ``save_to``, ``timeout``, ``max_errors``,
 ``audio_native_config.max_steps_ticks``, and ``calc_options`` when the CLI packed them).
 task: an expanded calc task (``<base_task_id>__<seed>``).
 seed: the tau2 per-trial integer seed (C-25 trial_seed); ``config.seed`` when None.
 simulation_id: the tau2 simulation id (the ``sim_<uuid>`` directory); a new uuid when None.
 user_voice_settings, user_persona_config, hallucination_feedback, audio_taps_dir: the stock
 builder's arguments. A world's user takes its voice and persona from the world (USER_SIM 9),
 so they are logged and not used; hallucination retries are refused by the CLI.
 calc_config: a loaded ``CalcConfig`` (else ``resolve_calc_config``).
 save_dir: the run directory root (else ``resolve_save_dir``).
 offline: the all-fake stack (else the installed one, ``offline_stack``).
 environment: the calc ``Environment`` (else the active call's, ``tau2.domains.calc.register.get_environment``).
 record: if given, the stage names are appended as each one completes.
 stop_after: ``"B8"`` stops after the runtime is built and returns the ``BuiltEpisode`` instead of an
 orchestrator (text mode, ``tau2.runner.text_episode``: no voice agent, user or tick loop).

 Raises:
 CalcPreloopError: stage B1 to B12, status ``infra_gate_failed`` (or ``budget_refused`` for a
 billed run the price rules refuse).
 """
    offline = offline if offline is not None else get_offline_stack()
    simulation_id = str(simulation_id) if simulation_id else str(uuid.uuid4())
    built = BuiltEpisode(cfg=None, task=task, seed="", trial_seed=0, simulation_id=simulation_id, calc_dir=Path("."))
    b = _Build(built, record)
    for name, value in (
        ("user_voice_settings", user_voice_settings),
        ("user_persona_config", user_persona_config),
        ("hallucination_feedback", hallucination_feedback),
        ("audio_taps_dir", audio_taps_dir),
    ):
        if value is not None:
            logger.info(f"calc builder: {name} is not used (the world sets its user, USER_SIM 9)")
    try:
        return _build(b, config, task, seed, calc_config, save_dir, offline, environment, stop_after=stop_after)
    except CalcPreloopError as e:
        _fail_closed(built, e)
        raise


def _fail_closed(built: BuiltEpisode, err: CalcPreloopError) -> None:
    """BUILD failed: the runtime (if it exists) aborts; else the record is closed from disk."""
    runtime = built.parts.get("runtime")
    if runtime is not None:
        try:
            runtime.abort(err.stage, err)
        except Exception as e:  # noqa: BLE001 - abort never raises; belt and braces
            logger.error(f"calc builder: abort after {err.stage} failed: {e!r}")
        return
    lease = built.parts.get("lease")
    if lease is not None:
        try:
            lease.release()
        except Exception as e:  # noqa: BLE001
            logger.error(f"calc builder: lease release after {err.stage} failed: {e!r}")
    calc_dir = built.calc_dir
    if calc_dir is None or str(calc_dir) == "." or not Path(calc_dir).exists():
        return
    try:
        from tau2.domains.calc.runlog import finalize_run_dir

        finalize_run_dir(
            calc_dir,
            {
                "world": built.cfg.call.name if built.cfg is not None else None,
                "status": err.status,
                "fatal_stage": err.stage,
                "error": err.detail,
                "degraded_reasons": [],
                "halted": False,
                "participant_lag_ticks": None,
                "stages_done": list(built.stages),
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.error(f"calc builder: run_meta.json after {err.stage} failed: {e!r}")


def _build(
    b: _Build,
    config: Any,
    task: Any,
    seed: Optional[int],
    calc_config: Any,
    save_dir: Optional[Path | str],
    offline: Optional[OfflineStack],
    environment: Any,
    stop_after: Optional[str] = None,
) -> "CalcFullDuplexOrchestrator":
    if stop_after not in (None, "B8"):
        raise ValueError(f"stop_after must be None or 'B8', got {stop_after!r}")
    built = b.built
    p = built.parts

    # ------------------------------------------------------------------ B1
    with b.stage("B1"):
        from tau2.domains.calc.config import check_billed_run, sham_flags
        from tau2.domains.calc.environment import (
            get_sidecar,
            seed_from_task_id,
            user_seed_slots,
        )
        from tau2.domains.calc.runlog import calc_dir_for
        from tau2.domains.calc.vm.lease import write_sidecar_used
        from tau2.orchestrator.calc_types import CalcSeeds

        cfg = resolve_calc_config(config, calc_config=calc_config, offline=offline)
        built.cfg = cfg
        c = cfg.calc
        manual = c.run.clock == "manual"
        if manual and offline is None:
            raise CalcConfigError(
                "run.clock = manual is the all-fake stack (C-24): install one with "
                "tau2.runner.build_calc.offline_stack(...)"
            )
        if offline is not None and not manual:
            raise CalcConfigError("the offline stack runs only with run.clock = manual (C-3)")
        if manual and c.vm.provider != "fake":
            raise CalcConfigError("run.clock = manual needs vm.provider = fake (C-24)")
        call = cfg.call
        seed_id = seed_from_task_id(task.id, call=call)
        trial_seed = _trial_seed(config, seed)
        built.seed, built.trial_seed = seed_id, trial_seed
        seeds = CalcSeeds.derive(trial_seed, task.id, seed_id)
        sidecar = get_sidecar(seed_id, call=call)
        slots = user_seed_slots(seed_id, call=call)
        arm_flags = sham_flags(cfg)
        root = resolve_save_dir(config, save_dir)
        calc_dir = calc_dir_for(root, task.id, built.simulation_id)
        calc_dir.mkdir(parents=True, exist_ok=True)
        built.calc_dir = calc_dir
        sidecar_used = write_sidecar_used(sidecar, calc_dir)
        p.update(seeds=seeds, sidecar=sidecar, slots=slots, arm_flags=arm_flags, sidecar_used=sidecar_used, save_dir=root)
        if not manual:
            try:
                check_billed_run(cfg)  # C-24 price and cap rules for a billed run, before anything is built
            except CalcConfigError as e:
                raise CalcPreloopError("B1", "budget_refused", detail=str(e)) from e

    tick_s = float(c.run.tick_s)

    # ------------------------------------------------------------------ B2
    with b.stage("B2"):
        from tau2.domains.calc.runlog import ArtifactWriter, AudioIndex, RunLogger
        from tau2.domains.calc.vm.lease import VMLease
        from tau2.orchestrator.calc_clock import Pacer, WallEpisodeClock
        from tau2.orchestrator.calc_inbox import HarnessInbox

        lease = VMLease.acquire(cfg, shim=offline.make_shim(cfg) if offline is not None else None)
        p["lease"] = lease
        clock = offline.make_clock(cfg) if offline is not None else WallEpisodeClock()
        inbox = HarnessInbox(clock)
        writer = ArtifactWriter(calc_dir)
        run_logger = RunLogger(calc_dir, None, c.logging, clock=clock, writer=writer)
        # desktop.desktop_audio on: the VM's sound is kept beside the user's voice (audio/desktop_16k.wav)
        spec_of = getattr(cfg.call, "desktop_audio_spec", None)
        desktop_on = bool(callable(spec_of) and spec_of().enabled)
        audio_index = AudioIndex(
            calc_dir, writer, tick_s=tick_s, cfg=c.audio, loop_ident=None, logger_=run_logger, desktop=desktop_on,
            lab=__import__("tau2.lab_bus", fromlist=["enabled"]).enabled(),  # room_16k, agent_input_16k
        )
        run_logger.attach(audio_index=audio_index)
        pacer = Pacer(clock, tick_s, c.pacing, logger=run_logger)
        p.update(clock=clock, inbox=inbox, writer=writer, logger=run_logger, audio_index=audio_index, pacer=pacer)

    # ------------------------------------------------------------------ B3
    with b.stage("B3"):
        from tau2.domains.calc.vm.client import OSWorldHTTPVMClient
        from tau2.domains.calc.vm.compiler import CalcActionCompiler
        from tau2.orchestrator.action_executor import InputLane, LaneSettings

        if offline is not None:
            vm = OSWorldHTTPVMClient.from_config(cfg, clock=clock.now, session_factory=offline.vm_session_factory(cfg))
            vm.owns_clock = False  # the fake VM's latency is simulated time (C-3)
        else:
            vm = OSWorldHTTPVMClient.from_config(cfg)
        compiler = CalcActionCompiler.from_config(cfg)
        lane = InputLane(vm, inbox, clock, LaneSettings.from_config(cfg), compiler=compiler)
        p.update(vm=vm, compiler=compiler, lane=lane)

    # ------------------------------------------------------------------ B4
    with b.stage("B4"):
        from tau2.domains.calc.apparatus import (
            Apparatus,
            RegionResolver,
            load_notify_notes,
        )
        from tau2.domains.calc.environment import load_seed_table, seed_record
        from tau2.domains.calc.geometry import GeometryService
        from tau2.domains.calc.screen import (
            FrameRing,
            KeyframeLog,
            ScreenCapturer,
            load_user_mask,
        )
        from tau2.domains.calc.state_probe import SnapshotSeq, StateProbe
        from tau2.domains.calc.vm.reader import VMReader

        ring = FrameRing.from_config(c.screen, inbox=inbox, clock=clock)
        keyframes = KeyframeLog(c.screen.keyframes, ring=ring, writer=writer, save=c.logging.save_keyframes)
        reader = VMReader.from_config(vm, clock, cfg)
        geometry = GeometryService(reader, clock, inbox=inbox, writer=writer)
        mask = load_user_mask(cfg)
        capturer = ScreenCapturer.from_config(
            vm, clock, ring, cfg, mask=mask, keyframes=keyframes, geometry=geometry, inbox=inbox, writer=writer
        )
        snapshot_seq = SnapshotSeq()
        probe = StateProbe(
            reader,
            inbox,
            writer,
            c.probe,
            clock,
            lambda: lane.summary()["started"] is not None,
            seq=snapshot_seq,
        )
        notes = load_notify_notes(cfg)
        from tau2.desktop import scenario_task  # slices 6, 7 and 9 (nothing for a seed table call)

        regions = RegionResolver(
            reader,
            cfg=cfg,
            screen_wh=tuple(int(v) for v in c.vm.expect_screen_wh),
            variables={k: str(v) for k, v in slots.as_dict().items()},
            mask_rect=notes.mask_rect_used,
            now=clock.now,
            **scenario_task.region_kwargs(call, sidecar),
        )
        seed_notification = bool(seed_record(seed_id, call=call)["notification"])
        # a second notification (a distractor), only for a seed that has one
        distractor = seed_record(seed_id, call=call).get("distractor_notification")
        apparatus = Apparatus(
            cfg,
            lane=lane,
            # a seed's own pop-up text (seeds.json notification_text), else the table's
            notification=seed_record(seed_id, call=call).get("notification_text") or load_seed_table(call)["notification"],
            seed_notification=seed_notification,
            sham_notification=arm_flags.sham_notification,
            sidecar=sidecar,
            regions=regions,
            sink=inbox,
            now=clock.now,
            geometry=geometry,
            notes=notes,
            compiler=compiler,
            distractor=distractor,
            **scenario_task.apparatus_kwargs(call, sidecar),
        )
        p.update(
            ring=ring, keyframes=keyframes, reader=reader, geometry=geometry, mask=mask, capturer=capturer,
            snapshot_seq=snapshot_seq, probe=probe, notes=notes, regions=regions, apparatus=apparatus,
            seed_notification=seed_notification,
        )

    # ------------------------------------------------------------------ B5
    with b.stage("B5"):
        from tau2.voice.audio_native.gemini.arms import SETUP_SENT_FILE, AgentSetup

        agent_setup = AgentSetup.from_config(cfg, setup_file=calc_dir / SETUP_SENT_FILE)
        p["agent_setup"] = agent_setup

    # ------------------------------------------------------------------ B6
    with b.stage("B6"):
        from tau2.voice.audio_native.gemini.calc_adapter import CalcGeminiAdapter

        adapter_kwargs: dict[str, Any] = dict(
            tick_duration_ms=int(round(tick_s * 1000)),
            audio_format=CALC_PCM16,
            agent_setup=agent_setup,
            send_audio_instant=False,
            transport="wire",
            mirror_scheduling_in_response=bool(dict(agent_setup.decisions or {}).get("mirror_scheduling_in_response", False)),
            **CalcGeminiAdapter.config_kwargs(cfg),
        )
        if getattr(compiler, "world_ops", None) is not None:  # a world's receipts and neutral wire texts
            adapter_kwargs["world_ops"] = compiler.world_ops
        adapter = offline.make_adapter(cfg, **adapter_kwargs) if offline is not None else CalcGeminiAdapter(**adapter_kwargs)
        p["adapter"] = adapter

    # ------------------------------------------------------------------ B7
    with b.stage("B7"):
        from tau2.domains.calc.gates import BudgetGate, InfraGate, RttGate, Validity
        from tau2.orchestrator.action_executor import requests_view_refresh
        from tau2.orchestrator.calc_user_feed import UserFrameSelector
        from tau2.voice.audio_native.gemini.frame_sender import AgentFrameSender
        from tau2.voice.audio_native.gemini.host_tools import HostToolRouter
        from tau2.voice.audio_native.gemini.perception import ForegroundLog, PerceptionExecutor

        router = HostToolRouter(lane, set(agent_setup.host_tools))
        # with frames only: the runtime refuses a sender on a call without frames
        sender = None
        if agent_setup.frames_enabled:
            sender = AgentFrameSender(
                agent_setup.frame_policy(),
                ring,
                sink=inbox,
                keyframes=keyframes if c.screen.keyframes.on_send else None,
                writer=writer,
                rebase=getattr(clock, "rebase", None),  # D10: slot 0 may see pre-start stamps
            )
        perception = None
        # which window is in front, from the lane's activate_window records: a cell-range zoom on a frame
        # that shows another window is refused, never mis-cropped
        foreground = ForegroundLog(c.vm.window_match)
        if agent_setup.perception_tools:
            perception = PerceptionExecutor(
                agent_setup,
                clock=clock,
                sink=adapter,
                ring=ring,
                keyframes=keyframes,
                capturer=capturer,
                geometry=geometry,
                reader=reader,
                sender=sender,
                events=inbox,
                writer=writer,
                snapshot_lookup=geometry.by_epoch,
                capture_now_timeout_s=c.screen.capture_now_timeout_s,
                foreground=foreground,
            )
        # C-7 callback order: the lane posts to the inbox itself first; then adapter.bind registers
        # deliver_action_result and the sender's notify_completed; then the view refreshes and the
        # apparatus and post-action keyframe callbacks
        # the screen_text setting: the screen text read-out feed (a11y.py)
        a11y_kw: dict[str, Any] = {}
        if agent_setup.a11y_push:
            from tau2.domains.calc.a11y import A11yFeed

            a11y_kw["a11y"] = A11yFeed.from_vm(
                vm, clock.now, session_factory=offline.vm_session_factory(cfg) if offline is not None else None
            )
        adapter.bind(lane=lane, router=router, perception=perception, sender=sender, clock=clock, sink=inbox, artifacts=writer, **a11y_kw)

        def geometry_refresh(rec: Any) -> None:
            if requests_view_refresh(rec):
                geometry.request_refresh(f"action:{rec.name}")

        def keyframe_after(rec: Any) -> None:
            # C-15: the first capture requested after the action ended becomes its post-action keyframe
            t = rec.t_completed if rec.t_completed is not None else clock.now()
            capturer.note_action_terminal(t, rec.action_id)

        lane.on_terminal(geometry_refresh, name="geometry.request_refresh")
        lane.on_terminal(regions.on_terminal, name="regions")
        lane.on_terminal(apparatus.on_terminal, name="apparatus")
        lane.on_terminal(keyframe_after, name="capturer.note_action_terminal")
        lane.on_terminal(foreground.on_terminal, name="foreground")
        budget = BudgetGate(
            cfg,
            episode_id=built.simulation_id,
            ledger_path=offline.ledger_path(cfg) if offline is not None else None,
            sink=inbox,
            now=clock.now,
        )
        validity = Validity(cfg)
        sleep = offline.sleep() if offline is not None else time.sleep
        infra_gate = InfraGate(cfg, sleep=sleep)
        rtt_gate = RttGate(cfg, sink=inbox, now=clock.now, sleep=sleep, budget=budget, validity=validity)
        selector = UserFrameSelector.from_config(ring, cfg, writer=writer)
        p.update(
            router=router, sender=sender, perception=perception, foreground=foreground, budget=budget, validity=validity,
            infra_gate=infra_gate, rtt_gate=rtt_gate, selector=selector,
        )

    # ------------------------------------------------------------------ B8
    with b.stage("B8"):
        from tau2.domains.calc.runtime import CalcRuntime

        runtime = CalcRuntime(
            cfg,
            task_id=task.id,
            seed=seed_id,
            simulation_id=built.simulation_id,
            calc_dir=calc_dir,
            sidecar=sidecar,
            sidecar_used_path=sidecar_used,
            clock=clock,
            inbox=inbox,
            logger=run_logger,
            writer=writer,
            audio_index=audio_index,
            pacer=pacer,
            lane=lane,
            vm=vm,
            lease=lease,
            reader=reader,
            geometry=geometry,
            capturer=capturer,
            ring=ring,
            probe=probe,
            apparatus=apparatus,
            regions=regions,
            budget=budget,
            validity=validity,
            adapter=adapter,
            router=router,
            selector=selector,
            agent_setup=agent_setup,
            sender=sender,
            perception=perception,
            keyframes=keyframes,
            snapshot_seq=snapshot_seq,
            trial_seed=trial_seed,
            seed_notification=seed_notification,
            infra_gate=infra_gate,
            rtt_gate=rtt_gate,
        )
        p["runtime"] = runtime
        runtime.check_required()
    if stop_after == "B8":  # text mode: the runtime and its VM stack, no voice agent, user or orchestrator
        return built  # type: ignore[return-value]

    # ------------------------------------------------------------------ B9
    with b.stage("B9"):
        from tau2.agent.discrete_time_audio_native_agent import (
            DiscreteTimeAudioNativeAgent,
        )

        if environment is None:
            from tau2.domains.calc.register import get_environment

            environment = get_environment()
        if hasattr(environment, "bind_runtime"):
            environment.bind_runtime(runtime)
        # the agent's tools are the call's allowlist; the adapter sends the call's built setup verbatim (G4)
        tools = [t for t in environment.get_tools() if agent_setup.is_allowed(t.name)]
        agent = DiscreteTimeAudioNativeAgent(
            tools=tools,
            domain_policy=environment.get_policy(),
            tick_duration_ms=int(round(tick_s * 1000)),
            adapter=adapter,
            send_audio_instant=False,
            audio_format=CALC_PCM16,
            provider="gemini",
            model=c.live.model,
            reasoning_effort=None,
            stop_function_name=None,
            owns_adapter=True,
        )
        p.update(environment=environment, agent=agent)

    # ------------------------------------------------------------------ B10
    with b.stage("B10"):
        from tau2.desktop.user import UserBuildContext

        builder = cfg.call.hook("builder", required=True)
        user = builder(UserBuildContext(
            call=cfg.call, cfg=cfg, seed_slots=slots, sham_flags=arm_flags, seeds=seeds, run_config=config,
            calc_dir=calc_dir, offline=offline, distractor_notify_id=getattr(p.get("apparatus"), "distractor_id", None),
        ))
        if getattr(user, "owns_clock", None) is None:
            # C-3: the all-fake user (fake TTS, scripted model) runs on the episode clock
            user.owns_clock = offline is None
        set_prompt_log = getattr(getattr(user, "luna_path", None), "set_prompt_log", None)
        if callable(set_prompt_log):
            set_prompt_log(calc_dir / "user_prompts.jsonl")
        p["user"] = user

    # ------------------------------------------------------------------ B11
    with b.stage("B11"):
        user_plot = getattr(getattr(user, "controller", None), "plot", None) or getattr(user, "plot", None)
        app_plot = runtime.plot
        if app_plot is None:
            raise CalcConfigError("the apparatus plot is missing")
        if user_plot is not None and abs(
                float(getattr(user_plot, "time_scale", 1.0)) - float(getattr(app_plot, "time_scale", 1.0))) > 1e-12:
            raise CalcConfigError("user and apparatus plots load at different time scales")
        p["plot"] = app_plot

    # ------------------------------------------------------------------ B12
    with b.stage("B12"):
        from tau2.orchestrator.calc_orchestrator import CalcFullDuplexOrchestrator

        max_steps = _max_steps(config, c)
        orch = CalcFullDuplexOrchestrator(
            domain="calc",
            agent=agent,
            user=user,
            environment=environment,
            task=task,
            max_steps=max_steps,
            max_errors=int(getattr(config, "max_errors", 10) or 10),
            seed=trial_seed,
            simulation_id=built.simulation_id,
            tick_duration_seconds=tick_s,
            timeout=getattr(config, "timeout", None),
            hooks=runtime,
        )
        built.orchestrator = orch
        p["orchestrator"] = orch
    orch.calc_build = built
    if offline is not None:
        offline.attach(built)
    logger.info(
        f"calc build complete: {cfg.call.name} {cfg.call.scenario} ({cfg.call.label}), task {task.id}, trial seed {trial_seed}, "
        f"clock {c.run.clock}, run dir {calc_dir}"
    )
    return orch


def _max_steps(config: Any, c: Any) -> int:
    """tau2's tick backstop: the run's ``max_steps_ticks``, else ceil(horizon / tick) + margin (C-19)."""
    anc = getattr(config, "audio_native_config", None)
    ticks = getattr(anc, "max_steps_ticks", None) if anc is not None else None
    if ticks:
        return int(ticks)
    import math

    return int(math.ceil(c.run.horizon_s / c.run.tick_s) + c.run.max_ticks_margin)


# =============================================================================================
# The infra CLI stack (gates M6)
# =============================================================================================


def build_infra_stack(cfg: "CalcConfig", *, seed: str, offline: Optional[OfflineStack] = None) -> "InfraStack":
    """The B2 to B4 parts ``python -m tau2.domains.calc.infra`` drives (no thread started, no socket).

 The clock is a ``WallEpisodeClock`` that is never started: every gate stamp is in its pre-start
 frame, as the pre-loop stamps of an episode are.
 """
    from tau2.domains.calc.apparatus import Apparatus, RegionResolver, load_notify_notes
    from tau2.domains.calc.config import sham_flags
    from tau2.domains.calc.environment import (
        get_sidecar,
        load_seed_table,
        seed_record,
        user_seed_slots,
    )
    from tau2.domains.calc.geometry import GeometryService
    from tau2.domains.calc.infra import InfraStack
    from tau2.domains.calc.screen import (
        FrameRing,
        KeyframeLog,
        ScreenCapturer,
        load_user_mask,
    )
    from tau2.domains.calc.vm.client import OSWorldHTTPVMClient
    from tau2.domains.calc.vm.compiler import CalcActionCompiler
    from tau2.domains.calc.vm.lease import VMLease
    from tau2.domains.calc.vm.reader import VMReader
    from tau2.orchestrator.action_executor import InputLane, LaneSettings
    from tau2.orchestrator.calc_clock import WallEpisodeClock
    from tau2.orchestrator.calc_inbox import HarnessInbox

    offline = offline if offline is not None else get_offline_stack()
    c = cfg.calc
    call = cfg.call
    sidecar = get_sidecar(seed, call=call)
    slots = user_seed_slots(seed, call=call)
    clock = offline.make_clock(cfg) if offline is not None else WallEpisodeClock()
    lease = VMLease.acquire(cfg, shim=offline.make_shim(cfg) if offline is not None else None)
    inbox = HarnessInbox(clock)
    if offline is not None:
        vm = OSWorldHTTPVMClient.from_config(cfg, clock=clock.now, session_factory=offline.vm_session_factory(cfg))
        vm.owns_clock = False
    else:
        vm = OSWorldHTTPVMClient.from_config(cfg, clock=clock.now)
    compiler = CalcActionCompiler.from_config(cfg)
    lane = InputLane(vm, inbox, clock, LaneSettings.from_config(cfg), compiler=compiler)
    ring = FrameRing.from_config(c.screen, inbox=inbox, clock=clock)
    keyframes = KeyframeLog(c.screen.keyframes, ring=ring, writer=None, save=False)
    reader = VMReader.from_config(vm, clock, cfg)
    geometry = GeometryService(reader, clock, inbox=inbox)
    mask = load_user_mask(cfg)
    capturer = ScreenCapturer.from_config(vm, clock, ring, cfg, mask=mask, keyframes=keyframes, geometry=geometry, inbox=inbox)
    notes = load_notify_notes(cfg)
    from tau2.desktop import scenario_task  # slices 6, 7 and 9 (nothing for a seed table call)

    regions = RegionResolver(
        reader,
        cfg=cfg,
        screen_wh=tuple(int(v) for v in c.vm.expect_screen_wh),
        variables={k: str(v) for k, v in slots.as_dict().items()},
        mask_rect=notes.mask_rect_used,
        now=clock.now,
        **scenario_task.region_kwargs(call, sidecar),
    )
    apparatus = Apparatus(
        cfg,
        lane=lane,
        notification=seed_record(seed, call=call).get("notification_text") or load_seed_table(call)["notification"],  # a seed's own pop-up text
        seed_notification=bool(seed_record(seed, call=call)["notification"]),
        sham_notification=sham_flags(cfg).sham_notification,
        sidecar=sidecar,
        regions=regions,
        sink=inbox,
        now=clock.now,
        geometry=geometry,
        notes=notes,
        compiler=compiler,
        **scenario_task.apparatus_kwargs(call, sidecar),
    )
    lane.on_terminal(apparatus.on_terminal, name="apparatus")
    lane.on_terminal(regions.on_terminal, name="regions")
    return InfraStack(
        cfg=cfg,
        lease=lease,
        vm=vm,
        lane=lane,
        reader=reader,
        capturer=capturer,
        ring=ring,
        geometry=geometry,
        apparatus=apparatus,
        clock=clock,
        sink=inbox,
        sidecar=sidecar,
    )

