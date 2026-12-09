# GeometryService, cached view snapshots and A1 to screen rectangles (harness C-15; ADAPTER 7.2)
"""View geometry for perception, regions and ``WorldFlags`` (harness C-15; ADAPTER 7.2).

A snapshot is ``get_view`` then ``cell_to_screen {sheet, range: visible_range}`` on the reader's
geometry worker (T3b), with per-column and per-row edges; rectangles are computed locally from it.
Refresh triggers (C-15): after every settled E1 or E2 event, after ``add_sheet``, ``show_sheet``,
``rename_sheet`` and every user scroll, and after the infobar prime. Those call ``request_refresh``,
which never blocks (lane callbacks run on T2). Every snapshot is kept by its ``view_epoch`` so a
keyframe's geometry can be looked up for ``recall`` (ADAPTER 7.2, 7.4).

Events: ``geometry_snapshot{view_epoch, reasons, t_resp, sheet_shown, visible_range, zoom_pct,
dialog, edit_mode, error: null}`` posted to the inbox (source ``reader``); a failed refresh posts
``geometry_snapshot{view_epoch: null, reasons, error}`` and keeps the previous snapshot. The full
snapshot goes to ``state/views.jsonl`` through the ``ArtifactWriter`` (C-26); a row stamped before P8
is held and written on the episode origin with the next row, or by ``flush_records``.
"""

from __future__ import annotations

import re
import threading
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from typing import TYPE_CHECKING, Literal, Optional

from loguru import logger

from tau2.domains.calc.vm.reader import PrestartRowHold, ViewSnapshot, VMReader
from tau2.orchestrator.calc_types import WorldFlags

if TYPE_CHECKING:
    from tau2.domains.calc.interfaces import (
        ArtifactWriter,
        EpisodeClock,
        EventSink,
        ScreenFrame,
    )

__all__ = [
    "GeometryService",
    "ViewSnapshot",
    "parse_a1",
    "world_flags",
    "cursor_norm",
    "VIEWS_RELPATH",
]

VIEWS_RELPATH = "state/views.jsonl"

_A1_RE = re.compile(
    r"^(?:(?P<sheet>'(?:[^']|'')+'|[^!]+)!)?"
    r"\$?(?P<c0>[A-Za-z]{1,3})\$?(?P<r0>[0-9]+)"
    r"(?::\$?(?P<c1>[A-Za-z]{1,3})\$?(?P<r1>[0-9]+))?$"
)


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _col_letters(index: int) -> str:
    out = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def parse_a1(a1: str) -> tuple[Optional[str], str, int, str, int]:
    """Parse ``[Sheet!]A1[:B2]`` into ``(sheet, c0, r0, c1, r1)``, normalised so c0 <= c1 and r0 <= r1.

 Raises:
 ValueError: not an A1 cell or range.
 """
    m = _A1_RE.match(a1.strip())
    if m is None:
        raise ValueError(f"not an A1 cell or range: {a1!r}")
    sheet = m.group("sheet")
    if sheet is not None and sheet.startswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    c0, r0 = m.group("c0").upper(), int(m.group("r0"))
    c1 = (m.group("c1") or c0).upper()
    r1 = int(m.group("r1") or r0)
    if r0 < 1 or r1 < 1:
        raise ValueError(f"row numbers start at 1: {a1!r}")
    i0, i1 = sorted((_col_index(c0), _col_index(c1)))
    r0, r1 = sorted((r0, r1))
    return sheet, _col_letters(i0), r0, _col_letters(i1), r1


def cursor_norm(xy: tuple[int, int], w: int, h: int) -> tuple[int, int]:
    """Screen px to the 0 to 1000 units of the user's pointer actions (``round(1000 * x / w)``, as the
 apparatus maps regions), clamped to 0..1000."""
    if w <= 0 or h <= 0:
        raise ValueError(f"screen size must be positive, got {w}x{h}")
    nx = int(round(1000 * xy[0] / w))
    ny = int(round(1000 * xy[1] / h))
    return (min(1000, max(0, nx)), min(1000, max(0, ny)))


def world_flags(
    snap: Optional[ViewSnapshot], frame: Optional["ScreenFrame"]
) -> WorldFlags:
    """``TriggerView.world`` (harness C-16; USER_SIM 4.1): ``active_sheet = sheet_shown``,
 ``dialog_open = dialog is not None`` from the newest geometry snapshot, and ``cursor_xy_norm`` from
 the capture's cursor poll. These three activity flags are the only VM-derived values the user gets.
 Unknown parts are None (False for the dialog)."""
    cursor = None
    if frame is not None and frame.cursor_xy is not None:
        cursor = cursor_norm(frame.cursor_xy, frame.w, frame.h)
    return WorldFlags(
        active_sheet=snap.sheet_shown if snap is not None else None,
        dialog_open=bool(snap is not None and snap.dialog is not None),
        cursor_xy_norm=cursor,
    )


class GeometryService:
    """Cached view geometry (harness C-15).

 Args:
 reader: the episode's ``VMReader``; snapshots run on its geometry worker (T3b).
 clock: the ``EpisodeClock`` (stamps of posted events).
 inbox: optional ``EventSink`` for ``geometry_snapshot`` events.
 writer: optional ``ArtifactWriter`` for ``state/views.jsonl``.
 """

    def __init__(
        self,
        reader: VMReader,
        clock: "EpisodeClock",
        *,
        inbox: Optional["EventSink"] = None,
        writer: Optional["ArtifactWriter"] = None,
    ) -> None:
        self._reader = reader
        self._clock = clock
        self._inbox = inbox
        self._writer = writer
        self._lock = threading.Lock()
        self._current: Optional[ViewSnapshot] = None
        self._by_epoch: dict[int, ViewSnapshot] = {}
        # coalescing state for request_refresh
        self._queued: Optional[Future] = None
        self._queued_reasons: list[str] = []
        self._running = False
        self._rerun_reasons: list[str] = []
        self._n_snapshots = 0
        self._n_failed = 0
        self._n_requests = 0
        self._n_coalesced = 0
        self._views = PrestartRowHold(clock, writer, VIEWS_RELPATH, ("t_resp",))

    # ----------------------------------------------------------------------------- read API

    def current(self) -> Optional[ViewSnapshot]:
        """The newest snapshot, or None before the first one."""
        with self._lock:
            return self._current

    def by_epoch(self, view_epoch: Optional[int]) -> Optional[ViewSnapshot]:
        """The snapshot with this epoch (a keyframe's ``view_epoch``, for ``recall``)."""
        if view_epoch is None:
            return None
        with self._lock:
            return self._by_epoch.get(view_epoch)

    @staticmethod
    def geometry_mode(snap: ViewSnapshot) -> Literal["snapshot", "per_call"]:
        """``per_call`` when panes are frozen or split, or the snapshot has no edges (ADAPTER 7.2):
 perception then calls ``cell_to_screen`` per request and logs ``geometry_mode: per_call``."""
        if snap.frozen_or_split or not snap.col_edges or not snap.row_edges:
            return "per_call"
        return "snapshot"

    def rect(self, snap: ViewSnapshot, a1: str) -> Optional[tuple[int, int, int, int]]:
        """``(x, y, w, h)`` in screen px of an A1 cell (or range) from ``snap``'s edges.

 None when the named sheet is not the shown sheet, or any corner column or row is not in the
 snapshot's edges (off screen, or no edges in ``per_call`` mode).

 Raises:
 ValueError: ``a1`` is not an A1 cell or range.
 """
        sheet, c0, r0, c1, r1 = parse_a1(a1)
        if sheet is not None and sheet.casefold() != snap.sheet_shown.casefold():
            return None
        try:
            x0 = snap.col_edges[c0][0]
            x1 = snap.col_edges[c1][1]
            y0 = snap.row_edges[r0][0]
            y1 = snap.row_edges[r1][1]
        except KeyError:
            return None
        return (int(x0), int(y0), int(x1 - x0), int(y1 - y0))

    # ----------------------------------------------------------------------------- refresh

    def request_refresh(self, reason: str) -> None:
        """Queue a refresh on T3b and return at once (lane callbacks, C-7 and C-15).

 Coalesced: a refresh that is queued and not yet running absorbs the reason; one requested
 while a refresh runs schedules exactly one more after it, so the result is never older than
 the trigger.
 """
        with self._lock:
            self._n_requests += 1
            if self._queued is not None:
                self._queued_reasons.append(reason)
                self._n_coalesced += 1
                return
            if self._running:
                self._rerun_reasons.append(reason)
                self._n_coalesced += 1
                return
            self._queued_reasons = [reason]
            self._queued = self._submit_locked()

    def refresh(self, reason: str, wait_s: float = 0.0) -> Optional[ViewSnapshot]:
        """Refresh and wait up to ``wait_s`` for the result (pre-loop, and inline on T3b).

 On the reader's geometry worker the snapshot is taken inline. Elsewhere a refresh is queued
 (joining a queued one) and awaited; returns None when it failed or did not finish in time.
 """
        if self._reader.on_worker("geometry"):
            return self._take(reason_list=[reason])
        with self._lock:
            self._n_requests += 1
            if self._queued is not None:
                self._queued_reasons.append(reason)
                fut = self._queued
            else:
                self._queued_reasons = [reason]
                fut = self._queued = self._submit_locked()
        try:
            return fut.result(timeout=max(0.0, wait_s))
        except FutureTimeout:
            return None

    def flush_records(self) -> int:
        """Write ``state/views.jsonl`` rows still held for the episode origin (shutdown, C-20)."""
        return self._views.flush()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "n_snapshots": self._n_snapshots,
                "n_failed": self._n_failed,
                "n_requests": self._n_requests,
                "n_coalesced": self._n_coalesced,
            }

    # ----------------------------------------------------------------------------- internals

    def _submit_locked(self) -> Future:
        return self._reader.submit_job(
            self._job, queue="geometry", tag="geometry_refresh"
        )

    def _job(self) -> Optional[ViewSnapshot]:
        with self._lock:
            reasons = self._queued_reasons
            self._queued_reasons = []
            self._queued = None
            self._running = True
        try:
            snap = self._take(reason_list=reasons)
        finally:
            with self._lock:
                self._running = False
                rerun = self._rerun_reasons
                self._rerun_reasons = []
                if rerun and self._queued is None:
                    self._queued_reasons = rerun
                    self._queued = self._submit_locked()
                elif rerun:
                    self._queued_reasons.extend(rerun)
        return snap

    def _take(self, reason_list: list[str]) -> Optional[ViewSnapshot]:
        try:
            snap = self._reader.view_snapshot()
        except (
            Exception
        ) as exc:  # VMReadError or a transport fault: keep the last snapshot
            with self._lock:
                self._n_failed += 1
            logger.warning(f"geometry refresh failed ({', '.join(reason_list)}): {exc}")
            if self._inbox is not None:
                # C-26 has no error kind for this; the snapshot event carries the error, as probe rows do
                self._inbox.post(
                    self._clock.now(),
                    "geometry_snapshot",
                    {
                        "view_epoch": None,
                        "reasons": list(reason_list),
                        "error": str(exc),
                    },
                    source="reader",
                )
            return None
        with self._lock:
            self._current = snap
            self._by_epoch[snap.view_epoch] = snap
            self._n_snapshots += 1
        if self._writer is not None:
            row = snap.to_json()
            row["reasons"] = list(reason_list)
            self._views.put(row)
        if self._inbox is not None:
            self._inbox.post(
                snap.t_resp,
                "geometry_snapshot",
                {
                    "view_epoch": snap.view_epoch,
                    "reasons": list(reason_list),
                    "t_resp": snap.t_resp,
                    "sheet_shown": snap.sheet_shown,
                    "visible_range": snap.visible_range,
                    "zoom_pct": snap.zoom_pct,
                    "dialog": snap.dialog,
                    "edit_mode": snap.edit_mode,
                    "error": None,
                },
                source="reader",
            )
        return snap
