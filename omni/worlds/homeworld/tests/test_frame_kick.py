# latency: a tool result wakes the 1 fps frame stream at once, for a bridge model only.
"""Offline, nothing billed: a stub with the frame helpers of the runtime class (no session, no renderer)."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from homeworld.runtime.episode import HomeEpisode, mark_after_tool


class Clock:
    async def sleep(self, s):
        await asyncio.sleep(s)


class Stub:
    _sleep_or_kick = HomeEpisode._sleep_or_kick
    kick_frame = HomeEpisode.kick_frame

    def __init__(self, bridge):
        self.clock = Clock()
        self.session = SimpleNamespace(images_as_video=bridge, route=SimpleNamespace(model="gpt-live-1-azastra-medium"))


def test_a_tool_result_ends_the_frame_wait_for_a_bridge_model():
    async def go():
        s = Stub(bridge=True)
        t0 = time.monotonic()
        task = asyncio.ensure_future(s._sleep_or_kick(1.0))
        await asyncio.sleep(0.05)
        s.kick_frame()
        assert await task is True
        return time.monotonic() - t0
    assert asyncio.run(go()) < 0.3


def test_no_kick_for_a_video_model_the_plain_sleep():
    async def go():
        s = Stub(bridge=False)
        s.kick_frame()                       # ignored: Gemini keeps its plain 1 fps stream
        t0 = time.monotonic()
        assert await s._sleep_or_kick(0.2) is False
        return time.monotonic() - t0
    assert asyncio.run(go()) >= 0.19


def test_other_bridge_models_keep_the_plain_stream_and_the_mark_is_a_comment():
    s = Stub(bridge=True)
    if hasattr(s, "cfg"):
        s.cfg = SimpleNamespace(model="qwen3omni-bf16-orfish")
    else:
        s.session.route = SimpleNamespace(model="qwen3omni-bf16-orfish")
    s.kick_frame()
    assert not s.__dict__.get("frame_kicks")
    j = b"\xff\xd8" + b"\x00" * 10 + b"\xff\xd9"
    m = mark_after_tool(j)
    assert m[:2] == b"\xff\xd8" and b"duplexworld:after_tool" in m[:64] and m.endswith(j[2:])
