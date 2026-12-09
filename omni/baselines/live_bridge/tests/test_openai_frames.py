"""Screen frames for the ``openai`` backend, against a fake websocket (no network, no key, no cost).

A fake websocket records every JSON event the session would send. Covered: frames off sends nothing and leaves
the Realtime session config unchanged; the exact events for both protocols at both moments (user turn end and
after a tool result, before ``response.create``); only the newest frame is sent; a frame that arrives during a
response waits for the next moment; a frame is not sent twice; option validation; Realtime image tokens as IMAGE.
"""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

from live_bridge.backends.base import Usage
from live_bridge.backends.openai_rt import OpenaiBackend


class FakeWS:
    def __init__(self):
        self.sent: list[dict] = []

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def close(self):
        pass


def j(n: int) -> bytes:
    return b"\xff\xd8jpeg-" + bytes([n]) * 5


def uri(b: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(b).decode("ascii")


class Rig:
    def __init__(self, **opts):
        self.logs: list[tuple] = []
        self.emitted: list = []
        self.backend = OpenaiBackend(**opts)
        self.s = self.backend.open_session(lambda *a, **k: self.logs.append((a, k)))
        self.s.ws = FakeWS()
        self.s.emit = self._emit

    async def _emit(self, evs):
        self.emitted += evs

    async def run(self, coro):
        task = asyncio.create_task(self.s._sender())
        await coro
        await asyncio.sleep(0)
        self.s._out.put_nowait(None)
        await task
        return self.s.ws.sent

    def frame_logs(self):
        return [k for a, k in self.logs if a and a[0] == "openai_frame_sent"]


def realtime_turn(rig: Rig):
    async def go():
        await rig.s.handle({"type": "input_audio_buffer.speech_stopped", "audio_start_ms": 10})
    return go()


def test_off_by_default_sends_nothing_and_keeps_session_config():
    rig = Rig(protocol="realtime")
    rig.s.feed_frame(j(1))
    assert rig.s._unsent == type(rig.s._unsent)(maxlen=1) and rig.s.counts["frames_in"] == 0
    sent = asyncio.run(rig.run(rig.s.handle({"type": "input_audio_buffer.speech_stopped"})))
    assert sent == []
    cfg = rig.s.config_event("p", [])
    assert cfg["session"]["audio"]["input"]["turn_detection"] == {"type": "server_vad"}
    rig.s.tool_result("c1", "t", "ok")
    assert rig.frame_logs() == []


def test_realtime_user_turn_end_event_shape():
    rig = Rig(protocol="realtime", frames="on", frame_detail="high")
    assert rig.s.config_event("p", [])["session"]["audio"]["input"]["turn_detection"] == \
        {"type": "server_vad", "create_response": False}
    rig.s.feed_frame(j(1))
    sent = asyncio.run(rig.run(realtime_turn(rig)))
    assert sent == [
        {"type": "conversation.item.create",
         "item": {"type": "message", "role": "user",
                  "content": [{"type": "input_image", "detail": "high", "image_url": uri(j(1))}]}},
        {"type": "response.create"},
    ]
    (log,) = rig.frame_logs()
    assert (log["seq"], log["bytes"], log["detail"], log["protocol"], log["moment"]) == \
        (1, len(j(1)), "high", "realtime", "user_turn_end")


def test_realtime_after_tool_result_before_response_create():
    rig = Rig(protocol="realtime", frames="on")

    async def go():
        await rig.s._tool_call("r1", "c1", "click", "{}")
        await rig.s.handle({"type": "response.done", "response": {"id": "r1", "status": "completed"}})
        rig.s.feed_frame(j(2))
        rig.s.tool_result("c1", "click", "done")

    sent = asyncio.run(rig.run(go()))
    assert [e["type"] for e in sent] == ["conversation.item.create", "conversation.item.create", "response.create"]
    assert sent[0]["item"] == {"type": "function_call_output", "call_id": "c1", "output": "done"}
    assert sent[1]["item"]["content"] == [{"type": "input_image", "detail": "low", "image_url": uri(j(2))}]
    assert rig.frame_logs()[0]["moment"] == "tool_result"


def test_live_tool_result_event_shape_and_order():
    rig = Rig(protocol="live", frames="on", frame_detail="auto")

    async def go():
        await rig.s._responses_event("d1", {"type": "response.output_item.done", "response_id": "r1",
                                            "item": {"type": "function_call", "call_id": "c1", "name": "click",
                                                     "arguments": "{}"}})
        await rig.s._responses_event("d1", {"type": "response.completed", "response": {"id": "r1"}})
        rig.s.feed_frame(j(3))
        rig.s.tool_result("c1", "click", "done")

    sent = asyncio.run(rig.run(go()))
    assert sent == [
        {"type": "response.item.create", "item": {"type": "function_call_output", "call_id": "c1", "output": "done"}},
        {"type": "response.item.create",
         "item": {"type": "message", "role": "user",
                  "content": [{"type": "input_image", "detail": "auto", "image_url": uri(j(3))}]}},
        {"type": "response.create"},
    ]
    assert rig.frame_logs()[0]["protocol"] == "live"


def test_live_user_turn_end_after_transcript_gap():
    rig = Rig(protocol="live", frames="on", user_turn_gap_ms=500)

    async def go():
        rig.s.feed_frame(j(4))
        await rig.s.handle({"type": "session.input_transcript.delta", "delta": "open the file", "start_ms": 0})
        assert rig.s.check_user_turn(rig.s._user_last + 0.2) is False   # still inside the gap
        assert rig.s.check_user_turn(rig.s._user_last + 0.6) is True
        assert rig.s.check_user_turn(rig.s._user_last + 5) is False      # once per turn

    sent = asyncio.run(rig.run(go()))
    assert len(sent) == 1 and sent[0]["type"] == "response.item.create"
    assert sent[0]["item"]["content"][0]["type"] == "input_image"
    assert rig.frame_logs()[0]["moment"] == "user_turn_end"


def test_only_newest_frame_sent_and_arrival_during_response_waits():
    rig = Rig(protocol="realtime", frames="on")

    async def go():
        for n in (1, 2, 3):          # three frames before the turn ends: only the newest goes
            rig.s.feed_frame(j(n))
        await rig.s.handle({"type": "input_audio_buffer.speech_stopped"})
        rig.s.feed_frame(j(4))        # arrives while the model is answering: nothing is sent for it
        await rig.s.handle({"type": "response.output_audio.delta", "response_id": "r1", "delta": ""})
        await asyncio.sleep(0)
        await rig.s.handle({"type": "input_audio_buffer.speech_stopped"})   # the next moment takes it
        await rig.s.handle({"type": "input_audio_buffer.speech_stopped"})   # no new frame: no image, not twice

    sent = asyncio.run(rig.run(go()))
    images = [e["item"]["content"][0]["image_url"] for e in sent if e["type"] == "conversation.item.create"]
    assert images == [uri(j(3)), uri(j(4))]
    assert [l["seq"] for l in rig.frame_logs()] == [3, 4]
    assert sum(e["type"] == "response.create" for e in sent) == 3


def test_max_frames_per_send_keeps_newest_n_in_order():
    rig = Rig(protocol="realtime", frames="on", max_frames_per_send=2)
    for n in (1, 2, 3):
        rig.s.feed_frame(j(n))
    sent = asyncio.run(rig.run(realtime_turn(rig)))
    parts = sent[0]["item"]["content"]
    assert [p["image_url"] for p in parts] == [uri(j(2)), uri(j(3))]


def test_realtime_image_tokens_become_image_usage():
    rig = Rig(protocol="realtime", frames="on")
    usage = {"input_tokens": 900, "output_tokens": 20,
             "input_token_details": {"text_tokens": 300, "audio_tokens": 100, "image_tokens": 500, "cached_tokens": 0},
             "output_token_details": {"text_tokens": 20, "audio_tokens": 0}}
    asyncio.run(rig.run(rig.s.handle({"type": "response.done", "response": {"id": "r9", "status": "completed",
                                                                             "usage": usage}})))
    (u,) = [e for e in rig.emitted if isinstance(e, Usage)]
    assert u.prompt == {"TEXT": 300, "AUDIO": 100, "IMAGE": 500}


def test_option_validation():
    for bad in ({"frame_detail": "ultra"}, {"max_frames_per_send": 0}, {"frames": "maybe"}):
        with pytest.raises(ValueError):
            OpenaiBackend(**bad)
    assert OpenaiBackend(frames="on").frames and not OpenaiBackend().frames
