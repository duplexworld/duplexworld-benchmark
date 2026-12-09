"""Inline image parts of a tool response reach the backend, offline, no network.

Before this, ``BridgeSession._on_tool_response`` passed only ``json.dumps(response)`` to the backend, so CUW zoom's
crop (a functionResponse ``parts[].inlineData``, delivery path F) never reached a bridge model. Covered: a step
backend gets the crop as a frame (``_unit_frames`` / ``_last_frame``) before ``tool_result``; a streaming backend gets
it through ``feed_tool_image`` when it has one, else ``feed_frame``; non-image parts are ignored; the openai backend
sends the crop right after the tool's output at ``tool_image_detail``, even with ``frame_moments=user_turn_end``,
and counts it against the history budget.
"""

from __future__ import annotations

import asyncio
import base64
import io

from PIL import Image

from live_bridge.server import BridgeSession, Pending, Stats

from .test_openai_frames import Rig


def jpeg(color=(200, 10, 10)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 32), color).save(buf, "JPEG")
    return buf.getvalue()


class Recorder:
    def __init__(self, tool_image: bool):
        self.calls: list[tuple] = []
        if tool_image:
            self.feed_tool_image = lambda j: self.calls.append(("tool_image", j))

    def feed_frame(self, j):
        self.calls.append(("frame", j))

    def tool_result(self, call_id, name, result):
        self.calls.append(("result", call_id, name, result))


def session(stream=None, backend=None) -> BridgeSession:
    s = BridgeSession.__new__(BridgeSession)
    s.stats = Stats()
    s.logs = []
    s.log = lambda kind, **f: s.logs.append((kind, f))
    s._pending = {"z1": Pending("front", "zoom", backend_call_id="c1")}
    s.stream, s.backend = stream, backend
    s._unit_frames, s._last_frame, s._last_frame_t = [], None, 0.0
    s._frame_event = asyncio.Event()
    return s


def fr(img: bytes, extra_parts=()) -> dict:
    return {"id": "z1", "name": "zoom", "response": {"output": {"status": "ok", "frame": 7}},
            "parts": [*extra_parts, {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(img).decode()}}]}


def test_step_backend_gets_crop_as_frame_before_result():
    img, b = jpeg(), Recorder(tool_image=False)
    s = session(backend=b)
    order = []
    b.tool_result = lambda *a: order.append(("result", list(s._unit_frames)))
    s._on_tool_response(fr(img, extra_parts=[{"text": "not an image"}]))
    assert order == [("result", [img])]          # the crop was in the step frames when the result arrived
    assert s._last_frame == img and s.stats.tool_images == 1 and s.stats.frames_in == 1
    assert any(k == "frame_in" and f.get("tool") == "zoom" for k, f in s.logs)


def test_stream_backend_feed_tool_image_preferred():
    img, st = jpeg(), Recorder(tool_image=True)
    session(stream=st)._on_tool_response(fr(img))
    assert [c[0] for c in st.calls] == ["tool_image", "result"] and st.calls[0][1] == img


def test_stream_backend_without_tool_image_uses_feed_frame():
    img, st = jpeg(), Recorder(tool_image=False)
    session(stream=st)._on_tool_response(fr(img))
    assert [c[0] for c in st.calls] == ["frame", "result"]


def test_openai_live_sends_crop_after_output_even_at_turn_end_only():
    rig = Rig(protocol="live", frames="on", frame_moments="user_turn_end", tool_image_detail="high", frame_item_budget=5)

    async def go():
        await rig.s._responses_event("d1", {"type": "response.output_item.done", "response_id": "r1",
                                            "item": {"type": "function_call", "call_id": "c1", "name": "zoom",
                                                     "arguments": "{}"}})
        await rig.s._responses_event("d1", {"type": "response.completed", "response": {"id": "r1"}})
        rig.s.feed_frame(b"\xff\xd8screen")       # a screen frame: not sent at a tool result under user_turn_end
        rig.s.feed_tool_image(b"\xff\xd8crop")
        rig.s.tool_result("c1", "zoom", '{"output": {"status": "ok"}}')

    sent = asyncio.run(rig.run(go()))
    assert [(e["type"], (e.get("item") or {}).get("type")) for e in sent] == [
        ("response.item.create", "function_call_output"), ("response.item.create", "message"), ("response.create", None)]
    part = sent[1]["item"]["content"][0]
    assert part["detail"] == "high" and part["image_url"].endswith(base64.b64encode(b"\xff\xd8crop").decode())
    assert rig.s.counts["tool_images_sent"] == 1 and rig.s._hist_items == 3   # call, output, crop


def test_openai_tool_image_respects_budget():
    rig = Rig(protocol="live", frames="on", frame_item_budget=1)
    rig.s._hist_add(10)               # the budget is spent
    rig.s.feed_tool_image(b"\xff\xd8crop")
    rig.s._send_tool_images()
    assert rig.s.counts.get("tool_images_sent") is None and rig.s.counts["tool_images_over_budget"] == 1


def test_step_backend_tool_image_hook_pins_crop_not_a_frame():
    img = jpeg()

    class Hooked(Recorder):
        def tool_image(self, j, name):
            self.calls.append(("tool_image_hook", j, name))

    b = Hooked(tool_image=False)
    s = session(backend=b)
    s._on_tool_response(fr(img))
    assert [c[0] for c in b.calls] == ["tool_image_hook", "result"] and b.calls[0][2] == "zoom"
    assert s._unit_frames == [] and s._last_frame is None and s.stats.tool_images == 1
    assert any(k == "frame_in" and f.get("hook") == "tool_image" for k, f in s.logs)
