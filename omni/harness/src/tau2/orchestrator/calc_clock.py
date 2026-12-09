# EpisodeClock implementations, the anchored Pacer and the pausability guard (harness C-3, C-4; brief R-15)
"""Time for the calc loop (harness C-3, C-4; brief R-15; invariant I-11).

Every cross-component stamp in a calc episode is ``t_mono``: seconds on the ``EpisodeClock``, whose
``now`` is ``time.monotonic - episode_t0`` (ADAPTER Section 8: the adapter loop's
``loop.time - episode_t0`` is the same clock). ``sim_time_s = k * tick_s`` is a label, never a clock.

Classes:

- ``WallEpisodeClock``: the production clock. ``episode_t0`` is unset at build (B2) and fixed once by
 ``start`` at P8. Stamps taken before ``start`` live in a disjoint, strongly negative "pre-start
 frame" (``time.monotonic - PRESTART_BASE_S``), so a consumer can always tell which frame a stamp
 is in and ``rebase`` maps it exactly onto the episode frame (where pre-loop stamps are negative,
 as Section 2.1 P8 requires). This removes the race of a stamp taken just before ``start`` and
 posted just after it.
- ``ManualClock``: the test and all-fake clock (``run.clock = manual``, C-2): ``now``,
 ``advance_to(t)``, ``wait_until(t, cond)``; ``owns_clock = False``.
- ``Pacer``: anchored tick deadlines with catch-up of at most ``max_catchup_frac`` of a tick per tick
 and one re-anchor when the debt exceeds ``reanchor_ms`` (C-4, R-15). Every lag, debt and overrun
 value is recorded; nothing is hidden (egoqa "WallClock never hides an overrun").
- ``assert_pausable(clock, agent, vm, user)``: a manual clock only when agent, VM and user all have
 ``owns_clock = False`` (C-3, R9 C1); otherwise ``SystemExit`` before any socket opens.

Pacing definitions (tick ``k >= 1``, ``anchor`` = clock time at ``Pacer.start`` plus everything
forgiven by re-anchors):

- nominal window of tick ``k``: ``[anchor + (k-1)*tick_s, anchor + k*tick_s)``. Tick ``k`` carries
 user samples ``[(k-1)*3200, k*3200)`` (C-28), so this is when they are due on the wire.
- ``deadline_k = max(anchor + k*tick_s, t0_k + tick_s*(1 - max_catchup_frac))`` (C-4 verbatim).
- ``loop_lag_ms = 1000*(t0_k - deadline_{k-1})`` with ``deadline_0 = anchor`` (C-3 verbatim).
- ``audio_debt_ms = 1000*(t0_k - (anchor + (k-1)*tick_s))``: wall time ahead of the audio already
 sent, net of earlier re-anchors (R9 C5). It is measured before this tick's re-anchor, so the row
 of the tick that re-anchors still shows the full debt; ``forgiven_ms`` and the ``pacing_reanchor``
 event carry the amount forgiven.
- ``pace_window_ms = 1000*(deadline_k - t0_k)``.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Optional

from loguru import logger

# One definition of the clock contract; calc_clock re-exports it so the harness can import it here.
from tau2.domains.calc.interfaces import EpisodeClock

if TYPE_CHECKING:
    from tau2.data_model.message import Tick
    from tau2.domains.calc.config import PacingCfg
    from tau2.domains.calc.interfaces import RunLogger

__all__ = [
    "EpisodeClock",
    "WallEpisodeClock",
    "ManualClock",
    "PaceRecord",
    "Pacer",
    "assert_pausable",
    "rebase_stamp",
    "PRESTART_BASE_S",
    "TICK_OVERRUN_MARGIN_MS",
]

# Pre-start stamps are time.monotonic minus this; CLOCK_MONOTONIC (seconds since boot) never gets
# near 5e8 s (about 16 years), so every pre-start stamp is below PRESTART_LIMIT_S and every episode
# stamp is above it.
PRESTART_BASE_S: float = 1.0e9
PRESTART_LIMIT_S: float = -0.5 * PRESTART_BASE_S

# C-3: event tick_overrun when tick_wall_ms > tick_ms + 50
TICK_OVERRUN_MARGIN_MS: float = 50.0


# =============================================================================================
# Clocks (C-3)
# =============================================================================================


class WallEpisodeClock:
    """Production ``EpisodeClock``: ``now = time.monotonic - episode_t0`` (C-3).

 ``episode_t0`` is unset until ``start`` (Section 2.1: B2 builds the clock, P8 starts it). Before
 ``start``, ``now`` returns pre-start-frame stamps (``time.monotonic - PRESTART_BASE_S``,
 always below ``PRESTART_LIMIT_S``) and ``episode_t0`` reads ``PRESTART_BASE_S``, so an adapter that
 computes ``loop.time - clock.episode_t0`` gets the same value as ``now`` in either frame. Read
 ``episode_t0`` at stamp time; never cache it before ``start``.
 """

    owns_clock: bool = True

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._t0: Optional[float] = None

    @property
    def episode_t0(self) -> float:
        t0 = self._t0
        return PRESTART_BASE_S if t0 is None else t0

    @property
    def started(self) -> bool:
        return self._t0 is not None

    def start(self, t0_raw: Optional[float] = None) -> float:
        """Fix ``episode_t0`` (P8). Returns it as a raw ``time.monotonic`` value.

 Raises:
 RuntimeError: if the clock was already started; one episode has one origin.
 """
        with self._lock:
            if self._t0 is not None:
                raise RuntimeError("WallEpisodeClock.start() called twice")
            self._t0 = time.monotonic() if t0_raw is None else float(t0_raw)
            return self._t0

    def now(self) -> float:
        return time.monotonic() - self.episode_t0

    @staticmethod
    def raw() -> float:
        """Raw ``time.monotonic`` (the base every frame is defined on)."""
        return time.monotonic()

    def to_raw(self, t: float) -> float:
        """Map a stamp of this clock (either frame) back to raw ``time.monotonic`` seconds."""
        if t < PRESTART_LIMIT_S:
            return t + PRESTART_BASE_S
        if self._t0 is None:
            raise RuntimeError(
                f"stamp {t!r} is in the episode frame but the clock has not started"
            )
        return t + self._t0

    def rebase(self, t: float, *, origin_raw: Optional[float] = None) -> float:
        """Map a stamp onto the episode frame (or onto ``origin_raw`` when given).

 Episode-frame stamps come back unchanged; pre-start stamps become ``raw - episode_t0``
 (negative for pre-loop events, Section 2.1 P8). With an unstarted clock and no
 ``origin_raw`` a pre-start stamp is returned unchanged (nothing to rebase onto yet).
 """
        if origin_raw is None:
            if self._t0 is None:
                return t
            if t >= PRESTART_LIMIT_S:
                return t
            return t + PRESTART_BASE_S - self._t0
        return self.to_raw(t) - origin_raw

    def is_prestart_stamp(self, t: float) -> bool:
        return t < PRESTART_LIMIT_S


class ManualClock:
    """``EpisodeClock`` driven by the test or the all-fake stack (C-2, C-3; ``run.clock = manual``).

 ``now`` is the manual time (seconds, starting at ``t_start``); ``advance_to(t)`` moves it forward
 and wakes ``wait_until`` waiters; ``owns_clock = False``. There is no pre-start frame: every stamp
 is already in the episode frame, so ``rebase`` is the identity.
 """

    owns_clock: bool = False

    def __init__(self, t_start: float = 0.0) -> None:
        if not math.isfinite(t_start):
            raise ValueError(f"t_start must be finite, got {t_start!r}")
        self._cv = threading.Condition()
        self._t = float(t_start)
        self.episode_t0: float = 0.0
        self._started = False

    @property
    def started(self) -> bool:
        return self._started

    def start(self, t0_raw: Optional[float] = None) -> float:
        """Mark the episode start (P8 parity with ``WallEpisodeClock``). The manual frame never moves."""
        with self._cv:
            if self._started:
                raise RuntimeError("ManualClock.start() called twice")
            self._started = True
        return self.episode_t0

    def now(self) -> float:
        with self._cv:
            return self._t

    def advance_to(self, t: float) -> float:
        """Set the time to ``t`` (never backwards) and wake every waiter. Returns the new time.

 Raises:
 ValueError: if ``t`` is not finite or is earlier than ``now``.
 """
        if not math.isfinite(t):
            raise ValueError(f"advance_to needs a finite time, got {t!r}")
        with self._cv:
            if t < self._t:
                raise ValueError(
                    f"ManualClock cannot go backwards: now={self._t!r}, asked {t!r}"
                )
            self._t = float(t)
            self._cv.notify_all()
            return self._t

    def advance(self, dt: float) -> float:
        """``advance_to(now + dt)``."""
        if dt < 0:
            raise ValueError(f"advance needs dt >= 0, got {dt!r}")
        with self._cv:
            target = self._t + dt
        return self.advance_to(target)

    def notify(self) -> None:
        """Wake waiters so they re-check their ``cond`` without moving time."""
        with self._cv:
            self._cv.notify_all()

    def wait_until(
        self,
        t: float,
        cond: Optional[Callable[[], bool]] = None,
        timeout_s: Optional[float] = None,
    ) -> bool:
        """Block a worker thread until manual time reaches ``t`` (C-2 latency model in ticks).

 ``cond`` is an early-exit predicate (for example a stop flag), re-checked on every
 ``advance_to`` and ``notify``. ``timeout_s`` bounds the wait in real seconds.

 Returns:
 True when ``now >= t``; False when ``cond`` became true first or the real-time
 timeout ran out.
 """
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        with self._cv:
            while True:
                if self._t >= t:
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

    def rebase(self, t: float, *, origin_raw: Optional[float] = None) -> float:
        if origin_raw is None:
            return t
        return t - origin_raw

    def is_prestart_stamp(self, t: float) -> bool:
        return False


def rebase_stamp(clock: Any, t: float, *, origin_raw: Optional[float] = None) -> float:
    """``clock.rebase(t)`` when the clock offers it, else ``t`` (any ``EpisodeClock`` works)."""
    rebase = getattr(clock, "rebase", None)
    if rebase is None:
        return t
    if origin_raw is None:
        return rebase(t)
    return rebase(t, origin_raw=origin_raw)


# =============================================================================================
# Pausability guard (C-3, R9 C1)
# =============================================================================================


def _owns_clock(component: Any) -> bool:
    # Fail closed: a component that does not declare owns_clock is assumed to run on wall time.
    value = getattr(component, "owns_clock", None)
    if value is None:
        return True
    return bool(value)


def assert_pausable(clock: Any, agent: Any, vm: Any, user: Any) -> dict[str, Any]:
    """Refuse a pausable clock unless nothing else runs on wall time (C-3; run at P1).

 A clock with ``owns_clock = False`` (``ManualClock``) may only drive an episode whose agent, VM
 and user all declare ``owns_clock = False``: a frozen tick does not freeze a real VM, a live
 model or an LLM user (R9 C1). A wall clock is always allowed. A component without the attribute
 counts as owning its clock.

 Returns:
 ``clock_owners`` for ``run_meta.json``: ``{"clock": "manual" | "wall", "agent", "vm", "user"}``.

 Raises:
 SystemExit: manual clock with any clock-owning component; raised before any socket opens.
 """
    owners = {
        "agent": _owns_clock(agent),
        "vm": _owns_clock(vm),
        "user": _owns_clock(user),
    }
    manual = not _owns_clock(clock)
    report: dict[str, Any] = {"clock": "manual" if manual else "wall", **owners}
    if manual:
        offenders = sorted(name for name, owns in owners.items() if owns)
        if offenders:
            raise SystemExit(
                "calc: a manual (pausable) clock needs agent, VM and user with owns_clock=False; "
                f"these run on wall time: {', '.join(offenders)} (harness C-3, R9 C1)"
            )
    return report


# =============================================================================================
# Pacer (C-4, R-15)
# =============================================================================================


@dataclass(frozen=True)
class PaceRecord:
    """Pacing values of tick ``k`` recorded by ``Pacer.begin`` (C-3, C-4, C-26 row fields).

 ``prev_tick_wall_ms`` is the wall duration of tick ``k - 1`` (``t0_k - t0_{k-1}``), the only tick
 wall known at S0; ``None`` for the first tick. ``events`` lists the ``(kind, tick, t_mono,
 payload)`` events this ``begin`` produced (emitted already when the Pacer has a logger).
 """

    k: int
    t_mono_start: float
    sim_time_s: float
    deadline_mono: float
    loop_lag_ms: float
    audio_debt_ms: float
    pace_window_ms: float
    reanchored: bool
    forgiven_ms: float
    prev_tick_wall_ms: Optional[float] = None
    events: tuple[tuple[str, int, float, dict[str, Any]], ...] = field(
        default_factory=tuple
    )

    def row_fields(self) -> dict[str, Any]:
        """The pacing keys of a ``ticks.jsonl`` row, exactly as C-26 names them."""
        return {
            "t_mono_start": self.t_mono_start,
            "sim_time_s": self.sim_time_s,
            "deadline_mono": self.deadline_mono,
            "loop_lag_ms": self.loop_lag_ms,
            "audio_debt_ms": self.audio_debt_ms,
            "pace_window_ms": self.pace_window_ms,
            "reanchored": self.reanchored,
        }

    def as_dict(self) -> dict[str, Any]:
        """Every value, for ``tick.harness["pacing"]``."""
        d = asdict(self)
        d["events"] = [list(e) for e in self.events]
        return d

    def apply_to_tick(self, tick: "Tick") -> None:
        """Set the tau2 ``Tick`` clock fields (MSG, C-1): ``t_mono_start, sim_time_s, loop_lag_ms,
 audio_debt_ms``."""
        tick.t_mono_start = self.t_mono_start
        tick.sim_time_s = self.sim_time_s
        tick.loop_lag_ms = self.loop_lag_ms
        tick.audio_debt_ms = self.audio_debt_ms


_PACING_MODES = ("anchored", "floor")


class Pacer:
    """Anchored tick deadlines with bounded catch-up (C-4, brief R-15).

 ``Pacer(clock, tick_s, cfg)`` with ``cfg`` a ``PacingCfg`` (``mode``, ``max_catchup_frac``,
 ``reanchor_ms``, ``receive_margin_ms``; any object with those attributes works).

 - ``mode = "anchored"``: ``deadline_k = max(anchor + k*tick_s, t0 + tick_s*(1 - max_catchup_frac))``;
 a debt above ``reanchor_ms`` is forgiven once at that tick (``anchor += debt``), event
 ``pacing_reanchor{forgiven_ms}``, ``degraded_reasons`` gains ``audio_debt``.
 - ``mode = "floor"`` (legacy per-tick floor, tests only): ``deadline_k = t0 + tick_s``; nothing is
 repaid or forgiven, so the debt only grows; it is still recorded every tick.

 ``begin`` runs on the loop thread at S0. With ``logger`` (a ``RunLogger``) the Pacer emits its
 ``pacing_reanchor`` and ``tick_overrun`` events itself; without one the caller emits
 ``record.events``.
 """

    def __init__(
        self,
        clock: EpisodeClock,
        tick_s: float,
        cfg: "PacingCfg",
        *,
        logger: Optional["RunLogger"] = None,
    ) -> None:
        if not (
            isinstance(tick_s, (int, float)) and math.isfinite(tick_s) and tick_s > 0
        ):
            raise ValueError(f"tick_s must be a positive finite number, got {tick_s!r}")
        mode = getattr(cfg, "mode")
        if mode not in _PACING_MODES:
            raise ValueError(
                f"pacing.mode must be one of {_PACING_MODES}, got {mode!r}"
            )
        frac = float(getattr(cfg, "max_catchup_frac"))
        if not (0.0 <= frac < 1.0):
            raise ValueError(f"pacing.max_catchup_frac must be in [0, 1), got {frac!r}")
        reanchor_ms = float(getattr(cfg, "reanchor_ms"))
        if not (math.isfinite(reanchor_ms) and reanchor_ms > 0):
            raise ValueError(f"pacing.reanchor_ms must be > 0, got {reanchor_ms!r}")
        margin_ms = float(getattr(cfg, "receive_margin_ms"))
        if not (math.isfinite(margin_ms) and margin_ms >= 0):
            raise ValueError(
                f"pacing.receive_margin_ms must be >= 0, got {margin_ms!r}"
            )

        self.clock = clock
        self.tick_s = float(tick_s)
        self.mode: Literal["anchored", "floor"] = mode
        self.max_catchup_frac = frac
        self.reanchor_ms = reanchor_ms
        self.receive_margin_ms = margin_ms
        self._logger = logger

        self._anchor0: Optional[float] = None
        self._forgiven_s = 0.0
        self._prev_k = 0
        self._prev_deadline: Optional[float] = None
        self._prev_t0: Optional[float] = None
        self._last: Optional[PaceRecord] = None
        self._reanchors = 0
        self._overruns = 0
        self._max_debt_ms = 0.0
        self._max_lag_ms = 0.0
        self._degraded: list[str] = []

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Fix the anchor at ``clock.now`` (P8, right after ``episode_t0``)."""
        if self._anchor0 is not None:
            raise RuntimeError("Pacer.start() called twice")
        self._anchor0 = float(self.clock.now())
        self._prev_deadline = self._anchor0

    @property
    def started(self) -> bool:
        return self._anchor0 is not None

    @property
    def anchor(self) -> float:
        """Current anchor: the start time plus every forgiven second."""
        if self._anchor0 is None:
            raise RuntimeError("Pacer has not started")
        return self._anchor0 + self._forgiven_s

    @property
    def last(self) -> Optional[PaceRecord]:
        return self._last

    @property
    def degraded_reasons(self) -> list[str]:
        """Validity reasons this Pacer raised (``audio_debt`` after a re-anchor, C-4)."""
        return list(self._degraded)

    @property
    def forgiven_ms(self) -> float:
        return 1000.0 * self._forgiven_s

    def stats(self) -> dict[str, Any]:
        """Totals for ``run_meta.json`` timings."""
        return {
            "mode": self.mode,
            "tick_s": self.tick_s,
            "ticks": self._prev_k,
            "reanchors": self._reanchors,
            "forgiven_ms": self.forgiven_ms,
            "tick_overruns": self._overruns,
            "max_audio_debt_ms": self._max_debt_ms,
            "max_loop_lag_ms": self._max_lag_ms,
        }

    # ------------------------------------------------------------------ per tick
    def begin(self, k: int, t0: float) -> float:
        """Start tick ``k`` at ``t0`` (S0) and return ``deadline_k``; the record is ``self.last``.

 Raises:
 RuntimeError: before ``start``.
 ValueError: ``k < 1``, ``k`` not increasing, or ``t0`` not finite or before the
 previous tick's start.
 """
        if self._anchor0 is None or self._prev_deadline is None:
            raise RuntimeError("Pacer.begin() before Pacer.start()")
        if not isinstance(k, int) or isinstance(k, bool) or k < 1:
            raise ValueError(f"tick index must be an int >= 1, got {k!r}")
        if k <= self._prev_k:
            raise ValueError(f"tick index must increase: got {k} after {self._prev_k}")
        t0 = float(t0)
        if not math.isfinite(t0):
            raise ValueError(f"t0 must be finite, got {t0!r}")
        if self._prev_t0 is not None and t0 < self._prev_t0:
            raise ValueError(f"t0 went backwards: {t0!r} < {self._prev_t0!r}")

        tick_s = self.tick_s
        events: list[tuple[str, int, float, dict[str, Any]]] = []

        prev_wall_ms: Optional[float] = None
        if self._prev_t0 is not None:
            prev_wall_ms = 1000.0 * (t0 - self._prev_t0)
            tick_ms = 1000.0 * tick_s
            if prev_wall_ms > tick_ms + TICK_OVERRUN_MARGIN_MS:
                self._overruns += 1
                events.append(
                    (
                        "tick_overrun",
                        self._prev_k,
                        t0,
                        {
                            "tick_wall_ms": prev_wall_ms,
                            "tick_ms": tick_ms,
                            "over_ms": prev_wall_ms - tick_ms,
                        },
                    )
                )

        loop_lag_ms = 1000.0 * (t0 - self._prev_deadline)
        anchor = self._anchor0 + self._forgiven_s
        audio_debt_ms = 1000.0 * (t0 - (anchor + (k - 1) * tick_s))

        reanchored = False
        forgiven_ms = 0.0
        if self.mode == "anchored":
            if audio_debt_ms > self.reanchor_ms:
                forgiven_s = audio_debt_ms / 1000.0
                self._forgiven_s += forgiven_s
                anchor += forgiven_s
                reanchored = True
                forgiven_ms = audio_debt_ms
                self._reanchors += 1
                if "audio_debt" not in self._degraded:
                    self._degraded.append("audio_debt")
                events.append(
                    (
                        "pacing_reanchor",
                        k,
                        t0,
                        {
                            "forgiven_ms": forgiven_ms,
                            "audio_debt_ms": audio_debt_ms,
                            "reanchor_ms": self.reanchor_ms,
                            "forgiven_total_ms": 1000.0 * self._forgiven_s,
                        },
                    )
                )
            deadline = max(
                anchor + k * tick_s, t0 + tick_s * (1.0 - self.max_catchup_frac)
            )
        else:
            deadline = t0 + tick_s

        rec = PaceRecord(
            k=k,
            t_mono_start=t0,
            sim_time_s=k * tick_s,
            deadline_mono=deadline,
            loop_lag_ms=loop_lag_ms,
            audio_debt_ms=audio_debt_ms,
            pace_window_ms=1000.0 * (deadline - t0),
            reanchored=reanchored,
            forgiven_ms=forgiven_ms,
            prev_tick_wall_ms=prev_wall_ms,
            events=tuple(events),
        )
        self._prev_k = k
        self._prev_t0 = t0
        self._prev_deadline = deadline
        self._last = rec
        self._max_debt_ms = max(self._max_debt_ms, audio_debt_ms)
        self._max_lag_ms = max(self._max_lag_ms, loop_lag_ms)

        if self._logger is not None:
            for kind, tick, t_mono, payload in events:
                self._logger.emit(kind, tick, t_mono, **payload)
        if reanchored:
            logger.warning(
                f"calc pacer: tick {k} re-anchored, forgave {forgiven_ms:.1f} ms of audio debt"
            )
        return deadline

    def receive_window_s(self, now: float) -> float:
        """ADAPTER 5.2 receive window at ``now``: ``deadline - now - receive_margin`` (never < 0)."""
        if self._last is None:
            raise RuntimeError("no tick has begun")
        return max(
            0.0, self._last.deadline_mono - now - self.receive_margin_ms / 1000.0
        )
