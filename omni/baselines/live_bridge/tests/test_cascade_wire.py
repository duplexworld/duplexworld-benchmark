"""The bridge with --backend cascade over the real Gemini-shaped websocket, against loopback fakes of the three parts.

A fake Qwen3-ASR server (/v1/audio/transcriptions), a fake OpenAI-compatible brain (/v1/chat/completions, SSE) and a
fake local Fish (/health, /v1/audio/speech). A spoken request ends in a tool call; the tool response brings a spoken
reply. No GPU, no network beyond 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import base64
import json

from websockets.asyncio.client import connect

from .conftest import run_bridge
from .test_cascade import serve, sse
from .test_qwen3omni_wire import tone
from .test_wire import SETUP


def test_cascade_spoken_request_tool_call_spoken_reply(tmp_path):
    turns = [
        [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "x", "function": {"name": "echo", "arguments": '{"text": "hi"}'}}]}}]}, "[DONE]"],
        [{"choices": [{"delta": {"content": "The tool said hi to you."}}]}, "[DONE]"],
    ]
    asr, A, asr_url = serve({("GET", "/v1/models"): lambda b: b'{"data": [{"id": "Qwen/Qwen3-ASR-1.7B"}]}',
                             ("POST", "/v1/audio/transcriptions"): lambda b: b'{"text": "language English<asr_text>Say hi."}'})
    brain, B, brain_url = serve({("GET", "/v1/models"): lambda b: b'{"data": [{"id": "Qwen/Qwen3.8-27B-FP8"}]}',
                                 ("POST", "/v1/chat/completions"): lambda b: sse(turns.pop(0))})
    fish, F, fish_url = serve({("GET", "/health"): lambda b: b'{"status": "healthy"}'})

    def speech(_b):
        return b"\x20\x00" * 24000

    F.routes[("POST", "/v1/audio/speech")] = speech
    orig = F._reply

    def reply(self, status, body, ctype="application/json"):
        if self.path == "/v1/audio/speech":
            self.send_response(status)
            self.send_header("X-Sample-Rate", "24000")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        orig(self, status, body, ctype)

    F._reply = reply
    metrics = tmp_path / "turns.jsonl"
    try:
        opts = []
        for kv in (f"asr_url={asr_url}/v1", f"brain_url={brain_url}/v1", "voice=fish_local", f"fish_url={fish_url}",
                   f"fish_voices_dir={tmp_path}", "turn=energy", "eot_silence_s=0.6", f"metrics_path={metrics}"):
            opts += ["--backend-opt", kv]
        with run_bridge(tmp_path, "--backend", "cascade", "--no-delegation", *opts, stub=False) as bridge:
            async def go():
                got = {"tool": None, "audio": 0, "turn_complete": False}
                async with connect(bridge.endpoint + "?key=local", max_size=None) as ws:
                    await ws.send(json.dumps(SETUP))
                    assert "setupComplete" in json.loads(await ws.recv())

                    async def send(pcm):
                        for i in range(0, len(pcm), 3200):
                            await ws.send(json.dumps({"realtimeInput": {"audio": {
                                "mimeType": "audio/pcm;rate=16000", "data": base64.b64encode(pcm[i:i + 3200]).decode()}}}))

                    async def pace():  # a live caller keeps streaming (silence): the bridge steps on arriving audio
                        while True:
                            await send(b"\x00" * 3200)
                            await asyncio.sleep(0.1)

                    await send(b"\x00" * 32000 + tone(1.0) + b"\x00" * 64000)
                    pacer = asyncio.create_task(pace())
                    while got["tool"] is None:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 20))
                        if "toolCall" in m:
                            got["tool"] = m["toolCall"]["functionCalls"][0]
                    await ws.send(json.dumps({"toolResponse": {"functionResponses": [
                        {"id": got["tool"]["id"], "name": "echo", "response": {"echoed": "hi"}}]}}))
                    while not got["turn_complete"]:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 20))
                        sc = m.get("serverContent") or {}
                        got["audio"] += len((sc.get("modelTurn") or {}).get("parts") or [])
                        got["turn_complete"] = bool(sc.get("turnComplete"))
                    pacer.cancel()
                return got

            got = asyncio.run(go())
    finally:
        for s in (asr, brain, fish):
            s.shutdown()
    assert got["tool"]["name"] == "echo" and got["tool"]["args"] == {"text": "hi"}
    assert got["audio"] >= 1 and got["turn_complete"]
    r1, r2 = (json.loads(s["body"]) for s in B.seen)
    assert r1["messages"][1] == {"role": "user", "content": "Say hi."} and r1["tools"][0]["function"]["name"] == "echo"
    assert r2["messages"][-1]["role"] == "tool" and r2["messages"][-2]["tool_calls"][0]["function"]["name"] == "echo"
    assert json.loads(F.seen[0]["body"])["input"] == "The tool said hi to you."
    recs = [json.loads(line) for line in metrics.read_text().splitlines()]
    turns_logged = [r for r in recs if r.get("kind") == "turn"]
    assert turns_logged[0]["asr_text"] == "Say hi." and turns_logged[0]["tool_calls"] == ["echo"]
