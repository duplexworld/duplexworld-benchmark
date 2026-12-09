#!/usr/bin/env python3
"""Offline smoke test of a live-bridge backend: no model call, no key, no GPU needed for the template, nothing billed.

Plain version: before a backend takes a real call, check that it speaks the bridge's language. Step 1 checks the
object (it has the right methods, answers one second of silence with well-formed events). Step 2 (``--wire``) starts the
real bridge server on 127.0.0.1 in front of it and plays a short fake call through the same websocket protocol the
benchmark harness uses, with the harness's side played by this script: audio in, audio out, text, turn end, a tool call
and its result.

  cd <package root>
  env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s tools/evaluate/smoke_backend.py --module template_backend --wire

``--module`` is the file name under ``baselines/live_bridge/backends/`` without ``.py``. ``--opt KEY=VALUE`` (repeatable)
is passed as ``--backend-opt``; the default ``--opt demo=on`` makes the template speak and call a tool so every path is
exercised; pass your own options for your backend (a real backend that needs weights needs its environment and GPU).
The module name does not have to be in ``BACKENDS`` for this test: the script adds it for the run only. To use the backend
with the real bridge you must add it to ``BACKENDS`` in ``backends/__init__.py`` (see docs/EVALUATE_YOUR_MODEL.md).
Exit code 0 means every check passed.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import importlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

OMNI = Path(__file__).resolve().parents[2]
BASELINES = OMNI / "baselines"
sys.path[:0] = [str(BASELINES), str(OMNI / "harness" / "src")]

LIVE_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
ECHO_TOOL = {"type": "function", "function": {"name": "echo", "description": "Echo the text.",
             "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}
FAILS: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("PASS  " if ok else "FAIL  ") + what)
    if not ok:
        FAILS.append(what)


def parse_opts(items: list[str]) -> dict:
    out = {}
    for it in items:
        k, _, v = it.partition("=")
        out[k] = v
    return out


def object_checks(module: str, opts: dict) -> None:
    """The interface checks the bridge's own loader makes, then one second of silence through ``step``."""
    from live_bridge.backends import base

    mod = importlib.import_module(f"live_bridge.backends.{module}")
    factory = getattr(mod, "make_backend", None) or getattr(mod, f"{module.capitalize()}Backend", None)
    check(factory is not None, f"{module} defines make_backend (or {module.capitalize()}Backend)")
    if factory is None:
        return
    be = factory(model_path=None, **opts)
    if getattr(be, "streaming", False):
        check(hasattr(be, "open_session"), "streaming backend has open_session (a streaming backend is not stepped; wire test only)")
        return
    for attr in ("name", "start", "step", "tool_result", "inject_backend_text", "close"):
        check(hasattr(be, attr), f"backend has {attr!r}")
    check(isinstance(be, base.Backend), "backend satisfies backends.base.Backend")
    be.start("You are a test agent.", [ECHO_TOOL])
    silence = b"\x00\x00" * base.IN_RATE
    check(len(silence) == base.STEP_BYTES, f"one step is {base.STEP_BYTES} bytes (1.0 s of 16 kHz PCM16)")
    allowed = (base.AudioOut, base.TextOut, base.ToolCall, base.Delegate, base.TurnEnd, base.Usage, base.Interrupted, base.ToBrain)
    seen = []
    for _ in range(4):
        evs = be.step(silence, [])
        check(isinstance(evs, list), "step returns a list")
        for e in evs:
            check(isinstance(e, allowed), f"event type {type(e).__name__} is known to the bridge")
            if isinstance(e, base.AudioOut):
                check(len(e.pcm16_24k) % 2 == 0, "AudioOut is whole PCM16 samples (24 kHz mono)")
            if isinstance(e, base.ToolCall):
                check(bool(e.call_id) and isinstance(e.args, dict), "ToolCall has an id and a dict of arguments")
        seen += evs
    try:
        be.step(b"\x00\x00", [])
        check(False, "step refuses a wrong-sized chunk")
    except ValueError:
        check(True, "step refuses a wrong-sized chunk")
    be.tool_result("c1", "echo", json.dumps({"output": {"status": "completed"}}))
    be.inject_backend_text("a note")
    be.step(silence, [])
    be.close()
    be.start("second session", [])
    be.step(silence, [])
    be.close()
    check(True, "start, step, tool_result, inject_backend_text and close ran; a second session started cleanly")
    print(f"      events over 4 silent steps: {[type(e).__name__ for e in seen] or 'none (silent backend)'}")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def wire_call(port: int, expect_audio: bool) -> dict:
    from websockets.asyncio.client import connect

    got = {"audio_bytes": 0, "text": [], "turn_complete": False, "tool_calls": [], "usage": 0, "setup": False}
    setup = {"setup": {"model": "models/gander",
                       "generationConfig": {"responseModalities": ["AUDIO"], "mediaResolution": "MEDIA_RESOLUTION_HIGH"},
                       "systemInstruction": {"parts": [{"text": "You are a test agent."}]},
                       "tools": [{"functionDeclarations": [{"name": "echo", "description": "Echo the text.",
                                  "parametersJsonSchema": {"type": "object", "properties": {"text": {"type": "STRING"}},
                                                           "required": ["text"]}}]}],
                       "outputAudioTranscription": {}}}
    chunk = base64.b64encode(b"\x00\x00" * 320).decode()   # 20 ms of silence at 16 kHz
    async with connect(f"ws://127.0.0.1:{port}{LIVE_PATH}", max_size=None) as ws:
        await ws.send(json.dumps(setup))
        first = json.loads(await asyncio.wait_for(ws.recv(), 30))
        got["setup"] = "setupComplete" in first

        async def feed():
            for i in range(50 * 5):   # 5 s of audio
                await ws.send(json.dumps({"realtimeInput": {"audio": {"data": chunk, "mimeType": "audio/pcm;rate=16000"}}}))
                if i % 50 == 0:
                    await asyncio.sleep(0.05)
            await asyncio.sleep(2.5)

        feeder = asyncio.create_task(feed())
        end = time.monotonic() + 25
        while time.monotonic() < end and not feeder.done():
            try:
                raw = await asyncio.wait_for(ws.recv(), 1.0)
            except asyncio.TimeoutError:
                continue
            m = json.loads(raw)
            sc = m.get("serverContent") or {}
            for p in (sc.get("modelTurn") or {}).get("parts") or []:
                inl = p.get("inlineData") or {}
                if str(inl.get("mimeType", "")).startswith("audio/pcm"):
                    got["audio_bytes"] += len(base64.b64decode(inl["data"]))
            if (sc.get("outputTranscription") or {}).get("text"):
                got["text"].append(sc["outputTranscription"]["text"])
            if sc.get("turnComplete"):
                got["turn_complete"] = True
            if "usageMetadata" in m:
                got["usage"] += 1
            for fc in (m.get("toolCall") or {}).get("functionCalls") or []:
                got["tool_calls"].append(fc["name"])
                await ws.send(json.dumps({"toolResponse": {"functionResponses": [
                    {"id": fc["id"], "name": fc["name"], "response": {"output": {"status": "completed"}}}]}}))
        feeder.cancel()
    return got


def wire_checks(module: str, opts: dict, expect_events: bool) -> None:
    port = free_port()
    code = ("import sys, live_bridge.backends as b; b.BACKENDS = tuple(b.BACKENDS) + (%r,); "
            "from live_bridge.server import main; sys.exit(main())" % module)
    cmd = [sys.executable, "-s", "-c", code, "--backend", module, "--host", "127.0.0.1", "--port", str(port),
           "--no-delegation", *sum((["--backend-opt", f"{k}={v}"] for k, v in opts.items()), [])]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AZURE", "OPENAI", "CALC_LUNA"))}
    env.update(PYTHONNOUSERSITE="1", PYTHONPATH=os.pathsep.join([str(BASELINES), str(OMNI / "harness" / "src")]))
    log = open(os.devnull, "w")
    proc = subprocess.Popen(cmd, cwd=BASELINES, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        end = time.monotonic() + 120
        ready = False
        while time.monotonic() < end and proc.poll() is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as r:
                    if json.loads(r.read()).get("ok"):
                        ready = True
                        break
            except OSError:
                time.sleep(0.3)
        check(ready, "the bridge server started in front of the backend and /healthz answers")
        if not ready:
            return
        got = asyncio.run(wire_call(port, expect_events))
        check(got["setup"], "the bridge answered the setup with setupComplete")
        if expect_events:
            check(got["audio_bytes"] > 0, f"model audio reached the client ({got['audio_bytes']} bytes of 24 kHz PCM16)")
            check(bool(got["text"]), f"the output transcript reached the client: {got['text'][:2]}")
            check(got["turn_complete"], "turnComplete was sent after the model's turn")
            check("echo" in got["tool_calls"], "the declared tool call reached the client")
        else:
            print("      (no demo events expected: the backend is silent, so audio, text and tool checks are skipped)")
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--module", default="template_backend", help="module under baselines/live_bridge/backends/ (no .py)")
    ap.add_argument("--opt", action="append", default=None, metavar="KEY=VALUE", help="backend option (repeatable); default demo=on")
    ap.add_argument("--wire", action="store_true", help="also run the real bridge server and play a fake call over the websocket")
    a = ap.parse_args()
    opts = parse_opts(a.opt if a.opt is not None else ["demo=on"])
    object_checks(a.module, opts)
    if a.wire:
        wire_checks(a.module, opts, expect_events=opts.get("demo", "off").lower() in ("on", "1", "true"))
    print("\nALL CHECKS PASSED" if not FAILS else f"\n{len(FAILS)} CHECK(S) FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
