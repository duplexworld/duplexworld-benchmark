"""Live smoke of the ``openai`` backend: one short billed session, no bridge socket, no harness, no VM.

Opens one OpenAI session with the CUW Studio prompt and tools (``fixtures/``), streams 1 s of silence, the
spoken request "Please bring the Audacity window to the front." (2.95 s) and silence, in real time; answers
every tool call with ``{"status": "completed"}``; stops after the first spoken turn that follows a tool result,
or at ``--max-s`` (default 30 s of call time). Writes events, the model audio and a summary with the usage to
``smoke/out/openai_<time>/``. The key comes from ``--env-file`` and is never printed.

 cd baselines
 PYTHONNOUSERSITE=1 var/envs/minicpmo/bin/python -s -m live_bridge.smoke.openai_smoke \\
 --env-file harness/.env.calcworld \\
 --opt model=gpt-live-1.1 --opt reasoning_model=gpt-6-astra --opt reasoning_effort=medium

Exit 0 when the model spoke, called a declared tool and spoke again after its result.

Client delegation: add ``--opt delegation=client`` (and a second ``--env-file`` with the Azure variables,
``--opt api_key_env=S2S_OPENAI_LIVE_API_KEY`` for the Live key). GPT Live then delegates to our Azure gpt-6-astra
loop; the smoke answers that loop's tool call, and passes only when the Live model speaks AFTER the commentary append
that carries the result. The summary adds ``client_appends`` (what was appended) and ``client_azure`` (the Azure
tokens and list cost of the call).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import wave
from pathlib import Path

import numpy as np
import soundfile as sf

from live_bridge.backends import AudioOut, TextOut, ToolCall, TurnEnd, Usage, load_backend
from live_bridge.delegate import load_env_file

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"


async def run(args) -> int:
    opts = dict(o.split("=", 1) for o in args.opt)
    backend = load_backend("openai", None, **opts)
    out_dir = HERE / "out" / time.strftime("openai_%Y%m%dT%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    log_records: list[dict] = []

    def log(kind: str, **fields) -> None:
        log_records.append({"t_s": round(time.monotonic() - t0, 3), "kind": kind, **fields})

    events: list[dict] = []
    audio_out = bytearray()
    calls: list[ToolCall] = []
    state = {"spoke_after_result": False, "results": 0}
    client = getattr(backend, "delegation", "responses") == "client"
    session = backend.open_session(log=log)

    async def emit(evs: list) -> None:
        for e in evs:
            t = round(time.monotonic() - t0, 3)
            if isinstance(e, AudioOut):
                audio_out.extend(e.pcm16_24k)
                if state["results"] and (not client or any(r["kind"] == "openai_client_append" for r in log_records)):
                    state["spoke_after_result"] = True
                continue
            if isinstance(e, ToolCall):
                calls.append(e)
                events.append({"t_s": t, "type": "tool_call", "id": e.call_id, "name": e.name, "args": e.args})
                asyncio.get_running_loop().call_later(0.5, answer, e)
            elif isinstance(e, TextOut):
                events.append({"t_s": t, "type": "text", "text": e.text})
            elif isinstance(e, TurnEnd):
                events.append({"t_s": t, "type": "turn_end"})
            elif isinstance(e, Usage):
                events.append({"t_s": t, "type": "usage", "prompt": e.prompt, "response": e.response, "note": e.note})

    def answer(call: ToolCall) -> None:
        state["results"] += 1
        session.tool_result(call.call_id, call.name, json.dumps({"output": {"status": "completed"}}))
        events.append({"t_s": round(time.monotonic() - t0, 3), "type": "tool_result", "id": call.call_id})

    async def failed(reason: str) -> None:
        events.append({"type": "failed", "reason": reason})

    prompt = (FIX / "cuw_studio_system_prompt.txt").read_text()
    tools = json.loads((FIX / "cuw_studio_tools.json").read_text())
    speech, sr = sf.read(FIX / "tool_request_16k.wav", dtype="int16")
    assert sr == 16000
    pcm = np.concatenate([np.zeros(16000, np.int16), speech, np.zeros(16000 * int(args.max_s), np.int16)])
    raw = pcm.astype("<i2").tobytes()
    chunk = 3200  # 100 ms at 16 kHz
    rc = 1
    try:
        await session.start(prompt, tools, emit, fail=failed)
        print(f"session started in {time.monotonic() - t0:.2f} s ({backend.protocol}, {backend.model})", flush=True)
        t_call = time.monotonic()
        for i in range(0, len(raw), chunk):
            session.feed_audio(raw[i : i + chunk], 16000)
            await asyncio.sleep(max(0.0, t_call + (i + chunk) / 32000 - time.monotonic()))
            if time.monotonic() - t_call > args.max_s or any(e.get("type") == "failed" for e in events):
                break
            if state["spoke_after_result"] and events and events[-1].get("type") == "turn_end":
                break
        rc = 0 if (calls and state["spoke_after_result"]) else 1
    finally:
        await session.close()
        with wave.open(str(out_dir / "model_audio_24k.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(bytes(audio_out))
        usage_in: dict = {}
        usage_out: dict = {}
        for e in events:
            if e.get("type") == "usage":
                for k, v in e["prompt"].items():
                    usage_in[k] = usage_in.get(k, 0) + v
                for k, v in e["response"].items():
                    usage_out[k] = usage_out.get(k, 0) + v
        closed = [r for r in log_records if r["kind"] == "openai_closed"]
        summary = {"delegation": backend.delegation,
                   "client_appends": [r.get("content") for r in log_records if r["kind"] == "openai_client_append"],
                   "client_azure": (closed[-1].get("client_azure") if closed else None),
                   "client_requests": [{k: r.get(k) for k in ("step", "seconds", "input_tokens", "output_tokens",
                                                              "cached_tokens", "reasoning_tokens", "images_in_request")}
                                       for r in log_records if r["kind"] == "openai_client_request"],
                   "opts": opts, "protocol": backend.protocol, "model": backend.model,
                   "reasoning_model": backend.reasoning_model, "reasoning_effort": backend.reasoning_effort,
                   "audio_out_s": round(len(audio_out) / 2 / 24000, 2), "tool_calls": [c.name for c in calls],
                   "transcript": "".join(e["text"] for e in events if e.get("type") == "text"),
                   "usage_in": usage_in, "usage_out": usage_out, "ok": rc == 0}
        (out_dir / "events.json").write_text(json.dumps(events, indent=1))
        (out_dir / "log.json").write_text(json.dumps(log_records, indent=1, default=str))
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
        print(json.dumps(summary, indent=1))
        print(f"out: {out_dir}")
    return rc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", action="append", default=[])
    ap.add_argument("--opt", action="append", default=[], metavar="KEY=VALUE", help="backend options")
    ap.add_argument("--max-s", type=float, default=30.0)
    args = ap.parse_args()
    for f in args.env_file:
        rep = load_env_file(f)
        print(f"env file: {len(rep['loaded'])} names loaded", flush=True)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
