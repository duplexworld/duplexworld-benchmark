"""GPT Live frame and turn options of the ``openai`` backend, against a fake websocket (no network).

Covered: ``frame_moments=user_turn_end`` sends no frame after a tool result; ``frame_max_side`` re-encodes a large
JPEG to the long side asked; the history budget (items and bytes) skips frames once spent and an OpenAI
``response_input_buffer_full`` error stops frames; ``silence_rms`` forwards speech and the silence inside a turn,
drops the silence between turns, and ends the turn after ``turn_gap_ms`` of silence; option validation.
"""

from __future__ import annotations

import asyncio
import io
import json

import numpy as np
import pytest
from PIL import Image

from live_bridge.backends.base import AudioOut, TurnEnd
from live_bridge.backends.openai_rt import OpenaiBackend

from .test_openai_frames import Rig, j


def big_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.fromarray((np.random.default_rng(0).random((900, 1600, 3)) * 255).astype("uint8")).save(buf, "JPEG", quality=95)
    return buf.getvalue()


def pcm(level: int, s: float = 0.1) -> bytes:
    return (np.full(int(24000 * s), level, dtype="<i2")).tobytes()


def test_user_turn_end_only_sends_no_frame_after_tool_result():
    rig = Rig(protocol="live", frames="on", frame_moments="user_turn_end")

    async def go():
        await rig.s._responses_event("d1", {"type": "response.output_item.done", "response_id": "r1",
                                            "item": {"type": "function_call", "call_id": "c1", "name": "click",
                                                     "arguments": "{}"}})
        await rig.s._responses_event("d1", {"type": "response.completed", "response": {"id": "r1"}})
        rig.s.feed_frame(j(3))
        rig.s.tool_result("c1", "click", "done")
        await rig.s.handle({"type": "session.input_transcript.delta", "delta": "now save it", "start_ms": 0})
        assert rig.s.check_user_turn(rig.s._user_last + 1.0) is True

    sent = asyncio.run(rig.run(go()))
    kinds = [(e["type"], (e.get("item") or {}).get("type")) for e in sent]
    assert kinds == [("response.item.create", "function_call_output"), ("response.create", None),
                     ("response.item.create", "message")]
    assert [l["moment"] for l in rig.frame_logs()] == ["user_turn_end"]


def test_frame_max_side_reencodes():
    rig = Rig(protocol="live", frames="on", frame_max_side=768, frame_quality=70)
    raw = big_jpeg()
    out = rig.s._shrink(raw)
    im = Image.open(io.BytesIO(out))
    assert max(im.size) == 768 and len(out) < len(raw) / 4
    assert Rig(protocol="live", frames="on").s._shrink(raw) == raw   # off by default


def test_history_item_budget_skips_frames_once_spent():
    rig = Rig(protocol="live", frames="on", frame_item_budget=3)

    async def go():
        for n in range(1, 6):
            rig.s.feed_frame(j(n))
            assert rig.s.send_frames("user_turn_end") is (n <= 3)

    sent = asyncio.run(rig.run(go()))
    assert len(sent) == 3
    skipped = [k for a, k in rig.logs if a and a[0] == "openai_frame_skipped"]
    assert [k["reason"] for k in skipped] == ["history budget", "history budget"]


def test_history_byte_budget_and_buffer_full_error():
    rig = Rig(protocol="live", frames="on", frame_byte_budget=10_000)
    rig.s._hist_add(9_990)          # nearly spent
    rig.s.feed_frame(j(1))
    assert rig.s.send_frames("user_turn_end") is False
    rig2 = Rig(protocol="live", frames="on")
    rig2.s._history_full = True     # what a response_input_buffer_full error sets
    rig2.s.feed_frame(j(1))
    assert rig2.s.send_frames("user_turn_end") is False


def test_silence_gating_and_turn_end():
    rig = Rig(protocol="live", silence_rms=50, turn_gap_ms=300)

    async def go():
        await rig.s.handle({"type": "session.output_audio.delta", "delta": __import__("base64").b64encode(pcm(0)).decode()})
        assert rig.emitted == []                                     # silence before speech: dropped
        for lvl in (2000, 0, 2000):                                 # speech, a pause inside the turn, speech
            await rig.s.handle({"type": "session.output_audio.delta",
                                "delta": __import__("base64").b64encode(pcm(lvl)).decode()})
        assert sum(isinstance(e, AudioOut) for e in rig.emitted) == 3
        watch = asyncio.create_task(rig.s._turn_watch())
        await asyncio.sleep(0.5)
        watch.cancel()
        assert isinstance(rig.emitted[-1], TurnEnd)
        n = len(rig.emitted)
        await rig.s.handle({"type": "session.output_audio.delta", "delta": __import__("base64").b64encode(pcm(0)).decode()})
        assert len(rig.emitted) == n                                 # silence after the turn: dropped

    asyncio.run(go())
    assert rig.s.counts["silence_dropped_bytes"] == 2 * len(pcm(0))


def test_options_validation():
    with pytest.raises(ValueError, match="frame_moments"):
        OpenaiBackend(protocol="live", frame_moments="always")
    b = OpenaiBackend(protocol="live", frame_moments="user_turn_end")
    assert b.frame_moments == {"user_turn_end"} and b.silence_rms == 0 and b.frame_item_budget == 0
    assert OpenaiBackend(protocol="realtime").frame_moments == {"user_turn_end", "tool_result"}


def test_stall_watchdog_fails_the_session_once():
    rig = Rig(protocol="live", stall_s=0.3)
    failed = []

    async def fail(reason):
        failed.append(reason)

    rig.s.fail = fail

    async def go():
        await rig.s._responses_event("d1", {"type": "response.created", "response": {"id": "r1"}})
        watch = asyncio.create_task(rig.s._turn_watch())
        await asyncio.sleep(0.6)
        assert watch.done()                                   # the watchdog fired and stopped
        assert len(failed) == 1 and "stall_s" in failed[0]

    asyncio.run(go())
    assert rig.s.counts["stalls"] == 1


def test_stall_watchdog_quiet_when_the_response_completes_or_is_off():
    for opts, complete in (({"stall_s": 0.3}, True), ({}, False)):
        rig = Rig(protocol="live", **opts)
        failed = []

        async def fail(reason):
            failed.append(reason)

        rig.s.fail = fail

        async def go():
            await rig.s._responses_event("d1", {"type": "response.created", "response": {"id": "r1"}})
            if complete:
                await rig.s._responses_event("d1", {"type": "response.completed", "response": {"id": "r1"}})
            watch = asyncio.create_task(rig.s._turn_watch())
            await asyncio.sleep(0.6)
            watch.cancel()

        asyncio.run(go())
        assert failed == []


def test_stall_watchdog_ignores_progress_events():
    rig = Rig(protocol="live", stall_s=0.4)
    failed = []

    async def fail(reason):
        failed.append(reason)

    rig.s.fail = fail

    async def go():
        await rig.s._responses_event("d1", {"type": "response.created", "response": {"id": "r1"}})
        watch = asyncio.create_task(rig.s._turn_watch())
        for _ in range(8):                       # keep-alive style events, no output
            await rig.s._responses_event("d1", {"type": "response.in_progress", "response": {"id": "r1"}})
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.1)
        watch.cancel()

    asyncio.run(go())
    assert len(failed) == 1 and rig.s.counts["backend_event:response.in_progress"] == 8
