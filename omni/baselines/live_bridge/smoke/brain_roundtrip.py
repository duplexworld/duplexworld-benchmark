"""Fake-harness round trip through a running bridge in brain mode: one spoken request, real screen frames,
every tool call answered by a scripted result, the bridge's audio, text, tool calls and usage recorded.

Plain version: we play the harness's part of a phone call. We dial the bridge exactly as the harness does (same setup
message, same audio and frame messages), say one request, answer any tool call the brain makes with a canned "done",
and write down everything the model says back and what the brain cost. Billed: only the brain's Azure tokens.

 cd baselines
 PYTHONNOUSERSITE=1 var/envs/minicpmo/bin/python -s -m live_bridge.smoke.brain_roundtrip \
 --port 8765 --brain gpt-6-luna --wav delegate_request_16k.wav --out <dir>
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from websockets.asyncio.client import connect

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"
PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"


def gemini_tools(tools: list[dict]) -> list[dict]:
    return [{"functionDeclarations": [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                                       "parametersJsonSchema": t["function"].get("parameters") or {"type": "object"}}
                                      for t in tools]}]


def result_for(name: str, args: dict) -> dict:
    """A canned success in the shape the harness's tools return (status plus a short note)."""
    return {"status": "completed", "result": f"{name} done", "args_seen": args}


async def run(a: argparse.Namespace) -> dict:
    tools = json.loads((FIX / "cuw_studio_tools.json").read_text())
    prompt = Path(a.prompt_file).read_text() if a.prompt_file else (FIX / "cuw_studio_system_prompt.txt").read_text()
    audio, sr = sf.read(FIX / a.wav, dtype="int16")
    assert sr == 16000 and audio.ndim == 1
    frames = [p.read_bytes() for p in sorted((FIX / "frames_30").glob("*.jpg"))]
    brain = f"/brain/{a.brain}" + (f":{a.effort}" if a.effort else "")
    url = f"ws://127.0.0.1:{a.port}{brain}{PATH}?key=local"
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rec = {"url": url.split("?")[0], "wav": a.wav, "events": [], "tool_calls": [], "text": "", "audio_out_s": 0.0,
           "usage_micro_usd": 0}
    t0 = time.monotonic()
    pcm_out = bytearray()
    async with connect(url, max_size=32 * 1024 * 1024, open_timeout=30) as ws:
        await ws.send(json.dumps({"setup": {"model": f"models/{a.model}", "systemInstruction": {"parts": [{"text": prompt}]},
                                            "tools": gemini_tools(tools), "generationConfig": {"responseModalities": ["AUDIO"]}}}))
        first = json.loads(await asyncio.wait_for(ws.recv(), 600))
        assert "setupComplete" in first, first
        rec["events"].append({"t": round(time.monotonic() - t0, 2), "setupComplete": True})

        async def reader() -> None:
            async for raw in ws:
                m = json.loads(raw)
                t = round(time.monotonic() - t0, 2)
                sc = m.get("serverContent") or {}
                for p in (sc.get("modelTurn") or {}).get("parts") or []:
                    d = (p.get("inlineData") or {}).get("data")
                    if d:
                        pcm_out.extend(base64.b64decode(d))
                if (sc.get("outputTranscription") or {}).get("text"):
                    rec["text"] += sc["outputTranscription"]["text"]
                    rec["events"].append({"t": t, "text": sc["outputTranscription"]["text"]})
                if sc.get("turnComplete"):
                    rec["events"].append({"t": t, "turnComplete": True})
                for fc in (m.get("toolCall") or {}).get("functionCalls") or []:
                    rec["tool_calls"].append({"t": t, "name": fc["name"], "args": fc.get("args")})
                    await asyncio.sleep(a.tool_delay_s)
                    await ws.send(json.dumps({"toolResponse": {"functionResponses": [
                        {"id": fc["id"], "name": fc["name"], "response": result_for(fc["name"], fc.get("args") or {})}]}}))
                um = m.get("usageMetadata")
                if um:
                    for d in um.get("responseTokensDetails") or []:
                        if d.get("modality") == "AUDIO":
                            rec["usage_micro_usd"] += int(d.get("tokenCount") or 0)

        rd = asyncio.create_task(reader())
        silence = np.zeros(1600, dtype="<i2").tobytes()
        chunks = [audio[i:i + 1600].astype("<i2").tobytes() for i in range(0, len(audio), 1600)]
        lead = [silence] * int(a.lead_s * 10)
        tail = [silence] * int(a.tail_s * 10)
        n = 0
        for c in lead + chunks + tail:
            msg = {"realtimeInput": {"audio": {"mimeType": "audio/pcm;rate=16000", "data": base64.b64encode(c).decode()}}}
            await ws.send(json.dumps(msg))
            if n % 10 == 0:
                f = frames[(n // 10) % len(frames)]
                await ws.send(json.dumps({"realtimeInput": {"video": {"mimeType": "image/jpeg",
                                                                       "data": base64.b64encode(f).decode()}}}))
            n += 1
            await asyncio.sleep(0.1)
            if rd.done():
                break
        rd.cancel()
    rec["audio_out_s"] = round(len(pcm_out) / 2 / 24000, 2)
    rec["seconds"] = round(time.monotonic() - t0, 1)
    if pcm_out:
        sf.write(out / "model_out_24k.wav", np.frombuffer(bytes(pcm_out), dtype="<i2"), 24000)
    (out / "roundtrip.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--brain", default="gpt-6-luna")
    ap.add_argument("--effort", default=None)
    ap.add_argument("--model", default="gander")
    ap.add_argument("--wav", default="delegate_request_16k.wav")
    ap.add_argument("--lead-s", type=float, default=2.0)
    ap.add_argument("--tail-s", type=float, default=60.0)
    ap.add_argument("--tool-delay-s", type=float, default=0.5)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prompt-file", default=None, help="system prompt (default: the CUW studio fixture); an empty file sends none")
    a = ap.parse_args()
    rec = asyncio.run(run(a))
    print(json.dumps({k: rec[k] for k in ("url", "text", "tool_calls", "audio_out_s", "usage_micro_usd", "seconds")},
                     ensure_ascii=False)[:3000])


if __name__ == "__main__":
    main()
