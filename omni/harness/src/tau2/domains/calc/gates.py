# InfraGate, RttGate, BudgetGate and Validity (harness C-27)
"""Pre-loop gates and in-run validity (harness C-27, R-13; RV2 #14, RV7 A-13, A-22, A-24, A-27).

- ``InfraGate.run(vm, runtime, *, live_probe, luna_probe, tts_probe) -> InfraReport`` at P4, bounded by
 ``infra_gate.budget_s``. Every screenshot comes from the running capturer (``capture_now`` and
 ``capturer.stats()``), never a direct ``/screenshot`` (RV2 #14). It ends with the notification check
 (a real show and close with the exact seeds.json title and body through the lane, banner inside the
 mask, mask region settled) and ``ring.set_floor(last_seq)``, so no gate frame is ever served (I-7).
- ``RttGate.run(session) -> RttReport`` at P6: 5 WebSocket pings, accept a median at or below 200 ms,
 else reconnect at most 5 times; after that the episode still runs flagged ``rtt_fail``. Recorded,
 never subtracted.
- ``BudgetGate``: episode pre-authorisation against the fcntl-locked JSONL ledger (P1), the per-episode
 cap on measured spend (loop: arithmetic only), prices only from ``calc_pilot.yaml``.
- ``Validity``: thresholds of ``calc.validity`` to ``degraded_reasons`` (P1).

Percentiles here are nearest-rank (``ceil(q * n)``-th smallest), so a p95 is always a measured value.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import io
import json
import math
import os
import statistics
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Protocol, Union, runtime_checkable

import numpy as np
from loguru import logger

from tau2.domains.calc.apparatus import (
    INFOBAR_ID,
    Apparatus,
    rect_inside,
    union_xyxy,
)
from tau2.domains.calc.config import check_billed_run
from tau2.domains.calc.errors import CalcConfigError, CalcPreloopError
from tau2.domains.calc.vm.compiler import CalcActionCompiler

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig, ValidityCfg
    from tau2.domains.calc.interfaces import (
        CaptureStats,
        EventSink,
        ExecResult,
        FrameRing,
        GeometryService,
        ResetReport,
        ScreenCapturer,
        ScreenFrame,
        VMClient,
    )

__all__ = [
    "geometry_check_cells",
    "CURSOR_TEMPLATE_MAX_MEAN_DIFF",
    "CURSOR_DIFF_MIN_FRACTION",
    "CURSOR_POLL_TOLERANCE_PX",
    "BANNER_HINT",
    "percentile_nearest_rank",
    "server_kill_prefix",
    "GateCheck",
    "InfraReport",
    "InfraGateRuntime",
    "InfraGate",
    "RttSession",
    "RttReport",
    "RttGate",
    "BudgetGate",
    "BUDGET_RECORD_KINDS",
    "BUDGET_PREAUTH_KINDS",
    "VALIDITY_REASONS",
    "ValidityReport",
    "Validity",
]



def geometry_check_cells(cfg: CalcConfig) -> tuple[str, tuple[str, ...]]:
    """C-27 "GeometryService round trip on 4 cells": the sheet and cells of the world's
 ``desktop.geometry_check`` (header row and data corners of its table)."""
    spec = cfg.call.desktop_value("geometry_check") or {}
    sheet, cells = spec.get("sheet"), tuple(str(c) for c in spec.get("cells") or ())
    if not sheet or not cells:
        raise CalcConfigError("world.yaml desktop.geometry_check needs a sheet and its cells")
    return str(sheet), cells

# Cursor-in-frame (RV7 A-22). Chosen here, the spec gives no numbers: mean RGB difference over the
# sprite's opaque pixels for a template match, and the share of the sprite box that must change when the
# pointer moves away (size-only template). JPEG q95 noise stays far below both.
CURSOR_TEMPLATE_MAX_MEAN_DIFF = 48.0
CURSOR_DIFF_MIN_FRACTION = 0.05
CURSOR_POLL_TOLERANCE_PX = 2
CURSOR_MOVE_S = 0.1
BANNER_HINT = (
    "no banner seen: enable banners with "
    "`gsettings set org.gnome.desktop.notifications show-banners true` (README_VM Section 5) "
    "or use the infobar backend"
)

Clock = Callable[[], float]
Rect = tuple[int, int, int, int]


def percentile_nearest_rank(values: Sequence[float], q: float) -> Optional[float]:
    """The ``ceil(q * n)``-th smallest value (q in (0, 1]); None for no values."""
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    k = max(1, math.ceil(q * len(ordered)))
    return ordered[min(k, len(ordered)) - 1]


def server_kill_prefix(cfg: CalcConfig) -> list[str]:
    """The C-8 server-side ``timeout`` prefix every ``/execute`` argv carries (RV2 #2), as the
 ``CalcActionCompiler`` writes it."""
    return CalcActionCompiler.from_config(cfg).execute_prefix()


# =============================================================================================
# InfraGate (P4)
# =============================================================================================


@dataclass
class GateCheck:
    """One pre-loop check: its value, its threshold, and why it failed (``infra_gate.json``)."""

    name: str
    ok: bool
    value: Any = None
    threshold: Any = None
    detail: Optional[str] = None
    skipped: bool = False

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InfraReport:
    """Result of ``InfraGate.run`` (``infra_gate.json``, C-26).

 ``notify`` holds ``{backend, check, show_ok, notif_id, banner_bbox, inside_mask, close_ok, settle_ok,
 floor_seq}`` plus the mask used; ``rtt`` is attached later by the P6 RTT gate (``attach_rtt``).
 """

    ok: bool
    checks: list[GateCheck]
    notify: dict[str, Any]
    t_start: float
    t_end: float
    budget_s: float
    floor_seq: Optional[int]
    rtt: Optional[dict[str, Any]] = None

    @property
    def elapsed_s(self) -> float:
        return self.t_end - self.t_start

    @property
    def failed(self) -> list[str]:
        return [c.name for c in self.checks if not c.ok and not c.skipped]

    def check(self, name: str) -> GateCheck:
        for c in self.checks:
            if c.name == name:
                return c
        raise KeyError(name)

    def attach_rtt(self, rtt: Union[RttReport, Mapping[str, Any]]) -> None:
        self.rtt = rtt.to_json() if isinstance(rtt, RttReport) else dict(rtt)

    def to_json(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "failed": self.failed,
            "elapsed_s": round(self.elapsed_s, 4),
            "budget_s": self.budget_s,
            "t_start": self.t_start,
            "t_end": self.t_end,
            "floor_seq": self.floor_seq,
            "checks": [c.to_json() for c in self.checks],
            "notify": self.notify,
            "rtt": self.rtt,
        }

    def raise_for_failure(self, stage: str = "P4") -> None:
        """Raise ``CalcPreloopError(stage, "infra_gate_failed")`` naming every failed check."""
        if not self.ok:
            raise CalcPreloopError(
                stage,
                "infra_gate_failed",
                detail="failed checks: " + ", ".join(self.failed),
            )


@runtime_checkable
class InfraGateRuntime(Protocol):
    """What ``InfraGate.run`` reads from the runtime (chosen here: C-27 passes ``runtime`` unnamed).

 ``CalcRuntime`` satisfies it by attribute names; the infra CLI's stack does too.
 """

    cfg: CalcConfig
    clock: Any  # EpisodeClock (``now()``); pre-loop stamps are rebased later (Section 2.1 P8)
    capturer: ScreenCapturer
    ring: FrameRing
    geometry: GeometryService
    apparatus: Apparatus
    sink: Optional[EventSink]
    sidecar: Mapping[str, Any]
    reset_report: Optional[ResetReport]


ProbeFn = Callable[[], Any]  # returns milliseconds (a float, or an object with ``.ms``)


class _GateBudgetExhausted(Exception):
    pass


def _rgb(frame: ScreenFrame) -> np.ndarray:
    from PIL import Image

    with Image.open(io.BytesIO(frame.native_jpeg)) as im:
        return np.asarray(im.convert("RGB"), dtype=np.int16)


def _changed(a: np.ndarray, b: np.ndarray, threshold: int) -> np.ndarray:
    return np.abs(a - b).max(axis=2) > threshold


# The GNOME top bar (screen rows 0 to 26 on the 1920 x 1080 VM) holds the minute clock, and the notification
# mask overlaps it. The settle comparison ignores these rows: a minute rollover after the pre-show capture
# otherwise keeps the mask from ever matching again, and the gate spends its whole budget waiting (episode
# B_s0_F1: notify_check settle_ok false, then gemini_setup, luna_ping and tts_first_audio skipped).
TOP_BAR_ROWS = 27


def _bbox(mask: np.ndarray) -> Optional[Rect]:
    rows = np.flatnonzero(mask.any(axis=1))
    if rows.size == 0:
        return None
    cols = np.flatnonzero(mask.any(axis=0))
    return (int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1)


# slice 4: the banner of a world's notify check is the changed region that touches the mask, so a window that
# repaints elsewhere on the screen while the banner shows (Shotcut drawing its first video frame after the setup,
# measured on the Computer use disk) is not taken for part of the banner. Cells of this many pixels, 8-connected.
BANNER_CELL_PX = 8


def _component_bbox(mask: np.ndarray, seed: Rect, cell: int = BANNER_CELL_PX) -> Optional[Rect]:
    """The bounding box of the changed pixels connected (on a ``cell`` px grid) to any changed cell inside
 ``seed`` (x0, y0, x1, y1), or None when nothing inside ``seed`` changed."""
    h, w = mask.shape
    gh, gw = (h + cell - 1) // cell, (w + cell - 1) // cell
    pad = np.zeros((gh * cell, gw * cell), dtype=bool)
    pad[:h, :w] = mask
    grid = pad.reshape(gh, cell, gw, cell).any(axis=(1, 3))
    x0, y0 = max(0, seed[0] // cell), max(0, seed[1] // cell)
    x1, y1 = min(gw, (seed[2] + cell - 1) // cell), min(gh, (seed[3] + cell - 1) // cell)
    todo = [(r, c) for r in range(y0, y1) for c in range(x0, x1) if grid[r, c]]
    if not todo:
        return None
    seen = np.zeros_like(grid)
    for r, c in todo:
        seen[r, c] = True
    while todo:
        r, c = todo.pop()
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                rr, cc = r + dr, c + dc
                if 0 <= rr < gh and 0 <= cc < gw and grid[rr, cc] and not seen[rr, cc]:
                    seen[rr, cc] = True
                    todo.append((rr, cc))
    keep = np.repeat(np.repeat(seen, cell, axis=0), cell, axis=1)[:h, :w] & mask
    return _bbox(keep)


class InfraGate:
    """The P4 infrastructure gate (harness C-27). Runs on the main thread before the loop.

 Args:
 cfg: the loaded ``CalcConfig`` (``infra_gate``, ``vm``, ``screen`` sections).
 sleep: wait function for polling waits (tests pass one that advances a fake clock).
 """

    def __init__(
        self, cfg: CalcConfig, *, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self._cfg = cfg
        self._sleep = sleep

    def run(
        self,
        vm: VMClient,
        runtime: InfraGateRuntime,
        *,
        live_probe: Optional[ProbeFn] = None,
        luna_probe: Optional[ProbeFn] = None,
        tts_probe: Optional[ProbeFn] = None,
    ) -> InfraReport:
        """Run every C-27 pre-loop check; never raises for a failed check (see ``raise_for_failure``).

 A probe left None is recorded as ``skipped`` (it is measured by its owner at its own stage, for
 example the Gemini setup latency at P6); the infra CLI passes none, so it makes no paid call.
 """
        return _GateRun(self._cfg, vm, runtime, self._sleep).run(
            live_probe=live_probe, luna_probe=luna_probe, tts_probe=tts_probe
        )


class _GateRun:
    def __init__(
        self,
        cfg: CalcConfig,
        vm: VMClient,
        rt: InfraGateRuntime,
        sleep: Callable[[float], None],
    ) -> None:
        self.cfg = cfg
        self.c = cfg.calc
        self.g = cfg.calc.infra_gate
        self.vm = vm
        self.rt = rt
        self.app: Apparatus = rt.apparatus
        self.sleep = sleep
        self.now: Clock = rt.clock.now
        self.checks: list[GateCheck] = []
        self.max_seq: Optional[int] = None
        self.t_start = self.now()
        self.deadline = self.t_start + self.g.budget_s
        self.compiler = CalcActionCompiler.from_config(cfg)
        self.notify: dict[str, Any] = {
            "backend": self.app.backend,
            "check": None,
            "show_ok": False,
            "notif_id": None,
            "banner_bbox": None,
            "inside_mask": None,
            "close_ok": False,
            "settle_ok": False,
            "floor_seq": None,
            "mask_rect_used": None,
            "first_visible_ms": None,
            "excluded_from_sent_frames": True,
        }

    # ---------------------------------------------------------------- plumbing
    def remaining(self) -> float:
        return self.deadline - self.now()

    def add(
        self,
        name: str,
        ok: bool,
        value: Any = None,
        threshold: Any = None,
        detail: Optional[str] = None,
        skipped: bool = False,
    ) -> GateCheck:
        chk = GateCheck(
            name=name,
            ok=bool(ok),
            value=value,
            threshold=threshold,
            detail=detail,
            skipped=skipped,
        )
        self.checks.append(chk)
        if not chk.ok and not skipped:
            logger.warning(
                f"infra gate check {name} failed: {detail} (value {value!r})"
            )
        return chk

    def post(self, kind: str, payload: dict[str, Any]) -> None:
        if self.rt.sink is not None:
            self.rt.sink.post(self.now(), kind, payload, source="apparatus")

    def capture(self, after_t: Optional[float]) -> Optional[ScreenFrame]:
        """One capture through the running capturer, at or after ``after_t``; None when out of budget."""
        timeout = self.c.screen.capture_now_timeout_s
        while self.remaining() > 0:
            f = self.rt.capturer.capture_now(timeout_s=timeout, after_t=after_t)
            if f is not None:
                self.max_seq = (
                    f.seq if self.max_seq is None else max(self.max_seq, f.seq)
                )
                return f
        return None

    def wait_record(self, rec: Any) -> Optional[Any]:
        """Wait on the gate clock and budget for a lane record to be terminal (pre-loop only).

 Returns the terminal snapshot (the lane's records are copies), or None out of budget.
 """
        while True:
            final = self.app.wait_terminal(rec, 0.0)
            if final is not None:
                return final
            left = self.remaining()
            if left <= 0:
                return None
            self.sleep(min(0.02, left))

    @staticmethod
    def completed(rec: Optional[Any]) -> bool:
        return (
            rec is not None
            and str(getattr(rec.state, "value", rec.state)) == "COMPLETED"
        )

    def calc_read(self, op: str, args: dict[str, Any]) -> ExecResult:
        t = self.c.vm
        return self.vm.calc_op(
            op,
            args,
            mutating=False,
            timeout_s=t.timeouts.read_op_s,
            lock_wait_s=t.lock_wait_s.reader,
        )

    def execute_read(self, argv: list[str]) -> ExecResult:
        """A read-only ``/execute`` (no VM effect); unprefixed argv get the C-8 prefix here."""
        if not self.compiler.has_prefix(argv):
            argv = self.compiler.with_prefix(argv)
        return self.vm.execute(
            list(argv), mutating=False, timeout_s=self.c.vm.timeouts.execute_s
        )

    @staticmethod
    def payload_of(res: ExecResult) -> dict[str, Any]:
        if isinstance(res.payload, Mapping):
            return dict(res.payload)
        for line in reversed((res.stdout_tail or "").strip().splitlines()):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                return obj
        return {}

    @staticmethod
    def ms_of(res: ExecResult) -> float:
        return (res.t_resp - res.t_req) * 1000.0

    # ---------------------------------------------------------------- the run
    def run(self, *, live_probe, luna_probe, tts_probe) -> InfraReport:
        steps: list[tuple[str, Callable[[], None]]] = [
            ("screen_size", self.check_screen_size),
            ("screenshot_latency", self.check_screenshot),
            ("calc_ops_ping", self.check_ping),
            ("execute_noop", self.check_execute),
            ("cursor_latency", self.check_cursor_latency),
            ("window_title", self.check_window),
            ("input_sha256", self.check_input_sha),
            ("reset_marker", self.check_reset_marker),
            ("cursor_in_frame", self.check_cursor_in_frame),
            ("geometry_roundtrip", self.check_geometry),
            ("ui_rect_sheet_tabs", self.check_ui_rect),
            ("vm_notes_notify", self.check_notes),
            ("notify_check", self.check_notify),
            (
                "gemini_setup",
                lambda: self.check_probe(
                    "gemini_setup", live_probe, self.g.gemini_setup_ms
                ),
            ),
            (
                "luna_ping",
                lambda: self.check_probe("luna_ping", luna_probe, self.g.luna_ping_ms),
            ),
            (
                "tts_first_audio",
                lambda: self.check_probe(
                    "tts_first_audio", tts_probe, self.g.tts_first_audio_ms
                ),
            ),
        ]
        for name, fn in steps:
            if self.remaining() <= 0:
                self.add(
                    name,
                    False,
                    detail="infra_gate.budget_s exhausted before this check",
                )
                continue
            try:
                fn()
            except _GateBudgetExhausted:
                self.add(
                    name,
                    False,
                    detail="infra_gate.budget_s exhausted during this check",
                )
            except Exception as e:  # one broken check must not hide the others
                logger.exception(f"infra gate check {name} raised")
                self.add(name, False, detail=f"{type(e).__name__}: {e}")
        floor = self.set_floor()
        elapsed = self.now() - self.t_start
        self.add(
            "budget",
            elapsed <= self.g.budget_s,
            value=round(elapsed, 3),
            threshold=self.g.budget_s,
            detail=None
            if elapsed <= self.g.budget_s
            else "gate exceeded infra_gate.budget_s",
        )
        t_end = self.now()
        ok = all(c.ok or c.skipped for c in self.checks)
        report = InfraReport(
            ok=ok,
            checks=self.checks,
            notify=self.notify,
            t_start=self.t_start,
            t_end=t_end,
            budget_s=self.g.budget_s,
            floor_seq=floor,
        )
        self.post(
            "infra_gate",
            {
                "ok": ok,
                "failed": report.failed,
                "elapsed_s": round(report.elapsed_s, 4),
                "floor_seq": floor,
            },
        )
        return report

    def set_floor(self) -> Optional[int]:
        """``ring.set_floor`` at the newest capture seen, so no gate frame is ever served (I-7)."""
        f = None
        if self.remaining() > 0 or self.max_seq is None:
            try:
                f = self.rt.capturer.capture_now(
                    timeout_s=self.c.screen.capture_now_timeout_s, after_t=self.now()
                )
            except Exception as e:
                logger.warning(f"final gate capture failed: {e}")
        if f is not None:
            self.max_seq = f.seq if self.max_seq is None else max(self.max_seq, f.seq)
        if self.max_seq is None:
            return None
        # the ring emits ring_floor{seq, reason} itself (C-12); the gate only sets it
        self.rt.ring.set_floor(self.max_seq)
        self.notify["floor_seq"] = self.max_seq
        return self.max_seq

    # ---------------------------------------------------------------- the checks
    def check_screen_size(self) -> None:
        w, h = self.vm.screen_size()
        want = tuple(self.c.vm.expect_screen_wh)
        self.add(
            "screen_size",
            (w, h) == want,
            value=[w, h],
            threshold=list(want),
            detail=None
            if (w, h) == want
            else "screen size differs from vm.expect_screen_wh",
        )

    def check_screenshot(self) -> None:
        n_want = self.g.samples
        stats = self.rt.capturer.stats()
        while stats.n_captures < n_want and self.remaining() > 0:
            self.sleep(min(0.05, max(0.0, self.remaining())))
            stats = self.rt.capturer.stats()
        value = {
            "n": stats.n_captures,
            "p50_ms": stats.latency_p50_ms,
            "p95_ms": stats.latency_p95_ms,
        }
        if stats.n_captures < n_want or stats.latency_p95_ms is None:
            self.add(
                "screenshot_latency",
                False,
                value=value,
                threshold=self.g.screenshot_p95_ms,
                detail=f"capturer had {stats.n_captures} of {n_want} captures",
            )
            return
        ok = stats.latency_p95_ms <= self.g.screenshot_p95_ms
        self.add(
            "screenshot_latency",
            ok,
            value=value,
            threshold=self.g.screenshot_p95_ms,
            detail=None if ok else "screenshot p95 above infra_gate.screenshot_p95_ms",
        )

    def check_ping(self) -> None:
        world = getattr(getattr(self.vm, "compiler", None), "world_ops", None)
        if world is not None:  # the world's own VM-side ops (desktop.app_ops)
            self.check_ping_world_ops(world)
            return
        lat, last, bad = [], {}, []
        for _ in range(self.g.samples):
            if self.remaining() <= 0:
                raise _GateBudgetExhausted()
            res = self.calc_read("ping", {"wait_s": 0})
            lat.append(self.ms_of(res))
            if not res.ok:
                bad.append(res.error or res.transport_error or "ping failed")
            else:
                last = self.payload_of(res)
        p95 = percentile_nearest_rank(lat, 0.95)
        problems = list(dict.fromkeys(bad))
        if last.get("calc_ops") != self.c.vm.calc_ops.version:
            problems.append(
                f"calc_ops version {last.get('calc_ops')!r} != {self.c.vm.calc_ops.version!r}"
            )
        if last.get("controllers_locked"):
            problems.append("controllers_locked is true")
        if last.get("inflight_marker"):
            problems.append("inflight_marker is set")
        lo = last.get("lo_version")
        if (
            self.c.vm.expect_lo_version is not None
            and lo != self.c.vm.expect_lo_version
        ):
            problems.append(f"LibreOffice {lo!r} != vm.expect_lo_version")
        if p95 is None or p95 > self.g.calc_op_ping_p95_ms:
            problems.append("ping p95 above infra_gate.calc_op_ping_p95_ms")
        value = {
            "p50_ms": percentile_nearest_rank(lat, 0.5),
            "p95_ms": p95,
            "n": len(lat),
            "calc_ops": last.get("calc_ops"),
            "lo_version": lo,
            "controllers_locked": last.get("controllers_locked"),
            "inflight_marker": last.get("inflight_marker"),
            "title": last.get("title"),
        }
        self.add(
            "calc_ops_ping",
            not problems,
            value=value,
            threshold=self.g.calc_op_ping_p95_ms,
            detail="; ".join(problems) or None,
        )

    def check_ping_world_ops(self, world: Any) -> None:
        """``calc_ops_ping`` for a world with its own VM-side ops: the same samples and p95 bound, and the
 ping must answer the op table's version, protocol and table hash with every app module loaded."""
        lat, last, bad = [], {}, []
        for _ in range(self.g.samples):
            if self.remaining() <= 0:
                raise _GateBudgetExhausted()
            res = self.calc_read(world.ping_op, {})
            lat.append(self.ms_of(res))
            if not res.ok:
                bad.append(res.error or res.transport_error or "ping failed")
            else:
                last = self.payload_of(res)
        p95 = percentile_nearest_rank(lat, 0.95)
        problems = list(dict.fromkeys(bad)) + (world.ping_problems(last) if last else ["no ping answered"])
        if p95 is None or p95 > self.g.calc_op_ping_p95_ms:
            problems.append("ping p95 above infra_gate.calc_op_ping_p95_ms")
        got = last.get("receipt") if isinstance(last.get("receipt"), Mapping) else {}
        value = {
            "p50_ms": percentile_nearest_rank(lat, 0.5),
            "p95_ms": p95,
            "n": len(lat),
            "app_ops": got.get("version"),
            "table_sha256": got.get("table_sha256"),
            "apps": got.get("apps"),
            "healed": last.get("healed"),
        }
        self.add(
            "calc_ops_ping",
            not problems,
            value=value,
            threshold=self.g.calc_op_ping_p95_ms,
            detail="; ".join(problems) or None,
        )

    def check_execute(self) -> None:
        lat, bad = [], []
        for _ in range(self.g.samples):
            if self.remaining() <= 0:
                raise _GateBudgetExhausted()
            res = self.execute_read(["true"])
            lat.append(self.ms_of(res))
            if not (res.ok and res.vm_rc == 0):
                bad.append(
                    f"returncode {res.vm_rc} {res.transport_error or ''}".strip()
                )
        p95 = percentile_nearest_rank(lat, 0.95)
        problems = list(dict.fromkeys(bad))
        if p95 is None or p95 > self.g.execute_noop_p95_ms:
            problems.append("execute p95 above infra_gate.execute_noop_p95_ms")
        self.add(
            "execute_noop",
            not problems,
            value={
                "p50_ms": percentile_nearest_rank(lat, 0.5),
                "p95_ms": p95,
                "n": len(lat),
            },
            threshold=self.g.execute_noop_p95_ms,
            detail="; ".join(problems) or None,
        )

    def check_cursor_latency(self) -> None:
        lat = []
        for _ in range(self.g.samples):
            if self.remaining() <= 0:
                raise _GateBudgetExhausted()
            t = self.now()
            self.vm.cursor_position()
            lat.append((self.now() - t) * 1000.0)
        p95 = percentile_nearest_rank(lat, 0.95)
        ok = p95 is not None and p95 <= self.g.cursor_p95_ms
        self.add(
            "cursor_latency",
            ok,
            value={
                "p50_ms": percentile_nearest_rank(lat, 0.5),
                "p95_ms": p95,
                "n": len(lat),
            },
            threshold=self.g.cursor_p95_ms,
            detail=None if ok else "cursor_position p95 above infra_gate.cursor_p95_ms",
        )

    def _scenario_task(self) -> bool:
        """Slice 9: the call runs a scenario task (its start built by the world's setup hook)."""
        return bool(getattr(self.rt, "scenario_task", False))

    def check_window_scenario_task(self) -> None:
        """``window_title`` for a scenario task: the world's setup opened every start window and brought the
 front one forward (its own checks, by window class or title), and those windows are still listed now."""
        rep = getattr(self.rt, "_setup_report", None) or getattr(self.rt, "setup_report", None) or {}
        steps = rep.get("steps") or {}
        problems = [f"setup step {k} did not pass" for k in ("windows", "front")
                    if k in steps and not (steps[k] or {}).get("ok")]
        res = self.execute_read(["wmctrl", "-l"])
        listed = (res.stdout_tail or "").splitlines() if res.ok else []
        want = [w.get("id") for w in (steps.get("windows") or {}).get("result") or [] if isinstance(w, Mapping)]
        gone = [w for w in want if w and not any(ln.lower().startswith(str(w).lower()) for ln in listed)]
        if not res.ok:
            problems.append(f"wmctrl failed (rc {res.vm_rc})")
        elif want and len(gone) == len(want):  # an app may replace its first window (the id changes): all gone fails
            problems.append(f"none of the start windows is listed any more: {gone}")
        self.add("window_title", not problems, value={"front": (steps.get("front") or {}).get("result"),
                                                      "listed": listed[:20], "replaced": gone},
                 threshold="the world setup's windows and front", detail="; ".join(problems) or None)

    def check_window(self) -> None:
        if self._scenario_task():  # slice 9
            self.check_window_scenario_task()
            return
        match = self.c.vm.window_match
        res = self.execute_read(["wmctrl", "-l"])
        lines = [ln for ln in (res.stdout_tail or "").splitlines() if match in ln]
        ok = bool(res.ok and lines)
        # non-strict (R-13): the title separator differs between LibreOffice 7.3 and 24.2
        self.add(
            "window_title",
            ok,
            value=lines[0] if lines else None,
            threshold=match,
            detail=None
            if ok
            else f"no window title contains {match!r} (wmctrl rc {res.vm_rc})",
        )

    def check_input_sha(self) -> None:
        from tau2.domains.calc.environment import seed_record

        cw = self.rt.sidecar.get("calcworld") or {}
        path, seed = cw.get("file"), cw.get("seed")
        if not path and self._scenario_task():  # slice 9: a scenario that starts from no file
            self.add("input_sha256", True, skipped=True,
                     detail="the scenario starts from no file; the world setup checked its sites and mail")
            return
        if not path or not seed:
            self.add(
                "input_sha256", False, detail="sidecar lacks calcworld.file or seed"
            )
            return
        want = seed_record(seed, call=self.cfg.call)[
            "input_sha256"
        ]  # the seed table is the only one (R-1)
        if cw.get("input_sha256") != want:
            self.add(
                "input_sha256",
                False,
                value=cw.get("input_sha256"),
                threshold=want,
                detail="the sidecar's input pin differs from seeds.json",
            )
            return
        data = self.vm.get_file(path, self.c.vm.timeouts.file_s)
        got = hashlib.sha256(data).hexdigest()
        self.add(
            "input_sha256",
            got == want,
            value=got,
            threshold=want,
            detail=None if got == want else f"{path} differs from the seeds.json input",
        )

    def check_reset_marker(self) -> None:
        rep = self.rt.reset_report
        if rep is None:
            self.add(
                "reset_marker",
                False,
                detail="no reset report from the lease (RV7 A-24)",
            )
            return
        ok = rep.marker_absent is True
        self.add(
            "reset_marker",
            ok,
            value={"marker_absent": rep.marker_absent, "setup_ok": rep.setup_ok},
            threshold=True,
            detail=None if ok else "the pre-reset marker survived the reset",
        )

    # ---- cursor in frame (RV7 A-22), then park
    def cursor_points(self) -> list[tuple[int, int]]:
        w, h = self.c.vm.expect_screen_wh
        return [
            (int(w * 0.30), int(h * 0.45)),
            (int(w * 0.45), int(h * 0.55)),
            (int(w * 0.60), int(h * 0.45)),
        ]

    def move(self, xy: tuple[int, int]) -> tuple[Any, Optional[ScreenFrame]]:
        rec = self.wait_record(self.app.move_pointer(xy, CURSOR_MOVE_S))
        if rec is None:
            raise _GateBudgetExhausted()
        after = rec.t_completed if rec.t_completed is not None else self.now()
        return rec, self.capture(after)

    def check_cursor_in_frame(self) -> None:
        sprite = self.app.notes.cursor_sprite
        points = self.cursor_points()
        shots: list[tuple[tuple[int, int], Any, Optional[ScreenFrame]]] = []
        park = tuple(self.c.vm.pointer.park_xy)
        try:
            for p in points:
                rec, f = self.move(p)
                shots.append((p, rec, f))
        except _GateBudgetExhausted:
            self.app.move_pointer(park, CURSOR_MOVE_S)  # park anyway, without waiting
            raise
        park_rec, park_frame = self.move(
            park
        )  # park at the neutral point before the notify check
        results = []
        for i, (p, rec, f) in enumerate(shots):
            nxt = shots[i + 1][2] if i + 1 < len(shots) else park_frame
            results.append(self._cursor_point(p, rec, f, nxt, sprite))
        parked = self.completed(park_rec)
        all_ok = all(r["ok"] for r in results) and parked
        value = {
            "points": results,
            "park_xy": list(park),
            "parked": parked,
            "method": "template" if sprite and sprite.get("png_b64") else "size_diff",
        }
        if not sprite or not sprite.get("size"):
            value["method"] = None
            detail = "vm_notes cursor_sprite is not measured (RV7 A-22)"
            all_ok = False
        else:
            detail = None if all_ok else "cursor not found in frame at every point"
        if not self.g.require_cursor_in_frame:
            self.add(
                "cursor_in_frame",
                True,
                value=value,
                threshold="record only",
                detail=detail and f"recorded only: {detail}",
            )
            return
        self.add("cursor_in_frame", all_ok, value=value, threshold=True, detail=detail)

    def _cursor_point(self, p, rec, f, nxt, sprite) -> dict[str, Any]:
        out: dict[str, Any] = {
            "xy": list(p),
            "action_id": rec.action_id,
            "state": str(getattr(rec.state, "value", rec.state)),
            "seq": f.seq if f is not None else None,
        }
        if f is None or out["state"] != "COMPLETED":
            out.update(ok=False, why="no move or no capture")
            return out
        if f.cursor_xy is not None:
            out["cursor_xy"] = list(f.cursor_xy)
            out["poll_ok"] = (
                abs(f.cursor_xy[0] - p[0]) <= CURSOR_POLL_TOLERANCE_PX
                and abs(f.cursor_xy[1] - p[1]) <= CURSOR_POLL_TOLERANCE_PX
            )
        if not sprite or not sprite.get("size"):
            out.update(ok=False, why="no sprite")
            return out
        img = _rgb(f)
        sw, sh = int(sprite["size"][0]), int(sprite["size"][1])
        # OSWorld pastes the sprite top-left at the pointer, hotspot ignored (README_VM Section 3)
        x0, y0 = p
        x1, y1 = min(img.shape[1], x0 + sw), min(img.shape[0], y0 + sh)
        if x1 <= x0 or y1 <= y0:
            out.update(ok=False, why="sprite box off screen")
            return out
        patch = img[y0:y1, x0:x1]
        if sprite.get("png_b64"):
            from PIL import Image

            with Image.open(io.BytesIO(base64.b64decode(sprite["png_b64"]))) as im:
                rgba = np.asarray(im.convert("RGBA"), dtype=np.int16)[
                    : y1 - y0, : x1 - x0
                ]
            opaque = rgba[..., 3] >= 128
            if not opaque.any():
                out.update(ok=False, why="sprite has no opaque pixel")
                return out
            diff = float(np.abs(patch[opaque] - rgba[..., :3][opaque]).mean())
            out["template_mean_diff"] = round(diff, 2)
            ok = diff <= CURSOR_TEMPLATE_MAX_MEAN_DIFF
        else:
            if nxt is None:
                out.update(ok=False, why="no comparison frame")
                return out
            other = _rgb(nxt)[y0:y1, x0:x1]
            frac = float(
                _changed(patch, other, self.g.notify_check.diff_threshold).mean()
            )
            out["changed_fraction"] = round(frac, 4)
            ok = frac >= CURSOR_DIFF_MIN_FRACTION
        if out.get("poll_ok") is False:
            ok = False
        out["ok"] = ok
        return out

    def check_geometry_world_ops(self, world: Any) -> None:
        """A world with its own VM-side ops has no cell edges to compare: each check cell must be located on
 screen by its locate op (``calc.locate``), visible and with a rectangle."""
        sheet, check_cells = geometry_check_cells(self.cfg)
        cells, problems = [], []
        for cell in check_cells:
            args: dict[str, Any] = {"anchor": {"cell": cell}}
            if sheet:
                args["sheet"] = sheet
            res = self.calc_read("calc.locate", args)
            pay = self.payload_of(res)
            rec = pay.get("receipt") if isinstance(pay.get("receipt"), dict) else pay
            rect = rec.get("visible_rect") or rec.get("rect") if res.ok else None
            cells.append({"cell": cell, "visible": rec.get("visible"), "rect": rect})
            if not res.ok or rec.get("visible") is not True or not rect:
                problems.append(f"{cell}: {res.error or rec.get('reason') or 'not visible'}")
        self.add("geometry_roundtrip", not problems, value={"cells": cells, "via": "calc.locate"},
                 detail="; ".join(problems) or None)

    def check_geometry(self) -> None:
        if self._scenario_task():  # slice 9: no sheet geometry; point targets are located at P3
            self.add("geometry_roundtrip", True, skipped=True,
                     detail="a scenario task has no fixed cells to check; its point targets are located at P3")
            return
        world = getattr(getattr(self.vm, "compiler", None), "world_ops", None)
        if world is not None:  # desktop.app_ops
            self.check_geometry_world_ops(world)
            return
        tol = self.g.geometry_tolerance_px
        snap = self.rt.geometry.refresh(
            "infra_gate",
            wait_s=max(0.0, min(self.remaining(), self.c.vm.timeouts.read_op_s)),
        )
        if snap is None:
            self.add(
                "geometry_roundtrip",
                False,
                threshold=tol,
                detail="no GeometryService snapshot",
            )
            return
        cells, worst, problems = [], 0, []
        sheet, check_cells = geometry_check_cells(self.cfg)
        for cell in check_cells:
            g = self.rt.geometry.rect(snap, cell)
            res = self.calc_read(
                "cell_to_screen", {"sheet": sheet, "cell": cell}
            )
            pay = self.payload_of(res)
            rect = pay.get("rect") if res.ok else None
            if g is None or rect is None or len(g) != 4 or len(rect) != 4:
                problems.append(f"{cell}: geometry {g} vs cell_to_screen {rect}")
                cells.append({"cell": cell, "geometry": g, "cell_to_screen": rect})
                continue
            d = max(abs(int(a) - int(b)) for a, b in zip(g, rect, strict=True))
            worst = max(worst, d)
            cells.append(
                {
                    "cell": cell,
                    "geometry": list(g),
                    "cell_to_screen": list(rect),
                    "max_diff_px": d,
                }
            )
            if d > tol:
                problems.append(f"{cell}: off by {d} px")
        self.add(
            "geometry_roundtrip",
            not problems,
            value={"cells": cells, "max_diff_px": worst, "view_epoch": snap.view_epoch},
            threshold=tol,
            detail="; ".join(problems) or None,
        )

    def check_ui_rect(self) -> None:
        if getattr(getattr(self.vm, "compiler", None), "world_ops", None) is not None:  # desktop.app_ops
            self.add("ui_rect_sheet_tabs", True, skipped=True,
                     detail="a world with its own VM-side ops has no ui_rect op; the sheet tabs are not checked")
            return
        res = self.calc_read("ui_rect", {"name": "sheet_tabs"})
        pay = self.payload_of(res)
        ok = bool(res.ok and pay.get("rect"))
        self.add(
            "ui_rect_sheet_tabs",
            ok,
            value=pay.get("rect"),
            detail=None if ok else (res.error or "ui_rect sheet_tabs returned no rect"),
        )

    def check_notes(self) -> None:
        n = self.app.notes
        ok = n.source == "measured_vm" or self.c.run.clock == "manual"
        self.notify["mask_rect_used"] = n.to_json()["mask_rect_used"]
        self.notify["first_visible_ms"] = n.first_visible_ms
        self.add(
            "vm_notes_notify",
            ok,
            value=n.to_json(),
            threshold=f"measured_vm.notify.{n.backend}",
            detail=None
            if ok
            else "vm_notes entry is not measured on the VM (fail closed)",
        )

    # ---- notification check : real show and close inside the mask
    def check_notify(self) -> None:
        nc = self.g.notify_check
        if not nc.enabled:
            self.add(
                "notify_check",
                True,
                detail="infra_gate.notify_check.enabled is false",
                skipped=True,
            )
            return
        out = self.notify
        notes = self.app.notes
        mask = notes.mask_rect_used
        out["mask_rect_used"] = notes.to_json()["mask_rect_used"]
        out["first_visible_ms"] = notes.first_visible_ms
        problems: list[str] = []
        try:
            self._notify_sequence(out, mask, problems)
        finally:
            self.post("notify_check", dict(out))
        ok = not problems
        self.add(
            "notify_check",
            ok,
            value=dict(out),
            threshold={"inside_mask": nc.require_inside_mask, "settle_s": nc.settle_s},
            detail="; ".join(problems) or None,
        )

    def _notify_sequence(
        self, out: dict[str, Any], mask: Rect, problems: list[str]
    ) -> None:
        nc = self.g.notify_check
        res = self.execute_read(self.app.check_argv())
        pay = self.payload_of(res)
        out["check"] = {
            "ok": bool(res.ok and pay.get("ok", res.ok)),
            "server": pay.get("server"),
            "capabilities": pay.get("capabilities"),
            "persistence": pay.get("persistence"),
            "error": pay.get("error") or res.error or res.transport_error,
        }
        if not out["check"]["ok"]:
            problems.append(f"notify.py check failed: {out['check']['error']}")
            return
        if self.app.backend == "infobar" and not self.app.primed:
            prime = self.app.prime()
            if prime is None or self.wait_record(prime) is None or not self.app.primed:
                problems.append("infobar prime did not complete")
                return
        pre1 = self.capture(self.now())
        pre2 = self.capture(pre1.t_resp if pre1 is not None else self.now())
        if pre1 is None or pre2 is None:
            problems.append("no pre-show capture")
            return
        a1, a2 = _rgb(pre1), _rgb(pre2)
        thr = nc.diff_threshold
        noise = _changed(a1, a2, thr)
        submitted = self.app.show_for_check()
        show = self.wait_record(submitted)
        out["show_ok"] = self.completed(show)
        result = (
            show.result if show is not None and isinstance(show.result, Mapping) else {}
        )
        out["notif_id"] = (
            INFOBAR_ID if self.app.backend == "infobar" else result.get("id")
        )
        if not out["show_ok"]:
            if show is None:
                self.app.close_check_when_done(submitted)  # never leave a banner up
            why = getattr(show, "error", None) if show is not None else "timed out"
            problems.append(f"show did not complete ({why})")
            return
        try:
            t_show = show.t_completed if show.t_completed is not None else self.now()
            first_ms = self.app.notes.first_visible_ms or 0.0
            until = t_show + (first_ms + nc.visible_wait_extra_ms) / 1000.0
            boxes, t_cursor = [], t_show
            while True:
                f = self.capture(t_cursor)
                if f is None:
                    break
                img = _rgb(f)
                if img.shape != a1.shape:
                    problems.append("capture size changed during the check")
                    break
                m = _changed(img, a1, thr) & _changed(img, a2, thr) & ~noise
                if getattr(getattr(self.vm, "compiler", None), "world_ops", None) is not None:
                    boxes.append(_component_bbox(m, mask))  # slice 4: only what touches the mask
                else:
                    boxes.append(_bbox(m))
                t_cursor = f.t_resp
                if f.t_req >= until:
                    break
            banner = union_xyxy(boxes)
            out["banner_bbox"] = (
                [banner[0], banner[1], banner[2] - banner[0], banner[3] - banner[1]]
                if banner
                else None
            )
            if banner is None:
                problems.append(BANNER_HINT)
            else:
                out["inside_mask"] = rect_inside(banner, mask)
                if nc.require_inside_mask and not out["inside_mask"]:
                    problems.append(
                        f"banner {out['banner_bbox']} is not inside the mask"
                    )
        finally:
            close = self.wait_record(self.app.close_for_check(out["notif_id"]))
            out["close_ok"] = self.completed(close)
        if not out["close_ok"]:
            problems.append("close did not complete")
            return
        out["settle_ok"] = self._settle(close, a1, noise, mask, thr)
        if not out["settle_ok"]:
            problems.append(
                f"mask region did not return to the pre-show capture for {nc.settle_s} s"
            )

    def _settle(
        self, close: Any, a1: np.ndarray, noise: np.ndarray, mask: Rect, thr: int
    ) -> bool:
        settle_s = self.g.notify_check.settle_s
        h, w = a1.shape[:2]
        x0, y0, x1, y1 = (
            max(0, mask[0]),
            max(0, mask[1]),
            min(w, mask[2]),
            min(h, mask[3]),
        )
        ref = a1[y0:y1, x0:x1]
        quiet = ~noise[y0:y1, x0:x1].copy()
        quiet[: max(0, TOP_BAR_ROWS - y0), :] = False  # the top bar clock is not the banner
        t_cursor = close.t_completed if close.t_completed is not None else self.now()
        clean_since: Optional[float] = None
        while self.remaining() > 0:
            f = self.capture(t_cursor)
            if f is None:
                return False
            region = _rgb(f)[y0:y1, x0:x1]
            same = not (_changed(region, ref, thr) & quiet).any()
            if same:
                clean_since = f.t_req if clean_since is None else clean_since
                if f.t_req - clean_since >= settle_s:
                    return True
            else:
                clean_since = None
            t_cursor = f.t_resp
        return False

    def check_probe(
        self, name: str, probe: Optional[ProbeFn], threshold_ms: float
    ) -> None:
        if probe is None:
            self.add(
                name,
                True,
                threshold=threshold_ms,
                skipped=True,
                detail="probe not supplied to this gate run (measured by its owner, or a no-paid-call run)",
            )
            return
        r = probe()
        ms = float(getattr(r, "ms", r))
        ok = ms <= threshold_ms
        self.add(
            name,
            ok,
            value=ms,
            threshold=threshold_ms,
            detail=None if ok else f"{name} {ms:.0f} ms above {threshold_ms:.0f} ms",
        )


# =============================================================================================
# RTT gate (P6)
# =============================================================================================


@runtime_checkable
class RttSession(Protocol):
    """ADAPTER G27 on ``CalcGeminiAdapter``: the sync ping wrapper and the gate's reconnect.

 ``ping_rtt_ms(timeout_s)`` returns the ping-to-pong time in ms (1000.0 on timeout);
 ``reconnect_for_gate()`` closes the session and connects a new one with the same setup and the
 setup echo, returning the ``SetupResult`` (``accepted``) or raising.
 """

    def ping_rtt_ms(self, timeout_s: float = 1.0) -> float: ...
    def reconnect_for_gate(self) -> Any: ...


@dataclass
class RttReport:
    """``infra_gate.json rtt`` (C-26, C-27): ``ms`` and ``median_ms`` of the accepted attempt, or of the
 last one; ``attempts`` counts connection attempts (at most ``max_reconnects + 1``)."""

    ms: list[float]
    median_ms: float
    attempts: int
    accepted: bool
    threshold_ms: float
    per_attempt: list[dict[str, Any]]
    budget_refused: bool = False

    def to_json(self) -> dict[str, Any]:
        out = {
            "ms": self.ms,
            "median_ms": self.median_ms,
            "attempts": self.attempts,
            "accepted": self.accepted,
            "threshold_ms": self.threshold_ms,
            "per_attempt": self.per_attempt,
        }
        if self.budget_refused:
            out["budget_refused"] = True
        return out


class RttGate:
    """In-session RTT gate (harness C-27; METRICS Section 12 ``rtt_fail``; VALIDATION V4.9).

 Never aborts on RTT alone: after ``max_reconnects`` reconnects the episode runs on the last session
 with ``accepted = false`` and ``rtt_fail`` added to ``validity``. A reconnect is pre-authorised as
 ``kind = "reconnect"`` (projected 0.0 USD: the config has no price for a setup message, so none is
 invented; the check still refuses once the ledger is at its cap). A reconnect that fails to open a
 session is fatal: ``CalcPreloopError("P6")``. RTT values are recorded, never subtracted anywhere.
 """

    def __init__(
        self,
        cfg: CalcConfig,
        *,
        sink: Optional[EventSink] = None,
        now: Optional[Clock] = None,
        sleep: Callable[[float], None] = time.sleep,
        budget: Optional[BudgetGate] = None,
        validity: Optional[Validity] = None,
    ) -> None:
        self._r = cfg.calc.infra_gate.rtt
        self._sink = sink
        self._now: Clock = now or time.monotonic
        self._sleep = sleep
        self._budget = budget
        self._validity = validity

    def _post(self, kind: str, payload: dict[str, Any]) -> None:
        if self._sink is not None:
            self._sink.post(self._now(), kind, payload, source="apparatus")

    def _pings(self, session: RttSession) -> list[float]:
        r = self._r
        out = []
        for i in range(r.pings):
            if i:
                self._sleep(r.spacing_ms / 1000.0)
            try:
                ms = float(session.ping_rtt_ms(timeout_s=r.ping_timeout_ms / 1000.0))
            except Exception as e:  # a lost pong counts as a timeout (C-27)
                logger.warning(
                    f"RTT ping failed ({type(e).__name__}: {e}); counted as a timeout"
                )
                ms = r.ping_timeout_ms
            out.append(min(ms, r.ping_timeout_ms))
        return out

    def run(self, session: RttSession) -> RttReport:
        r = self._r
        per_attempt: list[dict[str, Any]] = []
        attempt = 1
        budget_refused = False
        while True:
            ms = self._pings(session)
            median = float(statistics.median(ms))
            accepted = median <= r.threshold_ms
            reconnecting = (not accepted) and attempt <= r.max_reconnects
            if (
                reconnecting
                and self._budget is not None
                and not self._budget.preauthorise("reconnect", 0.0)
            ):
                reconnecting, budget_refused = False, True
            per_attempt.append({"attempt": attempt, "ms": ms, "median_ms": median})
            self._post(
                "rtt_gate",
                {
                    "attempt": attempt,
                    "ms": ms,
                    "median_ms": median,
                    "threshold_ms": r.threshold_ms,
                    "accepted": accepted,
                    "reconnecting": reconnecting,
                    "t_mono": self._now(),
                },
            )
            if not reconnecting:
                break
            attempt += 1
            self._post(
                "session.reconnect",
                {"phase": "start", "reason": "rtt_gate", "attempt": attempt},
            )
            try:
                res = session.reconnect_for_gate()
            except Exception as e:
                self._post(
                    "session.reconnect",
                    {
                        "phase": "failed",
                        "reason": "rtt_gate",
                        "attempt": attempt,
                        "error": f"{type(e).__name__}: {e}",
                    },
                )
                raise CalcPreloopError(
                    "P6",
                    "infra_gate_failed",
                    detail=f"RTT gate reconnect {attempt} failed: {e}",
                ) from e
            if getattr(res, "accepted", True) is False:
                self._post(
                    "session.reconnect",
                    {
                        "phase": "failed",
                        "reason": "rtt_gate",
                        "attempt": attempt,
                        "error": getattr(res, "close_reason", "setup rejected"),
                    },
                )
                raise CalcPreloopError(
                    "P6",
                    "infra_gate_failed",
                    detail=f"RTT gate reconnect {attempt} was not accepted",
                )
            self._post(
                "session.reconnect",
                {"phase": "ok", "reason": "rtt_gate", "attempt": attempt},
            )
        last = per_attempt[-1]
        report = RttReport(
            ms=last["ms"],
            median_ms=last["median_ms"],
            attempts=attempt,
            accepted=accepted,
            threshold_ms=r.threshold_ms,
            per_attempt=per_attempt,
            budget_refused=budget_refused,
        )
        if not accepted and self._validity is not None:
            self._validity.add(
                "rtt_fail",
                f"median {last['median_ms']:.0f} ms after {attempt} attempt(s)",
            )
        return report


# =============================================================================================
# BudgetGate (P1 pre-authorisation; per-episode cap in the loop)
# =============================================================================================

BUDGET_RECORD_KINDS: tuple[str, ...] = ("gemini", "luna", "tts")
BUDGET_PREAUTH_KINDS: tuple[str, ...] = ("episode", "reconnect")


def _usage_dict(usage: Any) -> dict[str, Any]:
    if usage is None:
        return {}
    if isinstance(usage, Mapping):
        return dict(usage)
    dump = getattr(usage, "model_dump", None)
    if callable(dump):
        return dump()
    return dict(vars(usage))


class BudgetGate:
    """Spend gate (harness C-27, port of egoqa; satisfies ``interfaces.BudgetGate``).

 Ledger: one JSON line per event in ``budget.ledger_path``, read and appended under an exclusive
 ``fcntl.flock`` so every process sharing the path sees one ledger. Lines are ``preauth`` (P1, and
 each RTT reconnect) and ``settle`` (post-loop, the episode's measured spend). ``ledger_spent`` is the
 sum of every settled episode plus the projection of every granted episode pre-authorisation not yet
 settled (a running or crashed episode is never counted as zero). An episode is refused when
 ``ledger_spent + projected > budget.ledger_cap_usd``.

 Prices come only from ``prices.*``. On the wall clock (a billed live stack) ``check_billed_run`` must
 pass before the episode is pre-authorised: the pilot and scored cohorts refuse while the Luna or
 ElevenLabs price is null. A usage whose price is null is booked as unpriced (``usd=None``) and
 counted, never charged at an invented price. ``run.clock = manual`` is the all-fake stack (C-24), so
 the price check does not apply there.

 In the loop only arithmetic runs: ``record`` and ``allows`` never touch the file (component table:
 "loop (arithmetic only)"). Reaching ``budget.cap_usd_per_episode`` sets ``halted`` once and posts
 ``budget_halt``; the runtime ends the episode with ``INFRASTRUCTURE_ERROR``, ``end_reason =
 budget_halt`` and ``degraded_reasons += ["budget"]``.

 Args:
 cfg: the loaded ``CalcConfig``.
 episode_id: unique id of this episode (the simulation id) for the ledger lines.
 ledger_path: overrides ``budget.ledger_path`` (resolved with ``cfg.resolve_path``).
 sink: the harness inbox for ``budget_preauth`` and ``budget_halt``.
 now: the episode clock for event stamps.
 """

    def __init__(
        self,
        cfg: CalcConfig,
        *,
        episode_id: str,
        ledger_path: Optional[Union[str, Path]] = None,
        sink: Optional[EventSink] = None,
        now: Optional[Clock] = None,
    ) -> None:
        self._cfg = cfg
        c = cfg.calc
        self._b = c.budget
        self._p = c.prices
        self.label: str = cfg.call.label
        self.world: str = cfg.call.name
        self.cohort: str = c.run.cohort
        self.episode_id = str(episode_id)
        self.ledger_path: Path = (
            Path(ledger_path)
            if ledger_path is not None
            else cfg.resolve_path(self._b.ledger_path)
        )
        self._sink = sink
        self._now: Clock = now or time.monotonic
        self._lock = threading.Lock()
        self._spent = 0.0
        self._by_kind: dict[str, float] = {k: 0.0 for k in BUDGET_RECORD_KINDS}
        self._unpriced: dict[str, int] = {k: 0 for k in BUDGET_RECORD_KINDS}
        self._n_records = 0
        self._halted = False
        self._halt_info: Optional[dict[str, Any]] = None
        self._tts_bound_charged = False
        self._projected: Optional[float] = None
        self._settled = False
        self.refusal_reason: Optional[str] = None

    # ---------------------------------------------------------------- projections and price rules
    def episode_projection_usd(self) -> float:
        """``projection_usd[settings label] * run.horizon_s / projection_ref_s + user_side_bound_usd`` (C-27).

 With ``budget.reservation_capped`` the reservation is at most ``cap_usd_per_episode``: measured spend
 reaching the cap halts the call, so it cannot spend more (beyond the one billing record that crosses
 the cap)."""
        per_label = self._b.projection_for(self.label)
        projected = (
            per_label * self._cfg.calc.run.horizon_s / self._b.projection_ref_s
            + self._b.user_side_bound_usd
        )
        if self._b.reservation_capped and self._b.cap_usd_per_episode is not None:
            projected = min(projected, self._b.cap_usd_per_episode)
        return projected

    def price_refusal(self) -> Optional[str]:
        """Why a billed run must not start, or None (``config.check_billed_run`` on the wall clock)."""
        if self._cfg.calc.run.clock == "manual":
            return None
        try:
            check_billed_run(self._cfg)
        except CalcConfigError as e:
            return str(e)
        return None

    # ---------------------------------------------------------------- ledger (file I/O; never in the loop)
    def _locked(self, fn: Callable[[list[dict[str, Any]], Any], Any]) -> Any:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ledger_path, "a+", encoding="utf-8") as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                f.seek(0)
                entries = []
                for n, line in enumerate(f.read().splitlines(), start=1):
                    if not line.strip():
                        continue
                    try:
                        entries.append(json.loads(line))
                    except ValueError as e:
                        raise RuntimeError(
                            f"budget ledger {self.ledger_path} line {n} is corrupt: {e}"
                        ) from e
                return fn(entries, f)
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _append(f: Any, entry: dict[str, Any]) -> None:
        f.seek(0, os.SEEK_END)
        f.write(json.dumps(entry, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())

    @staticmethod
    def _spent_of(entries: list[dict[str, Any]]) -> float:
        settled: dict[str, float] = {}
        reserved: dict[str, float] = {}
        for e in entries:
            if e.get("type") == "settle":
                settled[e["episode_id"]] = float(e["spent_usd"])
            elif (
                e.get("type") == "preauth"
                and e.get("kind") == "episode"
                and e.get("granted")
            ):
                reserved[e["episode_id"]] = float(e["projected_usd"])
        return sum(settled.values()) + sum(
            v for k, v in reserved.items() if k not in settled
        )

    @staticmethod
    def _runs_of(entries: list[dict[str, Any]]) -> int:
        # a run is an episode whose pre-authorisation was granted (count runs as well as USD)
        return len({e["episode_id"] for e in entries
                    if e.get("type") == "preauth" and e.get("kind") == "episode" and e.get("granted")})

    def ledger_runs(self) -> int:
        """Billed runs so far across every world sharing the ledger."""
        return self._locked(lambda entries, f: self._runs_of(entries))

    def ledger_spent_usd(self) -> float:
        """Settled spend plus open episode reservations across every process sharing the ledger."""
        return self._locked(lambda entries, f: self._spent_of(entries))

    def preauthorise(self, kind: str, projected_usd: float) -> bool:
        """Pre-authorise ``kind`` (``episode`` at P1, ``reconnect`` per RTT-gate reconnect).

 Returns False and sets ``refusal_reason`` when a needed price is null (episode, wall clock) or
 when ``ledger_spent + projected > budget.ledger_cap_usd``. The decision is appended to the
 ledger in the same locked section, so two processes cannot both take the last headroom.
 """
        if kind not in BUDGET_PREAUTH_KINDS:
            raise ValueError(
                f"unknown pre-authorisation kind {kind!r}; expected {BUDGET_PREAUTH_KINDS}"
            )
        projected = float(projected_usd)
        if projected < 0 or math.isnan(projected):
            raise ValueError(
                f"projected_usd must be a non-negative number, got {projected_usd!r}"
            )
        price_problem = self.price_refusal() if kind == "episode" else None
        cap = self._b.ledger_cap_usd

        def decide(
            entries: list[dict[str, Any]], f: Any
        ) -> tuple[bool, float, Optional[str]]:
            spent = self._spent_of(entries)
            runs = self._runs_of(entries)
            run_cap = getattr(self._b, "ledger_cap_runs", None)  # run cap
            if price_problem is not None:
                granted, why = False, price_problem
            elif kind == "episode" and run_cap is not None and runs + 1 > run_cap:
                granted, why = False, f"ledger runs {runs} + 1 exceeds budget.ledger_cap_runs {run_cap}"
            elif spent + projected > cap:
                granted, why = (
                    False,
                    (
                        f"ledger {spent:.4f} + projected {projected:.4f} USD exceeds "
                        f"budget.ledger_cap_usd {cap:.2f}"
                    ),
                )
            else:
                granted, why = True, None
            self._append(
                f,
                {
                    "type": "preauth",
                    "episode_id": self.episode_id,
                    "kind": kind,
                    "projected_usd": projected,
                    "granted": granted,
                    "reason": why,
                    "ledger_spent_usd": spent,
                    "ledger_cap_usd": cap,
                    "ledger_runs": runs,
                    "ledger_cap_runs": run_cap,
                    "world": self.world,
                    "settings_label": self.label,
                    "cohort": self.cohort,
                    "t_wall": time.time(),
                    "pid": os.getpid(),
                },
            )
            return granted, spent, why

        try:
            granted, spent, why = self._locked(decide)
        except (OSError, RuntimeError, KeyError, TypeError, ValueError) as e:
            # an unreadable or corrupt ledger refuses (fail closed); nothing is appended
            granted, spent, why = False, None, f"budget ledger unusable: {e}"
        if kind == "episode":
            self._projected = projected
        self.refusal_reason = why
        if self._sink is not None:
            self._sink.post(
                self._now(),
                "budget_preauth",
                {
                    "kind": kind,
                    "projected_usd": projected,
                    "granted": granted,
                    "ledger_spent_usd": spent,
                    "ledger_cap_usd": cap,
                    "reason": why,
                },
                source="apparatus",
            )
        if not granted:
            logger.warning(f"budget pre-authorisation {kind} refused: {why}")
        return granted

    def require_episode_preauthorisation(self) -> float:
        """P1: pre-authorise the episode projection or raise ``CalcPreloopError("P1", "budget_refused")``.

 Returns the projected USD.
 """
        projected = self.episode_projection_usd()
        if not self.preauthorise("episode", projected):
            raise CalcPreloopError("P1", "budget_refused", detail=self.refusal_reason)
        return projected

    def sweep_orphans(
        self,
        *,
        now: Optional[float] = None,
        pid_alive: Optional[Callable[[int], bool]] = None,
    ) -> list[dict[str, Any]]:
        """Settle granted ``episode`` preauths that will never settle (F9). Returns the lines appended.

 A preauth is an orphan when no settle line names its episode, it is not this episode's, it was
 written before ``now`` (this episode's start), and the process that wrote it is gone (its pid is
 not alive on this host). Its reservation counted against the ledger cap forever (the phantom
 1.90 USD of ``06ff1c50``). The settle line books 0.00 USD, marked ``swept`` and
 ``spent_unknown``: the spend of a process that died before settling is not known here.
 """
        t_now = time.time() if now is None else float(now)
        alive = pid_alive or _pid_alive

        def sweep(entries: list[dict[str, Any]], f: Any) -> list[dict[str, Any]]:
            settled = {e.get("episode_id") for e in entries if e.get("type") == "settle"}
            out = []
            seen: set[str] = set()
            for e in entries:
                eid = e.get("episode_id")
                if (
                    e.get("type") != "preauth"
                    or e.get("kind") != "episode"
                    or not e.get("granted")
                    or eid in settled
                    or eid in seen
                    or eid == self.episode_id
                    or float(e.get("t_wall") or 0.0) >= t_now
                ):
                    continue
                pid = e.get("pid")
                if isinstance(pid, int) and alive(pid):
                    continue  # its process (this one included) may still settle it
                seen.add(eid)
                line = {
                    "type": "settle",
                    "episode_id": eid,
                    "spent_usd": 0.0,
                    "projected_usd": e.get("projected_usd"),
                    "swept": True,
                    "spent_unknown": True,
                    "swept_by": self.episode_id,
                    "t_wall": t_now,
                    "pid": os.getpid(),
                }
                self._append(f, line)
                out.append(line)
            return out

        swept = self._locked(sweep)
        for line in swept:
            logger.warning(
                f"budget: swept orphan preauth {line['episode_id']} (process gone, never settled)"
            )
        return swept

    def settle(self) -> dict[str, Any]:
        """Post-loop (or abort): append the measured spend; idempotent. Returns the settle entry."""
        entry = {
            "type": "settle",
            "episode_id": self.episode_id,
            **self.summary(),
            "t_wall": time.time(),
            "pid": os.getpid(),
        }
        with self._lock:
            if self._settled:
                return entry
            self._settled = True
        self._locked(lambda entries, f: self._append(f, entry))
        return entry

    # ---------------------------------------------------------------- prices (only from calc_pilot.yaml)
    def price_gemini(self, usage: Any) -> tuple[Optional[float], dict[str, Any]]:
        """USD of one Gemini ``usage`` message at ``prices.gemini_live`` and its breakdown.

 Input tokens by modality (``prompt_tokens_details``, else the extended per-modality fields):
 TEXT at ``text_in``, AUDIO at ``audio_in``, IMAGE and VIDEO at ``image_video_in``; tool-use prompt
 tokens at ``text_in``; prompt tokens not attributed to a modality at the highest input price.
 Output: AUDIO at ``audio_out``; other output modalities and thinking tokens have no separate
 price in the config and are charged at ``audio_out`` as the upper bound (labelled ``bound``).
 Cached tokens get no discount. Returns ``(None, breakdown)`` when a needed price is null.
 """
        g = self._p.gemini_live
        u = _usage_dict(usage)
        price_in = {
            "TEXT": g.text_in_per_mtok,
            "AUDIO": g.audio_in_per_mtok,
            "IMAGE": g.image_video_in_per_mtok,
            "VIDEO": g.image_video_in_per_mtok,
        }
        tokens_in: dict[str, int] = {}
        details = u.get("prompt_tokens_details")
        if details:
            for d in details:
                mod = str(d.get("modality", "")).upper()
                tokens_in[mod] = tokens_in.get(mod, 0) + int(d.get("token_count") or 0)
        else:
            for mod, key in (
                ("TEXT", "text_tokens"),
                ("AUDIO", "audio_tokens"),
                ("IMAGE", "image_tokens"),
                ("VIDEO", "video_tokens"),
            ):
                if u.get(key):
                    tokens_in[mod] = int(u[key])
        prompt_total = int(u.get("prompt_token_count") or 0)
        attributed = sum(tokens_in.values())
        unattributed = max(0, prompt_total - attributed)
        breakdown: dict[str, Any] = {
            "in": dict(tokens_in),
            "unattributed_in": unattributed,
        }
        usd = 0.0
        missing = []
        for mod, n in tokens_in.items():
            p = price_in.get(mod)
            if p is None:
                missing.append(f"input {mod}")
                continue
            usd += n * p / 1e6
        if unattributed:
            known = [p for p in price_in.values() if p is not None]
            if len(known) < len(price_in):
                missing.append("input upper bound")
            else:
                usd += unattributed * max(known) / 1e6
        tool_prompt = int(u.get("tool_use_prompt_token_count") or 0)
        if tool_prompt:
            if g.text_in_per_mtok is None:
                missing.append("tool-use prompt")
            else:
                usd += tool_prompt * g.text_in_per_mtok / 1e6
            breakdown["tool_use_in"] = tool_prompt
        out_details = u.get("response_tokens_details")
        tokens_out: dict[str, int] = {}
        if out_details:
            for d in out_details:
                mod = str(d.get("modality", "")).upper()
                tokens_out[mod] = tokens_out.get(mod, 0) + int(
                    d.get("token_count") or 0
                )
        elif u.get("response_token_count"):
            tokens_out["AUDIO"] = int(u["response_token_count"])
        thoughts = int(u.get("thoughts_token_count") or 0)
        breakdown["out"] = dict(tokens_out)
        if thoughts:
            breakdown["thoughts_out_bound"] = thoughts
        bound_out = sum(n for mod, n in tokens_out.items() if mod != "AUDIO") + thoughts
        if bound_out:
            breakdown["bound_out"] = bound_out
        n_out = sum(tokens_out.values()) + thoughts
        if n_out:
            if g.audio_out_per_mtok is None:
                missing.append("output")
            else:
                usd += n_out * g.audio_out_per_mtok / 1e6
        if missing:
            breakdown["missing_prices"] = missing
            return None, breakdown
        return usd, breakdown

    def price_luna(self, usage: Any) -> Optional[float]:
        """USD of one Luna call: per-token prices when both are set, else ``per_call_bound_usd``, else None."""
        lp = self._p.luna
        u = _usage_dict(usage)
        if lp.in_per_mtok is not None and lp.out_per_mtok is not None:
            return (
                int(u.get("prompt_tokens") or 0) * lp.in_per_mtok
                + int(u.get("completion_tokens") or 0) * lp.out_per_mtok
            ) / 1e6
        return lp.per_call_bound_usd

    def price_tts(self, characters: Union[int, Mapping[str, Any]]) -> Optional[float]:
        """USD of one TTS render: ``per_kchar_usd`` per character; else the whole
 ``per_episode_bound_usd`` on the episode's first render (0 after); else None (unpriced)."""
        n = (
            int(characters["characters"])
            if isinstance(characters, Mapping)
            else int(characters)
        )
        tp = self._p.tts
        if tp.per_kchar_usd is not None:
            return n * tp.per_kchar_usd / 1000.0
        if tp.per_episode_bound_usd is not None:
            with self._lock:
                first = not self._tts_bound_charged
                self._tts_bound_charged = True
            return tp.per_episode_bound_usd if first else 0.0
        return None

    def price(self, kind: str, usage: Any) -> Optional[float]:
        if kind == "gemini":
            return self.price_gemini(usage)[0]
        if kind == "luna":
            return self.price_luna(usage)
        if kind == "tts":
            return self.price_tts(usage)
        raise ValueError(f"unknown spend kind {kind!r}; expected {BUDGET_RECORD_KINDS}")

    # ---------------------------------------------------------------- the episode cap (loop: arithmetic)
    def record(
        self, kind: str, usage: Optional[Mapping[str, Any]], usd: Optional[float]
    ) -> None:
        """Book measured spend. ``usd=None`` books an unpriced usage (counted, never charged).

 Reaching ``budget.cap_usd_per_episode`` halts the episode (once).
 """
        if kind not in BUDGET_RECORD_KINDS:
            raise ValueError(
                f"unknown spend kind {kind!r}; expected {BUDGET_RECORD_KINDS}"
            )
        if usd is not None and (usd < 0 or math.isnan(usd)):
            raise ValueError(f"usd must be a non-negative number, got {usd!r}")
        halt_payload = None
        with self._lock:
            self._n_records += 1
            if usd is None:
                self._unpriced[kind] += 1
            else:
                self._spent += usd
                self._by_kind[kind] += usd
            cap = self._b.cap_usd_per_episode  # None: no per-call money cap, never halts on spend
            if cap is not None and not self._halted and self._spent >= cap:
                self._halted = True
                self._halt_info = {
                    "spent_usd": self._spent,
                    "cap_usd": self._b.cap_usd_per_episode,
                    "kind": kind,
                    "t_mono": self._now(),
                }
                halt_payload = dict(self._halt_info)
        if halt_payload is not None:
            logger.error(
                f"budget halt: {halt_payload['spent_usd']:.4f} USD reached the per-episode cap"
            )
            if self._sink is not None:
                self._sink.post(
                    halt_payload["t_mono"],
                    "budget_halt",
                    halt_payload,
                    source="apparatus",
                )

    def record_usage(self, kind: str, usage: Any) -> Optional[float]:
        """Price ``usage`` from the config and ``record`` it; returns the USD booked (None if unpriced)."""
        usd = self.price(kind, usage)
        self.record(
            kind,
            _usage_dict(usage) if not isinstance(usage, int) else {"characters": usage},
            usd,
        )
        return usd

    def allows(self, usd: float) -> bool:
        """Before every Luna or TTS call: not halted and ``spent + usd`` stays below the cap."""
        with self._lock:
            cap = self._b.cap_usd_per_episode
            return (not self._halted) and (cap is None or self._spent + float(usd) < cap)

    @property
    def spent_usd(self) -> float:
        with self._lock:
            return self._spent

    @property
    def cap_usd(self) -> Optional[float]:
        return self._b.cap_usd_per_episode

    @property
    def halted(self) -> bool:
        with self._lock:
            return self._halted

    @property
    def halt_info(self) -> Optional[dict[str, Any]]:
        with self._lock:
            return dict(self._halt_info) if self._halt_info else None

    @property
    def projected_usd(self) -> Optional[float]:
        return self._projected

    def summary(self) -> dict[str, Any]:
        """Row ``budget`` and settle fields: spent, projected, per kind, unpriced counts, halt."""
        with self._lock:
            return {
                "spent_usd": self._spent,
                "projected_usd": self._projected,
                "by_kind": dict(self._by_kind),
                "unpriced": dict(self._unpriced),
                "n_records": self._n_records,
                "halted": self._halted,
                "cap_usd": self._b.cap_usd_per_episode,
            }


def _pid_alive(pid: int) -> bool:
    """True when a process with ``pid`` exists on this host (signal 0)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


# =============================================================================================
# Validity (P1)
# =============================================================================================

# C-26 degraded_reasons vocabulary, in its order
VALIDITY_REASONS: tuple[str, ...] = (
    "audio_debt", "loop_lag", "capture_gap", "lane_exec_slow", "vm_heal", "perception_latency",
    "session_gap", "user_latency", "user_leak", "harness_request", "deixis", "budget", "wall_timeout",
    "rtt_fail",
    "user_down",  # ComputerUseWorld: the screen user's model or TTS kept failing and the call was ended
    "desktop_audio",  # the desktop sound was on but its stream failed or was never opened
)  # fmt: skip
# computed offline by metrics, never by the harness (C-26)
_NOT_HARNESS = frozenset({"user_latency"})


@dataclass
class ValidityReport:
    degraded: bool
    degraded_reasons: list[str]
    values: dict[str, Any]
    thresholds: dict[str, Any]
    details: dict[str, list[str]] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


class Validity:
    """Maps ``calc.validity`` thresholds to ``degraded_reasons`` (harness C-27, P1; C-26 vocabulary).

 Measured here: ``audio_debt`` (any tick above ``max_audio_debt_ms``, or a pacing re-anchor, C-4),
 ``loop_lag`` (tick p95 above ``max_loop_lag_p95_ms``), ``capture_gap`` (capturer max gap above
 ``max_capture_gap_s`` or total above ``max_total_capture_gap_s``), ``lane_exec_slow`` (lane exec p95
 above ``max_lane_exec_p95_ms``), ``vm_heal`` (any ``vm_healed`` with ``flag_vm_heal``). Every other
 vocabulary reason is added by its owner through ``add`` (``budget``, ``rtt_fail``, ``wall_timeout``,
 ``harness_request``, ``deixis``, ``session_gap``, ``perception_latency``, ``user_leak``);
 ``user_latency`` is refused (metrics computes it offline). The observe calls are arithmetic
 only and safe on the loop thread.
 """

    def __init__(self, cfg: Union[CalcConfig, ValidityCfg]) -> None:
        self._v = cfg.calc.validity if hasattr(cfg, "calc") else cfg
        self._lock = threading.Lock()
        self._debt: list[float] = []
        self._lag: list[float] = []
        self._exec: list[float] = []
        self._reanchors = 0
        self._healed = 0
        self._capture: Optional[dict[str, float]] = None
        self._added: dict[str, list[str]] = {}

    def observe_tick(
        self,
        *,
        audio_debt_ms: Optional[float],
        loop_lag_ms: Optional[float],
        reanchored: bool = False,
    ) -> None:
        with self._lock:
            if audio_debt_ms is not None:
                self._debt.append(float(audio_debt_ms))
            if loop_lag_ms is not None:
                self._lag.append(float(loop_lag_ms))
            if reanchored:
                self._reanchors += 1

    def observe_lane_exec(self, exec_ms: Optional[float]) -> None:
        if exec_ms is not None:
            with self._lock:
                self._exec.append(float(exec_ms))

    def observe_action(self, rec: Any) -> None:
        """A final lane record (actions.jsonl): its ``exec_ms`` and its ``healed`` block."""
        self.observe_lane_exec(getattr(rec, "exec_ms", None))
        if getattr(rec, "healed", None):
            self.observe_vm_healed()

    def observe_vm_healed(self, n: int = 1) -> None:
        with self._lock:
            self._healed += int(n)

    def observe_capture(self, stats: CaptureStats) -> None:
        with self._lock:
            self._capture = {
                "max_gap_s": float(stats.max_gap_s),
                "total_gap_s": float(stats.total_gap_s),
                "n_captures": int(stats.n_captures),
            }

    def add(self, reason: str, detail: Optional[str] = None) -> None:
        """Add a reason decided by its owner (budget halt, RTT, wall timeout, ...)."""
        if reason not in VALIDITY_REASONS:
            raise ValueError(
                f"unknown degraded reason {reason!r}; vocabulary {VALIDITY_REASONS}"
            )
        if reason in _NOT_HARNESS:
            raise ValueError(
                f"{reason} is computed offline by metrics, never by the harness "
            )
        with self._lock:
            self._added.setdefault(reason, [])
            if detail:
                self._added[reason].append(detail)

    def evaluate(self) -> ValidityReport:
        v = self._v
        with self._lock:
            debt, lag, ex = list(self._debt), list(self._lag), list(self._exec)
            reanchors, healed, cap = self._reanchors, self._healed, self._capture
            added = {k: list(d) for k, d in self._added.items()}
        reasons: dict[str, list[str]] = {}
        max_debt = max(debt) if debt else None
        if (max_debt is not None and max_debt > v.max_audio_debt_ms) or reanchors:
            reasons["audio_debt"] = [f"max {max_debt} ms, {reanchors} re-anchor(s)"]
        lag95 = percentile_nearest_rank(lag, 0.95)
        if lag95 is not None and lag95 > v.max_loop_lag_p95_ms:
            reasons["loop_lag"] = [f"p95 {lag95} ms"]
        if cap is not None and (
            cap["max_gap_s"] > v.max_capture_gap_s
            or cap["total_gap_s"] > v.max_total_capture_gap_s
        ):
            reasons["capture_gap"] = [
                f"max {cap['max_gap_s']} s, total {cap['total_gap_s']} s"
            ]
        ex95 = percentile_nearest_rank(ex, 0.95)
        if ex95 is not None and ex95 > v.max_lane_exec_p95_ms:
            reasons["lane_exec_slow"] = [f"p95 {ex95} ms"]
        if healed and v.flag_vm_heal:
            reasons["vm_heal"] = [f"{healed} vm_healed event(s)"]
        for k, d in added.items():
            reasons.setdefault(k, []).extend(d)
        ordered = [r for r in VALIDITY_REASONS if r in reasons]
        values = {
            "max_audio_debt_ms": max_debt,
            "reanchors": reanchors,
            "loop_lag_p95_ms": lag95,
            "n_ticks": len(lag),
            "capture": cap,
            "lane_exec_p95_ms": ex95,
            "n_lane_exec": len(ex),
            "vm_healed": healed,
        }
        thresholds = {
            "max_audio_debt_ms": v.max_audio_debt_ms,
            "max_loop_lag_p95_ms": v.max_loop_lag_p95_ms,
            "max_capture_gap_s": v.max_capture_gap_s,
            "max_total_capture_gap_s": v.max_total_capture_gap_s,
            "max_lane_exec_p95_ms": v.max_lane_exec_p95_ms,
            "flag_vm_heal": v.flag_vm_heal,
        }
        return ValidityReport(
            degraded=bool(ordered),
            degraded_reasons=ordered,
            values=values,
            thresholds=thresholds,
            details={k: reasons[k] for k in ordered},
        )
