# UserFrameSelector and sanitize_for_user, the harness side of the user's inputs (harness C-14; USER_SIM 4.2, 6.2)
"""What the simulated user receives from the harness besides the ``TriggerView`` (harness C-14).

- ``sanitize_for_user(chunk_a)`` (USER_SIM 4.2): a NEW ``AssistantMessage`` with only ``role``,
 ``content`` (the transcript released with played audio, G26), ``contains_speech``, ``chunk_id``,
 ``is_final_chunk``, ``timestamp`` and ``is_audio=False``. Everything else is left at its default,
 so ``raw_data`` (the TickResult dump with tool calls, results and provider events, including the
 unreleased output transcript), ``tool_calls``, ``utterance_ids``, ``usage``, ``cost``,
 ``audio_content``, ``audio_script_gold`` and ``turn_taking_action`` never reach the user. The input
 chunk is not mutated: the stored ``Tick.agent_chunk`` keeps ``raw_data`` for tau2 metrics.
- ``UserFrameSelector.select(t0)`` (USER_SIM 6.2): one ``UserFrame`` per 2.0 s slot of the episode
 clock, the newest ring capture above the ring floor with ``t_capture < t_slot``. The mask,
 downscale and JPEG encode already happened on the capturer thread, so the loop only selects and
 compares two masked 256x144 gray thumbnails with the E2 rule (no encode or decode, I-10).

``CalcFullDuplexOrchestrator`` (``orchestrator/calc_orchestrator.py``) re-exports both names, where
harness C-14 and USER_SIM Section 2 place them.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Optional

import numpy as np

from tau2.data_model.audio import AudioEncoding
from tau2.data_model.message import AssistantMessage
from tau2.domains.calc.screen import frames_differ

# the harness builds the user's frames as the shared UserFrame type (tau2.desktop.types)
from tau2.desktop.types import UserFrame

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig, UserFeedCfg
    from tau2.domains.calc.interfaces import ArtifactWriter
    from tau2.domains.calc.screen import FrameRing, ScreenFrame

__all__ = [
    "UserFrame",
    "UserFrameSelector",
    "sanitize_for_user",
    "agent_chunk_peak",
    "SANITIZED_FIELDS",
    "USER_FRAMES_DIR",
]

USER_FRAMES_DIR = "frames/user"
# USER_SIM 4.2: the only fields the user-side chunk carries (is_audio is forced False)
SANITIZED_FIELDS: tuple[str, ...] = (
    "role",
    "content",
    "contains_speech",
    "chunk_id",
    "is_final_chunk",
    "timestamp",
    "is_audio",
)


def agent_chunk_peak(chunk_a: AssistantMessage) -> Optional[int]:
    """The largest absolute PCM16 sample of the chunk's played audio, or None when it carries no PCM16 audio."""
    b64 = chunk_a.audio_content
    fmt = chunk_a.audio_format
    if not b64 or fmt is None or getattr(fmt, "encoding", None) != AudioEncoding.PCM_S16LE:
        return None
    try:
        pcm = base64.b64decode(b64)
    except (ValueError, TypeError):
        return None
    if len(pcm) < 2:
        return 0
    samples = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype="<i2")
    return int(np.abs(samples.astype(np.int32)).max())


def sanitize_for_user(
    chunk_a: Optional[AssistantMessage],
    *,
    speech_peak: Optional[int] = None,
) -> Optional[AssistantMessage]:
    """The user-side copy of an agent chunk (harness C-14; USER_SIM 4.2). None stays None.

 ``speech_peak`` (``user_feed.agent_speech_peak``): the chunk counts as speech for the user only when its
 played audio peaks at this PCM16 level or above, so the agent's near-silent tail (peaks 10 to 286 of 32767
 on Gemini) no longer holds the user's turn. None keeps the chunk's own flag (any played audio counts). The
 gate only ever turns speech off; a chunk without PCM16 audio keeps its flag.

 Raises:
 TypeError: ``chunk_a`` is not an ``AssistantMessage``.
 """
    if chunk_a is None:
        return None
    if not isinstance(chunk_a, AssistantMessage):
        raise TypeError(
            f"sanitize_for_user expects an AssistantMessage, got {type(chunk_a).__name__}"
        )
    speech = chunk_a.contains_speech
    if speech and speech_peak is not None:
        peak = agent_chunk_peak(chunk_a)
        if peak is not None and peak < speech_peak:
            speech = False
    return AssistantMessage(
        role="assistant",
        content=chunk_a.content,
        contains_speech=speech,
        chunk_id=chunk_a.chunk_id,
        is_final_chunk=chunk_a.is_final_chunk,
        timestamp=chunk_a.timestamp,
        is_audio=False,
    )


class UserFrameSelector:
    """One masked user frame per ``user_feed.period_s`` slot (harness C-14; USER_SIM 6.2).

 Slots are ``t_slot = k * period_s`` (k = 0, 1,...) on the episode clock. ``select(t0)`` returns
 one frame for every slot with ``t_slot <= t0`` not yet selected, oldest first (normally zero or
 one per 200 ms tick; more only after a stall). Each is the newest ring capture above the floor
 with ``t_capture < t_slot``, where ``t_capture`` is the capture's ``t_resp`` (the time it existed
 for the harness). A slot with no such capture yields nothing. ``changed_vs_prev`` applies the V0
 E2 rule to the masked thumbnails of this and the previously selected frame (False for the first,
 and for a slot that re-selects the same capture).

 Args:
 ring: the episode's ``FrameRing``.
 period_s: ``user_feed.period_s`` (2.0).
 writer: optional ``ArtifactWriter``; with ``save_user_frames`` each selected capture's JPEG is
 written once to ``frames/user/<seq>.jpg`` (the exact bytes the user received).
 """

    def __init__(
        self,
        ring: "FrameRing",
        *,
        period_s: float = 2.0,
        writer: Optional["ArtifactWriter"] = None,
        save_user_frames: bool = False,
    ) -> None:
        if period_s <= 0:
            raise ValueError("user_feed.period_s must be > 0")
        self._ring = ring
        self._period = float(period_s)
        self._writer = writer
        self._save = bool(save_user_frames)
        self._next_k = 0
        self._prev: Optional["ScreenFrame"] = None
        self._saved: set[int] = set()
        self._last: Optional[UserFrame] = None

    @classmethod
    def from_config(
        cls,
        ring: "FrameRing",
        cfg: "CalcConfig",
        *,
        writer: Optional["ArtifactWriter"] = None,
    ) -> "UserFrameSelector":
        feed: "UserFeedCfg" = cfg.calc.user_feed
        return cls(
            ring,
            period_s=feed.period_s,
            writer=writer,
            save_user_frames=cfg.calc.logging.save_user_frames,
        )

    @property
    def last_selected(self) -> Optional[UserFrame]:
        """The most recent frame handed to the user (``ticks.jsonl`` ``user.frame_seq``)."""
        return self._last

    def next_slot(self) -> float:
        """The next slot boundary not yet selected."""
        return self._next_k * self._period

    def select(self, t0: float) -> tuple[UserFrame, ...]:
        """Loop, S2: the user frames due at ``t0`` (evidence cutoff: ``t_capture < t_slot <= t0``)."""
        out: list[UserFrame] = []
        while self._next_k * self._period <= t0:
            t_slot = self._next_k * self._period
            self._next_k += 1
            f = self._ring.newest_before(t_slot)
            if f is None:
                continue
            prev = self._prev
            changed = (
                prev is not None
                and prev.seq != f.seq
                and frames_differ(prev.user_thumb, f.user_thumb)
            )
            uf = UserFrame(
                seq=f.seq, t_capture=f.t_resp, jpeg=f.user_jpeg, changed_vs_prev=changed
            )
            self._prev = f
            self._last = uf
            out.append(uf)
            if self._save and self._writer is not None and f.seq not in self._saved:
                self._saved.add(f.seq)
                self._writer.put(f"{USER_FRAMES_DIR}/{f.seq}.jpg", f.user_jpeg, "file")
        return tuple(out)
