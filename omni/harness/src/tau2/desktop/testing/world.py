# OfflineWorld, the all-fake stack behind build_calc (run.clock manual): fakes, scheduler probes and an episode runner (C-2, C-30)
"""``OfflineWorld``: the ``build_calc.OfflineStack`` of the offline smoke (harness C-2, C-24, C-30).

Real code everywhere except at the edges: ``FakeCalcVM`` behind the real ``OSWorldHTTPVMClient``,
``FakeOSWorldShim`` behind the real ``VMLease`` and ``CalcOSWorldEvaluator``, ``FakeLiveAdapter`` (the real
``CalcGeminiAdapter`` over a wire-level fake session) driven by a mock agent, ``CodecTTS`` for the user's
StockBank and live lines, and ``ScriptedLuna`` for the Luna model. Time is a ``SimClock`` advanced by a
``TimeKeeper`` that watches every harness thread and component (``sim_time``), so an episode is a
deterministic discrete-event simulation that runs in seconds of wall time.

``offline_config(call, ...)`` is a desktop call's config on this stack; ``run_offline_episode(tmp, cfg, ...)``
runs one episode through tau2's own ``run_single_task`` (build, run, evaluate, save audio, artifact finalizer),
exactly as ``tau2 run`` would. A world's tests open their own call (scenario and settings) and pass it in.
"""

from __future__ import annotations

import contextlib
import json
import linecache
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from tau2.domains.calc.config import load_calc_config

from .codec_tts import CodecTTS
from .fake_calc_vm import FakeCalcVM, ScreenFacts, load_measured_local
from .fake_live import FakeLiveAdapter
from .fake_luna import ScriptedLuna
from .fake_osworld_shim import FakeOSWorldShim, default_osworld_python, default_osworld_root
from .mock_agents import ScriptedAgent, make_mock
from .sim_time import Probe, SimClock, TimeKeeper

__all__ = [
    "OFFLINE_OVERRIDES",
    "offline_config",
    "OfflineWorld",
    "EpisodeResult",
    "run_offline_episode",
    "task_for",
    "voice_config",
]

OFFLINE_OVERRIDES: tuple[str, ...] = ("run.clock=manual", "vm.provider=fake")


def offline_config(call: Any, *extra: str, horizon_s: float = 60.0, time_scale: float = 0.25) -> Any:
    """The calc config of ``call`` (a ``tau2.desktop.DesktopCall``, made the active call) on the all-fake stack
 with the V3 settings (C-30); ``extra`` are more config overrides.

 ``screen.capture_now_timeout_s`` is a wall-time bound; on simulated time a capture takes 36 ms of
 episode time however long the host takes, so the bound is raised to keep the scheduler's real
 speed out of the record (a timed-out capture_now would change what the gate and perception see).
 """
    from tau2.desktop.call import activate_call

    overrides = [
        *OFFLINE_OVERRIDES,
        f"run.horizon_s={horizon_s}",
        f"plot.time_scale={time_scale}",
        f"osworld.root={default_osworld_root()}",
        "screen.capture_now_timeout_s=30.0",
    ]
    py = default_osworld_python()
    if py is not None:
        overrides.append(f"osworld.python={py}")
    activate_call(call)
    return load_calc_config(call, [*overrides, *extra], env={})


def task_for(seed: str) -> Any:
    """The active call's task of seed ``seed``."""
    from tau2.domains.calc.environment import get_tasks

    return next(t for t in get_tasks() if t.id.endswith(f"__{seed}"))


class OfflineWorld:
    """The all-fake stack (``build_calc.OfflineStack``) plus the scheduler that makes it deterministic.

 Args:
 cfg: the episode config (``offline_config``).
 mock: ``MOCK_MODES`` name of the agent behaviour.
 workdir: scratch directory for the ledger and the stock cache.
 stock_cache_dir: shared StockBank cache for ``CodecTTS`` renders (default under ``workdir``).
 """

    def __init__(self, cfg: Any, *, mock: str = "oracle", workdir: Path, stock_cache_dir: Optional[Path] = None) -> None:
        self.cfg = cfg
        self.mock_mode = mock
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._stock_cache = Path(stock_cache_dir) if stock_cache_dir is not None else self.workdir / "stock_cache"
        self.clock = SimClock()
        notes = cfg.resolve_path(cfg.calc.vm.notes_path)
        self.vm = FakeCalcVM(self.clock, measured_local=load_measured_local(notes), calc_ops_version=cfg.calc.vm.calc_ops.version)
        py = cfg.calc.osworld.python
        self.shim = FakeOSWorldShim(
            self.vm,
            osworld_root=Path(cfg.calc.osworld.root) if cfg.calc.osworld.root else default_osworld_root(),
            osworld_python=Path(py) if py else None,
            marker_check=bool(cfg.calc.osworld.reset_marker_check),
        )
        self.tts = CodecTTS()
        self.luna = ScriptedLuna(self.clock)
        self.mock: Optional[ScriptedAgent] = None
        self.adapter: Optional[FakeLiveAdapter] = None
        self.built: Any = None
        self.keeper: Optional[TimeKeeper] = None
        self.main_thread: Optional[threading.Thread] = None
        self._pause_cm: Any = None

    # ------------------------------------------------------------------ OfflineStack
    def calc_config(self) -> Any:
        return self.cfg

    def make_clock(self, cfg: Any) -> SimClock:
        return self.clock

    def make_shim(self, cfg: Any) -> FakeOSWorldShim:
        return self.shim

    def vm_session_factory(self, cfg: Any) -> Callable[[], Any]:
        return self.vm.session_factory()

    def make_adapter(self, cfg: Any, **adapter_kwargs: Any) -> FakeLiveAdapter:
        agent_setup = adapter_kwargs["agent_setup"]
        self.mock = make_mock(self.mock_mode, self.perceive_jpeg, tool_names=frozenset(agent_setup.allowlist))
        self.adapter = FakeLiveAdapter(mock=self.mock, **adapter_kwargs)
        return self.adapter

    def tts_backend(self, cfg: Any) -> CodecTTS:
        return self.tts

    def luna_llm(self, cfg: Any) -> ScriptedLuna:
        return self.luna

    def stock_cache_dir(self, cfg: Any) -> Path:
        return self._stock_cache

    def ledger_path(self, cfg: Any) -> Path:
        return self.workdir / "budget_ledger.jsonl"

    def sleep(self) -> Callable[[float], None]:
        return self.clock.sleep

    def attach(self, built: Any) -> None:
        self.built = built
        self.main_thread = threading.current_thread()
        lane = built.parts["lane"]
        # the keeper owns admission: the lane stays paused and admits one record at a quiet instant
        self._pause_cm = lane.admission_paused()
        self._pause_cm.__enter__()
        self.keeper = TimeKeeper(self.clock, self._sources(), self._watched)
        self.keeper.start()

    def close(self) -> None:
        if self.keeper is not None:
            self.keeper.stop()
        if self._pause_cm is not None:
            with contextlib.suppress(Exception):
                self._pause_cm.__exit__(None, None, None)
            self._pause_cm = None
        self.shim.close()

    # ------------------------------------------------------------------ honest perception (VALIDATION 2)
    def perceive_jpeg(self, jpeg: bytes) -> Optional[ScreenFacts]:
        """What a frame the agent received showed: the capture it came from, then the fake VM's record."""
        if self.built is None:
            return None
        ring = self.built.parts["ring"]
        for f in reversed(ring.frames()):
            if f.agent_jpeg == jpeg:
                return self.vm.facts_for_rgb(f.rgb_sha256)
        return None

    # ------------------------------------------------------------------ scheduler probes
    def _watched(self) -> list[threading.Thread]:
        p = self.built.parts if self.built is not None else {}
        out: list[threading.Thread] = []
        if self.main_thread is not None:
            out.append(self.main_thread)
        lane = p.get("lane")
        if lane is not None and lane._worker is not None:
            out.append(lane._worker)
        cap = p.get("capturer")
        if cap is not None:
            out.append(cap)
        reader = p.get("reader")
        if reader is not None:
            out.extend(reader._threads.values())
        perception = p.get("perception")
        if perception is not None and perception._worker is not None:
            out.append(perception._worker)
        user = p.get("user")
        worker = getattr(getattr(user, "luna_path", None), "worker", None)
        if worker is not None:
            out.append(worker._thread)
        if self.adapter is not None and self.adapter._bg_loop._thread is not None:
            out.append(self.adapter._bg_loop._thread)
        out.extend(t for t in threading.enumerate() if t.name in ("calc-user-stop", "calc-tts-stream"))
        return out

    def _sources(self) -> list[Callable[[float], Probe]]:
        return [self._probe_lane, self._probe_capturer, self._probe_queues, self._probe_adapter]

    def _probe_lane(self, now: float) -> Probe:
        lane = self.built.parts["lane"]
        with lane._lock:
            cb = lane._cb_inflight
            started = lane._started
            seq = lane._lane_seq
            n = len(lane._recs)
            hist = sum(len(h) for h in lane._history.values())
            wakeups: list[float] = []
            runnable = False
            if lane._worker is not None and not lane._closed and lane._fatal is None:
                for actor, q in lane._queues.items():
                    if not q:
                        continue
                    head = lane._recs[q[0]]
                    if actor.value == "AGENT" and head.held_until is not None and now < head.held_until:
                        wakeups.append(float(head.held_until))
                        continue
                    runnable = True
            if started is not None:
                rec = lane._recs[started]
                if rec.name == "sleep" and rec.t_started is not None:
                    # the lane runs a postconfig sleep on wall time (Event.wait); in simulated time it
                    # ends at t_started + seconds, and the keeper waits there for the worker to return
                    end = float(rec.t_started) + float(rec.args.get("seconds", 0.0))
                    if now >= end:
                        return Probe(busy=True, fingerprint=(seq, n, hist, cb, started), why="lane sleep returning")
                    wakeups.append(end)
        fp = (seq, n, hist, cb, started)
        if cb > 0:
            return Probe(busy=True, fingerprint=fp, why="lane callbacks")
        step = self._lane_step if runnable and started is None else None
        return Probe(wakeups=tuple(wakeups), fingerprint=fp, step=step)

    def _lane_step(self) -> None:
        """Let the worker admit (one record): release the pause until the lane sequence moves."""
        import time

        lane = self.built.parts["lane"]
        with lane._lock:
            before = lane._lane_seq
        self._pause_cm.__exit__(None, None, None)
        deadline = time.monotonic() + 2.0
        try:
            while time.monotonic() < deadline:
                with lane._lock:
                    if lane._lane_seq != before or lane._closed or lane._fatal is not None:
                        break
                time.sleep(0.0001)
        finally:
            self._pause_cm = lane.admission_paused()
            self._pause_cm.__enter__()

    def _probe_capturer(self, now: float) -> Probe:
        cap = self.built.parts["capturer"]
        if not cap.is_alive():
            return Probe()
        with cap._cv:
            if cap._stop_evt:
                return Probe()
            grid = cap._next_grid
            last = cap._c.last_t_resp
            force = cap._force_after
            inflight = cap._inflight_t_req
            seq = cap._seq
        fp = (seq, inflight)
        if grid is None:
            return Probe(busy=True, fingerprint=fp, why="capturer starting")
        if inflight is not None:
            return Probe(fingerprint=fp)
        due = grid if last is None else max(last, grid)
        if force is not None:
            due = min(due, max(force, last if last is not None else now))
        if now >= due:
            return Probe(busy=True, fingerprint=fp, why="capture due")
        return Probe(wakeups=(due,), fingerprint=fp)

    def _probe_queues(self, now: float) -> Probe:
        """A worker with queued work is busy only while it waits on its empty-queue get (it will wake);
 a worker that holds a job (parked on the clock, or running) takes the next one later."""
        p = self.built.parts
        pairs: list[tuple[int, Optional[threading.Thread]]] = []
        reader = p.get("reader")
        if reader is not None:
            pairs.append((reader._q_perception.qsize(), reader._threads.get("T3a")))
            pairs.append((reader._q_geometry_probe.qsize(), reader._threads.get("T3b")))
        perception = p.get("perception")
        if perception is not None and perception._worker is not None:
            pairs.append((perception._queue.qsize(), perception._worker))
        worker = getattr(getattr(p.get("user"), "luna_path", None), "worker", None)
        fp_results = 0
        if worker is not None and worker.alive:
            pairs.append((worker._jobs.qsize(), worker._thread))
            fp_results = worker.results.qsize()
        inbox = p.get("inbox")
        posted = inbox.stats()["posted"] if inbox is not None else 0
        sizes = tuple(n for n, _ in pairs)
        fp = (sizes, fp_results, posted, self.vm.n_requests)
        frames = sys._current_frames()
        for n, th in pairs:
            if n and th is not None and th.is_alive() and _waiting_for_work(frames.get(th.ident)):
                return Probe(busy=True, fingerprint=fp, why=f"{th.name} has queued work")
        return Probe(fingerprint=fp)

    def _probe_adapter(self, now: float) -> Probe:
        a = self.adapter
        if a is None:
            return Probe()
        loop = a._bg_loop.loop
        ready = len(getattr(loop, "_ready", ())) if loop is not None else 0
        s = a.fake_session
        fp = (ready, len(s.sent) if s else 0, len(s.received) if s else 0)
        if ready:
            return Probe(busy=True, fingerprint=fp, why="adapter loop ready")
        if s is not None and s.driving:
            if s.has_due():
                return Probe(busy=True, fingerprint=fp, why="server message due")
            nxt = s.next_due()
            return Probe(wakeups=(nxt,) if nxt is not None else (), fingerprint=fp)
        return Probe(fingerprint=fp)


def _waiting_for_work(frame: Any) -> bool:
    """True when a worker thread is blocked in its job-queue ``get``."""
    f = frame
    for _ in range(4):
        if f is None:
            return False
        code = f.f_code
        if os.path.basename(code.co_filename) == "queue.py" and code.co_name == "get":
            return True
        line = linecache.getline(code.co_filename, f.f_lineno)
        if ".get()" in line and ("_jobs" in line or "_q" in line or "_queue" in line):
            return True
        f = f.f_back
    return False


@dataclass
class EpisodeResult:
    """One offline episode: the tau2 result, the run directory and the fakes."""

    simulation: Any
    world: OfflineWorld
    save_dir: Path
    calc_dir: Path
    task: Any
    run_meta: Optional[dict] = None
    outcome: Optional[dict] = None
    errors: list[str] = field(default_factory=list)

    def jsonl(self, rel: str) -> list[dict]:
        path = self.calc_dir / rel
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def events(self, kind: Optional[str] = None) -> list[dict]:
        return [e for e in self.jsonl("events.jsonl") if kind is None or e["kind"] == kind]

    def rows(self) -> list[dict]:
        return self.jsonl("ticks.jsonl")

    def actions(self) -> list[dict]:
        return self.jsonl("actions.jsonl")

    def json(self, rel: str) -> Any:
        path = self.calc_dir / rel
        return json.loads(path.read_text()) if path.exists() else None


def voice_config(seed: int, save_dir: Path, task_id: str, horizon_s: float) -> Any:
    """The ``VoiceRunConfig`` of one offline episode (the model name is never called)."""
    from tau2.data_model.simulation import AudioNativeConfig, VoiceRunConfig

    return VoiceRunConfig(
        domain="calc",
        task_ids=[task_id],
        audio_native_config=AudioNativeConfig(
            provider="gemini",
            model="gemini-3.8-live",
            tick_duration_seconds=0.2,
            max_steps_seconds=int(horizon_s) + 10,
        ),
        speech_complexity="control",
        seed=seed,
        save_to=str(save_dir),
        timeout=1200.0,
        max_concurrency=1,
    )


def run_offline_episode(
    tmp: Path,
    cfg: Any,
    *,
    seed_id: str,
    mock: str = "oracle",
    trial_seed: int = 300,
    stock_cache_dir: Optional[Path] = None,
    world_factory: Callable[..., OfflineWorld] = OfflineWorld,
) -> EpisodeResult:
    """One all-fake episode of the active call through tau2's ``run_single_task``.

 ``cfg`` is ``offline_config(call,...)`` (its ``run.horizon_s`` bounds the episode); ``seed_id`` names the task
 (``task_for``); ``world_factory`` builds the stack (``OfflineWorld`` or a world's subclass of it) with the
 arguments ``(cfg, mock=, workdir=, stock_cache_dir=)``. The run goes to ``tmp/run``, the fakes' files to
 ``tmp/world``.
 """
    from tau2.domains.calc.evaluator import CalcOSWorldEvaluator
    from tau2.runner.batch import run_single_task
    from tau2.runner.build_calc import offline_stack

    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    save_dir = tmp / "run"
    world = world_factory(cfg, mock=mock, workdir=tmp / "world", stock_cache_dir=stock_cache_dir)
    task = task_for(seed_id)
    config = voice_config(trial_seed, save_dir, task.id, float(cfg.calc.run.horizon_s))
    try:
        with offline_stack(world), CalcOSWorldEvaluator.use_grader(world.shim):
            simulation = run_single_task(config, task, seed=trial_seed, save_dir=save_dir)
    finally:
        world.close()
    calc_dirs = sorted((save_dir / "artifacts").glob(f"task_{task.id}/sim_*/calc"))
    calc_dir = calc_dirs[-1]
    res = EpisodeResult(simulation=simulation, world=world, save_dir=save_dir, calc_dir=calc_dir, task=task)
    res.run_meta = res.json("run_meta.json")
    res.outcome = res.json("outcome.json")
    if world.keeper is not None and world.keeper.error is not None:
        res.errors.append(f"timekeeper: {world.keeper.error!r}")
    return res
