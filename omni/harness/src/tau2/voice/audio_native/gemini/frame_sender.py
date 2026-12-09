# AgentFrameSender, the only path passive frames reach the agent (ADAPTER G17, G30; brief R-6, R-7)
"""Agent frame selection for the CalcWorld pilot (ADAPTER_CHANGES Section 6; harness C-13).

The sender owns every decision about which screen capture becomes a video message. It never sends
anything itself: the orchestrator calls:meth:`AgentFrameSender.decide` once per 1 s slot boundary and
passes the returned capture as ``run_tick(video_frames=[f])``; the adapter sends ``f.agent_jpeg`` and then
calls:meth:`AgentFrameSender.record_sent`, which posts ``frame_sent``.

Slot k starts at ``t_k = t_anchor + k * slot_s``. At each decided slot, in this order (Section 6):

1. a slot claimed by a perception image is skipped (``perception_slot``, R-7);
2. the candidate is the newest capture with ``t_resp < t_k``;
3. **E4** (G30): after a path V image, the newest capture with ``t_req >= t_after`` is sent regardless of
 other triggers; if none is that fresh yet E4 stays armed;
4. **dense**: inside a dwell window (R-6) the candidate is sent if its capture id is new;
5. otherwise only on a trigger since the last sent capture: **E1** an action of any actor finished and the
 candidate was captured at least ``settle_s`` later; **E2** the thumbnail differs from the last sent
 one; **E3** ``heartbeat_s`` elapsed since the last sent live frame;
6. a capture id is never sent twice (R-6); a new capture of an unchanged screen is logged
 ``same_pixels_as``.

Settings without frames (``video=false``: ``read_cells``, ``none``) get a disabled policy: ``decide`` returns None
and nothing is claimed.
One ``threading.Lock`` guards the ledger, because the lane callback, the adapter loop, the perception
worker and the orchestrator all call in.:class:`FirstSentAnchors` is the harness-side helper for ``pointer_first_sent`` and ``notify_first_sent``
(C-13, RV6 #18): the first passive frame whose capture was taken at or after the pointer move (or the
notification show) completed.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Optional

import numpy as np
from loguru import logger

if TYPE_CHECKING:
    from tau2.domains.calc.interfaces import (
        ArtifactWriter,
        EventSink,
        FrameRing,
        KeyframeLog,
        ScreenFrame,
    )

__all__ = [
    "FramePolicy",
    "FrameTrigger",
    "FrameDecision",
    "FrameSenderError",
    "AgentFrameSender",
    "FirstSentAnchors",
    "thumbs_differ",
    "cadence_summary",
    "EVENT_SOURCE",
]

FrameTrigger = Literal["E1", "E2", "E3", "E4", "dense"]
SkipReason = Literal[
    "perception_slot",
    "no_capture",
    "duplicate",
    "no_trigger",
    "no_agent_jpeg",
    "missed_slot",
]
EVENT_SOURCE = "adapter"  # the sender is an agent-side part (InboxSource "adapter")
_EPS = 1e-6
# A sent frame older than this is not a live capture: its stamp is on another clock (the pre-start
# frame before the capturer followed episode_t0; D10). Its age is then reported unknown.
MAX_FRAME_AGE_S = 10.0


class FrameSenderError(RuntimeError):
    """A wiring error: a slot decided twice, a decision before the anchor, a claim on a call without frames."""


@dataclass(frozen=True)
class FramePolicy:
    """Frame policy of one call's settings (ADAPTER Section 6). ``long_side`` and ``jpeg_quality`` are None only
 when ``enabled`` is False (``video=false``). ``media_resolution`` (setup-level LOW or HIGH) and ``diff_block_px``
 are added here: the first is logged on ``frame_sent``, the second is 16x16 E2 block."""

    enabled: bool
    long_side: Optional[int]
    jpeg_quality: Optional[int]
    slot_s: float = 1.0
    settle_s: float = 0.25
    heartbeat_s: float = 2.0
    diff_mean_gray: float = 0.5
    diff_block_max: int = 40
    caret_mask: bool = True
    media_resolution: Optional[str] = None
    diff_block_px: int = 16

    def __post_init__(self) -> None:
        if self.enabled and (self.long_side is None or self.jpeg_quality is None):
            raise ValueError(
                "FramePolicy: an enabled policy needs long_side and jpeg_quality"
            )
        if self.slot_s <= 0 or self.heartbeat_s <= 0 or self.settle_s < 0:
            raise ValueError(
                "FramePolicy: slot_s and heartbeat_s must be positive, settle_s >= 0"
            )
        if self.diff_block_px <= 0:
            raise ValueError("FramePolicy: diff_block_px must be positive")


@dataclass(frozen=True)
class FrameDecision:
    """What :meth:`AgentFrameSender.decide` chose for one slot (one row of ``frames``)."""

    slot: int
    t_slot: float
    capture_id: int
    trigger: FrameTrigger
    t_capture: float
    t_resp: float
    same_pixels_as: Optional[int]


def _caret_like(block_mask: np.ndarray) -> bool:
    """True when the changed pixels of a block form a thin vertical bar (a blinking text caret).

 At thumbnail scale (480x270 of a 1920x1080 screen) a 1 to 2 px caret is at most 2 px wide, while the
 mouse pointer (12 px native) is at least 3 px wide, so pointer moves still count as changes.
 """
    cols = np.flatnonzero(block_mask.any(axis=0))
    return cols.size > 0 and int(cols[-1] - cols[0]) + 1 <= 2


def thumbs_differ(
    a: Optional[np.ndarray],
    b: Optional[np.ndarray],
    *,
    mean_gray: float = 0.5,
    block_max: int = 40,
    block_px: int = 16,
    caret_mask: bool = True,
) -> bool:
    """E2 (Section 3.1): mean absolute gray difference above ``mean_gray`` or any ``block_px`` square
 block whose maximum difference is above ``block_max``. Caret-like blocks are masked out of both tests.
 A missing thumbnail or a shape change counts as a change."""
    if a is None or b is None:
        return True
    a = np.asarray(a)
    b = np.asarray(b)
    if a.shape != b.shape:
        return True
    d = np.abs(a.astype(np.int16) - b.astype(np.int16))
    if d.ndim == 3:  # tolerate an RGB thumbnail: use the largest channel difference
        d = d.max(axis=2)
    h, w = d.shape
    hit = False
    for y in range(0, h, block_px):
        for x in range(0, w, block_px):
            blk = d[y : y + block_px, x : x + block_px]
            if int(blk.max()) <= block_max:
                continue
            if caret_mask and _caret_like(blk > block_max):
                d[y : y + block_px, x : x + block_px] = 0
                continue
            hit = True
    if hit:
        return True
    return float(d.mean()) > mean_gray


class AgentFrameSender:
    """The one owner of passive agent frame decisions (ADAPTER Section 6; brief R-6, R-7; harness C-13).

 Constructor arguments:
 policy: the settings':class:`FramePolicy` (``AgentSetup.frame_policy()``).
 ring: the:class:`FrameRing`; ``newest_before(t_k)`` gives the slot candidate.
 sink: optional:class:`EventSink` for ``frame_sent`` and ``dense_window``.
 keyframes: optional:class:`KeyframeLog`; every sent passive frame is added with reason ``sent``.
 writer: optional:class:`ArtifactWriter`; sent bytes go to ``frames/agent/<seq>.jpg``.
 t_anchor: ``t_mono`` of slot 0 (the episode start, or the reconnect time after ``reanchor``).
 """

    def __init__(
        self,
        policy: FramePolicy,
        ring: FrameRing,
        *,
        sink: Optional[EventSink] = None,
        keyframes: Optional[KeyframeLog] = None,
        writer: Optional[ArtifactWriter] = None,
        t_anchor: float = 0.0,
        rebase: Optional[Callable[[float], float]] = None,
    ) -> None:
        """``rebase`` is the episode clock's ``rebase``: it maps a capture stamp still on the pre-start
 frame (the ring had not followed ``episode_t0`` yet when slot 0 was decided; D10) onto the
 episode clock."""
        self._rebase = rebase
        self.policy = policy
        self._ring = ring
        self._sink = sink
        self._keyframes = keyframes
        self._writer = writer
        self._lock = threading.Lock()
        self._t_anchor = float(t_anchor)
        self._last_k: Optional[int] = None
        self._claims: dict[int, str] = {}  # slot index -> perception call_id
        self._completions: list[
            float
        ] = []  # finish times not yet covered by a settled frame
        self._last_completion_t: Optional[float] = None
        self._dense: list[tuple[float, float, str]] = []
        self._e4_after: Optional[float] = None
        self._e4_call: Optional[str] = None
        self._sent_ids: set[int] = set()
        self._sent_by_sha: dict[str, int] = {}
        self._last_sent: Optional[ScreenFrame] = None
        self._last_live_sent_t: Optional[float] = None
        self._decisions: dict[int, FrameDecision] = {}  # capture_id -> decision
        self._skipped: dict[str, int] = {}
        self._last_row: Optional[dict[str, Any]] = None
        self._warned_no_jpeg = False

    # ================================================================== slot arithmetic
    @property
    def t_anchor(self) -> float:
        return self._t_anchor

    def slot_time(self, k: int) -> float:
        return self._t_anchor + k * self.policy.slot_s

    def slot_of(self, t: float) -> int:
        """Index of the slot whose boundary is the latest one at or before ``t``."""
        return int(math.floor((t - self._t_anchor) / self.policy.slot_s + _EPS))

    # ================================================================== inputs
    def notify_completed(self, t_mono: float, actor: str, action_id: str) -> None:
        """An action of any actor finished at ``t_mono`` (lane ``on_terminal``; E1).

 The harness calls it for COMPLETED and FAILED records (and CANCEL_LATE, whose effect landed); every
 call arms E1 for the first capture taken ``settle_s`` after ``t_mono`` and moves the freshness
 mark the PerceptionExecutor reads (ADAPTER 7.1).
 """
        with self._lock:
            self._completions.append(float(t_mono))
            if self._last_completion_t is None or t_mono > self._last_completion_t:
                self._last_completion_t = float(t_mono)

    @property
    def last_completion_t(self) -> Optional[float]:
        """Latest finish time passed to :meth:`notify_completed` (perception freshness, ADAPTER 7.1)."""
        with self._lock:
            return self._last_completion_t

    def set_dense_window(self, t_from: float, t_to: float, reason: str) -> None:
        """Open a dense window (R-6): every slot inside ``[t_from, t_to]`` sends the newest new capture."""
        if t_to < t_from:
            raise ValueError(f"dense window ends before it starts: {t_from} > {t_to}")
        with self._lock:
            self._dense.append((float(t_from), float(t_to), reason))
        self._post(
            t_from, "dense_window", {"t_from": t_from, "t_to": t_to, "reason": reason}
        )

    def claim_next_free_slot(self, t_ready: float, call_id: str) -> float:
        """Reserve the earliest unused slot boundary ``t_k >= t_ready`` for a perception image (R-7).

 The passive frame of that slot is skipped. Unused means not yet decided and not claimed.
 """
        if not self.policy.enabled:
            raise FrameSenderError("claim_next_free_slot on a call without frames")
        with self._lock:
            k = int(math.ceil((t_ready - self._t_anchor) / self.policy.slot_s - _EPS))
            if self._last_k is not None:
                k = max(k, self._last_k + 1)
            k = max(k, 0)
            while k in self._claims:
                k += 1
            self._claims[k] = call_id
            return self.slot_time(k)

    def request_live_refresh(self, t_after: float, call_id: str) -> None:
        """Arm E4 (G30): the next free slot sends the newest capture taken at or after ``t_after``."""
        if not self.policy.enabled:
            raise FrameSenderError("request_live_refresh on a call without frames")
        with self._lock:
            if self._e4_after is None or t_after > self._e4_after:
                self._e4_after = float(t_after)
                self._e4_call = call_id

    def reanchor(self, t_mono: float) -> None:
        """Restart the slot grid at ``t_mono`` after a reconnect (ADAPTER 9 step 4).

 Claims refer to the old grid and are dropped (old-generation calls are ORPHANED); the sent-id
 ledger, pending E1 completions, dense windows and E4 are kept, because they are absolute times.
 """
        with self._lock:
            self._t_anchor = float(t_mono)
            self._last_k = None
            self._claims.clear()
            self._last_live_sent_t = None

    # ================================================================== decide (orchestrator, S5)
    def decide(self, t_slot: float) -> Optional[ScreenFrame]:
        """Decide slot ``t_slot`` (a boundary ``t_anchor + k * slot_s``); at most one call per slot."""
        if not self.policy.enabled:
            return None
        with self._lock:
            k = self.slot_of(t_slot)
            if k < 0:
                raise FrameSenderError(
                    f"slot time {t_slot} is before the anchor {self._t_anchor}"
                )
            if self._last_k is not None and k <= self._last_k:
                raise FrameSenderError(f"slot {k} (t={t_slot}) was already decided")
            if self._last_k is not None and k > self._last_k + 1:
                self._count("missed_slot", k - self._last_k - 1)
            for old in [j for j in self._claims if j < k]:
                del self._claims[old]  # a claim on a slot the loop never decided
            self._last_k = k
            t_k = self.slot_time(k)
            newest = self._ring.newest_before(t_k)
            row: dict[str, Any] = {
                "slot": k,
                "t_slot": t_k,
                "decided_seq": None,
                "trigger": None,
                "skipped_reason": None,
                "newest_seq": newest.seq if newest is not None else None,
                "newest_age_ms": _ms(t_k - newest.t_resp)
                if newest is not None
                else None,
                "capture_gap_ms": self._capture_gap_ms(newest),
            }
            self._last_row = row
            if k in self._claims:
                row["perception_call_id"] = self._claims.pop(k)
                return self._skip(row, "perception_slot")
            if newest is None:
                return self._skip(row, "no_capture")
            trigger = self._trigger(newest, t_k)
            if trigger is None:
                reason = "duplicate" if newest.seq in self._sent_ids else "no_trigger"
                return self._skip(row, reason)
            if newest.agent_jpeg is None:
                if not self._warned_no_jpeg:
                    logger.error(
                        f"frame sender: capture {newest.seq} has no agent_jpeg on a call with frames; "
                        "the capturer must pre-encode it (C-12)"
                    )
                    self._warned_no_jpeg = True
                return self._skip(row, "no_agent_jpeg")
            self._mark_sent(newest, t_k, k, trigger)
            row["decided_seq"] = newest.seq
            row["trigger"] = trigger
            return newest

    def _trigger(self, cand: ScreenFrame, t_k: float) -> Optional[FrameTrigger]:
        dup = cand.seq in self._sent_ids
        if self._e4_after is not None:
            if cand.t_req >= self._e4_after - _EPS:
                if not dup:
                    return "E4"
                self._e4_after = self._e4_call = (
                    None  # the live screen is already the newest frame
                )
        if dup:
            return None
        if any(t_from - _EPS <= t_k <= t_to + _EPS for t_from, t_to, _ in self._dense):
            return "dense"
        settle = self.policy.settle_s
        if any(cand.t_req >= t_c + settle - _EPS for t_c in self._completions):
            return "E1"
        if self._last_sent is None or thumbs_differ(
            cand.thumb,
            self._last_sent.thumb,
            mean_gray=self.policy.diff_mean_gray,
            block_max=self.policy.diff_block_max,
            block_px=self.policy.diff_block_px,
            caret_mask=self.policy.caret_mask,
        ):
            # nothing sent yet counts as a change: the agent has not seen the screen at all
            return "E2"
        if (
            self._last_live_sent_t is None
            or t_k - self._last_live_sent_t >= self.policy.heartbeat_s - _EPS
        ):
            return "E3"
        return None

    def _mark_sent(
        self, f: ScreenFrame, t_k: float, k: int, trigger: FrameTrigger
    ) -> None:
        self._sent_ids.add(f.seq)
        same = self._sent_by_sha.get(f.rgb_sha256)
        self._sent_by_sha.setdefault(f.rgb_sha256, f.seq)
        self._decisions[f.seq] = FrameDecision(
            slot=k,
            t_slot=t_k,
            capture_id=f.seq,
            trigger=trigger,
            t_capture=f.t_req,
            t_resp=f.t_resp,
            same_pixels_as=same,
        )
        self._last_sent = f
        self._last_live_sent_t = t_k
        settle = self.policy.settle_s
        self._completions = [
            t_c for t_c in self._completions if f.t_req < t_c + settle - _EPS
        ]
        if self._e4_after is not None and f.t_req >= self._e4_after - _EPS:
            self._e4_after = self._e4_call = None

    def _skip(self, row: dict[str, Any], reason: SkipReason) -> None:
        row["skipped_reason"] = reason
        self._count(reason, 1)
        return None

    def _count(self, reason: str, n: int) -> None:
        self._skipped[reason] = self._skipped.get(reason, 0) + n

    def _capture_gap_ms(self, newest: Optional[ScreenFrame]) -> Optional[float]:
        if newest is None:
            return None
        prev = self._ring.get(newest.seq - 1)
        return _ms(newest.t_req - prev.t_req) if prev is not None else None

    # ================================================================== after the send (adapter)
    def decision_for(self, capture_id: int) -> Optional[FrameDecision]:
        with self._lock:
            return self._decisions.get(capture_id)

    def frame_sent_payload(
        self, f: ScreenFrame, *, t_sent: float, n_bytes: Optional[int] = None
    ) -> dict[str, Any]:
        """The ``frame_sent`` payload of a passive frame chosen by :meth:`decide` (ADAPTER Section 10)."""
        dec = self.decision_for(f.seq)
        if dec is None:
            raise FrameSenderError(f"capture {f.seq} was not chosen by decide()")
        t_capture, t_resp = dec.t_capture, dec.t_resp
        if not (0.0 <= t_sent - t_resp <= MAX_FRAME_AGE_S):
            # the decision may predate the capturer's rebase onto episode_t0 (D10): re-read the ring,
            # then map the stamps through the episode clock
            cur = self._ring.get(f.seq)
            if cur is not None:
                t_capture, t_resp = cur.t_req, cur.t_resp
            if self._rebase is not None and not (0.0 <= t_sent - t_resp <= MAX_FRAME_AGE_S):
                try:
                    t_capture, t_resp = self._rebase(t_capture), self._rebase(t_resp)
                except Exception:  # noqa: BLE001 - an unmappable stamp is reported unknown below
                    pass
        age_ok = 0.0 <= t_sent - t_resp <= MAX_FRAME_AGE_S
        return {
            "capture_id": f.seq,
            "kind": "passive",
            "trigger": dec.trigger,
            "slot": dec.slot,
            "t_slot": dec.t_slot,
            "t_capture": t_capture if age_ok else None,
            "age_ms": _ms(t_sent - t_resp) if age_ok else None,
            "bytes": n_bytes if n_bytes is not None else len(f.agent_jpeg or b""),
            "long_side": self.policy.long_side,
            "jpeg_quality": self.policy.jpeg_quality,  # the record shows the resolution actually sent
            "media_resolution": self.policy.media_resolution,
            "same_pixels_as": dec.same_pixels_as,
            **({} if age_ok else {"age_unknown": True, "t_capture_raw": dec.t_capture}),
        }

    def record_sent(
        self, f: ScreenFrame, t_sent: float, n_bytes: Optional[int] = None
    ) -> dict[str, Any]:
        """Called by the adapter after the video send returned: posts ``frame_sent`` at ``t_sent``, adds the
 capture to the keyframe log and writes the bytes. Returns the payload."""
        payload = self.frame_sent_payload(f, t_sent=t_sent, n_bytes=n_bytes)
        self._post(t_sent, "frame_sent", payload)
        if self._keyframes is not None:
            self._keyframes.add(f, "sent")
        if self._writer is not None and f.agent_jpeg is not None:
            self._writer.put(f"frames/agent/{f.seq:06d}.jpg", f.agent_jpeg, "file")
        return payload

    # ================================================================== record helpers (harness)
    @property
    def last_row(self) -> Optional[dict[str, Any]]:
        """The ``frames`` row of the last decided slot (harness C-13 row)."""
        with self._lock:
            return dict(self._last_row) if self._last_row is not None else None

    def drain_skipped(self) -> dict[str, int]:
        """Skip reason counts since the last drain (``frame_skipped`` row, aggregated per tick)."""
        with self._lock:
            out, self._skipped = self._skipped, {}
            return out

    @property
    def sent_ids(self) -> frozenset[int]:
        with self._lock:
            return frozenset(self._sent_ids)

    @property
    def e4_armed(self) -> bool:
        with self._lock:
            return self._e4_after is not None

    def _post(self, t_mono: float, kind: str, payload: Mapping[str, Any]) -> None:
        if self._sink is not None:
            self._sink.post(t_mono, kind, dict(payload), source=EVENT_SOURCE)


def _ms(seconds: float) -> float:
    return round(seconds * 1000.0, 1)


def _pct(values: list[float], q: float) -> Optional[float]:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(math.ceil(q * len(v))) - 1)]


def cadence_summary(events: Any) -> dict[str, Any]:
    """The passive frame cadence and resolution a record actually sent, from its ``events.jsonl``
 rows (``frame_sent`` and ``frame_skipped``), so a page can say "1 frame per second" from the record.

 ``frames_per_s`` is ``(n - 1) / (t_last - t_first)`` over passive ``frame_sent`` rows; ``slots_sent_frac``
 is the share of decided slots (sent plus every skip reason) that carried a frame. Perception images are
 counted apart. ``long_side``, ``jpeg_quality`` and ``media_resolution`` list every value seen (a record
 written before ``jpeg_quality`` was logged has none).
 """
    ts: list[float] = []
    n_perception = 0
    sizes: set[Any] = set()
    qualities: set[Any] = set()
    media: set[Any] = set()
    skipped: dict[str, int] = {}
    for e in events:
        kind = e.get("kind")
        p = e.get("payload") or {}
        if kind == "frame_skipped":
            for reason, n in (p.get("counts") or {}).items():
                skipped[reason] = skipped.get(reason, 0) + int(n)
            continue
        if kind != "frame_sent":
            continue
        fk = p.get("payload_kind", p.get("kind"))
        if fk != "passive":
            n_perception += 1
            continue
        ts.append(float(e["t_mono"]))
        sizes.add(p.get("long_side"))
        if "jpeg_quality" in p:
            qualities.add(p.get("jpeg_quality"))
        media.add(p.get("media_resolution"))
    ts.sort()
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    span = ts[-1] - ts[0] if len(ts) > 1 else None
    n_skipped = sum(skipped.values())
    slots = len(ts) + n_skipped
    return {
        "frames_sent": len(ts),
        "perception_images": n_perception,
        "t_first": ts[0] if ts else None,
        "t_last": ts[-1] if ts else None,
        "frames_per_s": round((len(ts) - 1) / span, 3) if span else None,
        "interval_s": {
            "median": round(_pct(gaps, 0.5), 3) if gaps else None,
            "p95": round(_pct(gaps, 0.95), 3) if gaps else None,
            "max": round(max(gaps), 3) if gaps else None,
        },
        "slots_decided": slots,
        "slots_sent_frac": round(len(ts) / slots, 3) if slots else None,
        "skipped": dict(sorted(skipped.items())),
        "long_side": sorted(sizes, key=str),
        "jpeg_quality": sorted(qualities, key=str),
        "media_resolution": sorted(media, key=str),
    }


class FirstSentAnchors:
    """Producer of ``pointer_first_sent`` and ``notify_first_sent`` (harness C-13; RV6 #18; METRICS 1.2).

 The loop feeds every drained ``frame_sent`` through:meth:`observe_frame_sent` and the B1 pointer move
 and the notification show through:meth:`set_pointer` /:meth:`set_notify` (with the sham setting and in
 ``s0n``, with the sham's ``would_be_t`` and ``sham=True``). Each anchor is emitted once: the first frame sent to the
 agent whose capture was taken (``t_capture``, the capture's ``t_req``) at or after the completion and
 whose image shows the item. A passive frame always shows the whole screen. A perception image counts
 too (METRICS 1.2 defines t_obs over every frame_sent; CV5, D7) when it is a full-screen ``look`` or
 its payload ``crop_rect`` ``[x, y, w, h]`` contains the item's rect (``set_notify(rect=...)``,
 ``set_pointer(xy=...)``). Frames observed before the completion was known are kept, so the answer
 does not depend on drain order. An anchor set by a perception image says so (``frame_kind``).
 """

    def __init__(self) -> None:
        # (t_capture, capture_seq, t_sent, frame_kind, tool, crop_rect)
        self._frames: list[tuple[float, int, float, str, Any, Any]] = []
        self._pointer: Optional[tuple[str, float, bool]] = None
        self._notify: Optional[tuple[str, float, bool]] = None
        self._pointer_rect: Optional[tuple[float, float, float, float]] = None
        self._notify_rect: Optional[tuple[float, float, float, float]] = None
        self._done: set[str] = set()

    def set_pointer(
        self,
        action_id: str,
        t_completed: float,
        *,
        sham: bool = False,
        xy: Optional[tuple[float, float]] = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        if self._pointer is None:
            self._pointer = (action_id, float(t_completed), sham)
            if xy is not None:
                x, y = float(xy[0]), float(xy[1])
                self._pointer_rect = (x, y, x, y)
        return self._check()

    def set_notify(
        self,
        notify_id: str,
        t_completed: float,
        *,
        sham: bool = False,
        rect: Optional[tuple[float, float, float, float]] = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        """``rect`` is the banner as ``[x0, y0, x1, y1]`` screen pixels, when known."""
        if self._notify is None:
            self._notify = (notify_id, float(t_completed), sham)
            if rect is not None:
                self._notify_rect = tuple(float(v) for v in rect)  # type: ignore[assignment]
        return self._check()

    def observe_frame_sent(
        self, t_sent: float, payload: Mapping[str, Any]
    ) -> list[tuple[str, dict[str, Any]]]:
        """Feed one ``frame_sent`` (its ``t_mono`` is ``t_sent``). Returns ``[(kind, payload), ...]``."""
        fk = payload.get("kind", payload.get("payload_kind"))
        if fk not in ("passive", "perception") or payload.get("t_capture") is None:
            return []
        self._frames.append(
            (
                float(payload["t_capture"]),
                int(payload["capture_id"]),
                float(t_sent),
                str(fk),
                payload.get("tool"),
                payload.get("crop_rect"),
            )
        )
        return self._check()

    @staticmethod
    def _shows(fr: tuple, rect: Optional[tuple[float, float, float, float]]) -> bool:
        _t, _seq, _ts, fk, tool, crop = fr
        if fk == "passive":
            return True
        if crop is None:
            return tool == "look"  # a look image is the full screen
        if rect is None:
            return False
        x, y, w, h = (float(v) for v in crop)
        return x <= rect[0] and y <= rect[1] and rect[2] <= x + w and rect[3] <= y + h

    def _check(self) -> list[tuple[str, dict[str, Any]]]:
        out: list[tuple[str, dict[str, Any]]] = []
        for kind, spec, key, rect in (
            ("pointer_first_sent", self._pointer, "action_id", self._pointer_rect),
            ("notify_first_sent", self._notify, "notify_id", self._notify_rect),
        ):
            if spec is None or kind in self._done:
                continue
            ident, t_done, sham = spec
            hits = [
                fr
                for fr in self._frames
                if fr[0] >= t_done - _EPS and self._shows(fr, rect)
            ]
            if not hits:
                continue
            fr = min(hits, key=lambda fr: (fr[2], fr[1]))
            body: dict[str, Any] = {key: ident, "capture_seq": fr[1], "t_sent": fr[2]}
            if fr[3] != "passive":
                body["frame_kind"] = fr[3]
            if sham:
                body["sham"] = True
            self._done.add(kind)
            out.append((kind, body))
        return out
