# VMReader, read-only calc_ops on two daemon workers (harness C-15, Section 2.4 T3a and T3b)
"""Read-only VM access for perception, geometry and the state probe (harness C-15; ADAPTER 7.1, 7.2).

Two daemon workers, never the loop thread and never the InputLane (Section 2.4):

- T3a, the perception worker, serves ``queue="perception"``: ``read_cells``, ``get_view`` and
 ``cell_to_screen`` for the adapter's ``PerceptionExecutor``.
- T3b, the geometry and probe worker, serves ``queue="geometry"`` before ``queue="probe"``:
 ``get_view``, ``cell_to_screen``, ``ui_rect``, ``state_snapshot``, ``ping``, ``/file`` and
 ``/cursor_position``.

A ``read_cells`` therefore never waits behind a two-call geometry refresh (RV1 #20). The thread rules
are asserted, not documented only: an op outside a queue's set is refused at ``submit`` and every
VM call checks that it runs on the worker that owns its queue (``ThreadRuleViolation``). Mutating and
view ops are refused here, and ``VMClient.calc_op`` is always called with ``mutating=False`` so the
client refuses them too (Section 2.4 "VMClient raises").

A failed read resolves to its non-ok ``ExecResult``; the caller records it in its own event
(``geometry_snapshot``, ``probe_snapshot``, ``perception``), so the reader posts no events.

Busy replies and transport errors on reads are retried ``vm.read_retries`` times with
``vm.read_retry_backoff_s`` between tries (reads are idempotent; inputs are never retried, I-4).
"""

from __future__ import annotations

import itertools
import queue as queue_mod
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Optional, TypeVar

from loguru import logger

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig
    from tau2.domains.calc.interfaces import EpisodeClock, ExecResult, VMClient

__all__ = [
    "PrestartRowHold",
    "ThreadRuleViolation",
    "VMReadError",
    "ViewSnapshot",
    "VMReader",
    "MUTATING_OPS",
    "VIEW_OPS",
    "PERCEPTION_OPS",
    "GEOMETRY_PROBE_OPS",
    "QUEUE_OPS",
    "QUEUE_WORKER",
]

T = TypeVar("T")

# calc_ops 2.0 op sets (vm/calc_ops.py OPS, MUTATING, VIEW; README_VM Section 2)
MUTATING_OPS: frozenset[str] = frozenset(
    {
        "write_range",
        "fill_down",
        "sort_range",
        "add_sheet",
        "rename_sheet",
        "save_workbook",
    }
)
VIEW_OPS: frozenset[str] = frozenset({"show_sheet"})
# Section 2.4 T3a: read-only calc_ops for perception
PERCEPTION_OPS: frozenset[str] = frozenset(
    {"read_cells", "get_view", "cell_to_screen", "cell_span_to_screen"}
)
# Section 2.4 T3b: geometry and probe calc_ops (/file and /cursor_position have their own methods)
GEOMETRY_PROBE_OPS: frozenset[str] = frozenset(
    {
        "get_view",
        "cell_to_screen",
        "cell_span_to_screen",
        "ui_rect",
        "state_snapshot",
        "ping",
    }
)
QUEUE_OPS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "perception": PERCEPTION_OPS,
        "geometry": GEOMETRY_PROBE_OPS,
        "probe": GEOMETRY_PROBE_OPS,
    }
)
# which worker serves a queue: T3a or T3b
QUEUE_WORKER: Mapping[str, str] = MappingProxyType(
    {"perception": "T3a", "geometry": "T3b", "probe": "T3b"}
)
# T3b priority: geometry before probe (C-15); lower sorts first
_PRIORITY = {"geometry": 0, "probe": 1}
_STOP_PRIORITY = -1


class ThreadRuleViolation(AssertionError):
    """A harness thread rule of Section 2.4 was broken (raised explicitly, so it survives python -O)."""


class VMReadError(RuntimeError):
    """A read op failed after its retries; carries the last ``ExecResult``."""

    def __init__(self, message: str, result: Optional["ExecResult"] = None) -> None:
        super().__init__(message)
        self.result = result


# A world with its own VM-side ops (desktop.app_ops; ComputerUseWorld HARNESS_BRIDGE.md slices 5 and 6, the
# Calc part): the calc_ops reads the runtime makes run as the world's calc ops, and the world's own read ops are served
# too. Internal ops answer inside ``receipt``; it is lifted to the top of the payload, where the runtime reads it.
WORLD_CALC_READS: Mapping[str, str] = MappingProxyType({
    "get_view": "calc.get_view",
    "cell_to_screen": "calc.locate",
    "cell_span_to_screen": "calc.locate",
    "state_snapshot": "calc.snapshot",
    "ping": "core.ping",
})
_LOCATE_ANCHOR_KEYS = ("cell", "range", "from", "to", "aim_x", "aim_y")


def world_read_request(world: Any, op: str, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The world op and arguments that serve a reader op: a calc_ops read (``WORLD_CALC_READS``) translated,
 or a read op of the world's table as it is.

 Raises:
 ValueError: neither, or a calc_ops read whose world op the table does not have.
 """
    if op in WORLD_CALC_READS:
        wop = WORLD_CALC_READS[op]
        if world.op_class(wop) != "read":
            raise ValueError(f"the world's op table has no read op {wop} to serve {op!r}")
        if wop == "calc.locate":
            anchor = {k: args[k] for k in _LOCATE_ANCHOR_KEYS if k in args}
            out: dict[str, Any] = {"anchor": anchor}
            if args.get("sheet"):
                out["sheet"] = args["sheet"]
            return wop, out
        return wop, {}
    if world.op_class(op) == "read":
        return op, dict(args)
    raise ValueError(f"op {op!r} is neither a calc_ops read the world serves nor a read op of its table")


def world_read_reply(op: str, wop: str, result: Any) -> Any:
    """A world read reply in the shape the runtime reads: the receipt's fields at the top of the payload
 (``state_snapshot``: the snapshot under ``snapshot``, keyed by the app)."""
    import dataclasses

    payload = getattr(result, "payload", None)
    if not isinstance(payload, Mapping) or not isinstance(payload.get("receipt"), Mapping):
        return result
    receipt = dict(payload["receipt"])
    merged = {k: v for k, v in payload.items() if k != "receipt"}
    if op == "state_snapshot":
        merged["snapshot"] = {wop.split(".", 1)[0]: receipt}
    else:
        merged.update({k: v for k, v in receipt.items() if k not in ("ok", "status", "error")})
    merged["receipt"] = receipt
    return dataclasses.replace(result, payload=merged)


def _freeze(value: Any) -> Any:
    """Lists to tuples and dicts to read-only mappings, so a frozen snapshot is immutable."""
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


def _thaw(value: Any) -> Any:
    """Inverse of ``_freeze`` for JSON output."""
    if isinstance(value, Mapping):
        return {k: _thaw(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_thaw(v) for v in value]
    return value


@dataclass(frozen=True)
class ViewSnapshot:
    """One GeometryService view snapshot (harness C-15; ADAPTER 7.2).

 ``col_edges`` maps a column letter to its screen ``(x0, x1)``; ``row_edges`` maps a 1-based row
 number to ``(y0, y1)``. Both cover the visible range only and are empty when ``cell_to_screen``
 returned no per-edge lists (frozen panes, or a visible range above calc_ops' edge caps).
 """

    view_epoch: int
    t_resp: float
    sheet_shown: str
    visible_range: str
    zoom_pct: int
    col_edges: Mapping[str, tuple[int, int]]
    row_edges: Mapping[int, tuple[int, int]]
    frozen_or_split: Any
    dialog: Optional[str]
    edit_mode: bool

    def to_json(self) -> dict[str, Any]:
        """The ``state/views.jsonl`` row (C-26); JSON object keys are strings."""
        return {
            "view_epoch": self.view_epoch,
            "t_resp": self.t_resp,
            "sheet_shown": self.sheet_shown,
            "visible_range": self.visible_range,
            "zoom_pct": self.zoom_pct,
            "col_edges": {k: list(v) for k, v in self.col_edges.items()},
            "row_edges": {str(k): list(v) for k, v in self.row_edges.items()},
            "frozen_or_split": _thaw(self.frozen_or_split),
            "dialog": self.dialog,
            "edit_mode": self.edit_mode,
        }


class PrestartRowHold:
    """Writes jsonl rows through an ``ArtifactWriter`` on one time base (C-3, C-26).

 Rows stamped before P8 are in the clock's pre-start frame (``WallEpisodeClock.is_prestart_stamp``).
 They are held, then written with every time key mapped by ``clock.rebase`` once the clock has
 started (negative ``t_mono``, Section 2.1 P8). Order is kept: once a row is held, later rows queue
 behind it. ``flush`` writes what is held (rebased when possible) at shutdown. A clock without
 ``is_prestart_stamp`` has no pre-start frame and rows are written at once.
 """

    def __init__(
        self,
        clock: "EpisodeClock",
        writer: Any,
        relpath: str,
        time_keys: tuple[str, ...],
    ) -> None:
        self._clock = clock
        self._writer = writer
        self._relpath = relpath
        self._keys = time_keys
        self._held: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def _rebased(self, row: dict[str, Any]) -> dict[str, Any]:
        rebase = getattr(self._clock, "rebase", None)
        if rebase is None:
            return row
        out = dict(row)
        for k in self._keys:
            if out.get(k) is not None:
                out[k] = rebase(out[k])
        return out

    def _prestart(self, row: dict[str, Any]) -> bool:
        probe = getattr(self._clock, "is_prestart_stamp", None)
        if probe is None:
            return False
        return any(row.get(k) is not None and probe(row[k]) for k in self._keys)

    def put(self, row: dict[str, Any]) -> None:
        if self._writer is None:
            return
        with self._lock:
            self._held.append(row)
            self._release_locked(final=False)

    def release(self) -> int:
        """Write held rows whose stamps are now in the episode frame (non-blocking, any thread)."""
        with self._lock:
            return self._release_locked(final=False)

    def flush(self) -> int:
        """Write everything held (rebased when the clock has started, raw otherwise)."""
        with self._lock:
            return self._release_locked(final=True)

    @property
    def n_held(self) -> int:
        with self._lock:
            return len(self._held)

    def _release_locked(self, *, final: bool) -> int:
        n = 0
        while self._held:
            row = self._rebased(self._held[0])
            if not final and self._prestart(row):
                break
            self._held.pop(0)
            self._writer.put(self._relpath, row, "jsonl")
            n += 1
        return n


@dataclass
class _Job:
    fn: Callable[[], Any]
    future: Future
    queue: str
    tag: str
    t_submitted: float


class VMReader:
    """Read-only calc_ops on two daemon workers (harness C-15; Section 2.4 T3a, T3b).

 Args:
 vm: the episode's ``VMClient``.
 clock: the ``EpisodeClock``; every stamp here is ``t_mono`` on it (I-11).
 read_retries: extra tries for a busy reply or a transport error (``vm.read_retries``).
 read_retry_backoff_s: sleep between tries on the worker (``vm.read_retry_backoff_s``).
 read_op_timeout_s: client timeout per read op (``vm.timeouts.read_op_s``).
 lock_wait_s: calc_ops VM-lock wait sent with each read (``vm.lock_wait_s.reader``).
 file_timeout_s: client timeout for ``/file`` (``vm.timeouts.file_s``).
 """

    def __init__(
        self,
        vm: "VMClient",
        clock: "EpisodeClock",
        *,
        read_retries: int = 2,
        read_retry_backoff_s: float = 0.2,
        read_op_timeout_s: float = 5.0,
        lock_wait_s: float = 3.0,
        file_timeout_s: float = 10.0,
    ) -> None:
        if read_retries < 0:
            raise ValueError("read_retries must be >= 0")
        self._vm = vm
        self._clock = clock
        self._read_retries = int(read_retries)
        self._backoff_s = float(read_retry_backoff_s)
        self._read_op_timeout_s = float(read_op_timeout_s)
        self._lock_wait_s = float(lock_wait_s)
        self._file_timeout_s = float(file_timeout_s)
        self._q_perception: queue_mod.Queue = queue_mod.Queue()
        self._q_geometry_probe: queue_mod.PriorityQueue = queue_mod.PriorityQueue()
        self._order = itertools.count()
        self._epoch = itertools.count(1)
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self._idents: dict[str, int] = {}
        self._started = False
        self._closed = False
        # busy intervals (t_start, t_end) per worker, for duty; a running job has t_end None
        self._busy: dict[str, deque] = {"T3a": deque(), "T3b": deque()}
        self._running_since: dict[str, Optional[float]] = {"T3a": None, "T3b": None}
        self._n_ops = 0
        self._n_retries = 0
        self._n_failed = 0

    @classmethod
    def from_config(
        cls,
        vm: "VMClient",
        clock: "EpisodeClock",
        cfg: "CalcConfig",
    ) -> "VMReader":
        """Build from ``calc.vm`` (read_retries, read_retry_backoff_s, timeouts, lock_wait_s.reader).

 ``vm.read_retries`` is applied once: when the client already retries reads itself (it declares
 an integer ``read_retries``, as ``OSWorldHTTPVMClient`` does), the reader does not retry again.
 """
        v = cfg.calc.vm
        client_retries = getattr(vm, "read_retries", None)
        client_retries_reads = isinstance(client_retries, int) and not isinstance(
            client_retries, bool
        )
        return cls(
            vm,
            clock,
            read_retries=0 if client_retries_reads else v.read_retries,
            read_retry_backoff_s=v.read_retry_backoff_s,
            read_op_timeout_s=v.timeouts.read_op_s,
            lock_wait_s=v.lock_wait_s.reader,
            file_timeout_s=v.timeouts.file_s,
        )

    # ----------------------------------------------------------------------------- lifecycle

    def start(self) -> None:
        """Start T3a and T3b (daemon threads, P3). Idempotent."""
        with self._lock:
            if self._started:
                return
            if self._closed:
                raise RuntimeError("VMReader is closed")
            self._started = True
            for name, target in (
                ("T3a", self._run_perception),
                ("T3b", self._run_geometry_probe),
            ):
                th = threading.Thread(
                    target=target, name=f"calc-reader-{name}", daemon=True
                )
                self._threads[name] = th
                th.start()
        # idents are set by the threads themselves; wait briefly so assertions have them
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with self._lock:
                if len(self._idents) == 2:
                    return
            time.sleep(0.001)
        raise RuntimeError("VMReader workers did not start within 2 s")

    def close(self, timeout_s: float = 2.0) -> None:
        """Stop both workers, join each with ``timeout_s`` (C-19 joins with a bound) and cancel queued jobs."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            started = self._started
        if started:
            self._q_perception.put(None)
            self._q_geometry_probe.put((_STOP_PRIORITY, next(self._order), None))
            deadline = time.monotonic() + max(0.0, timeout_s)
            for th in self._threads.values():
                th.join(max(0.0, deadline - time.monotonic()))
                if th.is_alive():
                    logger.warning(
                        f"VMReader worker {th.name} still running after {timeout_s} s"
                    )
        self._cancel_queued()

    def _cancel_queued(self) -> None:
        for q in (self._q_perception, self._q_geometry_probe):
            while True:
                try:
                    item = q.get_nowait()
                except queue_mod.Empty:
                    break
                job = item[2] if isinstance(item, tuple) else item
                if job is not None:
                    job.future.cancel()

    @property
    def worker_idents(self) -> Mapping[str, int]:
        """Thread idents of T3a and T3b (for other owners' assertions, e.g. VMClient)."""
        with self._lock:
            return MappingProxyType(dict(self._idents))

    def on_worker(self, queue: str) -> bool:
        """True when the calling thread is the worker that serves ``queue``."""
        worker = QUEUE_WORKER.get(queue)
        if worker is None:
            raise ValueError(f"unknown reader queue {queue!r}")
        return self._idents.get(worker) == threading.get_ident()

    # ----------------------------------------------------------------------------- submit

    def submit(self, op: str, args: dict[str, Any], *, queue: str, tag: str) -> Future:
        """Queue one read-only calc_ops op; the future resolves to its ``ExecResult`` (C-15).

 ``perception`` goes to T3a; ``geometry`` (before) ``probe`` to T3b. A failed op resolves to
 its non-ok ``ExecResult`` after the retries; it does not raise.

 Raises:
 ValueError: ``op`` is mutating, a view op, or not served by ``queue``; unknown queue.
 RuntimeError: the reader is closed.
 """
        self._check_op(op, queue)
        payload = dict(args)
        return self.submit_job(
            lambda: self.call(op, payload, queue=queue), queue=queue, tag=tag
        )

    def submit_job(self, fn: Callable[[], T], *, queue: str, tag: str) -> Future:
        """Run ``fn`` on the worker of ``queue`` (used by GeometryService and StateProbe).

 Inside ``fn`` use ``call`` for VM reads; it asserts the worker thread.
 """
        if queue not in QUEUE_OPS:
            raise ValueError(
                f"unknown reader queue {queue!r}; expected one of {tuple(QUEUE_OPS)}"
            )
        fut: Future = Future()
        job = _Job(
            fn=fn, future=fut, queue=queue, tag=tag, t_submitted=self._clock.now()
        )
        with self._lock:
            if self._closed:
                raise RuntimeError("VMReader is closed")
            if queue == "perception":
                self._q_perception.put(job)
            else:
                self._q_geometry_probe.put((_PRIORITY[queue], next(self._order), job))
        return fut

    def fetch_file(self, path: str, *, tag: str, queue: str = "probe") -> Future:
        """``GET /file`` on T3b (Section 2.4 lists ``/file`` there); resolves to the bytes."""
        if queue not in ("geometry", "probe"):
            raise ValueError("/file is served by T3b only (queue geometry or probe)")

        def job() -> bytes:
            self._assert_worker(queue, "/file")
            return self._vm.get_file(path, self._file_timeout_s)

        return self.submit_job(job, queue=queue, tag=tag)

    def cursor_position(self, *, tag: str, queue: str = "probe") -> Future:
        """``GET /cursor_position`` on T3b; resolves to ``((x, y), t)`` as the client returns it."""
        if queue not in ("geometry", "probe"):
            raise ValueError("/cursor_position on the reader is served by T3b only")

        def job() -> Any:
            self._assert_worker(queue, "/cursor_position")
            return self._vm.cursor_position()

        return self.submit_job(job, queue=queue, tag=tag)

    # ----------------------------------------------------------------------------- calls on a worker

    def call(self, op: str, args: dict[str, Any], *, queue: str) -> "ExecResult":
        """One read op with retries, on the worker that serves ``queue`` only (asserted)."""
        self._check_op(op, queue)
        self._assert_worker(queue, op)
        world = self._world_ops()  # desktop.app_ops: the world op that serves this read
        wop, wargs = world_read_request(world, op, args) if world is not None else (op, dict(args))
        attempt = 0
        while True:
            result = self._vm.calc_op(
                wop,
                dict(wargs),
                mutating=False,
                timeout_s=self._read_op_timeout_s,
                lock_wait_s=self._lock_wait_s,
            )
            with self._lock:
                self._n_ops += 1
            if (
                result.ok
                or not self._retryable(result)
                or attempt >= self._read_retries
            ):
                break
            attempt += 1
            with self._lock:
                self._n_retries += 1
            # sleeping is allowed on T3 (never on the loop thread)
            time.sleep(self._backoff_s)
        if world is not None:
            result = world_read_reply(op, wop, result)
        if not result.ok:
            # the caller gets the failed ExecResult and records it in its own event (geometry_snapshot,
            # probe_snapshot, perception); the reader only counts it
            with self._lock:
                self._n_failed += 1
            logger.debug(
                f"reader {op} on {queue} failed after {attempt + 1} attempt(s): {result.error_code}"
            )
        return result

    @staticmethod
    def _retryable(result: "ExecResult") -> bool:
        # busy replies and transport errors; op errors such as not_visible are answers, not faults
        return result.error_code == "busy" or result.transport_error is not None

    def view_snapshot(self) -> ViewSnapshot:
        """``get_view {pointer: false}`` then ``cell_to_screen {sheet, range: visible_range}`` (ADAPTER 7.2).

 Runs inline on T3b; from any other thread it is queued on the geometry queue and awaited.

 Raises:
 VMReadError: either op failed after its retries.
 """
        if self.on_worker("geometry"):
            return self._view_snapshot_inline()
        fut = self.submit_job(
            self._view_snapshot_inline, queue="geometry", tag="view_snapshot"
        )
        bound = (
            2 * (self._read_retries + 1) * (self._read_op_timeout_s + self._backoff_s)
            + 1.0
        )
        return fut.result(timeout=bound)

    def _view_snapshot_inline(self) -> ViewSnapshot:
        view_res = self.call("get_view", {"pointer": False}, queue="geometry")
        if not view_res.ok or not view_res.payload or "view" not in view_res.payload:
            raise VMReadError(
                f"get_view failed: {view_res.error or view_res.transport_error}",
                view_res,
            )
        view = view_res.payload["view"]
        sheet = str(view["sheet"])
        visible = str(view["visible_range"])
        c2s = self.call(
            "cell_to_screen", {"sheet": sheet, "range": visible}, queue="geometry"
        )
        if not c2s.ok or c2s.payload is None:
            raise VMReadError(
                f"cell_to_screen failed: {c2s.error or c2s.transport_error}", c2s
            )
        t_resp = self._clock.now()
        cols: dict[str, tuple[int, int]] = {}
        rows: dict[int, tuple[int, int]] = {}
        if c2s.payload.get("visible"):
            for letter, x0, x1 in c2s.payload.get("cols") or ():
                cols[str(letter)] = (int(x0), int(x1))
            for n, y0, y1 in c2s.payload.get("rows") or ():
                rows[int(n)] = (int(y0), int(y1))
        return ViewSnapshot(
            view_epoch=next(self._epoch),
            t_resp=t_resp,
            sheet_shown=sheet,
            visible_range=visible,
            zoom_pct=int(view.get("zoom") or 0),
            col_edges=MappingProxyType(cols),
            row_edges=MappingProxyType(rows),
            frozen_or_split=_freeze(view.get("frozen_or_split")),
            dialog=view.get("dialog"),
            edit_mode=bool(view.get("edit_mode")),
        )

    # ----------------------------------------------------------------------------- duty

    def duty(self, window_s: float, *, now: Optional[float] = None) -> float:
        """Busy seconds of T3a plus T3b over the last ``window_s``, divided by ``window_s``.

 The VM lock is shared by every read, so the probe's skip rule (``probe.max_duty``) uses the
 combined read load of both workers. Values above 1.0 mean both workers were busy at once.
 """
        if window_s <= 0:
            raise ValueError("window_s must be > 0")
        now = self._clock.now() if now is None else now
        lo = now - window_s
        busy = 0.0
        with self._lock:
            for worker, intervals in self._busy.items():
                for t_a, t_b in intervals:
                    busy += max(0.0, min(t_b, now) - max(t_a, lo))
                since = self._running_since[worker]
                if since is not None:
                    busy += max(0.0, now - max(since, lo))
        return busy / window_s

    def stats(self) -> dict[str, Any]:
        """Counters for run_meta and tests."""
        with self._lock:
            return {
                "n_ops": self._n_ops,
                "n_retries": self._n_retries,
                "n_failed": self._n_failed,
                "pending_perception": self._q_perception.qsize(),
                "pending_geometry_probe": self._q_geometry_probe.qsize(),
            }

    # ----------------------------------------------------------------------------- internals

    def _world_ops(self) -> Any:
        """The client's world ops (``desktop.app_ops``), or None (calc_ops)."""
        return getattr(getattr(self._vm, "compiler", None), "world_ops", None)

    def _check_op(self, op: str, queue: str) -> None:
        if queue not in QUEUE_OPS:
            raise ValueError(
                f"unknown reader queue {queue!r}; expected one of {tuple(QUEUE_OPS)}"
            )
        world = self._world_ops()
        if world is not None and op not in QUEUE_OPS[queue]:  # a world read op on any queue
            if world.op_class(op) != "read":
                raise ValueError(f"{op!r} is not a read op of the world's op table; the reader never mutates")
            return
        if op in MUTATING_OPS or op in VIEW_OPS:
            raise ValueError(
                f"{op!r} changes the VM and runs only on the InputLane (Section 2.4: reader never mutates)"
            )
        if op not in QUEUE_OPS[queue]:
            raise ValueError(
                f"op {op!r} is not served by the {queue} queue ({QUEUE_WORKER[queue]}); "
                f"allowed: {sorted(QUEUE_OPS[queue])}"
            )

    def _assert_worker(self, queue: str, what: str) -> None:
        worker = QUEUE_WORKER[queue]
        ident = self._idents.get(worker)
        if ident is None or ident != threading.get_ident():
            raise ThreadRuleViolation(
                f"{what} for queue {queue!r} must run on reader worker {worker}, "
                f"not on thread {threading.current_thread().name!r}"
            )

    def _register(self, worker: str) -> None:
        with self._lock:
            self._idents[worker] = threading.get_ident()

    def _run_job(self, worker: str, job: _Job) -> None:
        if not job.future.set_running_or_notify_cancel():
            return
        t_start = self._clock.now()
        with self._lock:
            self._running_since[worker] = t_start
        try:
            result = job.fn()
        except BaseException as exc:  # the future carries it to the caller
            job.future.set_exception(exc)
        else:
            job.future.set_result(result)
        finally:
            t_end = self._clock.now()
            with self._lock:
                self._running_since[worker] = None
                intervals = self._busy[worker]
                intervals.append((t_start, t_end))
                # keep a bounded history (duty windows are seconds long)
                while intervals and intervals[0][1] < t_end - 120.0:
                    intervals.popleft()

    def _run_perception(self) -> None:
        self._register("T3a")
        while True:
            job = self._q_perception.get()
            if job is None:
                return
            self._run_job("T3a", job)

    def _run_geometry_probe(self) -> None:
        self._register("T3b")
        while True:
            _prio, _order, job = self._q_geometry_probe.get()
            if job is None:
                return
            self._run_job("T3b", job)
