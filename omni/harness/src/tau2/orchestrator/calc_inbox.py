# HarnessInbox (the ADAPTER EventSink) and the evidence-cutoff drain (harness C-5, Section 2.3)
"""The harness inbox (harness C-5; Section 2.2 S1 and Section 2.3).

Every thread that is not the loop (lane worker, readers, capturer, perception worker, probe, the
adapter's asyncio loop, apparatus) reports what happened by ``post(t_mono, kind, payload, source=...)``
with the stamp of when it happened. Only the loop thread consumes: at S1 of tick ``k`` it calls
``drain(cutoff=t0_k, tick=k)`` and gets every item with ``t_mono < t0_k`` posted before the call, in
``(t_mono, seq)`` order. Items stamped at or after the cutoff are held for a later drain. An item
stamped before an earlier cutoff but posted after that drain is applied at the next drain with
``late = True``, keeping ``t_mono``, ``t_posted`` and ``tick_drained`` (Section 2.3).

Pre-start stamps of a ``WallEpisodeClock`` (posted before ``episode_t0`` is set at P8) are rebased onto
the episode frame at drain time, so pre-loop items arrive at tick 1 with negative ``t_mono``.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Optional, get_args

from loguru import logger

from tau2.domains.calc.interfaces import EpisodeClock, InboxSource
from tau2.orchestrator.calc_clock import rebase_stamp

__all__ = [
    "INBOX_SOURCES",
    "InboxItem",
    "HarnessInbox",
    "drained_summary",
]

INBOX_SOURCES: frozenset[str] = frozenset(get_args(InboxSource))


@dataclass(frozen=True)
class InboxItem:
    """One posted item (C-5).

 ``t_mono`` is the event's own stamp (arrival, send return, claim, capture), ``t_posted`` the clock
 time of the ``post`` call, ``seq`` the post order. ``tick_drained`` and ``late`` are set by
 ``drain``: ``late`` means the item was stamped before the previous cutoff but posted after that
 drain, so it is applied one tick later than its stamp alone would place it.
 """

    t_mono: float
    t_posted: float
    seq: int
    source: InboxSource
    kind: str
    payload: Any
    tick_drained: Optional[int] = None
    late: bool = False


class HarnessInbox:
    """Thread-safe inbox implementing the ADAPTER ``EventSink`` (C-5).

 Args:
 clock: the episode clock; stamps ``t_posted`` and rebases pre-start stamps at drain.
 loop_ident: ``threading.get_ident`` of the loop thread. When set, ``drain`` asserts it
 (R9 C2: only the loop consumes). ``bind_loop_thread`` sets it later.
 """

    def __init__(
        self, clock: EpisodeClock, *, loop_ident: Optional[int] = None
    ) -> None:
        self._clock = clock
        self._loop_ident = loop_ident
        self._lock = threading.Lock()
        self._items: list[InboxItem] = []
        self._next_seq = 0
        self._last_cutoff: Optional[float] = None
        self._closed = False
        self._held_over: tuple[int, ...] = ()
        self._n_posted = 0
        self._n_drained = 0
        self._n_late = 0
        self._n_dropped_after_close = 0

    # ------------------------------------------------------------------ any thread
    def post(self, t_mono: float, kind: str, payload: Any, *, source: str) -> None:
        """Record one item from any thread. Never blocks beyond a short lock.

 Raises:
 ValueError: on a non-finite ``t_mono``, an empty ``kind`` or a ``source`` outside
 ``InboxSource`` (a wiring bug; failing loudly keeps the record honest).
 """
        if source not in INBOX_SOURCES:
            raise ValueError(
                f"unknown inbox source {source!r}; expected one of {sorted(INBOX_SOURCES)}"
            )
        if not isinstance(kind, str) or not kind:
            raise ValueError(f"inbox kind must be a non-empty str, got {kind!r}")
        try:
            t = float(t_mono)
        except (TypeError, ValueError) as e:
            raise ValueError(f"inbox t_mono must be a number, got {t_mono!r}") from e
        if not math.isfinite(t):
            raise ValueError(f"inbox t_mono must be finite, got {t_mono!r}")
        with self._lock:
            if self._closed:
                # shutdown race: a worker callback after the loop ended; counted, not raised
                self._n_dropped_after_close += 1
                return
            t_posted = float(self._clock.now())
            item = InboxItem(
                t_mono=t,
                t_posted=t_posted,
                seq=self._next_seq,
                source=source,  # type: ignore[arg-type]
                kind=kind,
                payload=payload,
            )
            self._next_seq += 1
            self._n_posted += 1
            self._items.append(item)

    # ------------------------------------------------------------------ loop thread
    def bind_loop_thread(self, ident: Optional[int] = None) -> None:
        """Declare the loop thread (default: the calling thread)."""
        self._loop_ident = threading.get_ident() if ident is None else ident

    def _assert_loop(self, what: str) -> None:
        if self._loop_ident is not None and threading.get_ident() != self._loop_ident:
            raise AssertionError(
                f"HarnessInbox.{what} called off the loop thread (R9 C2): "
                f"thread {threading.get_ident()} != loop {self._loop_ident}"
            )

    def drain(self, cutoff: float, *, tick: Optional[int] = None) -> list[InboxItem]:
        """Take every item with ``t_mono < cutoff`` posted before this call (S1, loop only).

 Returned in ``(t_mono, seq)`` order with ``tick_drained = tick`` and ``late`` set. Items
 stamped at or after ``cutoff`` stay held (their seqs are ``held_over`` until the next drain).

 Raises:
 AssertionError: off the loop thread when ``loop_ident`` is set.
 ValueError: on a non-finite cutoff other than ``+inf`` (``+inf`` drains everything).
 """
        self._assert_loop("drain")
        cutoff = float(cutoff)
        if math.isnan(cutoff) or cutoff == -math.inf:
            raise ValueError(f"drain cutoff must be a number or +inf, got {cutoff!r}")
        with self._lock:
            items = self._items
            self._items = []
            prev_cutoff = self._last_cutoff
            self._last_cutoff = (
                cutoff if prev_cutoff is None else max(prev_cutoff, cutoff)
            )
        out: list[InboxItem] = []
        keep: list[InboxItem] = []
        for it in items:
            t = rebase_stamp(self._clock, it.t_mono)
            if t != it.t_mono or rebase_stamp(self._clock, it.t_posted) != it.t_posted:
                it = replace(
                    it, t_mono=t, t_posted=rebase_stamp(self._clock, it.t_posted)
                )
            if it.t_mono < cutoff:
                late = prev_cutoff is not None and it.t_mono < prev_cutoff
                out.append(replace(it, tick_drained=tick, late=late))
            else:
                keep.append(it)
        out.sort(key=lambda i: (i.t_mono, i.seq))
        with self._lock:
            # posts that arrived while we sorted were appended to the fresh list; keep post order
            self._items = keep + self._items
            self._held_over = tuple(i.seq for i in self._items)
            self._n_drained += len(out)
            n_late = sum(1 for i in out if i.late)
            self._n_late += n_late
        if n_late:
            logger.debug(f"calc inbox: {n_late} late item(s) drained at tick {tick}")
        return out

    def held_over(self) -> tuple[int, ...]:
        """Seqs still held after the last drain (stamped at or after its cutoff)."""
        return self._held_over

    def pending(self) -> int:
        """Items posted and not yet drained."""
        with self._lock:
            return len(self._items)

    def close(self) -> None:
        """Stop accepting posts (post-loop); later posts are counted as dropped."""
        with self._lock:
            self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "posted": self._n_posted,
                "drained": self._n_drained,
                "late": self._n_late,
                "pending": len(self._items),
                "dropped_after_close": self._n_dropped_after_close,
            }


# Row field `drained` (C-5): ids are inbox seqs, grouped by what the loop does with them.
_SOURCE_GROUP: dict[str, str] = {
    "lane": "transitions",
    "adapter": "adapter_events",
    "perception": "adapter_events",
    "capture": "captures",
    "probe": "snapshots",
    "reader": "snapshots",
    "apparatus": "apparatus",
}


def drained_summary(
    items: Iterable[InboxItem],
    *,
    held_over: Sequence[int] = (),
    acks: Sequence[str] = (),
) -> dict[str, list[Any]]:
    """Build the row field ``drained`` (C-5) from one drain: ids only.

 Keys: ``transitions`` (lane), ``adapter_events`` (adapter and perception), ``captures``,
 ``snapshots`` (probe and reader), ``acks`` (harness ack request ids, passed in by the caller,
 since acks come from the HarnessRequestExecutor and not from the inbox), ``held_over`` (seqs
 still held after the drain), plus ``apparatus`` (apparatus posts, a source C-5 names but the row
 key list does not) and ``late`` (seqs drained one tick late, Section 2.3).
 """
    out: dict[str, list[Any]] = {
        "transitions": [],
        "adapter_events": [],
        "captures": [],
        "snapshots": [],
        "acks": list(acks),
        "held_over": list(held_over),
        "apparatus": [],
        "late": [],
    }
    for it in items:
        out[_SOURCE_GROUP[it.source]].append(it.seq)
        if it.late:
            out["late"].append(it.seq)
    return out
