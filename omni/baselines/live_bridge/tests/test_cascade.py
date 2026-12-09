"""Cascade backend (backends/cascade.py): ASR, brain and voice clients against loopback fakes, and the turn loop with fakes.

No GPU, no network beyond 127.0.0.1. Run with the other bridge tests (see conftest.py).
"""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from live_bridge.backends import BACKENDS
from live_bridge.backends.base import AudioOut, TextOut, ToolCall, TurnEnd, Usage
from live_bridge.backends.cascade import (
    SCREEN_LABEL, AnthropicBrain, CascadeBackend, CascadeClient, OpenAIChatBrain, QwenAsrClient, ScribeRealtimeClient,
)

from .test_qwen3omni import SIL, TOOLS, Clock, FakeFish, drive, jpeg, unit


# ==================== loopback fake servers
class _Fake(BaseHTTPRequestHandler):
    routes: dict = {}
    seen: list = []

    def log_message(self, *a):
        pass

    def _reply(self, status, body, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        fn = self.routes.get(("GET", self.path))
        if fn is None:
            return self._reply(404, b"{}")
        self._reply(200, fn(None))

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).seen.append({"path": self.path, "headers": dict(self.headers), "body": raw})
        fn = self.routes.get(("POST", self.path))
        if fn is None:
            return self._reply(404, b"{}")
        out = fn(raw)
        if isinstance(out, list):  # an SSE stream, written event by event
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk in out:
                self.wfile.write(chunk.encode())
                self.wfile.flush()
            return
        self._reply(200, out)


def serve(routes):
    H = type("H", (_Fake,), {"routes": routes, "seen": []})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, H, f"http://127.0.0.1:{srv.server_address[1]}"


def sse(objs, event_names=False):
    out = []
    for o in objs:
        if isinstance(o, str):
            out.append(f"data: {o}\n\n")
        else:
            out.append((f"event: {o['type']}\n" if event_names else "") + f"data: {json.dumps(o)}\n\n")
    return out


# ==================== ASR
def test_qwen_asr_multipart_and_clean():
    srv, H, url = serve({("POST", "/v1/audio/transcriptions"): lambda b: json.dumps({"text": "language English<asr_text>Open the deck."}).encode(),
                         ("GET", "/v1/models"): lambda b: b'{"data": [{"id": "Qwen/Qwen3-ASR-1.7B"}]}'})
    try:
        asr = QwenAsrClient(url + "/v1")
        assert asr.health()
        res = asr.transcribe(b"\x01\x00" * 16000)
    finally:
        srv.shutdown()
    assert res["text"] == "Open the deck." and res["usd"] == 0.0 and res["audio_s"] == 1.0
    body = H.seen[0]["body"]
    assert b'name="model"\r\n\r\nQwen/Qwen3-ASR-1.7B' in body and b'name="language"\r\n\r\nen' in body
    assert b"RIFF" in body and b"audio/wav" in body
    assert QwenAsrClient.clean("plain text") == "plain text"


def test_qwen_asr_refuses_remote_url():
    with pytest.raises(ValueError):
        QwenAsrClient("http://10.0.0.1:8102/v1")


class FakeWS:
    """A Scribe session: each commit gets one committed_transcript from ``texts``, in order."""

    def __init__(self, texts, error=None):
        import queue

        self.sent, self.texts, self.closed, self.error = [], list(texts), False, error
        self.q = queue.Queue()
        self.q.put({"message_type": "session_started", "session_id": "s", "config": {}})

    def send(self, s):
        m = json.loads(s)
        self.sent.append(m)
        if m["commit"]:
            self.q.put(self.error or {"message_type": "committed_transcript", "text": self.texts.pop(0)})

    def recv(self, timeout=None):
        return json.dumps(self.q.get(timeout=timeout or 5))

    def close(self):
        self.closed = True


def test_scribe_streams_commits_discards_and_prices(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-secret-123")
    ws = FakeWS([" Open the deck. ", "mm-hm", "Thanks."])
    seen = {}

    def connect(url, additional_headers=None, **kw):
        seen["url"], seen["headers"] = url, additional_headers
        return ws

    s = ScribeRealtimeClient(0.39, connect=connect)
    s.open()
    s.feed(b"\x01\x00" * 16000)  # one 1 s bridge unit: ten 100 ms chunks, no commit
    assert len(ws.sent) == 10 and not any(m["commit"] for m in ws.sent)
    res = s.transcribe(b"\x01\x00" * 8000)
    assert res["text"] == "Open the deck." and res["audio_s"] == 0.5
    assert res["billed_s"] == pytest.approx(1.02) and res["usd"] == pytest.approx(1.02 * 0.39 / 60)
    assert ws.sent[-1]["commit"] is True and len(ws.sent) == 11
    s.feed(b"\x01\x00" * 16000)
    s.discard()  # a backchannel: its transcript is thrown away
    s.feed(b"\x01\x00" * 16000)
    assert s.transcribe(b"")["text"] == "Thanks."
    # a second segment of the same turn, nothing fed since the commit: no commit is sent (Scribe would close the session)
    n = len(ws.sent)
    r = s.transcribe(b"\x01\x00" * 1600)
    assert r["text"] == "" and r.get("skipped_commit") and len(ws.sent) == n
    s.discard()
    assert len(ws.sent) == n
    assert "model_id=scribe_v2_realtime" in seen["url"] and "commit_strategy=manual" in seen["url"]
    assert "audio_format=pcm_16000" in seen["url"] and seen["headers"] == {"xi-api-key": "el-secret-123"}
    assert all(m["message_type"] == "input_audio_chunk" and m["sample_rate"] == 16000 for m in ws.sent)
    assert "el-secret" not in repr(s)


def test_scribe_error_masks_key_and_refuses_without_rate(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-secret-123")
    with pytest.raises(ValueError):
        ScribeRealtimeClient(0)
    ws = FakeWS([], error={"message_type": "auth_error", "error": "bad key el-secret-123"})
    s = ScribeRealtimeClient(0.39, connect=lambda *a, **k: ws)
    s.feed(b"\x01\x00" * 16000)
    with pytest.raises(RuntimeError) as e:
        s.transcribe(b"\x01\x00" * 1600)
    assert "el-secret" not in str(e.value)


def test_backend_feeds_a_streaming_asr_and_discards_noise():
    clk = Clock()

    class StreamAsr(FakeAsr):
        streaming = True

        def __init__(self, texts):
            super().__init__(texts)
            self.fed, self.discards = 0, 0

        def feed(self, pcm):
            self.fed += 1

        def discard(self):
            self.discards += 1

    asr = StreamAsr(["hello"])
    brain = FakeBrain([[{"ev": "text", "text": "Hello there, how can I help you today?"}]])
    b = CascadeBackend(asr=asr, brain=brain, voice="fish_local", fish=FakeFish(), turn="energy", clock=clk)
    b.start("p", TOOLS)
    from live_bridge.backends.qwen3omni import VadSignal

    b.vad.feed  # the detector is wrapped
    drive(b, clk, [unit(1.0), SIL, SIL, SIL])
    assert asr.fed == 4 and asr.calls == 1
    b._on_vad(VadSignal("noise", 1.0))
    assert asr.discards == 1


# ==================== brains
HISTORY = [
    {"role": "user", "content": [{"type": "text", "text": "Open the deck."}]},
    {"role": "assistant", "content": "Opening it.", "tool_calls": [{"id": "qwen_call_1_0", "name": "click", "arguments": {"x": 3}}]},
    {"role": "tool", "tool_call_id": "qwen_call_1_0", "name": "click", "content": '{"ok": true}'},
]


def test_openai_brain_request_and_stream():
    chunks = [{"choices": [{"delta": {"content": "Done"}}]}, {"choices": [{"delta": {"content": " now."}}]},
              {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c", "function": {"name": "click", "arguments": '{"x"'}}]}}]},
              {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ": 7}"}}]}}]},
              {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 12, "prompt_tokens_details": {"cached_tokens": 800}}},
              "[DONE]"]
    srv, H, url = serve({("POST", "/v1/chat/completions"): lambda b: sse(chunks)})
    try:
        brain = OpenAIChatBrain(url + "/v1", "Qwen/Qwen3.8-27B-FP8")
        evs = list(brain.stream("sys", HISTORY, TOOLS, ["AAAA"], 256))
    finally:
        srv.shutdown()
    kinds = [e["ev"] for e in evs]
    assert kinds[0] == "first_token" and kinds.count("text") == 2
    tc = [e for e in evs if e["ev"] == "tool_call"]
    assert tc == [{"ev": "tool_call", "name": "click", "arguments": {"x": 7}}]
    done = evs[-1]
    assert done["ev"] == "brain_done" and done["prompt_tokens"] == 900 and done["cached_tokens"] == 800 and done["usd"] == 0
    req = json.loads(H.seen[0]["body"])
    assert req["chat_template_kwargs"] == {"enable_thinking": False} and req["tools"] == TOOLS and req["stream"]
    assert req["temperature"] == 0.7 and req["top_k"] == 20 and req["presence_penalty"] == 1.5
    msgs = req["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool", "user"]
    assert msgs[2]["tool_calls"][0] == {"id": "qwen_call_1_0", "type": "function", "function": {"name": "click", "arguments": '{"x": 3}'}}
    assert msgs[3]["tool_call_id"] == "qwen_call_1_0"
    assert msgs[4]["content"][0] == {"type": "text", "text": SCREEN_LABEL}
    assert msgs[4]["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,AAAA"


def test_openai_brain_frames_join_the_user_turn_and_bad_json_reported():
    chunks = [{"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "click", "arguments": '{"x":'}}]}}]}, "[DONE]"]
    srv, H, url = serve({("POST", "/v1/chat/completions"): lambda b: sse(chunks)})
    try:
        evs = list(OpenAIChatBrain(url + "/v1", "m").stream("sys", HISTORY[:1], TOOLS, ["AAAA", "BBBB"], 64))
    finally:
        srv.shutdown()
    assert not [e for e in evs if e["ev"] == "tool_call"] and evs[-1]["parse_errors"]
    msgs = json.loads(H.seen[0]["body"])["messages"]
    assert msgs[-1]["role"] == "user" and msgs[-1]["content"][0] == {"type": "text", "text": "Open the deck."}
    assert len(msgs[-1]["content"]) == 3


def _claude_stream(text, tool=None, thinking=None):
    ev = [{"type": "message_start", "message": {"usage": {"input_tokens": 100, "cache_read_input_tokens": 9000, "cache_creation_input_tokens": 0}}}]
    i = 0
    if thinking:
        ev += [{"type": "content_block_start", "index": i, "content_block": {"type": "thinking", "thinking": ""}},
               {"type": "content_block_delta", "index": i, "delta": {"type": "thinking_delta", "thinking": thinking}},
               {"type": "content_block_delta", "index": i, "delta": {"type": "signature_delta", "signature": "sig"}},
               {"type": "content_block_stop", "index": i}]
        i += 1
    ev += [{"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}},
           {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": text}},
           {"type": "content_block_stop", "index": i}]
    if tool:
        i += 1
        ev += [{"type": "content_block_start", "index": i, "content_block": {"type": "tool_use", "id": tool[0], "name": "click", "input": {}}},
               {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": '{"x": '}},
               {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": f"{tool[1]}}}"}},
               {"type": "content_block_stop", "index": i}]
    ev += [{"type": "message_delta", "delta": {"stop_reason": "tool_use" if tool else "end_turn"}, "usage": {"output_tokens": 20}},
           {"type": "message_stop"}]
    return sse(ev, event_names=True)


def test_anthropic_brain_request_replay_and_price(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    streams = [_claude_stream("Opening it.", ("toolu_A", 3), thinking="note"), _claude_stream("It is open.")]
    srv, H, url = serve({("POST", "/v1/messages"): lambda b: streams.pop(0)})
    try:
        brain = AnthropicBrain("claude-sonnet-5-5", url=url)
        assert "sk-ant" not in repr(brain)
        msgs = [{"role": "user", "content": [{"type": "text", "text": "Open the deck."}]}]
        evs = list(brain.stream("sys", msgs, TOOLS, ["AAAA"], 512))
        assert [e for e in evs if e["ev"] == "tool_call"] == [{"ev": "tool_call", "name": "click", "arguments": {"x": 3}}]
        done = evs[-1]
        assert done["prompt_tokens"] == 9100 and done["cached_tokens"] == 9000
        assert done["usd"] == pytest.approx(100 * 2e-6 + 20 * 10e-6 + 9000 * 0.2e-6)
        # the backend builds its assistant message and the tool result with its own call id
        msgs += [{"role": "assistant", "content": "Opening it.", "tool_calls": [{"id": "qwen_call_1_0", "name": "click", "arguments": {"x": 3}}]},
                 {"role": "tool", "tool_call_id": "qwen_call_1_0", "name": "click", "content": "ok"}]
        list(brain.stream("sys", msgs, TOOLS, ["BBBB"], 512))
    finally:
        srv.shutdown()
    r1, r2 = (json.loads(s["body"]) for s in H.seen)
    hdr = H.seen[0]["headers"]
    assert hdr["x-api-key"] == "sk-ant-secret" and hdr["anthropic-version"] == "2026-10-21"
    assert r1["thinking"] == {"type": "between_tools"} and r1["output_config"] == {"effort": "low"}
    assert "temperature" not in r1 and r1["tool_choice"] == {"type": "auto"}
    assert r1["tools"][0]["input_schema"] == TOOLS[0]["function"]["parameters"] and r1["tools"][-1]["cache_control"]
    assert r1["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert r1["messages"][0]["content"][1]["source"] == {"type": "base64", "media_type": "image/jpeg", "data": "AAAA"}
    a = r2["messages"][1]
    assert a["role"] == "assistant" and [b["type"] for b in a["content"]] == ["thinking", "text", "tool_use"]
    assert a["content"][0] == {"type": "thinking", "thinking": "note", "signature": "sig"}  # replayed unchanged
    u = r2["messages"][2]["content"]
    assert u[0] == {"type": "tool_result", "tool_use_id": "toolu_A", "content": "ok"}
    assert u[1] == {"type": "text", "text": SCREEN_LABEL} and u[2]["type"] == "image"


def test_anthropic_cut_turn_sends_heard_text_without_thinking(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    brain = AnthropicBrain(url="http://127.0.0.1:1")
    brain._pending_raw = {"blocks": [{"type": "thinking", "thinking": "t", "signature": "s"},
                                     {"type": "text", "text": "Opening it now and then more."}], "text": "Opening it now and then more.", "calls": []}
    msgs = [{"role": "user", "content": [{"type": "text", "text": "hi"}]},
            {"role": "assistant", "content": "Opening it"},  # barge-in kept only the heard part
            {"role": "user", "content": [{"type": "text", "text": "stop"}]}]
    out = brain.build(msgs, [])
    assert out[1] == {"role": "assistant", "content": [{"type": "text", "text": "Opening it"}]}


def test_anthropic_refuses_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        AnthropicBrain()


# ==================== the backend with fakes
class FakeAsr:
    name = "fake_asr"

    def __init__(self, texts):
        self.texts, self.calls = list(texts), 0

    def health(self):
        return True

    def transcribe(self, pcm):
        self.calls += 1
        return {"text": self.texts.pop(0), "asr_s": 0.05, "audio_s": len(pcm) / 32000, "usd": 0.001}


class FakeBrain:
    name = "fake_brain"
    model = "fake-model"

    def __init__(self, scripts):
        self.scripts, self.requests = list(scripts), []

    def health(self):
        return True

    def stream(self, system, messages, tools, frames, max_tokens):
        self.requests.append(json.loads(json.dumps({"system": system, "messages": messages, "frames": frames})))
        yield {"ev": "first_token", "brain_ttft_s": 0.3}
        yield from self.scripts.pop(0)
        yield {"ev": "brain_done", "brain_s": 0.5, "prompt_tokens": 100, "completion_tokens": 10, "cached_tokens": 0,
               "parse_errors": [], "usd": 0.002}


def test_backend_transcribes_once_calls_tool_bills_and_logs(tmp_path):
    clk = Clock()
    asr = FakeAsr(["Open the deck."])
    brain = FakeBrain([[{"ev": "text", "text": "Opening the deck for you now. "},
                        {"ev": "tool_call", "name": "click", "arguments": {"x": 3}}],
                       [{"ev": "text", "text": "The deck is open on your screen."}]])
    voice = FakeFish()
    voice.usd_per_char = 0.00005
    b = CascadeBackend(asr=asr, brain=brain, voice="fish_local", fish=voice, turn="energy", clock=clk,
                       metrics_path=str(tmp_path / "turns.jsonl"), label="test")
    assert b.name == "cascade"
    b.start("system prompt", TOOLS)
    ev = drive(b, clk, [unit(1.0), SIL, SIL, SIL, SIL])
    calls = [e for e in ev if isinstance(e, ToolCall)]
    assert len(calls) == 1 and calls[0].args == {"x": 3}
    assert any(isinstance(e, AudioOut) for e in ev) and any(isinstance(e, TextOut) for e in ev)
    use = [e for e in ev if isinstance(e, Usage)]
    chars = len("Opening the deck for you now.")
    assert len(use) == 1 and use[0].response["AUDIO"] == round((0.001 + 0.002 + chars * 0.00005) * 1e6)
    b.tool_result(calls[0].call_id, "click", '{"ok": true}')
    ev2 = drive(b, clk, [SIL, SIL, SIL, SIL])
    assert any(isinstance(e, TurnEnd) for e in ev + ev2)
    assert asr.calls == 1  # the transcript replaced the audio, not transcribed again
    r1, r2 = brain.requests
    assert r1["system"] == "system prompt" and r1["messages"][0]["content"] == [{"type": "text", "text": "Open the deck."}]
    assert [m["role"] for m in r2["messages"]] == ["user", "assistant", "tool"]
    t1, t2 = b.turn_log
    assert t1["asr_final_s"] == 0.05 and t1["brain_ttft_s"] == 0.3 and t1["asr_text"] == "Open the deck."
    assert t1["trigger"] == "user" and t2["trigger"] == "tool_result" and "asr_final_s" not in t2
    assert t1["turn_usd"] > 0 and t1["brain"] == "fake_brain"
    recs = [json.loads(line) for line in (tmp_path / "turns.jsonl").read_text().splitlines()]
    assert any(r.get("kind") == "cascade_config" and r["label"] == "test" for r in recs)
    assert any(r.get("kind") == "turn" and "first_audio_play_s" in r for r in recs)


def test_backend_frames_follow_the_qwen_rule():
    clk = Clock()
    brain = FakeBrain([[{"ev": "text", "text": "Hello there, how can I help you?"}]])
    b = CascadeBackend(asr=FakeAsr(["hi"]), brain=brain, voice="fish_local", fish=FakeFish(), turn="energy", clock=clk)
    b.start("p", TOOLS)
    frames = [jpeg((i * 40, 0, 0)) for i in range(5)]
    for i, u in enumerate([unit(1.0), SIL, SIL, SIL]):
        clk.t += 1.0
        b.step(u, frames[:4] if i == 0 else [])  # four distinct frames arrive with the speech: the newest three go
        if b._stream is not None:
            b._stream.thread.join(5)
    sent = brain.requests[0]["frames"]
    assert len(sent) == 3 and sent == [base64.b64encode(f).decode("ascii") for f in frames[1:4]]


def test_voice_and_brain_options_and_registration(monkeypatch):
    assert "cascade" in BACKENDS
    with pytest.raises(ValueError):
        CascadeBackend(asr=FakeAsr([]), brain=FakeBrain([]), voice="kokoro")
    with pytest.raises(ValueError):
        CascadeBackend(asr="whisper", brain=FakeBrain([]), voice="fish_local", fish=FakeFish())
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        CascadeBackend(asr=FakeAsr([]), brain="anthropic", voice="fish_local", fish=FakeFish())
    b = CascadeBackend(asr=FakeAsr([]), brain="openai", brain_model="Qwen/Qwen3.8-27B-FP8", voice="fish_local", fish=FakeFish(), turn="energy")
    assert isinstance(b.brain, OpenAIChatBrain) and b.brain.model == "Qwen/Qwen3.8-27B-FP8" and b.tts == "fish"


def test_cascade_client_events_shape():
    c = CascadeClient(FakeAsr(["hello"]), FakeBrain([[{"ev": "text", "text": "Hi."}]]))
    pcm = base64.b64encode(b"\x00\x00" * 1600).decode()
    msgs = [{"role": "user", "content": [{"type": "audio", "pcm16_16k_b64": pcm}]}]
    evs = list(c.turn({"system": "s", "messages": msgs, "tools": [], "frames": [], "max_new_tokens": 10}))
    assert [e["ev"] for e in evs] == ["first_token", "text", "done"]
    assert evs[-1]["metrics"]["asr_text"] == "hello" and msgs[0]["content"] == [{"type": "text", "text": "hello"}]


# ==================== cancel on barge-in
def test_openai_brain_cancel_aborts_the_open_stream():
    import time as _t

    def slow(_b):
        class Slow(list):  # the fake writes the first event, then the handler blocks like a long generation
            pass
        return sse([{"choices": [{"delta": {"content": "Working on it."}}]}])

    gate = threading.Event()

    class H(_Fake):
        routes, seen = {}, []

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(slow(None)[0].encode())
            self.wfile.flush()
            gate.wait(10)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    brain = OpenAIChatBrain(f"http://127.0.0.1:{srv.server_address[1]}/v1", "m")
    got = []
    t0 = _t.perf_counter()
    try:
        threading.Timer(0.3, brain.cancel).start()
        try:
            for e in brain.stream("s", HISTORY[:1], [], [], 64):
                got.append(e)
        except OSError:
            pass
    finally:
        gate.set()
        srv.shutdown()
    assert _t.perf_counter() - t0 < 3 and any(e.get("text") == "Working on it." for e in got)


class BlockingBrain(FakeBrain):
    """Yields one sentence, then blocks until cancel (a long generation the user talks over)."""

    def __init__(self, scripts):
        super().__init__(scripts)
        self.cancelled = threading.Event()
        self.blocked = threading.Event()

    def cancel(self):
        self.cancelled.set()

    def stream(self, system, messages, tools, frames, max_tokens):
        self.requests.append(json.loads(json.dumps({"messages": messages})))
        script = self.scripts.pop(0)
        yield {"ev": "first_token", "brain_ttft_s": 0.1}
        if script == "block":
            yield {"ev": "text", "text": "Let me explain this at some length first. "}
            self.blocked.set()
            if not self.cancelled.wait(10):
                raise AssertionError("never cancelled")
            return
        yield from script
        yield {"ev": "brain_done", "brain_s": 0.1, "prompt_tokens": 1, "completion_tokens": 1, "cached_tokens": 0,
               "parse_errors": [], "usd": 0.0}


def test_barge_in_cancels_the_brain_and_the_next_turn_runs(tmp_path):
    import time as _t

    clk = Clock()
    brain = BlockingBrain(["block", [{"ev": "text", "text": "Sure, stopping now and listening."}]])

    class SlowVoice(FakeFish):
        def synth(self, text):
            _t.sleep(0.05)
            return super().synth(text)

    b = CascadeBackend(asr=FakeAsr(["Tell me everything.", "Stop."]), brain=brain, voice="fish_local", fish=SlowVoice(),
                       turn="energy", clock=clk, metrics_path=str(tmp_path / "m.jsonl"))
    b.start("p", TOOLS)
    for u in [unit(1.0), SIL]:  # the user's turn ends: the generation starts in its own thread
        clk.t += 1.0
        b.step(u, [])
    assert brain.blocked.wait(5)
    _t.sleep(0.2)  # the first sentence is voiced and queued
    clk.t += 1.0
    b.step(SIL, [])
    t0 = _t.perf_counter()
    clk.t += 1.0
    b.step(unit(1.0), [])  # the user talks over it: barge-in
    assert brain.cancelled.is_set()
    st = b._stream
    if st is not None:
        st.thread.join(5)
    assert _t.perf_counter() - t0 < 3
    drive(b, clk, [SIL, SIL, SIL, SIL])
    assert len(brain.requests) == 2  # the next turn ran
    recs = [json.loads(line) for line in (tmp_path / "m.jsonl").read_text().splitlines()]
    assert any(r.get("kind") == "barge_in" and r.get("cancelled") for r in recs)
    assert b.turn_log[0].get("cancelled") is True and b.turn_log[0]["tool_calls"] == []
    assert b.turn_log[1]["asr_text"] == "Stop."


def test_openai_brain_openrouter_mode_reasoning_replay_cost_and_key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret-9")
    first = [{"choices": [{"delta": {"reasoning": "Plan", "reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "Pl", "format": "anthropic-claude-v1"}]}}]},
             {"choices": [{"delta": {"reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "an.", "signature": "sg"}]}}]},
             {"choices": [{"delta": {"content": "On it."}}]},
             {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "t", "function": {"name": "click", "arguments": '{"x": 1}'}}]}}]},
             {"choices": [], "usage": {"prompt_tokens": 9000, "completion_tokens": 30, "cost": 0.0123,
                                       "prompt_tokens_details": {"cached_tokens": 8800}, "completion_tokens_details": {"reasoning_tokens": 12}}},
             "[DONE]"]
    second = [{"choices": [{"delta": {"content": "Done."}}]}, "[DONE]"]
    streams = [first, second]
    srv, H, url = serve({("POST", "/api/v1/chat/completions"): lambda b: sse(streams.pop(0))})
    try:
        brain = OpenAIChatBrain(url + "/api/v1", "anthropic/claude-sonnet-5.5", "default", sampling={}, key_var="OPENROUTER_API_KEY",
                                extra={"reasoning": {"effort": "low"}, "usage": {"include": True}}, cache="anthropic")
        assert "or-secret" not in repr(brain)
        msgs = [{"role": "user", "content": [{"type": "text", "text": "Click one."}]}]
        evs = list(brain.stream("sys", msgs, TOOLS, [], 512))
        done = evs[-1]
        assert done["usd"] == 0.0123 and done["usd_source"] == "reported" and done["reasoning_tokens"] == 12
        assert "brain_first_reasoning_s" in done and [e["ev"] for e in evs][0] == "first_token"
        msgs += [{"role": "assistant", "content": "On it.", "tool_calls": [{"id": "qwen_call_1_0", "name": "click", "arguments": {"x": 1}}]},
                 {"role": "tool", "tool_call_id": "qwen_call_1_0", "name": "click", "content": "ok"}]
        list(brain.stream("sys", msgs, TOOLS, [], 512))
    finally:
        srv.shutdown()
    r1, r2 = (json.loads(s["body"]) for s in H.seen)
    assert H.seen[0]["headers"]["Authorization"] == "Bearer or-secret-9"
    assert "temperature" not in r1 and "chat_template_kwargs" not in r1 and r1["reasoning"] == {"effort": "low"}
    assert r1["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    a = r2["messages"][2]
    assert a["reasoning_details"] == [{"type": "reasoning.text", "index": 0, "text": "Plan.", "format": "anthropic-claude-v1", "signature": "sg"}]


def test_openai_brain_key_required_when_named(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        OpenAIChatBrain("https://openrouter.ai/api/v1", "m", key_var="OPENROUTER_API_KEY")


def test_elevenlabs_retries_429_and_a_failed_sentence_is_dropped(monkeypatch, tmp_path):
    from live_bridge.backends.qwen3omni import ElevenLabsClient

    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    n = {"i": 0}

    class H(_Fake):
        routes, seen = {}, []

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            n["i"] += 1
            if n["i"] <= 2:
                return self._reply(429, b'{"detail": {"code": "concurrent_limit_exceeded"}}')
            self._reply(200, b"\x10\x00" * 2400, "audio/pcm")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = ElevenLabsClient(0.0001, "v", url=f"http://127.0.0.1:{srv.server_address[1]}")
        c.RETRY_WAITS_S = (0.01, 0.01)
        pcm, first, total = c.synth("Hello there.")
    finally:
        srv.shutdown()
    assert pcm and c.retries == 2

    class BadVoice(FakeFish):
        def synth(self, text):
            if "second" in text:
                raise RuntimeError("ElevenLabs TTS HTTP 429")
            return super().synth(text)

    clk = Clock()
    brain = FakeBrain([[{"ev": "text", "text": "This is the first sentence here. And this is the second sentence here."}]])
    b = CascadeBackend(asr=FakeAsr(["hi"]), brain=brain, voice="fish_local", fish=BadVoice(), turn="energy", clock=clk)
    b.start("p", TOOLS)
    ev = drive(b, clk, [unit(1.0), SIL, SIL, SIL, SIL])
    assert [e.text for e in ev if isinstance(e, TextOut)] == ["This is the first sentence here."]
    assert b.turn_log[0]["tts_errors"] and any(isinstance(e, TurnEnd) for e in ev)
