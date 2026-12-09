"""GPU end-to-end check of a real backend through the running bridge (not collected by pytest).

Drives ``python -m live_bridge.server --backend gander|venus`` with the harness's own client
(``GeminiWireProvider`` over ``LiveWireSession``) and the real ComputerUseWorld studio setup
(23 tools, system prompt) from smoke/fixtures: real-time 20 ms audio with a screen frame each second,
tool calls answered with an ack then a final receipt, and websocket ping RTT sampled every 0.5 s on
the same socket while the model steps.

 # bridge, model env (scripted Luna: no network, no cost)
 cd baselines
 PYTHONNOUSERSITE=1... minicpmo/bin/python -s -m live_bridge.server --backend venus \
 --host 127.0.0.1 --port 8771 --luna-stub --log-dir <dir>
 # client, harness env
 PYTHONNOUSERSITE=1... tau2av/bin/python -s -m live_bridge.tests.gpu_e2e --port 8771 \
 --model realtime-venus-omni --request delegate_request_general_16k.wav --out <dir>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import wave

import numpy as np

from tau2.desktop.testing.wire_fakes import FakeClock
from tau2.voice.audio_native.gemini.events import GeminiAudioDeltaEvent, GeminiFunctionCallDoneEvent
from tau2.voice.audio_native.gemini.live_config import BundleSetup
from tau2.voice.audio_native.gemini.wire_provider import GeminiWireProvider

from .conftest import LIVE_PATH

FIXTURES = Path(__file__).resolve().parents[1] / "smoke" / "fixtures"
RECEIPT = {"ok": True, "status": "completed", "receipt": {"summary": "Done as asked."}, "error": None}


def studio_setup(model: str, system_text: str | None = None) -> dict:
    tools = json.loads((FIXTURES / "cuw_studio_tools.json").read_text())
    decls = [{"name": t["function"]["name"], "description": t["function"]["description"],
              "parametersJsonSchema": t["function"]["parameters"]} for t in tools]
    return {"setup": {
        "model": f"models/{model}",
        "generationConfig": {"responseModalities": ["AUDIO"], "mediaResolution": "MEDIA_RESOLUTION_HIGH"},
        "systemInstruction": {"parts": [{"text": system_text or (FIXTURES / "cuw_studio_system_prompt.txt").read_text()}]},
        "tools": [{"functionDeclarations": decls}],
        "outputAudioTranscription": {},
    }}


async def run(args) -> dict:
    events: list = []
    provider = GeminiWireProvider(
        endpoint=f"ws://127.0.0.1:{args.port}{LIVE_PATH}", api_key="local",
        setup=BundleSetup.from_message(studio_setup(args.model, args.system_text), Path(args.out) / "setup_sent.json"),
        clock=FakeClock(), settings="video", model=args.model, on_event=events.append,
        setup_timeout_s=args.setup_timeout_s,
    )
    t_connect = time.monotonic()
    res = await provider.connect()
    assert res.accepted, res
    setup_s = time.monotonic() - t_connect
    session = provider.session

    with wave.open(str(FIXTURES / args.request), "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2
        audio = w.readframes(w.getnframes())
    pcm = (b"\x00\x00" * 16000 * args.lead_s) + audio + (b"\x00\x00" * 16000 * args.tail_s)
    frame = sorted((FIXTURES / "frames_30").glob("*.jpg"))[0].read_bytes()
    rtts: list[tuple[float, float]] = []
    answered: set[str] = set()
    t0 = time.monotonic()
    stop = asyncio.Event()

    async def pinger():
        while not stop.is_set():
            start = time.perf_counter()
            waiter = await session._ws.ping()
            await waiter
            rtts.append((round(time.monotonic() - t0, 2), round((time.perf_counter() - start) * 1000, 2)))
            await asyncio.sleep(0.5)

    async def answer_tools():
        while not stop.is_set():
            for se in list(events):
                ev = se.event
                if isinstance(ev, GeminiFunctionCallDoneEvent) and ev.call_id not in answered:
                    answered.add(ev.call_id)
                    await session.send_tool_response(ev.call_id, ev.name, {"output": {"status": "queued"}},
                                                     will_continue=True, scheduling="SILENT")
                    await asyncio.sleep(0.3)
                    await session.send_tool_response(ev.call_id, ev.name, {"output": RECEIPT},
                                                     will_continue=False, scheduling="WHEN_IDLE")
            await asyncio.sleep(0.1)

    tasks = [asyncio.create_task(pinger()), asyncio.create_task(answer_tools())]
    chunk = 640  # 20 ms
    for i in range(0, len(pcm), chunk):
        n = i // chunk
        if n % 50 == 0:
            await session.send_video(frame)
        await session.send_audio(pcm[i:i + chunk])
        delay = t0 + (n + 1) * 0.02 - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
    # Let the bridge step the units still queued behind slow steps, then close.
    deadline = time.monotonic() + args.drain_s
    seen = len(events)
    quiet_since = time.monotonic()
    while time.monotonic() < deadline:
        await asyncio.sleep(0.5)
        if len(events) != seen:
            seen, quiet_since = len(events), time.monotonic()
        elif time.monotonic() - quiet_since > 5.0:
            break
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    await provider.close()

    out = Path(args.out)
    audio_out = b"".join(se.event.data for se in events if isinstance(se.event, GeminiAudioDeltaEvent))
    with wave.open(str(out / "e2e_agent_24k.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(audio_out)
    calls = [{"call_id": se.event.call_id, "name": se.event.name, "args": se.event.arguments}
             for se in events if isinstance(se.event, GeminiFunctionCallDoneEvent)]
    ms = np.asarray([r for _, r in rtts]) if rtts else np.zeros(1)
    summary = {
        "setup_s": round(setup_s, 2),
        "streamed_s": round(len(pcm) / 32000, 1),
        "kinds": sorted({str(se.kind) for se in events}),
        "transcript": "".join(se.payload.get("text") or "" for se in events if se.kind == "output_transcript"),
        "audio_out_s": round(len(audio_out) / 48000, 2),
        "tool_calls": calls,
        "turn_complete": sum(1 for se in events if se.kind == "turn_complete"),
        "ping_rtt_ms": {"n": len(rtts), "mean": round(float(ms.mean()), 2), "p95": round(float(np.percentile(ms, 95)), 2),
                        "max": round(float(ms.max()), 2)},
        "ping_samples": rtts,
    }
    (out / "e2e_summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--model", required=True, help="gander or realtime-venus-omni")
    ap.add_argument("--request", default="tool_request_16k.wav")
    ap.add_argument("--lead-s", type=int, default=2)
    ap.add_argument("--tail-s", type=int, default=25)
    ap.add_argument("--out", required=True)
    ap.add_argument("--drain-s", type=float, default=20.0)
    ap.add_argument("--system-text", default=None, help="replace the studio system prompt")
    ap.add_argument("--setup-timeout-s", type=float, default=60.0, help="the harness's live.setup_timeout_s for bridges")
    args = ap.parse_args()
    Path(args.out).mkdir(parents=True, exist_ok=True)
    s = asyncio.run(run(args))
    print(json.dumps({k: v for k, v in s.items() if k != "ping_samples"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
