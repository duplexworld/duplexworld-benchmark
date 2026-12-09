"""DuplexOmni System 2 on an Azure brain: backend events, the S2 runtime, tool loop, stop rules. Fakes only, no network."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import threading

import pytest

from live_bridge.backends.base import STEP_BYTES, Delegate, ToBrain
from live_bridge.backends.duplexomni import DuplexomniBackend, compose_system_prompt
from live_bridge.backends import duplexomni_brain as db
from live_bridge.brain import BrainReply

SILENCE = b"\x00" * STEP_BYTES


def _jpeg(w=1280, h=720) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), (40, 90, 160)).save(buf, format="JPEG")
    return buf.getvalue()


class FakeHttp:
    def __init__(self, replies):
        self.replies = list(replies)

    def health(self):
        return {"ok": True}

    def clear(self, sid):
        pass

    def chat(self, payload):
        return self.replies.pop(0) if self.replies else "{}"

    def audio_stream(self, sid, on_blob, stop: threading.Event, ready: threading.Event):
        ready.set()
        stop.wait()


class Host:
    def __init__(self, tool_delay=0.0):
        self.logs, self.calls, self.tool_delay = [], [], tool_delay
        self.frame = _jpeg(64, 48)

    def log(self, kind, **f):
        self.logs.append((kind, f))

    def latest_frame(self):
        return self.frame

    async def call_tool(self, name, args, timeout_s):
        self.calls.append((name, args))
        await asyncio.sleep(self.tool_delay)
        png = base64.b64encode(_jpeg(8, 8)).decode()
        return {"id": "x", "name": name, "response": {"ok": 1},
                "parts": [{"inlineData": {"mimeType": "image/jpeg", "data": png}}]}


class FakeBrain:
    label = "fake"

    def __init__(self, scripts, delay=0.0):
        self.scripts, self.delay, self.requests = list(scripts), delay, []

    async def create(self, **kw):
        self.requests.append(kw)
        await asyncio.sleep(self.delay)
        text, calls = self.scripts.pop(0)
        calls = [{"type": "function_call", "call_id": f"c{len(self.requests)}", "name": n, "arguments": json.dumps(a)}
                 for n, a in calls]
        return BrainReply([], text, calls, 1, 0, 1, 0, 0.0, 0.0)


TOOLS = [{"type": "function", "function": {"name": "click", "description": "d", "parameters": {"type": "object"}}}]


def _rt(scripts, delay=0.0, tool_delay=0.0):
    backend = DuplexomniBackend(http=FakeHttp([]), seed=0, brain="on")
    host = Host(tool_delay)
    brain = FakeBrain(scripts, delay)
    rt = backend.make_brain(host=host, brain=brain, system_prompt="Scenario rules.", tools=TOOLS)
    return backend, host, brain, rt


def test_prompts_and_options():
    assert compose_system_prompt("Role X", "session") == "Role X"
    assert "back-end assistant" in compose_system_prompt("Role X", "bridge")
    d = DuplexomniBackend(http=FakeHttp([]), brain="on")
    assert d.prompt_mode == "session" and d.brain_wanted() and d.brain_default_effort == "none"
    assert DuplexomniBackend(http=FakeHttp([]), brain="off").prompt_mode == "bridge"
    assert not DuplexomniBackend(http=FakeHttp([])).brain_wanted()


def test_s2_prompt_verbatim_then_session():
    ins = db.s2_instructions("Scenario rules.")
    assert ins.startswith("你是指导 System 1 说话的 System 2，当前场景是视频通话")
    assert ins.endswith("Scenario rules.")
    assert db.extract_commands("x【a】y【b c】【】z 【open") == ["【a】", "【b c】", "【】"]


def _run_steps(replies, brain="on", n=8, frame=True):
    http = FakeHttp(replies)
    b = DuplexomniBackend(http=http, seed=0, brain=brain)
    b.start("Role", [])
    events = []
    try:
        for _ in range(n):
            events += b.step(SILENCE, [_jpeg()] if frame else [])
    finally:
        b.close()
    return b, events


def test_brain_on_emits_tobrain_and_clears_context():
    think = json.dumps({"asr": "hello there", "tts": "", "tts_control": "", "system2_control": "[THINK]"})
    b, ev = _run_steps(["{}", json.dumps({"asr": "open it", "tts": "", "system2_control": ""}), think,
                        json.dumps({"asr": "more", "system2_control": "[THINK]"})])
    tb = [e for e in ev if isinstance(e, ToBrain)]
    assert not [e for e in ev if isinstance(e, Delegate)]
    assert tb[0].payload["kind"] == "think" and tb[0].payload["context"] == "[User]: open ithello there"  # same speaker: plain concatenation
    assert tb[1].payload["context"] == "[User]: more"          # buffer was emptied at the first THINK
    assert len(tb[0].payload["frames"]) >= 1 and tb[0].payload["frames"][0][:2] == b"\xff\xd8"


def test_wait_keeps_queue_and_brain_off_is_old_behaviour():
    wait = json.dumps({"system2_control": "[WAIT]"})
    b = DuplexomniBackend(http=FakeHttp([wait]), seed=0, brain="on")
    b.start("Role", [])
    b.push_s2_command("【keep】")
    b._next_s2_slice = 99
    ev = b.step(SILENCE, [])
    assert any(isinstance(e, ToBrain) and e.payload["kind"] == "wait" for e in ev)
    assert list(b._s2_queue) == ["【keep】"]
    b.close()
    # brain off: Delegate and a WAIT that clears the queue
    off = DuplexomniBackend(http=FakeHttp([wait]), seed=0, brain="off")
    off.start("Role", [])
    off.inject_backend_text("one two")
    off._next_s2_slice = 99
    off.step(SILENCE, [])
    assert not off._s2_queue
    off.close()


def test_gap_rule_one_phrase_per_slice_and_gap():
    b = DuplexomniBackend(http=FakeHttp([]), seed=0, brain="on")
    b.start("Role", [])
    for p in ("【a】", "【b】"):
        b.push_s2_command(p)
    out = []
    for _ in range(6):
        b.step(SILENCE, [])
    assert b.s2_delivered == 2 and b._slice == 12          # two slices per 1.0 s step
    gaps = [r["slice"] for r in b.replies if r["from_s2"]]
    assert gaps[1] - gaps[0] >= 1.04                       # >= 0.5 s / 0.48 s
    b.close()


def test_s2_ring_every_fourth_slice_720_q95():
    b, _ = _run_steps([], n=4)
    assert 1 <= len(b._s2_ring) <= 2 + 1
    from PIL import Image
    im = Image.open(io.BytesIO(b._s2_ring[0]))
    assert im.size == (720, 405)   # upstream's _resize_frame sets the width to 720 for a landscape frame (SV8:~545)


def test_think_pushes_phrases_and_tool_loop():
    async def go():
        backend, host, brain, rt = _rt([("【one】 ignored 【two】", [("click", {"x": 1})]), ("【three】", [])])
        rt.start()
        rt.on_backend_event({"kind": "think", "context": "[User]: hi", "frames": [_jpeg(32, 32)] * 3})
        await asyncio.sleep(0.3)
        assert list(backend._s2_queue) == ["【one】", "【two】", "【three】"]   # queued as each reply arrived
        assert host.calls == [("click", {"x": 1})]
        r1, r2 = brain.requests
        assert r1["instructions"].endswith("Scenario rules.") and r1["effort"] == "default"
        assert r1["max_output_tokens"] == 2048 and r1["tools"][0]["name"] == "click"
        imgs1 = [p for it in r1["input"] if isinstance(it.get("content"), list) for p in it["content"]
                 if p["type"] == "input_image"]
        assert len(imgs1) == 3 and r1["input"][-1]["content"][-1]["text"] == db.S2_FRAMES_LINE
        types2 = [it.get("type") or it["role"] for it in r2["input"]]
        # context, assistant text, call, output, tool image, newest frame; the 3 buffered frames are not resent
        assert types2 == ["user", "assistant", "function_call", "function_call_output", "user", "user"]
        # history: text/call items only, no images
        assert not any(isinstance(it.get("content"), list) and any(p["type"] == "input_image" for p in it["content"])
                       for it in rt.history)
        assert [it.get("type") or it["role"] for it in rt.history] == [
            "user", "assistant", "function_call", "function_call_output", "assistant"]
        s = rt.summary()
        assert s["thinks"] == 1 and s["s2_requests"] == 2 and s["brain_tool_calls"] == 1 and s["phrases_queued"] == 3
        await rt.close()
    asyncio.run(go())


def test_wait_stops_running_s2_after_grace_and_keeps_queue(monkeypatch):
    monkeypatch.setattr(db, "STOP_GRACE_S", 0.1)

    async def go():
        backend, host, brain, rt = _rt([("【late】", [])], delay=5.0)
        backend.push_s2_command("【queued】")
        rt.start()
        rt.on_backend_event({"kind": "think", "context": "[User]: hi", "frames": []})
        await asyncio.sleep(0.05)
        rt.on_backend_event({"kind": "wait"})
        await asyncio.sleep(0.4)
        assert rt.stats["cancellations"] == 1 and not rt.is_thinking
        assert list(backend._s2_queue) == ["【queued】"]
        assert rt.history == [{"role": "user", "content": "[User]: hi"}]
        await rt.close()
    asyncio.run(go())


def test_reply_after_stop_flag_is_dropped_and_new_think_starts_new_task(monkeypatch):
    monkeypatch.setattr(db, "STOP_GRACE_S", 1.0)

    async def go():
        backend, host, brain, rt = _rt([("【old】", []), ("【new】", [])], delay=0.2)
        rt.start()
        rt.on_backend_event({"kind": "think", "context": "[User]: a", "frames": []})
        await asyncio.sleep(0.05)
        rt.on_backend_event({"kind": "think", "context": "[User]: b", "frames": []})
        await asyncio.sleep(0.8)
        assert list(backend._s2_queue) == ["【new】"]
        assert rt.stats["replies_dropped_after_stop"] == 1 and rt.stats["cancellations"] == 0
        assert [h["content"] for h in rt.history if h["role"] == "user"] == ["[User]: a", "[User]: b"]
        await rt.close()
    asyncio.run(go())


def test_tool_in_flight_finishes_when_cancelled_and_result_is_dropped(monkeypatch):
    monkeypatch.setattr(db, "STOP_GRACE_S", 0.05)

    async def go():
        backend, host, brain, rt = _rt([("【x】", [("click", {})])], tool_delay=0.3)
        rt.start()
        rt.on_backend_event({"kind": "think", "context": "[User]: a", "frames": []})
        await asyncio.sleep(0.1)
        rt.on_backend_event({"kind": "wait"})
        await asyncio.sleep(0.6)
        assert rt.stats["cancellations"] == 1 and rt.stats["tool_results_dropped"] == 1
        assert any(k == "duplexomni_tool_result_dropped" for k, _ in host.logs)
        assert not any(it.get("type") == "function_call" for it in rt.history)   # no dangling call
        await rt.close()
    asyncio.run(go())
