# discrete-event time for the all-fake stack: SimClock, quiescence probes and the TimeKeeper (C-2, C-3)
"""Simulated time for the offline calc stack (harness C-2 "latency model in ticks (ManualClock)").

The real harness runs many threads (lane worker T2, readers T3a and T3b, capturer T4, perception T5,
Luna worker T6, the adapter loop T1 and the loop thread T0). On the manual clock nothing moves unless
something advances time, and an episode is reproducible only if time advances at points that do not
depend on how the operating system schedules those threads. This module makes the offline episode a
discrete-event simulation:

- ``SimClock`` has the two frames of the production ``WallEpisodeClock`` (pre-start stamps rebased at
 P8 to their true negative offsets, Section 2.1) over simulated raw time, and remembers every
 ``wait_until`` target as a pending wakeup.
- Every component that wants time to pass registers a wakeup and blocks: the fake VM for its op latency,
 the fake Live session for its scheduled server messages, the fake adapter for its paced packets and
 deadline, the fake Luna model for its latency, the pre-loop gates for their sleeps.
- ``TimeKeeper`` (one daemon thread) advances the clock to the earliest pending wakeup, and only when the
 whole stack is quiescent: every watched thread is parked in a blocking wait and no component has work it
 could do at the current time (``Probe`` sources report that). It also owns the lane's admission: the
 lane stays paused, and the keeper lets the worker admit one record at a time, only while every other
 thread is parked, so two threads never post to the inbox at the same instant in an order the scheduler
 picks.

Wakeup times of different components never coincide by construction (latencies are odd fractions of a
second), so at each instant one party acts; that is what makes two runs byte-identical.
"""

from __future__ import annotations

import itertools
import linecache
import math
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Sequence

from loguru import logger

from tau2.orchestrator.calc_clock import PRESTART_BASE_S, PRESTART_LIMIT_S

__all__ = [
    "PRELOOP_ORIGIN_S",
    "SimClock",
    "Probe",
    "ProbeSource",
    "thread_is_parked",
    "TimeKeeper",
]

# Simulated raw time starts here (an arbitrary monotonic-looking origin; only differences matter).
SIM_RAW_ORIGIN_S = 1000.0
PRELOOP_ORIGIN_S = SIM_RAW_ORIGIN_S - PRESTART_BASE_S  # now at construction, in the pre-start frame


class SimClock:
    """Simulated time with the frames of ``WallEpisodeClock`` and the waits of ``ManualClock``.

 Raw time is simulated (it moves only through ``advance_to``). Before ``start`` (P8) ``now`` is in
 the pre-start frame (``raw - PRESTART_BASE_S``, below ``PRESTART_LIMIT_S``) and ``episode_t0`` reads
 ``PRESTART_BASE_S``; ``start`` fixes ``episode_t0`` at the current raw time, so the loop starts at
 0.0 and the pre-loop stamps rebase to their true negative offsets exactly as on the wall clock (the
 capturer, inbox, RunLogger and row holds follow the origin). ``owns_clock`` is False (C-3).

 Time is kept in the current frame, so ``advance_to(t)`` makes ``now`` exactly ``t`` (a waiter that
 compares ``now >= t`` always sees its time arrive). Every ``wait_until`` target and every
 ``register_wakeup`` is a pending wakeup for the ``TimeKeeper``; pending targets move to the episode
 frame at ``start``.
 """

    owns_clock: bool = False

    def __init__(self, raw_start: float = SIM_RAW_ORIGIN_S) -> None:
        if not math.isfinite(raw_start):
            raise ValueError(f"raw_start must be finite, got {raw_start!r}")
        self._cv = threading.Condition()
        self._t = float(raw_start) - PRESTART_BASE_S  # current-frame time
        self._t0: Optional[float] = None
        self._wakeups: dict[int, float] = {}  # token -> current-frame target
        self._tokens = itertools.count(1)

    # ------------------------------------------------------------------ frames (WallEpisodeClock API)
    @property
    def episode_t0(self) -> float:
        t0 = self._t0
        return PRESTART_BASE_S if t0 is None else t0

    @property
    def started(self) -> bool:
        return self._t0 is not None

    def start(self, t0_raw: Optional[float] = None) -> float:
        """P8: the episode origin is the current simulated raw time; now becomes 0.0."""
        with self._cv:
            if self._t0 is not None:
                raise RuntimeError("SimClock.start() called twice")
            raw = self._t + PRESTART_BASE_S
            if t0_raw is not None and float(t0_raw) != raw:
                raise ValueError("SimClock starts at the current simulated time")
            shift = PRESTART_BASE_S - raw  # pre-start value + shift = episode value
            self._t0 = raw
            self._t = 0.0
            self._wakeups = {k: v + shift for k, v in self._wakeups.items()}
            self._cv.notify_all()
            return self._t0

    def now(self) -> float:
        with self._cv:
            return self._t

    def raw(self) -> float:
        with self._cv:
            return self._t + self.episode_t0

    def to_raw(self, t: float) -> float:
        if t < PRESTART_LIMIT_S:
            return t + PRESTART_BASE_S
        if self._t0 is None:
            raise RuntimeError(f"stamp {t!r} is in the episode frame but the clock has not started")
        return t + self._t0

    def rebase(self, t: float, *, origin_raw: Optional[float] = None) -> float:
        if origin_raw is None:
            if self._t0 is None or t >= PRESTART_LIMIT_S:
                return t
            return t + PRESTART_BASE_S - self._t0
        return self.to_raw(t) - origin_raw

    def is_prestart_stamp(self, t: float) -> bool:
        return t < PRESTART_LIMIT_S

    # ------------------------------------------------------------------ time moves (ManualClock API)
    def advance_to(self, t: float) -> float:
        """Move to ``t`` in the current frame (never backwards) and wake every waiter."""
        if not math.isfinite(t):
            raise ValueError(f"advance_to needs a finite time, got {t!r}")
        with self._cv:
            if t < self._t:
                raise ValueError(f"SimClock cannot go backwards: now={self._t!r}, asked {t!r}")
            self._t = float(t)
            self._cv.notify_all()
            return self._t

    def advance(self, dt: float) -> float:
        if dt < 0:
            raise ValueError(f"advance needs dt >= 0, got {dt!r}")
        return self.advance_to(self.now() + dt)

    def notify(self) -> None:
        with self._cv:
            self._cv.notify_all()

    # ------------------------------------------------------------------ wakeups
    def register_wakeup(self, t: float) -> int:
        """Register a time (current frame) this caller waits for; returns a token."""
        if not math.isfinite(t):
            raise ValueError(f"wakeup time must be finite, got {t!r}")
        tok = next(self._tokens)
        with self._cv:
            self._wakeups[tok] = float(t)
        return tok

    def unregister_wakeup(self, token: int) -> None:
        with self._cv:
            self._wakeups.pop(token, None)

    def wakeups(self) -> list[float]:
        """Pending wakeups in the current frame."""
        with self._cv:
            return list(self._wakeups.values())

    def wait_until(
        self,
        t: float,
        cond: Optional[Callable[[], bool]] = None,
        timeout_s: Optional[float] = None,
    ) -> bool:
        """Block until simulated time reaches ``t`` (current frame); ``cond`` exits early."""
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        with self._cv:
            tok = next(self._tokens)
            self._wakeups[tok] = float(t)
            try:
                while True:
                    if self._t >= self._wakeups[tok]:
                        return True
                    if cond is not None and cond():
                        return False
                    if deadline is None:
                        self._cv.wait()
                    else:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return False
                        self._cv.wait(remaining)
            finally:
                self._wakeups.pop(tok, None)

    def sleep(self, dt: float) -> None:
        """Block the caller for ``dt`` simulated seconds (the InfraGate and RttGate sleep)."""
        if dt <= 0:
            return
        self.wait_until(self.now() + float(dt))


@dataclass(frozen=True)
class Probe:
    """What one component reports to the keeper at the current time.

 ``busy``: it has work it can do now (the keeper must not advance). ``wakeups``: future times at which
 it will have work. ``fingerprint``: counters that change whenever it did something, so the keeper
 sees a transient state as unstable. ``step``: an action only the keeper may take at a quiescent
 instant (the lane admission), or None.
 """

    busy: bool = False
    wakeups: tuple[float, ...] = ()
    fingerprint: tuple[Any, ...] = ()
    step: Optional[Callable[[], None]] = None
    why: str = ""


ProbeSource = Callable[[float], Probe]

# Frames that mean "this thread is blocked waiting" (Condition.wait covers Event.wait, Queue.get and
# ManualClock.wait_until; selectors.select is an idle asyncio loop; _wait_for_tstate_lock is join).
_PARKED_FUNCS = frozenset(
    {
        ("threading.py", "wait"),
        ("threading.py", "_wait_for_tstate_lock"),
        ("selectors.py", "select"),
    }
)
# C-level blocking calls leave the caller's frame on top; only these exact source lines count as parked
# (a generic token such as ".join(" would also match a string join that is running).
# Wall-clock polls that wait for a thread being started (real work, not simulated time): a thread in
# one of these is running a handshake, so the keeper must not move time under it.
_STARTUP_POLLS = frozenset(
    {
        ("async_loop.py", "start"),  # BackgroundAsyncLoop.start polls until its loop exists
        ("reader.py", "start"),  # VMReader.start polls until T3a and T3b report their idents
    }
)
_PARKED_LINE_TOKENS = (
    "time.sleep(",
    "self._jobs.get()",  # LunaWorker._loop waits on its SimpleQueue
    "self._oplock.acquire()",  # FakeCalcVM's VM-wide lock
)


def _still_blocked(key: tuple[str, str], frame: Any) -> bool:
    """False when a thread inside a wait has already been released and only waits for the scheduler.

 ``Condition.wait`` blocks on a private ``waiter`` lock that ``notify`` releases; between that release
 and the waiter running again the thread looks parked although it is runnable, which under load let
 the keeper move time past a pending hand off. The same holds for ``join`` on a finished thread.
 """
    name = key[1]
    loc = frame.f_locals
    if name == "wait":
        waiter = loc.get("waiter")
        if waiter is not None and hasattr(waiter, "locked"):
            return bool(waiter.locked()) and "waiter.acquire(" in linecache.getline(
                frame.f_code.co_filename, frame.f_lineno
            )
        return True
    if name == "_wait_for_tstate_lock":
        lock = loc.get("lock")
        return lock is None or not hasattr(lock, "locked") or bool(lock.locked())
    return True


def thread_is_parked(frame: Any) -> bool:
    """True when the innermost Python frame of a thread is a blocking wait (a live thread without a
 frame is starting or ending, so it is not parked)."""
    if frame is None:
        return False
    code = frame.f_code
    key = (os.path.basename(code.co_filename), code.co_name)
    if key in _PARKED_FUNCS:
        return _still_blocked(key, frame)
    if key in _STARTUP_POLLS:
        return False
    line = linecache.getline(code.co_filename, frame.f_lineno)
    return any(tok in line for tok in _PARKED_LINE_TOKENS)


@dataclass
class _KeeperStats:
    advances: int = 0
    lane_steps: int = 0
    loops: int = 0
    last_wait_why: str = ""
    history: list[float] = field(default_factory=list)


class TimeKeeper(threading.Thread):
    """Advance a ``SimClock`` when the stack is quiescent (see the module docstring).

 Args:
 clock: the episode's ``SimClock``.
 sources: probe callables, each ``source(now) -> Probe``; read at every check.
 watched: returns the threads that must be parked before time moves (the loop thread, the lane,
 reader, capturer, perception and Luna workers, the adapter loop). Threads that are not
 alive are ignored.
 stable_checks: a quiescent state must be seen this many times in a row, unchanged, before the
 keeper acts (filters a thread caught between two waits).
 poll_s: real seconds between checks.
 """

    def __init__(
        self,
        clock: SimClock,
        sources: Sequence[ProbeSource],
        watched: Callable[[], Iterable[threading.Thread]],
        *,
        stable_checks: int = 4,
        poll_s: float = 0.0002,
    ) -> None:
        super().__init__(name="offline-timekeeper", daemon=True)
        self.clock = clock
        self._sources = list(sources)
        self._watched = watched
        self._stable_checks = int(stable_checks)
        self._poll_s = float(poll_s)
        self._halt = threading.Event()
        self._paused = threading.Event()
        self.stats = _KeeperStats()
        self.error: Optional[BaseException] = None
        # debugging aid: with CALC_KEEPER_TRACE set, every advance records where each watched thread stood
        self.trace: Optional[list[tuple[float, float, tuple]]] = [] if os.environ.get("CALC_KEEPER_TRACE") else None

    def add_source(self, source: ProbeSource) -> None:
        self._sources.append(source)

    def stop(self, timeout_s: float = 2.0) -> None:
        self._halt.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout_s)

    # ------------------------------------------------------------------ one look at the stack
    def _look(self) -> tuple[bool, tuple, list[float], Optional[Callable[[], None]], str]:
        now = self.clock.now()
        frames = sys._current_frames()
        parked_fp: list[Any] = []
        for th in self._watched():
            if th is None or not th.is_alive() or th is self:
                continue
            frame = frames.get(th.ident)
            if not thread_is_parked(frame):
                return (False, (), [], None, f"thread {th.name} running")
            parked_fp.append((th.ident, getattr(frame, "f_lineno", None)))
        busy_why = ""
        wakeups = list(self.clock.wakeups())
        if any(t <= now for t in wakeups):
            # a waiter whose time has come has not run yet (it unregisters when it returns)
            return (False, (), [], None, "a due waiter has not woken")
        fps: list[Any] = [now, tuple(parked_fp)]
        step: Optional[Callable[[], None]] = None
        for source in self._sources:
            p = source(now)
            fps.append(p.fingerprint)
            if p.busy:
                busy_why = p.why or "busy"
                return (False, (), [], None, busy_why)
            wakeups.extend(p.wakeups)
            if p.step is not None and step is None:
                step = p.step
        return (True, tuple(fps), wakeups, step, "")

    def _where(self) -> tuple:
        frames = sys._current_frames()
        out = []
        for th in self._watched():
            if th is None or not th.is_alive() or th is self:
                continue
            f = frames.get(th.ident)
            stack = []
            while f is not None and len(stack) < 6:
                stack.append(f"{os.path.basename(f.f_code.co_filename)}:{f.f_code.co_name}:{f.f_lineno}")
                f = f.f_back
            out.append((th.name, tuple(stack)))
        return tuple(out)

    def run(self) -> None:
        try:
            self._run()
        except BaseException as e:  # a dead keeper freezes the episode; record why
            self.error = e
            logger.exception("offline TimeKeeper died")

    def _run(self) -> None:
        last_fp: Optional[tuple] = None
        stable = 0
        while not self._halt.is_set():
            self.stats.loops += 1
            quiet, fp, wakeups, step, why = self._look()
            if not quiet:
                stable = 0
                last_fp = None
                self.stats.last_wait_why = why
                time.sleep(self._poll_s)
                continue
            if fp == last_fp:
                stable += 1
            else:
                stable = 1
                last_fp = fp
            if stable < self._stable_checks:
                time.sleep(self._poll_s)
                continue
            if step is not None:
                self.stats.lane_steps += 1
                step()
                stable = 0
                last_fp = None
                continue
            now = self.clock.now()
            future = [t for t in wakeups if t > now]
            if future:
                t_next = min(future)
                if self.trace is not None:
                    self.trace.append((now, t_next, self._where()))
                self.clock.advance_to(t_next)
                self.stats.advances += 1
                if len(self.stats.history) < 200000:
                    self.stats.history.append(t_next)
                stable = 0
                last_fp = None
                continue
            # nothing scheduled: something waits on real time (a bounded join, a postconfig sleep)
            self.stats.last_wait_why = "idle"
            time.sleep(0.001)
