"""Qwen3-Omni backend: VAD turn detection, tool parsing, conversation, pacing, barge-in, sidecar protocol, Fish client.

No GPU, no network beyond loopback fakes. Run with the other bridge tests (see conftest.py).
"""

from __future__ import annotations

import base64
import io
import json
import math
import struct
import threading
import time

import pytest

from live_bridge.backends import BACKENDS, load_backend
from live_bridge.backends.base import OUT_RATE, STEP_BYTES, AudioOut, TextOut, ToolCall, TurnEnd
from live_bridge.backends.qwen3omni import (
    FishClient, Qwen3OmniBackend, SidecarClient, TurnDetector, clean_for_tts, resample_pcm16, split_sentences,
)
from live_bridge.qwen3omni_sidecar import (
    SpeechSplitter, build_qwen_messages, coerce_args, parse_model_output, qwen_tools, serve,
)

SIL = b"\x00" * STEP_BYTES


def tone16(sec: float, amp: float = 0.3) -> bytes:
    n = int(16000 * sec)
    return struct.pack(f"<{n}h", *(int(amp * 32767 * math.sin(2 * math.pi * 220 * i / 16000)) for i in range(n)))


def unit(sec_speech: float) -> bytes:
    s = tone16(sec_speech)
    return (s + b"\x00" * (STEP_BYTES - len(s)))[:STEP_BYTES]


def jpeg(color=(40, 90, 160)) -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (320, 180), color).save(b, format="JPEG")
    return b.getvalue()


TOOLS = [{"type": "function", "function": {"name": "click", "description": "c",
          "parameters": {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"]}}}]


# ==================== VAD
def test_vad_finds_start_and_end():
    v = TurnDetector(eot_silence_s=0.6)
    sigs = []
    for u in [SIL, unit(1.0), unit(0.5), SIL]:
        sigs += v.feed(u)
    assert [s.kind for s in sigs] == ["start", "end"]
    end = sigs[1]
    assert 1.4 < end.speech_s < 1.6
    assert len(end.pcm) // 2 / 16000 < 2.6  # trimmed tail, not the whole silence


def test_vad_ignores_click_and_splits_on_long_pause():
    v = TurnDetector(eot_silence_s=0.6)
    click = tone16(0.06) + b"\x00" * (STEP_BYTES - len(tone16(0.06)))
    assert [s.kind for s in v.feed(click) + v.feed(SIL)] == []
    sigs = []
    for u in [unit(0.5), SIL, unit(0.5), SIL]:
        sigs += v.feed(u)
    assert [s.kind for s in sigs] == ["start", "end", "start", "end"]


def test_vad_handles_odd_chunk_sizes():
    v = TurnDetector(eot_silence_s=0.6)
    data = SIL + unit(0.8) + SIL + SIL
    sigs = []
    for i in range(0, len(data), 1234):
        sigs += v.feed(data[i:i + 1234])
    assert [s.kind for s in sigs] == ["start", "end"]


# ==================== text helpers
def test_split_sentences_streaming():
    s, rest = split_sentences("Sure, I can do that for you. Now openi", False)
    assert s == ["Sure, I can do that for you."] and rest == "Now openi"
    s, rest = split_sentences("Ok. Fine. That is all I have to say today. Bye", True)
    assert s == ["Ok. Fine. That is all I have to say today.", "Bye"] and rest == ""


def test_clean_and_resample():
    assert clean_for_tts("**Done** `x`  now") == "Done x now"
    pcm = tone16(1.0)
    out = resample_pcm16(pcm, 16000, 24000)
    assert abs(len(out) / 2 - 24000) < 5
    assert resample_pcm16(pcm, 16000, 16000) is pcm


def test_parse_tool_calls_and_speech():
    raw = 'Let me click.\n<tool_call>\n{"name": "click", "arguments": {"x": "5"}}\n</tool_call><|im_end|>'
    speech, calls, errs = parse_model_output(raw, qwen_tools(TOOLS))
    assert speech == "Let me click." and calls == [{"name": "click", "arguments": {"x": 5}}] and not errs


def test_parse_two_calls_string_args_and_truncated():
    raw = ('<tool_call>\n{"name": "a", "arguments": "{\\"k\\": 1}"}\n</tool_call>\n'
           '<tool_call>\n{"name": "b", "arguments": {"y": 2}')
    speech, calls, errs = parse_model_output(raw)
    assert speech == "" and [c["name"] for c in calls] == ["a", "b"] and calls[0]["arguments"] == {"k": 1}


def test_parse_bad_json_reported():
    _, calls, errs = parse_model_output("<tool_call>\nnot json\n</tool_call>")
    assert calls == [] and len(errs) == 1


def test_coerce_bool_and_number():
    t = [{"type": "function", "function": {"name": "f", "parameters": {"type": "object", "properties": {
        "a": {"type": "number"}, "b": {"type": "boolean"}, "c": {"type": "string"}}}}}]
    assert coerce_args({"a": "1.5", "b": "True", "c": "7"}, t, "f") == {"a": 1.5, "b": True, "c": "7"}


def test_qwen_tools_normalises():
    out = qwen_tools([{"type": "function", "function": {"name": "n", "parameters": {"type": "object"}}}, {"x": 1}])
    assert out[0]["function"]["parameters"]["properties"] == {} and len(out) == 1


def test_speech_splitter_hides_tool_call_and_partial_tags():
    sp = SpeechSplitter()
    got = ""
    for piece in ["Hel", "lo ", "there ", "<tool", "_call>", '{"name":"x"}', "</tool_call>", "<|im_end|>"]:
        got += sp.feed(piece)
    got += sp.finish()
    assert got.strip() == "Hello there"
    sp = SpeechSplitter()
    assert sp.feed("Hi.<|im_end|>") == "Hi." and sp.finish() == ""


def test_build_messages_frames_on_last_user_only():
    pcm = base64.b64encode(tone16(0.5)).decode()
    f = base64.b64encode(jpeg()).decode()
    msgs = [{"role": "user", "content": [{"type": "audio", "pcm16_16k_b64": pcm}]},
            {"role": "assistant", "content": "ok", "tool_calls": [{"id": "1", "name": "click", "arguments": {"x": 1}}]},
            {"role": "tool", "tool_call_id": "1", "name": "click", "content": "{}"}]
    out, audios, images = build_qwen_messages("sys", msgs, [f, f])
    assert len(audios) == 1 and len(images) == 2
    assert out[0] == {"role": "system", "content": "sys"}
    assert out[-1]["role"] == "user" and sum(1 for p in out[-1]["content"] if p["type"] == "image") == 2
    assert all(p["type"] != "image" for p in out[1]["content"])  # frames not on the earlier user message
    out2, _, _ = build_qwen_messages("s", msgs[:1], [f])
    assert [p["type"] for p in out2[-1]["content"]] == ["audio", "image"]


def test_chat_template_with_tools_if_processor_available():
    pytest.importorskip("transformers")
    import glob

    paths = glob.glob("var/hf_cache/hub/models--Qwen--Qwen3-Omni-30B-A3B-Instruct/snapshots/*")
    if not paths:
        pytest.skip("weights not present")
    try:
        from transformers import Qwen3OmniMoeProcessor

        proc = Qwen3OmniMoeProcessor.from_pretrained(paths[0], local_files_only=True)
    except Exception as e:  # the harness env has no torchvision
        pytest.skip(f"processor unavailable: {e}")
    pcm = base64.b64encode(tone16(0.5)).decode()
    msgs = [{"role": "user", "content": [{"type": "audio", "pcm16_16k_b64": pcm}]},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "name": "click", "arguments": {"x": 1}}]},
            {"role": "tool", "tool_call_id": "1", "name": "click", "content": "{\"ok\": true}"}]
    q, audios, _ = build_qwen_messages("sys", msgs, [])
    text = proc.apply_chat_template(q, tools=qwen_tools(TOOLS), add_generation_prompt=True, tokenize=False)
    assert "<tools>" in text and "<tool_response>" in text and '"name": "click"' in text and "<|audio_pad|>" in text


# ==================== backend with a fake sidecar client
class FakeClient:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.payloads = []

    def health(self):
        return {"ok": True, "talker": True, "speaker": "Ethan"}

    def turn(self, payload):
        self.payloads.append(json.loads(json.dumps(payload)))
        yield from self.scripts.pop(0)


def audio_ev(sec: float):
    n = int(OUT_RATE * sec)
    return {"ev": "audio", "pcm24_b64": base64.b64encode(b"\x10\x00" * n).decode(), "talker_s": 0.5}


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def mk(scripts, clock, **kw):
    b = Qwen3OmniBackend(client=FakeClient(scripts), clock=clock, eot_silence_s=0.6, **kw)
    b.start("system prompt", TOOLS)
    return b


def run_units(b, clock, units, frames=()):
    ev = []
    for u in units:
        clock.t += 1.0
        ev += b.step(u, list(frames))
    return ev


def test_user_turn_tool_call_result_then_speech():
    clk = Clock()
    s1 = [{"ev": "first_token", "t_s": 0.2}, {"ev": "text", "text": "Opening it. "},
          {"ev": "tool_call", "name": "click", "arguments": {"x": 3}}, audio_ev(1.0),
          {"ev": "done", "text": "Opening it.", "metrics": {"prompt_tokens": 50, "completion_tokens": 9}}]
    s2 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "It is open."}, audio_ev(1.0),
          {"ev": "done", "text": "It is open.", "metrics": {}}]
    b = mk([s1, s2], clk)
    frames = [jpeg((i * 40, 0, 0)) for i in range(4)]
    ev = run_units(b, clk, [SIL, unit(1.0)], frames[:2])
    assert not [e for e in ev if isinstance(e, ToolCall)]  # the user has not finished yet
    ev = run_units(b, clk, [SIL, SIL], frames[2:])
    calls = [e for e in ev if isinstance(e, ToolCall)]
    assert len(calls) == 1 and calls[0].name == "click" and calls[0].args == {"x": 3}
    p = b.client.payloads[0]
    assert p["tools"] == TOOLS and p["system"] == "system prompt" and len(p["frames"]) == 3
    assert p["messages"][-1]["role"] == "user" and p["messages"][-1]["content"][0]["type"] == "audio"
    assert any(isinstance(e, AudioOut) for e in ev) and any(isinstance(e, TextOut) for e in ev)
    ev2 = run_units(b, clk, [SIL, SIL, SIL])
    assert any(isinstance(e, TurnEnd) for e in ev + ev2)
    b.tool_result(calls[0].call_id, "click", '{"ok": true}')
    ev3 = run_units(b, clk, [SIL, SIL, SIL])
    p2 = b.client.payloads[1]
    assert [m["role"] for m in p2["messages"]] == ["user", "assistant", "tool"]
    assert p2["messages"][1]["tool_calls"][0]["name"] == "click" and len(p2["frames"]) == 3
    assert any(isinstance(e, AudioOut) for e in ev3)
    assert [m["trigger"] for m in b.turn_log] == ["user", "tool_result"]
    assert b.turn_log[0]["first_token_s"] == 0.2 and b.turn_log[0]["frames_sent"] == 3


def test_tool_turn_waits_for_all_results():
    clk = Clock()
    s1 = [{"ev": "tool_call", "name": "click", "arguments": {"x": 1}},
          {"ev": "tool_call", "name": "click", "arguments": {"x": 2}}, {"ev": "done", "text": "", "metrics": {}}]
    s2 = [{"ev": "text", "text": "Both done."}, audio_ev(0.5), {"ev": "done", "text": "Both done.", "metrics": {}}]
    b = mk([s1, s2], clk)
    ev = run_units(b, clk, [unit(1.0), SIL, SIL])
    calls = [e for e in ev if isinstance(e, ToolCall)]
    assert len(calls) == 2 and not any(isinstance(e, TurnEnd) for e in ev)
    b.tool_result(calls[0].call_id, "click", "a")
    run_units(b, clk, [SIL])
    assert len(b.client.payloads) == 1
    b.tool_result(calls[1].call_id, "click", "b")
    run_units(b, clk, [SIL])
    assert [m["role"] for m in b.client.payloads[1]["messages"]] == ["user", "assistant", "tool", "tool"]


def test_barge_in_drops_unplayed_audio_and_truncates_history(tmp_path):
    clk = Clock()
    text = "One two three four five six seven eight nine ten."
    s1 = [{"ev": "text", "text": text}, audio_ev(10.0), {"ev": "done", "text": text, "metrics": {}}]
    s2 = [{"ev": "text", "text": "Sorry."}, audio_ev(0.5), {"ev": "done", "text": "Sorry.", "metrics": {}}]
    b = mk([s1, s2], clk, metrics_path=str(tmp_path / "m.jsonl"))
    ev = run_units(b, clk, [unit(1.0), SIL, SIL])
    released = sum(len(e.pcm16_24k) for e in ev if isinstance(e, AudioOut)) / 2 / OUT_RATE
    assert 1.0 <= released <= 4.0  # paced with a lead, not all 10 s at once
    run_units(b, clk, [unit(1.0)])  # the user talks over it
    assert not b.queue
    run_units(b, clk, [SIL, SIL])
    asst = b.client.payloads[1]["messages"][1]
    assert asst["role"] == "assistant" and 0 < len(asst["content"]) < len(text)
    kinds = [json.loads(x)["kind"] for x in (tmp_path / "m.jsonl").read_text().splitlines()]
    assert "barge_in" in kinds


def test_metrics_file_written(tmp_path):
    clk = Clock()
    s1 = [{"ev": "first_token", "t_s": 0.3}, {"ev": "text", "text": "Hi there."}, audio_ev(0.5),
          {"ev": "done", "text": "Hi there.", "metrics": {"prompt_tokens": 7, "image_tokens": 100}}]
    b = mk([s1], clk, metrics_path=str(tmp_path / "m.jsonl"))
    run_units(b, clk, [unit(1.0), SIL, SIL], [jpeg()])
    rows = [json.loads(x) for x in (tmp_path / "m.jsonl").read_text().splitlines()]
    turn = [r for r in rows if r["kind"] == "turn"][0]
    for k in ("first_token_s", "model_full_s", "prompt_tokens", "image_tokens", "frames_sent", "eot_audio_t", "user_audio_s"):
        assert k in turn, k


class FakeFish:
    voice = "fake"

    def __init__(self):
        self.texts = []

    def synth(self, text):
        self.texts.append(text)
        return b"\x10\x00" * (OUT_RATE // 2), 0.31, 0.5


def test_fish_path_sentence_by_sentence():
    clk = Clock()
    fish = FakeFish()
    s1 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "I will open the file now. "},
          {"ev": "text", "text": "Then I will read it to you."}, {"ev": "done", "text": "x", "metrics": {}}]
    b = Qwen3OmniBackend(client=FakeClient([s1]), fish=fish, tts="fish", clock=clk, eot_silence_s=0.6, stream_play=False)
    b.start("p", TOOLS)
    ev = run_units(b, clk, [unit(1.0), SIL, SIL, SIL, SIL])
    assert fish.texts == ["I will open the file now.", "Then I will read it to you."]
    assert b.turn_log[0]["tts_first_audio_s"] == 0.31 and b.name == "qwen3omni_fish"
    assert sum(isinstance(e, TextOut) for e in ev) == 2 and any(isinstance(e, TurnEnd) for e in ev)


def test_registered_and_backend_text_ignored():
    assert "qwen3omni" in BACKENDS and "qwen3omni_fish" in BACKENDS
    b = mk([], Clock())
    b.inject_backend_text("x")  # no delegate: ignored, no exception


def test_loader_checks_sidecar_talker_flag(monkeypatch):
    import live_bridge.backends.qwen3omni as q

    monkeypatch.setattr(q.SidecarClient, "health", lambda self: {"ok": True, "talker": False})
    with pytest.raises(RuntimeError):
        load_backend("qwen3omni")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    with pytest.raises(ValueError):  # no confirmed rate: refuses to start
        load_backend("qwen3omni_fish")
    assert load_backend("qwen3omni_fish", fish_usd_per_char="0.000002").name == "qwen3omni_fish"


# ==================== real http layers on loopback
class FakeEngine:
    def health(self):
        return {"ok": True, "talker": False}

    def turn(self, req):
        yield {"ev": "first_token", "t_s": 0.01}
        yield {"ev": "text", "text": "echo " + req["messages"][-1]["content"]}
        yield {"ev": "done", "text": "x", "metrics": {}}


def test_sidecar_http_roundtrip():
    srv = serve(FakeEngine(), 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = SidecarClient(f"http://127.0.0.1:{srv.server_address[1]}")
        assert c.health()["ok"]
        evs = list(c.turn({"messages": [{"role": "user", "content": "hi"}]}))
        assert [e["ev"] for e in evs] == ["first_token", "text", "done"] and evs[1]["text"] == "echo hi"
    finally:
        srv.shutdown()
    with pytest.raises(ValueError):
        serve(FakeEngine(), 0, host="192.0.2.1")
    with pytest.raises(ValueError):
        SidecarClient("http://10.0.0.1:1")


def test_fish_client_streams_and_resamples(tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    pcm44 = tone16(0.5)  # the fake labels this 44.1 kHz
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("X-Sample-Rate", "44100")
            self.end_headers()
            self.wfile.write(pcm44)

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    (tmp_path / "v.wav").write_bytes(b"")
    (tmp_path / "v.txt").write_text("reference text")
    try:
        fc = FishClient(f"http://127.0.0.1:{srv.server_address[1]}", "v", str(tmp_path))
        pcm, first, total = fc.synth("Hello there.")
    finally:
        srv.shutdown()
    assert seen["body"]["stream"] is True and seen["body"]["references"][0]["text"] == "reference text"
    assert abs(len(pcm) / 2 - len(pcm44) / 2 * 24000 / 44100) < 10 and 0 <= first <= total


# ---------------------------------------------------------------- Fish through OpenRouter (fake endpoint, no billed call)
def _fake_openrouter(pcm, seen, status=200, headers=None):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            seen["path"] = self.path
            seen["auth"] = self.headers.get("Authorization")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(pcm if status == 200 else b"nope")

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_openrouter_client_request_resample_and_secret(monkeypatch):
    from live_bridge.backends.qwen3omni import OpenRouterFishClient

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-secret-123")
    seen = {}
    srv = _fake_openrouter(tone16(0.5), seen, headers={"X-Sample-Rate": "44100"})
    try:
        c = OpenRouterFishClient(2e-6, f"http://127.0.0.1:{srv.server_address[1]}/api/v1", voice="v1")
        pcm, first, total = c.synth("Hello there.")
    finally:
        srv.shutdown()
    assert seen["path"] == "/api/v1/audio/speech" and seen["auth"] == "Bearer sk-or-test-secret-123"
    assert seen["body"] == {"model": "fish-audio/drama-3", "input": "Hello there.", "response_format": "pcm", "voice": "v1"}
    assert abs(len(pcm) / 2 - 8000 * 24000 / 44100) < 10 and 0 <= first <= total
    assert "sk-or-test" not in repr(c)


def test_openrouter_error_never_echoes_key(monkeypatch):
    from live_bridge.backends.qwen3omni import OpenRouterFishClient

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-secret-123")
    srv = _fake_openrouter(b"", {}, status=402)
    try:
        c = OpenRouterFishClient(2e-6, f"http://127.0.0.1:{srv.server_address[1]}/api/v1")
        with pytest.raises(RuntimeError) as e:
            c.synth("x")
    finally:
        srv.shutdown()
    assert "sk-or-test" not in str(e.value) and "402" in str(e.value)


def test_openrouter_refuses_without_rate_or_key(monkeypatch):
    from live_bridge.backends.qwen3omni import OpenRouterFishClient

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    with pytest.raises(ValueError):
        OpenRouterFishClient(0.0)
    with pytest.raises(ValueError):
        Qwen3OmniBackend(client=FakeClient([]), tts="fish")  # no rate given
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(RuntimeError):
        OpenRouterFishClient(2e-6)
    with pytest.raises(ValueError):
        monkeypatch.setenv("OPENROUTER_API_KEY", "k")
        OpenRouterFishClient(2e-6, "http://10.1.2.3/api/v1")


def test_fish_openrouter_usage_and_metrics(tmp_path):
    from live_bridge.backends.base import Usage

    clk = Clock()
    fish = FakeFish()
    fish.usd_per_char = 2e-6
    s1 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "I will open the file now. "},
          {"ev": "text", "text": "Then I will read it."}, {"ev": "done", "text": "x", "metrics": {}}]
    b = Qwen3OmniBackend(client=FakeClient([s1]), fish=fish, tts="fish", clock=clk, eot_silence_s=0.6, stream_play=False,
                         metrics_path=str(tmp_path / "m.jsonl"))
    b.start("p", TOOLS)
    ev = run_units(b, clk, [unit(1.0), SIL, SIL, SIL])
    usage = [e for e in ev if isinstance(e, Usage)]
    chars = len("I will open the file now.") + len("Then I will read it.")
    assert len(usage) == 1 and usage[0].response == {"AUDIO": chars}
    turn = [json.loads(x) for x in (tmp_path / "m.jsonl").read_text().splitlines() if '"kind": "turn"' in x][0]
    assert turn["tts_chars"] == chars and abs(turn["tts_usd"] - chars * 2e-6) < 1e-9 and turn["tts_firsts_s"] == [0.31, 0.31]


# ---------------------------------------------------------------- ElevenLabs agent voice (fake endpoint, no billed call)
def _fake_elevenlabs(pcm, seen, status=200):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            seen["path"] = self.path
            seen["key"] = self.headers.get("xi-api-key")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(pcm if status == 200 else b"nope")

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_elevenlabs_client_request_rate_and_secret(monkeypatch):
    from live_bridge.backends.qwen3omni import ElevenLabsClient

    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-secret-123")
    seen = {}
    srv = _fake_elevenlabs(tone16(0.5), seen)  # 16 kHz bytes served as pcm_16000: must come back at 24 kHz
    try:
        c = ElevenLabsClient(5e-5, "voiceF", f"http://127.0.0.1:{srv.server_address[1]}", output_format="pcm_16000")
        pcm, first, total = c.synth("Hello there.")
    finally:
        srv.shutdown()
    assert seen["path"] == "/v1/text-to-speech/voiceF/stream?output_format=pcm_16000" and seen["key"] == "el-test-secret-123"
    assert seen["body"] == {"text": "Hello there.", "model_id": "eleven_flash_v2_5"}
    assert abs(len(pcm) / 2 - 8000 * 24000 / 16000) < 10 and 0 <= first <= total
    assert "el-test" not in repr(c) and c.requests == 1


def test_elevenlabs_error_never_echoes_key(monkeypatch):
    from live_bridge.backends.qwen3omni import ElevenLabsClient

    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-secret-123")
    srv = _fake_elevenlabs(b"", {}, status=401)
    try:
        c = ElevenLabsClient(5e-5, "voiceF", f"http://127.0.0.1:{srv.server_address[1]}")
        with pytest.raises(RuntimeError) as e:
            c.synth("x")
    finally:
        srv.shutdown()
    assert "el-test" not in str(e.value) and "401" in str(e.value)


def test_elevenlabs_refuses_without_rate_voice_or_key(monkeypatch):
    from live_bridge.backends.qwen3omni import ElevenLabsClient

    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    with pytest.raises(ValueError):
        ElevenLabsClient(0.0, "v")
    with pytest.raises(ValueError):
        ElevenLabsClient(5e-5, None)
    with pytest.raises(ValueError):
        ElevenLabsClient(5e-5, "v", output_format="mp3_44100_128")
    with pytest.raises(ValueError):
        Qwen3OmniBackend(client=FakeClient([]), tts="elevenlabs", el_voice="v")  # no rate given
    with pytest.raises(ValueError):
        ElevenLabsClient(5e-5, "v", "http://10.1.2.3")
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    with pytest.raises(RuntimeError):
        ElevenLabsClient(5e-5, "v")


def test_elevenlabs_backend_sentences_usage_metrics_and_name(tmp_path):
    from live_bridge.backends.base import Usage

    clk = Clock()
    voice = FakeFish()
    voice.usd_per_char = 5e-5
    voice.model = "eleven_flash_v2_5"
    s1 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "I will open the file now. "},
          {"ev": "text", "text": "Then I will read it."}, {"ev": "done", "text": "x", "metrics": {}}]
    b = Qwen3OmniBackend(client=FakeClient([s1]), fish=voice, tts="elevenlabs", clock=clk, eot_silence_s=0.6,
                         metrics_path=str(tmp_path / "m.jsonl"))
    assert b.name == "qwen3omni_el"
    b.start("p", TOOLS)
    ev = drive(b, clk, [unit(1.0), SIL, SIL, SIL, SIL])  # the streaming path (the default)
    assert voice.texts == ["I will open the file now.", "Then I will read it."]
    usage = [e for e in ev if isinstance(e, Usage)]
    chars = len("I will open the file now.") + len("Then I will read it.")
    assert len(usage) == 1 and usage[0].response == {"AUDIO": chars} and "eleven_flash_v2_5" in usage[0].note
    turn = [json.loads(x) for x in (tmp_path / "m.jsonl").read_text().splitlines() if '"kind": "turn"' in x][0]
    assert turn["tts_chars"] == chars and abs(turn["tts_usd"] - chars * 5e-5) < 1e-9 and turn["tts_first_audio_s"] == 0.31


def test_qwen3omni_el_module_forces_elevenlabs():
    from live_bridge.backends import BACKENDS, qwen3omni_el

    assert "qwen3omni_el" in BACKENDS
    with pytest.raises(ValueError):
        qwen3omni_el.make_backend(tts="fish")


# ---------------------------------------------------------------- several --env-file values (names only, no secrets printed)
def test_load_env_files_later_file_wins(tmp_path, monkeypatch):
    from live_bridge.delegate import load_env_files

    for n in ("CUW_T_SHARED", "CUW_T_ONLY_A", "CUW_T_ONLY_B", "CUW_T_AMBIENT"):
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setenv("CUW_T_AMBIENT", "from-process")
    a, b = tmp_path / "a.env", tmp_path / "b.env"
    a.write_text("CUW_T_SHARED=old\nCUW_T_ONLY_A=1\nCUW_T_AMBIENT=from-a\n")
    b.write_text("CUW_T_SHARED=new\nCUW_T_ONLY_B=2\n")
    rep = load_env_files([str(a), str(b)])
    import os as _os
    assert _os.environ["CUW_T_SHARED"] == "new" and _os.environ["CUW_T_ONLY_A"] == "1" and _os.environ["CUW_T_ONLY_B"] == "2"
    assert _os.environ["CUW_T_AMBIENT"] == "from-process"  # the process environment still wins, as with one file
    assert rep["files"] == [str(a), str(b)] and "CUW_T_SHARED" in rep["loaded"] and "CUW_T_AMBIENT" in rep["kept"]
    assert "new" not in json.dumps(rep) and "old" not in json.dumps(rep)
    for n in ("CUW_T_SHARED", "CUW_T_ONLY_A", "CUW_T_ONLY_B"):
        monkeypatch.delenv(n, raising=False)


# ---------------------------------------------------------------- streaming playback (stream_play, the default)
def drive(b, clk, units):
    """step each unit; a model turn started by a step is let finish before the next unit (deterministic)."""
    ev = []
    for u in units:
        clk.t += 1.0
        ev += b.step(u, [])
        if b._stream is not None and b._stream.thread is not None:
            b._stream.thread.join(5)
    return ev


class GatedClient(FakeClient):
    """Yields the script up to a ``("gate",)`` marker, then waits until ``gate`` is set: the model is still generating."""

    def __init__(self, scripts):
        super().__init__(scripts)
        self.gate = threading.Event()

    def turn(self, payload):
        self.payloads.append(json.loads(json.dumps(payload)))
        for ev in self.scripts.pop(0):
            if ev == ("gate",):
                assert self.gate.wait(5)
                continue
            yield ev


def _start_gated(script, tmp_path, more=()):
    clk = Clock()
    voice = FakeFish()
    c = GatedClient([script, *more])
    b = Qwen3OmniBackend(client=c, fish=voice, tts="fish", clock=clk, eot_silence_s=0.6, metrics_path=str(tmp_path / "m.jsonl"))
    b.start("p", TOOLS)
    ev = []
    for u in [unit(1.0), SIL, SIL]:  # the user's turn ends; the model turn starts in its thread
        clk.t += 1.0
        ev += b.step(u, [])
    assert b._stream is not None
    for _ in range(100):  # the first sentence's voice comes back while the model is held at the gate
        with b._stream.lock:
            if b._stream.arrived:
                break
        time.sleep(0.01)
    clk.t += 1.0
    ev += b.step(SIL, [])  # releases the first sentence (it may already have gone out on the step before)
    return b, c, clk, voice, ev


def test_stream_first_sentence_plays_before_generation_ends(tmp_path):
    s1 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "I will open the file now. "}, ("gate",),
          {"ev": "text", "text": "Then I will read it."}, {"ev": "done", "text": "x", "metrics": {}}]
    b, c, clk, voice, ev = _start_gated(s1, tmp_path)
    assert not b._stream.done  # still generating
    assert [e.text for e in ev if isinstance(e, TextOut)] == ["I will open the file now."] and any(isinstance(e, AudioOut) for e in ev)
    assert not any(isinstance(e, TurnEnd) for e in ev)  # a gap between sentences is not the end of the turn
    clk.t += 1.0
    ev = b.step(SIL, [])  # sentence 1 fully released, model still held: still no TurnEnd
    assert not any(isinstance(e, TurnEnd) for e in ev)
    c.gate.set()
    b._stream.thread.join(5)
    ev = drive(b, clk, [SIL, SIL, SIL])
    assert [e.text for e in ev if isinstance(e, TextOut)] == ["Then I will read it."] and any(isinstance(e, TurnEnd) for e in ev)
    turn = [json.loads(x) for x in (tmp_path / "m.jsonl").read_text().splitlines() if '"kind": "turn"' in x][0]
    assert turn["stream_play"] is True and turn["ready_to_first_play_s"] < turn["turn_wall_s"]
    assert turn["first_audio_play_s"] >= turn["ready_to_first_play_s"] and b.messages[-1]["content"] == "I will open the file now. Then I will read it."


def test_stream_barge_in_while_generating_drops_the_rest(tmp_path):
    s1 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "I will open the file now. "}, ("gate",),
          {"ev": "text", "text": "Then I will read it to you slowly."}, {"ev": "done", "text": "x", "metrics": {}}]
    s2 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "Okay."}, {"ev": "done", "text": "Okay.", "metrics": {}}]
    b, c, clk, voice, ev = _start_gated(s1, tmp_path, more=[s2])  # sentence 1 (0.5 s) plays
    assert any(isinstance(e, AudioOut) for e in ev)
    clk.t += 1.0
    b.step(unit(1.0), [])  # the user cuts in while the model is still generating
    assert b._stream.cut
    c.gate.set()
    b._stream.thread.join(5)
    ev = drive(b, clk, [SIL, SIL, SIL, SIL])
    said = [e.text for e in ev if isinstance(e, TextOut)]
    assert "Then I will read it to you slowly." not in said and "Okay." in said  # the rest is dropped, the next turn runs
    msgs = c.payloads[1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"] and msgs[1]["content"] == "I will open the file now."
    recs = [json.loads(x) for x in (tmp_path / "m.jsonl").read_text().splitlines()]
    assert any(r["kind"] == "barge_in" and r.get("while_generating") for r in recs)
    # cancel on barge-in: the generation is closed at the cut, so the rest is never voiced at all
    assert "Then I will read it to you slowly." not in voice.texts
    assert any(r["kind"] == "barge_in" and r.get("cancelled") for r in recs)
    assert any(r["kind"] == "turn" and r.get("cut_while_generating") and r.get("cancelled") for r in recs)


def test_stream_tool_call_after_speech(tmp_path):
    s1 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "I am opening the file for you now. "}, ("gate",),
          {"ev": "tool_call", "name": "click", "arguments": {"x": 3}}, {"ev": "done", "text": "x", "metrics": {}}]
    s2 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "It is open."}, {"ev": "done", "text": "It is open.", "metrics": {}}]
    b, c, clk, voice, ev = _start_gated(s1, tmp_path, more=[s2])
    assert any(isinstance(e, AudioOut) for e in ev) and not any(isinstance(e, ToolCall) for e in ev)
    c.gate.set()
    b._stream.thread.join(5)
    ev = drive(b, clk, [SIL])
    calls = [e for e in ev if isinstance(e, ToolCall)]
    assert len(calls) == 1 and calls[0].name == "click" and calls[0].args == {"x": 3}
    b.tool_result(calls[0].call_id, "click", '{"ok": true}')
    ev = drive(b, clk, [SIL, SIL, SIL])
    assert "It is open." in [e.text for e in ev if isinstance(e, TextOut)]
    roles = [m["role"] for m in c.payloads[1]["messages"]]
    assert roles == ["user", "assistant", "tool"] and c.payloads[1]["messages"][1]["tool_calls"][0]["name"] == "click"


def test_stream_play_false_keeps_the_old_order():
    clk = Clock()
    s1 = [{"ev": "first_token", "t_s": 0.1}, {"ev": "text", "text": "I will open the file now. "},
          {"ev": "text", "text": "Then I will read it."}, {"ev": "done", "text": "x", "metrics": {}}]
    b = Qwen3OmniBackend(client=FakeClient([s1]), fish=FakeFish(), tts="fish", clock=clk, eot_silence_s=0.6, stream_play="false")
    b.start("p", TOOLS)
    ev = run_units(b, clk, [unit(1.0), SIL, SIL])
    assert b._stream is None and b.turn_log and b.turn_log[0]["stream_play"] is False
    assert [e.text for e in ev if isinstance(e, TextOut)][:1] == ["I will open the file now."]


def test_openrouter_reference_clip_and_content_type_rate(monkeypatch, tmp_path):
    from live_bridge.backends.qwen3omni import OpenRouterFishClient

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-secret-123")
    (tmp_path / "her.wav").write_bytes(b"RIFFfakewav")
    (tmp_path / "her.txt").write_text("Hello, this is her reference.\n")
    seen = {}
    srv = _fake_openrouter(tone16(0.5), seen, headers={"Content-Type": "audio/pcm;rate=16000;channels=1"})
    try:
        c = OpenRouterFishClient(2e-6, f"http://127.0.0.1:{srv.server_address[1]}/api/v1", ref_voice="her", voices_dir=str(tmp_path))
        pcm, first, total = c.synth("Hi.")
    finally:
        srv.shutdown()
    refs = seen["body"]["input_references"]
    assert "voice" not in seen["body"] and refs[0]["type"] == "input_audio"
    assert refs[0]["input_audio"]["data"] == "data:audio/wav;base64," + base64.b64encode(b"RIFFfakewav").decode()
    assert refs[1] == {"type": "text", "text": "Hello, this is her reference."}
    assert abs(len(pcm) / 2 - 8000 * 24000 / 16000) < 10  # rate from the Content-Type, not the 44100 default
    assert "RIFF" not in repr(c) and "her" in repr(c)
    with pytest.raises(ValueError):
        OpenRouterFishClient(2e-6, ref_voice="her", voice="v", voices_dir=str(tmp_path))
    with pytest.raises(FileNotFoundError):
        OpenRouterFishClient(2e-6, ref_voice="nobody", voices_dir=str(tmp_path))



def test_sidecar_stops_the_turn_when_the_client_goes_away():
    """a cancelled turn (the bridge closes the connection on barge-in) must close engine.turn at once, so its
 generation stops and the next turn does not queue behind it."""
    import socket

    closed = threading.Event()

    class SlowEngine:
        def health(self):
            return {"ok": True, "talker": False}

        def turn(self, req):
            try:
                for i in range(2000):
                    yield {"ev": "text", "text": "x" * 512}
                    time.sleep(0.01)
            finally:
                closed.set()

    srv = serve(SlowEngine(), 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        s = socket.create_connection(("127.0.0.1", srv.server_address[1]))
        body = b'{"messages": []}'
        s.sendall(b"POST /v1/turn HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        s.recv(4096)
        s.close()  # the bridge's cancel
        assert closed.wait(10)  # the generator was closed long before its 20 s of output
    finally:
        srv.shutdown()


# ==================== audio_in=all: the whole input audio, and a turn on the end of any sound
class NoSpeech:
    """A speech detector that never hears speech (as Silero does for a piano): only the sound tracker can start a turn."""
    in_speech, audio_t, eot_frames = False, 0.0, 30

    def reset(self):
        pass

    def feed(self, pcm):
        self.audio_t += len(pcm) / 2 / 16000
        return []


def _user_audio_s(payload):
    parts = [c for m in payload["messages"] if m["role"] == "user" for c in m["content"] if c["type"] == "audio"]
    return sum(len(base64.b64decode(c["pcm16_16k_b64"])) for c in parts) / 2 / 16000


def test_all_audio_a_played_phrase_starts_a_turn_with_everything_since():
    clk = Clock()
    s1 = [{"ev": "text", "text": "Nice."}, audio_ev(0.5), {"ev": "done", "text": "Nice.", "metrics": {}}]
    b = mk([s1], clk)
    b.vad = NoSpeech()
    run_units(b, clk, [SIL, unit(1.0), unit(1.0)])  # a piano phrase the speech detector does not take as speech
    assert not b.client.payloads
    run_units(b, clk, [SIL, SIL])
    assert len(b.client.payloads) == 1
    assert b.turn_log[0]["trigger"] == "sound" and b.turn_log[0]["audio_in"] == "all"
    assert _user_audio_s(b.client.payloads[0]) >= 3.0  # the leading silence, the phrase and its tail, not a cut-out


def test_speech_mode_keeps_the_old_behaviour():
    clk = Clock()
    b = mk([], clk, audio_in="speech")
    b.vad = NoSpeech()
    run_units(b, clk, [SIL, unit(1.0), unit(1.0), SIL, SIL, SIL])
    assert not b.client.payloads  # only speech ends a user turn, as before


def test_all_audio_speech_turn_carries_the_whole_stretch_not_the_segment():
    clk = Clock()
    s = [{"ev": "text", "text": "Yes."}, audio_ev(0.5), {"ev": "done", "text": "Yes.", "metrics": {}}]
    b_all, b_sp = mk([list(s)], clk), mk([list(s)], Clock(), audio_in="speech")
    units = [SIL, SIL, SIL, unit(1.0), SIL, SIL]
    run_units(b_all, clk, units)
    run_units(b_sp, b_sp.clock, units)
    a, sp = _user_audio_s(b_all.client.payloads[0]), _user_audio_s(b_sp.client.payloads[0])
    assert b_all.turn_log[0]["trigger"] == "user" and a > sp + 2.0


def test_all_audio_keeps_the_newest_40_s():
    clk = Clock()
    s1 = [{"ev": "text", "text": "Ok."}, {"ev": "done", "text": "Ok.", "metrics": {}}]
    b = mk([s1], clk)
    b.vad = NoSpeech()
    run_units(b, clk, [SIL] * 45 + [unit(1.0), SIL, SIL])
    assert 39.5 <= _user_audio_s(b.client.payloads[0]) <= 40.0


def test_all_audio_tool_turn_without_sound_sends_no_audio():
    clk = Clock()
    s1 = [{"ev": "tool_call", "name": "click", "arguments": {"x": 1}}, {"ev": "done", "text": "", "metrics": {}}]
    s2 = [{"ev": "text", "text": "Done."}, {"ev": "done", "text": "Done.", "metrics": {}}]
    b = mk([s1, s2], clk)
    ev = run_units(b, clk, [SIL, unit(1.0), SIL, SIL])
    call = [e for e in ev if isinstance(e, ToolCall)][0]
    run_units(b, clk, [SIL, SIL])
    b.tool_result(call.call_id, "click", '{"ok": true}')
    run_units(b, clk, [SIL, SIL])
    p2 = b.client.payloads[1]
    assert p2["messages"][-1]["role"] == "tool" and b.turn_log[-1]["trigger"] == "tool_result"
