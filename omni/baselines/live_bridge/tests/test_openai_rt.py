"""The ``openai`` streaming backend against a fake OpenAI server on 127.0.0.1 (no network, no key, no cost).

The fake replays plausible Live API events (``session.started``, output audio and transcript deltas,
``response.event`` wrapping a delegated Responses stream with a function call, ``session.usage.updated``,
``session.closed``) and Realtime API events (``session.updated``, ``response.output_audio.delta``,
``response.output_item.done`` with a function call, ``response.done`` with usage). The harness's own wire
client drives the bridge, as in ``test_wire.py``. Also: two sessions at once, a refused session, and that the
key never reaches a log.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import time
import math
import struct
from pathlib import Path

import pytest
from websockets.asyncio.server import serve

from tau2.voice.audio_native.gemini.events import GeminiAudioDeltaEvent, GeminiExtendedUsageEvent, \
    GeminiFunctionCallDoneEvent

from .conftest import free_port, run_bridge
from .test_wire import Client, price

FAKE_KEY = "sk-fake-test-0123456789abcdef"
KEY_ENV = "BRIDGE_TEST_OAI_KEY"


def tone24(seconds: float) -> bytes:
    n = int(24000 * seconds)
    return struct.pack(f"<{n}h", *(int(6000 * math.sin(2 * math.pi * 440 * i / 24000)) for i in range(n)))


def b64(x: bytes) -> str:
    return base64.b64encode(x).decode("ascii")


class FakeOpenAI:
    """Records every client event; scripted replies per protocol."""

    def __init__(self, protocol: str, refuse: bool = False):
        self.protocol = protocol
        self.refuse = refuse
        self.sessions: list[dict] = []

    async def handler(self, ws) -> None:
        rec = {"path": ws.request.path, "auth": ws.request.headers.get("Authorization"), "events": []}
        self.sessions.append(rec)
        await (self.live(ws, rec) if self.protocol == "live" else self.realtime(ws, rec))

    async def _recv(self, ws, rec):
        ev = json.loads(await ws.recv())
        rec["events"].append(ev)
        return ev

    async def _until(self, ws, rec, pred):
        while True:
            ev = await self._recv(ws, rec)
            if pred(ev):
                return ev

    async def _appends(self, ws, rec, kind: str, n: int) -> None:
        seen = 0
        while seen < n:
            if (await self._recv(ws, rec))["type"] == kind:
                seen += 1

    async def live(self, ws, rec) -> None:
        start = await self._recv(ws, rec)
        if self.refuse:
            await ws.send(json.dumps({"type": "error", "event_id": "e0", "error": {
                "type": "invalid_request_error", "code": "invalid_api_key",
                "message": f"Incorrect API key provided: {FAKE_KEY}."}}))
            await ws.close()
            return
        s = start["session"]
        await ws.send(json.dumps({"type": "session.started", "event_id": "e1", "session": {
            "id": "sess_1", "expires_at": 0, "model": s["model"], "status": "active",
            "delegation": s["delegation"], "audio": s["audio"]}}))
        await self._appends(ws, rec, "session.input_audio.append", 5)
        for _ in range(5):
            await ws.send(json.dumps({"type": "session.output_audio.delta", "delta": b64(tone24(0.1))}))
        for d in ("Let me ", "check."):
            await ws.send(json.dumps({"type": "session.output_transcript.delta", "event_id": "e", "delta": d,
                                      "start_ms": 0, "end_ms": 10}))
        await ws.send(json.dumps({"type": "session.delegation.created", "event_id": "e2", "offset_ms": 900,
                                  "delegation": {"id": "dlg_a", "target": "responses", "type": "delegation",
                                                 "response_id": "resp_1"}}))
        inner = [
            {"type": "response.created", "response": {"id": "resp_1", "status": "in_progress"}},
            {"type": "response.output_item.done", "output_index": 0, "item": {
                "type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "echo",
                "arguments": "{\"text\": \"hi\"}", "status": "completed"}},
            {"type": "response.completed", "response": {"id": "resp_1", "status": "completed", "usage": {
                "input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200,
                "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 150}}}},
        ]
        for ev in inner:
            await ws.send(json.dumps({"type": "response.event", "event_id": "e3", "delegation_id": "dlg_a",
                                      "event": ev}))
        await ws.send(json.dumps({"type": "session.usage.updated", "event_id": "e4", "usage": {"seconds": 1.5}}))
        await self._until(ws, rec, lambda e: e["type"] == "response.item.create")
        await self._until(ws, rec, lambda e: e["type"] == "response.create")
        for ev in ({"type": "response.created", "response": {"id": "resp_2"}},
                   {"type": "response.completed", "response": {"id": "resp_2", "status": "completed", "usage": {
                       "input_tokens": 1100, "output_tokens": 50, "total_tokens": 1150}}}):
            await ws.send(json.dumps({"type": "response.event", "event_id": "e5", "delegation_id": "dlg_a",
                                      "event": ev}))
        await ws.send(json.dumps({"type": "session.output_audio.delta", "delta": b64(tone24(0.3))}))
        await ws.send(json.dumps({"type": "session.output_transcript.delta", "event_id": "e6", "delta": "Done.",
                                  "start_ms": 0, "end_ms": 10}))
        await self._until(ws, rec, lambda e: e["type"] == "session.close")
        await ws.send(json.dumps({"type": "session.closed", "event_id": "e7", "reason": "close_requested",
                                  "session": {"id": "sess_1"}, "usage": {"seconds": 3.25}}))
        await ws.close()

    async def realtime(self, ws, rec) -> None:
        await ws.send(json.dumps({"type": "session.created", "session": {"model": "x"}}))
        upd = await self._recv(ws, rec)
        await ws.send(json.dumps({"type": "session.updated", "session": upd["session"]}))
        await self._appends(ws, rec, "input_audio_buffer.append", 5)
        await ws.send(json.dumps({"type": "response.created", "response": {"id": "r1"}}))
        await ws.send(json.dumps({"type": "response.output_audio.delta", "response_id": "r1",
                                  "delta": b64(tone24(0.5))}))
        await ws.send(json.dumps({"type": "response.output_audio_transcript.delta", "response_id": "r1",
                                  "delta": "One moment."}))
        await ws.send(json.dumps({"type": "response.output_item.done", "response_id": "r1", "item": {
            "type": "function_call", "call_id": "call_9", "name": "echo", "arguments": "{\"text\": \"yo\"}"}}))
        await ws.send(json.dumps({"type": "response.function_call_arguments.done", "response_id": "r1",
                                  "call_id": "call_9", "name": "echo", "arguments": "{\"text\": \"yo\"}"}))
        await ws.send(json.dumps({"type": "response.done", "response": {"id": "r1", "status": "completed", "usage": {
            "input_tokens": 900, "output_tokens": 120, "input_token_details": {
                "text_tokens": 600, "audio_tokens": 300, "image_tokens": 0, "cached_tokens": 0},
            "output_token_details": {"text_tokens": 20, "audio_tokens": 100}}}}))
        await self._until(ws, rec, lambda e: e["type"] == "conversation.item.create")
        await self._until(ws, rec, lambda e: e["type"] == "response.create")
        await ws.send(json.dumps({"type": "response.output_audio.delta", "response_id": "r2",
                                  "delta": b64(tone24(0.2))}))
        await ws.send(json.dumps({"type": "response.done", "response": {"id": "r2", "status": "completed", "usage": {
            "input_tokens": 50, "output_tokens": 30, "input_token_details": {"text_tokens": 50},
            "output_token_details": {"audio_tokens": 30}}}}))
        try:
            while True:
                await self._recv(ws, rec)
        except Exception:
            pass


def _bridge_args(port: int, protocol: str) -> list[str]:
    path = "/v1/live/sessions" if protocol == "live" else "/v1/realtime"
    return ["--backend", "openai", "--no-delegation",
            "--backend-opt", f"protocol={protocol}", "--backend-opt", f"url=ws://127.0.0.1:{port}{path}",
            "--backend-opt", f"api_key_env={KEY_ENV}", "--backend-opt", "turn_gap_ms=500"]


async def _run_call(c: Client, final_text: str) -> None:
    res = await c.provider.connect()
    assert res.accepted, res
    fc = await c.wait(lambda: [se.event for se in c.events if isinstance(se.event, GeminiFunctionCallDoneEvent)],
                      timeout=15)
    assert len(fc) == 1 and fc[0].name == "echo"
    call_id = fc[0].call_id
    await c.wait(lambda: "turn_complete" in c.kinds(), timeout=10)  # the first spoken turn ends on its own
    await c.session.send_tool_response(call_id, "echo", {"output": {"status": "queued"}}, will_continue=True)
    await c.session.send_tool_response(call_id, "echo", {"output": {"status": "completed", "echo": "hi"}})
    await c.wait(lambda: final_text in "".join(t or "" for t in c.texts()) and
                 c.kinds().count("turn_complete") >= 2, timeout=15)


def _check_logs(bridge, n: int) -> list[list[dict]]:
    logs = bridge.wait_closed(n, timeout=20)
    for text in (bridge.stdout_path.read_text(), *(p.read_text() for p in bridge.log_dir.glob("*.jsonl"))):
        assert FAKE_KEY not in text
    return logs


def test_live_protocol(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    port = free_port()
    fake = FakeOpenAI("live")
    with run_bridge(tmp_path, *_bridge_args(port, "live"), stub=False) as bridge:
        assert bridge.health()["backend"] == "openai"

        async def scenario():
            async with serve(fake.handler, "127.0.0.1", port):
                c = Client(bridge, tmp_path)
                await _run_call(c, "Done.")
                audio = sum(len(se.event.data) for se in c.events if isinstance(se.event, GeminiAudioDeltaEvent))
                assert audio == 2 * 24000 * 0.8  # 0.5 s then 0.3 s of 24 kHz PCM16
                assert "".join(t or "" for t in c.texts()) == "Let me check.Done."
                usage = [dict(se.payload) for se in c.events if isinstance(se.event, GeminiExtendedUsageEvent)]
                await c.provider.close()
                await asyncio.sleep(0.5)
                return usage

        usage = asyncio.run(scenario())
        logs = _check_logs(bridge, 1)
    (rec,) = fake.sessions
    assert rec["auth"] == f"Bearer {FAKE_KEY}" and rec["path"] == "/v1/live/sessions"
    start = rec["events"][0]
    assert start["type"] == "session.start"
    s = start["session"]
    assert s["model"] == "gpt-live-1" and s["instructions"].startswith("You are a test agent.\n\n# Backend work")
    assert "- echo: Echo the text." in s["instructions"] and "Generate <|SpawnThinking|> when:" in s["instructions"]
    assert s["audio"]["format"] == {"type": "audio/pcm", "rate": 24000}
    r = s["delegation"]["responses"]
    assert s["delegation"]["type"] == "responses" and r["model"] == "gpt-6-astra"
    assert r["reasoning"] == {"effort": "medium"} and r["instructions"] == "You are a test agent."
    assert r["tools"] == [{"type": "function", "name": "echo", "description": "Echo the text.", "parameters": {
        "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}]
    out = [e for e in rec["events"] if e["type"] == "response.item.create"]
    assert len(out) == 1 and out[0]["item"]["call_id"] == "call_1"  # the interim ack was not forwarded
    assert json.loads(out[0]["item"]["output"]) == {"output": {"status": "completed", "echo": "hi"}}
    appends = [e for e in rec["events"] if e["type"] == "session.input_audio.append"]
    assert all(len(base64.b64decode(e["audio"])) == 4800 for e in appends)  # 100 ms at 24 kHz
    # usage seen by the harness: two Responses deltas (TEXT) and the Live audio in ms (AUDIO)
    text = [u for u in usage if u.get("text_tokens")]
    assert [(u["text_tokens"], u["response_token_count"]) for u in text] == [(1000, 200), (1100, 50)]
    audio = [u["audio_tokens"] for u in usage if u.get("audio_tokens")]
    assert audio[0] == 1500
    close = logs[0][-1]
    assert close["backend_usage_in"]["TEXT"] == 2100 and close["backend_usage_out"]["TEXT"] == 250
    assert close["backend_usage_in"]["AUDIO"] == 3250  # the final session.closed total, in ms
    assert price({"prompt_token_count": 1000, "prompt_tokens_details": [{"modality": "TEXT", "token_count": 1000}],
                  "response_token_count": 200}) > 0


def test_realtime_protocol(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    port = free_port()
    fake = FakeOpenAI("realtime")
    with run_bridge(tmp_path, *_bridge_args(port, "realtime"), "--backend-opt", "model=gpt-realtime-2",
                    "--backend-opt", "reasoning_effort=low", stub=False) as bridge:
        async def scenario():
            async with serve(fake.handler, "127.0.0.1", port):
                c = Client(bridge, tmp_path)
                await _run_call(c, "One moment.")
                usage = [dict(se.payload) for se in c.events if isinstance(se.event, GeminiExtendedUsageEvent)]
                fcs = [se for se in c.events if isinstance(se.event, GeminiFunctionCallDoneEvent)]
                await c.provider.close()
                return usage, fcs

        usage, fcs = asyncio.run(scenario())
        _check_logs(bridge, 1)
    assert len(fcs) == 1  # output_item.done and arguments.done for one call surface once
    (rec,) = fake.sessions
    assert rec["path"].startswith("/v1/realtime?model=gpt-realtime-2")
    s = rec["events"][0]["session"]
    assert s["reasoning"] == {"effort": "low"} and s["audio"]["input"]["turn_detection"] == {"type": "server_vad"}
    assert s["tools"][0]["name"] == "echo"
    assert usage[0]["prompt_tokens_details"] == [{"modality": "TEXT", "token_count": 600},
                                                 {"modality": "AUDIO", "token_count": 300}]
    assert usage[0]["response_tokens_details"] == [{"modality": "TEXT", "token_count": 20},
                                                   {"modality": "AUDIO", "token_count": 100}]


def test_two_sessions_at_once(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    port = free_port()
    fake = FakeOpenAI("live")
    with run_bridge(tmp_path, *_bridge_args(port, "live"), stub=False) as bridge:
        async def scenario():
            async with serve(fake.handler, "127.0.0.1", port):
                a, b = Client(bridge, tmp_path / "a"), Client(bridge, tmp_path / "b")
                (tmp_path / "a").mkdir()
                (tmp_path / "b").mkdir()
                await asyncio.gather(_run_call(a, "Done."), _run_call(b, "Done."))
                assert bridge.health()["active_sessions"] == 2
                await asyncio.gather(a.provider.close(), b.provider.close())

        asyncio.run(scenario())
        _check_logs(bridge, 2)
    assert len(fake.sessions) == 2


def test_refused_session_closes_cleanly(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    port = free_port()
    fake = FakeOpenAI("live", refuse=True)
    with run_bridge(tmp_path, *_bridge_args(port, "live"), stub=False) as bridge:
        async def scenario():
            async with serve(fake.handler, "127.0.0.1", port):
                c = Client(bridge, tmp_path)
                res = await c.provider.connect()
                assert not res.accepted
                with contextlib.suppress(Exception):
                    await c.provider.close()

        asyncio.run(scenario())
        end = time.monotonic() + 10  # a session refused at start has no close record; under load its line lands late
        logs = bridge.session_logs()
        while not any(r["kind"] == "backend_start_failed" for r in (logs[0] if logs else [])) and time.monotonic() < end:
            time.sleep(0.1)
            logs = bridge.session_logs()
        for text in (bridge.stdout_path.read_text(), *(p.read_text() for p in bridge.log_dir.glob("*.jsonl"))):
            assert FAKE_KEY not in text
    failed = [r for r in logs[0] if r["kind"] == "backend_start_failed"]
    assert failed and "invalid_api_key" in failed[0]["error"] and "sk-fa***" in failed[0]["error"]
