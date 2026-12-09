# ScreenCapturer, FrameRing, KeyframeLog, ScreenFrame and the constant user mask (harness C-12, C-14)
"""Screen pipeline (harness C-12, C-14; ADAPTER Section 13; Section 2.4 T4).

One ``ScreenCapturer`` thread (T4) is the only ``/screenshot`` caller (OSWorld's server writes every
screenshot to one fixed path, R1 Section 3.2; the InfraGate also goes through ``capture_now`` and
``stats``, RV2 #14). Single flight at ``screen.capture_fps``: request n+1 starts at
``max(t_resp_n, next grid point)`` on the episode clock. Per capture, on T4 only:

1. ``/screenshot`` (PNG), decode, ``rgb_sha256`` over the raw RGB bytes;
2. native JPEG at ``screen.native_jpeg_q`` (4:4:4, so perception crops keep chroma on text);
3. 480x270 gray thumbnail (``screen.thumb_wh``), the E2 input of the agent frame sender;
4. the agent JPEG at the call's frame policy (long side and quality; None without the video setting);
5. the user JPEG: the constant notification mask painted over the native RGB, then 1024 px long side
 Lanczos, JPEG q70 4:2:0, ``optimize=False``; and the masked 256x144 gray user thumbnail
 (USER_SIM 6.2). Unmasked pixels therefore never leave T4 on the user side;
6. ``/cursor_position`` (``screen.cursor_poll``);
7. ``FrameRing.put`` (asserted to run on T4), post-action keyframes, the ``capture`` inbox event.

The mask (C-14; USER_SIM 6.3) is ``mask_rect_used = union(mask_rect, pad(residual_rect,
pad_px))`` from ``vm_notes.json measured_vm.notify.<backend>`` (``measured_local`` only with
``run.clock = manual``, where the fakes draw the banner there), painted with ONE RGB: the mean of the
mask region of the first capture (the pre-episode frame), on every user frame from t = 0, in every
setting and seed. A missing measured entry fails closed (``CalcPreloopError`` at P3,
``infra_gate_failed``).

``frames/index.jsonl`` rows (C-26) are written when a frame leaves the ring (or at ``stop``), so the
``keyframe`` flag is final; the ``capture`` events in ``events.jsonl`` cover a hard kill.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Optional

import numpy as np
from loguru import logger
from PIL import Image

from tau2.domains.calc.errors import CalcConfigError, CalcPreloopError
from tau2.domains.calc.vm.reader import ThreadRuleViolation

if TYPE_CHECKING:
    from tau2.domains.calc.config import (
        CalcConfig,
        KeyframesCfg,
        ScreenCfg,
        UserFeedCfg,
    )
    from tau2.domains.calc.geometry import GeometryService
    from tau2.domains.calc.interfaces import (
        ArtifactWriter,
        EpisodeClock,
        EventSink,
        VMClient,
    )

__all__ = [
    "ScreenFrame",
    "CaptureStats",
    "FrameRing",
    "KeyframeLog",
    "ScreenCapturer",
    "UserMask",
    "AgentJpegPolicy",
    "load_user_mask",
    "mask_from_notes",
    "union_rect",
    "pad_rect",
    "rects_intersect",
    "frames_differ",
    "USER_THUMB_WH",
    "FRAMES_INDEX_RELPATH",
]

Rect = tuple[int, int, int, int]  # x, y, w, h in screen px

USER_THUMB_WH: tuple[int, int] = (256, 144)  # USER_SIM 6.2: masked 256x144 gray
FRAMES_INDEX_RELPATH = "frames/index.jsonl"
# E2 rule (ADAPTER 6 FramePolicy defaults; USER_SIM 6.2)
E2_MEAN_GRAY = 0.5
E2_BLOCK = 16
E2_BLOCK_MAX = 40


# ============================================================================================
# Frames
# ============================================================================================


@dataclass(frozen=True, eq=False)
class ScreenFrame:
    """One capture (harness C-12). ``seq`` is the capture id (R-6).

 ``agent_jpeg`` is pre-encoded at the call's frame policy (None without video); ``user_jpeg`` and
 ``user_thumb`` are already masked; ``thumb`` is the unmasked 480x270 gray E2 input.
 ``t_req`` and ``t_resp`` bracket the ``/screenshot`` call on the episode clock. Identity equality
 (the numpy fields have no scalar ``==``).
 """

    seq: int
    t_req: float
    t_resp: float
    w: int
    h: int
    native_jpeg: bytes
    rgb_sha256: str
    thumb: np.ndarray
    agent_jpeg: Optional[bytes]
    user_jpeg: bytes
    user_thumb: np.ndarray
    cursor_xy: Optional[tuple[int, int]]
    t_cursor: Optional[float]
    view_epoch: Optional[int]

    def index_row(self, keyframe: bool) -> dict[str, Any]:
        """The ``frames/index.jsonl`` row (C-26)."""
        return {
            "seq": self.seq,
            "t_req": self.t_req,
            "t_resp": self.t_resp,
            "w": self.w,
            "h": self.h,
            "rgb_sha256": self.rgb_sha256,
            "cursor_xy": list(self.cursor_xy) if self.cursor_xy is not None else None,
            "t_cursor": self.t_cursor,
            "keyframe": bool(keyframe),
            "view_epoch": self.view_epoch,
        }


@dataclass(frozen=True)
class CaptureStats:
    """Capturer statistics for the InfraGate and validity (C-12, C-27).

 ``max_gap_s`` is the largest ``t_resp`` gap between consecutive successful captures;
 ``total_gap_s`` sums each gap's excess over the capture period.
 """

    n_captures: int
    latency_p50_ms: Optional[float]
    latency_p95_ms: Optional[float]
    max_gap_s: float
    total_gap_s: float
    n_failures: int = 0
    n_forced: int = 0
    n_reused_inflight: int = 0
    n_capture_now_timeouts: int = 0
    last_error: Optional[str] = None
    mask_rgb: Optional[tuple[int, int, int]] = None


def shift_frame(f: ScreenFrame, delta: float) -> ScreenFrame:
    """The same capture with its stamps moved to a new clock origin: ``t_new = t_old - delta``."""
    return replace(
        f,
        t_req=f.t_req - delta,
        t_resp=f.t_resp - delta,
        t_cursor=f.t_cursor - delta if f.t_cursor is not None else None,
    )


def frames_differ(
    a: np.ndarray,
    b: np.ndarray,
    *,
    mean_gray: float = E2_MEAN_GRAY,
    block: int = E2_BLOCK,
    block_max: int = E2_BLOCK_MAX,
) -> bool:
    """E2 rule on two gray thumbnails: mean abs diff > ``mean_gray`` or any ``block`` x ``block``
 block whose max abs diff > ``block_max``."""
    if a.shape != b.shape:
        raise ValueError(f"thumbnail shapes differ: {a.shape} vs {b.shape}")
    d = np.abs(a.astype(np.int16) - b.astype(np.int16))
    if float(d.mean()) > mean_gray:
        return True
    h, w = d.shape
    hb, wb = math.ceil(h / block), math.ceil(w / block)
    padded = np.zeros((hb * block, wb * block), dtype=np.int16)
    padded[:h, :w] = d
    blocks = padded.reshape(hb, block, wb, block).max(axis=(1, 3))
    return bool((blocks > block_max).any())


# ============================================================================================
# FrameRing and KeyframeLog
# ============================================================================================


class FrameRing:
    """Thread-safe ring of the newest native captures, capacity ``ring_s * capture_fps`` (C-12).

 Frames with ``seq <= floor`` are never served by any getter (C-27, I-7). ``put`` runs on the
 capturer thread only once one is bound (asserted). Evicted frames go to ``on_evict``.
 """

    def __init__(
        self,
        capacity: int,
        *,
        inbox: Optional["EventSink"] = None,
        clock: Optional["EpisodeClock"] = None,
    ) -> None:
        if capacity < 1:
            raise ValueError("FrameRing capacity must be >= 1")
        self._capacity = int(capacity)
        self._frames: deque[ScreenFrame] = deque()
        self._lock = threading.Lock()
        self._floor = 0
        self._writer_ident: Optional[int] = None
        self._inbox = inbox
        self._clock = clock
        self._on_evict: Optional[Callable[[ScreenFrame], None]] = None

    @classmethod
    def from_config(
        cls,
        cfg: "ScreenCfg",
        *,
        inbox: Optional["EventSink"] = None,
        clock: Optional["EpisodeClock"] = None,
    ) -> "FrameRing":
        return cls(int(round(cfg.ring_s * cfg.capture_fps)), inbox=inbox, clock=clock)

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def floor(self) -> int:
        with self._lock:
            return self._floor

    def bind_writer_thread(self, ident: int) -> None:
        """Bind the capturer thread; from then on ``put`` from any other thread raises."""
        with self._lock:
            if self._writer_ident is not None and self._writer_ident != ident:
                raise ThreadRuleViolation(
                    "FrameRing already bound to another capturer thread"
                )
            self._writer_ident = ident

    def set_evict_hook(self, hook: Optional[Callable[[ScreenFrame], None]]) -> None:
        self._on_evict = hook

    def put(self, f: ScreenFrame) -> None:
        """Append a capture (T4 only). Seqs must increase."""
        evicted: list[ScreenFrame] = []
        with self._lock:
            if (
                self._writer_ident is not None
                and threading.get_ident() != self._writer_ident
            ):
                raise ThreadRuleViolation(
                    "FrameRing.put runs on the ScreenCapturer thread only (T4)"
                )
            if self._frames and f.seq <= self._frames[-1].seq:
                raise ValueError(
                    f"frame seq {f.seq} is not after {self._frames[-1].seq}"
                )
            self._frames.append(f)
            while len(self._frames) > self._capacity:
                evicted.append(self._frames.popleft())
        hook = self._on_evict
        if hook is not None:
            for old in evicted:
                hook(old)

    def set_floor(self, seq: int, *, reason: str = "infra_gate") -> None:
        """Hide every capture with ``seq <= floor`` from now on (C-27). The floor never moves down."""
        with self._lock:
            if seq < self._floor:
                logger.warning(
                    f"ring floor kept at {self._floor}; refused lower floor {seq}"
                )
                return
            self._floor = int(seq)
        if self._inbox is not None and self._clock is not None:
            self._inbox.post(
                self._clock.now(),
                "ring_floor",
                {"seq": int(seq), "reason": reason},
                source="capture",
            )

    def newest(self) -> Optional[ScreenFrame]:
        """The newest capture above the floor."""
        with self._lock:
            if self._frames and self._frames[-1].seq > self._floor:
                return self._frames[-1]
            return None

    def newest_before(self, t: float) -> Optional[ScreenFrame]:
        """Newest capture above the floor with ``t_resp < t`` (evidence cutoff, Section 2.3)."""
        with self._lock:
            for f in reversed(self._frames):
                if f.seq <= self._floor:
                    return None
                if f.t_resp < t:
                    return f
            return None

    def at_or_before(self, t: float) -> Optional[ScreenFrame]:
        """Newest capture above the floor with ``t_resp <= t`` (``recall``)."""
        with self._lock:
            for f in reversed(self._frames):
                if f.seq <= self._floor:
                    return None
                if f.t_resp <= t:
                    return f
            return None

    def get(self, seq: int) -> Optional[ScreenFrame]:
        """The capture with this seq, if still in the ring and above the floor."""
        with self._lock:
            if seq <= self._floor:
                return None
            for f in reversed(self._frames):
                if f.seq == seq:
                    return f
                if f.seq < seq:
                    return None
            return None

    def frames(self) -> list[ScreenFrame]:
        """All frames above the floor, oldest first (copy)."""
        with self._lock:
            return [f for f in self._frames if f.seq > self._floor]

    def rebase(self, delta: float) -> None:
        """Move every stored stamp to a new clock origin (``t_new = t_old - delta``; P8 sets
 ``episode_t0``). Called by the capturer on T4."""
        with self._lock:
            self._frames = deque(shift_frame(f, delta) for f in self._frames)

    def _all_frames_unfiltered(self) -> list[ScreenFrame]:
        # index flush at stop: every capture is recorded, including those below the floor
        with self._lock:
            return list(self._frames)


class KeyframeLog:
    """Whole-episode keyframes: every frame sent to the agent and every first post-action frame (C-12).

 ``add(f, reason)``: ``reason`` ``"sent"`` (or starting ``"sent:"``) is kept only with
 ``keyframes.on_send``; ``"post_action:<id>"`` only with ``keyframes.on_action_complete``. A frame
 added twice keeps one entry with all its reasons. At most ``keyframes.max`` frames (oldest dropped,
 counted). Frames at or below the ring floor are refused (I-7). The native JPEG is written to
 ``frames/keyframes/<seq>.jpg`` once (``logging.save_keyframes``).
 """

    def __init__(
        self,
        cfg: "KeyframesCfg",
        *,
        ring: Optional[FrameRing] = None,
        writer: Optional["ArtifactWriter"] = None,
        save: bool = True,
    ) -> None:
        self._cfg = cfg
        self._ring = ring
        self._writer = writer
        self._save = bool(save)
        self._lock = threading.Lock()
        self._frames: "OrderedDict[int, ScreenFrame]" = OrderedDict()
        self._reasons: dict[int, list[str]] = {}
        self._n_dropped = 0
        self._ever: set[int] = set()

    def add(self, f: ScreenFrame, reason: str) -> None:
        if reason == "sent" or reason.startswith("sent:"):
            if not self._cfg.on_send:
                return
        elif reason.startswith("post_action"):
            if not self._cfg.on_action_complete:
                return
        if self._ring is not None and f.seq <= self._ring.floor:
            return
        write = False
        with self._lock:
            if f.seq in self._frames:
                if reason not in self._reasons[f.seq]:
                    self._reasons[f.seq].append(reason)
                return
            self._frames[f.seq] = f
            self._reasons[f.seq] = [reason]
            # keep seq order even if an older frame arrives late
            if len(self._frames) > 1 and next(reversed(self._frames)) != max(
                self._frames
            ):
                self._frames = OrderedDict(sorted(self._frames.items()))
            while len(self._frames) > self._cfg.max:
                old_seq, _ = self._frames.popitem(last=False)
                self._reasons.pop(old_seq, None)
                self._n_dropped += 1
            if f.seq not in self._ever:
                self._ever.add(f.seq)
                write = True
        if write and self._save and self._writer is not None:
            self._writer.put(f"frames/keyframes/{f.seq}.jpg", f.native_jpeg, "file")

    def rebase(self, delta: float) -> None:
        """Move every stored keyframe's stamps to a new clock origin (``t_new = t_old - delta``)."""
        with self._lock:
            self._frames = OrderedDict(
                (k, shift_frame(f, delta)) for k, f in self._frames.items()
            )

    def at_or_before(self, t: float) -> Optional[ScreenFrame]:
        """Newest keyframe above the floor with ``t_resp <= t``."""
        floor = self._ring.floor if self._ring is not None else 0
        with self._lock:
            best: Optional[ScreenFrame] = None
            for f in self._frames.values():
                if (
                    f.seq > floor
                    and f.t_resp <= t
                    and (best is None or f.t_resp > best.t_resp)
                ):
                    best = f
            return best

    def is_keyframe(self, seq: int) -> bool:
        with self._lock:
            return seq in self._ever

    def reasons(self, seq: int) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._reasons.get(seq, ()))

    def __len__(self) -> int:
        with self._lock:
            return len(self._frames)

    @property
    def n_dropped(self) -> int:
        with self._lock:
            return self._n_dropped


# ============================================================================================
# User mask (C-14; USER_SIM 6.3)
# ============================================================================================


def pad_rect(rect: Sequence[int], px: int) -> Rect:
    x, y, w, h = (int(v) for v in rect)
    return (x - px, y - px, w + 2 * px, h + 2 * px)


def union_rect(a: Sequence[int], b: Sequence[int]) -> Rect:
    ax, ay, aw, ah = (int(v) for v in a)
    bx, by, bw, bh = (int(v) for v in b)
    x0, y0 = min(ax, bx), min(ay, by)
    x1, y1 = max(ax + aw, bx + bw), max(ay + ah, by + bh)
    return (x0, y0, x1 - x0, y1 - y0)


def rects_intersect(a: Sequence[int], b: Sequence[int]) -> bool:
    ax, ay, aw, ah = (int(v) for v in a)
    bx, by, bw, bh = (int(v) for v in b)
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def _rect4(value: Any, what: str) -> Rect:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError(f"{what} must be [x, y, w, h], got {value!r}")
    x, y, w, h = (int(v) for v in value)
    if w <= 0 or h <= 0:
        raise ValueError(f"{what} must have positive width and height, got {value!r}")
    return (x, y, w, h)


@dataclass(frozen=True)
class UserMask:
    """The constant notification mask of every user frame (C-14).

 ``rect`` is ``mask_rect_used``; ``banner_rect`` is the unpadded ``notif_banner_rect`` (RV6 #17).
 """

    rect: Rect
    banner_rect: Optional[Rect]
    residual_rect: Optional[Rect]
    backend: Literal["gdbus", "infobar"]
    source: Literal["measured_vm", "measured_local", "fixed"]
    notes_path: Optional[str] = None
    notes_sha256: Optional[str] = None
    image_digest: Optional[str] = None

    def clipped(self, w: int, h: int) -> Optional[Rect]:
        """The mask clipped to a ``w`` x ``h`` screen; None when nothing is left."""
        x, y, mw, mh = self.rect
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(w, x + mw), min(h, y + mh)
        if x1 <= x0 or y1 <= y0:
            return None
        return (x0, y0, x1 - x0, y1 - y0)

    def check_regions(
        self, boxes: Mapping[str, Sequence[int]] | Iterable[Sequence[int]]
    ) -> None:
        """Fail closed when the mask intersects a pointable region box (C-14; USER_SIM 6.3).

 Raises:
 CalcPreloopError: stage P3, status infra_gate_failed, naming the regions hit.
 """
        items = boxes.items() if isinstance(boxes, Mapping) else enumerate(boxes)
        hits = [str(name) for name, box in items if rects_intersect(self.rect, box)]
        if hits:
            raise CalcPreloopError(
                "P3",
                "infra_gate_failed",
                f"user-frame mask {list(self.rect)} intersects pointable region(s) {hits}",
            )

    def plot_plan_fields(self, mask_rgb: Optional[Sequence[int]]) -> dict[str, Any]:
        """The ``plot_plan.json`` entries C-14 names (``mask_rgb`` from the capturer)."""
        return {
            "mask_rect_used": list(self.rect),
            "notif_banner_rect": list(self.banner_rect) if self.banner_rect else None,
            "mask_rgb": list(mask_rgb) if mask_rgb is not None else None,
            "notify_backend": self.backend,
            "vm_notes_sha256": self.notes_sha256,
        }


def mask_from_notes(
    notes: Mapping[str, Any],
    *,
    backend: str,
    pad_px: int,
    include_residual: bool,
    clock: Literal["wall", "manual"],
    notes_path: Optional[str] = None,
    notes_sha256: Optional[str] = None,
) -> UserMask:
    """Build the mask from a parsed ``vm_notes.json`` (C-14).

 Wall clock: ``measured_vm.notify.<backend>`` must hold ``mask_rect``, else fail closed.
 Manual clock (all-fake stack): ``measured_local.notify.<backend>``, where FakeCalcVM draws the
 banner. ``mask_rect_used = union(mask_rect, pad(residual_rect, pad_px))`` when
 ``include_residual`` and a residual rect was measured.

 Raises:
 CalcPreloopError: stage P3, status infra_gate_failed, when the entry or its rect is missing
 or malformed.
 """
    if backend not in ("gdbus", "infobar"):
        raise CalcConfigError(f"unknown notify backend {backend!r}")
    section = "measured_local" if clock == "manual" else "measured_vm"
    entry = ((notes.get(section) or {}).get("notify") or {}).get(backend)
    if not isinstance(entry, Mapping) or entry.get("mask_rect") is None:
        raise CalcPreloopError(
            "P3",
            "infra_gate_failed",
            f"vm_notes {section}.notify.{backend}.mask_rect is missing: run "
            f"vm/probe_notify.py --where vm --backend {backend} on this VM image (C-14)",
        )
    try:
        mask_rect = _rect4(entry["mask_rect"], f"{section}.notify.{backend}.mask_rect")
        banner = entry.get("banner_rect")
        banner_rect = _rect4(banner, "banner_rect") if banner is not None else None
        residual = entry.get("residual_rect")
        residual_rect = (
            _rect4(residual, "residual_rect") if residual is not None else None
        )
    except ValueError as exc:
        raise CalcPreloopError("P3", "infra_gate_failed", str(exc)) from exc
    rect = mask_rect
    if include_residual and residual_rect is not None:
        rect = union_rect(rect, pad_rect(residual_rect, pad_px))
    image_digest = (notes.get(section) or {}).get("image_digest")
    return UserMask(
        rect=rect,
        banner_rect=banner_rect,
        residual_rect=residual_rect,
        backend=backend,  # type: ignore[arg-type]
        source=section,  # type: ignore[arg-type]
        notes_path=notes_path,
        notes_sha256=notes_sha256,
        image_digest=image_digest if isinstance(image_digest, str) else None,
    )


def load_user_mask(
    cfg: "CalcConfig",
    *,
    fixed_rect: Optional[Sequence[int]] = None,
    fixed_banner_rect: Optional[Sequence[int]] = None,
) -> UserMask:
    """The user mask from config (``user_feed.mask``, ``vm.notes_path``, ``run.clock``) (C-14).

 ``mask.source = fixed`` is for tests only and needs ``fixed_rect``.

 Raises:
 CalcPreloopError: missing measured entry (P3, infra_gate_failed); missing notes file.
 CalcConfigError: ``source = fixed`` without ``fixed_rect``.
 """
    m = cfg.calc.user_feed.mask
    if m.source == "fixed":
        if fixed_rect is None:
            raise CalcConfigError(
                "user_feed.mask.source fixed (tests only) needs fixed_rect"
            )
        return UserMask(
            rect=_rect4(list(fixed_rect), "fixed_rect"),
            banner_rect=_rect4(list(fixed_banner_rect), "fixed_banner_rect")
            if fixed_banner_rect is not None
            else None,
            residual_rect=None,
            backend=m.backend,
            source="fixed",
        )
    path = cfg.resolve_path(cfg.calc.vm.notes_path)
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise CalcPreloopError(
            "P3", "infra_gate_failed", f"vm notes not readable: {path}: {exc}"
        ) from exc
    try:
        notes = json.loads(raw)
    except ValueError as exc:
        raise CalcPreloopError(
            "P3", "infra_gate_failed", f"vm notes not JSON: {path}: {exc}"
        ) from exc
    return mask_from_notes(
        notes,
        backend=m.backend,
        pad_px=m.pad_px,
        include_residual=m.include_residual,
        clock=cfg.calc.run.clock,
        notes_path=str(path),
        notes_sha256=hashlib.sha256(raw).hexdigest(),
    )


# ============================================================================================
# Encoding helpers (T4 only)
# ============================================================================================


@dataclass(frozen=True)
class AgentJpegPolicy:
    """The agent JPEG pre-encode of a call (ADAPTER 6 ``FramePolicy`` long side and quality)."""

    long_side: int
    jpeg_quality: int

    @classmethod
    def from_call(cls, call: Any) -> Optional["AgentJpegPolicy"]:
        """None for a call without frames (the ``video`` setting off, or a voice call)."""
        if not call.setting("video"):
            return None
        frames = call.frames()
        return cls(int(frames["long_side"]), int(frames["jpeg_quality"]))

    @classmethod
    def coerce(cls, policy: Any) -> Optional["AgentJpegPolicy"]:
        """Accept an ``AgentJpegPolicy``, a FramePolicy-like object (``enabled``, ``long_side``,
 ``jpeg_quality``) or None."""
        if policy is None or isinstance(policy, cls):
            return policy
        if not getattr(policy, "enabled", True):
            return None
        return cls(int(policy.long_side), int(policy.jpeg_quality))


def _resize_long_side(img: Image.Image, long_side: int) -> Image.Image:
    w, h = img.size
    if max(w, h) == long_side:
        return img.copy()
    scale = long_side / float(max(w, h))
    size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
    return img.resize(size, Image.Resampling.LANCZOS)


def _jpeg(img: Image.Image, quality: int, *, subsampling: int) -> bytes:
    buf = io.BytesIO()
    img.save(
        buf,
        format="JPEG",
        quality=int(quality),
        subsampling=subsampling,
        optimize=False,
    )
    return buf.getvalue()


def _gray_thumb(img: Image.Image, wh: Sequence[int]) -> np.ndarray:
    small = img.convert("L").resize((int(wh[0]), int(wh[1])), Image.Resampling.BOX)
    return np.asarray(small, dtype=np.uint8).copy()


# ============================================================================================
# ScreenCapturer (T4)
# ============================================================================================


@dataclass
class _Pending:
    t_after: float
    action_id: str


@dataclass
class _Counters:
    latencies_ms: list[float] = field(default_factory=list)
    last_t_resp: Optional[float] = None
    max_gap_s: float = 0.0
    total_gap_s: float = 0.0
    n_failures: int = 0
    n_forced: int = 0
    n_reused: int = 0
    n_timeouts: int = 0
    last_error: Optional[str] = None


class ScreenCapturer(threading.Thread):
    """The only ``/screenshot`` caller (harness C-12; Section 2.4 T4). A daemon thread.

 Args:
 vm: the episode's ``VMClient`` (``screenshot`` and ``cursor_position`` only).
 clock: the ``EpisodeClock``; ``t_req``, ``t_resp`` and ``t_cursor`` are stamped on it.
 ring: the episode's ``FrameRing`` (bound to this thread at start).
 cfg: ``calc.screen``.
 user_feed: ``calc.user_feed`` (user JPEG long side and quality).
 mask: the ``UserMask``.
 agent_policy: the call's agent JPEG policy; None without the video setting.
 keyframes: the episode's ``KeyframeLog`` (post-action keyframes).
 geometry: the ``GeometryService``; each frame stores the ``view_epoch`` current at capture.
 inbox: ``EventSink`` for ``capture`` events (source ``capture``).
 writer: ``ArtifactWriter`` for ``frames/index.jsonl`` and, with ``save_frames="all"``,
 ``frames/native/<seq>.jpg``.
 save_frames: ``logging.save_frames``.
 mask_rgb: fix the mask colour instead of sampling it (tests).
 """

    def __init__(
        self,
        vm: "VMClient",
        clock: "EpisodeClock",
        ring: FrameRing,
        *,
        cfg: "ScreenCfg",
        user_feed: "UserFeedCfg",
        mask: UserMask,
        agent_policy: Any = None,
        keyframes: Optional[KeyframeLog] = None,
        geometry: Optional["GeometryService"] = None,
        inbox: Optional["EventSink"] = None,
        writer: Optional["ArtifactWriter"] = None,
        save_frames: Literal["agent_sent", "all", "none"] = "agent_sent",
        mask_rgb: Optional[Sequence[int]] = None,
    ) -> None:
        super().__init__(name="calc-capturer-T4", daemon=True)
        if cfg.capture_fps <= 0:
            raise ValueError("screen.capture_fps must be > 0")
        if not user_feed.mask.constant_from_t0:
            raise CalcConfigError(
                "user_feed.mask.constant_from_t0 must stay true (USER_SIM 6.3)"
            )
        self._vm = vm
        self._clock = clock
        self._ring = ring
        self._cfg = cfg
        self._feed = user_feed
        self._mask = mask
        self._agent_policy = AgentJpegPolicy.coerce(agent_policy)
        self._keyframes = keyframes
        self._geometry = geometry
        self._inbox = inbox
        self._writer = writer
        self._save_frames = save_frames
        self._period = 1.0 / float(cfg.capture_fps)
        self._mask_rgb: Optional[tuple[int, int, int]] = (
            tuple(int(v) for v in mask_rgb) if mask_rgb is not None else None  # type: ignore[assignment]
        )
        self._cv = threading.Condition()
        self._stop_evt = False
        self._force_after: Optional[float] = None
        self._inflight_t_req: Optional[float] = None
        self._latest: Optional[ScreenFrame] = None
        self._seq = 0
        self._pending_post_action: list[_Pending] = []
        self._c = _Counters()
        self._indexed_upto = 0
        self._index_lock = threading.Lock()
        self._ring.set_evict_hook(self._write_index)
        # Clock origin (C-3 ``EpisodeClock.episode_t0``; Section 2.1: unset until P8). The capturer runs
        # from P3, so when the origin moves every stored stamp is moved with it (``t_new = t_old - delta``).
        # A clock without the attribute is taken as fixed.
        self._tracks_origin = hasattr(clock, "episode_t0")
        self._origin: Optional[float] = getattr(clock, "episode_t0", None)
        # index rows of pre-start captures wait for the origin, so frames/index.jsonl has one time base
        self._held_index_rows: list[dict[str, Any]] = []
        self._t_anchor: Optional[float] = None
        self._next_grid: Optional[float] = None
        self._n_rebases = 0

    @classmethod
    def from_config(
        cls,
        vm: "VMClient",
        clock: "EpisodeClock",
        ring: FrameRing,
        cfg: "CalcConfig",
        *,
        mask: UserMask,
        agent_policy: Any = None,
        keyframes: Optional[KeyframeLog] = None,
        geometry: Optional["GeometryService"] = None,
        inbox: Optional["EventSink"] = None,
        writer: Optional["ArtifactWriter"] = None,
    ) -> "ScreenCapturer":
        """Build from ``calc.screen``, ``calc.user_feed``, ``calc.logging`` and the call's frame policy
 (``agent_policy``: ``AgentSetup.frame_policy()``; None derives it from the call's settings)."""
        c = cfg.calc
        policy = AgentJpegPolicy.coerce(agent_policy) if agent_policy is not None else AgentJpegPolicy.from_call(cfg.call)
        return cls(
            vm,
            clock,
            ring,
            cfg=c.screen,
            user_feed=c.user_feed,
            mask=mask,
            agent_policy=policy,
            keyframes=keyframes,
            geometry=geometry,
            inbox=inbox,
            writer=writer,
            save_frames=c.logging.save_frames,
        )

    # ----------------------------------------------------------------------------- public API

    @property
    def mask(self) -> UserMask:
        return self._mask

    @property
    def mask_rgb(self) -> Optional[tuple[int, int, int]]:
        """The constant fill, sampled from the first capture (None before it)."""
        with self._cv:
            return self._mask_rgb

    @property
    def latest(self) -> Optional[ScreenFrame]:
        """The newest successful capture (any seq; the ring applies the floor)."""
        with self._cv:
            return self._latest

    def capture_now(
        self, timeout_s: float = 0.4, *, after_t: Optional[float] = None
    ) -> Optional[ScreenFrame]:
        """A capture with ``t_req >= after_t`` (default: now) above the ring floor, within ``timeout_s``.

 Returns the newest capture when it already qualifies; reuses an in-flight capture whose
 ``t_req >= after_t`` instead of queueing another (RV1 #20, ADAPTER 7.1); otherwise asks for
 one capture right after the in-flight one. Returns None after ``timeout_s`` of wall time.
 Never call it from the capturer thread (it would wait on itself).
 """
        if threading.get_ident() == self.ident:
            raise ThreadRuleViolation(
                "capture_now must not be called on the capturer thread (T4)"
            )
        if not self.is_alive():
            logger.warning("capture_now called while the capturer is not running")
            return None
        deadline = time.monotonic() + max(0.0, timeout_s)
        t_after = self._clock.now() if after_t is None else float(after_t)
        with self._cv:
            hit = self._qualifies(self._latest, t_after)
            if hit is not None:
                return hit
            if self._inflight_t_req is not None and self._inflight_t_req >= t_after:
                self._c.n_reused += 1
            else:
                self._force_after = (
                    t_after
                    if self._force_after is None
                    else min(self._force_after, t_after)
                )
                self._c.n_forced += 1
                self._cv.notify_all()
            while True:
                hit = self._qualifies(self._latest, t_after)
                if hit is not None:
                    return hit
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._stop_evt:
                    self._c.n_timeouts += 1
                    return None
                self._cv.wait(remaining)

    def note_action_terminal(self, t_mono: float, action_id: str) -> None:
        """Lane terminal callback (T2; non-blocking): the first capture with ``t_req >= t_mono``
 becomes a ``post_action:<action_id>`` keyframe (``keyframes.on_action_complete``)."""
        if self._keyframes is None or not self._cfg.keyframes.on_action_complete:
            return
        with self._cv:
            self._pending_post_action.append(_Pending(float(t_mono), str(action_id)))

    def stats(self) -> CaptureStats:
        with self._cv:
            lat = sorted(self._c.latencies_ms)
            return CaptureStats(
                n_captures=len(lat),
                latency_p50_ms=_percentile(lat, 50),
                latency_p95_ms=_percentile(lat, 95),
                max_gap_s=self._c.max_gap_s,
                total_gap_s=self._c.total_gap_s,
                n_failures=self._c.n_failures,
                n_forced=self._c.n_forced,
                n_reused_inflight=self._c.n_reused,
                n_capture_now_timeouts=self._c.n_timeouts,
                last_error=self._c.last_error,
                mask_rgb=self._mask_rgb,
            )

    def stop(self, timeout_s: float = 3.0) -> CaptureStats:
        """Stop T4, join it within ``timeout_s`` and write the remaining ``frames/index.jsonl`` rows."""
        with self._cv:
            self._stop_evt = True
            self._cv.notify_all()
        if self.is_alive() and threading.get_ident() != self.ident:
            self.join(max(0.0, timeout_s))
            if self.is_alive():
                logger.warning(f"ScreenCapturer still running after {timeout_s} s")
        with self._cv:
            held, self._held_index_rows = self._held_index_rows, []
        if self._writer is not None:
            # the origin was never set (a pre-loop failure): rows keep their pre-start stamps
            for row in held:
                self._writer.put(FRAMES_INDEX_RELPATH, row, "jsonl")
            for f in self._ring._all_frames_unfiltered():
                row = f.index_row(
                    self._keyframes.is_keyframe(f.seq)
                    if self._keyframes is not None
                    else False
                )
                with self._index_lock:
                    if f.seq <= self._indexed_upto:
                        continue
                    self._indexed_upto = f.seq
                self._writer.put(FRAMES_INDEX_RELPATH, row, "jsonl")
        return self.stats()

    # ----------------------------------------------------------------------------- thread body

    def run(self) -> None:
        self._ring.bind_writer_thread(threading.get_ident())
        self._t_anchor = self._clock.now()
        self._next_grid = self._t_anchor
        while True:
            self._follow_origin()
            with self._cv:
                while True:
                    if self._stop_evt:
                        return
                    now = self._clock.now()
                    last = self._c.last_t_resp
                    if (last is not None and now < last - 1.0) or (
                        self._next_grid is not None
                        and self._next_grid - now > 2.0 * self._period + 1.0
                    ):
                        # the clock jumped without an origin we can follow: re-anchor, never stall
                        logger.warning(
                            f"capturer clock jumped (now {now:.3f}); schedule re-anchored"
                        )
                        self._t_anchor = self._next_grid = now
                        self._c.last_t_resp = last = None
                    grid = self._next_grid
                    due = grid if last is None else max(last, grid)
                    if self._force_after is not None:
                        due = min(
                            due,
                            max(self._force_after, last if last is not None else now),
                        )
                    if now >= due:
                        if self._force_after is not None and now >= self._force_after:
                            self._force_after = (
                                None  # this capture serves every waiting capture_now
                            )
                        break
                    # poll so a manual clock advanced by a test, or a stop, is noticed
                    self._cv.wait(min(0.05, max(0.001, due - now)))
                origin_req = self._read_origin()
                t_req = self._clock.now()
                self._inflight_t_req = t_req
            frame = self._capture_once(t_req, origin_req)
            self._follow_origin()
            with self._cv:
                self._inflight_t_req = None
                if frame is not None:
                    self._latest = frame
                if self._tracks_origin:
                    t_req -= (self._origin or 0.0) - (
                        origin_req or 0.0
                    )  # onto the current origin
                self._cv.notify_all()
                # next grid point strictly after this request (a forced capture never doubles the rate)
                k = math.floor((t_req - self._t_anchor) / self._period) + 1
                self._next_grid = self._t_anchor + k * self._period

    # ----------------------------------------------------------------------------- clock origin

    def _is_prestart(self, t: float) -> bool:
        """A stamp in the clock's pre-start frame (``WallEpisodeClock.is_prestart_stamp``); for a clock
 without that method, any stamp while ``episode_t0`` is None."""
        probe = getattr(self._clock, "is_prestart_stamp", None)
        if probe is not None:
            return bool(probe(t))
        return self._tracks_origin and self._origin is None

    def _read_origin(self) -> Optional[float]:
        return getattr(self._clock, "episode_t0", None) if self._tracks_origin else None

    def _follow_origin(self) -> None:
        """Rebase everything stored when ``clock.episode_t0`` changed since the last look (T4)."""
        if not self._tracks_origin:
            return
        new = self._read_origin()
        if new == self._origin:
            return
        self._apply_rebase((new or 0.0) - (self._origin or 0.0), new)

    def _apply_rebase(self, delta: float, new_origin: Optional[float]) -> None:
        self._assert_t4("clock rebase")
        self._ring.rebase(delta)
        if self._keyframes is not None:
            self._keyframes.rebase(delta)
        with self._cv:
            self._origin = new_origin
            self._n_rebases += 1
            if self._latest is not None:
                self._latest = self._ring_or_shift(self._latest, delta)
            if self._c.last_t_resp is not None:
                self._c.last_t_resp -= delta
            if self._force_after is not None:
                self._force_after -= delta
            for p in self._pending_post_action:
                p.t_after -= delta
            if self._t_anchor is not None:
                self._t_anchor -= delta
                self._next_grid -= delta  # type: ignore[operator]
            for row in self._held_index_rows:
                row["t_req"] -= delta
                row["t_resp"] -= delta
                if row["t_cursor"] is not None:
                    row["t_cursor"] -= delta
            release = [
                r for r in self._held_index_rows if not self._is_prestart(r["t_resp"])
            ]
            self._held_index_rows = [
                r for r in self._held_index_rows if self._is_prestart(r["t_resp"])
            ]
        if self._writer is not None:
            for row in release:
                self._writer.put(FRAMES_INDEX_RELPATH, row, "jsonl")
        logger.info(
            f"ScreenCapturer rebased stored stamps by {-delta:+.3f} s (episode_t0 set)"
        )

    def _ring_or_shift(self, f: ScreenFrame, delta: float) -> ScreenFrame:
        for g in reversed(self._ring._all_frames_unfiltered()):
            if g.seq == f.seq:
                return g
        return shift_frame(f, delta)

    def _assert_t4(self, what: str) -> None:
        if threading.get_ident() != self.ident:
            raise ThreadRuleViolation(
                f"{what} runs on the ScreenCapturer thread only (T4)"
            )

    def _capture_once(
        self, t_req: float, origin_req: Optional[float] = None
    ) -> Optional[ScreenFrame]:
        self._assert_t4("/screenshot")
        try:
            png = self._vm.screenshot()[0]
            t_resp = self._clock.now()
        except Exception as exc:  # a failed grab is a gap, never a crash of T4
            self._fail(f"screenshot: {type(exc).__name__}: {exc}")
            return None
        if self._tracks_origin:
            origin_resp = self._read_origin()
            if origin_resp != origin_req:
                # the origin moved during this request: stamp it on the new origin like everything else
                t_req -= (origin_resp or 0.0) - (origin_req or 0.0)
            self._follow_origin()
        try:
            frame = self._build_frame(png, t_req, t_resp)
        except Exception as exc:
            self._fail(f"frame build: {type(exc).__name__}: {exc}")
            return None
        self._ring.put(frame)
        self._post_actions(frame)
        if self._save_frames == "all" and self._writer is not None:
            self._writer.put(
                f"frames/native/{frame.seq}.jpg", frame.native_jpeg, "file"
            )
        if self._inbox is not None:
            self._inbox.post(
                t_resp,
                "capture",
                {
                    "seq": frame.seq,
                    "t_req": frame.t_req,
                    "t_resp": frame.t_resp,
                    "cursor_xy": list(frame.cursor_xy)
                    if frame.cursor_xy is not None
                    else None,
                },
                source="capture",
            )
        with self._cv:
            c = self._c
            c.latencies_ms.append((t_resp - t_req) * 1000.0)
            if c.last_t_resp is not None:
                gap = t_resp - c.last_t_resp
                c.max_gap_s = max(c.max_gap_s, gap)
                c.total_gap_s += max(0.0, gap - self._period)
            c.last_t_resp = t_resp
        return frame

    def _fail(self, message: str) -> None:
        with self._cv:
            self._c.n_failures += 1
            self._c.last_error = message
            n = self._c.n_failures
        if n <= 5 or n % 100 == 0:
            logger.warning(f"ScreenCapturer: {message} (failure {n})")

    def _build_frame(self, png: bytes, t_req: float, t_resp: float) -> ScreenFrame:
        self._assert_t4("frame decode and encode")
        with Image.open(io.BytesIO(png)) as im:
            img = im.convert("RGB")
        w, h = img.size
        rgb = img.tobytes()
        rect = self._mask.clipped(w, h)
        if rect is None:
            raise CalcPreloopError(
                "P3",
                "infra_gate_failed",
                f"user mask {list(self._mask.rect)} lies outside the {w}x{h} screen",
            )
        x, y, mw, mh = rect
        with self._cv:
            if self._mask_rgb is None:
                # USER_SIM 6.3: one RGB sampled from the pre-episode frame's mask region mean
                region = np.asarray(img.crop((x, y, x + mw, y + mh)), dtype=np.float64)
                self._mask_rgb = tuple(
                    int(round(v)) for v in region.reshape(-1, 3).mean(axis=0)
                )  # type: ignore[assignment]
            fill = self._mask_rgb
        native_jpeg = _jpeg(img, self._cfg.native_jpeg_q, subsampling=0)
        thumb = _gray_thumb(img, self._cfg.thumb_wh)
        agent_jpeg = None
        if self._agent_policy is not None:
            agent_jpeg = _jpeg(
                _resize_long_side(img, self._agent_policy.long_side),
                self._agent_policy.jpeg_quality,
                subsampling=2,
            )
        masked = img.copy()
        masked.paste(fill, (x, y, x + mw, y + mh))
        user_img = _resize_long_side(masked, int(self._feed.long_side))
        user_jpeg = _jpeg(user_img, int(self._feed.jpeg_q), subsampling=2)
        user_thumb = _gray_thumb(masked, USER_THUMB_WH)
        del masked
        cursor_xy: Optional[tuple[int, int]] = None
        t_cursor: Optional[float] = None
        if self._cfg.cursor_poll:
            try:
                xy, _t = self._vm.cursor_position()
                t_cursor = self._clock.now()
                cursor_xy = (int(xy[0]), int(xy[1]))
            except Exception as exc:  # the frame stays valid without a cursor
                with self._cv:
                    self._c.last_error = f"cursor_position: {type(exc).__name__}: {exc}"
        snap = self._geometry.current() if self._geometry is not None else None
        self._seq += 1
        return ScreenFrame(
            seq=self._seq,
            t_req=t_req,
            t_resp=t_resp,
            w=w,
            h=h,
            native_jpeg=native_jpeg,
            rgb_sha256=hashlib.sha256(rgb).hexdigest(),
            thumb=thumb,
            agent_jpeg=agent_jpeg,
            user_jpeg=user_jpeg,
            user_thumb=user_thumb,
            cursor_xy=cursor_xy,
            t_cursor=t_cursor,
            view_epoch=snap.view_epoch if snap is not None else None,
        )

    def _post_actions(self, frame: ScreenFrame) -> None:
        if self._keyframes is None:
            return
        with self._cv:
            due = [p for p in self._pending_post_action if frame.t_req >= p.t_after]
            if not due:
                return
            self._pending_post_action = [
                p for p in self._pending_post_action if frame.t_req < p.t_after
            ]
        for p in due:
            self._keyframes.add(frame, f"post_action:{p.action_id}")

    def _write_index(self, frame: ScreenFrame) -> None:
        if self._writer is None:
            return
        with self._index_lock:
            if frame.seq <= self._indexed_upto:
                return
            self._indexed_upto = frame.seq
        keyframe = (
            self._keyframes.is_keyframe(frame.seq)
            if self._keyframes is not None
            else False
        )
        row = frame.index_row(keyframe)
        with self._cv:
            if self._is_prestart(row["t_resp"]):
                self._held_index_rows.append(row)
                return
        self._writer.put(FRAMES_INDEX_RELPATH, row, "jsonl")

    def _qualifies(
        self, f: Optional[ScreenFrame], t_after: float
    ) -> Optional[ScreenFrame]:
        if f is not None and f.t_req >= t_after and f.seq > self._ring.floor:
            return f
        return None


def _percentile(sorted_values: list[float], pct: float) -> Optional[float]:
    if not sorted_values:
        return None
    return float(np.percentile(np.asarray(sorted_values), pct))
