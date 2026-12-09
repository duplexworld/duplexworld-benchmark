# StateProbe, periodic read-only state snapshots for claim timing only (harness C-16)
"""Periodic ``calc_ops state_snapshot`` rows for claim timing only (harness C-16; RV2 #3).

Post-action rows are NOT produced here. They come from each mutating op's own reply
(``ActionRecord.state_after``, same UNO call under the VM lock) and the loop writes them when it
drains the lane transition (C-16, I-16). ``probe.post_action_from_state_after`` must stay true and
the constructor refuses a config where it is not.

This probe:

- runs ``state_snapshot`` on the reader's geometry and probe worker (T3b, below geometry priority);
 the op is read-only and the reader refuses any other (``test_probe_readonly``);
- schedules periodic rows from the loop with ``tick(t0)``, which does no I/O (a queue put only);
 a periodic row is due every ``probe.period_s`` on the episode clock and is skipped when the
 reader's duty over the last period exceeds ``probe.max_duty``;
- marks a row ``in_flight: true`` when the lane had a STARTED record at its ``t_req`` or at its
 ``t_resp`` (``probe.mark_in_flight``); METRICS keeps those rows out of claim checks;
- writes each row ``{seq, reason, t_req, t_resp, in_flight, snapshot, error}`` to
 ``state/snapshots.jsonl`` through the ``ArtifactWriter`` and posts a ``probe_snapshot`` event (without
 the snapshot body) to the inbox, source ``probe``.

``seq`` comes from a ``SnapshotSeq`` that the loop shares for its post-action rows, so ``seq`` is unique
across the whole file.
"""

from __future__ import annotations

import itertools
import math
import threading
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional

from loguru import logger

from tau2.domains.calc.vm.reader import PrestartRowHold, VMReader

if TYPE_CHECKING:
    from tau2.domains.calc.config import ProbeCfg
    from tau2.domains.calc.interfaces import ArtifactWriter, EpisodeClock, EventSink

__all__ = ["StateProbe", "SnapshotSeq", "SNAPSHOTS_RELPATH", "PROBE_REASONS"]

SNAPSHOTS_RELPATH = "state/snapshots.jsonl"
PROBE_REASONS = ("initial", "periodic", "final")
ProbeReason = Literal["initial", "periodic", "final"]


class SnapshotSeq:
    """Thread-safe ``seq`` allocator shared by probe rows and the loop's post-action rows."""

    def __init__(self, start: int = 1) -> None:
        self._it = itertools.count(start)
        self._lock = threading.Lock()

    def next(self) -> int:
        with self._lock:
            return next(self._it)


class StateProbe:
    """Periodic read-only state snapshots (harness C-16).

 Args:
 reader: the episode's ``VMReader`` (queue ``probe``, worker T3b).
 inbox: ``HarnessInbox`` (``EventSink``) for ``probe_snapshot`` events.
 writer: ``ArtifactWriter`` for ``state/snapshots.jsonl``.
 cfg: ``calc.probe`` (``ProbeCfg``).
 clock: the ``EpisodeClock``.
 lane_started: returns True while the lane has a STARTED record.
 seq: the shared ``SnapshotSeq`` (a private one when None).
 """

    def __init__(
        self,
        reader: VMReader,
        inbox: Optional["EventSink"],
        writer: Optional["ArtifactWriter"],
        cfg: "ProbeCfg",
        clock: "EpisodeClock",
        lane_started: Callable[[], bool],
        *,
        seq: Optional[SnapshotSeq] = None,
    ) -> None:
        if not cfg.post_action_from_state_after:
            # post-action state comes from the op reply; this probe never stands in for it
            raise ValueError(
                "probe.post_action_from_state_after must stay true "
            )
        if cfg.period_s <= 0:
            raise ValueError("probe.period_s must be > 0")
        self._reader = reader
        self._inbox = inbox
        self._cfg = cfg
        self._clock = clock
        self._lane_started = lane_started
        self._seq = seq if seq is not None else SnapshotSeq()
        self._lock = threading.Lock()
        self._pending: dict[str, Future] = {}
        self._next_due: float = float(cfg.period_s)
        self._n_rows = 0
        self._n_skipped_duty = 0
        self._n_coalesced = 0
        self._last_row: Optional[dict[str, Any]] = None
        # the "initial" row (P3) is stamped before P8: written on the episode origin (C-3, C-26)
        self._rows = PrestartRowHold(
            clock, writer, SNAPSHOTS_RELPATH, ("t_req", "t_resp")
        )

    # ----------------------------------------------------------------------------- API

    def request(self, reason: ProbeReason) -> None:
        """Queue one snapshot (non-blocking). Coalesced: a queued, not yet started request of the
 same reason absorbs this one."""
        self._request(reason)

    def await_snapshot(
        self, reason: ProbeReason, timeout_s: float
    ) -> Optional[dict[str, Any]]:
        """Queue (or join) a snapshot and wait for its row; ``initial`` (P3) and ``final`` (C-20) are awaited.

 Not for the loop thread inside S0 to S8 (it blocks). Returns None on timeout.
 """
        fut = self._request(reason)
        try:
            return fut.result(timeout=max(0.0, timeout_s))
        except FutureTimeout:
            logger.warning(
                f"StateProbe {reason} snapshot not ready within {timeout_s} s"
            )
            return None

    def tick(self, t0: float) -> None:
        """Loop, S7: schedule the periodic snapshot when due. No I/O (a queue put at most)."""
        self._rows.release()  # rows held for the episode origin (only before the first ticks)
        period = float(self._cfg.period_s)
        if t0 < self._next_due:
            return
        # anchored grid: the next due time is the first grid point after t0 (a stall skips, never bursts)
        self._next_due = (math.floor(t0 / period) + 1) * period
        duty = self._reader.duty(period, now=t0)
        if duty > self._cfg.max_duty:
            with self._lock:
                self._n_skipped_duty += 1
            if self._inbox is not None:
                self._inbox.post(
                    t0,
                    "probe_snapshot",
                    {
                        "reason": "periodic",
                        "skipped": "duty",
                        "duty": round(duty, 4),
                        "max_duty": self._cfg.max_duty,
                    },
                    source="probe",
                )
            return
        self._request("periodic")

    def flush_records(self) -> int:
        """Write rows still held for the episode origin (shutdown or a pre-loop abort)."""
        return self._rows.flush()

    @property
    def last_row(self) -> Optional[dict[str, Any]]:
        with self._lock:
            return self._last_row

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "n_rows": self._n_rows,
                "n_skipped_duty": self._n_skipped_duty,
                "n_coalesced": self._n_coalesced,
                "next_due": self._next_due,
            }

    # ----------------------------------------------------------------------------- internals

    def _request(self, reason: str) -> Future:
        if reason not in PROBE_REASONS:
            raise ValueError(
                f"unknown probe reason {reason!r}; expected one of {PROBE_REASONS}"
            )
        with self._lock:
            fut = self._pending.get(reason)
            if fut is not None and not fut.running() and not fut.done():
                self._n_coalesced += 1
                return fut
            fut = self._reader.submit_job(
                lambda: self._take(reason), queue="probe", tag=f"probe:{reason}"
            )
            self._pending[reason] = fut
            return fut

    def _world_apps(self) -> tuple[str, ...]:
        """The scenario's apps when the reader's client speaks a world's own VM-side ops
 (``desktop.app_ops`` with a scenario; ComputerUseWorld HARNESS_BRIDGE.md slice 5), else ()."""
        vm = getattr(self._reader, "_vm", None)
        world = getattr(getattr(vm, "compiler", None), "world_ops", None)
        return tuple(getattr(world, "scenario_apps", ()) or ()) if world is not None else ()

    def _world_snapshot(self, apps: tuple[str, ...]) -> tuple[Optional[dict[str, Any]], Optional[str]]:
        """``{app: snapshot}`` from each app's ``<app>.snapshot`` read op on the probe queue; any failure
 makes the whole row an error row (a partial state is never written as the state)."""
        snap: dict[str, Any] = {}
        for app in apps:
            op = f"{app}.snapshot"
            try:
                res = self._reader.call(op, {}, queue="probe")
            except Exception as exc:  # recorded, never raised to the loop
                return None, f"{op}: {type(exc).__name__}: {exc}"
            payload = res.payload if res is not None else None
            receipt = payload.get("receipt") if isinstance(payload, dict) else None
            if res is None or not res.ok or not isinstance(receipt, dict):
                return None, f"{op}: {getattr(res, 'error', None) or getattr(res, 'transport_error', None) or 'failed'}"
            snap[app] = receipt
        return snap, None

    def _take(self, reason: str) -> dict[str, Any]:
        mark = bool(self._cfg.mark_in_flight)
        started_at_req = bool(self._lane_started()) if mark else False
        t_req = self._clock.now()
        error: Optional[str] = None
        snapshot: Optional[dict[str, Any]] = None
        apps = self._world_apps()
        if apps:  # a world with its own VM-side ops: each scenario app's <app>.snapshot, keyed by the app
            snapshot, error = self._world_snapshot(apps)
            result = None
        else:
            try:
                result = self._reader.call("state_snapshot", {}, queue="probe")
            except Exception as exc:  # a transport fault in the client is recorded, never raised to the loop
                result = None
                error = f"{type(exc).__name__}: {exc}"
        t_resp = self._clock.now()
        started_at_resp = bool(self._lane_started()) if mark else False
        if result is not None:
            if (
                result.ok
                and result.payload is not None
                and "snapshot" in result.payload
            ):
                snapshot = result.payload["snapshot"]
            else:
                error = (
                    result.error or result.transport_error or "state_snapshot failed"
                )
        row = {
            "seq": self._seq.next(),
            "reason": reason,
            "t_req": t_req,
            "t_resp": t_resp,
            "in_flight": started_at_req or started_at_resp,
            "snapshot": snapshot,
            "error": error,
        }
        with self._lock:
            self._n_rows += 1
            self._last_row = row
        self._rows.put(row)
        if self._inbox is not None:
            self._inbox.post(
                t_resp,
                "probe_snapshot",
                {k: v for k, v in row.items() if k != "snapshot"},
                source="probe",
            )
        return row
