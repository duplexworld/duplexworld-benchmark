"""Gander backend smoke test: load, 30 s real-time step timing, tool round trip.

Run (one model on the GPU at a time):
 cd baselines/live_bridge
 PYTHONNOUSERSITE=1 TMPDIR=var/tmp \
 HF_HOME=var/hf_cache HF_HUB_OFFLINE=1 \
 var/envs/minicpmo/bin/python -s smoke/gander_smoke.py
Outputs: smoke/out/gander/
"""

from __future__ import annotations

import argparse
import json
import logging
import time

from common import (
    FIXTURES,
    SILENCE,
    AudioOut,
    GpuSampler,
    Recorder,
    TextOut,
    ToolCall,
    frames_30,
    gpu_snapshot,
    own_gpu_mib,
    pcm_steps,
    step_stats,
    tools_and_prompt,
    torch_mem,
)

from live_bridge.backends.gander import GanderBackend

TOOL_RESULT = json.dumps({
    "ok": True, "status": "completed", "op": "os.focus_window",
    "receipt": {"summary": "Audacity is now the window in front."}, "error": None,
})


def run_timing(backend: GanderBackend, system_prompt: str, tools: list[dict], rec: Recorder) -> dict:
    frames = frames_30()
    steps = pcm_steps(FIXTURES / "speech_30s_16k.wav", tail_s=10)
    backend.start(system_prompt, tools)
    times = []
    for i, pcm in enumerate(steps):
        frame = frames[min(i, len(frames) - 1)]
        t0 = time.perf_counter()
        events = backend.step(pcm, [frame])
        dt = time.perf_counter() - t0
        times.append(dt)
        rec.add(i, dt, events, {"metrics": _metrics(backend)})
        # The harness answers tool calls; here a canned receipt keeps the session valid.
        for ev in events:
            if isinstance(ev, ToolCall):
                backend.tool_result(ev.call_id, ev.name, TOOL_RESULT)
    backend.close()
    return {"speech_30s": step_stats(times[:30]), "all_steps": step_stats(times)}


def run_tool(backend: GanderBackend, system_prompt: str, tools: list[dict], rec: Recorder, attempt: int) -> dict:
    frame = frames_30()[0]
    steps = pcm_steps(FIXTURES / "tool_request_16k.wav", lead_s=2, tail_s=12)
    backend.start(system_prompt, tools)
    call = None
    call_step = None
    spoke_after = []
    times = []
    i = 0
    while i < len(steps) or (call is not None and i < call_step + 12):
        pcm = steps[i] if i < len(steps) else SILENCE
        t0 = time.perf_counter()
        events = backend.step(pcm, [frame])
        dt = time.perf_counter() - t0
        times.append(dt)
        rec.add(i, dt, events, {"attempt": attempt, "metrics": _metrics(backend)})
        for ev in events:
            if isinstance(ev, ToolCall) and call is None:
                call, call_step = ev, i
                backend.tool_result(ev.call_id, ev.name, TOOL_RESULT)
            elif call is not None and i > call_step and isinstance(ev, (TextOut, AudioOut)):
                spoke_after.append(ev.text if isinstance(ev, TextOut) else f"<audio {len(ev.pcm16_24k)//2} samples>")
        i += 1
        if call is not None and i >= call_step + 12:
            break
    consumed = call is not None and not backend.session._tool_response_pending and not backend.session._queued_tool_responses
    backend.close()
    return {
        "attempt": attempt,
        "tool_call": None if call is None else {"name": call.name, "args": call.args, "step": call_step},
        "result_consumed": consumed,
        "spoke_after_result": spoke_after,
        "steps": step_stats(times),
    }


def _metrics(backend: GanderBackend) -> dict:
    m = backend.last_metrics or {}
    keep = ("prefill_cost_vision_process", "prefill_cost_vision_embed", "prefill_cost_vision_feed",
            "prefill_cost_audio_process", "prefill_cost_audio_embed", "prefill_cost_audio_feed", "prefill_cost_all",
            "step_s", "cost_llm", "cost_tts", "cost_token2wav", "cost_all", "n_tokens", "n_tts_tokens", "prefill_mode")
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items() if k in keep}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tool-attempts", type=int, default=3)
    parser.add_argument("--skip-timing", action="store_true")
    parser.add_argument("--batch-vision", action="store_true")
    parser.add_argument("--tag", default="")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    import torch

    summary: dict = {"gpu_before": gpu_snapshot()}
    tools, system_prompt = tools_and_prompt()
    backend = GanderBackend(batch_vision_feed=args.batch_vision)
    summary["options"] = {"batch_vision_feed": args.batch_vision}
    whole = GpuSampler().__enter__()
    with GpuSampler() as load_sampler:
        t0 = time.perf_counter()
        backend.load()
        summary["load_s"] = round(time.perf_counter() - t0, 1)
    summary["vram_after_load"] = {"nvidia_smi_own_mib": own_gpu_mib(), **torch_mem(), "sampler": load_sampler.summary()}
    torch.cuda.reset_peak_memory_stats()

    if not args.skip_timing:
        rec = Recorder("gander" + args.tag)
        with GpuSampler() as sampler:
            timing = run_timing(backend, system_prompt, tools, rec)
        timing["gpu"] = sampler.summary()
        timing["schema_tokens"] = backend.schema_tokens
        timing["params"] = {"max_tool_schemas": backend.params.max_tool_schemas,
                            "max_tool_schema_tokens": backend.params.max_tool_schema_tokens}
        summary["timing"] = rec.write("timing_30s", timing)

    tool_runs = []
    for attempt in range(1, args.tool_attempts + 1):
        rec = Recorder("gander" + args.tag)
        result = run_tool(backend, system_prompt, tools, rec, attempt)
        tool_runs.append(rec.write(f"tool_attempt{attempt}", result))
        print(json.dumps({k: result[k] for k in ("attempt", "tool_call", "result_consumed")}), flush=True)
    summary["tool"] = tool_runs
    whole.__exit__(None, None, None)
    summary["vram_peak"] = {"nvidia_smi_own_mib_peak": whole.summary().get("own_mib_peak"), **torch_mem()}
    out = Recorder("gander" + args.tag).out / "summary.json"
    out.write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps(summary, indent=1, ensure_ascii=False)[:6000])
    backend.unload()


if __name__ == "__main__":
    main()
