"""Realtime-Venus backend smoke test: load, 30 s step timing, delegate round trip.

Run (one model on the GPU at a time):
 cd baselines/live_bridge
 PYTHONNOUSERSITE=1 TMPDIR=var/tmp \
 HF_HOME=var/hf_cache HF_HUB_OFFLINE=1 \
 var/envs/minicpmo/bin/python -s smoke/venus_smoke.py
Outputs: smoke/out/venus/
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
    Delegate,
    GpuSampler,
    Recorder,
    TextOut,
    frames_30,
    gpu_snapshot,
    own_gpu_mib,
    pcm_steps,
    step_stats,
    tools_and_prompt,
    torch_mem,
)

from live_bridge.backends.venus import VenusBackend

BACKEND_RESULTS = {
    "delegate_request_research_16k.wav": "Top three: Giulia (4.8), Mamma Maria (4.7), Sportello (4.6). Giulia is pricier; Sportello is casual.",
    "delegate_request_code_16k.wav": "The script rename_by_date.py is written; it reads EXIF dates and renames 214 photos.",
    "delegate_request_16k.wav": (
        "Done. The file voiceover.wav from /home/user/Studio was imported into Audacity "
        "as a new track named voiceover, 42 seconds long."
    ),
    "delegate_request_general_16k.wav": (
        "Paris tomorrow: light rain in the morning, cloudy afternoon, high 14 C, low 8 C."
    ),
}
BACKEND_DELAY_STEPS = 3
AFTER_INJECT_STEPS = 15


def run_timing(backend: VenusBackend, system_prompt: str, tools: list[dict], rec: Recorder) -> dict:
    frames = frames_30()
    steps = pcm_steps(FIXTURES / "speech_30s_16k.wav", tail_s=10)
    backend.start(system_prompt, tools)
    times = []
    for i, pcm in enumerate(steps):
        t0 = time.perf_counter()
        events = backend.step(pcm, [frames[min(i, len(frames) - 1)]])
        dt = time.perf_counter() - t0
        times.append(dt)
        rec.add(i, dt, events, {"metrics": _metrics(backend)})
    backend.close()
    return {"speech_30s": step_stats(times[:30]), "all_steps": step_stats(times)}


def run_delegate(backend: VenusBackend, system_prompt: str, tools: list[dict], rec: Recorder,
                 wav: str, attempt: int, inject_without_delegate: bool = False) -> dict:
    frame = frames_30()[0]
    steps = pcm_steps(FIXTURES / wav, lead_s=2, tail_s=12)
    backend.start(system_prompt, tools)
    delegate = None
    delegate_step = None
    inject_step = None
    applied_step = None
    spoke_after = []
    times = []
    i = 0
    while True:
        if inject_step is None and (delegate is not None or (inject_without_delegate and i >= len(steps))):
            base = delegate_step if delegate is not None else len(steps)
            if i >= base + BACKEND_DELAY_STEPS:
                backend.inject_backend_text(BACKEND_RESULTS[wav])
                inject_step = i
        if inject_step is not None and i >= inject_step + AFTER_INJECT_STEPS:
            break
        if inject_step is None and delegate is None and i >= len(steps) and not inject_without_delegate:
            break
        pcm = steps[i] if i < len(steps) else SILENCE
        t0 = time.perf_counter()
        events = backend.step(pcm, [frame])
        dt = time.perf_counter() - t0
        times.append(dt)
        metrics = _metrics(backend)
        if metrics.get("backend_applied"):
            applied_step = i
        rec.add(i, dt, events, {"attempt": attempt, "metrics": metrics})
        for ev in events:
            if isinstance(ev, Delegate) and delegate is None:
                delegate, delegate_step = ev, i
            elif applied_step is not None and isinstance(ev, (TextOut, AudioOut)):
                spoke_after.append(ev.text if isinstance(ev, TextOut) else f"<audio {len(ev.pcm16_24k)//2} samples>")
        i += 1
        if i > 80:
            break
    backend.close()
    return {
        "attempt": attempt,
        "request": wav,
        "delegate": None if delegate is None else {"text": delegate.text, "step": delegate_step},
        "inject_step": inject_step,
        "backend_applied_step": applied_step,
        "spoke_after_backend": spoke_after,
        "steps": step_stats(times),
    }


def _metrics(backend: VenusBackend) -> dict:
    m = backend.last_metrics or {}
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items()}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--skip-timing", action="store_true")
    parser.add_argument("--upstream-prompt", action="store_true",
                        help="diagnostic control: upstream's default prompt instead of the bridge composition")
    parser.add_argument("--requests", default="delegate_request_16k.wav,delegate_request_general_16k.wav")
    parser.add_argument("--tag", default="")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    import torch

    summary: dict = {"gpu_before": gpu_snapshot()}
    tools, system_prompt = tools_and_prompt()
    if args.upstream_prompt:
        import live_bridge.backends.venus as venus_module

        venus_module.compose_system_prompt = lambda _prompt: "Streaming Omni Conversation."
    summary["upstream_prompt"] = args.upstream_prompt
    backend = VenusBackend()
    whole = GpuSampler().__enter__()
    with GpuSampler() as load_sampler:
        t0 = time.perf_counter()
        backend.load()
        summary["load_s"] = round(time.perf_counter() - t0, 1)
    summary["vram_after_load"] = {"nvidia_smi_own_mib": own_gpu_mib(), **torch_mem(), "sampler": load_sampler.summary()}
    summary["delegate_audio_filtered"] = backend.audio_filtered
    torch.cuda.reset_peak_memory_stats()

    if not args.skip_timing:
        rec = Recorder("venus" + args.tag)
        with GpuSampler() as sampler:
            timing = run_timing(backend, system_prompt, tools, rec)
        timing["gpu"] = sampler.summary()
        timing["decoding"] = backend.decoding_implementation
        summary["timing"] = rec.write("timing_30s", timing)

    runs = []
    for wav in args.requests.split(","):
        for attempt in range(1, args.attempts + 1):
            rec = Recorder("venus" + args.tag)
            result = run_delegate(backend, system_prompt, tools, rec, wav, attempt)
            runs.append(rec.write(f"delegate_{wav.split('_16k')[0]}_attempt{attempt}", result))
            print(json.dumps({k: result[k] for k in ("request", "attempt", "delegate", "backend_applied_step")}), flush=True)
    rec = Recorder("venus" + args.tag)
    forced = run_delegate(backend, system_prompt, tools, rec, "delegate_request_16k.wav", 0, inject_without_delegate=True)
    runs.append(rec.write("inject_only", forced))
    summary["delegate"] = runs
    whole.__exit__(None, None, None)
    summary["vram_peak"] = {"nvidia_smi_own_mib_peak": whole.summary().get("own_mib_peak"), **torch_mem()}
    (Recorder("venus" + args.tag).out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps(summary, indent=1, ensure_ascii=False)[:6000])
    backend.unload()


if __name__ == "__main__":
    main()
