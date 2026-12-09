"""The bridge with --backend qwen3omni against a fake sidecar, over the real Gemini-shaped websocket.

A spoken request ends in a tool call, the tool response brings a spoken reply. No GPU. Run with the other tests.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from websockets.asyncio.client import connect

from .conftest import run_bridge
from .test_wire import SETUP


def tone(sec, rate=16000):
    n = int(rate * sec)
    return struct.pack(f"<{n}h", *(int(9000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(n)))


class Sidecar(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"ok": True, "talker": True, "speaker": "Ethan"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Sidecar.seen.append(req)
        self.send_response(200)
        self.end_headers()
        if req["messages"][-1]["role"] == "tool":
            evs = [{"ev": "text", "text": "The tool said hi."},
                   {"ev": "audio", "pcm24_b64": base64.b64encode(b"\x20\x00" * 24000).decode()},
                   {"ev": "done", "text": "The tool said hi.", "metrics": {}}]
        else:
            evs = [{"ev": "first_token", "t_s": 0.1},
                   {"ev": "tool_call", "name": "echo", "arguments": {"text": "hi"}},
                   {"ev": "done", "text": "", "metrics": {}}]
        for e in evs:
            self.wfile.write((json.dumps(e) + "\n").encode())


def test_spoken_request_tool_call_spoken_reply(tmp_path):
    Sidecar.seen = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Sidecar)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with run_bridge(tmp_path, "--backend", "qwen3omni", "--no-delegation", "--backend-opt", f"sidecar={url}",
                        "--backend-opt", "eot_silence_s=0.6", stub=False) as bridge:
            async def go():
                got = {"tool": None, "audio": 0, "turn_complete": False}
                async with connect(bridge.endpoint + "?key=local", max_size=None) as ws:
                    await ws.send(json.dumps(SETUP))
                    assert "setupComplete" in json.loads(await ws.recv())

                    async def send(pcm):
                        for i in range(0, len(pcm), 3200):
                            await ws.send(json.dumps({"realtimeInput": {"audio": {
                                "mimeType": "audio/pcm;rate=16000",
                                "data": base64.b64encode(pcm[i:i + 3200]).decode()}}}))

                    await send(b"\x00" * 32000 + tone(1.0) + b"\x00" * 64000)
                    while got["tool"] is None:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 20))
                        if "toolCall" in m:
                            got["tool"] = m["toolCall"]["functionCalls"][0]
                    await ws.send(json.dumps({"toolResponse": {"functionResponses": [
                        {"id": got["tool"]["id"], "name": "echo", "response": {"echoed": "hi"}}]}}))
                    await send(b"\x00" * 96000)
                    while not got["turn_complete"]:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 20))
                        sc = m.get("serverContent") or {}
                        got["audio"] += len((sc.get("modelTurn") or {}).get("parts") or [])
                        got["turn_complete"] = bool(sc.get("turnComplete"))
                return got

            got = asyncio.run(go())
    finally:
        srv.shutdown()
    assert got["tool"]["name"] == "echo" and got["tool"]["args"] == {"text": "hi"}
    assert got["audio"] >= 1 and got["turn_complete"]
    assert Sidecar.seen[0]["tools"][0]["function"]["name"] == "echo"
    assert Sidecar.seen[1]["messages"][-1]["role"] == "tool"
